#!/usr/bin/env python3
"""Does a PLL layout lock?  The closed loop under the bench of designs/<pll>/testbench.json, on the schematic and on the
extracted netlists of a finished run (C and R+C).

The flow's own PLL bench (ola/pllsim.py) is open loop: the control pin is held at the schematic's lock voltage, so it shows
how much slower the oscillator is after layout, not whether the loop still pulls it to the design frequency, and it does not
exercise the phase detector, the charge pump, the loop filter or the divider. Here the reference input gets its clock, the
control pin is left to the loop (it starts at the schematic's lock voltage) and the transient runs for --us microseconds.

  $OLA_PY scripts/pll_closed_loop.py <run dir> [--us 6] [--tag name] [--views sch,pex,rc]

Per view: output frequency over the last 20 % of the run and its ratio to the reference, the control voltage there, its drift
between the last two tenths, and the time after which the control voltage stays within 5 mV of its final value.
Writes results/debug/pll_lock_range/<tag>_closed_loop.json and .png. No model is used.
"""
import argparse, json, os, re, subprocess, sys, time
from concurrent.futures import ThreadPoolExecutor
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import numpy as np
from ola import config as C, pllsim as PS

ap = argparse.ArgumentParser()
ap.add_argument("run")
ap.add_argument("--us", type=float, default=6.0)
ap.add_argument("--tag", default="")
ap.add_argument("--views", default="sch,pex,rc")
a = ap.parse_args()
run = os.path.abspath(a.run)
name = json.load(open(os.path.join(run, "run_record.json")))["design"]
tb = PS.testbench({"name": name})
ctl, ref, outp, vdd = tb["control"][0], tb["ref"], tb["out"], tb["vdd"]
so = os.path.join(run, "signoff")
rc = next((p for p in (os.path.join(so, "extracted_rc_ports_fixed.spice"), os.path.join(so, "extracted_rc.spice")) if os.path.exists(p)), None)
views = {"sch": os.path.join(C.ROOT, "designs", name, "schematic.spice"), "pex": os.path.join(so, "extracted_pex.spice"), "rc": rc}
views = {k: v for k, v in views.items() if v and os.path.exists(v) and k in a.views.split(",")}
tag = a.tag or (name + "_" + os.path.basename(run))
wd = os.path.join(C.RUNS_DIR, "_scripted", "pll_closed_loop", tag)
tstop = a.us * 1e-6
N = outp["f_Hz"] / ref["f_Hz"]


