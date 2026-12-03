#!/usr/bin/env python3
"""Load-current paths without a model's help (2026-12-02): what the engine now knows and does by itself.

  python tests/ldo_current_test.py [--bench]

 1  postsim.operating_currents: the currents of nets and devices from a simulation of the schematic at full load
 2  Engine.net_currents / current_carriers: the measured currents replace what an analysis declared (ground at 100 mA)
 3  a component that carries load current is never drawn in the grid build, whatever its style says
 4  patterns.make_rows / Design.row_gcd: a one-finger replica does not hold a pass device of many fingers in one row
 5  Engine.current_path_estimate and rule FP-18: a tall narrow pass device fails, the best row count passes
 6  Engine._place_via: no via2 under a MiM capacitor plate; a via a few nm from the edge of a strap moves in
 7  Toolbox.current_straps_missing: straps an agent removed are put back by complete_routing, nothing left open
 8  maze._windows: a layout over 150 x 150 um gets the whole layout as the last search stage (the way round a component
    that spans the layout), a top level over WHOLE_MAX_UM2 does not
 9  (--bench) the model-free layout regulates at full load on the extracted R+C netlist
"""
import json, os, shutil, sys
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from ola import config as C, design as D, state as S, engine as E, tools as TL, checks as K, patterns as P, postsim, scripted as SF

fails = []


def check(name, ok, info=""):
    print(("PASS" if ok else "FAIL"), name, info)
    if not ok:
        fails.append(name)


NAME = "ldo_kim2023_dv_1"                       # 10 mA, a pass device of about 100 fingers with a one-finger replica
d = D.Design(NAME)

# 1
r = postsim.operating_currents(d.d)
check("1 currents measured", bool(r) and "error" not in r, json.dumps({k: round(v, 3) for k, v in (r or {}).get("nets", {}).items() if v >= 0.05}))
check("1 input and output carry the load", abs(r["nets"]["VOUT"] - 10.0) < 0.2 and 10.0 <= r["nets"]["VDD"] < 10.5)
check("1 ground carries the quiescent current only", r["nets"].get("VSS", 0.0) < 0.5, f"VSS {r['nets'].get('VSS')} mA")
check("1 the pass device is the device with the current", max(r["devices"], key=r["devices"].get) == "XMP" and abs(r["devices"]["XMP"] - 10.0) < 0.2)

# 2 .. 7 on the model-free layout of the design
wd = os.path.join(C.RUNS_DIR, "_scripted", "ldo_current_test")
shutil.rmtree(wd, ignore_errors=True)
s, tb = SF.run(NAME, wd, verbose=False)
eng, st = tb.eng, tb.store
check("2 the flow measured the currents", bool(eng.measured_currents()), str(st.s.get("currents_mA", {}).get("condition")))
st.s["analysis"] = dict(st.s.get("analysis") or {}, net_currents_mA={"VDD": 10, "VOUT": 10, "VSS": 100, "VG": 100})   # what a model declared
nc = eng.net_currents()
check("2 measured currents replace the declared ones", nc.get("VSS", 0) < 1 and "VG" not in nc and abs(nc["VOUT"] - 10) < 0.2, json.dumps({k: round(v, 2) for k, v in nc.items() if v >= 0.05}))
car = eng.current_carriers()
check("2 the carrier of both nets is the pass device", car.get("VDD") == {"XMP"} and car.get("VOUT") == {"XMP"}, str(car))
ps = next(cn for cn, c in st.s["components"].items() if "XMP" in c["devices"])

# 3
keep_style = st.s["components"][ps].get("style")
st.s["components"][ps]["style"] = {"build": "grid"}
eng._gen_cache.clear()
g = eng.gen(ps)
check("3 the pass device stays in the array build", g.get("build") != "grid" and bool(g.get("halo")), f"halo {g.get('halo')}")
st.s["components"][ps]["style"] = keep_style
if keep_style is None:
    st.s["components"][ps].pop("style")
eng._gen_cache.clear()

# 4
rows, w = P.make_rows([("XMR", 1, (1.2, 0.5)), ("XMP", 96, (2.0, 0.5))], "common_centroid", 4, True)
check("4 the replica keeps one row, the pass device takes four", [len(x) for x in rows] == [3, 26, 26, 26, 26], str([len(x) for x in rows]))
try:
    P.make_rows([("A", 6, (1, 1)), ("B", 6, (1, 1))], "common_centroid", 4, True)
    check("4 two equal devices still need a row count that divides them", False)
except ValueError:
    check("4 two equal devices still need a row count that divides them", True)
check("4 row counts follow the large device", d.row_gcd(st.s["components"][ps]["devices"]) == d.units["XMP"]["count"], str(d.row_gcd(st.s["components"][ps]["devices"])))

# 5 on a 100 mA design with 598 wide fingers: 13 rows are 31 x 147 um
d2 = D.Design("ldo_leung2003_psrr_1")
wd2 = os.path.join(wd, "shape")
os.makedirs(wd2)
st2 = S.StateStore(d2.name, wd2)
eng2 = E.Engine(d2, st2, os.path.join(wd2, "work"))
tb2 = TL.Toolbox(d2, st2, eng2, wd2)
tb2.measure_currents()
tb2.stage = "floorplan"
c_ = tb2.call("worker", "create_component", {"name": "MPT", "devices": ["XMPT"]})
check("5 component of the pass device", c_.get("ok"), str(c_.get("error", ""))[:120])
est = {}
for nr in (13, 2):
    a_ = tb2.call("worker", "make_array", {"component": "MPT", "n_rows": nr, "dummies": False})
    tb2.call("worker", "set_box", {"component": "MPT", "x": 0, "y": 0})
    est[nr] = eng2.current_path_estimate("MPT")
    fp = next((x for x in K.floorplan(eng2) if x["id"] == "FP-18"), None)
    est[nr]["_rule"] = fp and fp["status"]
