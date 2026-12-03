#!/usr/bin/env python3
"""Can the loop still reach the design frequency after layout?  The open-loop PLL bench holds the control pin at the schematic's
lock voltage; an extracted oscillator is slower there. This script steps the control voltage on every view (schematic, C, R+C)
and reports the voltage at which the output reaches the design frequency (testbench.json: out.f_Hz), if it does.

  $OLA_PY scripts/pll_lock_range.py <run dir> [--volts 0.48,0.55,...] [--tag name]
Writes results/debug/pll_lock_range/<tag>.json. No model is used.
"""
import argparse, json, os, sys
from concurrent.futures import ThreadPoolExecutor
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from ola import config as C, pllsim as PS

ap = argparse.ArgumentParser()
ap.add_argument("run")
ap.add_argument("--volts", default="")
ap.add_argument("--tag", default="")
a = ap.parse_args()
run = os.path.abspath(a.run)
name = json.load(open(os.path.join(run, "run_record.json")))["design"]
tb = PS.testbench({"name": name})
tb = tb[0] if isinstance(tb, tuple) else tb
ctl = tb["control"][0]
so = os.path.join(run, "signoff")
rc = next((p for p in (os.path.join(so, "extracted_rc_ports_fixed.spice"), os.path.join(so, "extracted_rc.spice")) if os.path.exists(p)), None)
views = {"sch": os.path.join(C.ROOT, "designs", name, "schematic.spice"), "pex": os.path.join(so, "extracted_pex.spice"), "rc": rc}
views = {k: v for k, v in views.items() if v and os.path.exists(v)}
volts = [float(x) for x in a.volts.split(",")] if a.volts else [round(ctl["lock_V"] + 0.1 * i, 4) for i in range(0, 8) if ctl["lock_V"] + 0.1 * i <= tb["vdd"] - 0.2]
tag = a.tag or (name + "_" + os.path.basename(run))
wd = os.path.join(C.RUNS_DIR, "_scripted", "pll_lock_range", tag)
fn = tb["out"]["f_Hz"]
jobs = [(k, v) for k in views for v in volts]
ts = PS._tstop(tb, 0.6 * fn, div=False)


def one(j):
    k, v = j
    r = PS._safe({"name": name}, tb, views[k], {ctl["pin"]: v}, os.path.join(wd, k), "v%04d" % round(v * 1000), ts)
    return {"view": k, "V": v, "f_out_MHz": r.get("f_out_Hz") and round(r["f_out_Hz"] / 1e6, 2), "swing_V": r.get("swing_V"), "error": r.get("error"), "runtime_s": r.get("runtime_s")}


with ThreadPoolExecutor(max_workers=int(os.environ.get("OLA_SIM_PAR", "8"))) as ex:
    rows = list(ex.map(one, jobs))
out = {"design": name, "run": os.path.relpath(run, C.ROOT), "control_pin": ctl["pin"], "lock_V_schematic": ctl["lock_V"], "design_f_MHz": fn / 1e6, "netlists": {k: os.path.relpath(v, C.ROOT) for k, v in views.items()}, "points": rows, "reaches": {}}
for k in views:
    p = sorted((r["V"], r["f_out_MHz"]) for r in rows if r["view"] == k and r["f_out_MHz"])
    hit = None
    for (v0, f0), (v1, f1) in zip(p, p[1:]):
        if (f0 - fn / 1e6) * (f1 - fn / 1e6) <= 0 and f1 != f0:
            hit = round(v0 + (fn / 1e6 - f0) / (f1 - f0) * (v1 - v0), 4)
            break
    out["reaches"][k] = {"control_V_for_design_frequency": hit, "f_max_MHz": max((f for _, f in p), default=None), "f_at_schematic_lock_MHz": p[0][1] if p else None}
od = os.path.join(C.ROOT, "results", "debug", "pll_lock_range")
os.makedirs(od, exist_ok=True)
json.dump(out, open(os.path.join(od, tag + ".json"), "w"), indent=1)
for r in rows:
    print(r)
print(json.dumps(out["reaches"], indent=1))
