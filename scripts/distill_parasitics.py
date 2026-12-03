#!/usr/bin/env python3
"""Learn from the finished designs what a LARGE parasitic is, and write it down for the agents, the rules and the debugger.

  $OLA_PY scripts/distill_parasitics.py [--apply] [--pack pll]

Reads (whatever exists):
  runs/<pll>/<run>/signoff/pex_debug/pex_debug.json     netlist-by-netlist breakdown of a layout (scripts/pll_pex_debug.py)
  runs/_resignoff/<pll>/<run>/signoff/                  the layouts with repaired dummies: C and R+C netlists, simulations
  runs/**/blocks/<block>/measure_*/measure.json         module-level measurements made by the debugger
  skills/learned/lessons.jsonl                          tickets and what their fixes gained
Writes:
  knowledge/parasitics.json    the points, the fitted numbers, suggested rule limits
  skills/learned/<pack>.md     the same as text, loaded as a skill for designs of that pack
--apply: copy the suggested limit of RT-18 (wire / device capacitance on a feedback-loop net) into principles/rules.json.

The model behind the numbers: a feedback loop (ring oscillator) slows down by  loss = k r / (1 + k r),  r = wire capacitance /
device capacitance on its stage outputs. k is 1 when wire capacitance counts like device capacitance; coupling between
nets of the loop pushes it above 1. k is fitted per layout; the limits follow from the median k.
"""
import argparse, collections, glob, json, os, statistics as S, sys, time
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
from ola import config as C, pllsim as PS, parasitics as P, design as D

med = lambda v: round(S.median(v), 3) if v else None


def loop_points():
    """One point per layout that was taken apart: wire / device capacitance on the oscillator's stage outputs, and what the wire
    capacitance alone cost."""
    pts = []
    for f in sorted(glob.glob(os.path.join(C.RUNS_DIR, "pll_*", "*", "signoff", "pex_debug", "pex_debug.json"))):
        d = json.load(open(f))
        fo = d["f_out_Hz"]
        ref = fo.get("dev_no_added") or fo.get("dev_only")
        wire = fo.get("full_no_added") or fo.get("full")
        st = [n for n in d["nets"] if n.get("stage_output") and n.get("device_fF") and n["wire_fF"] >= 1.0]
        if not (ref and wire and st):
            continue
        # the stage outputs that set the speed are the ones with the heavier device load (buffers hang on light nets)
        big = max(n["device_fF"] for n in st)
        st = [n for n in st if n["device_fF"] >= 0.3 * big]
        r = sum(n["wire_fF"] for n in st) / sum(n["device_fF"] for n in st)
        loss = 1 - wire / ref
        if loss <= 0.01 or r <= 0:
            continue
        pts.append({"run": d["run"], "wire_over_device": round(r, 3), "loss_from_wire_pct": round(100 * loss, 1), "k": round(loss / ((1 - loss) * r), 2),
                    "coupling_share": round(sum(n["to_signals_fF"] for n in st) / max(1e-9, sum(n["wire_fF"] for n in st)), 2),
                    "wire_fF": [round(min(n["wire_fF"] for n in st), 1), round(max(n["wire_fF"] for n in st), 1)],
                    "device_fF": [round(min(n["device_fF"] for n in st), 1), round(max(n["device_fF"] for n in st), 1)],
                    "half_wire_pct": None if not fo.get("osc_wire_x0.5") else round(100 * (fo["osc_wire_x0.5"] / ref - 1), 1),
                    "quarter_wire_pct": None if not fo.get("osc_wire_x0.25") else round(100 * (fo["osc_wire_x0.25"] / ref - 1), 1)})
    return pts


