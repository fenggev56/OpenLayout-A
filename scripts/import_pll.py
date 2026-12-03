#!/usr/bin/env python3
"""Import PLL topologies (hierarchical netlists) from the PLL dataset and check the flattening with netgen.

  scripts/import_pll.py schober2016 shi2007 williams2004 [--variant base]

Writes designs/pll_<name>/ (design.json flat, hier.json, schematic.spice, original.spice) and compares the flat netlist with
the original hierarchical one (netgen, schematic against schematic): they must match uniquely.
"""
import argparse, json, os, subprocess, sys, tempfile
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from ola import config as C, hier as H

SRC = os.path.join(C.SOURCE_DATA, "pll_layout_opt", "dataset_building", "pll", "pll_variants")


def check(dname):
    d = os.path.join(C.DESIGNS_DIR, dname)
    top = json.load(open(os.path.join(d, "hier.json")))["top"]
    w = tempfile.mkdtemp(prefix="ola_imp_")
    rpt = os.path.join(w, "cmp.txt")
    r = subprocess.run(["netgen", "-batch", "lvs", f"{d}/schematic.spice {dname}", f"{d}/original.spice {top}", C.NETGEN_SETUP, rpt],
                       cwd=w, capture_output=True, text=True, stdin=subprocess.DEVNULL)
    txt = (open(rpt).read() if os.path.exists(rpt) else "") + r.stdout
    return "Circuits match uniquely." in txt and "do not match" not in txt, rpt


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("names", nargs="+")
    ap.add_argument("--variant", default="base")
    a = ap.parse_args()
    for n in a.names:
        out = H.import_pll(SRC, n, a.variant)
        out, hier = H.load(out["name"])
        ok, rpt = check(out["name"])
        blocks = H.default_partition(hier)
        bad = H.check_partition(hier, out["devices"], blocks)
        print(f"{out['name']}: {len(out['devices'])} devices, {len(out['nets'])} nets, {len(out['notes']['matching'])} matched pairs, "
              f"{len(out['notes']['matched_net_pairs'])} matched net pairs, split wide devices {len(hier['split_devices'])}; "
              f"flat == original: {'YES' if ok else 'NO  (' + rpt + ')'}")
        print(f"   default partition ({len(blocks)} blocks{', INVALID: ' + str(bad[:2]) if bad else ''}): " +
              "; ".join(f"{b['name']}[{'+'.join(b['roots'])}{' +' + str(len(b['devices'])) + ' loose' if b['devices'] else ''}]" for b in blocks))
