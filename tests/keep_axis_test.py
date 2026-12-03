#!/usr/bin/env python3
"""What a small model's comparator runs showed (2026-12-02, comp_lewis_gray with Qwen3.5-9B). No model.

  python tests/keep_axis_test.py

1. Rule PL-01 and two devices of one finger each that cannot share a diffusion: they stand one diffusion break apart, which is
   more than the finger pitch; the rule allows two NEIGHBOURING units, whatever stands between them.
2. Rule PL-01 and a mirror row (A A B B): accepted up to max_mirror_row_offset_um; make_array says that the row is a mirror
   image instead of warning about the centroid. Rows written by hand that leave the two nets unequal (PL-11) get a warning
   that names the pattern that makes them equal.
3. A box that grows after the floorplan (resize_box) keeps the component on the mirror axis (Toolbox.keep_axis); the same
   step puts a stack back on its axis before routing; mirrored couples beside the axis stay where they are.
4. Toolbox.keep_sides: components turned against their neighbours (R180, MY) are turned so that each net of a matched pair
   has its terminals on one side of the axis in every component; debug.with_extra_c (the netlist copy of the offset scan).
"""
import json, os, shutil, sys
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from ola import config as C, design as D, state as S, engine as E, tools as TL, metrics as M, checks as K

bad = 0


def ok(cond, what, info=""):
    global bad
    bad += 0 if cond else 1
    print(("ok  " if cond else "FAIL"), what, str(info)[:400], flush=True)


C.BALANCE = True
out = os.path.join(C.RUNS_DIR, "_scripted", "keep_axis_test")
shutil.rmtree(out, ignore_errors=True)
d = D.Design("comp_lewis_gray")
st = S.StateStore(d.name, out)
st.s["dummy_strips"] = "quiet"
eng = E.Engine(d, st, os.path.join(out, "work"))
tb = TL.Toolbox(d, st, eng, out)
tb.stage = "floorplan"
call = lambda t, **a: tb.call("worker", t, a)
groups = [["XMM17", "XMM11"], ["XMM16", "XMM10"], ["XMM14", "XMM4"], ["XMM15", "XMM3"], ["XMM13", "XMM5"], ["XMM12", "XMM9"]]
for i, g in enumerate(groups, 1):
    r = call("create_component", name=f"G{i}", devices=g)
    ok(r["ok"], f"component G{i} {g}", r.get("error"))
    call("make_array", component=f"G{i}", pattern="common_centroid", dummies=True)
    call("add_tap", component=f"G{i}")

# 1. one finger each
rule = lambda cn, rid: next(x for x in K.placement(eng, cn) if x["id"] == rid)
for cn in ("G5", "G6"):
    m = M.component(eng, cn)
    p = m["matched_pairs"][0]
    r = rule(cn, "PL-01")
    ok(p["fingers"] == [1, 1] and r["status"] == "PASS" and abs(p["centroid_dx_um"]) > m["unit_pitch_um"] + 0.01,
       f"{cn}: two one-finger devices a diffusion break apart pass PL-01", {"dx": p["centroid_dx_um"], "finger pitch": m["unit_pitch_um"],
                                                                           "neighbours": m["neighbour_pitch_um"], "limit": r["measured"][0]["limit_um"]})
st.s["components"]["G5"]["rows"] = [["DUM", "XMM13", "DUM", "DUM", "DUM", "DUM", "XMM5", "DUM"]]
st.version += 1
ok(rule("G5", "PL-01")["status"] == "FAIL", "the same two with four dummies between them do not", rule("G5", "PL-01")["measured"])
call("make_array", component="G5", pattern="common_centroid", dummies=True)

# 2. mirror rows
r = call("make_array", component="G3", pattern="mirror", dummies=True)
m = M.component(eng, "G3")
p = m["matched_pairs"][0]
ok(r["ok"] and p.get("mirror_row") and rule("G3", "PL-01")["status"] == "PASS" and "mirror_row" in r["matching"][0]
   and not any("centroid" in w for w in r.get("warnings", [])),
   "a mirror row passes PL-01 and make_array names it", {"rows": r.get("rows_bottom_to_top"), "dx": p["centroid_dx_um"], "matching": r.get("matching")})
r = call("make_array", component="G3", rows=[["DUM", "XMM14", "XMM4", "XMM4", "XMM14", "DUM"]])
bal = [x for x in M.strip_balance(eng, ["G3"]) if all(x["load"][n] for n in x["nets"])]
unequal = any(not x["equal"] for x in bal)
ok(r["ok"] and (not unequal or any("pattern='mirror'" in w for w in r.get("warnings", []))),
   "rows written by hand: unequal strips are reported with the pattern that makes them equal", {"unequal": unequal, "warnings": r.get("warnings")})
ok(unequal, "(A B B A leaves this pair's nets unequal, so the case above was a real one)", [x["differences"] for x in bal if not x["equal"]])
st.s["gen"] = 4
st.version += 1
ok(not M.component(eng, "G3")["matched_pairs"][0].get("mirror_row"), "a generation-4 state has no mirror-row allowance")
st.s["gen"] = 5
st.version += 1
call("make_array", component="G3", pattern="mirror", dummies=True)

