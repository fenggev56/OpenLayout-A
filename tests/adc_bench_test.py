#!/usr/bin/env python3
"""The ADC benches in the hierarchical flow, without any simulation: the netlist hand-over of the bench runner, the judgement of
metrics against their limits, the performance index, the rules and the table of a result, the block ticket from a block
measurement, and that a PLL still goes to the PLL bench.

  $OLA_PY tests/adc_bench_test.py            (seconds; needs no ngspice)
A simulated check of the whole chain on a finished run is in the README ("ADC benches").
"""
import json, os, sys, tempfile

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from ola import adcsim as A, hiersim as HS, pllsim as PS, checks as K, debug as DBG

FAIL = []


def check(name, ok, info=""):
    print(("PASS " if ok else "FAIL ") + name + (f"   {info}" if info and not ok else ""))
    if not ok:
        FAIL.append(name)


NAME = "adc_vanelzakker2010"
tb = A.testbench({"name": NAME})
check("the SAR ADC has a task table", tb is not None and "dc" in tb["tasks"] and tb["tasks"]["dc"]["level"] == "top")
check("every ADC of the evaluation set has one", all(A.testbench({"name": n}) for n in ("adc_ryu2007", "adc_prefasi2009")))
check("an ADC goes to the ADC benches, a PLL to the PLL bench", HS.of(NAME) is A and HS.of("pll_williams2004") is PS and HS.of("no_such_design") is PS)
check("quick tasks: top and block", A.tasks_for(tb) == ["dc"] and A.tasks_for(tb, "block", cell="comp") == ["comp"] and A.tasks_for(tb, "block", cell="boot") == [])
os.environ["OLA_ADC_TASKS"] = "dc,sine_nyq,comp"
check("OLA_ADC_TASKS picks top tasks only", A.tasks_for(tb) == ["dc", "sine_nyq"])
del os.environ["OLA_ADC_TASKS"]

# ---- probe names: hierarchical schematic node -> flat netlist node
nm = A.nodemap(NAME)
check("node map: a net inside an instance", nm.get("xdut.xctrl.x28") == "xdut.ctrl_x28", str(nm.get("xdut.xctrl.x28")))
check("node map: two levels", any(k.startswith("xdut.xctrl.xdl.") and v.startswith("xdut.ctrl_dl_") for k, v in nm.items()))
check("node map: no net of the top cell", not any(k.count(".") == 1 for k in nm))

# ---- the bench runner's normalised copy of an extracted netlist
B = A.bench()
tmp = tempfile.mkdtemp()
src = os.path.join(tmp, "ext.spice")
open(src, "w").write("* extracted\n.subckt my_layout B A VDD\n+ VSS VSUBS EXTRA\nX0 A B VSUBS VSUBS sky130_fd_pr__nfet_01v8 w=1 l=0.15\n"
                     "X1 CTRL_X28 A VDD VDD sky130_fd_pr__pfet_01v8 w=1 l=0.15\nR0 CTRL_X28 CTRL_X28.t1 12.5\nC0 ctrl_x28.t1 VSUBS 1.5f\nC1 EXTRA B 0.2f\n.ends\n")
out = B.normalise(src, "cellx", ["VDD", "VSS", "a", "b"], os.path.join(tmp, "pex", "cellx.spice"), {"xdut.xctrl.x28": "xdut.ctrl_x28"})
txt = open(out).read()
L = txt.splitlines()
check("normalise: subckt named after the cell, ports in schematic order and spelling", L[0] == ".subckt cellx VDD VSS a b", L[0])
check("normalise: the substrate node is tied to VSS", "X0 a b VSS VSS sky130_fd_pr__nfet_01v8 w=1 l=0.15" in txt, txt)
check("normalise: a probed net gets the name the drivers look for", "X1 xctrl_x28 a VDD VDD" in txt and "R0 xctrl_x28 xctrl_x28.t1 12.5" in txt and "C0 xctrl_x28.t1 VSS 1.5f" in txt, txt)
check("normalise: an extra port becomes an internal net", "C1 EXTRA b 0.2f" in txt)
try:
    B.normalise(src, "cellx", ["VDD", "VSS", "A", "B", "CLK"], os.path.join(tmp, "pex", "bad.spice"))
    check("normalise: a missing port is an error", False)
except RuntimeError as e:
    check("normalise: a missing port is an error", "CLK" in str(e))
