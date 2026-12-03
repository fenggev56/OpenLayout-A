#!/usr/bin/env python3
"""Top-level tasks of an ADC bench on netlists of the whole converter in which ONE block is extracted (the others schematic).

  $OLA_PY scripts/adc_block_top_tasks.py <design> --tasks hb,power --tag <name> --view <label>=<module netlist> [--view ...]

The module netlists are the ones a block measurement writes (measure*/sim/module_pex.spice, module_rc.spice). The quick task
(loop2) already runs in every block measurement; this script is for the long tasks (hb: 4096 periods, SNDR / SFDR / THD) that
answer whether the converter still converts with that block. No model. Result: results/debug/adc_redo_cmp/<tag>.json
"""
import argparse, json, os, sys, time
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from ola import config as C, adcsim as A

p = argparse.ArgumentParser()
p.add_argument("design")
p.add_argument("--tasks", default="hb")
p.add_argument("--tag", required=True)
p.add_argument("--view", action="append", default=[])
p.add_argument("--no-sch", action="store_true")
a = p.parse_args()
d = {"name": a.design}
tb = A.testbench(d)
tasks = [t for t in a.tasks.split(",") if t in tb["tasks"] and tb["tasks"][t]["level"] == "top"]
views = {} if a.no_sch else {"sch": None}
for v in a.view:
    k, f = v.split("=", 1)
    assert os.path.exists(f), f
    views[k] = os.path.abspath(f)
wd = os.path.join(C.RUNS_DIR, "_scripted", "adc_block_top_tasks_" + a.tag)
os.makedirs(wd, exist_ok=True)
out = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "results", "debug", "adc_redo_cmp", a.tag + ".json")
t0 = time.time()
res = A.simulate(d, views, wd, False, tasks)
rec = {"design": a.design, "tasks": tasks, "what": A.bench_text(tb, tasks), "netlists": {k: os.path.relpath(f, os.path.dirname(C.RUNS_DIR)) for k, f in views.items() if f},
       "views": res, "seconds": round(time.time() - t0)}
if "sch" in res and "error" not in res["sch"]:
    rec["compare"] = A.compare(res, tb, tasks)
json.dump(rec, open(out, "w"), indent=1, default=str)
for k, r in res.items():
    print(k, json.dumps({m: x for m, x in r.items() if m != "tasks"}, default=str)[:400])
print("DONE", out, rec["seconds"], "s")
