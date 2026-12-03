#!/usr/bin/env python3
"""Sign off a layout state of a run that was stopped: DRC, LVS, extraction, post-route simulation, report. No model call.

  $OLA_PY scripts/signoff_snapshot.py <run folder> [snapshot file]      default snapshot: the latest *_worker.json of the routing
The result goes to a new run folder runs/<design>/<time>_from_<old run>; the old run is left as it is."""
import glob, json, os, sys, time
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
from ola import config as C
from ola.workflow import Run

old = os.path.abspath(sys.argv[1])
snap = sys.argv[2] if len(sys.argv) > 2 else sorted(glob.glob(os.path.join(old, "snapshots", "*routing_all_r*_worker.json")))[-1]
rec0 = json.load(open(os.path.join(old, "run_record.json")))
C.MODEL_NAME, C.PROVIDER = rec0.get("model") or C.MODEL_NAME, "local"       # the record names the model that made the layout
name = rec0["design"]
r = Run(name, run_dir=os.path.join(C.RUNS_DIR, name, time.strftime("%Y%m%d_%H%M%S") + "_from_" + os.path.basename(old)), cfg={"target_rounds": 0})
r.store.restore(snap)
r.record["stages"] = {k: v for k, v in rec0.get("stages", {}).items() if k in ("analysis", "floorplan", "placement", "routing")}
r.record["provider"] = rec0.get("provider")
r.record["resumed_from"] = {"run_dir": old, "snapshot": snap, "note": "the run was stopped during routing; this is the sign-off of that snapshot, no agent worked here"}
so = r.signoff()
r.save_record()
from ola import report
report.write(r.run_dir)
v = (so.get("postsim") or {}).get("views") or {}
print(r.run_dir)
print("clean", so.get("clean"), "| passed", so.get("passed"), "| DRC", so.get("drc_magic", {}).get("count"), so.get("drc_klayout", {}).get("count"), "| LVS", so.get("lvs", {}).get("result"))
print("targets lost after layout:", [(t["metric"], t["target"], t["extracted_C"]) for t in (so.get("targets") or {}).get("lost_after_layout") or []])
for k, d in v.items():
    print(f"  {k}: " + ", ".join(f"{m} {x:.4g}" for m, x in d.items() if isinstance(x, (int, float))))
