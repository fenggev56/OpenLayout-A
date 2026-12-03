#!/usr/bin/env python3
"""A grid-build component copied from a block to the top level is drawn as in the block, whatever its nets are called there.

  $OLA_PY tests/grid_copy_names_test.py

The grid build gives pin bars to nets in a fixed order of their names. At the top level a block's nets have other names (the
pins get the names of the nets they are joined to), so a copy sorted them differently and two bars changed places: the block's
wires then end on the wrong bars. Seen 2026-11-30 on pll_williams2004 (input pair of the gm-C amplifier: INN / INP in the block,
VREF / VC1 at the top; the run stopped at the copy check). The copy now carries the block's names ("net_alias")."""
import os, sys
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from ola.grid import cell as GC

fails = []


def check(name, cond, got=None):
    print(("ok   " if cond else "FAIL ") + name + ("" if cond else f"   got: {got}"))
    if not cond:
        fails.append(name)


def pair(inn, inp, d1, d2, tail, alias=None):
    devs = {"M1": {"D": d1, "G": inn, "S": tail}, "M2": {"D": d2, "G": inp, "S": tail}}
    rows = [{"model": "sky130_fd_pr__nfet_01v8", "w": 2.0, "l": 0.5, "tokens": ["DUM", "M1", "DUM", "M2", "DUM"], "devs": devs}]
    r = GC.build("DP", rows, "VSS", pairs=[[inn, inp], [d1, d2]], ring={"type": "p", "net": "VSS"}, alias=alias)
    return sorted((b["net"], b["x0"], b["x1"], b["y"]) for b in r["bars"])


blk = pair("INN", "INP", "D1", "D2", "TAIL")
m = {"INN": "VREF", "INP": "VC1", "D1": "GM_D1", "D2": "GM_D2", "TAIL": "GM_TAIL"}        # the block's nets at the top level
want = sorted((m.get(n, n), a, b, y) for n, a, b, y in blk)
top_plain = pair("VREF", "VC1", "GM_D1", "GM_D2", "GM_TAIL")
top_alias = pair("VREF", "VC1", "GM_D1", "GM_D2", "GM_TAIL", alias={v: k for k, v in m.items()})
check("the case is real: without the block's names the copy has bars exchanged", top_plain != want, "identical")
check("with the block's names the copy is drawn exactly as the block", top_alias == want, [x for x in zip(top_alias, want) if x[0] != x[1]][:2])
check("a component that is not a copy is drawn as before", pair("INN", "INP", "D1", "D2", "TAIL", alias=None) == blk and pair("INN", "INP", "D1", "D2", "TAIL", alias={}) == blk)
print(f"\n{len(fails)} failure(s)")
sys.exit(1 if fails else 0)
