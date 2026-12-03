#!/usr/bin/env python3
"""The grid build of a MOS component (Engine.style "build" = "grid", ola/grid/): rows on the 0.46 um grid, every net wired
inside on metal 1 / metal 2, one pin bar per net. Without a model, on the NMOS and the PMOS differential pair of the eval set.

  python tests/grid_build_test.py
"""
import json, os, shutil, sys
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
from ola import config as C
from ola.design import Design
from ola.state import StateStore
from ola.engine import Engine
from ola import tools as TL

fails = []


def check(what, cond, info=""):
    print(("ok   " if cond else "FAIL ") + what, info, flush=True)
    if not cond:
        fails.append(what)


def one(name, comp, extra_ring=None):
    out = os.path.join(C.RUNS_DIR, "_scripted", "grid_build_test", name)
    shutil.rmtree(out, ignore_errors=True)
    d = Design(name)
    st = StateStore(name, out)
    eng = Engine(d, st, os.path.join(out, "work"))
    tb = TL.Toolbox(d, st, eng, out)
    tb.stage = "floorplan"
    r = tb.call("worker", "create_component", {"name": "C0", "devices": comp["devices"]})
    check(f"{name}: component created", r["ok"], r.get("error", ""))
    r = tb.call("worker", "make_array", {"component": "C0", "rows": comp["rows"]})
    array_size = r.get("size_um")
    tb.call("worker", "add_tap", {"component": "C0"})
    if extra_ring:
        tb.call("worker", "add_guard_ring", {"component": "C0", **extra_ring})
    opts = tb._style_sizes("C0")
    check(f"{name}: the style list offers the grid build with its real size", any(o.get("build") == "grid" for o in opts),
          [o.get("size_um") for o in opts if o.get("build") == "grid"])
    r = tb.call("worker", "set_style", {"component": "C0", "build": "grid"})
    g = eng.gen("C0")
    check(f"{name}: drawn as grid", r["ok"] and g.get("build") == "grid", (r.get("grid_build"), getattr(eng, "grid_notes", {})))
    check(f"{name}: one pin bar per net at least", {b["net"] for b in g["bars"]} >= set(d.pins) - ({extra_ring["net"]} if False else set()),
          sorted({b["net"] for b in g["bars"]}))
    tb.call("worker", "set_box", {"component": "C0", "x": 0, "y": 0})
    con = eng.connectivity()
    check(f"{name}: every net is joined inside the component", not [n for n, v in con.items() if not v["connected"]],
          sorted(n for n, v in con.items() if not v["connected"]))
    tb.stage = "routing"
    r = tb.call("worker", "complete_routing", {})
    lens = [max(w["rect"][2] - w["rect"][0], w["rect"][3] - w["rect"][1]) for w in st.s["wires"]]
    check(f"{name}: pins labelled: at most one met3 pad of 1 um per pin on its bar, no wire between rows",
          r["ok"] and not r.get("pins_missing") and len(lens) <= len(d.pins) and all(x <= 1.01 for x in lens), (r.get("pins_missing"), lens))
    dr = eng.drc_magic("all")
    check(f"{name}: Magic DRC clean", dr["count"] == 0, [(v["rule_id"], v["count"]) for v in dr.get("violations", [])][:4])
    k = eng.drc_klayout()
    check(f"{name}: KLayout DRC clean", k.get("count") == 0, k.get("count"))
    l = eng.lvs()
    check(f"{name}: LVS match", bool(l.get("match")), l.get("result"))
    w, h = eng.size("C0")
    print(f"     {name}: grid {w} x {h} = {round(w * h, 1)} um2; array build of the same rows {array_size}")
    return eng


M = lambda a, b: ["DUM"] + [a, a, b, b, b, b, a, a] + ["DUM"]
one("dp_n_abba", {"devices": ["XM1", "XM2", "XMT", "XMB"], "rows": [["DUM", "XMT", "XMT", "XMB", "XMB", "XMT", "XMT", "DUM"], M("XM1", "XM2")]})
dp = Design("dp_p_abba")
lone = [p for p in dp.pins if not dp.nets[p]["connections"]]
one("dp_p_abba", {"devices": ["XM1", "XM2", "XMT", "XMB"], "rows": [M("XM1", "XM2"), ["DUM", "XMT", "XMT", "XMB", "XMB", "XMT", "XMT", "DUM"]]},
    extra_ring={"type": "p", "net": lone[0]} if lone else None)

# a component the grid build cannot draw keeps the array build, and says why
name = "dp_n_abba"
out = os.path.join(C.RUNS_DIR, "_scripted", "grid_build_test", "fallback")
shutil.rmtree(out, ignore_errors=True)
d = Design(name); st = StateStore(name, out); eng = Engine(d, st, os.path.join(out, "work"))
st.s["components"]["C0"] = {"devices": ["XM1", "XM2"], "rows": [M("XM1", "XM2")], "rings": [], "fixed": False, "orient": "R0", "offset": None, "style": {"build": "grid"}}
from ola.grid import cell as GC
keep = GC.supported
GC.supported = lambda m: False
try:
    g = eng.gen("C0")
finally:
    GC.supported = keep
check("a component the grid build cannot draw is drawn as an array, with the reason kept", g.get("build") != "grid" and "C0" in getattr(eng, "grid_notes", {}),
      getattr(eng, "grid_notes", {}))
print(f"{len(fails)} failure(s)")
sys.exit(1 if fails else 0)