def per_um():
    """fF per um of routed wire, per sign-off layout: signal nets with more than 20 um of wire."""
    out = []
    for f in sorted(glob.glob(os.path.join(C.RUNS_DIR, "_resignoff", "pll_*", "*", "signoff", "layout_state.json"))):
        sd = os.path.dirname(f)
        try:
            st = json.load(open(f))
            d = D.Design(os.path.basename(os.path.dirname(os.path.dirname(sd))), os.path.join(os.path.dirname(sd), "top_design.json"))
            ct = P.cap_table(os.path.join(sd, "extracted_pex.spice"), d)
        except Exception:
            continue
        L = collections.defaultdict(float)
        for w in st["wires"]:
            L[w["net"]] += max(w["rect"][2] - w["rect"][0], w["rect"][3] - w["rect"][1])
        v = [ct[n]["total_fF"] / l for n, l in L.items() if l > 20 and n in ct and n in d.nets and d.net_type(n) in ("signal", "clock")]
        cs = [ct[n]["coupling_fF"] / ct[n]["total_fF"] for n, l in L.items() if l > 20 and n in ct and ct[n]["total_fF"] > 1 and n in d.nets and d.net_type(n) in ("signal", "clock")]
        if v:
            out.append({"layout": os.path.relpath(os.path.dirname(sd), ROOT), "nets": len(v), "fF_per_um_median": med(v),
                        "fF_per_um_p90": round(sorted(v)[int(0.9 * (len(v) - 1))], 3), "coupling_share_median": med(cs)})
    return out


def supply_points():
    """Per repaired layout: what wire resistance cost (R+C view against C view), and the supply path of the oscillator's supply."""
    out = []
    for f in sorted(glob.glob(os.path.join(C.RUNS_DIR, "_resignoff", "pll_*", "*", "signoff", "signoff.json"))):
        so = json.load(open(f))
        v = so.get("postsim", {}).get("views", {})
        if not (v.get("sch", {}).get("f_out_Hz") and v.get("pex", {}).get("f_out_Hz") and v.get("rc", {}).get("f_out_Hz")):
            continue
        name = os.path.basename(os.path.dirname(os.path.dirname(os.path.dirname(f))))
        tb = PS.testbench({"name": name})
        sup = [s for s in tb["sources"] if s["kind"] == "v" and s.get("supply")]
        row = {"layout": os.path.relpath(os.path.dirname(os.path.dirname(f)), ROOT),
               "extra_loss_with_R_points": round(100 * (v["rc"]["f_out_Hz"] - v["pex"]["f_out_Hz"]) / v["sch"]["f_out_Hz"], 1), "supplies": {}}
        try:
            d = D.Design(name, os.path.join(os.path.dirname(os.path.dirname(f)), "top_design.json"))
            rt = P.res_table(os.path.join(os.path.dirname(f), "extracted_rc.spice"), d, [s["pin"] for s in sup] + list(tb["ground"]))
        except Exception as e:
            rt = {}
        for s in sup:
            i = v["sch"].get(f"i_{s['pin']}_A")
            r = (rt.get(s["pin"]) or {}).get("pin_to_devices_ohm")
            if i and r:
                row["supplies"][s["pin"]] = {"volts": s["value"], "current_mA": round(i * 1e3, 3), "pin_to_devices_ohm_median": r["median"],
                                             "drop_pct_of_supply": round(100 * i * r["median"] / s["value"], 1),
                                             "ohm_for_2pct_drop": round(0.02 * s["value"] / i, 1)}
        out.append(row)
    return out


def block_points():
    out = []
    for f in sorted(glob.glob(os.path.join(C.RUNS_DIR, "pll_*", "*", "blocks", "*", "measure_*", "measure.json"))):
        m = json.load(open(f))
        ms = m.get("module_sim") or {}
        if not ms.get("exercised") or ms.get("f_out_change_pct") is None:
            continue
        lp = (m.get("RT-18") or {}).get("feedback_loop_nets") or {}
        out.append({"measure": os.path.relpath(os.path.dirname(f), ROOT), "block": m.get("block"), "f_out_change_pct": ms["f_out_change_pct"],
                    "by_view": {k: c.get("f_out_Hz") for k, c in (ms.get("change_pct") or {}).items()},
                    "loop_wire_over_device": round(lp["wire_C_fF"] / lp["device_C_fF"], 3) if lp.get("device_C_fF") else None,
                    "supply_paths_ohm": {n: v["max"] for n, v in (m.get("supply_paths") or {}).items()}})
    return out


