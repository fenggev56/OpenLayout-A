#!/usr/bin/env python3
"""Why does a comparator layout not decide? The cell alone under the dataset's comparator bench, every node kept, for two
netlists with the same node names (the flat schematic of the block and its extracted netlist), and the first nodes that part.

  python scripts/adc_cmp_probe.py <design> <out dir> <name>=<cell netlist> [<name>=<cell netlist> ...]

A netlist is any file whose (last) subckt is the cell with the schematic's port names: blocks/<cell>/schematic.spice of a run,
blocks/<cell>/measure_*/sim/cell_pex.spice, or a hand-edited copy. Writes <out>/<name>/probe.npz and prints, per node, the
largest difference to the first netlist.
"""
import json, os, re, subprocess, sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)


def cell_copy(src, cell, out):
    txt = re.sub(r"\n\+", " ", open(src).read())
    L = []
    for l in txt.splitlines():
        t = l.split()
        if t and t[0].lower() == ".subckt":
            L.append(f".subckt {cell} " + " ".join(p for p in t[2:] if "=" not in p and p.upper() != "VSUBS"))
        else:
            L.append(re.sub(r"\bVSUBS\b", "VSS", l))
    os.makedirs(os.path.dirname(out), exist_ok=True)
    open(out, "w").write("\n".join(L) + "\n")
    return out


def run(design, name, netlist, out, cell="teq_comp"):
    from ola import adcsim as AS
    B = AS.bench()
    sp = B.spec(design)
    d = sp["driver"]
    out = os.path.abspath(out)
    os.makedirs(out, exist_ok=True)
    B.ensure_models()
    env = dict(os.environ, ADCB_SRC=B.SRC, ADCB_NGSPICE=B.ngspice(), ADCB_OUT=out, PYTHONDONTWRITEBYTECODE="1", SIM_NOCOPY="1", ADC_NPAR="1",
               OLA_TONE_DRIVER=os.path.join(B.SRC, "adc", "flow", "designs", d["design"], "sim_adc.py"))
    for k in ("ADC_PEX", "ADC_PEX_CELLS", "DUT_PEX", "DUT_TAG", "ADC_SIMTAG"):
        env.pop(k, None)
    net = cell_copy(netlist, cell, os.path.join(out, "cell.spice"))
    extra = B._handover(design, sp, "post", {cell: net}, None, out, env)
    log = os.path.join(out, "probe.log")
    with open(log, "w") as f:
        subprocess.run([sys.executable, os.path.join(ROOT, "scripts", "adc_tone_drivers", d["design"] + "_cmp_probe.py"), d["variant"], "post"] + extra,
                       cwd=out, env=env, stdout=f, stderr=subprocess.STDOUT)
    return os.path.exists(os.path.join(out, "probe.npz")), log


if __name__ == "__main__":
    a = sys.argv[1:]
    if len(a) < 3:
        sys.exit(__doc__)
    design, out = a[0], os.path.abspath(a[1])
    for x in a[2:]:
        n, p = x.split("=", 1)
        ok, log = run(design, n, os.path.abspath(p), os.path.join(out, n))
        print(n, "ok" if ok else "FAILED: " + (open(log).read().strip().splitlines() or ["?"])[-1][:300])
