"""The compact device generators (state "gen": 3): every style of every MOS component of every cell design is DRC-clean, the
default is smaller than the earlier geometry and no larger than generation 2, whole layouts routed in the other styles pass
LVS, the gate channel of a mirrored row pair gets the right tracks, the router fills a wide overlap with two via cuts, and
earlier layouts keep their geometry.

  python tests/generator_styles_test.py [--all]        without --all: 8 designs (about 2 minutes); with it: all cell designs
"""
import glob, itertools, json, os, shutil, sys
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
from ola import config as C, design as D, state as S, engine as E, tools as TL
import ola.scripted as SC

fails = []
def check(ok, what):
    print(("ok   " if ok else "FAIL ") + what)
    if not ok:
        fails.append(what)

names = sorted(n for n in os.listdir(C.DESIGNS_DIR) if not n.startswith(("pll_", "_")) and os.path.exists(os.path.join(C.DESIGNS_DIR, n, "design.json")))
if "--all" not in sys.argv:
    names = [n for n in names if n in ("comp_strongarm", "ota_folded", "opamp_miller", "dp_n_abba", "cm_p_1to2to4", "dac_rstring3", "ccm_n_lv_1to2", "cc_4x4")]
TWO_ROWS = ("cm_p_1to2to4", "dp_n_abba", "cc_4x4", "ccm_n_lv_1to2", "cm_n_1to4", "ota_5t", "dp_p_abba", "gr_n_double", "ccm_p_lv_1to1")
out = os.path.join(C.RUNS_DIR, "_scripted", "generator_styles")
shutil.rmtree(out, ignore_errors=True)
bad, n_comp, n_var, smaller, total = [], 0, 0, 0, [0.0, 0.0]
not_larger, total2, n_multi = 0, 0.0, 0

# the gate tracks of the channel between a row and the flipped row above it
ct = E.Engine.channel_tracks
check(ct([(0, "IN"), (1, "IN")], [(0, "IN"), (1, "IN")]) == [("IN", "S")], "mirror: one gate track for both rows")
pair = ct([(0, "A"), (1, "B"), (2, "B"), (3, "A")], [(0, "B"), (1, "A"), (2, "A"), (3, "B")], [("A", "B")])
check(pair == [("A", "L"), ("B", "L"), ("A", "U"), ("B", "U")], f"pair in ABBA over BAAB: a track per row, each net once near and once far ({pair})")
withd = ct([(0, "D"), (1, "A"), (2, "B"), (3, "D")], [(0, "D"), (1, "B"), (2, "A"), (3, "D")], [("A", "B")])
check(withd == [("A", "L"), ("B", "L"), ("D", "S"), ("A", "U"), ("B", "U")], f"its dummy gates share one track between them ({withd})")
check(ct([(0, "A"), (1, "A")], [(0.2, "A"), (1.2, "A")]) == [("A", "L"), ("A", "U")], "one net, fingers not in line: a track per row")
casc = ct([(0, "A"), (1, "A")], [(0, "B"), (1, "B")])
check(casc == [("A", "S"), ("B", "S")], f"two nets, one per row: the lower row's track below the upper row's ({casc})")

keep = {}
orig = TL.Toolbox.t_auto_route
def spy(self, *a, **k):
    keep[self.D.name] = self
    return orig(self, *a, **k)
