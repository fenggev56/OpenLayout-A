#!/usr/bin/env python3
"""Re-run extraction for finished runs from their saved layout state (no LLM), e.g. after a change of the netlist format.

  python scripts/reextract.py [run_dir ...]     default: the latest run of every design
Rewrites <run>/signoff/extracted_{lvs,pex,rc}.spice and reports LVS again as a sanity check."""
import glob, json, os, shutil, sys, tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(HERE))
from ola import config as C
from ola.design import Design
from ola.engine import Engine
from ola.state import StateStore


def one(run_dir):
    st_path = os.path.join(run_dir, "signoff", "layout_state.json")
    if not os.path.exists(st_path):
        return None
    name = json.load(open(st_path))["design"]
    work = tempfile.mkdtemp(prefix="ola_reext_")
    store = StateStore(name, work)
    store.restore(st_path)
    eng = Engine(Design(name), store, os.path.join(work, "work"))
    lvs = eng.lvs()
    ex = eng.extract(rc=True)
    for k, f in ex["files"].items():
        shutil.copy(f, os.path.join(run_dir, "signoff", f"extracted_{k}.spice"))
    shutil.rmtree(work, ignore_errors=True)
    return {"design": name, "lvs": lvs["result"], "views": sorted(ex["files"]), "rc": ex.get("rc_extraction", "ok"),
            "resistors": ex.get("rc_netlist_resistors")}


if __name__ == "__main__":
    runs = sys.argv[1:]
    if not runs:
        for d in sorted(glob.glob(os.path.join(C.RUNS_DIR, "*"))):
            rs = sorted(r for r in glob.glob(os.path.join(d, "*")) if os.path.exists(os.path.join(r, "run_record.json")))
            if rs:
                runs.append(rs[-1])
    for r in runs:
        print(os.path.relpath(r, C.ROOT), one(r))
