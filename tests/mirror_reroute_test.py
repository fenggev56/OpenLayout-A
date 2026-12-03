#!/usr/bin/env python3
"""The engine's mirror re-route before sign-off (Toolbox.auto_mirror_routes). No model.

  python tests/mirror_reroute_test.py            the step itself (about 2 minutes)
  python tests/mirror_reroute_test.py --bench    also the offset step and the comparator bench at three corners (about 10 minutes)

Fixture: tests/fixtures/comp_double_tail_hand_routed_state.json, the layout Qwen3.5-9B ended with on 2026-12-02. Its three
matched pairs stand as mirrored columns, but the tail nets, the clock and the supplies were drawn by hand beside or over one
half: 12 of 17 decisions right after layout, offset outside the bench's search range.

1. pair_asymmetry names what the two halves see differently, the supplies and the tail nets included (rule RT-21 of that day
   looked at the clock only).
2. auto_mirror_routes draws those single nets again as their own mirror image; the largest difference falls below a third,
   every net stays connected, no DRC error is added. A layout that is already mirrored is left alone.
3. --bench: after it and null_offset, 17 of 17 decisions at tt, ss and ff and 10 of 10 with the input held.
"""
import json, os, shutil, sys
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from ola import config as C, design as D, state as S, engine as E, tools as TL, checks as K

bad = 0


def ok(cond, what, info=""):
    global bad
    bad += 0 if cond else 1
    print(("ok  " if cond else "FAIL"), what, str(info)[:500], flush=True)


C.BALANCE = True
here = os.path.dirname(os.path.abspath(__file__))
out = os.path.join(C.RUNS_DIR, "_scripted", "mirror_reroute_test")
shutil.rmtree(out, ignore_errors=True)
os.makedirs(out)
d = D.Design("comp_double_tail")
st = S.StateStore(d.name, out)
st.s.update(json.load(open(os.path.join(here, "fixtures", "comp_double_tail_hand_routed_state.json"))))
st.version += 1
eng = E.Engine(d, st, os.path.join(out, "work"))
tb = TL.Toolbox(d, st, eng, out)
tb.stage = "verification"

a0 = tb.pair_asymmetry()
tos = {r["to"] for r in a0["rows"] if r["difference_fF"] > 0.15}
ok(a0["worst_fF"] > 1.0 and {"VDD", "net18", "VCLK1"} <= tos, "the halves differ by more than 1 fF; supply, tail and clock are named", {"worst": a0["worst_fF"], "to": sorted(tos)})
d0 = eng.drc_magic("all")["count"]
r = tb.auto_mirror_routes()
con = eng.connectivity()
ok(r and r.get("kept") and r["after_fF"] < r["before_fF"] / 3, "the single nets are drawn again and the largest difference falls below a third",
   {k: r.get(k) for k in ("before_fF", "after_fF")} if r else r)
ok(all(v["connected"] for v in con.values()) and eng.drc_magic("all")["count"] <= d0 and eng.lvs().get("match"),
   "every net connected, no DRC error added, LVS matches", {"open": [n for n, v in con.items() if not v["connected"]], "drc": [d0, eng.drc_magic("all")["count"]]})
ok(any(w.get("twin") for w in st.s["wires"]), "twin columns stand at the mirror places", sorted({w["net"] for w in st.s["wires"] if w.get("twin")}))
print("   steps:", json.dumps([{k: v for k, v in s_.items() if k != "not_mirrored"} for s_ in r["steps"]])[:600])
print("   left:", json.dumps(r.get("largest_after"))[:400])
r2 = tb.auto_mirror_routes()
ok(r2 is None or not r2.get("kept") or r2["after_fF"] < r["after_fF"], "a second call changes nothing unless it finds something better", r2 and {k: r2.get(k) for k in ("before_fF", "after_fF", "kept")})
C.MIRROR_REROUTE = False
ok(tb.auto_mirror_routes() is None, "OLA_MIRROR_REROUTE=0 switches the step off")
C.MIRROR_REROUTE = True
if "--bench" in sys.argv:
    from ola import postsim
    nb = tb.auto_null_offset()
    print("   null_offset:", json.dumps(nb)[:1200])
    ex = tb.extraction(False)
    m = postsim.simulate(d.d, {"pex": ex["files"]["pex"]}, os.path.join(out, "sim", "after")).get("pex") or {}
    ok(m.get("correct_of_17") == 17 and m.get("corners_correct_of_3") == 3 and m.get("held_correct_of_10") == 10,
       "after the offset step: every decision right at three corners", m)
print(f"{bad} failure(s)")
sys.exit(1 if bad else 0)
