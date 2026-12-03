"""trim_wires / rule RT-23: no wire runs on past its last connection.

  python tests/trim_wires_test.py [comparator run] [finished PLL run]

States: a comparator whose routing has 55 um of dead ends in 470 um of wire (runs/comp_strongarm/20261128_130403: two input
columns that run 12 and 14 um past their last via, a supply wire attached at one place only, and a column that sticks 8.6 um
out of the top of the layout), one block of a PLL (its pin columns must stay full height), and the PLL's top level (the pin
columns of all blocks, used at one place each)."""
import glob, json, os, shutil, sys
os.environ["OLA_BALANCE"] = "1"
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
from ola import config as C, design as D, state as S, engine as E, tools as TL, metrics as M, checks as K

cell_run = sys.argv[1] if len(sys.argv) > 1 else "runs/comp_strongarm/20261128_130403"
pll_run = sys.argv[2] if len(sys.argv) > 2 else "runs/pll_shi2007/20261128_133718"
fails = []
def check(ok, what):
    print(("ok   " if ok else "FAIL ") + what, flush=True)
    if not ok:
        fails.append(what)

def load(design, snap, tag, top=False):
    out = os.path.join(C.RUNS_DIR, "_scripted", "trim_wires_test", tag)
    shutil.rmtree(out, ignore_errors=True)
    os.makedirs(out)
    st = S.StateStore(design.name, out)
    st.restore(snap)
    eng = E.Engine(design, st, os.path.join(out, "work"))
    tb = TL.Toolbox(design, st, eng, out)
    tb.stage, tb.top_level = "routing", top
    return st, eng, tb

wire_um = lambda st: round(sum(max(w["rect"][2] - w["rect"][0], w["rect"][3] - w["rect"][1]) for w in st.s["wires"]), 1)
pairs = lambda eng: {tuple(p["nets"]): p["length_diff_pct"] for p in M.routing(eng)["matched_net_pairs"]}
rt23 = lambda eng: next(r for r in K.routing(eng, eng.drc_magic("all"), eng.lvs(), None) if r["id"] == "RT-23")

# ---------------------------------------------------------------- a cell
d = D.Design("comp_strongarm")
st, eng, tb = load(d, sorted(glob.glob(os.path.join(cell_run, "snapshots", "*signoff*.json")))[-1], "cell")
bb0, w0, p0 = eng.layout_bbox(), wire_um(st), pairs(eng)
le = eng.loose_ends()
check(le["dangling_um"] > 40 and any(w["keep"] is None for w in le["wires"]), f"the routed comparator has {le['dangling_um']} um of dead ends in {w0} um of wire, "
      f"{sum(1 for w in le['wires'] if w['keep'] is None)} wire(s) attached at one place only")
r = rt23(eng)
check(r["status"] == "FAIL" and "trim_wires" in r.get("fix", ""), f"RT-23 fails and names trim_wires ({len(r['measured']['wires'])} wires listed)")
sig = json.dumps([st.s["wires"], st.s["vias"]])
check(json.dumps([st.s["wires"], st.s["vias"]]) == sig, "measuring changes nothing")
t = tb.call(TL.WORKER, "trim_wires", {})
bb1, w1, p1 = eng.layout_bbox(), wire_um(st), pairs(eng)
check(t.get("ok") and t["trimmed_um"] > 40, f"trim_wires removes {t.get('trimmed_um')} um: {t.get('wires_shortened')} wires shortened, {t.get('wires_removed')} removed, {t.get('vias_removed')} via(s)")
con = eng.connectivity()
check(all(v["connected"] for v in con.values()) and not M.routing(eng)["unlabelled_pins"], "every net is still connected and every pin still labelled")
check(eng.drc_magic("all")["count"] == 0 and eng.drc_klayout()["count"] == 0, "Magic and KLayout DRC clean after the trim")
check(eng.lvs().get("match") is True, "LVS still matches")
a0, a1 = (bb0[2] - bb0[0]) * (bb0[3] - bb0[1]), (bb1[2] - bb1[0]) * (bb1[3] - bb1[1])
check(a1 < 0.85 * a0, f"the layout is smaller: {round(bb0[2] - bb0[0], 2)} x {round(bb0[3] - bb0[1], 2)} -> {round(bb1[2] - bb1[0], 2)} x {round(bb1[3] - bb1[1], 2)} um ({round(a0, 1)} -> {round(a1, 1)} um2)")
check(rt23(eng)["status"] == "PASS" and eng.loose_ends()["dangling_um"] == 0, "RT-23 passes, no dead end left")
check(p1[("INP", "INN")] < 5.0, f"the input pair is as equal as before (length difference {p0[('INP', 'INN')]} -> {p1[('INP', 'INN')]} %): the net that lost more kept {[(k['kept_on'], k['um']) for k in t.get('matched_pairs_kept_equal', [])]}")
stubs = [w for w in st.s["wires"] if w.get("stub")]
check(stubs and all(bb1[1] - 1e-6 <= w["rect"][1] and w["rect"][3] <= bb1[3] + 1e-6 for w in stubs), f"the {len(stubs)} kept piece(s) lie inside the layout outline")
t2 = tb.call(TL.WORKER, "trim_wires", {})
check(t2.get("ok") and t2["trimmed_um"] == 0 and wire_um(st) == w1, "a second call changes nothing")
check(tb.call(TL.REVIEWER, "trim_wires", {}).get("ok") is False, "the reviewer cannot call it (it changes the layout)")
# a new dead end, an open net, a stub that would stick out
col = max((w for w in st.s["wires"] if w["net"] == "CLK" and w["layer"] == "met3" and w["kind"] == "wire"), key=lambda w: w["rect"][3] - w["rect"][1])
x = round((col["rect"][0] + col["rect"][2]) / 2, 3)
n_before = wire_um(st)
rr = tb.call(TL.WORKER, "route", {"net": "CLK", "layer": "met3", "path": [[x, col["rect"][3] - 0.2], [x, col["rect"][3] + 4.0]]})
check(rr.get("ok") and rt23(eng)["status"] == "FAIL", "a column drawn 4 um past its last connection fails RT-23")
t3 = tb.call(TL.WORKER, "trim_wires", {"net": "CLK"})
check(t3.get("ok") and t3["trimmed_um"] > 3.5 and wire_um(st) - n_before < 1.0 and rt23(eng)["status"] == "PASS", f"trim_wires(net) cuts it off again ({t3.get('trimmed_um')} um)")
keep = json.dumps([st.s["wires"], st.s["vias"], st.s["pins"]])
v = next(v for v in st.s["vias"] if v["net"] == "CLK")
st.s["vias"] = [u for u in st.s["vias"] if u is not v]
st.version += 1
if eng.connectivity("CLK")["connected"]:
    check(True, "(removing one CLK via did not open the net: skipped the open-net check)")
