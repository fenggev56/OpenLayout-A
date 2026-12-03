"""Layout-quality metrics computed from the layout state (no LLM, no opinion).

  floorplan(eng)             area, aspect ratio, utilization, symmetry error, clearances, wire-length estimate
  component(eng, name)       matching (centroid offsets, bowl), dummies, rings, tap distance, box fit, strip balance
  routing(eng)               per-net length / layers / vias / resistance, matched-pair length difference,
                             metal over matched devices, parallel runs, pins, supply width
  matching_from_fingers()    the gradient metrics, also usable on a reference placement.json (evaluation only)

Gradient sensitivity. For a linear Vth gradient g the mismatch of a matched pair is g x (centroid offset), so
an offset of 1 um is exactly 1 uV per (1 mV/mm): the same unit the reference benchmark reports from simulation.
The "bowl" number uses the reference's field definition, d = r^2 / r_max around the array centre.
"""
import math

from .design import terminals
from .engine import LAYERS, overlap, rect_gap, union_box, EPS

SHEET_R = {"met2": 0.125, "met3": 0.047, "met4": 0.047, "met5": 0.029}
VIA_R = {"via2": 3.4, "via3": 3.4, "via4": 0.38}                    # ohm per cut, typical sky130


def _rt06_tol():
    from .checks import rules                                      # checks imports this module: looked up when it is needed
    return (rules().get("RT-06") or {}).get("max_cover_diff_pct", 10.0)


def _cent(pts):
    return (sum(p[0] for p in pts) / len(pts), sum(p[1] for p in pts) / len(pts))


def matching_from_fingers(fingers, pairs):
    """fingers: [{dev, x, y, dummy}] ; pairs: [[a, b], ...] -> per pair centroid offset and bowl mismatch (um)."""
    act = [f for f in fingers if not f.get("dummy")]
    if not act:
        return []
    cx, cy = _cent([(f["x"], f["y"]) for f in act])
    rmax = max(math.hypot(f["x"] - cx, f["y"] - cy) for f in act) or 1.0
    by = {}
    for f in act:
        by.setdefault(f["dev"], []).append((f["x"], f["y"]))
    out = []
    for a, b in pairs:
        if a not in by or b not in by:
            continue
        ca, cb = _cent(by[a]), _cent(by[b])
        bowl = lambda pts: sum(((x - cx) ** 2 + (y - cy) ** 2) / rmax for x, y in pts) / len(pts)
        out.append({"pair": [a, b], "fingers": [len(by[a]), len(by[b])],
                    "both_odd": bool(len(by[a]) % 2 and len(by[b]) % 2),
                    "centroid_dx_um": round(ca[0] - cb[0], 3), "centroid_dy_um": round(ca[1] - cb[1], 3),
                    "grad_x_uV_per_mV_mm": round(ca[0] - cb[0], 3), "grad_y_uV_per_mV_mm": round(ca[1] - cb[1], 3),
                    "bowl_uV_per_mV_mm": round(bowl(by[a]) - bowl(by[b]), 3)})
    return out


def _box(comp):
    b = comp["box"]
    return (b["x"], b["y"], b["x"] + b["w"], b["y"] + b["h"])