def one(k):
    d = os.path.join(wd, k)
    os.makedirs(d, exist_ok=True)
    txt, _, _ = PS.deck({"name": name}, tb, views[k], {}, tstop)
    per = 1.0 / ref["f_Hz"]
    src = f"V{ref['pin']} {ref['pin']} 0 pulse(0 {vdd} 1n 50p 50p {per / 2 - 50e-12:.6g} {per:.6g})"
    txt, n1 = re.subn(rf"^V{re.escape(ref['pin'])} {re.escape(ref['pin'])} 0 0$", src, txt, flags=re.M)
    assert n1 == 1, "reference source line not found"
    ic = f"v({ctl['pin']})={ctl['lock_V']}"
    txt = re.sub(r"^\.ic (.*)$", lambda m: ".ic " + m.group(1) + " " + ic, txt, flags=re.M) if re.search(r"^\.ic ", txt, re.M) else txt.replace(".control", ".ic " + ic + "\n.control")
    txt, n2 = re.subn(r"^wrdata out\.txt .*$", f"wrdata out.txt v({outp['pin']}) v({ctl['pin']})", txt, flags=re.M)
    assert n2 == 1
    open(os.path.join(d, "deck.spice"), "w").write(txt)
    t0 = time.time()
    r = subprocess.run([PS.NGSPICE, "-b", "deck.spice"], cwd=d, capture_output=True, text=True, stdin=subprocess.DEVNULL)
    open(os.path.join(d, "ngspice.log"), "w").write(r.stdout + r.stderr)
    f = os.path.join(d, "out.txt")
    if not os.path.exists(f):
        return {"view": k, "error": "ngspice wrote no data: " + (r.stdout + r.stderr)[-300:], "runtime_s": round(time.time() - t0, 1)}
    arr = np.loadtxt(f, skiprows=1)
    os.remove(f)
    t, vo, vc = arr[:, 0], arr[:, 1], arr[:, 2]
    res = {"view": k, "runtime_s": round(time.time() - t0, 1), "tstop_us": a.us}
    # rising crossings of the output, frequency in ten windows
    i = np.where((vo[:-1] < vdd / 2) & (vo[1:] >= vdd / 2))[0]
    tc = t[i] + (vdd / 2 - vo[i]) / (vo[i + 1] - vo[i]) * (t[i + 1] - t[i])
    win = []
    for j in range(10):
        lo, hi = j * tstop / 10, (j + 1) * tstop / 10
        c = tc[(tc >= lo) & (tc < hi)]
        m = (t >= lo) & (t < hi)
        win.append({"t_us": [round(lo * 1e6, 2), round(hi * 1e6, 2)], "f_out_MHz": round((len(c) - 1) / (c[-1] - c[0]) / 1e6, 4) if len(c) > 2 else None,
                    "control_V": round(float(np.trapz(vc[m], t[m]) / (t[m][-1] - t[m][0])), 5)})
    res["windows"] = win
    c = tc[tc >= 0.8 * tstop]
    m = t >= 0.8 * tstop
    f_end = (len(c) - 1) / (c[-1] - c[0]) if len(c) > 2 else None
    v_end = float(np.trapz(vc[m], t[m]) / (t[m][-1] - t[m][0]))
    res["f_out_end_MHz"] = f_end and round(f_end / 1e6, 4)
    res["ratio_to_reference"] = f_end and round(f_end / ref["f_Hz"], 5)
    res["f_error_ppm"] = f_end and round((f_end / outp["f_Hz"] - 1) * 1e6, 1)
    res["control_end_V"] = round(v_end, 5)
    res["control_ripple_end_mV"] = round(float(vc[m].max() - vc[m].min()) * 1e3, 3)
    res["control_drift_last_two_tenths_mV"] = round((win[9]["control_V"] - win[8]["control_V"]) * 1e3, 3)
    # the control voltage averaged over one reference period: when does it stay within 5 mV of the end value
    nper = int(tstop * ref["f_Hz"])
    edges = np.arange(nper + 1) / ref["f_Hz"]
    idx = np.searchsorted(t, edges)
    avg = np.array([vc[idx[j]:idx[j + 1]].mean() if idx[j + 1] > idx[j] else np.nan for j in range(nper)])
    bad = np.where(np.abs(avg - v_end) > 0.005)[0]
    res["control_within_5mV_after_ns"] = round(float(edges[bad[-1] + 1]) * 1e9, 1) if len(bad) else 0.0
    res["swing_end_V"] = round(float(vo[m].max() - vo[m].min()), 3)
    res["locked"] = bool(f_end and abs(res["f_error_ppm"]) < 500 and abs(res["control_drift_last_two_tenths_mV"]) < 2.0
                         and res["control_within_5mV_after_ns"] < 0.8 * tstop * 1e9)
    res["_trace"] = [[round(float(edges[j]) * 1e6, 3), round(float(avg[j]), 5)] for j in range(nper) if not np.isnan(avg[j])]
    return res


with ThreadPoolExecutor(max_workers=3) as ex:
    rows = list(ex.map(one, list(views)))
od = os.path.join(C.ROOT, "results", "debug", "pll_lock_range")
os.makedirs(od, exist_ok=True)
out = {"design": name, "run": os.path.relpath(run, C.ROOT), "bench": f"closed loop, reference {ref['f_Hz'] / 1e6:g} MHz on {ref['pin']}, "
       f"{ctl['pin']} left to the loop and started at {ctl['lock_V']} V, {a.us:g} us", "design_f_MHz": outp["f_Hz"] / 1e6, "divide_ratio_expected": N,
       "locked_means": "output within 500 ppm of the design frequency over the last 20 % of the run, control voltage drifting under 2 mV "
                       "between the last two tenths and within 5 mV of its end value before 80 % of the run",
       "netlists": {k: os.path.relpath(v, C.ROOT) for k, v in views.items()}, "views": {r["view"]: {x: y for x, y in r.items() if x != "_trace"} for r in rows},
       "control_trace_us_V": {r["view"]: r.get("_trace") for r in rows}}
json.dump(out, open(os.path.join(od, tag + "_closed_loop.json"), "w"), indent=1)
try:
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    fig, ax = plt.subplots(figsize=(8, 3.6))
    lab = {"sch": "schematic", "pex": "extracted C", "rc": "extracted R+C"}
    for r in rows:
        if r.get("_trace"):
            tr = np.array(r["_trace"])
            ax.plot(tr[:, 0], tr[:, 1], label=f"{lab.get(r['view'], r['view'])}: {r.get('f_out_end_MHz')} MHz at the end")
    ax.set_xlabel("time (us)"), ax.set_ylabel(f"{ctl['pin']} (V), mean per reference period"), ax.grid(alpha=0.3), ax.legend(fontsize=8)
    ax.set_title(f"{name}: control voltage with the loop closed", fontsize=10)
    fig.tight_layout()
    fig.savefig(os.path.join(od, tag + "_closed_loop.png"), dpi=130)
except Exception as e:
    print("no picture:", repr(e)[:200])
for r in rows:
    print(json.dumps({x: y for x, y in r.items() if x not in ("_trace", "windows")}))
    for w in r.get("windows", []):
        print("   ", w)