def lessons():
    f = os.path.join(ROOT, "skills", "learned", "lessons.jsonl")
    L = [json.loads(l) for l in open(f)] if os.path.exists(f) else []
    by = collections.defaultdict(lambda: {"tried": 0, "accepted": 0, "gains": []})
    for l in L:
        for c in l.get("causes", []):
            r = by[c]
            r["tried"] += 1
            r["accepted"] += bool(l.get("accepted"))
            b, a = (l.get("before") or {}).get("f_out_change_pct"), (l.get("after") or {}).get("f_out_change_pct")
            if l.get("accepted") and b is not None and a is not None:
                r["gains"].append(round(abs(b) - abs(a), 1))
    return L, {c: {"tried": r["tried"], "accepted": r["accepted"], "median_gain_points": med(r["gains"])} for c, r in by.items()}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--apply", action="store_true")
    ap.add_argument("--pack", default="pll")
    a = ap.parse_args()
    R = json.load(open(os.path.join(ROOT, "principles", "rules.json")))
    pts, um, sup, blk = loop_points(), per_um(), supply_points(), block_points()
    L, by_cause = lessons()
    k = med([p["k"] for p in pts]) or 1.3
    ratio = lambda loss_pct: round((loss_pct / 100) / ((1 - loss_pct / 100) * k), 3)
    lim_ps, lim_rt = R["PS-01"]["max_change_pct"], R["RT-19"]["max_change_pct"]
    c_um = med([x["fF_per_um_median"] for x in um]) or 0.15
    c_um90 = med([x["fF_per_um_p90"] for x in um]) or 0.2
    numbers = {"loop_k": k, "wire_fF_per_um_dense": c_um, "wire_fF_per_um_p90": c_um90,
               "coupling_share_median": med([x["coupling_share_median"] for x in um if x["coupling_share_median"] is not None]),
               "loop_wire_over_device_for_5pct": ratio(5), f"loop_wire_over_device_for_{lim_rt:g}pct": ratio(lim_rt), f"loop_wire_over_device_for_{lim_ps:g}pct": ratio(lim_ps)}
    ohm = [s["ohm_for_2pct_drop"] for row in sup for s in row["supplies"].values()]
    sug = {"RT-18.max_wire_over_device_loop": ratio(lim_ps), "RT-20.max_ohm": {"note": "depends on the block's current: R <= 0.02 x V / I",
                                                                               "values_seen_ohm": sorted(ohm), "smallest": min(ohm) if ohm else None}}
    know = {"made": time.strftime("%Y-%m-%d %H:%M"), "pack": a.pack, "sources": {"layouts_taken_apart": len(pts), "sign_off_layouts": len(um),
            "block_measurements": len(blk), "lessons": len(L)}, "numbers": numbers, "suggested_limits": sug, "rules_now": {"RT-18.max_wire_over_device_loop":
            R["RT-18"].get("max_wire_over_device_loop"), "RT-20.max_ohm": R.get("RT-20", {}).get("max_ohm")},
            "loop_points": pts, "wire_per_um": um, "supply_points": sup, "block_points": blk, "lessons_by_cause": by_cause}
    os.makedirs(os.path.join(ROOT, "knowledge"), exist_ok=True)
    json.dump(know, open(os.path.join(ROOT, "knowledge", "parasitics.json"), "w"), indent=1)

    fF = lambda r, dev: f"{r * dev:.1f} fF"
    um_of = lambda r, dev: f"{r * dev / c_um:.0f} um"
    T = [f"# Learned from finished designs: what a large parasitic is ({a.pack})", "",
         f"Written by `scripts/distill_parasitics.py` on {know['made']} from {len(pts)} layouts taken apart netlist by netlist, {len(um)} sign-off layouts, "
         f"{len(blk)} block measurements and {len(L)} debugger lessons. Do not edit: run the script again. Numbers: `knowledge/parasitics.json`.", "",
         f"- A feedback loop (ring oscillator, the first divider) loses  k r / (1 + k r)  of its speed, r = wire capacitance / device capacitance on a "
         f"stage output. Measured k = {k} (median of {len(pts)} layouts; above 1 because coupling between nets of the loop counts more than once).",
         f"- So on a stage output: r = {ratio(5)} costs 5 %, r = {ratio(lim_rt)} costs {lim_rt:g} % (the limit of RT-19 for one block), r = {ratio(lim_ps)} costs "
         f"{lim_ps:g} % (the limit of PS-01 for the whole design). A wire capacitance is LARGE when it is more than about a tenth of the capacitance "
         "of the devices on the net; on a quiet net (bias, loop filter) capacitance to ground is not large at any value, only coupling is.",
         f"- Routed wire in these layouts carries {c_um} fF/um (median over nets; one net in ten is above {c_um90} fF/um), "
         f"{round(100 * (numbers['coupling_share_median'] or 0))} % of it coupling to other signals.",
         f"- In wire length: a stage output with 20 fF of devices may carry {fF(ratio(lim_rt), 20)} = {um_of(ratio(lim_rt), 20)} of wire for RT-19; "
         f"with 100 fF of devices {fF(ratio(lim_rt), 100)} = {um_of(ratio(lim_rt), 100)}."]
    if pts:
        T += ["", "| Layout | wire / device on the stage outputs | lost to wire capacitance | k | coupling share |", "|---|---|---|---|---|"]
        T += [f"| `{p['run']}` | {p['wire_over_device']} | {p['loss_from_wire_pct']} % | {p['k']} | {p['coupling_share']} |" for p in pts]
    if sup:
        T += ["", "Wire resistance: what the R+C netlist lost beyond the C netlist, and the supply path that explains it "
              "(a supply path may drop about 2 % of the supply: R <= 0.02 x V / I).", "",
              "| Layout | extra loss with R (points) | supply | current | pin to devices | drop | resistance for a 2 % drop |", "|---|---|---|---|---|---|---|"]
        for row in sup:
            for n, s in row["supplies"].items():
                T.append(f"| `{row['layout']}` | {row['extra_loss_with_R_points']} | {n} {s['volts']} V | {s['current_mA']} mA | {s['pin_to_devices_ohm_median']} Ohm | "
                         f"{s['drop_pct_of_supply']} % | {s['ohm_for_2pct_drop']} Ohm |")
    if by_cause:
        T += ["", "What the debugger's tickets achieved so far: " + "; ".join(
            f"{c}: tried {r['tried']}, kept {r['accepted']}" + (f", median gain {r['median_gain_points']} points" if r["median_gain_points"] is not None else "")
            for c, r in sorted(by_cause.items())) + "."]
    kept = [l for l in L if l.get("accepted")]
    if kept:
        T += ["", "Fixes that were measured and kept (design, block, what was done, this block's cost before and after):"]
        T += [f"- {l['design']}, `{l['owner'].get('block')}`: {l.get('note') or 'reopened by its team with the ticket (' + ', '.join(l.get('causes', [])) + ')'}; "
              f"{(l.get('before') or {}).get('f_out_change_pct')} % -> {(l.get('after') or {}).get('f_out_change_pct')} % ({l.get('model')})" for l in kept[-12:]]
    T += ["", "## floorplan", "",
          f"- Budget before placing anything: for each net of a feedback loop, device capacitance x {ratio(lim_rt)} / {c_um} fF/um is the wire length it may "
          "have. The box around the pins of that net must have a half perimeter below that length, or no routing can meet RT-19.",
          "", "## routing", "",
          f"- `get_parasitics` gives wire_over_device per net. On a feedback-loop net: above {ratio(lim_rt)} this net alone costs the block its RT-19 "
          f"limit, above {ratio(lim_ps)} it costs the whole design its PS-01 limit.",
          "- A supply path: resistance from pin to devices x the block's current must stay under 2 % of the supply voltage (the table above "
          "shows what the finished layouts did).",
          "", "## top_routing", "",
          f"- A net between two blocks that is part of a feedback loop has the same budget as inside a block: wire_over_device under {ratio(lim_ps)}.", ""]
    os.makedirs(os.path.join(ROOT, "skills", "learned"), exist_ok=True)
    open(os.path.join(ROOT, "skills", "learned", a.pack + ".md"), "w").write("\n".join(T))
    print("\n".join(T[:14 + len(pts)]))
    print("\nsuggested limits:", json.dumps(sug))
    if a.apply:
        t = open(os.path.join(ROOT, "principles", "rules.json")).read()
        old = f'"max_wire_over_device_loop": {R["RT-18"]["max_wire_over_device_loop"]}'
        if old in t:
            open(os.path.join(ROOT, "principles", "rules.json"), "w").write(t.replace(old, f'"max_wire_over_device_loop": {ratio(lim_ps)}'))
            print(f"applied: RT-18 max_wire_over_device_loop {R['RT-18']['max_wire_over_device_loop']} -> {ratio(lim_ps)}")
        else:
            print("not applied: the RT-18 entry of rules.json was not found in the expected form")


if __name__ == "__main__":
    main()