def symmetry_error(items, centred=(), vertical_only=False):
    """items: [(name, (x0, y0, x1, y1))] of the components that must be symmetric.

    For each axis direction: the axis is the centre of their common bounding box; a component is fine if it is
    centred on the axis, or if a same-size partner sits at the mirrored position. Error = worst component (um).
    Returns the better axis.

    centred: components that must stand ON the axis themselves, a partner at the mirrored place does not excuse them: a
    component that holds both devices of a matched pair has the two nets of that pair inside it, and beside the axis both of
    them lie on one side of every mirrored column (seen 2026-12-02: two such components left and right of the axis passed
    this rule as "partners", the router reported both 2.7 um off the axis and one pair stayed unmirrored).
    vertical_only: only a vertical axis counts (the router mirrors columns about a vertical axis)."""
    if len(items) < 2:
        return {"error_um": 0.0, "axis": "any", "detail": "fewer than two matched components"}
    bb = union_box([b for _, b in items])
    best = None
    for axis, k in (("vertical", 0),) if vertical_only else (("vertical", 0), ("horizontal", 1)):
        a = (bb[k] + bb[k + 2]) / 2
        worst, who = 0.0, None
        for n, b in items:
            c = (b[k] + b[k + 2]) / 2
            e = abs(c - a)
            for m, o in items:
                if m == n or n in centred:
                    continue
                same = abs((o[2] - o[0]) - (b[2] - b[0])) < 0.05 and abs((o[3] - o[1]) - (b[3] - b[1])) < 0.05
                if same:
                    oc = (o[k] + o[k + 2]) / 2
                    j = 1 - k
                    e = min(e, abs((c + oc) / 2 - a) + abs((b[j] + b[j + 2]) / 2 - (o[j] + o[j + 2]) / 2))
            if e > worst:
                worst, who = e, n
        cand = {"error_um": round(worst, 3), "axis": axis, "axis_at_um": round(a, 3), "worst_component": who}
        if best is None or cand["error_um"] < best["error_um"]:
            best = cand
    return best


