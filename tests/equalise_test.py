#!/usr/bin/env python3
"""The engine's equalising pass before the offset trim (Toolbox.auto_equalise) and the nets it is for (checks._unreset). No model.

  python tests/equalise_test.py            the classification and the pass itself (about 2 minutes)
  python tests/equalise_test.py --bench    also the offset trim, the comparator bench at three corners and the input at which
                                           the FIRST decision after start-up turns over (about 12 minutes)

Fixture: tests/fixtures/comp_cascode_double_tail_before_signoff_state.json, the layout Qwen3.5-9B had before sign-off on
2026-12-02. Its first-stage outputs net120 / net97 coupled 0.142 fF and 0.026 fF to the nodes under the cascode (net126 /
net125), which no device ties to a supply. The offset trim brought the steady-state offset to -0.004 mV, but the first decision
after start-up turned over at -2.1 mV: 9 of 10 in the held-input check, no corner passed.

1. _unreset names the nodes inside a transistor stack and nothing else.
2. match_coupling compares a net with an aggressor and its partner with the aggressor's partner.
3. auto_equalise makes the pair equal on those nodes; no DRC error is added, LVS still matches; a second call finds nothing.
4. --bench: 17 of 17 at tt, ss and ff, 10 of 10 held, and the first decision turns over within 0.5 mV of zero.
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
out = os.path.join(C.RUNS_DIR, "_scripted", "equalise_test")
shutil.rmtree(out, ignore_errors=True)
os.makedirs(out)
d = D.Design("comp_cascode_double_tail")
ok(K._unreset(d) == ["net125", "net126"], "the two nodes under the cascode are the nets nothing resets", K._unreset(d))
ok(K._unreset(D.Design("comp_double_tail")) == [], "a comparator whose every internal net has a device to a supply has none", K._unreset(D.Design("comp_double_tail")))
ok(not set(K._unreset(d)) & (set(d.pins) | {n for n in d.nets if d.net_type(n) == "supply"}), "no pin and no supply among them")

st = S.StateStore(d.name, out)
st.s.update(json.load(open(os.path.join(here, "fixtures", "comp_cascode_double_tail_before_signoff_state.json"))))
st.version += 1
eng = E.Engine(d, st, os.path.join(out, "work"))
tb = TL.Toolbox(d, st, eng, out)
tb.stage = "verification"
tb.auto_mirror_routes()
tb.call("worker", "trim_wires", {})

def row(a):
    return next((r for r in a["rows"] if set(r["nets"]) == {"net120", "net97"} and r["to"] in ("net126", "net125") and
                 abs(r["C_fF"][0] - 0.142) < 0.03), None) or max((r for r in a["rows"] if set(r["nets"]) == {"net120", "net97"} and r["to"] in ("net125", "net126")),
                                                                 key=lambda r: r["difference_fF"], default=None)
a0 = tb.pair_asymmetry(floor=0.0)
r0 = row(a0)
ok(r0 is not None and r0["difference_fF"] > 0.08, "before: the first-stage outputs couple unequally to the nodes under the cascode", r0)
d0 = eng.drc_magic("all")["count"]
eq = tb.auto_equalise()
ok(bool(eq) and eq.get("kept") and eq["nets"] == ["net125", "net126"], "auto_equalise drew fingers for those nodes", eq and eq["rows"])
done = [r for r in (eq or {}).get("rows", []) if "after_fF" in r]
ok(bool(done) and all(abs(r["after_fF"][0] - r["after_fF"][1]) < 0.03 for r in done), "the pair is equal there within 0.03 fF",
   [(r["to"], r["before_fF"], r["after_fF"]) for r in done])
ok(any(f["under"] != done[0]["fingers"][0]["under"] for f in done[0]["fingers"]) if done else False,
   "the two fingers lie on the two partner columns (the aggressor and its mirror image)", done and done[0]["fingers"])
ok(eng.drc_magic("all")["count"] <= d0 and bool(eng.lvs().get("match")), "no DRC error added, LVS matches")
con = eng.connectivity()
ok(all(v["connected"] for v in con.values()), "every net is connected")
eq2 = tb.auto_equalise()
ok(not eq2 or not eq2.get("kept"), "a second call draws nothing more", eq2 and eq2["rows"])
C.EQUALISE = False
ok(tb.auto_equalise() is None, "OLA_EQUALISE=0 switches the pass off")
C.EQUALISE = True

if "--bench" in sys.argv:
    from ola import postsim
    sys.path.insert(0, os.path.join(os.path.dirname(here), "scripts"))
    import cmp_first_cycle as F
    nb = tb.auto_null_offset()
    ok(bool(nb) and nb.get("after") is not None and abs(nb["after"]) < 0.3, "the offset trim ends under 0.3 mV", nb and {k: nb.get(k) for k in ("before", "after", "aggressor")})
    ex = eng.extract(rc=False)
    r = postsim.simulate(d.d, {"pex": ex["files"]["pex"]}, os.path.join(out, "sim", "final")).get("pex", {})
    ok(r.get("correct_of_17") == 17 and r.get("corners_correct_of_3") == 3 and r.get("held_correct_of_10") == 10,
       "17 of 17 at three corners and 10 of 10 with the input held", {k: r.get(k) for k in ("correct_of_17", "corners_correct_of_3", "held_correct_of_10", "offset_mV", "delay_ps")})
    th = F.thresholds(F.bench(), os.path.join(C.EVAL_SET, "cmp", d.name, "reference"), ex["files"]["pex"], os.path.join(out, "first_cycle"))
    ok(all(isinstance(x, (int, float)) and abs(x) < 0.5 for x in th), "the first decision after start-up turns over within 0.5 mV of zero, like the later ones", th)
print(f"{bad} failure(s)")
sys.exit(1 if bad else 0)