check("metric paths: list with a dotted key, sum over a star", B._dig({"a": {"0.5": 3.0}}, ["a", "0.5"]) == 3.0 and B._dig({"e": {"x": 1.0, "y": 2.5}}, "sum(e.*)") == 3.5
      and B._dig({"c": [5, 7]}, ["c", 1]) == 7)
check("the schematic cell's ports", B.cell_ports(NAME, "comp")[:2] == ["VDD", "VSS"] and "CLK" in B.cell_ports(NAME, "comp"), str(B.cell_ports(NAME, "comp")))

# ---- judging metrics
defs = {"code": {"better": "same"}, "margin": {"better": "higher", "limit": {"min": 10.0}}, "tdec": {"better": "lower", "limit": {"pct": 30.0}},
        "offset": {"better": "zero", "limit": {"abs": 0.98}}, "energy": {"better": "lower"}, "gone": {"better": "lower"}}
sch = {"code": 673.0, "margin": 50.0, "tdec": 4.0, "offset": 0.0, "energy": 3.0, "gone": 1.0}
post = {"code": 673.0, "margin": 30.0, "tdec": 5.8, "offset": -0.49, "energy": 3.3}
rows = {r["metric"]: r for r in A.judge(defs, sch, post, 20.0)}
check("judge: unchanged code", rows["code"]["ratio"] == 0.0)
check("judge: floor limit (50 -> 30 with floor 10 = half the room)", abs(rows["margin"]["ratio"] - 0.5) < 1e-6, str(rows["margin"]))
check("judge: percent limit (4 -> 5.8 ns at 30 % = 1.5 limits)", abs(rows["tdec"]["ratio"] - 1.5) < 1e-6, str(rows["tdec"]))
check("judge: absolute limit on a size (offset 0 -> -0.49 mV of 0.98)", abs(rows["offset"]["ratio"] - 0.5) < 1e-6, str(rows["offset"]))
check("judge: default 20 % (energy +10 % = half)", abs(rows["energy"]["ratio"] - 0.5) < 1e-6, str(rows["energy"]))
check("judge: a metric that is gone counts as ten limits", rows["gone"]["ratio"] == A.RATIO_CAP)
check("judge: better is never worse", A.judge(defs, sch, dict(post, tdec=3.0, gone=1.0), 20.0)[0]["ratio"] == 0.5)
check("index: 100 - 10 x the largest ratio", A.index_of([{"ratio": 1.5}, {"ratio": 0.2}]) == 85.0 and A.index_of([]) == 100.0)
wrong = {r["metric"]: r for r in A.judge(defs, sch, dict(post, code=671.0, gone=1.0), 20.0)}
check("judge: a changed code is lost", wrong["code"]["ratio"] == A.RATIO_CAP and wrong["code"]["allowed"] == "must not change")

# ---- a whole result: compare, rules, table (metrics of the real task table)
m = tb["tasks"]["dc"]["metrics"]
s0 = {"code_1": 673.0, "code_2": 673.0, "compares_per_conversion": 10.0, "timing_margin_at_1MSps_pct": 51.5, "fs_max_MSps": 2.81, "conversion_end_ns": 404.6,
      "slowest_decision_ns": 4.58, "smallest_compare_slack_ns": 6.31, "residue_mV": 1.41, "energy_per_conversion_pJ": 3.31}
p0 = dict(s0, timing_margin_at_1MSps_pct=40.0, conversion_end_ns=520.0, slowest_decision_ns=6.9, energy_per_conversion_pJ=4.9, fs_max_MSps=2.2)
res = {"sch": dict(s0), "pex": dict(p0), "rc": {"error": "did not converge"}}
cmp_ = A.compare(res, tb, ["dc"])
check("compare: the schematic view carries index 100", res["sch"][A.KEY] == 100.0)
check("compare: decision time +50.7 % at 30 % and energy +48 % at 15 % are over", set(cmp_["pex"]["over_limit"]) >= {"slowest_decision_ns", "energy_per_conversion_pJ"}, str(cmp_["pex"]["over_limit"]))
check("compare: the index follows the worst metric (energy, 3.2 limits)", abs(res["pex"][A.KEY] - (100 - 10 * (4.9 - 3.31) / (3.31 * 0.15))) < 0.05, str(res["pex"][A.KEY]))
check("compare: a failed view is reported, not judged", "error" in cmp_["rc"])
check("best view: C when R+C failed", A.best_view(res) == "pex")
sim = {"bench": A.bench_text(tb, ["dc"]), "views": res, "compare": cmp_, "most_wire_capacitance_fF": [{"net": "CLKC", "C_fF": 81.0, "class": "clock", "blocks": ["comp", "ctrl"]}],
       "headline": A.KEY, "headline_label": A.LABEL, "tasks": ["dc"], "metric_defs": A._defs(tb, ["dc"]), "design": NAME}
