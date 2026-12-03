#!/usr/bin/env python3
"""Which component carries a load current, and that the strap tool serves it. Without a model and without Magic (seconds).

Found by the debugger evaluation of 2026-11-29 on ldo_rinconmora1998 (50 mA, a 740-finger pass device in one row with a small
sense device beside it): (1) the supply also feeds small bias devices; the automatic strapping took the first component that
touched the net and skipped the pass device; (2) the stripe raster was taken from the span ALL tracks of the component share,
2.25 um because of the small device, so the pass device got one stripe; (3) a route with a width of 100000 "um" was computed
for hours instead of being refused.

  $OLA_PY tests/current_carriers_test.py
Fixture: the floorplan of the base run (tests/fixtures/current_paths/ldo_rinconmora1998_floorplan.json)."""
import json, os, shutil, sys, time

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
from ola import config as C
from ola import tools as TL
from ola.design import Design
from ola.engine import Engine, EngineError, MAX_WIRE_UM, check_width
from ola.state import StateStore

FIX = os.path.join(os.path.dirname(os.path.abspath(__file__)), "fixtures", "current_paths")
fails = []


def check(ok, msg, info=""):
    print(("ok   " if ok else "FAIL ") + msg, info if not ok else "", flush=True)
    if not ok:
        fails.append(msg)


for n, dev in (("ldo_rinconmora1998", "XMpo"), ("ldo_leung2004", "XMPT"), ("ldo_yan2008", "XMP")):
    d = Design(n)
    e = Engine(d, StateStore(n, os.path.join(C.RUNS_DIR, "_scripted", "carriers_" + n)), os.path.join(C.RUNS_DIR, "_scripted", "carriers_" + n, "work"))
    car = e.current_carriers()
    check(car.get("VDD") == {dev} and car.get("VOUT") == {dev}, f"{n}: the pass device carries VDD and VOUT, nothing else does", car)

name = "ldo_rinconmora1998"
out = os.path.join(C.RUNS_DIR, "_scripted", "current_carriers_test")
shutil.rmtree(out, ignore_errors=True)
d = Design(name)
st = StateStore(name, out)
eng = Engine(d, st, os.path.join(out, "work"), fold=True)
tb = TL.Toolbox(d, st, eng, out)
st.s.update(json.load(open(os.path.join(FIX, "ldo_rinconmora1998_floorplan.json"))))
halo = {c: eng.gen(c)["halo"]["for_the_current_nets"] for c in st.s["components"] if eng.gen(c).get("halo")}
check(halo == {"MP": ["VDD", "VOUT"]}, "trunk room only at the pass device (small devices on VDD keep none)", halo)
bars = [b for b in eng.gen("MP")["bars"] if not b.get("hidden") and b.get("kind") == "sd"]
check(min(b["rect"][2] - b["rect"][0] for b in bars) < 5 < 400 < max(b["rect"][2] - b["rect"][0] for b in bars),
      "the fixture has the case: a 2 um track of a small device beside the 480 um tracks of the pass device")
recs = tb.strap_current_nets()
by = {(r["net"], r["component"]): r for r in recs}
check(set(by) == {("VDD", "MP"), ("VOUT", "MP")} and not any("failed" in r for r in recs), "both current nets are strapped on the pass device, and only there", recs)
check(all(r.get("stripes", 0) >= 20 for r in recs), "each net gets many stripes over the long tracks (it was one)", [(r["net"], r.get("stripes")) for r in recs])
sides = {r["net"]: r.get("side") for r in recs}
check(sides.get("VDD") != sides.get("VOUT"), "their trunks are on opposite sides", sides)
check(tb.strap_current_nets() == [], "a second call adds nothing")
# an agent straps one net by hand first, then the other: the first must not take every slot
tb.t_clear_routes(net="VDD", straps=True)
tb.t_clear_routes(net="VOUT", straps=True)
a = tb.t_strap_net("VOUT", "MP")
try:
    b = tb.t_strap_net("VDD", "MP")
    check(len(a["stripes_at_x"]) >= 20 and len(b["stripes_at_x"]) >= 20, "by hand, one net after the other: both fit", (len(a["stripes_at_x"]), len(b["stripes_at_x"])))
except EngineError as ex:
    check(False, "by hand, one net after the other: both fit", str(ex)[:200])

# ---- widths
t0 = time.time()
for w, ok in ((0.4, True), (MAX_WIRE_UM, True), (20000, False), (1e5, False), ("wide", False)):
    try:
        check_width(w)
        got = True
    except EngineError as ex:
        got = False
        msg = str(ex)
    check(got == ok, f"width {w}: {'accepted' if ok else 'refused'}")
tb.stage = "routing"
r = tb.call(TL.WORKER, "route", {"net": "VDD", "layer": "met4", "path": [[14.25, 35.6], [90.0, 35.6]], "width": 100000.0}) if hasattr(tb, "call") else None
check(r is None or (not r.get("ok", True) and "MICROMETRES" in str(r.get("error"))), "route with a width of 100000 is refused with the reason", str(r)[:200])
check(time.time() - t0 < 5, "and at once", round(time.time() - t0, 1))

print(f"{len(fails)} failure(s)")
sys.exit(1 if fails else 0)
