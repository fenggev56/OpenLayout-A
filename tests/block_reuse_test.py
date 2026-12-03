#!/usr/bin/env python3
"""Reuse of a finished block layout by a later run (ola/pllflow.py block_reuse, PllRun._without_pins).

A block with the same devices and FEWER pins than before (a net that left the block now stays inside it) needs no new layout:
the pin label goes, the dead end of its pin column is trimmed, DRC and LVS are checked. A block with a NEW pin, other devices
or other matched pairs is not reusable. The real case (if its runs are on disk): clkbuf of adc_prefasi2009 after the
deserializer, the only outside user of CLKB, became a synthesized block; the agents drew it again for 26.7 M tokens."""
import json, os, shutil, sys, tempfile
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from ola import config as C, pllflow as P
from ola.design import Design

fails = 0


def ok(c, text):
    global fails
    fails += not c
    print(("ok  " if c else "FAIL"), text)


N = {"matched_net_pairs": [["A", "B"]]}
old = {"devices": {"M1": {"w": 1}}, "pins": ["A", "B", "C", "VSS"], "notes": N}
ok(P.block_reuse(old, {**old}) == {"pins_now_internal": []}, "the very same block: reusable as it is")
ok(P.block_reuse(old, {**old, "pins": ["A", "B", "VSS"]}) == {"pins_now_internal": ["C"]}, "one pin fewer: reusable, C is internal now")
ok(P.block_reuse(old, {**old, "pins": ["VSS", "B", "A", "C"]}) == {"pins_now_internal": []}, "the same pins in another order: reusable")
ok(P.block_reuse(old, {**old, "pins": ["A", "B", "C", "VSS", "D"]}) is None, "a new pin: not reusable (the net has no column to the edge)")
ok(P.block_reuse(old, {**old, "devices": {"M1": {"w": 2}}}) is None, "another device size: not reusable")
ok(P.block_reuse(old, {**old, "notes": {"matched_net_pairs": []}}) is None, "other matched net pairs: not reusable")
ok(P.block_reuse({}, old) is None, "a record that cannot be read: not reusable")

new_run, old_run = os.path.join(C.RUNS_DIR, "adc_prefasi2009", "20261201_140956"), os.path.join(C.RUNS_DIR, "adc_prefasi2009", "20261129_075553")
if all(os.path.exists(os.path.join(r, "blocks", "clkbuf", "layout_state.json")) for r in (new_run, old_run)):
    class Log:
        def event(self, *a, **k): pass
        def md(self, t): pass

    class X: pass
    x = X()
    x.log = Log()
    sp = json.load(open(os.path.join(new_run, "blocks.json")))["clkbuf"]
    d = Design(sp["design_name"], sp["design"])
    how = P.block_reuse(json.load(open(os.path.join(old_run, "blocks", "clkbuf", "design.json"))), json.load(open(sp["design"])))
    ok(how == {"pins_now_internal": ["CLKB"]}, f"clkbuf of adc_prefasi2009, old layout for the new block: {how}")
    st = json.load(open(os.path.join(old_run, "blocks", "clkbuf", "layout_state.json")))
    tmp = tempfile.mkdtemp()
    try:
        got, rec = P.PllRun._without_pins(x, "clkbuf", d, st, how, os.path.join(tmp, "check"))
        ok(got is not None and rec["taken"] and rec["magic_drc"] == 0 and rec["klayout_drc"] == 0 and "match" in str(rec["lvs"]), f"taken after the checks: {rec}")
        ok(got is not None and "CLKB" not in [p["net"] for p in got["pins"]] and len(got["pins"]) == len(st["pins"]) - 1, "the pin label of CLKB is gone, the others stay")
        ok(rec["seconds"] < 120, f"in {rec['seconds']} s (the agents needed 1,850 s and 26.7 M tokens to draw it again)")
        ok("CLKB" in [p["net"] for p in st["pins"]], "the layout of the earlier run itself is not changed")
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
else:
    print("skip the real case: its runs are not on disk")
print(f"\n{fails} failure(s)")
sys.exit(1 if fails else 0)
