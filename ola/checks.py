"""Deterministic rule checks: every checkable principle becomes PASS / FAIL with its measured value.

Both agents call this through `check_rules`. The reviewer cites these rule IDs; the orchestrator also uses
the hard rules as a gate, so a review cannot pass while a hard rule fails ("without objective numbers, a
small model tends to approve everything").
"""
import json, os, re

from . import config as C
from . import metrics as M

_RULES = None


def rules():
    global _RULES
    if _RULES is None:
        _RULES = {k: v for k, v in json.load(open(os.path.join(C.PRINCIPLES_DIR, "rules.json"))).items() if not k.startswith("_")}
    return _RULES


def _r(rid, ok, measured, threshold, obj=None, fix=None, na=False, severity=None):
    R = rules()[rid]
    sev = severity or R["severity"]
    status = "N/A" if na else ("PASS" if ok else ("FAIL" if sev == "hard" else "WARN"))
    out = {"id": rid, "severity": sev, "status": status, "rule": R["title"], "measured": measured, "threshold": threshold}
    if obj is not None:
        out["object"] = obj
    if fix and status in ("FAIL", "WARN"):
        out["fix"] = fix
    return out


# ------------------------------------------------------------------------------------------- floorplan
def outside_labels(eng):
    """How the layout follows the labels given from outside (constraints.py): per labelled group, one component per device type,
    dummies at both ends of every row, a guard ring, the matching pattern, and for shielding a ring plus distance to clocked
    components. None when the design has no such labels. Works on a block, a cell, or the assembled top level."""
    D = eng.design
    groups = D.notes.get("outside_groups") or []
    if not groups:
        return None
    gap_min = rules().get("FP-17", {}).get("min_shield_gap_um", 2.0)
    comp_of = {x: cn for cn, c in eng.s["components"].items() for x in c["devices"]}
    placed = {cn: c["box"] for cn, c in eng.s["components"].items() if c.get("box")}
    clk = lambda cn: any(D.net_type(D.devices[x][t]) == "clock" for x in eng.s["components"][cn]["devices"] if x in D.devices
                         for t in ("G", "D") if D.devices[x]["type"] in ("nfet", "pfet") and D.devices[x].get(t) in D.nets)
    bad, ok_n = [], 0
    for g in groups:
        ds = [x for x in g["devices"] if x in D.units or x in D.devices]
        pr = []
        miss = [x for x in ds if x not in comp_of]
        if miss:
            pr.append(f"not in any component yet: {miss[:4]}")
        comps = sorted({comp_of[x] for x in ds if x in comp_of})
        # "one component" can only be asked of devices the engine can draw in one component: same type and body net, and for
        # capacitors the same top-plate net and unit size (a group of capacitors on different nodes is several components)
        def together(x):
            u = D.units.get(x) or {}
            t_ = (D.devices.get(x) or u).get("type", "?")
            return (t_, str(u.get("top")), str(u.get("size"))) if t_ == "cap" else (t_, str(u.get("body")))
        by_type = {}
        for x in ds:
            if x in comp_of:
                by_type.setdefault(together(x), set()).add(comp_of[x])
        if (g["match"] or g["dummies"] or g["ring"] or g["pattern"]) and any(len(v) > 1 for v in by_type.values()):
            pr.append("the devices of one type must be ONE component, are in " + str({k[0]: sorted(v) for k, v in by_type.items() if len(v) > 1}))
        for cn in comps:
            c = eng.s["components"][cn]
            mine = [x for x in ds if comp_of.get(x) == cn]
            if g["dummies"] and c.get("cmos"):
                pr.append(f"{cn}: the label asks for dummies, and a stage cell has none: build these devices with create_component (one per type) "
                          "or make_stages(..., cell=false), then make_array(component, dummies=true)")
            elif g["dummies"] and not all(len(r_) >= 3 and r_[0] == "DUM" and r_[-1] == "DUM" for r_ in c["rows"]):
                pr.append(f"{cn}: the label asks for dummies; a dummy at both ends of every row is missing")
            if (g["ring"] or g["shield"]) and not c.get("rings"):
                pr.append(f"{cn}: the label asks for a guard ring; the component has none")
            if g["pattern"] and len(mine) >= 2:
                pos = {}
                for r_i, r_ in enumerate(c["rows"]):
                    for k_, t_ in enumerate(r_):
                        if t_ in mine:
                            pos.setdefault(t_, []).append((k_, r_i))
                sw_ = {mine[0]: mine[1], mine[1]: mine[0]} if len(mine) == 2 else {}
                # a pair drawn as a MIRROR IMAGE (A A B B, generation 5) serves what a matching label is for: both devices have
                # the same surroundings and both nets the same strips and dummies (rule PL-11 measures it)
                mirror_ = bool(sw_) and (eng.s.get("gen") or 0) >= 5 and all([sw_.get(t_, t_) for t_ in r_[::-1]] == list(r_) for r_ in c["rows"] if set(r_) & set(mine))
                if all(len(v) == 1 for v in pos.values()) or mirror_:
                    pass                                      # one finger each: neither pattern can be drawn; side by side is all there is
                elif g["pattern"] == "interdigitated":
                    # as interdigitated as the finger counts allow: in a 1 : 4 : 16 mirror fingers of the largest device must
                    # stand side by side; a run is wrong only when it is longer than the other fingers of the row can break up
                    bad_ = None
                    for r_ in c["rows"]:
                        act_ = [t_ for t_ in r_ if t_ != "DUM"]
                        for t_ in set(act_) & set(mine):
                            n_t = act_.count(t_)
                            allow = -(-n_t // (len(act_) - n_t + 1))
                            run = best_ = 0
                            for x_ in act_:
                                run = run + 1 if x_ == t_ else 0
                                best_ = max(best_, run)
                            if best_ > allow:
                                bad_ = (t_, best_, allow)
                    if bad_:
                        pr.append(f"{cn}: the label asks for an interdigitated pattern; {bad_[1]} fingers of {bad_[0]} stand side by side "
                                  f"where the other fingers of the row could break them into runs of {bad_[2]}")
                else:
                    cen = {t_: (sum(p_[0] for p_ in v) / len(v), sum(p_[1] for p_ in v) / len(v)) for t_, v in pos.items()}
                    cx, cy = sum(v[0] for v in cen.values()) / len(cen), sum(v[1] for v in cen.values()) / len(cen)
                    off = max(max(abs(v[0] - cx), abs(v[1] - cy)) for v in cen.values())
                    if off > 0.26:
                        pr.append(f"{cn}: the label asks for a common centroid; the centroids of the devices are {round(off, 2)} finger pitches apart")
            if g["shield"] and cn in placed and not clk(cn):
                b0 = placed[cn]
                for o, b1 in placed.items():
                    if o == cn or o in comps or not clk(o):
                        continue
                    gp = max(b1["x"] - (b0["x"] + b0["w"]), b0["x"] - (b1["x"] + b1["w"]), b1["y"] - (b0["y"] + b0["h"]), b0["y"] - (b1["y"] + b1["h"]))
                    if gp < gap_min:
                        pr.append(f"{cn}: the label asks for shielding / distance; clocked component {o} is {round(max(gp, 0.0), 2)} um away (need {gap_min})")
                        break
        if pr:
            bad.append({"group": g["tag"], "kind": g["kind"], "devices": ds[:6], "problems": pr[:4]})
        else:
            ok_n += 1
    return {"groups_labelled_from_outside": len(groups), "followed": ok_n, "not_followed": bad[:12], "not_followed_count": len(bad)}


def floorplan(eng):
    R = rules()
    m = M.floorplan(eng)
    out = []
    bad = len(m["unassigned_devices"]) + len(m["components_without_box"]) + len(m["devices_in_several_components"])
    out.append(_r("FP-01", bad == 0, {"unassigned_devices": m["unassigned_devices"], "components_without_box": m["components_without_box"],
                                       "devices_in_several_components": m["devices_in_several_components"]}, "all 0",
                  fix="create_component for the unassigned devices; set_box for components without a box"))
    out.append(_r("FP-15", not m["pins_without_terminal"], {"pins_without_terminal": m["pins_without_terminal"]}, "0",
                  fix="these supply pins touch no device, so they exist only as a guard ring: add_guard_ring(component, 'p', net) puts a p+ "
                      "ring around a PMOS component (for VSS); add_guard_ring(component, 'nw', net) puts an n-well ring around an NMOS "
                      "component (for VDD)"))
    lab = outside_labels(eng)
    if lab is not None and "FP-17" in R:
        out.append(_r("FP-17", not lab["not_followed"], lab, "every label followed",
                      fix="one component per device type of a group (create_component with exactly those devices); make_array(component, pattern=..., "
                          "dummies=true) or add_dummy(component) for pattern and dummies; add_tap(component) or add_guard_ring(component, type, net) "
                          "for the ring; for shielding also move the component away from the clocked ones (arrange / set_box)"))
    if "FP-16" in R:                                       # dummy capacitor units on a net of a feedback loop: their stray capacitance
        D, loop, rows = eng.design, None, []
        for cn, c in eng.s["components"].items():
            nd = sum(t == "DUM" for row in c.get("rows", []) for t in row)
            u = D.units.get(c["devices"][0]) if c.get("devices") else None
            if not nd or not u or u.get("type") != "cap":
                continue
            loop = all_loop_nets(D) if loop is None else loop
            if u["top"] in loop:
                stray = round(nd * 0.11 * 4 * (u["size"][0] + 0.4), 1)             # measured: 0.8 fF for a 1.42 um unit (plate perimeter 7.3 um)
                dev = round(max(device_load_fF(D, u["top"]), 0.5), 1)
                rows.append({"component": cn, "net": u["top"], "dummy_units": nd, "real_units": sum(t != "DUM" for row in c["rows"] for t in row),
                             "stray_fF_about": stray, "device_C_fF": dev, "ratio": round(stray / dev, 2)})
        bad = [x for x in rows if x["ratio"] > R["FP-16"]["max_stray_over_device"]]
        if rows:
            out.append(_r("FP-16", not bad, {"capacitor_dummies_on_loop_nets": rows}, f"stray capacitance of the dummies <= {R['FP-16']['max_stray_over_device']} x "
                          "the device capacitance of the net",
                          fix="this net is on a feedback loop (an oscillator node): every dummy unit adds its plate's stray capacitance to it. Use the "
                              "array without dummies, or with one at each row end only: make_array(component, n_rows=1, dummies=false)"))
    out.append(_r("FP-02", not m["matched_pairs_split"], m["matched_pairs_split"], "no matched pair split",
                  fix="put both devices of each matched pair into the same component"))
    pad, miss = [], []
    matched = eng.design.matched_devices()
    for n, c in m["components"].items():
        if c.get("padding_pct", 0) > R["FP-03"]["max_padding_pct"]:
            pad.append({"component": n, "padding_pct": c["padding_pct"], "trial_size_um": c["trial_size_um"]})
        need_dum = any(d in matched for d in c["devices"]) and c["type"] != "pnp"
        if (need_dum and not c["has_end_dummies"]) or (not c["rings"] and c["type"] != "pnp"):
            miss.append({"component": n, "end_dummies": c["has_end_dummies"], "rings": c["rings"]})
    out.append(_r("FP-03", not pad and not miss, {"padded_boxes": pad, "trial_incomplete": miss},
                  f"padding <= {R['FP-03']['max_padding_pct']} %, trial has end dummies (matched components) and a tap ring",
                  fix="; ".join(
                      [f"{x['component']}: " + " and ".join(
                          ([] if x["end_dummies"] or not any(d in matched for d in m["components"][x["component"]]["devices"])
                           or m["components"][x["component"]]["type"] == "pnp" else [f"add_dummy('{x['component']}') (matched devices need end dummies)"])
                          + ([] if x["rings"] else [f"add_tap('{x['component']}') (it has no tap ring)"])) for x in miss]
                      + [f"{x['component']}: its box is larger than the array; call arrange(...) again or set_box without w/h" for x in pad])
                  or "add the missing dummies / tap rings, then arrange again"))
    if "utilization" not in m:
        return out + [_r(k, False, "no component has a box yet", "-", fix="set_box for every component")
                      for k in ("FP-04", "FP-05", "FP-06", "FP-07", "FP-08")]
    # A design with matched NET pairs is drawn about ONE axis (FP-08 below is exact for it): every matched component centred on that
    # axis, one above the other, is the floorplan that can be routed as a mirror image. Such a stack is tall and its components
    # differ in width, so the limits on shape and fill are wider for it: symmetry comes before compactness there.
    exact = C.BALANCE and (eng.s.get("gen") or 0) >= 5 and bool(eng.design.matched_net_pairs())
    if exact:
        R = {**R, "FP-04": {**R["FP-04"], "min_utilization": float(R["FP-04"].get("min_utilization_matched_nets", 0.4))},
             "FP-05": {**R["FP-05"], "aspect_min": float(R["FP-05"].get("aspect_min_matched_nets", 0.15))}}
    out.append(_r("FP-04", m["utilization"] >= R["FP-04"]["min_utilization"], m["utilization"], f">= {R['FP-04']['min_utilization']}",
                  obj={"bbox_um": m["bbox_um"], "area_um2": m["area_um2"]},
                  fix="call arrange_options: it searches shapes and arrangements together and lists the most compact floorplans that pass the hard "
                      "rules; arrange_options(apply=1) puts the best one in place in one step"))
    ar = m["aspect_ratio_with_channel"]
    out.append(_r("FP-05", R["FP-05"]["aspect_min"] <= ar <= R["FP-05"]["aspect_max"],
                  {"aspect_ratio_with_routing_channel": ar, "aspect_ratio_boxes_only": m["aspect_ratio"]},
                  f"{R['FP-05']['aspect_min']} .. {R['FP-05']['aspect_max']} (W + channel) / H",
                  obj={"width_um": m["width_um"], "height_um": m["height_um"], "routing_channel": m["routing_channel_estimate"]},
                  fix=("too wide: stack components vertically, or give a wide component more rows (make_array n_rows=2)" if ar > 1 else
                       "too tall: put components side by side or use fewer rows")))
    out.append(_r("FP-06", not m["box_conflicts"], m["box_conflicts"], "0 conflicts",
                  fix="move one of the two boxes; keep 1.27 um between n-wells and 0.30 um otherwise"))
    off = max(abs(m["bbox_um"][0]), abs(m["bbox_um"][1]))
    out.append(_r("FP-07", off <= R["FP-07"]["max_origin_offset_um"] and min(m["bbox_um"][:2]) >= -1e-6, {"bbox_lower_left_um": m["bbox_um"][:2]},
                  f"within {R['FP-07']['max_origin_offset_um']} um of (0, 0), not negative",
                  fix="shift all boxes so the lower-left corner of the layout is at (0, 0)"))
    sym = m["symmetry"]
    # A design with matched NET pairs is routed as a mirror image about the axis of these components (auto_route, generation 5):
    # a component 0.3 um off that axis has its two nets 0.6 um nearer to one column than to the other. So the axis is exact there.
    lim8 = float(R["FP-08"].get("max_symmetry_error_um_matched_nets", 0.02)) if exact else R["FP-08"]["max_symmetry_error_um"]
    out.append(_r("FP-08", sym["error_um"] <= lim8, sym, f"<= {lim8} um",
                  fix="arrange(rows=[[A], [B], [C]]) stacks the components centred on one vertical axis; a row with two components is only symmetric if both have the same size"
                      + (f". In this design the matched nets are routed as mirror images about that axis, so it must be exact: "
                         f"align(components={sym.get('components')}, axis='x') puts them on one axis" if exact else "")))
    tight = [c for c in m["side_by_side_channels"] if c["gap_um"] < c["needed_um"]]
    out.append(_r("FP-09", not tight, m["side_by_side_channels"], "side-by-side neighbours that share nets: a channel of 0.8 um per shared net + 0.6 um, at most 2.2 um (arrange does this by itself)",
                  fix="widen the gap between these two components, or stack them vertically and route in a side channel"))
    out.append({"id": "FP-10", "severity": "soft", "status": "INFO", "rule": R["FP-10"]["title"],
                "measured": {"wirelength_estimate_um": m["wirelength_estimate_um"], "longest_nets_um": m.get("longest_nets_um"),
                             "shared_nets": m["shared_nets"]}, "threshold": "reported"})
    D = eng.design
    matched = D.matched_devices()
    idle = []
    for n, c in eng.s["components"].items():
        kind = D.units[c["devices"][0]]["type"]
        ndum = sum(t == "DUM" for r in c["rows"] for t in r)
        nact = sum(t != "DUM" for r in c["rows"] for t in r)
        if kind in ("res", "cap") and ndum and not any(d in matched for d in c["devices"]) and not (kind == "res" and nact < 2):
            idle.append({"component": n, "type": kind, "dummy_units": ndum, "real_units": nact})
    out.append(_r("FP-12", not idle, {"unmatched_passives_with_dummies": idle}, "0 (dummies only around matched passives)",
                  fix="make_array(component, dummies=false); shape_options(component) lists every shape with its size"))
    if "FP-18" in R:                                             # the shape of the device that carries a load current
        T, rows = R["FP-18"], []
        for n, c in eng.s["components"].items():
            try:
                est = eng.current_path_estimate(n)
            except Exception:
                est = None
            for net, e in (est or {}).items():
                over = e.get("wire_drop_mV") is not None and e["wire_drop_mV"] > T["ok_drop_mV"] and e["wire_ohm"] > T["max_times_best"] * e["best_wire_ohm"]
                rows.append({"component": n, "net": net, "size_um": list(eng.size(n)), **e, "over": bool(over)})
        if rows:
            bad = [x for x in rows if x["over"]]
            out.append(_r("FP-18", not bad, rows, f"stripes + trunk <= {T['max_times_best']} x the best row count of this component, or a drop <= {T['ok_drop_mV']} mV",
                          fix="the current straps run along the HEIGHT of the rows and their trunk along the WIDTH: a tall narrow array has long stripes, "
                              "a wide flat one a long trunk. " + "; ".join(sorted({f"make_array('{x['component']}', n_rows={x['best_rows']})" for x in bad}))
                              + " gives the shortest path (shape_options(component) lists the row counts with their current_path_ohm)"))
    if "noisy_to_sensitive" in m:
        d = m["noisy_to_sensitive"]
        ok = all(x["distance_um"] >= R["FP-11"]["min_distance_um"] for x in d)
        out.append(_r("FP-11", ok, d, f">= {R['FP-11']['min_distance_um']} um", fix="move the clocked component away from the matched pair"))
    return out


# ------------------------------------------------------------------------------------------- placement
def centroid_limit(m, p, R=None):
    """Rule PL-01, the largest distance allowed between the centroids of one matched pair `p` of the component metrics `m`.

    - the common limit (0.5 um);
    - both devices with an odd unit count can never share a centroid: the distance of two NEIGHBOURING units, side by side or
      one above the other. Neighbours that cannot share a diffusion stand a diffusion break apart, more than the finger pitch
      (seen 2026-12-02: two one-finger devices of a latch, 1.0 um apart at a pitch of 0.49 um, failed a rule nothing could
      meet; the worker spent 40 minutes on arrangements for it);
    - a mirror row (generation 5): the two devices are mirror images about the centre of the row, which is what makes the two
      nets equal (PL-11), and their centroids are half a row apart by construction; allowed up to max_mirror_row_offset_um."""
    R = R or rules()
    T = R["PL-01"]["max_centroid_offset_um"]
    lim = T
    if p.get("both_odd"):
        lim = max(lim, max(m["unit_pitch_um"], m.get("row_pitch_um", 0.0), m.get("neighbour_pitch_um", 0.0)) + 0.01)
    if p.get("mirror_row"):
        lim = max(lim, float(R["PL-01"].get("max_mirror_row_offset_um", 2.0)))
    return lim


def placement(eng, cname, drc=None):
    R = rules()
    m = M.component(eng, cname)
    out = []
    T = R["PL-01"]["max_centroid_offset_um"]
    if m["matched_pairs"]:
        # two devices that both have an odd unit count can never share a centroid: for them the limit is one unit pitch
        # (side by side: the unit pitch of the row; one above the other: the pitch between rows)
        lim = lambda p: centroid_limit(m, p, R)
        ok = all(max(abs(p["centroid_dx_um"]), abs(p["centroid_dy_um"])) <= lim(p) for p in m["matched_pairs"])
        TM = float(R["PL-01"].get("max_mirror_row_offset_um", 2.0))
        out.append(_r("PL-01", ok, [{"pair": p["pair"], "units": p["fingers"], "dx_um": p["centroid_dx_um"], "dy_um": p["centroid_dy_um"],
                                     "limit_um": round(lim(p), 3), **({"mirror_row": True} if p.get("mirror_row") else {})}
                                    for p in m["matched_pairs"]],
                      f"|dx|, |dy| <= {T} um (two neighbouring units if both devices have an odd unit count; {TM} um in a mirror row)", obj=cname,
                      fix="make every row a palindrome (make_array pattern='common_centroid', or rows like DUM A B B A DUM); "
                          "for 2 rows use A B B A over B A A B; a device with a single unit goes in the centre. A pair whose two nets must "
                          f"carry equal wire (PL-11) may stand as a mirror row instead (pattern='mirror', A A B B): accepted up to {TM} um "
                          "between the centroids; with more fingers take two rows, the second one reversed (pattern='mirror', n_rows=2)"))
        if m["kind"] == "pnp":
            out.append({"id": "PL-02", "severity": "hard", "status": "INFO", "rule": R["PL-02"]["title"], "object": cname,
                        "measured": {"rows_without_end_dummies": m["rows_without_end_dummies"], "dummy_ring_complete": m.get("dummy_ring_complete")},
                        "threshold": "optional for PNP cells (each has its own rings); a dummy ring equalises the neighbourhood at 2-3x the area"})
        else:
            out.append(_r("PL-02", not m["rows_without_end_dummies"], {"rows_without_end_dummies": m["rows_without_end_dummies"]},
                          "every row starts and ends with DUM", obj=cname, fix="add_dummy(component) or put DUM at both ends of each row"))
    else:
        out.append(_r("PL-01", True, "no matched pair in this component", "-", na=True))
        out.append(_r("PL-02", True, "no matched pair in this component", "-", na=True))
    td = m.get("max_tap_distance_um")
    ok = m["tap_ring_ok"] and (td is None or td <= R["PL-03"]["max_tap_distance_um"])
    out.append(_r("PL-03", ok, {"rings": m["rings_inner_to_outer"], "required_first_ring": m["tap_ring_required"], "max_tap_distance_um": td},
                  f"first ring = {m['tap_ring_required']}, tap distance <= {R['PL-03']['max_tap_distance_um']} um", obj=cname,
                  fix="add_tap(component) adds the required ring on the body net"))
    if "box" in m:
        ov = m["overflow_um"]
        out.append(_r("PL-04", ov == [0.0, 0.0] and m["fill"] >= R["PL-04"]["min_fill"], {"size_um": m["size_um"], "box": m["box"], "overflow_um": ov, "fill": m["fill"]},
                      f"overflow 0 and fill >= {R['PL-04']['min_fill']}", obj=cname,
                      fix="choose a pattern / row count whose size fits the box, or resize_box(component) if the floorplan must change"))
    if drc is not None:
        out.append(_r("PL-05", drc["count"] == 0, {"magic_drc_count": drc["count"], "violations": [
            {"rule_id": v["rule_id"], "rule_text": v["rule_text"], "count": v["count"], "at_um": v["locations_um"][:2]} for v in drc["violations"][:5]]},
            "0", obj=cname, fix="see the rule text and location of each violation; change the pattern or rings"))
    if m.get("reference_device"):
        worst = max(abs(x["offset_from_row_centre_um"]) / x["finger_pitch_um"] for x in m["reference_device"])
        out.append(_r("PL-07", worst <= R["PL-07"]["max_offset_pitches"], m["reference_device"], f"<= {R['PL-07']['max_offset_pitches']} finger pitch",
                      obj=cname, fix="pattern='center_ref' puts the diode-connected device in the middle"))
    if m["matched_net_strips"]:
        # reported only: equal strips (A A B B B B A A) and good dispersion (A B B A A B B A, PL-09) pull in opposite directions,
        # and the real effect is measured after routing as the extracted capacitance difference (RT-07)
        out.append({"id": "PL-08", "severity": "soft", "status": "INFO", "rule": R["PL-08"]["title"], "measured": m["matched_net_strips"],
                    "threshold": "reported (trade-off with PL-09; the extracted capacitance difference is checked in routing, RT-07)", "object": cname})
    equal = [p for p in m["matched_pairs"] if p["fingers"][0] == p["fingers"][1]]
    if equal:                                # 1:1 pairs only: in a ratioed mirror the reference sits in the middle (PL-07), which fixes the bowl term
        worst = max(abs(p["bowl_uV_per_mV_mm"]) for p in equal)
        out.append(_r("PL-09", worst <= R["PL-09"]["max_bowl_um"], [{"pair": p["pair"], "bowl": p["bowl_uV_per_mV_mm"]} for p in equal],
                      f"<= {R['PL-09']['max_bowl_um']}", obj=cname, fix="disperse the fingers more evenly (A B B A A B B A rather than A A B B B B A A)"))
    if C.BALANCE:
        r11 = strip_balance(eng, cname)
        if r11:
            out.append(r11)
    from .design import terminals
    D = eng.design
    sens = any(D.nets.get(net, {}).get("sensitive") for d in m["devices"] for x in D.units[d]["members"] for net in terminals(D.devices[x]).values())
    out.append({"id": "PL-10", "severity": "soft", "status": "INFO", "rule": R["PL-10"]["title"],
                "measured": {"has_sensitive_nets": bool(sens), "rings": m["rings_inner_to_outer"]}, "threshold": "reported", "object": cname})
    return out


def strip_balance(eng, cname):
    """PL-11: within one component, the two nets of a matched pair carry the same diffusion strips, the same end strips and the
    same number of dummy gates (per device type and width). None when the component holds no such pair.

    Why it is a rule of its own: the wire capacitance of two nets can agree to a per cent (RT-07) while one of them carries a
    dummy gate or a split diffusion the other has not; that load is in the devices, not in the extracted capacitors. On the
    StrongARM comparator it made 5 to 17 mV of input offset (results/comp_strongarm_debug.md)."""
    rows = [r for r in M.strip_balance(eng, [cname]) if all(r["load"][n] for n in r["nets"])]
    if not rows:
        return None
    bad = [r for r in rows if not r["equal"]]
    comp = eng.s["components"][cname]
    return _r("PL-11", not bad, [{"nets": r["nets"], "differences": r["differences"]} for r in bad] or
              [{"nets": r["nets"], "load": r["load"][r["nets"][0]]} for r in rows],
              "equal strips, end strips and dummy gates on both nets", obj=cname,
              fix="choose rows in which both devices meet the same neighbours. In one row A B B A the two A fingers stand alone beside "
                  "the dummies while the two B fingers share one strip: put a dummy in the middle (DUM A B DUM B A DUM), or use two "
                  "rows A B / B A, or A A B B if the centroid rule allows it. make_array(component, rows=[[...], ...]) takes such rows "
                  "(tokens: device names and DUM, bottom row first); "
                  f"rows now: {[' '.join(r_) for r_ in comp['rows']]}")


def _coupling(extract):
    """(wire capacitance per net, function coupling(a, b)) from the extracted C netlist, or (None, None)."""
    pex = ((extract or {}).get("files") or {}).get("pex")
    if not pex or not os.path.exists(pex):
        return None, None
    from .engine import net_caps
    Cn, pair = net_caps(pex)
    return Cn, (lambda x, y: pair.get((x, y), 0.0) + pair.get((y, x), 0.0))


def _noisy(D):
    return sorted({n for n in D.nets if D.net_type(n) == "clock"} | set(D.notes.get("noisy_nets") or []))


def _switched(D):
    """The nets a clocked or noisy net switches: on the source or drain of a transistor whose gate it drives, not a supply, not
    one net of a matched pair. A tail node of a dynamic comparator is the usual one: it swings from rail to rail at every
    clock edge although no clock is connected to it by a wire."""
    from .design import terminals
    noisy = set(_noisy(D))
    inpair = {n for p in D.matched_net_pairs() for n in p}
    out = set()
    for dv in D.devices.values():
        t = terminals(dv)
        if t.get("G") in noisy:
            out |= {t.get(k) for k in ("D", "S")}
    return sorted(n for n in out if n and n in D.nets and n not in noisy and n not in inpair and D.net_type(n) != "supply")


def _unreset(D):
    """The nets nothing ties to a supply or a pin: every device on them leads to another internal net (the nodes inside a
    transistor stack, e.g. between an input device and its cascode). No clock phase resets them; they keep what the last cycle
    left, and after start-up they hold another voltage than in every later period. A matched pair that couples unequally to
    such a net has an error that depends on that history: the offset trim cancels it for the steady state only
    (2026-12-02, comp_cascode_double_tail: 0.116 fF more from one first-stage output to the node under the cascode; offset
    trimmed to -0.004 mV, but the first decision after start-up turned over at -2.1 mV and the held-input check lost it)."""
    from .design import terminals
    fixed = {n for n in D.nets if D.net_type(n) == "supply"} | set(D.pins)
    tied = set(fixed)
    for dv in D.devices.values():
        t = terminals(dv)
        ch = [t.get("D"), t.get("S")] if "G" in t else list(t.values())
        if any(x in fixed for x in ch):
            tied |= {x for x in ch if x}
    return sorted(n for n in D.nets if n not in tied)


def aggressor_balance(eng, extract):
    """RT-21: the two nets of a matched pair couple equally to every aggressor (extracted capacitors). It applies to every design
    with a matched net pair: the aggressors are its clocked or noisy nets and the nets those switch (_switched: tail nodes),
    and when it has none, every other signal net (a pair in an amplifier is disturbed by whatever swings beside one of its
    nets). None when the design has no matched pair.
    The limit is absolute (max_diff_fF) or a share of the pair's own wire capacitance, whichever is larger.
    Seen 2026-12-02 (comp_double_tail): the rule looked at the clock only and passed a layout whose two tail nets coupled
    0.7 fF more to one output than to the other; the comparator was wrong at every input below 10 mV."""
    R, D = rules()["RT-21"], eng.design
    pairs = D.matched_net_pairs()
    Cn, cc = _coupling(extract)
    if not pairs or Cn is None:
        return None
    noisy = _noisy(D)
    if noisy:
        noisy = noisy + [n for n in _switched(D) if n not in noisy]
    mir = {a: b for a, b in pairs} | {b: a for a, b in pairs}
    inpair = set(mir)
    others = noisy or [n for n in D.nets if D.net_type(n) != "supply" and n not in inpair]
    rows, bad = [], []
    for a, b in pairs:
        lim = max(R["max_diff_fF"], R["max_diff_pct_of_net_C"] / 100 * (Cn.get(a, 0.0) + Cn.get(b, 0.0)) / 2)
        for n in others:
            if n in (a, b):
                continue
            ca, cb = cc(a, n), cc(b, mir.get(n, n))        # an aggressor that is itself one net of a pair is compared with its partner
            if ca == 0.0 and cb == 0.0:
                continue
            row = {"nets": [a, b], "to": n if mir.get(n, n) == n else f"{n} / {mir[n]}", "C_fF": [round(ca, 3), round(cb, 3)],
                   "difference_fF": round(abs(ca - cb), 3), "limit_fF": round(lim, 3)}
            rows.append(row)
            if abs(ca - cb) > lim:
                bad.append(row)
    if not rows:
        return _r("RT-21", True, "no coupling between a matched pair and an aggressor net was extracted", "-")
    kind = "clocked or noisy nets and the nets they switch" if noisy else "the other signal nets (this design has no clocked net: reported as a warning)"
    # hard against clocked nets (measured: 0.7 fF of difference made 8 mV of comparator offset); against ordinary signal nets a
    # warning: part of such a difference belongs to the circuit (one input of an OTA sits beside the output, the other beside the mirror)
    return _r("RT-21", not bad, sorted(bad, key=lambda r: -r["difference_fF"])[:6] or sorted(rows, key=lambda r: -r["difference_fF"])[:4],
              f"difference <= max({R['max_diff_fF']} fF, {R['max_diff_pct_of_net_C']} % of the pair's wire capacitance); aggressors: {kind}",
              severity=None if noisy else "soft",
              fix="a wire runs closer to (or longer beside, or over) one net of the pair than the other. Route the pair mirror-symmetric about that "
                  "wire, or move it away from both; get_parasitics(net) lists what each net couples to. A net drawn by hand (route) or on one "
                  "side (auto_route with side=... or symmetric=false) is the usual cause: clear_routes(net) and auto_route(nets=[net]) draws "
                  "it on the mirror axis or as a column with its twin on the other side")


def clock_into_sensitive(eng, extract):
    """RT-22 (soft): how much a clocked or noisy net couples into a sensitive net. It applies to every design that has both kinds
    of net, with or without a matched pair (the bias net of a mirror beside a clock, the control voltage of an oscillator).
    None when the design has no clocked net or no sensitive net."""
    R, D = rules()["RT-22"], eng.design
    noisy = _noisy(D)
    sens = [n for n in D.nets if D.nets[n].get("sensitive") and n not in noisy and D.net_type(n) != "supply"]
    Cn, cc = _coupling(extract)
    if not noisy or not sens or Cn is None:
        return None
    rows = []
    for s_ in sens:
        lim = max(R["max_fF"], R["max_pct_of_net_C"] / 100 * Cn.get(s_, 0.0))
        for n in noisy:
            c = cc(s_, n)
            if c > 0:
                rows.append({"sensitive": s_, "aggressor": n, "C_fF": round(c, 3), "limit_fF": round(lim, 3), "over": c > lim})
    bad = [r for r in rows if r["over"]]
    return _r("RT-22", not bad, sorted(bad, key=lambda r: -r["C_fF"])[:6] or sorted(rows, key=lambda r: -r["C_fF"])[:3] or "no such coupling extracted",
              f"<= max({R['max_fF']} fF, {R['max_pct_of_net_C']} % of the sensitive net's wire capacitance)",
              fix="keep the clocked wire away from the sensitive one: another channel, another layer with a supply wire between, or a shorter run side by side")


# ------------------------------------------------------------------------------------------- routing
def routing(eng, drc=None, lvs=None, extract=None):
    R = rules()
    m = M.routing(eng)
    out = []
    out.append(_r("RT-01", not m["open_nets"] and not m["shorts"],
                  {"open_nets": {n: eng.connectivity(n)["islands"] for n in m["open_nets"]}, "shorts": m["shorts"][:5],
                   "wires_not_attached_to_their_net": m["dangling_routes"], "pins_on_floating_wires": m["pins_on_floating_wires"]},
                  "0 open nets, 0 shorts, 0 floating wires",
                  fix="route each open net so that all its terminal islands are joined (get_net_info shows the islands); "
                      "delete_route every wire that is not attached to a terminal. complete_routing() joins the pieces of every open "
                      "net by a shortest path around what is in the way and tells you which it could not close"))
    if lvs is not None:
        out.append(_r("RT-02", bool(lvs.get("match")), {k: lvs.get(k) for k in ("result", "devices_layout_vs_schematic", "nets_layout_vs_schematic",
                                                                               "netgen_messages", "unlabelled_pins", "error") if lvs.get(k)},
                      "Circuits match uniquely.", fix="fix opens / shorts first, label every pin with add_pin, then run_lvs again"))
    if drc is not None:
        out.append(_r("RT-03", drc["count"] == 0, {"magic_drc_count": drc["count"], "violations": [
            {"rule_id": v["rule_id"], "rule_text": v["rule_text"], "layer": v["layer"], "value_um": v["value_um"], "count": v["count"],
             "at_um": v["locations_um"][:2]} for v in drc["violations"][:6]]}, "0",
            fix="delete_route the wire at the reported location and re-route it with more spacing"))
    out.append(_r("RT-04", not m["unlabelled_pins"], {"unlabelled_pins": m["unlabelled_pins"]}, "0",
                  fix="add_pin(net, layer, x, y) on a met3/met4 wire of that net near the layout edge"))
    T = R["RT-05"]["max_length_diff_pct"]
    if m["matched_net_pairs"]:
        vals = m["matched_net_pairs"]
        # equal length is the stand-in for equal parasitics: a pair whose EXTRACTED capacitance agrees (RT-07 limit) is matched
        # even if a trimming stub (match_capacitance) made its lengths unequal
        cdiff = {tuple(x["nets"]): x["diff_pct"] for x in (extract or {}).get("matched_nets", [])}
        c_ok = lambda p: cdiff.get(tuple(p["nets"])) is not None and cdiff[tuple(p["nets"])] <= R["RT-07"]["max_c_diff_pct"]
        ok = all(p.get("no_routing_needed") or (p["length_diff_pct"] is not None and p["length_diff_pct"] < T) or c_ok(p) for p in vals)
        fixes = []
        for p in vals:
            e = p.get("to_equalise")
            if e and (p["length_diff_pct"] or 0) >= T:
                fixes.append(f"match_length('{p['nets'][0]}', '{p['nets'][1]}') lengthens the column of {e['shorter_net']} by {e['add_um']} um")
        out.append(_r("RT-05", ok, [{"nets": p["nets"], "total_length_um": p["total_length_um"], "diff_pct": p["length_diff_pct"], "parts_um": p["parts_um"],
                                     "extracted_C_diff_pct": cdiff.get(tuple(p["nets"]))} for p in vals],
                      f"< {T} % (total wire length of the net: met2 tracks + extensions + columns), or extracted capacitance within the RT-07 limit",
                      fix="; ".join(fixes) or "route both nets of every matched pair (same layers, neighbouring columns, same y-range)"))
    else:
        out.append(_r("RT-05", True, "no matched net pair in this design", "-", na=True))
    uneq = m.get("unequal_cover_of_matched_devices") or []
    fix6 = []
    if m["metal_over_matched_area_um2"] > R["RT-06"]["max_area_um2"] + 1e-6:
        fix6.append("a net that does not belong to the component: delete_route and put its column in the channel beside the component, "
                    "over a resistor, a capacitor (met2) or an unmatched device")
    if uneq:
        fix6.append("a net of the component itself covers one matched device more than the other: move its column to where it crosses both "
                    "devices alike (the middle of a common-centroid array, or one column over each half), or back into the channel")
    out.append(_r("RT-06", m["metal_over_matched_area_um2"] <= R["RT-06"]["max_area_um2"] + 1e-6 and not uneq,
                  {"area_um2_of_other_nets": m["metal_over_matched_area_um2"], "wires_of_other_nets": m["metal_over_matched_devices"][:6],
                   "own_nets_area_um2": m.get("own_metal_over_matched_area_um2", 0.0), "unequal_cover": uneq[:6]},
                  f"0 um2 of nets that do not belong to the component; its own nets cover the matched devices equally "
                  f"(within {R['RT-06'].get('max_cover_diff_pct', 10.0):g} % per finger)",
                  fix="; ".join(fix6) or "-"))
    if extract is not None and extract.get("matched_nets"):
        T = R["RT-07"]["max_c_diff_pct"]
        out.append(_r("RT-07", all(x["diff_pct"] <= T for x in extract["matched_nets"]), extract["matched_nets"], f"<= {T} %",
                      fix="make the two nets' wires the same length, layer and neighbourhood"))
    if C.BALANCE and extract is not None:
        for chk in (aggressor_balance, clock_into_sensitive):
            r2x = chk(eng, extract)
            if r2x:
                out.append(r2x)
    if extract is not None and extract.get("net_C_fF"):
        out.append(wire_load(eng, extract)[0])
    T = R["RT-08"]["max_detour_ratio"]
    det = [{"net": n, "detour_ratio": v["detour_ratio"], "length_um": v["length_um"], "shortest_span_um": v["shortest_span_um"]}
           for n, v in m["nets"].items() if v["detour_ratio"] is not None and (v["type"] in ("bias", "differential_pair") or eng.design.nets[n]["sensitive"])]
    out.append(_r("RT-08", all(d["detour_ratio"] <= T for d in det), sorted(det, key=lambda d: -d["detour_ratio"])[:6], f"<= {T}",
                  fix="shorten the wire: put its column next to its terminals"))
    T = R["RT-09"]["min_supply_width_um"]
    sw = m["supply_trunk_min_width_um"]
    out.append(_r("RT-09", all(v is not None and v >= T - 1e-6 for v in sw.values()), sw, f">= {T} um",
                  fix=f"route supply nets with width={T} or more"))
    T = R["RT-10"]["max_parallel_run_um"]
    xo = m.get("broadside_runs_of_the_other_class") or []
    out.append(_r("RT-10", m["longest_parallel_run_um"] <= T and not any(x["run_um"] > T for x in xo),
                  {"parallel_runs": m["parallel_runs"][:5], "clocked_wire_along_a_sensitive_net_on_another_layer": xo[:5]} if xo else m["parallel_runs"][:5],
                  f"<= {T} um side by side (gap < 1 um), and a clocked / noisy wire lies along metal of a sensitive net on the next layer for <= {T} um",
                  fix="move one of the two wires at least 1 um away, or put a supply wire between them"))
    T = R["RT-11"]["max_pin_edge_distance_um"]
    badp = [p for p in m["pins"] if p["layer"] == "met2" or p["distance_to_edge_um"] > T]
    out.append(_r("RT-11", not badp and not m["unlabelled_pins"], badp or m["pins"], f"met3/met4, <= {T} um from the layout edge",
                  fix="put the pin at the end of the net's met3 column, at the top or bottom edge of the layout"))
    out.append(_r("RT-12", m["wrong_direction_length_um"] <= R["RT-12"]["max_wrong_direction_um"] + 1e-6,
                  {"wrong_direction_length_um": m["wrong_direction_length_um"], "layers_used": m.get("layers_used", [])}, "met2 H, met3 V, met4 H"))
    le = eng.loose_ends()
    T = R["RT-23"]["max_dangling_um"]
    badw = sorted((w for w in le["wires"] if w["dangling_um"] > T), key=lambda w: -w["dangling_um"])
    out.append(_r("RT-23", not badw, {"dangling_um": le["dangling_um"], "wires": [{k: w[k] for k in ("net", "layer", "route", "dangling_um")} |
                                      {"wire_um": w["rect"], "needed_um": w["keep"] or "nothing: it is attached at one place only"} for w in badw[:8]],
                                      "tuning_stubs_um": {st["net"]: st["um"] for st in le["stubs"]}},
                  f"no wire more than {T} um past its last connection (the stubs of match_length / match_capacitance are exempt, and in a PLL "
                  "block the pin columns, which run the full height)",
                  fix="trim_wires() cuts every wire back to its last connection and removes what leads nowhere"))
    rank = {"differential_pair": 0, "bias": 1, "signal": 2, "clock": 2, "supply": 3}
    order = m["routing_order"]
    sens_first = [o for o in order if eng.design.nets[o["net"]]["sensitive"] or o["type"] in ("differential_pair", "bias")]
    idx = [order.index(o) for o in sens_first]
    ok = not idx or max(idx) < len(order) and all(rank.get(a["type"], 2) <= rank.get(b["type"], 2) for a, b in zip(order, order[1:]))
    out.append(_r("RT-13", ok, [f"{o['net']}({o['type']})" for o in order], "differential_pair -> bias -> signal -> supply"))
    if eng.design.d.get("level") == "pll_block":
        pa = eng.pin_access()
        bad = {n: (a if a else "no met3 column") for n, a in pa.items() if not a or not a["ok"]}
        bb = eng.comp_bbox()
        out.append(_r("RT-17", not bad, {"pins_the_top_level_cannot_reach": bad, "component_area_y": [bb[1], bb[3]] if bb else None,
                                         "short_columns": sorted(n for n, a in pa.items() if a and a["ok"] and not (a["reaches_bottom"] and a["reaches_top"]))},
                      "every pin: one met3 column from the bottom edge to the top edge of the component area; a pin marked short_allowed "
                      "(a full-height column would load it too much): a column over its terminals whose track to the top edge is free",
                      fix="auto_route does this for every pin, and complete_routing() adds the column to a pin that is routed but has "
                          "none (it lengthens the pin's own column or puts a new one in the nearest free track and joins it). By hand: "
                          "route(net, 'met3', [[x, y_bottom], [x, y_top]]) in a free channel at the side of the block, then add_pin on it"))
    if "final" in m:
        T = R["RT-14"]["min_final_utilization"]
        out.append(_r("RT-14", m["final"]["utilization"] >= T, m["final"], f">= {T}", fix="pack the routing columns closer to the components"))
    if eng.design.d.get("level") == "pll_block":
        for r in out:
            if r["id"] == "RT-05" and r["status"] == "FAIL":
                r["status"], r["severity"] = "WARN", "soft"
                r["note"] = "soft inside a block: these nets continue at the top level, where the pair is completed"
    return out


def short_pin(D, net, height_um):
    """True when the pin column of `net` in a block of this height should cover the net's own terminals only (RT-17): a met3
    column over the full height would put more wire capacitance on the net than the given share of what its devices have.
    Supplies always keep the full height. Seen 2026-12-02 (adc_prefasi2009, comparator block, 60 and 100 um high): the outputs
    of its SR latch (8 fF of devices) carried 10 and 17 fF of pin column, the clock 29 fF; with the wire capacitance of the
    block left out the converter worked, with it it did not."""
    if not C.SHORT_PINS or D.net_type(net) == "supply" or net not in D.nets:
        return False
    R = rules()["RT-17"]
    if height_um <= 2 * float(R.get("short_column_min_um", 4.0)):
        return False
    dev = device_load_fF(D, net)
    if dev <= 0.0:                                             # resistors only: nothing here says what the wire would cost
        return False
    return height_um * float(R.get("column_fF_per_um", 0.16)) > float(R.get("max_column_share_of_device_C", 0.5)) * max(dev, 0.5)


def device_load_fF(D, net):
    """Rough capacitance the devices themselves put on a net (fF): gate oxide + overlap, junctions, capacitor plates."""
    c = 0.0
    for conn in D.nets[net]["connections"]:
        dev, _, term = conn.partition(".")
        d = D.devices.get(dev)
        if not d:
            continue
        m = d.get("m", 1) or 1
        if d["type"] in ("nfet", "pfet"):
            c += ((d["w"] * d["l"] * 8.5 + d["w"] * 0.7) if term == "G" else d["w"] * 1.0 if term in ("D", "S") else 0.0) * m
        elif d["type"] == "cap" and term in ("TOP", "BOT"):
            c += d["w"] * d["l"] * 2.0 * m
    return c


def loop_nets(D, groups=False):
    """Nets on a feedback loop through transistor gates (a ring oscillator, a latch, a divider's own feedback).
    Signal flow: gate -> drain and source, drain <-> source, through resistors; supply and bias nets end a path.
    groups=True: the loops one by one, [[nets of one loop], ...] (a comparator: its regeneration latch and its SR latch)."""
    ok = lambda n: n in D.nets and D.net_type(n) not in ("supply", "bias")
    E, gate = {}, set()
    for d in D.devices.values():
        if d["type"] in ("nfet", "pfet"):
            g, dr, sr = d["G"], d["D"], d["S"]
            for a, b, isg in ((g, dr, True), (g, sr, True), (dr, sr, False), (sr, dr, False)):
                if a != b and ok(a) and ok(b):
                    E.setdefault(a, set()).add(b)
                    if isg:
                        gate.add((a, b))
        elif d["type"] == "res":
            t = [v for k, v in d.items() if k in ("A", "B_", "B", "P", "N") and isinstance(v, str)]
            for a in t:
                for b in t:
                    if a != b and ok(a) and ok(b):
                        E.setdefault(a, set()).add(b)
    idx, low, on, st, comp, n = {}, {}, set(), [], {}, [0]
    for root in list(E):                                      # Tarjan, iterative
        if root in idx:
            continue
        work = [(root, iter(sorted(E.get(root, ()))))]
        idx[root] = low[root] = n[0]; n[0] += 1; st.append(root); on.add(root)
        while work:
            v, it = work[-1]
            for w in it:
                if w not in idx:
                    idx[w] = low[w] = n[0]; n[0] += 1; st.append(w); on.add(w)
                    work.append((w, iter(sorted(E.get(w, ())))))
                    break
                if w in on:
                    low[v] = min(low[v], idx[w])
            else:
                work.pop()
                if work:
                    low[work[-1][0]] = min(low[work[-1][0]], low[v])
                if low[v] == idx[v]:
                    while True:
                        w = st.pop(); on.discard(w); comp[w] = v
                        if w == v:
                            break
    out = set()
    for a, b in gate:
        if comp.get(a) is not None and comp.get(a) == comp.get(b):
            out |= {x for x, c in comp.items() if c == comp[a]}
    if groups:
        return sorted((sorted(x for x in out if comp[x] == r) for r in {comp[x] for x in out}), key=lambda g: (-len(g), g))
    return out


def parent_loop_nets(D):
    """For a block of a hierarchical design: its nets that lie on a feedback loop of the WHOLE design. One stage of a ring is a
    block without a loop of its own; its input and output are ring nodes all the same."""
    if "_parent_loop" in D.__dict__:
        return D._parent_loop
    out = set()
    try:
        b, here = D.d.get("block"), D.d.get("_dir")
        f = os.path.join(os.path.dirname(os.path.dirname(here)), "blocks.json") if (b and here) else None
        if f and os.path.exists(f):
            from .design import Design
            spec = json.load(open(f)).get(b["template"])
            tp = os.path.join(os.path.dirname(f), "top_design.json")
            top = Design(b["pll"], tp) if os.path.exists(tp) else Design(b["pll"])
            tl = loop_nets(top)
            out = {bn for inst in (spec or {}).get("instances", []) for bn, tn in inst["netmap"].items() if tn in tl and bn in D.nets
                   and D.net_type(bn) not in ("supply", "bias")}
    except Exception:
        out = set()
    D._parent_loop = out
    return out


def all_loop_nets(D):
    """Feedback-loop nets of a design: its own, and for a block those of the design it belongs to."""
    return loop_nets(D) | parent_loop_nets(D)


def wire_load(eng, extract):
    """RT-18: wire capacitance of the switching nets (clock, signal) against what their devices load them with.
    A net on a feedback loop (ring oscillator, divider, latch) has the tighter limit: the loop slows down by about
    wire / (wire + device), so wire = device already halves an oscillator's frequency."""
    R, D = rules()["RT-18"], eng.design
    loop = all_loop_nets(D)
    rows = []
    for n, cw in (extract.get("net_C_fF") or {}).items():
        if n not in D.nets or D.net_type(n) in ("supply", "bias") or D.nets[n].get("sensitive"):
            continue
        cd = max(device_load_fF(D, n), 0.5)
        r = {"net": n, "class": D.net_type(n), "wire_C_fF": round(cw, 2), "device_C_fF": round(cd, 2), "wire_over_device": round(cw / cd, 2)}
        if n in loop:
            r.update(on_feedback_loop=True, slower_by_about_pct=round(100 * cw / (cw + cd)))
        rows.append(r)
    rows.sort(key=lambda r: -r["wire_C_fF"])
    lim = lambda r: R.get("max_wire_over_device_loop", R["max_wire_over_device"]) if r.get("on_feedback_loop") else R["max_wire_over_device"]
    bad = [r for r in rows if r["wire_C_fF"] >= R["min_wire_fF"] and r["wire_over_device"] > lim(r)]
    tot = round(sum(r["wire_C_fF"] for r in rows), 2)
    lp = [r for r in rows if r.get("on_feedback_loop")]
    meas = {"switching_nets_wire_C_fF_total": tot, "nets_over_the_limit": bad[:10], "largest": rows[:5]}
    if lp:
        meas["feedback_loop_nets"] = {"count": len(lp), "wire_C_fF": round(sum(r["wire_C_fF"] for r in lp), 2),
                                      "device_C_fF": round(sum(r["device_C_fF"] for r in lp), 2),
                                      "loop_slower_by_about_pct": round(100 * sum(r["wire_C_fF"] for r in lp) / max(1e-9, sum(r["wire_C_fF"] + r["device_C_fF"] for r in lp)))}
    return _r("RT-18", not bad, meas,
              f"wire C <= {R['max_wire_over_device']} x device C on every clock / signal net, <= {R.get('max_wire_over_device_loop', R['max_wire_over_device'])} x "
              f"on a net of a feedback loop (oscillator, divider, latch); nets under {R['min_wire_fF']} fF are not counted",
              fix="these nets switch: every fF of wire slows the stage that drives them, and a loop slows down by wire / (wire + device). Put the "
                  "devices that share the net next to each other (placement decides most of it: one stage of a ring is one group, the stages "
                  "in ring order), give the net the track nearest to its pins, one column instead of several, the minimum width, and no long "
                  "parallel run beside another wire"), tot


def supply_paths(eng, extract):
    """RT-20: wire resistance from each supply pin of the layout to the drains / sources on that net (needs the R+C netlist)."""
    from . import parasitics as P
    R = rules().get("RT-20")
    rc = ((extract or {}).get("files") or {}).get("rc")
    if not R or not rc:
        return None
    D = eng.design
    sup = [n for n in D.nets if D.net_type(n) == "supply"]
    try:
        rt = P.res_table(rc, D, sup)
    except Exception as e:
        return {"id": "RT-20", "severity": "soft", "status": "INFO", "rule": R["title"], "measured": {"error": repr(e)[:200]}, "threshold": "reported"}
    rows = {n: v["pin_to_devices_ohm"] for n, v in rt.items() if "pin_to_devices_ohm" in v}
    if not rows:
        return None
    bad = {n: v for n, v in rows.items() if v["max"] > R["max_ohm"]}
    return _r("RT-20", not bad, {"pin_to_devices_ohm": rows, "over_the_limit": sorted(bad)},
              f"at most {R['max_ohm']} Ohm from a supply pin to any device on that supply",
              fix="a supply path carries the current of the whole block: widen its wires (route(..., width=...) up to 1 um or more), take the "
                  "pin column close to the devices that draw the current, and use several vias instead of one where layers change")


def load_current_paths(eng, extract, currents, lvs_ok=True):
    """RT-24 (hard) and RT-25 (soft): the nets that carry load current (design notes or analysis: net_currents_mA).
    RT-24 from the R+C netlist: pin -> all drains / sources, the drop at the stated current, and the sense error.
    RT-25 from the geometry: the metal width that leaves the pin and the via cuts of the net, against the current."""
    from . import parasitics as P
    R = rules()
    R24, R25 = R.get("RT-24"), R.get("RT-25")
    cur = {n: i for n, i in (currents or {}).items() if R24 and i >= R24["min_current_mA"]}
    if not R24 or not cur:
        return []
    D = eng.design
    rc = ((extract or {}).get("files") or {}).get("rc")
    out = []
    geo = {}
    for net, i_ma in cur.items():
        W = [w for w in eng.s["wires"] if w["net"] == net]
        pin = next((p for p in eng.s["pins"] if p["net"] == net), None)
        wid = lambda w: round(min(w["rect"][2] - w["rect"][0], w["rect"][3] - w["rect"][1]), 2)
        at_pin = [w for w in W if pin and w["layer"] in ("met3", "met4", "met5") and w["rect"][0] - 0.01 <= pin["x"] <= w["rect"][2] + 0.01
                  and w["rect"][1] - 0.01 <= pin["y"] <= w["rect"][3] + 0.01]
        cuts = {}
        for v in eng.s["vias"]:
            if v["net"] == net:
                c = v.get("cuts") or [1, 1]
                cuts[v["type"]] = cuts.get(v["type"], 0) + c[0] * c[1]
        geo[net] = {"current_mA": i_ma, "strapped": any(w.get("strap") for w in W),
                    "metal_width_at_the_pin_um": round(sum(wid(w) for w in at_pin), 2) if pin else None,
                    "widest_wire_um": max((wid(w) for w in W), default=0.0), "via_cuts": cuts}
    fix24 = ("the current of the whole device goes through this net: strap_net(net, component, side) draws wide stripes over the device, a "
             "trunk and the pin (clear_routes(net) first if a thin column is in the way; give input and output opposite sides). Sense "
             "error: the terminal that senses the net (the divider, a gate, a capacitor) hangs on the strap somewhere along the current "
             "path; sense_wire(net, component) gives it its own thin wire to the trunk AT THE PIN (delete_route the wire that joins it "
             "elsewhere first). get_parasitics(net) shows the resistance again")
    if not rc or not lvs_ok:
        out.append({"id": "RT-24", "severity": "hard", "status": "INFO", "rule": R24["title"],
                    "measured": {"nets": geo, "note": "the resistance is measured on the R+C extraction once LVS matches; a current net without straps "
                                                      "(strapped: false) will fail it"}, "threshold": f"drop <= {R24['max_drop_mV']} mV"})
    else:
        try:
            lp = P.load_paths(rc, cur)
        except Exception as e:
            lp = {n: {"note": repr(e)[:160]} for n in cur}
        rows, bad = {}, []
        for net, v in lp.items():
            lim = float((D.notes.get("max_drop_mV") or {}).get(net, R24["max_drop_mV"])) if isinstance(D.notes.get("max_drop_mV"), dict) else R24["max_drop_mV"]
            if D.net_type(net) == "supply":                    # gates on a supply are dummy tie-offs, not sense points; the
                v = {k: x for k, x in v.items() if k != "sense_terminals"}       # branches of a supply are judged by RT-20
            row = {**v, "limit_drop_mV": lim, "strapped": geo[net]["strapped"]}
            rows[net] = row
            se = (v.get("sense_terminals") or {}).get("error_mV")
            if (v.get("drop_mV") is not None and v["drop_mV"] > lim) or (se is not None and se > R24["max_sense_error_mV"]):
                bad.append(net)
        out.append(_r("RT-24", not bad, {"nets": rows, "over_the_limit": sorted(bad)},
                      f"drop from the pin to the devices <= {R24['max_drop_mV']} mV at the stated current; sense error <= {R24['max_sense_error_mV']} mV", fix=fix24))
    if R25:
        rows, bad = {}, []
        for net, g in geo.items():
            need_w = round(g["current_mA"] / R25["mA_per_um"], 1)
            need_c = int(-(-g["current_mA"] // R25["mA_per_via_cut"]))
            row = {**g, "width_needed_at_the_pin_um": need_w, "via_cuts_needed": need_c}
            rows[net] = row
            c2 = g["via_cuts"].get("via2", 0)
            if (g["metal_width_at_the_pin_um"] is not None and g["metal_width_at_the_pin_um"] < need_w) or c2 < need_c:
                bad.append(net)
        out.append(_r("RT-25", not bad, {"nets": rows, "over_the_limit": sorted(bad)},
                      f"metal at the pin >= current / {R25['mA_per_um']} mA per um (both layers of a strap count); via2 cuts >= current / {R25['mA_per_via_cut']} mA",
                      fix="wider stripes or more of them (strap_net(..., stripes=, width=)) and a wider trunk; a strap on met3 and met4 counts twice"))
    return out


def module_gap(ms, eng=None, extract=None):
    """RT-19: the bench of the whole design with this block extracted and the rest schematic, against the plain schematic."""
    R = rules().get("RT-19")
    if not R or ms is None:
        return None
    if not ms.get("exercised"):
        return {"id": "RT-19", "severity": "soft", "status": "INFO", "rule": R["title"], "measured": {"note": ms.get("note")}, "threshold": "reported"}
    v = ms["view"]
    mod = ms["module"].get(v, {})
    if ms.get("error") or mod.get("error") or ms.get("f_out_change_pct") is None:
        return _r("RT-19", False, {"simulation": ms.get("error") or mod.get("error") or "no output frequency", "view": v}, f"within {R['max_change_pct']} % of the schematic")
    hk = ms.get("headline") or "f_out_Hz"
    if hk == "f_out_Hz":
        meas = {"view": {"pex": "extracted C", "rc": "extracted R+C"}[v], "f_out_schematic_Hz": round(ms["schematic"]["f_out_Hz"]),
                "f_out_with_this_block_extracted_Hz": round(mod["f_out_Hz"]), "change_pct": ms["f_out_change_pct"],
                "change_pct_all_views": {k: c.get("f_out_Hz") for k, c in ms["change_pct"].items()},
                "power_change_pct": ms["change_pct"].get(v, {}).get("power_W")}
    else:                                  # a bench with several metrics (ADC): the index and the metrics behind it, with their values
        meas = {"view": {"pex": "extracted C", "rc": "extracted R+C"}[v], "bench": ms.get("bench"), hk: mod.get(hk), "change_points": ms["f_out_change_pct"],
                "change_points_all_views": {k: c.get(hk) for k, c in ms["change_pct"].items()},
                "what_the_index_is": ms.get("headline_label"),
                "metrics_that_moved": [{k: w[k] for k in ("metric", "schematic", "post_layout", "allowed", "ratio", "what") if k in w}
                                       for w in (ms.get("worse") or {}).get(v, [])[:8]]}
    ok = abs(ms["f_out_change_pct"]) <= R["max_change_pct"]
    if not ok and eng is not None and extract and (extract.get("files") or {}).get("pex"):
        try:
            from . import parasitics as P
            rep = P.report(eng.design, extract["files"]["pex"], extract["files"].get("rc"), top=6, partners=3)
            meas["worst_critical_nets"] = [{k: n[k] for k in ("net", "wire_C_fF", "to_ground_fF", "coupling_fF", "device_C_fF", "wire_over_device")}
                                           | ({"wire_only_ohm": n["resistance"].get("wire_only_ohm")} if n.get("resistance") else {}) for n in rep["nets"]]
        except Exception:
            pass
    return _r("RT-19", ok, meas, (f"this block alone changes the output frequency by at most {R['max_change_pct']} %" if hk == "f_out_Hz" else
                                  f"with this block extracted no bench metric moves by more than its allowed change (index within {R['max_change_pct']} points of 100)"),
              fix="the loss is this block's own parasitics: get_parasitics lists the nets (capacitance to ground, coupling, resistance). Shorten "
                  "the worst critical nets first; if their pins are far apart the placement is the cause (say so: the block can be reopened at "
                  "the floorplan), if the route is much longer than the box around its pins it is a detour (clear_routes(net) and route again)")


def postlayout(sim):
    """RT-16: post-layout simulation against the requirement targets (soft: the cause may lie in the frozen placement)."""
    R = rules()["RT-16"]
    if sim is None:
        return None
    post = sim.get("post_layout", {})
    if "error" in post or "error" in sim.get("schematic", {}):
        return {"id": "RT-16", "severity": "soft", "status": "INFO", "rule": R["title"], "measured": {"simulation": post.get("error") or sim["schematic"].get("error")},
                "threshold": "reported"}
    tg = sim.get("targets", [])
    big = {k: v for k, v in sim.get("change_pct", {}).items() if abs(v) >= 5}
    measured = {"targets_failed": [{"metric": t["metric"], "target": t["target"], "post_layout": round(t["value"], 4)} for t in tg if not t["pass"]],
                "targets_met": f"{sum(t['pass'] for t in tg)}/{len(tg)}" if tg else "no numeric targets for this design: compare with the requirement text",
                "change_vs_schematic_pct_over_5": big}
    if not tg:
        return {"id": "RT-16", "severity": "soft", "status": "INFO", "rule": R["title"], "measured": measured, "threshold": "reported"}
    sch_ok = {t["metric"] for t in sim.get("targets_schematic", []) if t["pass"]}
    lost = [t["metric"] for t in tg if not t["pass"] and (t["metric"] in sch_ok or not sim.get("targets_schematic"))]
    if sim.get("targets_schematic"):
        measured["targets_the_schematic_meets_but_the_layout_does_not"] = lost
    # hard with the balance switch: a target the schematic meets and the layout loses is a layout defect, not a soft preference
    return _r("RT-16", all(t["pass"] for t in tg), measured, "every requirement target met after layout",
              severity="hard" if (C.BALANCE and lost) else None,
              fix="call simulate for the details. An offset or a wrong decision of a symmetric circuit comes from unequal halves: check_rules "
                  "shows unequal coupling to a clocked net (RT-21) and unequal wire capacitance (RT-07); unequal dummies or diffusion (PL-11) "
                  "sit in the placement. Otherwise shorten or separate the wires of the nodes whose parasitic capacitance is large. If the "
                  "cause is in the placement, say so in your summary")


def summarise(results):
    hard_fail = [r["id"] for r in results if r["status"] == "FAIL"]
    warn = [r["id"] for r in results if r["status"] == "WARN"]
    return {"hard_failures": hard_fail, "soft_warnings": warn, "passed": [r["id"] for r in results if r["status"] == "PASS"],
            "gate": "PASS" if not hard_fail else "FAIL"}
