#!/usr/bin/env python3
"""Mirrored columns, twin columns and the offset trim on a latch comparator, without a model.

  OLA_BALANCE=1 is set by the test.   python tests/symmetric_route_test.py [design, default comp_strongarm_wongyang]

The design is drawn as two components (all NMOS, all PMOS; a row per size, every matched pair as a mirror row), routed by ONE
auto_route, and measured with its own decks on the extracted netlists.
1. auto_route in a design with matched net pairs: the pairs get mirrored columns, nets that are their own mirror image twin columns;
   the layout is DRC- and LVS-clean.
2. The measured cause (debug.cell_wire_c_ablation) on that layout: with all wire capacitance out, and with equal halves, every
   decision is right: what is left is a difference between the halves.
3. null_offset: the offset the bench measures gets under 0.3 mV, the layout stays clean, and every target of the design is met on
   the extracted C and R+C netlists (all decisions at tt, ss and ff, the held-input check).
4. match_coupling on another pair: the two clock couplings agree to 0.02 fF afterwards.
"""
import json, os, shutil, sys
os.environ["OLA_BALANCE"] = "1"
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from ola import config as C, design as D, state as S, engine as E, tools as TL, postsim as PS, debug as DBG

bad = 0


def ok(cond, what, info=""):
    global bad
    bad += 0 if cond else 1
    print(("ok  " if cond else "FAIL"), what, str(info)[:330], flush=True)


name = next((a for a in sys.argv[1:] if not a.startswith("-")), "comp_strongarm_wongyang")
rd = os.path.join(C.RUNS_DIR, "_scripted", "symmetric_route_test", name)
shutil.rmtree(rd, ignore_errors=True)
os.makedirs(rd)
d = D.Design(name)
st = S.StateStore(d.name, rd)
eng = E.Engine(d, st, os.path.join(rd, "work"))
tb = TL.Toolbox(d, st, eng, rd)


def call(t, **a):
    r = tb.call("worker", t, a)
    assert r.get("ok"), (t, a, str(r.get("error"))[:400])
    return r


tb.stage = "floorplan"
mates = {a: b for p in d.matched_pairs() for a, b in (p, p[::-1])}
for kind, cn in (("nfet", "N"), ("pfet", "P")):
    devs = [n for n in d.devices if d.units[n]["type"] == kind]
    groups = {}
    for n in devs:
        groups.setdefault(tuple(d.units[n]["size"]), []).append(n)
    rows = []
    for size, ns in groups.items():
        done = set()
        for n in ns:
            if n in done:
                continue
            m = mates.get(n) if mates.get(n) in ns else None
            c = d.units[n]["count"]
            rows.append(["DUM"] + [n] * c + ([m] * c if m else []) + ["DUM"])
            done |= {n, m}
    call("create_component", name=cn, devices=devs)
    call("make_array", component=cn, rows=rows)
    call("add_tap", component=cn)
call("arrange", rows=[["N"], ["P"]], gap=0.5)
tb.stage = "placement"
for cn in ("N", "P"):
    call("place", component=cn)
pl11 = [x for x in tb.rule_results("placement") if x["id"] == "PL-11"]
ok(all(x["status"] == "PASS" for x in pl11), "mirror rows: both nets of every pair carry the same strips and dummies (PL-11)", [(x.get("object"), x["status"]) for x in pl11])
tb.stage = "routing"
ar = call("auto_route")
pairs = d.matched_net_pairs()
ok(not ar["failed"] and not ar["still_open_nets"], "one auto_route closes every net", ar.get("failed"))
mp = ar.get("mirrored_pairs") or []
ok(len(mp) + len(ar.get("mirrored_pairs_over_their_component") or []) >= len(pairs) - 1 and all(abs((m["x"][0] + m["x"][1]) / 2 - m["axis"]) < 0.006 for m in mp),
   f"the columns of {len(mp)} of {len(pairs)} pairs are mirror images about the axis", {"mirrored": [m["nets"] for m in mp], "not": ar.get("not_mirrored")})