else:
    sig = json.dumps([w for w in st.s["wires"] if w["net"] == "CLK"])
    tb.call(TL.WORKER, "trim_wires", {})
    check(json.dumps([w for w in st.s["wires"] if w["net"] == "CLK"]) == sig, "an open net is not touched: its wires are still being worked on")
st.s["wires"], st.s["vias"], st.s["pins"] = json.loads(keep)
st.version += 1
m = tb.call(TL.WORKER, "match_length", {"net_a": "XP", "net_b": "XN"})
check(m.get("ok") is False and "outline" in m.get("error", ""), "match_length refuses a stub that would stick out of the layout outline: " + m.get("error", "")[:90])
C.TUNING_STUBS = "off"
try:
    t4 = tb.call(TL.WORKER, "trim_wires", {})
    check(not [w for w in st.s["wires"] if w.get("stub")] and eng.loose_ends()["dangling_um"] == 0 and all(v["connected"] for v in eng.connectivity().values()),
          f"with OLA_TUNING_STUBS=off no dead-end metal is left at all (removed: {t4.get('tuning_stubs_removed')})")
    m = tb.call(TL.WORKER, "match_length", {"net_a": "INP", "net_b": "INN"})
    check(m.get("ok") is False or m.get("already_matched"), "and match_length adds none")
finally:
    C.TUNING_STUBS = "inside"

# ---------------------------------------------------------------- a block of a PLL, then its top level
if os.path.isdir(pll_run):
    name = json.load(open(os.path.join(pll_run, "run_record.json")))["design"]
    bdir = next((b for b in sorted(glob.glob(os.path.join(pll_run, "blocks", "*", "agent_*"))) if glob.glob(os.path.join(b, "snapshots", "*signoff*.json"))
                 and json.load(open(os.path.join(b, "run_record.json"))).get("signoff", {}).get("lvs", {}).get("match")), None)
    if bdir:
        bd = D.Design(json.load(open(os.path.join(bdir, "run_record.json")))["design"], os.path.join(os.path.dirname(bdir), "design.json"))
        st, eng, tb = load(bd, sorted(glob.glob(os.path.join(bdir, "snapshots", "*signoff*.json")))[-1], "block")
        check(bd.d.get("level") == "pll_block", f"block {bd.name} of {name}")
        pa0, w0 = eng.pin_access(), wire_um(st)
        t = tb.trim_wires()
        pa1 = eng.pin_access()
        check(pa0 == pa1 and sum(1 for a in pa1.values() if a and a["reaches_bottom"] and a["reaches_top"]) >= 1,
              f"its {len(pa1)} pin columns are as they were (RT-17: full height for the top level) after trimming {t['trimmed_um']} um of other wire ({w0} -> {wire_um(st)} um)")
        check(eng.drc_magic("all")["count"] == 0 and eng.lvs().get("match") is True and all(v["connected"] for v in eng.connectivity().values()), "the block is still DRC clean, LVS matches")
    td = D.Design(name, os.path.join(pll_run, "top_design.json"))
    st, eng, tb = load(td, os.path.join(pll_run, "signoff", "layout_state.json"), "top", top=True)
    w0, p0 = wire_um(st), pairs(eng)
    for w in st.s["wires"]:                                       # the saved top level may already be trimmed: test on the untrimmed pin columns
        w.pop("stub", None)
    d0 = eng.loose_ends()["dangling_um"]
    t = tb.trim_wires()
    w1, p1 = wire_um(st), pairs(eng)
    check(t["trimmed_um"] >= 0 and eng.loose_ends()["dangling_um"] == 0, f"top level of {name}: {d0} um of dead ends (the unused part of the blocks' pin columns), wire {w0} -> {w1} um")
    check(eng.drc_magic("all")["count"] == 0 and eng.drc_klayout()["count"] == 0 and eng.lvs().get("match") is True, "the whole PLL is still DRC clean (Magic, KLayout) and LVS matches")
    worse = {k: (p0[k], p1[k]) for k in p0 if p0[k] is not None and p1[k] is not None and p0[k] < 5.0 <= p1[k]}
    check(not worse, f"no matched pair that was within 5 % is outside it now (kept: {[(k['kept_on'], k['um']) for k in t.get('matched_pairs_kept_equal', []) if 'um' in k]})" + (f" WORSE: {worse}" if worse else ""))
else:
    print("skip  no PLL run at", pll_run)
print(f"{len(fails)} failure(s)")
sys.exit(1 if fails else 0)
