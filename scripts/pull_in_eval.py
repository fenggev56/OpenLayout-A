#!/usr/bin/env python3
"""The engine's part of the routing optimisation round on FINISHED layouts, without a model: for every run given, the
signed-off layout is taken as it is, the wires outside the outline of the components are taken inside
(workflow.Run.routing_moves with a worker that does nothing: only Toolbox.pull_in_wires under the keep test runs), and the
result is signed off again (DRC, LVS, extraction, post-layout simulation).

  source env.sh; $OLA_PY scripts/pull_in_eval.py --out results/debug/Area_routing_opti/pull_in_on_finished_layouts.json <design>=<run dir> ...

Same layout before and after, so the difference is the step alone (no run-to-run spread of the agents). Each result is a run
folder of its own under runs/_scripted/pull_in_eval/; the earlier runs are not changed."""
import argparse, json, os, shutil, sys, time
os.environ["OLA_BALANCE"] = "1"
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
from ola import config as C, workflow as W, metrics as M


def brief(so):
    fin = ((so.get("metrics") or {}).get("routing") or {}).get("final") or {}
    nets = ((so.get("metrics") or {}).get("routing") or {}).get("nets") or {}
    ps = so.get("postsim") or {}
    return {"clean": so.get("clean"), "drc": [(so.get("drc_magic") or {}).get("count"), (so.get("drc_klayout") or {}).get("count")],
            "lvs": (so.get("lvs") or {}).get("result"), "outline_um": [fin.get("width_um"), fin.get("height_um")], "area_um2": fin.get("area_um2"),
            "occupied": fin.get("utilization"), "wire_um": round(sum(v.get("total_length_um") or 0 for v in nets.values()), 1),
            "targets_lost": [t["metric"] for t in ((so.get("targets") or {}).get("lost_after_layout") or [])], "postsim": ps.get("views")}


def one(design, base):
    base = base if os.path.isabs(base) else os.path.join(ROOT, base)
    out = os.path.join(C.RUNS_DIR, "_scripted", "pull_in_eval", f"{design}_{os.path.basename(base)}")
    shutil.rmtree(out, ignore_errors=True)
    W.run_episode = lambda *a, **k: ({"steps": 0, "ended": "no worker in this evaluation", "final": None}, None)
    r = W.Run(design, run_dir=out, cfg={"routing_move_rounds": 1, "compaction_rounds": 0, "target_rounds": 0, "area_rounds": 0})
    before = brief(json.load(open(os.path.join(base, "run_record.json"))).get("signoff") or {})
    r.resume_from_signoff(base)
    r.set_stage("routing")
    t0 = time.time()
    mv = r.routing_moves()
    r.record["stages"]["routing"] = {"placement_moves": mv}
    so = r.signoff()
    return {"design": design, "base_run": os.path.relpath(base, ROOT), "run": os.path.relpath(out, ROOT), "before": before, "after": brief(so),
            "engine_step": mv.get("wires_pulled_in_by_the_engine"), "shorten_step": mv.get("nets_shortened_by_the_engine"), "widen_step": mv.get("supply_nets_widened_by_the_engine"),
            "seconds": round(time.time() - t0, 1)}


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("runs", nargs="+", help="design=run_dir")
    ap.add_argument("--out", required=True)
    a = ap.parse_args()
    res = []
    for x in a.runs:
        d, rd = x.split("=", 1)
        try:
            res.append(one(d, rd))
            b, af = res[-1]["before"], res[-1]["after"]
            print(f"{d} {os.path.basename(rd)}: {b['area_um2']} -> {af['area_um2']} um2, wire {b['wire_um']} -> {af['wire_um']} um, clean {af['clean']}, "
                  f"DRC {af['drc']}, LVS {af['lvs']}, kept {(res[-1]['engine_step'] or {}).get('kept')}", flush=True)
        except Exception as e:
            res.append({"design": d, "base_run": rd, "error": repr(e)[:400]})
            print(f"{d} {rd}: FAILED {e!r}", flush=True)
        os.makedirs(os.path.dirname(os.path.abspath(a.out)), exist_ok=True)
        json.dump(res, open(a.out, "w"), indent=1, default=str)