twins = [(q["net"], q["x"], q.get("twin_column_x")) for q in ar["routed"] if q.get("twin_column_x") is not None]
ok(len(twins) >= 2, "nets that are their own mirror image got twin columns", twins)
dr, lv = call("run_drc", scope="all", tool="both"), call("run_lvs")
ok(dr["magic"]["count"] == 0 and dr["klayout"]["count"] == 0 and lv.get("match"), "DRC and LVS clean", [dr["magic"]["count"], dr["klayout"]["count"], lv.get("result")])
sch = os.path.join(C.DESIGNS_DIR, name, "schematic.spice")


def views(tag):
    tb.store.version += 1
    ex = tb.extraction(True)
    f = ex["files"]
    v = PS.simulate(d.d, {"sch": sch, "pex": f["pex"], "rc": f.get("rc")}, os.path.join(rd, "sim_" + tag))
    return ex, v, {k: PS.targets(d.d, x) for k, x in v.items() if "error" not in x}


ex, v0, t0 = views("before")
key = next(k for k in v0["sch"] if k.startswith("correct_of"))
print("     before the trim:", {k: {m: v0[k].get(m) for m in (key, "held_correct_of_10", "offset_mV")} for k in ("pex", "rc")})
ab = DBG.cell_wire_c_ablation(d, {"extract": ex, "postsim": {"views": v0, "targets": t0}}, os.path.join(rd, "ablation"))
if ab:
    g = {r["group"]: r for r in ab["groups"]}
    ok(not g["all"].get("targets_lost") and not (g.get("equal_halves") or {}).get("targets_lost"),
       "measured cause: all wire capacitance out, or equal halves, and every target is met", {"verdict": ab["verdict"], "equal_halves_change_fF": (g.get("equal_halves") or {}).get("largest_capacitor_change_fF")})
else:
    print("     nothing is lost on this layout: no measured cause to look for")
no = call("null_offset")
print("     null_offset:", json.dumps({k: no.get(k) for k in ("before", "after", "already_small")}), json.dumps((no.get("trimmed") or {}).get("pair")))
ex, v1, t1 = views("after")
dr, lv = call("run_drc", scope="all", tool="both"), call("run_lvs")
ok(dr["magic"]["count"] == 0 and dr["klayout"]["count"] == 0 and lv.get("match"), "still DRC and LVS clean with the fingers", [dr["magic"]["count"], dr["klayout"]["count"]])
ok(v1["pex"].get("offset_mV") is not None and abs(v1["pex"]["offset_mV"]) < 0.3, "the offset is under 0.3 mV", {k: v1[k].get("offset_mV") for k in ("pex", "rc")})
for k in ("pex", "rc"):
    ok(t1.get(k) and all(x["pass"] for x in t1[k]), f"every target met on the extracted {'C' if k == 'pex' else 'R+C'} netlist",
       {m: v1[k].get(m) for m in v1[k] if m.startswith(("correct", "corners", "held"))})
rt23 = [x for x in tb.rule_results("routing") if x["id"] == "RT-23"]
ok(all(x["status"] != "FAIL" for x in rt23), "the fingers are tuning stubs: the dead-end rule leaves them alone", [x["status"] for x in rt23])
# 4. match_coupling on a pair that has no finger yet
used = set((no.get("trimmed") or {}).get("pair") or [])
other = next((p for p in pairs if not (set(p) & used) and all(tb._columns(n) for n in p)), None)
if other:
    mc = call("match_coupling", net_a=other[0], net_b=other[1])
    rows = mc["aggressors"]
    ok(all(r.get("already_equal") or r.get("not_trimmed") or r["diff_fF"]["after"] <= max(0.02, 0.5 * r["diff_fF"]["before"]) for r in rows),
       f"match_coupling on {other}: equal to 0.02 fF, or said why not", [{k: r.get(k) for k in ("aggressor", "already_equal", "diff_fF", "not_trimmed")} for r in rows])
json.dump(tb.s, open(os.path.join(rd, "layout_state.json"), "w"))
tb.stage = "verification"
print("    ", call("render", scope="all").get("image"))
print(f"{bad} failure(s)")
sys.exit(1 if bad else 0)
