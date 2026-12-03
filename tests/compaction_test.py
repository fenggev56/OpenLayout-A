"""Compaction and placement moves (ola/compact.py, tools move_options / move_component).

  python tests/compaction_test.py
States: the placed (not yet routed) layout and the signed-off layout of an LDO whose capacitor and divider stood beside the
pass device with an empty band below it (runs/ldo_leung2004/20261130_122118: 8,699 um2, 61 % occupied), and the placed layout
of the Miller amplifier (runs/opamp_miller/20261130_194317), whose capacitor array can take other shapes."""
import glob, json, os, shutil, sys
os.environ["OLA_BALANCE"] = "1"
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
from ola import config as C, design as D, state as S, engine as E, tools as TL, metrics as M, checks as K, compact as CP

fails = []
def check(ok, what):
    print(("ok   " if ok else "FAIL ") + what)
    if not ok:
        fails.append(what)

def load(name, run, snap, tag):
    d = D.Design(name)
    out = os.path.join(C.RUNS_DIR, "_scripted", f"compaction_test_{tag}")
    shutil.rmtree(out, ignore_errors=True)
    os.makedirs(out)
    st = S.StateStore(d.name, out)
    if snap.endswith(".json") and os.path.exists(os.path.join(run, snap)):
        st.s = json.load(open(os.path.join(run, snap)))
        st.version += 1
    else:
        st.restore(sorted(glob.glob(os.path.join(run, "snapshots", snap)))[0])
    eng = E.Engine(d, st, os.path.join(out, "work"))
    return d, st, eng, TL.Toolbox(d, st, eng, out)

names = lambda role, stage, **k: [t["function"]["name"] for t in TL.openai_tools(role, stage, **k)]
check({"move_options", "move_component", "make_array", "shape_options", "arrange"} <= set(names(TL.WORKER, "compaction")), "the compaction step has the move tools, make_array and arrange")
check(not {"create_component", "delete_component", "add_guard_ring", "set_style", "add_dummy", "route"} & set(names(TL.WORKER, "compaction")),
      "it cannot regroup devices, change rings, styles or dummies, or route")
check("move_options" not in names(TL.WORKER, "routing") and "move_options" in names(TL.WORKER, "routing", moves=True),
      "a routing round offers the move tools only when it allows placement moves")
check("move_options" not in names(TL.REVIEWER, "compaction"), "the reviewer cannot move anything")

# ---------------------------------------------------------------- 1. the placed LDO: single moves make the outline smaller
run = "runs/ldo_leung2004/20261130_122118"
d, st, eng, tb = load("ldo_leung2004", run, "*_routing_all_r1_start.json", "ldo")
tb.stage = "compaction"
t = CP.tighten(tb)
check(all(abs(st.s["components"][x["component"]]["box"]["w"] - eng.size(x["component"])[0]) < 0.01 for x in t), f"boxes larger than their content are shrunk to it: {[x['component'] for x in t]}")
m0, f0 = M.floorplan(eng), {r["id"] for r in K.floorplan(eng) if r["status"] == "FAIL"}
sig = json.dumps({n: (c["rows"], c["box"]) for n, c in st.s["components"].items()}, sort_keys=True)
r = tb.call(TL.WORKER, "move_options", {})
check(r.get("ok") and r["options"], f"move_options answers with {len(r.get('options', []))} option(s) for {m0['area_um2']} um2 at utilization {m0['utilization']}")
check(json.dumps({n: (c["rows"], c["box"]) for n, c in st.s["components"].items()}, sort_keys=True) == sig, "without apply nothing is changed")
o = r["options"][0]
check(o["area_um2"] <= 0.85 * m0["area_um2"], f"the best option is at least 15 % smaller: {m0['area_um2']} -> {o['area_um2']} um2 by moving {[m['component'] for m in o['moves']]}")
check(not set(o["hard_rules_failing"]) - f0, f"it makes no hard rule fail that passed before (failing before and after: {sorted(f0)}, {o['hard_rules_failing']})")
check(o["wirelength_estimate_um"] <= 1.05 * m0["wirelength_estimate_um"], f"and the estimated wire is not longer: {m0['wirelength_estimate_um']} -> {o['wirelength_estimate_um']} um")
a = tb.call(TL.WORKER, "move_options", {"apply": 1})
m1 = M.floorplan(eng)
check(a.get("ok") and abs(m1["area_um2"] - o["area_um2"]) < 1.0, f"apply=1 puts it in place: {m1['width_um']} x {m1['height_um']} um, utilization {m1['utilization']}")
check(not m1["box_conflicts"] and min(c["box"]["x"] for c in st.s["components"].values()) == 0 and min(c["box"]["y"] for c in st.s["components"].values()) == 0,
      "no two boxes closer than the clearance, and the layout is back at the origin")
