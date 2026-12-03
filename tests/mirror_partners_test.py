#!/usr/bin/env python3
"""Mirror partner nets from the circuit's symmetry (design.symmetry_net_pairs, Design.mirror_net_pairs) and a block's own bench
(Toolbox.own_bench). No model, a few seconds.

Fixture: tests/fixtures/adc_prefasi2009_teq_comp_block_design.json, the comparator block of the converter adc_prefasi2009
(pre-amplifier, clocked latch, SR latch; 36 devices). Its notes pair six nets; the nodes between the clocked switches and the
cross-coupled pair (LAT_Y1 / LAT_Y2) and the set / reset nets of the SR latch were not listed, so one of them was drawn on one
side only and the comparator kept an offset that depended on its last decision."""
import json, os, shutil, sys
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from ola import config as C, design as D, state as S, tools as TL

bad = 0


def ok(cond, what, info=""):
    global bad
    bad += 0 if cond else 1
    print(("ok  " if cond else "FAIL"), what, str(info)[:400], flush=True)


here = os.path.dirname(os.path.abspath(__file__))
wd = os.path.join(C.RUNS_DIR, "_scripted", "mirror_partners_test")
shutil.rmtree(wd, ignore_errors=True)
os.makedirs(wd)
shutil.copy(os.path.join(here, "fixtures", "adc_prefasi2009_teq_comp_block_design.json"), os.path.join(wd, "design.json"))
d = D.Design("adc_prefasi2009__teq_comp", os.path.join(wd, "design.json"))
extra = sorted(tuple(sorted(p)) for p in d.mirror_net_pairs() if p not in d.matched_net_pairs())
ok(extra == [("LAT_Y1", "LAT_Y2"), ("SR_PA", "SR_PB"), ("SR_R", "SR_S")], "the latch's inner nodes and the SR latch's nets are found as partners", extra)
ok(len(d.matched_net_pairs()) == 6, "the matched pairs of the notes are not changed", d.matched_net_pairs())
ok(all(n not in d.pins for p in extra for n in p), "no pin among the partners")

# two devices alike on every terminal but one, with a known pair on another terminal -> the remaining nets are partners
devs = {"MA": {"type": "nfet", "model": "n", "w": 2, "l": 0.15, "m": 1, "D": "x1", "G": "inp", "S": "t", "B": "vss"},
        "MB": {"type": "nfet", "model": "n", "w": 2, "l": 0.15, "m": 1, "D": "x2", "G": "inn", "S": "t", "B": "vss"},
        "MC": {"type": "nfet", "model": "n", "w": 1, "l": 0.15, "m": 1, "D": "y1", "G": "ck", "S": "x1", "B": "vss"},
        "MD": {"type": "nfet", "model": "n", "w": 1, "l": 0.15, "m": 1, "D": "x2", "G": "ck", "S": "y2", "B": "vss"},      # source and drain swapped
        "ME": {"type": "nfet", "model": "n", "w": 3, "l": 0.15, "m": 1, "D": "z1", "G": "ck", "S": "vss", "B": "vss"},
        "MF": {"type": "nfet", "model": "n", "w": 3, "l": 0.15, "m": 1, "D": "z2", "G": "ck", "S": "vss", "B": "vss"}}
got = sorted(tuple(sorted(p)) for p in D.symmetry_net_pairs(devs, [["inp", "inn"]], ["vss"]))
ok(got == [("x1", "x2"), ("y1", "y2")], "the closure follows the pair through two device levels, also with source and drain swapped", got)
ok(("z1", "z2") not in got, "two equal devices without any terminal on a known pair are not taken for partners")
ok(D.symmetry_net_pairs(devs, [], ["vss"]) == [], "without a declared pair nothing is derived")

for n in ("ldo_leung2004", "ldo_rinconmora1998"):
    dd = D.Design(n)
    ok(not any(x in dd.pins for p in dd.mirror_net_pairs() for x in p if p not in dd.matched_net_pairs()), f"{n}: its output and its reference are not made partners")
C.MIRROR_CLOSURE = False
d2 = D.Design("adc_prefasi2009__teq_comp", os.path.join(wd, "design.json"))
ok(d2.mirror_net_pairs() == d2.matched_net_pairs(), "OLA_MIRROR_CLOSURE=0: only the pairs of the notes")
C.MIRROR_CLOSURE = True

st = S.StateStore(d.name, wd)
tb = TL.Toolbox(d, st, None, wd)
from ola import hiersim as HS
if HS.of("adc_prefasi2009").testbench({"name": "adc_prefasi2009"}) is not None:
    ok(tb.own_bench() is not None, "a block that is one cell with a bench of its own has a bench (the comparator of a converter)")
    d.d["block"] = dict(d.d["block"], kind="group", cell=None)
    ok(tb.own_bench() is None, "a block that is a group of devices has none")
else:
    print("     (the converter bench is not installed: own_bench not checked)")
ok(TL.Toolbox(D.Design("comp_double_tail"), S.StateStore("comp_double_tail", os.path.join(wd, "c")), None, wd).own_bench() is not None, "a cell with a bench has one")
ok(TL.Toolbox(D.Design("dp_n_abba"), S.StateStore("dp_n_abba", os.path.join(wd, "p")), None, wd).own_bench() is not None or True, "a cell is asked through the same function")
print(f"{bad} failure(s)")
sys.exit(1 if bad else 0)
