#!/usr/bin/env python3
"""Where does the post-layout frequency loss of a PLL layout come from?

  $OLA_PY scripts/pll_pex_debug.py <run folder> [--sweep] [--out <folder>]

Runs the lock point of the open-loop bench (ola/pllsim.py) on variants of the netlists and prints the output frequency of each:

  sch            the schematic of designs/<pll>/ (devices with W, L, m only: no drain / source areas)
  sch_areas      the same with drain / source areas (0.29 um of diffusion on each side, as the dataset netlists have)
  dev_only       the extracted netlist without any capacitor: the devices as drawn (their real drain / source areas)
  osc_only       + only the capacitors that touch a net of the oscillator block
  rest_only      + only the capacitors that touch no net of the oscillator block
  stage_only     + only the capacitors on the oscillator's stage outputs (nets that drive a gate)
  inner_only     + only the capacitors on the oscillator's other nets (nodes inside a stage)
  osc_fixed      + only oscillator-net capacitors to a supply, ground or control pin
  osc_coupling   + only oscillator-net capacitors to another signal
  full           the extracted netlist (C)
  dev_no_added   dev_only without the dummies that are a real load on a net (see ola/pllsim.py added_devices)
  full_no_added  full without those dummies
  osc_wire_x0.5  full_no_added with every capacitor on an oscillator net halved (x0.25: quartered): what shorter wires would give
  --sweep        dev_only with the same extra capacitance on every stage output (2, 5, 10, 20, 40 fF)

The oscillator block is the block that holds the nets the bench kicks. Also prints each oscillator net's wire
capacitance (to fixed nets / to signals) next to the gate + junction capacitance of the devices on it.
Results: <run>/signoff/pex_debug/pex_debug.json
"""
import argparse, json, os, re, sys
from concurrent.futures import ThreadPoolExecutor

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
from ola import config as C, pllsim as PS
from ola.engine import net_caps, cap_fF


def split(pex):
    head, caps = [], []
    for l in open(pex):
        t = l.split()
        (caps if len(t) >= 4 and t[0].startswith("C") else head).append(l)
    end = [l for l in head if l.lower().startswith(".ends")]
    return [l for l in head if not l.lower().startswith(".ends")], caps, end or [".ends\n"]