check({r_["id"] for r_ in K.floorplan(eng) if r_["status"] == "FAIL"} <= f0, "the floorplan rules agree")
r2 = tb.call(TL.WORKER, "move_options", {})
check(r2.get("ok") and not r2["options"] and r2.get("largest_empty_areas") is not None, "afterwards no further move is offered, and the empty areas are listed")
check(tb.call(TL.WORKER, "move_options", {"apply": 1}).get("ok") is False, "an option that does not exist is refused")
big = max(st.s["components"], key=lambda n: eng.size(n)[0] * eng.size(n)[1])
small = min(st.s["components"], key=lambda n: eng.size(n)[0] * eng.size(n)[1])
bb = st.s["components"][big]["box"]
bad = tb.call(TL.WORKER, "move_component", {"component": small, "x": bb["x"] + 1, "y": bb["y"] + 1})
check(bad.get("ok") is False and "overlap" in bad.get("error", ""), f"move_component onto another component is refused ({small} onto {big})")
far = tb.call(TL.WORKER, "move_component", {"component": small, "x": -20, "y": 0})
check(far.get("ok") and min(c["box"]["x"] for c in st.s["components"].values()) == 0, "a move to the left of everything is taken and the layout moved back to the origin")
mos = next(n for n in st.s["components"] if CP.kind_of(tb, n) in ("nfet", "pfet"))
ref = tb.call(TL.WORKER, "make_array", {"component": mos, "n_rows": 2})
check(ref.get("ok") is False and "only resistor and capacitor" in ref.get("error", ""), f"make_array on a transistor component ({mos}) is refused after the placement")

# ---------------------------------------------------------------- 2. the compacted LDO routes clean with the fixed policy
d, st, eng, tb = load("ldo_leung2004", run, "*_routing_all_r1_start.json", "ldo_route")
tb.stage = "compaction"
CP.tighten(tb)
tb.call(TL.WORKER, "move_options", {"apply": 1})
area_fp = M.floorplan(eng)["area_um2"]
tb.stage = "routing"
ar = tb.call(TL.WORKER, "auto_route", {})
cr = tb.call(TL.WORKER, "complete_routing", {})
tb.call(TL.WORKER, "trim_wires", {})
eng.normalise_origin()
drc, lvs = eng.drc_magic("all"), eng.lvs()
fin = M.routing(eng)["final"]
check(drc["count"] == 0 and lvs.get("match"), f"routed with auto_route + complete_routing: Magic DRC {drc['count']}, LVS {lvs.get('result')}")
check(fin["area_um2"] <= 0.9 * 8935.61, f"the routed outline is {fin['width_um']} x {fin['height_um']} um = {fin['area_um2']} um2 (the run's own routed layout: 8,935.6 um2)")

