#!/usr/bin/env python3
"""The engine's own steps on a layout an agent ended with. No model.

  python scripts/cmp_engine_finish.py <run folder> [--mode signoff|route] [--out <folder>]

  signoff  the layout as the agent left it, then what the flow now does before sign-off: the single nets that couple unequally
           drawn again as their own mirror image (Toolbox.auto_mirror_routes), wires trimmed, the offset cancelled against the
           design's bench (Toolbox.auto_null_offset).
  route    the agent's PLACEMENT only: all wires removed, the components put back on the mirror axis and turned so that each
           net of a pair keeps its side (keep_axis, keep_sides: what the flow now does before routing), one auto_route over
           all nets, then the same sign-off steps.

Both end with DRC, LVS, extraction (C and R+C) and the design's bench on both netlists. Result: <out>/<design>_<mode>.json,
the layout state <design>_<mode>_state.json and a picture <design>_<mode>.png. Default out: results/debug/cmp_layout/engine_finish.
It answers one question for a failed run: was the placement the problem, or what was drawn on it afterwards?
"""
import argparse, json, os, shutil, sys, time
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from ola import config as C, design as D, state as S, engine as E, tools as TL, postsim

ap = argparse.ArgumentParser()
ap.add_argument("run")
ap.add_argument("--mode", default="signoff", choices=("signoff", "route"))
ap.add_argument("--state", default=None, help="start from this layout state instead of <run>/signoff/layout_state.json (e.g. a snapshot)")
ap.add_argument("--tag", default=None, help="name of the result files (default <design>_<mode>)")
ap.add_argument("--out", default=os.path.join(C.ROOT if hasattr(C, "ROOT") else os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "results", "debug", "cmp_layout", "engine_finish"))
a = ap.parse_args()
C.BALANCE = True
run = os.path.abspath(a.run)
state = json.load(open(a.state or os.path.join(run, "signoff", "layout_state.json")))
state = state.get("state", state) if "components" not in state else state
name = state["design"]
wd = os.path.join(C.RUNS_DIR, "_scripted", f"engine_finish_{a.tag or name + '_' + a.mode}")
shutil.rmtree(wd, ignore_errors=True)
os.makedirs(wd)
os.makedirs(a.out, exist_ok=True)
d = D.Design(name)
st = S.StateStore(d.name, wd)
st.s.update(state)
st.version += 1
eng = E.Engine(d, st, os.path.join(wd, "work"))
tb = TL.Toolbox(d, st, eng, wd)
tb.stage = "routing"
t0 = time.time()
rec = {"design": name, "run": os.path.relpath(run, os.path.dirname(C.RUNS_DIR)), "mode": a.mode, "generation": st.s.get("gen")}
try:
    before = json.load(open(os.path.join(run, "signoff", "signoff.json")))
    views = (before.get("postsim") or {}).get("views") or {}
    rec["agent_layout"] = {"extracted_C": views.get("pex"), "extracted_RC": views.get("rc")}
except Exception as e:
    rec["agent_layout"] = {"error": repr(e)[:200]}
if a.mode == "route":
    eng.clear_routes(None, straps=True)
    st.s["pins"] = []
    st.s["strap_n"] = st.s["strap_nb"] = 0
    rec["keep_axis"] = tb.keep_axis()
    rec["keep_sides"] = tb.keep_sides()
    r = tb.call("worker", "auto_route", {"widths": dict(st.s.get("net_widths") or {})})
    rec["auto_route"] = {k: r.get(k) for k in ("ok", "error", "mirrored_pairs", "not_mirrored", "mirrored_on_another_try", "still_open_nets", "pins_missing",
                                               "components_off_the_mirror_axis") if r.get(k) is not None}
tb.stage = "verification"
tb.call("worker", "trim_wires", {})
asym = tb.pair_asymmetry()
rec["halves_differ_fF_before"] = asym and {"worst": asym["worst_fF"], "largest": asym["rows"][:5]}
mr = tb.auto_mirror_routes()
rec["mirror_routes"] = mr and {k: mr.get(k) for k in ("before_fF", "after_fF", "kept", "steps", "largest_after")}
if mr and mr.get("kept"):
    tb.call("worker", "trim_wires", {})
rec["equalise"] = tb.auto_equalise()
nb = tb.auto_null_offset()
rec["null_offset"] = nb
eng.normalise_origin()
rec["drc_errors"] = eng.drc_magic("all")["count"]
rec["lvs_match"] = bool(eng.lvs().get("match"))
con = eng.connectivity()
rec["open_nets"] = sorted(n for n, v in con.items() if not v["connected"])
ex = eng.extract(rc=True)
sim = postsim.simulate(d.d, {"pex": ex["files"]["pex"], "rc": ex["files"].get("rc")}, os.path.join(wd, "sim", "final"))
rec["after"] = {"extracted_C": sim.get("pex"), "extracted_RC": sim.get("rc")}
bb = eng.comp_bbox()
rec["seconds"] = round(time.time() - t0)
tag = a.tag or f"{name}_{a.mode}"
json.dump(rec, open(os.path.join(a.out, tag + ".json"), "w"), indent=1, default=str)
json.dump(st.s, open(os.path.join(a.out, tag + "_state.json"), "w"))
try:
    eng.render_gds(os.path.join(a.out, tag + ".png"), "all")
except Exception as e:
    print("picture:", repr(e)[:200])
show = lambda m: m and {k: m.get(k) for k in m if k.startswith(("correct", "corners", "held", "offset", "delay_ps"))}
print(tag, "| agent:", json.dumps(show(rec["agent_layout"].get("extracted_C"))), "| after C:", json.dumps(show(rec["after"]["extracted_C"])),
      "| after R+C:", json.dumps(show(rec["after"]["extracted_RC"])), "| DRC", rec["drc_errors"], "LVS", rec["lvs_match"], "| mirror", mr and [mr.get("before_fF"), mr.get("after_fF")],
      "| null", nb and [nb.get("before"), nb.get("after"), nb.get("skipped")], f"| {rec['seconds']} s")
print("ALL DONE")
