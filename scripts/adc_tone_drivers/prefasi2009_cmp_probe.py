"""The quantiser comparator of prefasi2009 alone with EVERY node kept (evaluation / debugging; started by scripts/adc_cmp_probe.py).

  python prefasi2009_cmp_probe.py <variant> post teq_comp=<netlist>       env as bench.py sets it; output $ADCB_OUT/probe.npz

Same deck as the dataset's comparator bench (bench/cmpcell.py: bias cell, 10 fF loads, 816 MHz clock), input +a for two clock
periods then -a for two, for a = 300 mV and 30 mV.
"""
import importlib.util, json, os, sys

drv = os.environ["OLA_TONE_DRIVER"]
argv = sys.argv[1:]
sys.argv = [drv, argv[0], argv[1], "probe"] + argv[2:]
sp = importlib.util.spec_from_file_location("sim_adc_probe", drv)
m = importlib.util.module_from_spec(sp)
sp.loader.exec_module(m)
import numpy as np                                        # noqa: E402
import cmpcell as CC                                      # noqa: E402
import adc_ext as AE                                      # noqa: E402
import opx                                                # noqa: E402

dz = m.D.build(dict(m.P))
q = dz["params"]
vdd, vcm, ib, T = q["vdd"], q["vcm"], q["ibt"], 1 / q["fosd"]
pts, seq, t = [(0.0, 0.3)], [], 2 * T
for a in (0.3, 0.03):
    for s in (+1, -1, +1, -1):
        pts += [(t + 0.25 * T, pts[-1][1]), (t + 0.25 * T + 50e-12, s * a)]
        seq.append((t + T, s, a))
        t += 2 * T
tstop = t + T
sp_ = " ".join(f"{tt:.6g} {vcm + v / 2:.7g}" for tt, v in pts)
sn_ = " ".join(f"{tt:.6g} {vcm - v / 2:.7g}" for tt, v in pts)
body = CC._body(dz, vdd, ib, 10e-15) + [f"VIP INP 0 pwl({sp_})", f"VIN INN 0 pwl({sn_})", CC._clk(T, vdd)]
d, _ = AE.sim(body, ["save all", f"tran 5p {tstop:.6g} 0 5p", "write @OUT@.raw"], "probe", opx.OPDIR)
keep = {k: np.asarray(v, dtype="float64") for k, v in d.items() if hasattr(v, "__len__")}
np.savez_compressed(os.path.join(os.environ["ADCB_OUT"], "probe.npz"), **{k.replace("(", "_").replace(")", "").replace(".", "_").replace("#", "_"): v for k, v in keep.items()})
json.dump({"keys": sorted(keep), "seq": seq, "T": T, "vdd": vdd, "vcm": vcm, "ib": ib}, open(os.path.join(os.environ["ADCB_OUT"], "probe.json"), "w"), indent=1)
print("RESULT", len(keep), "signals,", len(keep.get("time", [])), "points")