e13, e2 = est[13]["VDD"], est[2]["VDD"]
check("5 the tall shape has the longer current path", e13["wire_ohm"] > 1.5 * e2["wire_ohm"], f"13 rows {e13['wire_ohm']} ohm, 2 rows {e2['wire_ohm']} ohm, contacts {e13['contacts_ohm']} ohm")
check("5 the estimate names the better row count", e13["best_rows"] == 2 and e2["best_rows"] == 2, f"{e13['best_rows']} / {e2['best_rows']}")
check("5 FP-18 fails the tall shape and passes the other", est[13]["_rule"] == "FAIL" and est[2]["_rule"] == "PASS", f"{est[13]['_rule']} / {est[2]['_rule']}")
so = tb2.call("worker", "shape_options", {"component": "MPT"})
check("5 shape_options lists the path resistance", any("current_path_ohm" in o for o in so.get("options", [])) and "load_current" in so)

# 6
vd = E.VIAS[("met2", "met3")]
eng.gen_caps = lambda: [(200.0, 200.0, 230.0, 230.0)]
v, why = eng._place_via("VSS", "met2", "met3", vd, 210.0, 210.0, "T1", check=False)
check("6 no via2 under a capacitor plate", v is None and "capm.8" in (why or ""), (why or "")[:90])
v, why = eng._place_via("VSS", "met2", "met3", vd, 199.8, 210.0, "T1", check=False)
check("6 nor within 0.1 um of it", v is None, (why or "")[:60])
del eng.gen_caps
st.s["wires"].append({"id": "T2.0", "route": "T2", "net": "VSS", "layer": "met3", "rect": [300.0, 300.0, 305.0, 340.0], "kind": "wire"})
st.version += 1
v, why = eng._place_via("VSS", "met2", "met3", vd, 300.16, 320.0, "T2", check=False)
pad = v and v["hi_pad"]
check("6 a via 5 nm from the edge of a strap ends flush with it", bool(v) and abs(pad[0] - 300.0) < 1e-6, f"via x {v and v['x']}, pad {pad}")
st.s["wires"] = [w_ for w_ in st.s["wires"] if w_["route"] != "T2"]
st.s["vias"] = [v_ for v_ in st.s["vias"] if v_["route"] not in ("T1", "T2")]
st.version += 1

# 7
check("7 the routed layout has its straps", not tb.current_straps_missing(), str(tb.current_straps_missing()))
eng.clear_routes("VOUT", straps=True)
miss = tb.current_straps_missing()
check("7 removed straps are noticed", ("VOUT", ps) in miss, str(miss))
cr = tb.complete_routing()
gaps = tb.routing_gaps()
check("7 complete_routing puts them back", not tb.current_straps_missing() and bool(cr.get("current_straps")), json.dumps(cr.get("current_straps"))[:160])
check("7 nothing is left open", not any(gaps.values()), str(gaps))
tb.call("worker", "trim_wires", {})
drc, lvs = eng.drc_magic("all")["count"], eng.lvs()
check("7 DRC and LVS clean after it", drc == 0 and bool(lvs.get("match")), f"DRC {drc}, LVS {lvs.get('result')}")
rt = [x for x in tb.rule_results("routing") if x["id"] == "RT-24"]
check("7 RT-24 judges input and output only, and passes", bool(rt) and rt[0]["status"] == "PASS" and set(rt[0]["measured"]["nets"]) == {"VDD", "VOUT"},
      json.dumps({n: v.get("drop_mV") for n, v in rt[0]["measured"]["nets"].items()}) if rt else "no RT-24 row")

# 8
from ola import maze as MZ


class _Box:
    def __init__(self, w, h):
        self.bb = (0.0, 0.0, w, h)

    def layout_bbox(self):
        return self.bb


sh = lambda x0, y0, x1, y1: {"rect": (x0, y0, x1, y1), "kind": "wire", "layer": "met2"}
w_small = MZ._windows(_Box(100.0, 100.0), [sh(10, 90, 11, 91)], [sh(50, 10, 51, 11)])
w_mid = MZ._windows(_Box(217.0, 122.0), [sh(96, 109, 142, 116)], [sh(47, 68.3, 106, 68.7)])
w_big = MZ._windows(_Box(600.0, 400.0), [sh(96, 109, 142, 116)], [sh(47, 68.3, 106, 68.7)])
check("8 a small layout is searched as a whole", w_small == [None])
check("8 a layout of 217 x 122 um: two windows, then the whole layout", len(w_mid) == 3 and w_mid[-1] is None and w_mid[1][0] > 0.8, str(w_mid))
check("8 a large top level keeps its windows", len(w_big) == 2 and None not in w_big, str(w_big))

# 9
if "--bench" in sys.argv:
    ex = eng.extract(rc=True)
    res = postsim.simulate(d.d, {"rc": ex["files"]["rc"]}, os.path.join(wd, "sim"))["rc"]
    check("9 regulates at full load on R+C", res.get("in_regulation_at_full_load") == 1,
          json.dumps({k: res.get(k) for k in ("error", "load_in_regulation_mA", "vout_imax_V", "dropout_imax_mV", "load_reg_mV_per_mA")}))

print("\n%d failure(s)" % len(fails), fails if fails else "")
sys.exit(1 if fails else 0)