# ---------------------------------------------------------------- 3. moves in a routed layout: wires of the touched nets go, straps stay
d, st, eng, tb = load("ldo_leung2004", run, "signoff/layout_state.json", "ldo_routed")
tb.stage = "routing"
no = tb.call(TL.WORKER, "move_options", {})
check(no.get("ok") is False and "not moved in this routing round" in no.get("error", ""), "in an ordinary routing round the move tools refuse")
tb.moves_allowed = True
locked = CP.strapped(tb)
check(bool(locked), f"components under current straps are found: {sorted(locked)}")
pd = sorted(locked)[0]
st_ = tb.call(TL.WORKER, "move_component", {"component": pd, "x": 200, "y": 0})
check(st_.get("ok") is False and "current strap" in st_.get("error", ""), f"a component under a current strap ({pd}) does not move")
ln = CP.long_nets(tb)
print("     long nets because of the placement:", [(r_["net"], r_["routed_um"], r_["spread_um"]) for r_ in ln])
straps0 = sum(1 for w in st.s["wires"] if w.get("strap"))
wr = tb.call(TL.WORKER, "move_options", {"goal": "area"})
check(wr.get("ok") and wr["options"], f"move_options(goal='area') on the routed layout: {len(wr.get('options', []))} option(s)")
mv = wr["options"][0]["moves"][0]["component"]
nets_mv = CP.all_nets(tb, mv)
ap = tb.call(TL.WORKER, "move_options", {"goal": "area", "apply": 1})
check(ap.get("ok") and ap.get("wires_removed_of_nets"), f"applying it removes the wires of the touched nets: {ap.get('wires_removed_of_nets')}")
check(not [w for w in st.s["wires"] if w["net"] in nets_mv and not w.get("strap")], f"no thin wire of a net of {mv} is left")
check(sum(1 for w in st.s["wires"] if w.get("strap")) == straps0, "the current straps are all still there")
again = tb.call(TL.WORKER, "auto_route", {"nets": ap["wires_removed_of_nets"]})
tb.call(TL.WORKER, "complete_routing", {})
tb.call(TL.WORKER, "trim_wires", {})
eng.normalise_origin()
drc, lvs = eng.drc_magic("all"), eng.lvs()
fin2 = M.routing(eng)["final"]
check(drc["count"] == 0 and lvs.get("match"), f"those nets routed again: Magic DRC {drc['count']}, LVS {lvs.get('result')}; outline {fin2['area_um2']} um2 (was 8,935.6)")

# ---------------------------------------------------------------- 4. the amplifier: the capacitor array is a flexible piece
d, st, eng, tb = load("opamp_miller", "runs/opamp_miller/20261130_194317", "*_routing_all_r1_start.json", "opamp")
tb.stage = "compaction"
flex = sorted(n for n in st.s["components"] if CP.flexible(tb, n))
check(len(flex) == 2, f"the flexible components are the resistor and the capacitor array: {flex}")
cap = next(n for n in flex if CP.kind_of(tb, n) == "cap")
sh = CP.Search(tb).shapes(cap)
check(len(sh) >= 3, f"{cap} can take {len(sh)} shapes: {[s_[1] for s_ in sh]}")
so = tb.call(TL.WORKER, "shape_options", {"component": cap})
check(so.get("ok") and len(so["options"]) >= 3 and so.get("box_um") is None, "shape_options lists them without holding the component to its box")
b0 = dict(st.s["components"][cap]["box"])
ma = tb.call(TL.WORKER, "make_array", {"component": cap, "n_rows": 4, "dummies": False})
check(ma.get("ok") and st.s["components"][cap]["box"]["w"] != b0["w"], f"make_array reshapes it and its box follows: {b0['w']} x {b0['h']} -> {ma.get('size_um')}")
ao = tb.call(TL.WORKER, "arrange_options", {"max_options": 3})
chg = sorted({c.split("(")[1].split(",")[0].strip("'\"") for o_ in ao.get("options", []) for c in o_.get("shape_changes", []) if "(" in c})
check(ao.get("ok") and set(chg) <= set(flex), f"arrange_options in this step changes the shape of flexible components only (changed: {chg or 'none'})")
print("\n%d failure(s)" % len(fails))
sys.exit(1 if fails else 0)
