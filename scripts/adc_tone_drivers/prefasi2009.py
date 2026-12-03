"""Tone record of the prefasi2009 converter WITH the waveforms kept (evaluation only; started by scripts/adc_tone.py).

  python prefasi2009.py <variant> sch|post [cell=path ...]        env as eval_set/tools/adc_testbench/bench.py sets it

The dataset driver (sim_adc.py, task hb) runs the same record but keeps only the decisions of the quantiser. For a picture of
"analog signal in, digital signal out" the input, the loop-filter output, the bit stream and the parallel outputs of the
deserializer (DO0..DO3, LE) are kept here too. Nothing of the dataset is changed: the driver module is loaded as it is and its own
functions make the deck, run it and compute the metrics.
Outputs in $ADCB_OUT: <mode>_tone.json (metrics, timing, power) and <mode>_tone.npz (t, waves as float32, bits, tedge, the
equalised stream u and its power spectrum X).  SIM_NPER = clock periods (4096), OLA_TONE_DB = input level in dBFS (-4).
"""
import importlib.util, json, os, sys

drv = os.environ["OLA_TONE_DRIVER"]                       # .../designs/prefasi2009/sim_adc.py
argv = sys.argv[1:]
sys.argv = [drv, argv[0], argv[1], "tone"] + argv[2:]     # the driver module reads variant, mode and cell=path from sys.argv
sp = importlib.util.spec_from_file_location("sim_adc_tone", drv)
m = importlib.util.module_from_spec(sp)
sp.loader.exec_module(m)
import numpy as np                                        # noqa: E402

nper = int(os.environ.get("SIM_NPER", "4096"))
db = float(os.environ.get("OLA_TONE_DB", "-4"))
EXTRA = ["VIP", "VIN", "DO0", "DO1", "DO2", "DO3", "LE", "xdut.qrx", "xdut.o3p", "xdut.o3n"]
saves = list(dict.fromkeys(m.SV + EXTRA))
os.makedirs(m.dut.WORK, exist_ok=True)
q = m.D.build(dict(m.P))["params"]
fin = m.FIN
try:
    r = m.R.run_tl(dict(m.P), ("sine", fin, db, 0.0), nper, saves, tag=f"{m.MODE}_tone")
except Exception as e:                                     # a probe this netlist does not have: once more without the optional ones
    print("tone: first attempt failed (" + repr(e)[:200] + "); again without xdut.qrx", flush=True)
    saves = [s for s in saves if s != "xdut.qrx"]
    r = m.R.run_tl(dict(m.P), ("sine", fin, db, 0.0), nper, saves, tag=f"{m.MODE}_tone")
b, t, te = r["bits"], r["t"], r["tedge"]
W = {k.replace(".", "_"): v for k, v in r["wave"].items() if v is not None}
out = dict(nper=nper, fin=float(fin), db=db, fosd=float(m.FOSD), bw=float(m.D.SPEC["bw"][0]), vfs=float(m.D.VFS), wall=r["wall"], npts=r["npts"],
           power_W=r["power"], power_total_W=float(sum(r["power"].values())), mean=float(b.mean()), decisions=int(len(b)),
           transitions=int((b[1:] != b[:-1]).sum()), missing_probes=[s for s in saves if r["wave"].get(s) is None])
extra = {}
try:
    out["fc"] = float(m.M.limit_cycle(b, m.FOSD))
    out.update(m.tl_metrics(b, fin, None, q))
    bw = m.D.SPEC["bw"][0]
    u = m.M.equalize(b[None, :].astype(float), m.FOSD, bw, gain=q["vr1"])[0]
    extra = dict(u=u.astype("float32"), X=np.asarray(m.M.band_snr(u, m.FOSD, fin, bw)["X"], dtype="float64"))
except Exception as e:
    out["metrics_error"] = repr(e)[:300]
try:
    d = dict(t=t, tedge=te, bits=b, **W)
    out["timing"] = m.TIM.measure(d, verbose=False)
except Exception as e:
    out["timing_error"] = repr(e)[:300]
np.savez_compressed(f"{m.dut.WORK}/{m.MODE}_tone.npz", t=t, bits=b, tedge=te, **extra, **{k: v.astype("float32") for k, v in W.items()})
out["audit"] = m.dut.audit()
json.dump(out, open(f"{m.dut.WORK}/{m.MODE}_tone.json", "w"), indent=1, default=float)
print("RESULT " + json.dumps({k: out.get(k) for k in ("sndr", "snr", "thd", "sfdr_harm", "out_dBFS", "fc", "power_total_W", "wall", "decisions",
                                                      "transitions", "metrics_error", "timing_error", "missing_probes")}, default=float))
