"""Refinement: one number per stage that says how good the result is, and where it loses most.

A stage that passes its rules is not yet good. After the review loop, each stage can get refinement rounds (a budget per
stage, `cfg["refine"]`): the worker sees the cost with its parts and the largest losses, changes the layout, and the harness
keeps the change only if every hard rule still passes and the cost is lower; otherwise the layout is put back.

  cost(tb, stage, scope)    -> {"raw": {part: value}, "losses": [{what, object, how}], "info": {...}}      block stages
  score(raw, base, stage)   -> the cost as one number, relative to the values at the start of the refinement (`base`)

Parts and weights (WEIGHTS): area and wire length count relative to their starting value; mismatch counts in absolute terms,
so a matched pair that is 5 % apart costs as much as 30 % more wire. For matched nets the EXTRACTED capacitance is what counts;
the length difference is its stand-in and enters the cost only for pairs whose capacitance has not been extracted yet.
"""
import numpy as np

from . import metrics as M
from . import checks as K

WEIGHTS = {
    "floorplan": {"area_um2": ("rel", 1.0), "wire_estimate_um": ("rel", 0.5)},
    "placement": {"centroid_offset_um": ("abs", 2.0), "bowl_um": ("abs", 0.5), "unfilled_share": ("abs", 2.0), "soft_warnings": ("abs", 0.5)},
    "routing": {"wire_um": ("rel", 1.0), "switching_wire_C_fF": ("rel", 1.0), "matched_length_diff_pct": ("abs", 0.06),
                "matched_C_diff_pct": ("abs", 0.06), "soft_warnings": ("abs", 0.1)},
    "top_floorplan": {"area_um2": ("rel", 1.0), "wire_um": ("rel", 0.5)},
    "top_routing": {"wire_um": ("rel", 1.0), "matched_length_diff_pct": ("abs", 0.03), "matched_C_diff_pct": ("abs", 0.03),
                    "soft_warnings": ("abs", 0.1)},
}
MIN_GAIN = 0.005                 # a round is kept when the cost falls by at least 0.5 %


def score(raw, base, stage):
    tot = 0.0
    for k, (mode, w) in WEIGHTS[stage].items():
        v = float(raw.get(k) or 0.0)
        tot += w * ((v / base[k] if base.get(k) else 0.0) if mode == "rel" else v)      # a relative part with no start value does not count
    return round(tot, 4)


def explain(stage):
    parts = []
    for k, (mode, w) in WEIGHTS[stage].items():
        parts.append(f"{w} x {k}" + (" / its value at the start" if mode == "rel" else ""))
    return "cost = " + " + ".join(parts) + "; lower is better"


def empty_rects(boxes, bb, res=0.25, most=3, min_side=1.5):
    """Largest empty rectangles between component boxes inside the bounding box `bb`: [{x, y, w, h, area}]."""
    W, H = int(np.ceil((bb[2] - bb[0]) / res)), int(np.ceil((bb[3] - bb[1]) / res))
    if W <= 0 or H <= 0 or W * H > 4_000_000:
        return []
    occ = np.zeros((H, W), bool)
    for b in boxes:
        occ[max(0, int((b[1] - bb[1]) / res)):min(H, int(np.ceil((b[3] - bb[1]) / res))),
            max(0, int((b[0] - bb[0]) / res)):min(W, int(np.ceil((b[2] - bb[0]) / res)))] = True
    out = []
    for _ in range(most):
        h, best = np.zeros(W, int), (0, None)
        for y in range(H):
            h = np.where(occ[y], 0, h + 1)
            st = []
            for x in range(W + 1):
                cur, start = (int(h[x]) if x < W else 0), x
                while st and st[-1][1] >= cur:
                    s0, hh = st.pop()
                    if hh * (x - s0) > best[0] and hh * res >= min_side and (x - s0) * res >= min_side:
                        best = (hh * (x - s0), (s0, y - hh + 1, x, y + 1))
                    start = s0
                st.append((start, cur))
        if not best[1]:
            break
        x0, y0, x1, y1 = best[1]
        occ[y0:y1, x0:x1] = True
        out.append({"x": round(bb[0] + x0 * res, 2), "y": round(bb[1] + y0 * res, 2), "w": round((x1 - x0) * res, 2), "h": round((y1 - y0) * res, 2),
                    "area_um2": round((x1 - x0) * (y1 - y0) * res * res, 1)})
    return out