def floorplan(eng):
    s, D = eng.s, eng.design
    comps = s["components"]
    assigned = {}
    for n, c in comps.items():
        for d in c["devices"]:
            assigned.setdefault(d, []).append(n)
    out = {"components": {}, "unassigned_devices": sorted(d for d in D.units if d not in assigned),
           "devices_in_several_components": {d: v for d, v in assigned.items() if len(v) > 1},
           "components_without_box": sorted(n for n, c in comps.items() if not c.get("box"))}
    boxes, content = [], 0.0
    for n, c in comps.items():
        w, h = eng.size(n)
        rec = {"type": D.units[c["devices"][0]]["type"], "devices": c["devices"], "trial_size_um": [w, h], "rows": len(c["rows"]),
               "has_end_dummies": all(r[0] == "DUM" and r[-1] == "DUM" for r in c["rows"]),
               "rings": [f"{r['type']}:{r['net']}" for r in c["rings"]]}
        if c.get("box"):
            b = c["box"]
            rec["box"] = {"x": b["x"], "y": b["y"], "w": b["w"], "h": b["h"]}
            rec["padding_pct"] = round((1 - (w * h) / (b["w"] * b["h"])) * 100, 1)
            boxes.append((n, _box(c)))
            content += w * h
        out["components"][n] = rec
    split = []
    for a, b in D.matched_pairs():
        ca, cb = assigned.get(a, [None])[0], assigned.get(b, [None])[0]
        if ca != cb:
            split.append({"pair": [a, b], "components": [ca, cb]})
    out["matched_pairs_split"] = split
    # a pin that no device terminal uses (VSS of a PMOS-only cell, VDD of a guard-ring cell) exists only as a ring
    ring_nets = {r["net"] for c in comps.values() for r in c["rings"]}
    lonely = [p_ for p_ in D.pins if not [x for x in D.nets[p_]["connections"]]]
    out["pins_without_terminal"] = [p_ for p_ in lonely if p_ not in ring_nets]
    if not boxes:
        return out
    bb = union_box([b for _, b in boxes])
    W, H = bb[2] - bb[0], bb[3] - bb[1]
    out.update(bbox_um=[round(v, 3) for v in bb], width_um=round(W, 3), height_um=round(H, 3), area_um2=round(W * H, 2),
               aspect_ratio=round(W / H, 3), utilization=round(sum((b[2] - b[0]) * (b[3] - b[1]) for _, b in boxes) / (W * H), 3),
               content_utilization=round(content / (W * H), 3))
    # the routing channel: this flow routes on vertical met3 columns beside the components, one per net
    ncol = sum(1 for n, i in D.nets.items() if i["is_pin"] or len([c for c in i["connections"] if not c.endswith(".B")]) > 1)
    chan = round(0.9 * ncol + 0.3, 2)
    out["routing_channel_estimate"] = {"nets_needing_a_column": ncol, "width_um": chan,
                                       "note": "met3 columns beside the components, 0.9 um per net"}
    out["aspect_ratio_with_channel"] = round((W + chan) / H, 3)
    conf, gaps = [], []
    for i, (n, b) in enumerate(boxes):
        for m, o in boxes[:i]:
            need = eng.min_gap(n, m)
            gap = rect_gap(b, o)
            if overlap(b, o):
                conf.append({"a": n, "b": m, "problem": "overlap"})
            elif gap < need - EPS:
                conf.append({"a": n, "b": m, "problem": f"gap {gap:.3f} < required {need}"})
            gaps.append({"a": n, "b": m, "gap_um": round(gap, 3), "required_um": need})
    out["box_conflicts"] = conf
    out["gaps"] = sorted(gaps, key=lambda g: g["gap_um"])[:8]
    matched = D.matched_devices()
    mcomps = [(n, b) for n, b in boxes if any(d in matched for d in comps[n]["devices"])]
    if (eng.s.get("gen") or 0) >= 5:
        # from generation 5 also a component with a device that joins the two nets of a matched pair (an equalising switch between
        # the two halves): it is its own mirror image and belongs on the axis, or its wires to the two halves differ
        pn = [set(p) for p in D.matched_net_pairs()]
        from .design import terminals as _terms
        joins = lambda dv: dv in D.devices and any(len(p & set(_terms(D.devices[dv]).values())) == 2 for p in pn)   # (a resistor's units are not devices)
        have = {n for n, _ in mcomps}
        mcomps += [(n, b) for n, b in boxes if n not in have and any(joins(d) for d in comps[n]["devices"])]
    centred, vonly = set(), False
    if (eng.s.get("gen") or 0) >= 5 and D.matched_net_pairs():
        from . import config as _C
        if _C.BALANCE:
            dp = [set(p) for p in D.matched_pairs()]
            centred = {n for n, _ in mcomps if any(p <= set(comps[n]["devices"]) for p in dp) or any(joins(d) for d in comps[n]["devices"])}
            vonly = True
    out["symmetry"] = symmetry_error(mcomps, centred, vonly)
    if centred:
        out["symmetry"]["must_stand_on_the_axis"] = sorted(centred)
    out["symmetry"]["components"] = [n for n, _ in mcomps]
    # wire-length estimate: half perimeter of the centres of the components on each net
    centre = {n: ((b[0] + b[2]) / 2, (b[1] + b[3]) / 2) for n, b in boxes}
    hp, shared, per_net = 0.0, {}, {}
    for net, info in D.nets.items():
        toks = {D.token_of(c.split(".")[0]) for c in info["connections"]}
        cs = sorted({assigned[t][0] for t in toks if t in assigned and assigned[t][0] in centre})
        if len(cs) > 1 and info["type"] != "supply":
            xs, ys = [centre[c][0] for c in cs], [centre[c][1] for c in cs]
            hp += max(xs) - min(xs) + max(ys) - min(ys)
            per_net[net] = {"spread_um": round(max(xs) - min(xs) + max(ys) - min(ys), 2), "components": cs, "class": info["type"]}
            for i, a in enumerate(cs):
                for b in cs[:i]:
                    shared.setdefault(tuple(sorted((a, b))), []).append(net)
    out["wirelength_estimate_um"] = round(hp, 2)
    out["longest_nets_um"] = dict(sorted(per_net.items(), key=lambda kv: -kv[1]["spread_um"])[:6])
    out["shared_nets"] = {f"{a}~{b}": v for (a, b), v in shared.items()}
    chan = []
    bd = dict(boxes)
    for (a, b), nets in shared.items():
        A, B = bd[a], bd[b]
        side = min(A[3], B[3]) - max(A[1], B[1]) > EPS and (B[0] - A[2] > -EPS or A[0] - B[2] > -EPS)
        if side:
            gap = max(B[0] - A[2], A[0] - B[2])
            chan.append({"a": a, "b": b, "gap_um": round(gap, 3), "nets": len(nets), "needed_um": round(min(0.8 * len(nets) + 0.6, 2.2), 2)})      # room for up to two columns; further nets cross by met4 jumper
    out["side_by_side_channels"] = chan
    noisy = set(D.notes.get("noisy_nets", []))
    if noisy:
        ncomp = [n for n, c in comps.items() if c.get("box") and any(net in noisy for d in c["devices"] for m_ in D.units[d]["members"]
                                                                     for net in terminals(D.devices[m_]).values())]
        scomp = [n for n, _ in mcomps if n not in ncomp]
        ds = [{"noisy": a, "sensitive": b, "distance_um": round(rect_gap(bd[a], bd[b]), 3)} for a in ncomp for b in scomp]
        out["noisy_to_sensitive"] = sorted(ds, key=lambda d: d["distance_um"])[:6]
    return out


