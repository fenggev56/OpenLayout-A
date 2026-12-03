"""arrange_options: one call from a loose floorplan to a compact, symmetric one.

  python tests/arrange_options_test.py
State: the floorplan of the comparator run in which the worker called `arrange` 79 times and ended at 680 um2, utilization 0.47
(runs/comp_strongarm/20261127_183930, last floorplan snapshot of the worker)."""
import glob, json, os, shutil, sys
os.environ["OLA_BALANCE"] = "1"
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
from ola import config as C, design as D, state as S, engine as E, tools as TL, metrics as M, checks as K

run = sys.argv[1] if len(sys.argv) > 1 else "runs/comp_strongarm/20261127_183930"
fails = []
def check(ok, what):
    print(("ok   " if ok else "FAIL ") + what)
    if not ok:
        fails.append(what)

d = D.Design("comp_strongarm")
out = os.path.join(C.RUNS_DIR, "_scripted", "arrange_options_test")
shutil.rmtree(out, ignore_errors=True)
os.makedirs(out)
st = S.StateStore(d.name, out)
st.restore(sorted(glob.glob(os.path.join(run, "snapshots", "*floorplan_all_r*_worker.json")))[-1])
eng = E.Engine(d, st, os.path.join(out, "work"))
tb = TL.Toolbox(d, st, eng, out)
tb.stage = "floorplan"
before = M.floorplan(eng)
sig = json.dumps({n: (c["rows"], c["box"]) for n, c in st.s["components"].items()}, sort_keys=True)
r = tb.call(TL.WORKER, "arrange_options", {"max_options": 4})
check(r.get("ok") and r["options"], f"the search answers: {r.get('searched')} arrangements looked at, {r.get('measured_with_the_rules')} measured with the rules")
check(json.dumps({n: (c["rows"], c["box"]) for n, c in st.s["components"].items()}, sort_keys=True) == sig, "without apply nothing is changed")
o = r["options"][0]
check(o["area_um2"] <= 0.8 * before["area_um2"], f"the best option is at least 20 % smaller: {before['area_um2']} -> {o['area_um2']} um2")
check("FP-08" not in o["hard_rules_failing"] and "FP-06" not in o["hard_rules_failing"], f"it is symmetric and has no overlap (still failing: {o['hard_rules_failing']})")
check(len({(x["area_um2"], x["width_um"]) for x in r["options"]}) == len(r["options"]), "the options differ in outline")
a = tb.call(TL.WORKER, "arrange_options", {"apply": 1})
after = M.floorplan(eng)
check(a.get("ok") and abs(after["area_um2"] - o["area_um2"]) < 0.5, f"apply=1 puts it in place: {after['width_um']} x {after['height_um']} um, utilization {after['utilization']}")
check(after["symmetry"]["error_um"] <= K.rules()["FP-08"]["max_symmetry_error_um"], f"matched components on one axis (error {after['symmetry']['error_um']} um)")
check(all(eng.drc_magic(n)["count"] == 0 for n in st.s["components"]), "every component is still DRC-clean in its new shape")
check(not after["box_conflicts"], "no two boxes closer than the required clearance")
u = tb.call(TL.WORKER, "arrange_options", {"apply": 99})
check(not u.get("ok"), "an option number that does not exist is refused")
check(tb.call(TL.REVIEWER, "arrange_options", {}).get("ok") is False, "the reviewer cannot call it (it can change the layout)")
# arranging by hand in circles: a pointer to the search after three calls without progress, the end of the episode after eight
loose = [[n] for n in st.s["components"]]
notes = []
for i in range(9):
    x = tb.call(TL.WORKER, "arrange", {"rows": loose if i % 2 else loose[::-1]})
    notes.append(bool(x.get("note")))
check(notes[0] is False and all(notes[3:]), f"arrange says so when it gets nowhere and names arrange_options (notes: {notes})")
check(bool(getattr(tb, "no_progress", None)), "after eight such calls the toolbox asks for the episode to end")
tb.new_episode()
x = tb.call(TL.WORKER, "arrange", {"rows": loose})
check(not tb.no_progress and tb._arr_since == 0, "a new episode starts with the counters at zero: the first arrange of the next round does not end it")
# the area ticket of a cell, from stored sign-offs: who owns the cause
from ola import debug as DBG
so1 = json.load(open("runs/comp_strongarm/20261127_183930/run_record.json"))["signoff"]      # loose floorplan (0.47), routed outline 0.32 occupied
so2 = json.load(open("runs/comp_strongarm/20261127_212135/run_record.json"))["signoff"]      # compact floorplan (0.62), routing grew the outline
t1, t2 = DBG.cell_area_ticket(d, so1), DBG.cell_area_ticket(d, so2)
check(t1 and t1["owner"]["stage"] == "floorplan" and "loose_floorplan" in [c["cause"] for c in t1["causes"]], "a loose floorplan gets an area ticket for the floorplan")
check(t2 and t2["owner"]["stage"] == "routing" and "routing_outside_the_floorplan" in [c["cause"] for c in t2["causes"]], "a compact floorplan whose routing grew the outline gets one for the routing")
check("arrange_options" in DBG.cell_text(t1) and "channels between the components" in DBG.cell_text(t2), "the ticket texts name what to do")
so3 = json.load(open("runs/opamp_miller/20261127_204844/run_record.json"))["signoff"]
check(DBG.cell_area_ticket(D.Design("opamp_miller"), so3) is None, "a layout whose outline is 71 % occupied gets no area ticket")
# the search is run once per content: a second call, another worker's toolbox and a later round take the stored answer
import time
def box(tag, cache):
    o = os.path.join(out, tag)
    os.makedirs(o, exist_ok=True)
    st_ = S.StateStore(d.name, o)
    st_.restore(sorted(glob.glob(os.path.join(run, "snapshots", "*floorplan_all_r*_worker.json")))[-1])
    eng_ = E.Engine(d, st_, os.path.join(o, "work"))
    tb_ = TL.Toolbox(d, st_, eng_, o)
    tb_.stage, tb_.arrange_cache = "floorplan", cache
    return tb_, eng_, st_