R = {r["id"]: r for r in A.rules(sim)}
check("rules: PS-11 passes when the codes are kept", R["PS-11"]["status"] == "PASS", str(R["PS-11"]))
check("rules: PS-10 warns with the metrics over their limit", R["PS-10"]["status"] == "WARN" and "energy_per_conversion_pJ" in R["PS-10"]["measured"]["metrics_over_their_limit"])
bad = json.loads(json.dumps(sim))
bad["views"]["pex"]["code_2"] = 669.0
bad["compare"] = A.compare(bad["views"], tb, ["dc"])
check("rules: PS-11 warns on a wrong code", {r["id"]: r for r in A.rules(bad)}["PS-11"]["status"] == "WARN")
err = {"bench": "x", "views": {"sch": dict(s0), "pex": {"error": "task dc: no raw"}}, "compare": {"pex": {"error": "task dc: no raw"}}, "most_wire_capacitance_fF": []}
check("rules: a bench that does not run is PS-11", [r["id"] for r in A.rules(err)] == ["PS-11"] and A.rules(err)[0]["status"] == "WARN")
T = "\n".join(A.table(sim))
check("table: one row per metric with its limit and share", "| slowest_decision_ns | lower | 30 % | 4.58 | 6.9 | 50.66 % | 1.689 |" in T, T)
check("table: a failed view is shown as failed", "failed: did not converge" in T)
check("the flow reads the headline of an ADC result and of a PLL result", HS.key(sim) == A.KEY and HS.key({"views": {}}) == "f_out_Hz" and "performance index" in HS.label(sim))

# ---- the block ticket from a block measurement (what debug.measure_block returns)
worse = cmp_["pex"]["worse"]
meas = {"module_sim": {"exercised": True, "view": "pex", "headline": A.KEY, "headline_label": A.LABEL, "f_out_change_pct": round(res["pex"][A.KEY] - 100, 2),
                       "change_pct": {"pex": cmp_["pex"]["change_pct"]}, "worse": {"pex": worse}},
        "nets": [{"net": "SP", "wire_C_fF": 14.0, "to_ground_fF": 9.0, "coupling_fF": 5.0, "device_C_fF": 6.0, "routed_um": 80.0, "pin_box_um": [20.0, 6.0], "detour": 3.1},
                 {"net": "FP", "wire_C_fF": 2.0, "to_ground_fF": 1.5, "coupling_fF": 0.5, "device_C_fF": 12.0}],
        "supply_paths": {}, "RT-18": {"switching_wire_C_fF": 31.0}, "size_um": [30.0, 20.0]}
t = DBG.block_ticket("comp", None, meas)
check("block ticket: a block over the limit gets one", t is not None and t["owner"]["block"] == "comp" and t["owner"]["stage"] in ("floorplan", "routing"))
check("block ticket: the cause names the metrics with their values", t and t["causes"][0]["cause"] == "wire_load" and "energy_per_conversion_pJ 3.31 -> 4.9" in t["causes"][0]["what"], str(t and t["causes"][0]))
check("block ticket: the evidence carries the rows and the label, not a frequency", t and t["evidence"]["metrics_that_moved"] and "performance index" in t["evidence"]["headline"]
      and "output frequency" not in t["expected_gain"])
check("block ticket: the heaviest net against its devices comes first", t and t["causes"][0]["nets"][0]["net"] == "SP")
ok = json.loads(json.dumps(meas))
ok["module_sim"]["f_out_change_pct"] = -4.0
check("block ticket: none within the RT-19 limit", DBG.block_ticket("comp", None, ok) is None)
row = K.module_gap(meas["module_sim"] | {"module": {"pex": res["pex"]}, "schematic": res["sch"], "bench": "b"})
check("RT-19 on an ADC block: the rows, not a frequency", row["status"] == "WARN" and row["measured"]["metrics_that_moved"] and "f_out_schematic_Hz" not in row["measured"], str(row)[:300])
tt = DBG.top_tickets(NAME, {"comp": ok}, sim)
check("top ticket: what the blocks do not explain is on the wires between blocks", any(x["owner"]["level"] == "top" and x["evidence"].get("metrics_that_moved") for x in tt), str(tt)[:300])

print(f"\n{len(FAIL)} failures" + (": " + ", ".join(FAIL) if FAIL else ""))
sys.exit(1 if FAIL else 0)