def strip_load(eng, cnames=None):
    """What the MOS rows hang on every non-supply net, per device type and width:
    strips       diffusion strips on the net
    end_strips   strips with a finger on one side only (a row end or a diffusion break: the larger junction)
    dummy_gates  dummy gates beside the net's strips (each adds its gate-overlap capacitance and shares the junction)
    Two nets that should match need the same numbers. Returns {net: {"nfet w=1": {...}, ...}}."""
    D, out = eng.design, {}
    for cn in (cnames or [n for n, c in eng.s["components"].items() if c.get("box")]):
        g = eng.gen(cn)
        for st in g.get("strips") or []:
            n = st["net"]
            if D.net_type(n) == "supply":
                continue
            d = out.setdefault(n, {}).setdefault(f"{st['kind']} w={st['w']:g}", {"strips": 0, "end_strips": 0, "dummy_gates": 0})
            d["strips"] += 1
            d["end_strips"] += int(st["left"] is None or st["right"] is None)
            d["dummy_gates"] += int(st["left"] == "DUM") + int(st["right"] == "DUM")
    return out


def strip_balance(eng, cnames=None):
    """strip_load compared for every matched net pair of the design: rows of {nets, load of each, equal}. A pair is listed when
    at least one of its nets has a strip in the components looked at."""
    L, rows = strip_load(eng, cnames), []
    for a, b in eng.design.matched_net_pairs():
        if a not in L and b not in L:
            continue
        la, lb = L.get(a, {}), L.get(b, {})
        diff = {}
        for k in sorted(set(la) | set(lb)):
            for f in ("strips", "end_strips", "dummy_gates"):
                x, y = la.get(k, {}).get(f, 0), lb.get(k, {}).get(f, 0)
                if x != y:
                    diff[f"{k} {f}"] = {a: x, b: y}
        rows.append({"nets": [a, b], "load": {a: la, b: lb}, "equal": not diff, "differences": diff})
    return rows


