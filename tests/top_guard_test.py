#!/usr/bin/env python3
"""The guards of the cell flow at the top level of a PLL: the best routing state of an episode is put back, clearing the same
net again and again ends the episode, and a tool that fails for an unexpected reason answers with an error. No model.

  python tests/top_guard_test.py <finished pll run dir>
"""
import json, os, shutil, sys
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from ola import pllflow as P, tools as TL, config as C
from ola.state import StateStore
from ola.engine import Engine

run = os.path.abspath(sys.argv[1] if len(sys.argv) > 1 and not sys.argv[1].startswith("-") else os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "runs", "pll_schober2016", "20261129_233427"))        # default: the newest clean run of this PLL
name = json.load(open(os.path.join(run, "run_record.json")))["design"]
out = os.path.join(C.RUNS_DIR, "_scripted", "top_guard_" + name)
shutil.rmtree(out, ignore_errors=True)
r = P.PllRun(name, run_dir=out, cfg={"block_attempts": 0, "block_debug_rounds": 0, "debug_rounds": 0})
r.resume(run)
assert not r.blocks().get("failed")
r._load_top()
fails = []
def check(what, cond, info=""):
    print(("ok   " if cond else "FAIL ") + what, info, flush=True)
    if not cond:
        fails.append(what)

W = "worker"
r.stage = "top_floorplan"
res = r.call(W, "pack_blocks", {})
r.call(W, "arrange_blocks", {"rows": res["in_place_now"]})
# the routing stage as the flow sets it up
r.stage = "top_routing"
r.store = StateStore(r.name, os.path.join(out, "top"))
r.eng = Engine(r.design, r.store, os.path.join(out, "top", "work"))
r.tb = TL.Toolbox(r.design, r.store, r.eng, os.path.join(out, "top"), r.log, r.lock)
r.tb.stage, r.tb.top_level = "routing", True
r.T.assemble(r.store)
r.no_progress = None
r.tb.new_routing_episode()
res = r.call(W, "route_top", {})
check("route_top connects the top level", res.get("ok") and not res.get("still_open_nets"), str(res.get("still_open_nets"))[:100])
res = r.call(W, "add_top_pins", {}) if "add_top_pins" in P.SPEC_BY_NAME else {"ok": True}
sc0 = r.tb.routing_score()
check("score after routing: nothing open", sc0[0] == 0, str(sc0))
net = next(n for n in r.design.nets if r.design.net_type(n) != "supply" and any(w["net"] == n and not w.get("block") for w in r.store.s["wires"]))
notes = []
for i in range(5):
    x = r.call(W, "clear_top_routes", {"net": net})
    notes.append(bool(x.get("note")))
    if i < 4:
        r.call(W, "route_top", {"nets": [net]})
check(f"clearing {net} for the third time is named", notes[2] and notes[4], str(notes))
check("the fifth clear asks for the episode to end", bool(r.no_progress), str(r.no_progress)[:90])
worse = r.tb.routing_score()
check("at this moment the net is open again", worse > sc0, f"{worse} against {sc0}")
back = r.tb.restore_best_routing()
check("the best state of the episode is put back", bool(back) and r.tb.routing_score() <= sc0, str(back))
# a tool that fails for an unexpected reason answers, it does not raise
orig = r.t_get_top_nets if hasattr(r, "t_get_top_nets") else None
if orig:
    r.t_get_top_nets = lambda *a, **k: (_ for _ in ()).throw(FileNotFoundError(2, "No such file or directory"))
    x = r.call(W, "get_top_nets", {})
    check("an unexpected tool failure is an error result", x.get("ok") is False and "failed inside the tool" in x.get("error", ""), x.get("error", "")[:80])
    r.t_get_top_nets = orig
print(f"{len(fails)} failure(s)")
sys.exit(1 if fails else 0)
