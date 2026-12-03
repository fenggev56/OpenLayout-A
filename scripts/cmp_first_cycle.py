#!/usr/bin/env python3
"""Where a clocked comparator decides in its FIRST clock period after start-up, against the periods after it.

  source env.sh; $OLA_PY scripts/cmp_first_cycle.py <design> <netlist> [<netlist> ...] [--pairs] [--out folder] [--corner tt]

The held-input check of the comparator bench (eval_set/tools/cmp_testbench) starts each of its two runs from the DC operating
point and counts the first decision like the others. Here the same deck is run with the input stepped from -span to +span
(default 3 mV in 0.125 mV steps) for `periods` clock periods; per period the input at which the decision turns over is found.
A layout whose steady-state offset is trimmed to zero can still turn over far from zero in the first period: the nodes the
clock has not reset yet start from other voltages, and an imbalance that was cancelled for the steady state is not cancelled
for that start.

--pairs  also every netlist with the wire capacitors of ONE matched net pair made a mirror image (debug.symmetrised_wire_c),
         and with all pairs: the pair whose mirroring brings the first-period threshold back is the one that causes it.
Reference data (the decks) is read here, as in ola/postsim.py; nothing of it reaches an agent."""
import argparse, importlib.util, json, os, re, shutil, subprocess, sys
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
from ola import config as C, postsim as PS, debug as DBG
from concurrent.futures import ThreadPoolExecutor


def bench():
    sp = importlib.util.spec_from_file_location("cmp_bench", os.path.join(C.TEST_DATA, "cmp_testbench", "bench.py"))
    B = importlib.util.module_from_spec(sp)
    sp.loader.exec_module(B)
    return B


def thresholds(B, ref, netlist, wd, corner="tt", span=3e-3, step=1.25e-4, periods=3, probes=()):
    """[the input (mV) at which the decision of period k turns from - to +, k = 0..periods-1]; None when it never turns inside
    the span. With probes: also {node: [voltage at t = 0 with the input at 0]}."""
    bj = json.load(open(os.path.join(ref, "bench.json")))
    cell = f"cmp_{bj['id']}"
    block, count = B.dut(netlist, cell, bj["ports"])
    text = B.deck(open(os.path.join(ref, "testbench", f"tb_held_{corner}.sp")).read(), cell, block, count, C.PDK_ROOT)
    head, ctl = text.split(".control", 1)
    m = re.search(r"tran\s+(\S+)\s+(\S+)", ctl)
    tstep, tstop = m.group(1), float(m.group(2))
    ats = [float(x) for x in re.findall(r"meas tran a\d+ find v\((\w+)\) at=(\S+)", ctl) and [a for _, a in re.findall(r"meas tran a\d+ find v\((\w+)\) at=(\S+)", ctl)]]
    o1, o2 = re.search(r"meas tran a0 find v\((\w+)\)", ctl).group(1), re.search(r"meas tran b0 find v\((\w+)\)", ctl).group(1)
    ats = sorted(set(ats))[:periods]
    n = int(round(2 * span / step))
    xs = [round(-span + i * step, 9) for i in range(n + 1)]
    L = [head, ".control"]
    for x in xs:
        L += [f"alter vxd dc = {x}", f"tran {tstep} {ats[-1] + 1e-10}"]
        for k, at in enumerate(ats):
            L += [f"meas tran a{k} find v({o1}) at={at}", f"meas tran b{k} find v({o2}) at={at}", f"let d{k} = a{k} - b{k}"]
        L += ["echo " + str(x) + " " + " ".join(f'"$&d{k}"' for k in range(len(ats))) + " >> sweep.txt", "destroy all"]
    L += [".endc", ".end"]
    shutil.rmtree(wd, ignore_errors=True)
    os.makedirs(wd)
    shutil.copy(os.path.join(os.path.dirname(B.__file__), "dataset", "tools", "spiceinit"), os.path.join(wd, ".spiceinit"))
    open(os.path.join(wd, "sweep.sp"), "w").write("\n".join(L) + "\n")
    r = subprocess.run([PS.NGSPICE, "-b", "sweep.sp"], cwd=wd, capture_output=True, text=True, stdin=subprocess.DEVNULL,
                       env=dict(os.environ, OMP_NUM_THREADS="1"))
    open(os.path.join(wd, "ngspice.log"), "w").write(r.stdout + r.stderr)
    rows = [[float(v) for v in l.split()] for l in open(os.path.join(wd, "sweep.txt"))] if os.path.exists(os.path.join(wd, "sweep.txt")) else []
    out = []
    for k in range(len(ats)):
        th = None
        for a, b in zip(rows, rows[1:]):
            if (a[1 + k] > 0) != (b[1 + k] > 0):
                th = round((a[0] + b[0]) / 2 * 1e3, 4)
                break
        if th is None and rows:
            th = "above +span" if rows[-1][1 + k] < 0 else "below -span" if rows[0][1 + k] > 0 else None
        out.append(th)
    return out


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("design")
    ap.add_argument("netlists", nargs="+")
    ap.add_argument("--pairs", action="store_true")
    ap.add_argument("--out", default=None)
    ap.add_argument("--corner", default="tt")
    ap.add_argument("--span", type=float, default=3.0)
    ap.add_argument("--step", type=float, default=0.125)
    a = ap.parse_args()
    B = bench()
    ref = os.path.join(C.EVAL_SET, "cmp", a.design, "reference")
    out = os.path.abspath(a.out or os.path.join(ROOT, "results", "debug", "cmp_layout", "first_cycle", a.design))
    os.makedirs(out, exist_ok=True)
    from ola.design import Design
    pairs = [tuple(p) for p in Design(a.design).matched_net_pairs()]
    jobs = []
    for i, n in enumerate(a.netlists):
        tag = f"n{i}"
        jobs.append((tag, os.path.abspath(n), n))
        if a.pairs:
            for j, p in enumerate([None] + pairs):
                v = os.path.join(out, f"{tag}_sym_{'all' if p is None else '_'.join(p)}.spice")
                ch = DBG.symmetrised_wire_c(os.path.abspath(n), v, pairs if p is None else [p])
                jobs.append((f"{tag}_sym_{'all' if p is None else '_'.join(p)}", v, f"{n}: wire capacitors of {'all pairs' if p is None else ' ~ '.join(p)} mirrored (largest change {ch} fF)"))
    with ThreadPoolExecutor(min(16, len(jobs))) as ex:
        res = list(ex.map(lambda j: thresholds(B, ref, j[1], os.path.join(out, "sim_" + j[0]), a.corner, a.span * 1e-3, a.step * 1e-3), jobs))
    R = [{"what": j[2], "netlist": j[1], "turnover_mV_per_period": r} for j, r in zip(jobs, res)]
    json.dump({"design": a.design, "corner": a.corner, "rows": R}, open(os.path.join(out, "first_cycle.json"), "w"), indent=1)
    for r in R:
        print(r["turnover_mV_per_period"], "|", r["what"])