def component(eng, cname):
    s, D = eng.s, eng.design
    comp = s["components"][cname]
    g = eng.gen(cname)
    w, h = g["size"]
    out = {"component": cname, "devices": comp["devices"], "kind": g["kind"], "body_net": g["body"], "style": eng.style(comp),
           "rows_bottom_to_top": [" ".join(r) for r in eng.oriented(comp["rows"], comp.get("orient", "R0"))],
           "size_um": [w, h], "orient": comp.get("orient", "R0"),
           "rings_inner_to_outer": [f"{r['type']}:{r['net']}" for r in comp["rings"]],
           "dummy_fingers": len(g["dummies"])}
    if comp.get("box"):
        b = comp["box"]
        out["box"] = dict(b)
        out["overflow_um"] = [round(max(0.0, w - b["w"]), 3), round(max(0.0, h - b["h"]), 3)]
        out["fill"] = round(w * h / (b["w"] * b["h"]), 3)
    pairs = [p for p in D.matched_pairs() if p[0] in comp["devices"] and p[1] in comp["devices"]]
    out["matched_pairs"] = matching_from_fingers(g["fingers"], pairs)
    out["unit_pitch_um"] = max(r.get("pitch", 0.0) for r in g["rows"])
    ys = sorted({round(f["y"], 3) for f in g["fingers"]})
    out["row_pitch_um"] = round(max((b - a for a, b in zip(ys, ys[1:])), default=0.0), 3)
    # the widest step between two neighbours of one row: two units that cannot share a diffusion (different nets on both sides)
    # stand one diffusion break apart, which is more than the pitch of fingers that do share one
    step = 0.0
    for y_ in ys:
        xs_ = sorted(f["x"] for f in g["fingers"] if round(f["y"], 3) == y_)
        step = max([step] + [b - a for a, b in zip(xs_, xs_[1:])])
    out["neighbour_pitch_um"] = round(step, 3)
    out["is_matched_component"] = bool(pairs)
    rows = eng.oriented(comp["rows"], comp.get("orient", "R0"))
    if out["matched_pairs"] and (s.get("gen") or 0) >= 5 and g["kind"] in ("nfet", "pfet"):
        # a MIRROR row (A A B B, A B A B): the row read backwards with the two devices swapped is the row itself. Both devices
        # then have the same neighbours and both nets the same strips; their centroids are half a row apart by construction
        mate = (eng.comp_pairing(comp) or {}).get("mate") or {}
        for p_ in out["matched_pairs"]:
            a_, b_ = p_["pair"]
            p_["mirror_row"] = bool(mate.get(a_) == b_ and all([mate.get(t_, t_) for t_ in r_[::-1]] == list(r_)
                                                                 for r_ in comp["rows"] if {a_, b_} & set(r_)))
    out["rows_without_end_dummies"] = [i for i, r in enumerate(rows) if not (r[0] == "DUM" and r[-1] == "DUM")]
    if g["kind"] in ("cap", "pnp") and len(rows) > 1:        # a grid: the first and last rows must be dummies as well (a full ring)
        out["dummy_ring_complete"] = (not out["rows_without_end_dummies"]) and all(t == "DUM" for t in rows[0] + rows[-1])
    first = comp["rings"][0] if comp["rings"] else None
    if g["kind"] == "pnp":
        out["tap_ring_ok"], out["tap_ring_required"] = True, "none (PNP cells carry their own rings)"
    else:
        want = "n" if g["kind"] == "pfet" else "p"
        out["tap_ring_ok"] = bool(first and first["type"] == want and first["net"] == g["body"])
        out["tap_ring_required"] = f"{want}:{g['body']}"
    if g["rings"] and g["diff_boxes"]:
        r0 = g["rings"][0]
        X0, Y0, X1, Y1 = r0["box"]
        m = (0.18 if r0["type"] == "n" else 0.0) + 0.41
        worst = 0.0
        for (a, b_, c, e) in g["diff_boxes"]:
            for i in range(21):
                for j in range(5):
                    x = a + (c - a) * i / 20
                    y = b_ + (e - b_) * j / 4
                    worst = max(worst, min(x - (X0 + m), (X1 - m) - x, y - (Y0 + m), (Y1 - m) - y))
        out["max_tap_distance_um"] = round(worst, 3)
    strips = {}
    for b in g["bars"]:
        if b["kind"] == "sd":
            strips[b["net"]] = strips.get(b["net"], 0) + b.get("n", 0)
    out["sd_strips_per_net"] = strips
    out["matched_net_strips"] = [{"nets": p, "strips": [strips.get(p[0], 0), strips.get(p[1], 0)]}
                                 for p in D.matched_net_pairs() if p[0] in strips or p[1] in strips]
    refs = [d for d in comp["devices"] if g["kind"] in ("nfet", "pfet") and D.devices[d]["G"] == D.devices[d]["D"]]
    if refs and len(comp["devices"]) > 1:
        act = [f for f in g["fingers"] if not f["dummy"]]
        cx = sum(f["x"] for f in act) / len(act)
        out["reference_device"] = []
        for d in refs:
            row = next(f["row"] for f in act if f["dev"] == d)
            rowf = [f for f in act if f["row"] == row]
            rcx = sum(f["x"] for f in rowf) / len(rowf)
            dx = sum(f["x"] for f in act if f["dev"] == d) / sum(1 for f in act if f["dev"] == d) - rcx
            pitch = next(r["pitch"] for r in g["rows"] if r["row"] == row)
            out["reference_device"].append({"device": d, "offset_from_row_centre_um": round(dx, 3), "finger_pitch_um": pitch})
    return out