# 3. the axis
r = call("arrange", rows=[[f"G{i}"] for i in range(1, 7)])
sym = lambda: M.floorplan(eng)["symmetry"]
ok(r["ok"] and sym()["error_um"] <= 0.02, "the stack stands on one axis", sym())
fp = lambda: next(x for x in K.floorplan(eng) if x["id"] == "FP-08")
tb.stage = "placement"
b = dict(st.s["components"]["G1"]["box"])
r = call("resize_box", component="G1", w=b["w"] + 1.03, h=b["h"])
ok(r["ok"] and sym()["error_um"] <= 0.02 and r.get("mirror_axis"), "a box made 1.03 um wider stays on the axis", {"error": sym()["error_um"], "mirror_axis": r.get("mirror_axis")})
st.s["components"]["G3"]["box"]["x"] += 0.25
st.s["components"]["G2"]["box"]["x"] -= 0.5
st.version += 1
ok(fp()["status"] == "FAIL", "two components pushed off the axis fail FP-08", fp()["measured"].get("error_um"))
ax = tb.keep_axis()
ok(ax and sym()["error_um"] <= 0.02 and fp()["status"] == "PASS" and set(ax["moved"]) >= {"G2", "G3"}, "keep_axis puts them back", ax)
ok(tb.keep_axis() is None, "and does nothing when the axis is exact")
# two components beside the axis, left and right of it at the same distance, above the stack
r = call("arrange", rows=[[f"G{i}"] for i in range(1, 7)])
bx = st.s["components"]
at = bx["G1"]["box"]["x"] + bx["G1"]["box"]["w"] / 2
top = max(c["box"]["y"] + c["box"]["h"] for n, c in bx.items() if n not in ("G5", "G6")) + 1.0
bx["G5"]["box"].update(x=round(at - 1.5 - bx["G5"]["box"]["w"], 3), y=top)
bx["G6"]["box"].update(x=round(at + 1.5, 3), y=top)
before = {n: dict(c["box"]) for n, c in bx.items()}
bx["G1"]["box"]["x"] += 0.3
st.version += 1
ax = tb.keep_axis()
dxy = {n: round(bx[n]["box"]["x"] - before[n]["x"], 3) for n in ("G5", "G6")}
ok(ax and "G1" in ax["moved"] and dxy["G5"] == dxy["G6"] and abs((bx["G6"]["box"]["x"] - bx["G5"]["box"]["x"]) - (before["G6"]["x"] - before["G5"]["x"])) < 1e-6,
   "with two components beside the axis: the one of the stack that is off is moved, the two beside it keep their places", {"ax": ax, "G5/G6 shift": dxy})
f8 = fp()
ok(f8["status"] == "FAIL" and {"G5", "G6"} <= set(f8["measured"].get("must_stand_on_the_axis") or []),
   "two components that each hold a whole matched pair, left and right of the axis, are not 'mirror partners': FP-08 fails", {k: f8["measured"].get(k) for k in ("error_um", "worst_component")})
C.BALANCE = False
ok(not M.floorplan(eng)["symmetry"].get("must_stand_on_the_axis"), "without the balance switch the rule is as it was")
C.BALANCE = True
# 4. each net of a pair on one side: a component turned against its neighbours is turned back
call("arrange", rows=[[f"G{i}"] for i in range(1, 7)])
sd = tb.keep_sides()
ok((sd is None or sd["nets_on_both_sides"][1] < sd["nets_on_both_sides"][0]) and tb.keep_sides() is None,
   "the stack as the patterns gave it: turned only where that removes a crossing, and then nothing is left to do", sd)
st.s["components"]["G6"]["orient"] = "R180"
st.s["components"]["G2"]["orient"] = "MY"
st.version += 1
sd = tb.keep_sides()
ok(sd and sd["nets_on_both_sides"][0] > sd["nets_on_both_sides"][1] == 0 and sd["turned"], "two components turned against the others: turned so that no pair crosses", sd)
ok(all(st.s["components"][c]["orient"] in ("R0", "MY", "MX", "R180") for c in st.s["components"]) and tb.keep_sides() is None, "and a second call finds nothing to do")
rows11 = [x for cn in st.s["components"] for x in K.placement(eng, cn) if x["id"] == "PL-11" and x["status"] == "FAIL"]
ok(not rows11, "the turned components still have equal strips on both nets (PL-11)", rows11)
from ola import debug as DBG
src = os.path.join(out, "t.spice")
open(src, "w").write(".subckt x a B c\nC1 a B 1f\nM1 a B c c nfet\n.ends x\n")
DBG.with_extra_c(src, os.path.join(out, "t2.spice"), "A", "b", 0.05)
t2 = open(os.path.join(out, "t2.spice")).read().splitlines()
ok(t2[-2] == "Cscan_extra a B 0.05f" and t2[-1].startswith(".ends"), "with_extra_c adds one capacitor inside the cell, node names as the netlist writes them", t2[-2:])

# with wires the step does not apply
tb.stage = "routing"
call("auto_route", nets=["VDD"])
st.s["components"]["G1"]["box"]["x"] += 0.3
st.version += 1
ok(tb.keep_axis() is None, "a routed layout is left alone")
print(f"{bad} failure(s)")
sys.exit(1 if bad else 0)