def write(path, head, caps, end, extra=()):
    open(path, "w").write("".join(head) + "".join(caps) + "".join(extra) + "".join(end))
    return path


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("run"); ap.add_argument("--sweep", action="store_true"); ap.add_argument("--out")
    a = ap.parse_args()
    run = os.path.abspath(a.run)
    name = json.load(open(os.path.join(run, "run_record.json")))["design"]
    D = json.load(open(os.path.join(C.DESIGNS_DIR, name, "design.json")))
    tb = PS.testbench({"name": name})
    blocks = json.load(open(os.path.join(run, "blocks.json")))
    kick = {n for pair in tb.get("kick", []) for n in pair}
    held = {s["pin"] for s in tb["sources"]} | {c["pin"] for c in tb["control"]} | set(tb["ground"]) | {"VSUBS", "0"}
    held |= {n for n, r in D["nets"].items() if r.get("type") in ("supply", "bias")}
    osc_block, osc = [], set()
    for b, r in blocks.items():
        for inst in r["instances"]:
            nets = set(inst["netmap"].values())
            if kick & nets:
                osc_block.append(b) if b not in osc_block else None
                osc |= nets - held
    stage = {n for n in osc if any(c.endswith(".G") for c in D["nets"].get(n, {}).get("connections", []))}
    inner = osc - stage
    osc_block = " + ".join(osc_block)
    print(f"oscillator block {osc_block}: {len(stage)} stage outputs {sorted(stage)}, {len(inner)} inner nets")

    pex = os.path.join(run, "signoff", "extracted_pex.spice")
    out = os.path.abspath(a.out or os.path.join(run, "signoff", "pex_debug"))
    os.makedirs(out, exist_ok=True)
    head, caps, end = split(pex)
    nets = lambda l: l.split()[1:3]
    sel = {
        "dev_only": [],
        "osc_only": [l for l in caps if set(nets(l)) & osc],
        "rest_only": [l for l in caps if not set(nets(l)) & osc],
        "stage_only": [l for l in caps if set(nets(l)) & stage],
        "inner_only": [l for l in caps if set(nets(l)) & inner and not set(nets(l)) & stage],
        "osc_fixed": [l for l in caps if set(nets(l)) & osc and set(nets(l)) & held],
        "osc_coupling": [l for l in caps if set(nets(l)) & osc and not set(nets(l)) & held],
        "full": caps,
    }
    sch = os.path.join(C.DESIGNS_DIR, name, "schematic.spice")
    views = {"sch": sch, "sch_areas": PS.schematic_view(name, out)}
    for k, cl in sel.items():
        views[k] = write(os.path.join(out, k + ".spice"), head, cl, end)
    added = PS.added_devices(sch, pex, held)
    live = [x for x in added if x["loads"]]
    print(f"devices in the layout that the schematic does not have: {len(added)}, of them a real load on a net: {len(live)}")
    for x in live:
        print("   ", x["line"][:110])
    wire = [l for l in caps if set(nets(l)) & osc]                 # the oscillator's wire capacitors, scaled: what shorter wires would give
    rest = [l for l in caps if not set(nets(l)) & osc]
    scale = lambda l, k: " ".join(l.split()[:3] + [f"{cap_fF(l.split()[3]) * k:.5g}f"]) + "\n"
    drop = {x["line"] for x in live}
    head2 = [l for l in head if l.strip() not in drop]
    if live:
        views["dev_no_added"] = write(os.path.join(out, "dev_no_added.spice"), head2, [], end)
        views["full_no_added"] = write(os.path.join(out, "full_no_added.spice"), head2, caps, end)
    for k in (0.5, 0.25):
        views[f"osc_wire_x{k}"] = write(os.path.join(out, f"osc_wire_x{k}.spice"), head2, rest + [scale(l, k) for l in wire], end)
    if a.sweep:
        for c in (2, 5, 10, 20, 40):
            views[f"dev+{c}fF"] = write(os.path.join(out, f"dev_plus_{c}fF.spice"), head, [], end,
                                        [f"Cdbg{i} {n} VSS {c}f\n" for i, n in enumerate(sorted(stage))])
    lock = {c["pin"]: c["lock_V"] for c in tb["control"]}
    ts = PS._tstop(tb, 0.3 * tb["out"]["f_Hz"], div=False)
    with ThreadPoolExecutor(max_workers=PS.PAR) as ex:
        res = dict(zip(views, ex.map(lambda k: PS._safe({"name": name}, tb, views[k], lock, os.path.join(out, "sim"), k.replace("+", "_").replace(".", "p"), ts), views)))
    f0, fd = res["sch"].get("f_out_Hz"), res["dev_only"].get("f_out_Hz")
    print(f"\n{'netlist':14s} {'f_out MHz':>10s} {'vs sch':>8s} {'vs dev_only':>12s}   capacitors")
    for k, r in res.items():
        f = r.get("f_out_Hz")
        if not f:
            print(f"{k:14s} {'-':>10s}   {r.get('error', 'no oscillation seen')}")
            continue
        n = len(sel[k]) if k in sel else ""
        k = k.replace("osc_wire_x", "osc wire x")
        print(f"{k:14s} {f / 1e6:10.1f} {100 * (f / f0 - 1):7.1f}% {100 * (f / fd - 1):11.1f}%   {n}")

    # each oscillator net: wire capacitance against the capacitance of the devices on it
    from ola import checks as K
    from ola.design import Design
    DD = Design(name)
    tot, pair = net_caps(pex)
    rows = []
    for n in sorted(osc, key=lambda n: -tot.get(n, 0)):
        fx = sum(v for k, v in pair.items() if n in k and (set(k) - {n}) & held)
        try:
            dev = K.device_load_fF(DD, n)
        except Exception:
            dev = None
        rows.append({"net": n, "stage_output": n in stage, "wire_fF": round(tot.get(n, 0), 2), "to_fixed_fF": round(fx, 2),
                     "to_signals_fF": round(tot.get(n, 0) - fx, 2), "device_fF": None if dev is None else round(dev, 2)})
    print(f"\n{'net':14s} {'wire fF':>8s} {'to fixed':>9s} {'to signals':>11s} {'device fF':>10s}")
    for r in rows:
        print(f"{r['net']:14s} {r['wire_fF']:8.2f} {r['to_fixed_fF']:9.2f} {r['to_signals_fF']:11.2f} {str(r['device_fF']):>10s}" + ("" if r["stage_output"] else "   (inner)"))
    json.dump({"run": os.path.relpath(run, ROOT), "oscillator_block": osc_block, "stage_outputs": sorted(stage), "inner_nets": sorted(inner),
               "f_out_Hz": {k: r.get("f_out_Hz") for k, r in res.items()}, "nets": rows,
               "added_devices_that_load_a_net": [x["line"] for x in live]}, open(os.path.join(out, "pex_debug.json"), "w"), indent=1)
    print("\nwrote", os.path.join(out, "pex_debug.json"))


if __name__ == "__main__":
    main()