def cost(tb, stage, scope=None):
    eng, D = tb.eng, tb.D
    if stage == "floorplan":
        m = M.floorplan(eng)
        if "bbox_um" not in m:
            return {"raw": {}, "losses": [{"what": "no component has a box yet", "object": "floorplan", "how": "arrange(rows=[...])"}], "info": {}}
        chan = m["routing_channel_estimate"]["width_um"]
        area = round((m["width_um"] + chan) * m["height_um"], 1)
        raw = {"area_um2": area, "wire_estimate_um": m["wirelength_estimate_um"]}
        losses = []
        boxes = [(c["box"]["x"], c["box"]["y"], c["box"]["x"] + c["box"]["w"], c["box"]["y"] + c["box"]["h"]) for c in m["components"].values() if c.get("box")]
        passive = [n for n, c in m["components"].items() if c["type"] in ("res", "cap")]
        matched = D.matched_devices()
        free = [n for n in passive if not any(d in matched for d in m["components"][n]["devices"])]
        for e in empty_rects(boxes, m["bbox_um"]):
            if e["area_um2"] >= 0.02 * m["area_um2"]:
                losses.append({"what": f"empty area of {e['w']} x {e['h']} um ({e['area_um2']} um2) at x={e['x']}, y={e['y']}", "object": "outline",
                               "how": ("reshape a resistor or capacitor to fill it: shape_options(component, target_w=%s, target_h=%s) for %s; "
                                       % (e["w"], e["h"], free) if free else "") +
                                      "or change n_rows of the component beside it so the widths in the stack are equal, then arrange again"})
        for n in free:
            ndum = sum(t == "DUM" for r in eng.s["components"][n]["rows"] for t in r)
            nact = sum(t != "DUM" for r in eng.s["components"][n]["rows"] for t in r)
            if ndum and not (m["components"][n]["type"] == "res" and nact < 2):
                losses.append({"what": f"{n} is not matched but has {ndum} dummy units beside {nact} real ones", "object": n,
                               "how": f"make_array('{n}', dummies=false), or shape_options('{n}') for a shape without dummies"})
        for net, v in list(m.get("longest_nets_um", {}).items())[:3]:
            if v["spread_um"] > 0.25 * (m["width_um"] + m["height_um"]):
                losses.append({"what": f"net {net} ({v['class']}) spans {v['spread_um']} um between {v['components']}", "object": net,
                               "how": "make these components neighbours (flow_order gives the datapath order), then arrange again"})
        return {"raw": raw, "losses": losses, "info": {"utilization": m["utilization"], "aspect_ratio_with_channel": m["aspect_ratio_with_channel"],
                                                      "size_um": [m["width_um"], m["height_um"]], "channel_um": chan}}
    if stage == "placement":
        m = M.component(eng, scope)
        res = tb.rule_results("placement", scope)
        summ = K.summarise(res)
        off = sum(abs(p["centroid_dx_um"]) + abs(p["centroid_dy_um"]) for p in m.get("matched_pairs", []))
        bowl = max([abs(p.get("bowl_uV_per_mV_mm", 0.0) or 0.0) for p in m.get("matched_pairs", [])] or [0.0])
        raw = {"centroid_offset_um": round(off, 3), "bowl_um": round(bowl, 3), "unfilled_share": round(max(0.0, 1 - (m.get("fill") or 1.0)), 3),
               "soft_warnings": len(summ["soft_warnings"])}
        losses = [{"what": f"{r['id']} {r['rule']}: measured {str(r['measured'])[:160]}", "object": scope, "how": r.get("fix", "")}
                  for r in res if r["status"] == "WARN"]
        if raw["unfilled_share"] > 0.1:
            losses.append({"what": f"the array fills only {round((m.get('fill') or 0) * 100)} % of its box", "object": scope,
                           "how": f"shape_options('{scope}') lists the shapes that fit the box; take the one that fills it best"})
        return {"raw": raw, "losses": losses, "info": {"hard_failures": summ["hard_failures"]}}
    if stage == "routing":
        m = M.routing(eng)
        res = tb.rule_results("routing")
        summ = K.summarise(res)
        nets = m["nets"]
        wire = round(sum(v["total_length_um"] for v in nets.values()), 1)
        pairs = m.get("matched_net_pairs", [])
        rt7 = next((r for r in res if r["id"] == "RT-07"), None)
        cpairs = rt7["measured"] if (rt7 and isinstance(rt7.get("measured"), list)) else []
        dc = sum(max(0.0, (p.get("diff_pct") or 0.0)) for p in cpairs if isinstance(p, dict))
        seen = {tuple(p["nets"]) for p in cpairs if isinstance(p, dict)}
        # length is the stand-in for capacitance: it counts only for pairs whose extracted capacitance is not known yet
        dl = sum(p.get("length_diff_pct") or 0.0 for p in pairs if tuple(p["nets"]) not in seen)
        raw = {"wire_um": wire, "matched_length_diff_pct": round(dl, 2), "matched_C_diff_pct": round(dc, 2), "soft_warnings": len(summ["soft_warnings"])}
        losses = []
        rt18 = next((r for r in res if r["id"] == "RT-18"), None)
        if rt18 and isinstance(rt18.get("measured"), dict):               # extracted wire capacitance of the nets that switch
            raw["switching_wire_C_fF"] = rt18["measured"]["switching_nets_wire_C_fF_total"]
            for r in (rt18["measured"]["nets_over_the_limit"] or rt18["measured"]["largest"])[:3]:
                losses.append({"what": f"net {r['net']} ({r['class']}) carries {r['wire_C_fF']} fF of wire against {r['device_C_fF']} fF of devices",
                               "object": r["net"], "how": "get_net_info: which part is long? clear_routes(net) and route it on the track nearest to its "
                                                          "pins, one column, minimum width; it slows the stage that drives it"})
        for p in sorted([p for p in cpairs if isinstance(p, dict)], key=lambda p: -(p.get("diff_pct") or 0))[:3]:
            if (p.get("diff_pct") or 0) > 5:
                losses.append({"what": f"matched nets {p.get('nets')} differ by {p.get('diff_pct')} % in extracted capacitance ({p.get('C_fF')})",
                               "object": str(p.get("nets")), "how": "get_net_info of both: same layers, same number of columns and vias, same neighbours? "
                                                                    "clear_routes of the worse one and route it like the other, then match_length; a "
                                                                    f"remaining difference: match_capacitance('{(p.get('nets') or ['a', 'b'])[0]}', "
                                                                    f"'{(p.get('nets') or ['a', 'b'])[1]}')"})
        for p in sorted(pairs, key=lambda p: -(p.get("length_diff_pct") or 0))[:3]:
            if (p.get("length_diff_pct") or 0) > 1 and tuple(p["nets"]) not in seen:
                losses.append({"what": f"matched nets {p.get('nets')} differ by {p.get('length_diff_pct')} % in wire length", "object": str(p.get("nets")),
                               "how": f"match_length('{p['nets'][0]}', '{p['nets'][1]}')"})
        for r in res:
            if r["status"] == "WARN":
                losses.append({"what": f"{r['id']} {r['rule']}: measured {str(r['measured'])[:160]}", "object": r.get("object", "routing"), "how": r.get("fix", "")})
        for n, v in sorted(nets.items(), key=lambda kv: -kv[1]["total_length_um"])[:3]:
            losses.append({"what": f"net {n} is {v['total_length_um']} um long, one of the three longest", "object": n,
                           "how": "a nearer column (clear_routes(net), then route or auto_route(nets=[net])) shortens it; check the detour ratio in get_metrics('routing')"})
        return {"raw": raw, "losses": losses, "info": {"hard_failures": summ["hard_failures"]}}
    raise ValueError(stage)