TL.Toolbox.t_auto_route = spy
for name in names:
    rd = os.path.join(out, name)
    os.makedirs(rd)
    os.environ["OLA_SCRIPTED_MOS_ROWS"] = "2" if name in TWO_ROWS else "1"     # half of the designs with two-row transistor arrays
    try:
        SC.run(name, rd, verbose=False)                      # a complete layout by the fixed policy, in the default style
    except Exception as e:
        bad.append((name, "scripted flow", repr(e)[:120]))
        continue
    tb = keep[name]
    eng, s = tb.eng, tb.s
    for cn, comp in s["components"].items():
        if eng.gen(cn)["kind"] not in ("nfet", "pfet") or comp.get("cmos"):
            continue
        n_comp += 1
        a_new = eng.size(cn)[0] * eng.size(cn)[1]
        s["gen"] = None                                       # the earlier geometry of the same component, for the size
        a_old = eng.size(cn)[0] * eng.size(cn)[1]
        s["gen"] = 2
        a_2 = eng.size(cn)[0] * eng.size(cn)[1]
        s["gen"] = 3
        total[0] += a_old
        total[1] += a_new
        total2 += a_2
        smaller += a_new < a_old - 1e-6
        not_larger += a_new <= a_2 + 1e-6
        box = comp.get("box")
        multi = len(comp["rows"]) > 1
        n_multi += multi
        variants = [(su, tr, rg, ro, "double") for su, tr, rg in itertools.product(("ring", "track"), ("over", "one_per_net", "packed"), ("tight", "wide"))
                    for ro in (("mirrored", "stacked") if multi else ("mirrored",))] + [("ring", "over", "tight", "mirrored", "single")]
        for su, tr, rg, ro, vi in variants:
            comp["style"] = {"supply": su, "tracks": tr, "ring_gap": rg, "rows": ro, "vias": vi}
            w, h = eng.size(cn)
            comp["box"] = {"x": 0, "y": 0, "w": w, "h": h}
            n_var += 1
            try:
                drc = eng.drc_magic(cn)
                if drc["count"]:
                    bad.append((name, cn, (su, tr, rg, ro, vi), drc["violations"][0].get("rule", "")[:70]))
            except Exception as e:
                bad.append((name, cn, (su, tr, rg, ro, vi), repr(e)[:90]))
        comp.pop("style", None)
        comp["box"] = box
os.environ["OLA_SCRIPTED_MOS_ROWS"] = "1"
check(n_multi > 0, f"{n_multi} of the components have two rows (mirrored row pairs are exercised)")
check(not bad, f"{n_var} style variants of {n_comp} MOS components ({n_multi} with several rows) in {len(names)} designs are DRC-clean" + (f"; failing: {bad[:4]}" if bad else ""))
check(not_larger == n_comp, f"the default style is no larger than generation 2 for {not_larger} of {n_comp} components (total {total2:.0f} -> {total[1]:.0f} um2)")
check(smaller == n_comp, f"the default style is smaller than the earlier geometry for {smaller} of {n_comp} components (total {total[0]:.0f} -> {total[1]:.0f} um2, {100 * (total[1] / total[0] - 1):+.0f} %)")

# whole layouts in the other styles (as the default of the layout): routed by the fixed policy, LVS and DRC
st_new = S.new_state
for sty in ({"tracks": "packed"}, {"tracks": "one_per_net"}, {"supply": "track"}, {"ring_gap": "wide"}, {"rows": "stacked"}, {"vias": "single"}):
    def styled_state(nm, sty=sty):
        s_ = st_new(nm)
        s_["style"] = dict(sty)
        return s_
    S.new_state = styled_state
    tag = ", ".join(f"{k}={v}" for k, v in sty.items())
    for name in [n for n in ("ota_folded", "cm_p_1to2to4", "dp_n_abba", "comp_strongarm", "ota_5t") if n in names]:
        rd = os.path.join(out, name + "_" + "_".join(sty.values()))
        os.makedirs(rd)
        try:
            r, _ = SC.run(name, rd, verbose=False)
            check(r["lvs"].startswith("Circuits match") and r["magic_drc"] == 0 and r["klayout_drc"] == 0, f"{name} with {tag}: DRC {r['magic_drc']}/{r['klayout_drc']}, LVS {r['lvs']}, {r['final']['area_um2']} um2")
        except AssertionError as e:
            still = (e.args[0] or {}).get("still_open_nets") if e.args and isinstance(e.args[0], dict) else None
            check(False, f"{name} with {tag}: the fixed policy stopped (open nets {still}): {str(e)[:200]}")
S.new_state = st_new

# whole layouts with two-row transistor arrays: mirrored row pairs (the default) and stacked rows, routed, LVS and DRC
os.environ["OLA_SCRIPTED_MOS_ROWS"] = "2"
for sty in ({}, {"rows": "stacked"}, {"supply": "track"}, {"tracks": "one_per_net"}):
    def styled_state(nm, sty=sty):
        s_ = st_new(nm)
        s_["style"] = dict(sty)
        return s_
    S.new_state = styled_state
    tag = ", ".join(f"{k}={v}" for k, v in sty.items()) or "the default (rows mirrored)"
    for name in [n for n in ("ota_folded", "cm_p_1to2to4", "dp_n_abba", "comp_strongarm") if n in names]:
        rd = os.path.join(out, name + "_2rows_" + ("_".join(sty.values()) or "default"))
        os.makedirs(rd)
        try:
            r, _ = SC.run(name, rd, verbose=False)
            check(r["lvs"].startswith("Circuits match") and r["magic_drc"] == 0 and r["klayout_drc"] == 0, f"{name} in two rows with {tag}: DRC {r['magic_drc']}/{r['klayout_drc']}, LVS {r['lvs']}, {r['final']['area_um2']} um2")
        except AssertionError as e:
            check(False, f"{name} in two rows with {tag}: the fixed policy stopped: {str(e)[:200]}")
