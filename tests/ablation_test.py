#!/usr/bin/env python3
"""The measured cause of a block over its limit: the module simulation again with the wire capacitance of groups of nets left out
(debug.wire_c_ablation), and the ticket written from it. No model.

  python tests/ablation_test.py                              the netlist edit, the groups and the ticket (seconds)
  python tests/ablation_test.py --real <run dir> <block>     the whole measurement on a block of a finished hierarchical run
                                                             (e.g. runs/adc_prefasi2009/20261201_140956 teq_comp; about 15 minutes)
"""
import json, os, shutil, sys
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from ola import config as C, design as D, debug as DBG

bad = 0


def ok(cond, what, info=""):
    global bad
    bad += 0 if cond else 1
    print(("ok  " if cond else "FAIL"), what, str(info)[:300], flush=True)


out = os.path.join(C.RUNS_DIR, "_scripted", "ablation_test")
shutil.rmtree(out, ignore_errors=True)
os.makedirs(out)

# 1. the netlist edit
src = os.path.join(out, "a.spice")
open(src, "w").write(".subckt x A B VSS\nX0 A B VSS VSS sky130_fd_pr__nfet_01v8 w=1 l=0.15\nC0 A B 1.5f\nC1 A VSS 2f\nC2 B VSS\n+ 3f\nC3 n1 VSS 0.5f\n.ends\n")
n = DBG.without_wire_c(src, os.path.join(out, "all.spice"))
t = open(os.path.join(out, "all.spice")).read()
ok(n == 4 and "X0 A B" in t and "\nC" not in t, "all wire capacitors are left out, the devices stay", n)
n = DBG.without_wire_c(src, os.path.join(out, "a_only.spice"), ["a"])
t = open(os.path.join(out, "a_only.spice")).read()
ok(n == 2 and "C2 B VSS 3f" in " ".join(t.split()) and "C3 n1" in t and "C0" not in t and "C1" not in t, "only the capacitors on the named nets are left out (any case, continuation lines joined)", n)

# 2. the groups of a real block design: all, loop nets, heaviest, the others
cell = "comp_strongarm"
d = D.Design(cell)
wc = {n_: float(10 + i) for i, n_ in enumerate(sorted(d.nets))}
G = DBG.ablation_groups(d, wc)
ok(G[0][0] == "all" and G[0][2] is None and len(G) >= 2, f"groups of {cell}", [(g[0], len(g[2] or [])) for g in G])
ok(all(d.net_type(n_) not in ("supply", "bias") for g in G[1:] for n_ in g[2]), "no supply or bias net is in a group")
ok(len({tuple(g[2]) for g in G[1:]}) == len(G) - 1, "the groups differ")
ok(any(g[0].startswith("own_loop") for g in G), "a comparator has a feedback loop of its own (the latch): it is a group", [g[0] for g in G])

# 3. the ticket: the measured nets come first, the stage follows where their pins are
meas = {"module_sim": {"exercised": True, "f_out_change_pct": -100.0, "view": "pex", "headline": "performance_index", "headline_label": "performance index",
                       "change_pct": {"pex": {"performance_index": -100.0}}, "worse": {"pex": []}},
        "nets": [{"net": "LN", "wire_C_fF": 18.4, "device_C_fF": 24.8, "to_ground_fF": 6.6, "coupling_fF": 11.8, "on_feedback_loop": False}],
        "RT-18": {}, "size_um": [29.0, 65.3]}
t0 = DBG.block_ticket("cmp", None, meas)
ok(t0 and t0["causes"][0]["cause"] != "wire_capacitance_measured", "without the measurement the ticket is the rule's", [c["cause"] for c in t0["causes"]])
meas["wire_c_ablation"] = {"verdict": "wire_capacitance", "nets": ["LN", "LP"], "what": "measured: with the wire capacitance of 2 nets left out the block costs 0.0 instead of -100.0",
                           "groups": [{"group": "all", "what": "all wire capacitance", "gap_pct": 0.0, "wire_C_fF_left_out": 140.0},
                                      {"group": "loop", "what": "the nets of the feedback loops", "gap_pct": 0.0, "wire_C_fF_left_out": 36.0}],
                           "net_rows": [{"net": "LN", "wire_C_fF": 18.4, "routed_um": 94.5, "half_perimeter_um": 70.0}, {"net": "LP", "wire_C_fF": 17.4, "routed_um": 87.4, "half_perimeter_um": 68.0}]}