STAGES = ("floorplan", "placement", "routing", "top_floorplan", "top_routing")


def parse_budget(text):
    """'2' -> two rounds for every stage; 'floorplan=2,routing=3,top_floorplan=1' -> those; '' -> none."""
    if not text:
        return {}
    text = str(text).strip()
    if text.isdigit():
        return {s: int(text) for s in STAGES}
    out = {}
    for part in text.split(","):
        k, _, v = part.partition("=")
        k = k.strip()
        if k not in STAGES or not v.strip().isdigit():
            raise SystemExit(f"--refine: '{part}' is not stage=rounds; stages: {', '.join(STAGES)}")
        out[k] = int(v)
    return out


def add_cli(ap):
    ap.add_argument("--refine", default="", metavar="BUDGET",
                    help="refinement rounds after a stage passes: one number for every stage, or stage=rounds pairs, e.g. "
                         "floorplan=2,placement=1,routing=2,top_floorplan=1,top_routing=2. A round is kept only if the hard rules still pass "
                         "and the measured cost (area, wire length, mismatch of matched nets) fell")
    ap.add_argument("--refine-steps", type=int, default=0, help="tool-call budget of one refinement round (default: half of the stage's)")
    ap.add_argument("--refine-patience", type=int, default=1, help="stop refining a stage after this many rounds without a gain")