S.new_state = st_new
os.environ["OLA_SCRIPTED_MOS_ROWS"] = "1"

# the router fills the overlap of two wires with as many cuts as fit: a 0.8 um met3 wire over a met2 wire gets two via2 cuts
tb = keep.get("cm_p_1to2to4") or next(iter(keep.values()))
eng = tb.eng
bb = eng.layout_bbox()
net = sorted(tb.D.nets)[0]
x0, y0 = bb[2] + 3.0, bb[1] + 1.0
n_v = len(eng.s["vias"])
eng.route(net, "met2", [[x0, y0 + 2.0], [x0 + 4.0, y0 + 2.0]], 0.3, extend=False)
eng.route(net, "met3", [[x0 + 1.0, y0], [x0 + 1.0, y0 + 4.0]], 0.8, extend=False)
eng.route(net, "met3", [[x0 + 3.0, y0], [x0 + 3.0, y0 + 4.0]], 0.4, extend=False)
new_v = eng.s["vias"][n_v:]
check(sorted(v.get("cuts", [1, 1]) for v in new_v) == [[1, 1], [2, 1]], f"a 0.8 um wire over a track takes two via cuts, a 0.4 um wire one ({[v.get('cuts', [1, 1]) for v in new_v]})")
drc = eng.drc_magic()
check(drc["count"] == 0 and eng.drc_klayout()["count"] == 0, f"and both are DRC-clean in Magic and KLayout (Magic {drc['count']})")

# an earlier layout keeps its geometry
old = sorted(glob.glob("runs/comp_strongarm/20261127_212135/signoff/layout_state.json"))
if old:
    d = D.Design("comp_strongarm")
    st = S.StateStore(d.name, os.path.join(out, "old"))
    st.s = json.load(open(old[0]))
    eng = E.Engine(d, st, os.path.join(out, "old", "work"))
    check("gen" not in st.s and all(abs(eng.size(n)[0] - c["box"]["w"]) < 0.01 and abs(eng.size(n)[1] - c["box"]["h"]) < 0.01 for n, c in st.s["components"].items()),
          "a layout made before the change regenerates with its stored sizes (its state has no gen key)")
    tb = TL.Toolbox(d, st, eng, os.path.join(out, "old"))
    tb.stage = "floorplan"
    check(tb.call(TL.WORKER, "set_style", {"component": next(iter(st.s["components"])), "tracks": "packed"}).get("ok") is False, "set_style is refused on such a layout")
# layouts started in generation 2 (stacked rows, single cuts) and routed by the agents: rebuilt from their stored state they are
# still DRC- and LVS-clean, so their geometry is the one their wires were drawn on
n2 = 0
for path in sorted(glob.glob("runs/*/20261128_0*/signoff/layout_state.json")):
    nm = path.split("runs/")[1].split("/")[0]
    so = json.load(open(os.path.join(os.path.dirname(path), "signoff.json")))
    st_json = json.load(open(path))
    if nm.startswith("pll_") or not so.get("clean") or st_json.get("gen") != 2 or n2 >= 4:
        continue
    n2 += 1
    d = D.Design(nm)
    st = S.StateStore(d.name, os.path.join(out, "g2_" + nm))
    st.s = st_json
    eng = E.Engine(d, st, os.path.join(out, "g2_" + nm, "work"))
    drc, lvs = eng.drc_magic(), eng.lvs()
    check(drc["count"] == 0 and lvs["match"], f"{nm} ({os.path.basename(os.path.dirname(os.path.dirname(path)))}, generation 2, made by the agents) rebuilt: Magic DRC {drc['count']}, LVS {lvs['result']}")
shutil.rmtree(out, ignore_errors=True)
print(f"{len(fails)} failure(s)")
sys.exit(1 if fails else 0)