cache = os.path.join(out, "arrange_cache")
t1_, e1, s1 = box("w1", cache)
plain = t1_._arrange_search(True, None)
class NoMemo:
    def __enter__(self): return self
    def __exit__(self, *a): pass
    def reset(self): pass
frozen, e1.frozen = e1.frozen, lambda: NoMemo()
slow = t1_._arrange_search(True, None)
e1.frozen = frozen
check(json.dumps(plain[0], sort_keys=True) == json.dumps(slow[0], sort_keys=True) and plain[1] == slow[1], "the memo of sizes and clearances inside a search does not change its answer")
check(e1._frozen is None, "the memo ends with the search")
ra = t1_.call(TL.WORKER, "arrange_options", {"max_options": 4})
rb = t1_.call(TL.WORKER, "arrange_options", {"max_options": 6})
check(t1_.arrange_stats["searched"] == 1 and t1_.arrange_stats["reused"] == 1, f"a second call on the same content does not search again ({t1_.arrange_stats})")
check([o_["area_um2"] for o_ in ra["options"]] == [o_["area_um2"] for o_ in rb["options"]][:len(ra["options"])], "and lists the same options")
t2_, e2, s2 = box("w2", cache)
rc = t2_.call(TL.WORKER, "arrange_options", {"max_options": 4})
check(t2_.arrange_stats["searched"] == 0 and t2_.arrange_stats["reused"] == 1 and json.dumps(rc["options"]) == json.dumps(ra["options"]),
      f"another worker's toolbox with the same folder takes the stored answer ({t2_.arrange_stats})")
k0 = t2_._arrange_key(True, None)
for c_ in s2.s["components"].values():
    c_["box"] = {**c_["box"], "x": c_["box"]["x"] + 5.0}
s2.version += 1
check(t2_._arrange_key(True, None) == k0, "moving boxes does not make it a new search")
ap = t2_.call(TL.WORKER, "arrange_options", {"apply": 1})
check(ap.get("ok") and ap.get("applied") == 1 and t2_.arrange_stats["searched"] == 0, "apply after listing uses the stored answer too")
check(t2_._arrange_key(True, None) != k0 if ap.get("shape_changes") else True, "changed shapes are a new search")
check(t2_._arrange_key(False, None) != t2_._arrange_key(True, None) and t2_._arrange_key(True, 1.0) != t2_._arrange_key(True, None), "other arguments are a new search")
t3_, e3, s3 = box("w3", os.path.join(out, "cache3"))
os.makedirs(t3_.arrange_cache)
open(os.path.join(t3_.arrange_cache, t3_._arrange_key(True, None) + ".lock"), "w").write("999999999")      # a worker that was stopped mid-search
t0_ = time.time()
rd = t3_.call(TL.WORKER, "arrange_options", {})
check(rd.get("ok") and t3_.arrange_stats["searched"] == 1 and time.time() - t0_ < 60 and not glob.glob(os.path.join(t3_.arrange_cache, "*.lock")),
      "the lock of a search whose process is gone is taken over, and no lock is left behind")
# the guard at the end of a floorplan stage that did not pass: the floorplan that goes on is not worse than the search's own
from ola.workflow import Run
from ola import refine as RF
gr = Run("comp_strongarm", os.path.join(out, "guard"), {"start_state": sorted(glob.glob(os.path.join(run, "snapshots", "*floorplan_all_r*_worker.json")))[-1], "floorplan_candidates": 1})
gr.set_stage("floorplan")
summ0 = gr.gate("floorplan", None, gr.tb)[1]
base0 = RF.cost(gr.tb, "floorplan")["raw"]
best0 = {"gate": summ0, "cost_raw": base0, "incomplete": 0}
best0["key"] = list(Run._fp_key(best0, base0))
g = gr._fp_search_guard(best0, base0, None)
after_g = M.floorplan(gr.eng)
check(g["taken"] and after_g["area_um2"] <= 0.8 * before["area_um2"] and len(g["after"]["hard_failures"]) <= len(g["before"]["hard_failures"]),
      f"a loose floorplan that failed its rounds is replaced by the search's best: {g['before']['area_um2']} -> {after_g['area_um2']} um2, failing {g['before']['hard_failures']} -> {g['after']['hard_failures']}")
best1 = {"gate": gr.gate("floorplan", None, gr.tb)[1], "cost_raw": RF.cost(gr.tb, "floorplan")["raw"], "incomplete": 0}
best1["key"] = list(Run._fp_key(best1, base0))
g2 = gr._fp_search_guard(best1, base0, None)
check(g2 is None or (not g2["taken"] and abs(M.floorplan(gr.eng)["area_um2"] - after_g["area_um2"]) < 0.01), "a floorplan that is already the search's best is left as it is")
shutil.rmtree(out, ignore_errors=True)
print(f"{len(fails)} failure(s)")
sys.exit(1 if fails else 0)
