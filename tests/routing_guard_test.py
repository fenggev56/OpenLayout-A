"""Routing guard: the best routing state of an episode is kept, and clearing the same net again and again ends the episode.

  python tests/routing_guard_test.py
State: the comparator run whose routing ended two pins short because the step limit fell just after a clear_routes
(runs/comp_strongarm/20261127_210454: the worker cleared and re-routed INP / INN 30 times)."""
import glob, json, os, shutil, sys
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
from ola import config as C, design as D, state as S, engine as E, tools as TL

run = sys.argv[1] if len(sys.argv) > 1 else "runs/comp_strongarm/20261127_210454"
fails = []
def check(ok, what):
    print(("ok   " if ok else "FAIL ") + what)
    if not ok:
        fails.append(what)

d = D.Design("comp_strongarm")
out = os.path.join(C.RUNS_DIR, "_scripted", "routing_guard_test")
shutil.rmtree(out, ignore_errors=True)
os.makedirs(out)
st = S.StateStore(d.name, out)
st.restore(sorted(glob.glob(os.path.join(run, "snapshots", "*routing_all_r2_worker.json")))[-1])
eng = E.Engine(d, st, os.path.join(out, "work"))
tb = TL.Toolbox(d, st, eng, out)
tb.stage = "routing"
check(tb.routing_score() == (0, 2), f"the stored state: no net open, two pins missing {tb.routing_score()}")
for net in ("INP", "INN"):                                  # the stored state ends in the middle of a cycle: start it again
    eng.clear_routes(net)
tb.new_routing_episode()
# the worker's own last cycle, replayed: route the pair, place the pins ...
for net, x in (("INP", 16.25), ("INN", 17.05)):
    r = tb.call(TL.WORKER, "route", {"layer": "met3", "net": net, "path": [[x, 6.7 if net == "INP" else 7.2], [x, 25.12]]})
    check(r.get("ok"), f"route {net}: {str(r.get('error', 'ok'))[:90]}")
    r = tb.call(TL.WORKER, "add_pin", {"layer": "met3", "net": net, "x": x, "y": 24.92})
    check(r.get("ok"), f"add_pin {net}: {str(r.get('error', 'ok'))[:90]}")
check(tb.routing_score() == (0, 0), "with both pins the score is (0, 0)")
lvs = eng.lvs()
check(lvs.get("match"), f"and LVS passes: {lvs.get('result')}")
# ... then it clears the pair again, and the step limit falls here
notes = []
for i in range(5):
    r = tb.call(TL.WORKER, "clear_routes", {"net": "INP"})
    notes.append(bool(r.get("note")))
    if i < 4:
        tb.call(TL.WORKER, "route", {"layer": "met3", "net": "INP", "path": [[16.25, 6.7], [16.25, 25.12]]})
check(notes == [False, False, True, True, True], f"from the third clear of the same net the tool says what it costs (notes: {notes})")
check(bool(tb.no_progress), "the fifth clear asks for the episode to end")
check(tb.routing_score()[1] >= 1, f"at this moment a pin is missing again {tb.routing_score()}")
back = tb.restore_best_routing()
check(bool(back) and tb.routing_score() == (0, 0), f"restore_best_routing puts the best state back: {back}")
check(eng.lvs().get("match"), "LVS passes on the restored state")
check(tb.restore_best_routing() is None, "nothing is restored when the state is already the best")
shutil.rmtree(out, ignore_errors=True)
print(f"{len(fails)} failure(s)")
sys.exit(1 if fails else 0)