# -------------------------------------------------------------------------------------------- routing
def _len(rect):
    w, h = rect[2] - rect[0], rect[3] - rect[1]
    return max(w, h) - min(w, h), min(w, h), ("H" if w >= h else "V")


def routing(eng):
    s, D = eng.s, eng.design
    con = eng.connectivity()
    nets = {}
    for net in sorted(D.nets):
        ws = [w for w in s["wires"] if w["net"] == net]
        vs = [v for v in s["vias"] if v["net"] == net]
        by_layer, R, wmin = {}, 0.0, None
        for w in ws:
            ln, wd, _ = _len(w["rect"])
            by_layer[w["layer"]] = round(by_layer.get(w["layer"], 0.0) + ln, 3)
            R += ln / wd * SHEET_R[w["layer"]]
            if w["kind"] == "wire":
                wmin = wd if wmin is None else min(wmin, wd)
        R += sum(VIA_R[v["type"]] for v in vs) / max(1, len(vs)) if vs else 0.0
        terms = eng.terminals(net)
        span = None
        if terms:
            ys = [(t["rect"][1] + t["rect"][3]) / 2 for t in terms]
            xs0, xs1 = max(t["rect"][0] for t in terms), min(t["rect"][2] for t in terms)
            span = (max(ys) - min(ys)) + max(0.0, xs0 - xs1)
        total = round(sum(by_layer.values()), 3)
        tracks = round(sum(t["rect"][2] - t["rect"][0] for t in terms), 3)
        nets[net] = {"type": D.net_type(net), "connected": con[net]["connected"], "islands": len(con[net]["islands"]),
                     "terminals": con[net]["terminals"], "length_um": total, "length_by_layer_um": by_layer,
                     "track_length_um": tracks, "total_length_um": round(total + tracks, 3),
                     "vias": len(vs), "min_width_um": wmin, "wire_R_ohm_est": round(R, 2),
                     "shortest_span_um": round(span, 3) if span is not None else None,
                     "detour_ratio": round(total / span, 2) if span and span > 0.5 else None,
                     "routes": sorted({w["route"] for w in ws})}
    out = {"nets": nets, "open_nets": sorted(n for n, v in con.items() if not v["connected"]),
           "pins_on_floating_wires": sorted(n for n, v in con.items() if v["pin_on_floating_wire"]),
           "unrouted_multi_terminal_nets": sorted(n for n, v in con.items() if len(v["islands"]) > 1 and not nets[n]["routes"]),
           "shorts": eng.shorts(), "dangling_routes": sorted({r for v in con.values() for r in v["dangling_routes"]})}
    pairs = []
    for a, b in D.matched_net_pairs():
        la, lb = nets[a]["total_length_um"], nets[b]["total_length_um"]
        routed = bool(nets[a]["routes"]) and bool(nets[b]["routes"])
        if not nets[a]["routes"] and not nets[b]["routes"] and nets[a]["connected"] and nets[b]["connected"]:
            pairs.append({"nets": [a, b], "total_length_um": [la, lb], "length_diff_pct": None, "no_routing_needed": True,
                          "parts_um": [{"met2_tracks": nets[n]["track_length_um"]} for n in (a, b)], "vias": [0, 0]})
            continue
        rec = {"nets": [a, b], "total_length_um": [la, lb],
               "length_diff_pct": round(abs(la - lb) / max(1e-9, (la + lb) / 2) * 100, 2) if routed else None,
               "parts_um": [{"met2_tracks": nets[n]["track_length_um"], **nets[n]["length_by_layer_um"]} for n in (a, b)],
               "vias": [nets[a]["vias"], nets[b]["vias"]]}
        if routed and abs(la - lb) > 0.01:
            short = a if la < lb else b
            cols = [w for w in s["wires"] if w["net"] == short and w["layer"] == "met3" and w["kind"] == "wire"]
            if cols:
                c = max(cols, key=lambda w: w["rect"][3] - w["rect"][1])
                rec["to_equalise"] = {"shorter_net": short, "add_um": round(abs(la - lb), 2), "its_column": c["route"],
                                      "column_x": round((c["rect"][0] + c["rect"][2]) / 2, 3),
                                      "column_y": [round(c["rect"][1] + (c["rect"][2] - c["rect"][0]) / 2, 3), round(c["rect"][3] - (c["rect"][2] - c["rect"][0]) / 2, 3)]}
        pairs.append(rec)
    out["matched_net_pairs"] = pairs
    placed = eng.placed_all()
    matched = D.matched_devices()
    # metal over matched devices (RT-06). A net that does NOT belong to the component must not cross it at all; the component's
    # own nets may (the shortest way to its own devices), as long as they cover the matched devices equally (eng.cover_balance)
    over, own = [], []
    for cn, g in placed.items():
        if g["kind"] not in ("nfet", "pfet") or not any(d in matched for d in s["components"][cn]["devices"]):
            continue
        mine = eng.comp_nets(cn)
        for w in s["wires"]:
            if w["layer"] not in ("met3", "met4"):
                continue
            a = sum((o[2] - o[0]) * (o[3] - o[1]) for o in (overlap(tuple(w["rect"]), db) for db in g["active_boxes"]) if o)
            if a > 1e-4:
                (own if w["net"] in mine else over).append(
                    {"route": w["route"], "net": w["net"], "layer": w["layer"], "component": cn, "area_um2": round(a, 3),
                     "wire_x_um": [w["rect"][0], w["rect"][2]], "wire_y_um": [w["rect"][1], w["rect"][3]],
                     "matched_devices_x_um": [round(min(d[0] for d in g["active_boxes"]), 3), round(max(d[2] for d in g["active_boxes"]), 3)]})
    out["metal_over_matched_devices"] = over
    out["metal_over_matched_area_um2"] = round(sum(o["area_um2"] for o in over), 3)
    out["own_metal_over_matched_devices"] = own
    out["own_metal_over_matched_area_um2"] = round(sum(o["area_um2"] for o in own), 3)
    out["unequal_cover_of_matched_devices"] = eng.cover_balance(tol_pct=_rt06_tol()) if own else []
    # a wire that lies along metal of the other class on another layer: an aggressor (clocked / noisy) net over or under a track
    # or wire of a sensitive net (reported with RT-10; the measured coupling is RT-21 / RT-22)
    cross = []
    for w in s["wires"]:
        if w["kind"] != "wire" or w["layer"] not in ("met2", "met3", "met4") or w.get("strap") or eng.net_class(w["net"]) != "aggressor":
            continue
        for c_ in eng.crossing_conflicts(w["net"], w["rect"], w["layer"]):
            cross.append({"net": w["net"], "route": w["route"], "layer": w["layer"], "lies_along": c_["net"], "on": c_["layer"], "run_um": c_["run_um"]})
    cross.sort(key=lambda c_: -c_["run_um"])
    out["broadside_runs_of_the_other_class"] = cross[:10]
    par = []
    sens = {n for n, i in D.nets.items() if i["sensitive"] or i["type"] in ("differential_pair", "bias")}
    W = [w for w in s["wires"] if w["kind"] == "wire"]
    for i, a in enumerate(W):
        for b in W[:i]:
            if a["layer"] != b["layer"] or a["net"] == b["net"] or not ({a["net"], b["net"]} & sens):
                continue
            if "supply" in (D.net_type(a["net"]), D.net_type(b["net"])):
                continue                                             # a supply wire next to a signal is a shield
            if [a["net"], b["net"]] in D.matched_net_pairs() or [b["net"], a["net"]] in D.matched_net_pairs():
                continue                                             # a matched pair may run together
            la, _, da = _len(a["rect"])
            lb, _, db = _len(b["rect"])
            if da != db:
                continue
            k = 1 if da == "V" else 0
            run = min(a["rect"][k + 2], b["rect"][k + 2]) - max(a["rect"][k], b["rect"][k])
            j = 1 - k
            gap = max(b["rect"][j] - a["rect"][j + 2], a["rect"][j] - b["rect"][j + 2])
            if run > 0.5 and 0 <= gap < 1.0:
                par.append({"nets": [a["net"], b["net"]], "layer": a["layer"], "run_um": round(run, 2), "gap_um": round(gap, 3)})
    par.sort(key=lambda p: -p["run_um"])
    out["parallel_runs"] = par[:10]
    out["longest_parallel_run_um"] = par[0]["run_um"] if par else 0.0
    bb = eng.layout_bbox()
    pins = []
    for p in s["pins"]:
        d = min(p["x"] - bb[0], bb[2] - p["x"], p["y"] - bb[1], bb[3] - p["y"])
        pins.append({"net": p["net"], "layer": p["layer"], "at_um": [p["x"], p["y"]], "distance_to_edge_um": round(d, 3)})
    out["pins"] = pins
    out["unlabelled_pins"] = [p for p in D.pins if p not in {x["net"] for x in s["pins"]}]
    sup = {}
    for n in D.notes.get("supply_nets", []):
        ws = [min(w["rect"][2] - w["rect"][0], w["rect"][3] - w["rect"][1]) for w in s["wires"]
              if w["net"] == n and w["kind"] == "wire" and w["layer"] in ("met3", "met4")]
        sup[n] = round(min(ws), 3) if ws else None
    out["supply_trunk_min_width_um"] = sup
    wrong = 0.0
    for w in W:
        ln, _, d = _len(w["rect"])
        pref = {"met2": "H", "met3": "V", "met4": "H", "met5": "H"}[w["layer"]]
        if d != pref and ln > 0.5:
            wrong += ln
    out["wrong_direction_length_um"] = round(wrong, 2)
    order, seen = [], set()
    for w in s["wires"]:
        if w["net"] not in seen:
            seen.add(w["net"])
            order.append({"net": w["net"], "type": D.net_type(w["net"])})
    out["routing_order"] = order
    if bb:
        Wd, Ht = bb[2] - bb[0], bb[3] - bb[1]
        content = sum(g["size"][0] * g["size"][1] for g in placed.values())
        out["final"] = {"bbox_um": [round(v, 3) for v in bb], "width_um": round(Wd, 3), "height_um": round(Ht, 3),
                        "area_um2": round(Wd * Ht, 2), "aspect_ratio": round(Wd / Ht, 3), "utilization": round(content / (Wd * Ht), 3)}
        out["total_wire_length_um"] = round(sum(v["length_um"] for v in nets.values()), 2)
        out["total_vias"] = len(s["vias"])
        out["layers_used"] = sorted({w["layer"] for w in s["wires"]})
    return out
