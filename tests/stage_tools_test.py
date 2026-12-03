#!/usr/bin/env python3
"""The ring-stage tools without a model: make_stages and route_stages on the oscillator block of a finished PLL run.

  python tests/stage_tools_test.py <finished pll_schober2016 run dir> [--measure]

A stage (its N and P devices) becomes one column, N below P; the columns stand in ring order, the two rings in two rows, the
coupling capacitors beside ring A. route_stages wires every stage and the links between stages; auto_route does supplies and
pins. Checked: both components per stage, every net joined, DRC and LVS clean, the wires of the ring nets and of the nodes inside
a stage against the block the agents laid out. --measure adds the module-level simulation (about two minutes).
"""
import json, os, shutil, sys
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from ola import config as C, design as D, engine as E, tools as TL, debug as DBG
from ola.state import StateStore
from ola.runlog import RunLog

bad = 0


def ok(cond, what, info=""):
    global bad
    bad += 0 if cond else 1
    print(("ok  " if cond else "FAIL"), what, str(info)[:260], flush=True)


run = os.path.abspath(sys.argv[1] if len(sys.argv) > 1 and not sys.argv[1].startswith("-") else os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "runs", "pll_schober2016", "20261126_065851"))        # default: a run made BEFORE the stage tools (the comparison needs one)
sp = json.load(open(os.path.join(run, "blocks.json")))["F1_VCO"]
d = D.Design(sp["design_name"], sp["design"])
out = os.path.join(C.RUNS_DIR, "_scripted", "stage_tools_test")
shutil.rmtree(out, ignore_errors=True)
os.makedirs(out)
st = StateStore(d.name, out)
eng = E.Engine(d, st, os.path.join(out, "work"))
tb = TL.Toolbox(d, st, eng, out, RunLog(out))
call = lambda t, **a: tb.call("worker", t, a)
tb.stage = "floorplan"
names = ["IA0", "IA1", "IA2", "IB2", "IB1", "IB0"]
r = call("make_stages", stages=[{"name": s, "devices": [f"XVCO_{s}_M1", f"XVCO_{s}_M3", f"XVCO_{s}_M4", f"XVCO_{s}_M2", f"XVCO_{s}_MB"]} for s in names]
         + [{"name": f"BUF{b}", "devices": [f"XBUF{b}_MN", f"XBUF{b}_MP"]} for b in "AB"])
MS = r["stages"]
ok(not r["errors"] and len(MS) == 8 and all(MS[s].get("cell") == s and st.s["components"][s].get("cmos") for s in names),
   "make_stages: eight stages, each ONE cell", r["errors"] or MS["IA0"])
ok(all(MS[s]["gates_on_shared_poly"] for s in names), "in every cell the N and P gates share their poly", {s: MS[s]["gates_on_shared_poly"] for s in names[:2]})
call("set_box", component="IA0", x=0, y=0)
ok(eng.drc_magic("IA0")["count"] == 0, "one stage cell alone is DRC-clean (Magic)")
from ola import strategies as ST
sg = ST.stages_of(d)
ok(len(sg) == 8 and all(len(v) in (2, 5) for v in sg.values()), "stages_of finds the eight stages from the netlist", {k: len(v) for k, v in sg.items()})
e = call("make_stages", stages=[{"name": "BAD", "devices": ["XVCO_C1"]}])
ok("BAD" in e["errors"] and "BAD" not in st.s["components"], "a stage of something else than transistors is refused", e["errors"])
for n, cs in (("CAP_A0", ["XVCO_C1", "XVCO_C6"]), ("CAP_A1", ["XVCO_C2", "XVCO_C3"]), ("CAP_A2", ["XVCO_C4", "XVCO_C5"])):
    call("create_component", name=n, devices=cs)
    call("make_array", component=n, pattern="sequential", n_rows=1, dummies=False)
    call("add_tap", component=n)
S = lambda s: MS[s].get("cell") or MS[s]["stack"]
a = call("arrange", rows=[[S("BUFA")] + [S(s) for s in names[:3]] + [["CAP_A0", "CAP_A1", "CAP_A2"]], [S("BUFB")] + [S(s) for s in names[:2:-1]]], gap=0.4)
ok(not a.get("error"), "the stages are arranged as vertical stacks, ring A below ring B", a.get("error"))
tb.stage = "placement"
tb.stage = "routing"
rs = call("route_stages")
ok(len(rs["routed"]) >= 15 and not rs["failed"], "route_stages joins the nets of the stages", {"routed": len(rs["routed"]), "partly": [x["net"] for x in rs["partly"]], "failed": rs["failed"]})
ar = call("auto_route")
ok(not ar.get("failed") and not ar.get("still_open_nets") and not ar.get("pins_missing"), "auto_route completes supplies and pins", ar.get("still_open_nets"))
drc, lvs = call("run_drc", scope="all", tool="both"), call("run_lvs")
ok(drc["magic"]["count"] == 0 and drc["klayout"]["count"] == 0, "DRC clean (Magic, KLayout)", [drc["magic"]["count"], drc["klayout"]["count"]])
ok(lvs.get("match"), "LVS matches", lvs.get("result"))
json.dump(st.s, open(os.path.join(out, "layout_state.json"), "w"))


def lengths(state, e_):
    L = {}
    for w in state["wires"]:
        L[w["net"]] = L.get(w["net"], 0.0) + max(w["rect"][2] - w["rect"][0], w["rect"][3] - w["rect"][1])
    return L


new = lengths(st.s, eng)
old = lengths(json.load(open(os.path.join(run, "blocks", "F1_VCO", "layout_state.json"))), None)
inner = [n for n in d.nets if n.endswith(("_n1", "_p1"))]
ring = ["A0", "B0", "VCO_A1", "VCO_A2", "VCO_B1", "VCO_B2"]
ok(max(new.get(n, 0) for n in inner) < 20 and sum(new.get(n, 0) for n in inner) < 0.5 * sum(old[n] for n in inner), "the nodes inside a stage have short wires",
   {"new_um": round(sum(new.get(n, 0) for n in inner)), "agents_block_um": round(sum(old[n] for n in inner))})
ok(sum(new[n] for n in ring) < sum(old[n] for n in ring), "the ring nets are shorter than in the block the agents laid out",
   {"new_um": {n: round(new[n]) for n in ring}, "agents_block_um": {n: round(old[n]) for n in ring}})
if "--measure" in sys.argv:
    m = DBG.measure_block("pll_schober2016", sp, d, st.s, os.path.join(out, "measure"), out)
    m0 = DBG.measure_block("pll_schober2016", sp, d, json.load(open(os.path.join(run, "blocks", "F1_VCO", "layout_state.json"))), os.path.join(out, "measure_old"), out)
    ok(abs(DBG.gap(m)) < abs(DBG.gap(m0)), "module-level simulation: the stage-based block costs less than the agents' block",
       {"stages": DBG.brief(m)["change_pct_by_view"], "agents_block": DBG.brief(m0)["change_pct_by_view"], "size_um": [m["size_um"], m0["size_um"]]})
print(f"{bad} failure(s)")
sys.exit(1 if bad else 0)