t1 = DBG.block_ticket("cmp", None, meas)
ok(t1["causes"][0]["cause"] == "wire_capacitance_measured" and t1["owner"]["stage"] == "floorplan", "measured nets with pins far apart: first cause, floorplan stage",
   [t1["owner"]["stage"]] + [c["cause"] for c in t1["causes"]])
txt = DBG.text(t1)
ok("LN" in txt and "SAME" in txt and "94.5 um" in txt and "wire_capacitance_left_out" in txt, "the ticket text names the nets, their wire and what was measured", len(txt))
meas["wire_c_ablation"]["net_rows"] = [{"net": "LN", "wire_C_fF": 18.4, "routed_um": 94.5, "half_perimeter_um": 6.0}, {"net": "LP", "wire_C_fF": 17.4, "routed_um": 87.4, "half_perimeter_um": 5.0}]
ok(DBG.block_ticket("cmp", None, meas)["owner"]["stage"] == "routing", "measured nets whose pins are close: the routing stage owns it")
meas["wire_c_ablation"] = {"verdict": "not_wire_capacitance", "nets": [], "what": "with ALL wire capacitance left out the bench still does not run", "groups": []}
t2 = DBG.block_ticket("cmp", None, meas)
ok(t2["causes"][0]["cause"] == "not_wire_capacitance" and "dummy" in t2["instruction"][0], "not the wires: the ticket says so and points at the devices", t2["causes"][0]["cause"])
meas["wire_c_ablation"] = {"verdict": "spread", "nets": [], "what": "no single group restores it", "groups": []}
ok(DBG.block_ticket("cmp", None, meas)["owner"]["stage"] == "floorplan", "wire everywhere: a floorplan matter")
meas["module_sim"]["f_out_change_pct"] = -3.0
meas["module_sim"]["change_pct"] = {"pex": {"performance_index": -3.0}}
ok(DBG.wire_c_ablation("x", {}, None, meas, out, out) is None and DBG.block_ticket("cmp", None, meas) is None, "a block within its limit: nothing is simulated, no ticket")

# 4. the real thing
if "--real" in sys.argv:
    i = sys.argv.index("--real")
    run, blk = os.path.abspath(sys.argv[i + 1]), sys.argv[i + 2]
    top = json.load(open(os.path.join(run, "run_record.json")))["design"]
    sp = json.load(open(os.path.join(run, "blocks.json")))[blk]
    bd = D.Design(sp["design_name"], sp["design"])
    st = json.load(open(os.path.join(run, "blocks", blk, "layout_state.json")))
    m = DBG.measure_block(top, sp, bd, st, os.path.join(out, "measure"), out)
    print("     measured:", DBG.brief(m))
    ab = DBG.wire_c_ablation(top, sp, bd, m, os.path.join(out, "ablation"), out)
    print("     ablation:", json.dumps({k: ab.get(k) for k in ("verdict", "nets", "what", "seconds")})[:900] if ab else None)
    for r in (ab or {}).get("groups", []):
        print("       ", json.dumps({k: r.get(k) for k in ("group", "wire_C_fF_left_out", "capacitors_removed", "gap_pct", "within_limit", "error")})[:300], len(r.get("nets") or []), "nets")
    ok(ab is not None and ab.get("verdict") in ("wire_capacitance", "not_wire_capacitance", "spread"), "the block over its limit gets a verdict", ab and ab.get("verdict"))
    m["wire_c_ablation"] = ab
    tk = DBG.block_ticket(blk, bd, m)
    ok(tk and tk["causes"][0]["cause"] in ("wire_capacitance_measured", "not_wire_capacitance", "wire_capacitance_everywhere"), "its ticket starts with the measured cause",
       tk and [tk["owner"]["stage"]] + [c["cause"] for c in tk["causes"]])
    open(os.path.join(out, "ticket.md"), "w").write(DBG.text(tk))
    json.dump(ab, open(os.path.join(out, "ablation.json"), "w"), indent=1, default=str)
print(f"{bad} failure(s)")
sys.exit(1 if bad else 0)
