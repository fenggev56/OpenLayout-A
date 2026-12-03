"""An LVS run must not delete the parasitic netlists of an extraction of the same layout version.

Before: Engine.lvs() rebuilt <work>/extract (build() empties its folder), so after `get_parasitics`/`read_file` -> `run_lvs` ->
`simulate`/`get_parasitics` the cached extraction pointed at files that were gone, the tool raised FileNotFoundError and the
agent's stage ended ("worker_error"). Seven block attempts of the hosted-API PLL runs were lost that way.

  python tests/lvs_keeps_extraction_test.py [run folder of a finished cell run]      default: the latest finished ota_5t run
"""
import glob, os, shutil, sys
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
from ola import design as D, state as S, engine as E, tools as TL

run = sys.argv[1] if len(sys.argv) > 1 else sorted(r for r in glob.glob("runs/ota_5t/*") if os.path.exists(r + "/signoff/signoff.json"))[-1]
snap = sorted(glob.glob(os.path.join(run, "snapshots", "*_signoff.json")) or glob.glob(os.path.join(run, "snapshots", "*routing_done.json")))[-1]
name = os.path.basename(os.path.dirname(os.path.abspath(run)))
from ola import config as C
out = os.path.join(C.RUNS_DIR, "_scripted", "lvs_keeps_extraction")          # a run folder, so read_file may read from it
shutil.rmtree(out, ignore_errors=True)
os.makedirs(out)
fails = []
def check(ok, what):
    print(("ok   " if ok else "FAIL ") + what)
    if not ok:
        fails.append(what)

d = D.Design(name)
st = S.StateStore(d.name, out)
st.restore(snap)
eng = E.Engine(d, st, os.path.join(out, "work"))
tb = TL.Toolbox(d, st, eng, out)
tb.stage = "routing"
ex = tb.extraction(True)
files = dict(ex["files"])
check("pex" in files and os.path.exists(files["pex"]), "R+C extraction wrote the C netlist")
check("rc" in files and os.path.exists(files["rc"]), "R+C extraction wrote the R+C netlist")
r = tb.call(TL.WORKER, "run_lvs", {})
check(r.get("ok") and r.get("match"), f"run_lvs: {r.get('result')}")
check(all(os.path.exists(p) for p in files.values()), "the extraction netlists are still there after run_lvs")
check(tb.extraction(True)["files"] == files, "the extraction of this layout version is still served from the cache")
r = tb.call(TL.WORKER, "get_parasitics", {})
check(r.get("ok"), "get_parasitics after run_lvs: " + str(r.get("error", "ok"))[:120])
r = tb.call(TL.WORKER, "read_file", {"path": "extracted_rc", "lines": 3})
check(r.get("ok"), "read_file('extracted_rc') after run_lvs: " + str(r.get("error", "ok"))[:120])
# the old behaviour, for comparison: a second build into the extraction folder removes the netlists
eng.extract_run(rc=False, tag="extract")
check(not os.path.exists(files["rc"]), "(control) rebuilding the extraction folder itself does remove the R+C netlist")
tb._cache.clear()
files = dict(tb.extraction(True)["files"])
# a tool that fails for an unexpected reason gives the agent an error instead of ending the stage
os.remove(files["rc"]); os.remove(files["pex"])
r = tb.call(TL.WORKER, "get_parasitics", {})
check(isinstance(r, dict) and "ok" in r, "a tool whose file is gone returns a result (ok=%s) instead of raising" % r.get("ok"))
shutil.rmtree(out, ignore_errors=True)
print(f"{len(fails)} failure(s)")
sys.exit(1 if fails else 0)
