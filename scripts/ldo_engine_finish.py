#!/usr/bin/env python3
"""The engine's own current-path steps on an LDO layout an agent ended with. No model.

  python scripts/ldo_engine_finish.py <run folder> [--state <file>] [--tag <name>] [--no-sim] [--declared] [--out <folder>]

The layout as the agent left it (the sign-off snapshot of the run, or --state), then what the flow now does before a routed
layout is judged: the currents of the nets measured on the schematic (Toolbox.measure_currents), the current straps of a
load-current net put back where they are missing (Toolbox.current_straps_missing, complete_routing), wires trimmed.
It ends with DRC, LVS, the resistance of every load-current path on the R+C netlist (rule RT-24), and the design's bench on the
extracted C and R+C netlists. Result: <out>/<tag>.json, the layout state <tag>_state.json and a picture <tag>.png.
Default out: results/debug/ldo_layout/engine_finish. It answers: is the placement usable, and are the power paths the problem?
"""
import argparse, glob, json, os, shutil, sys, time
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from ola import config as C, design as D, state as S, engine as E, tools as TL, checks as K, postsim

ap = argparse.ArgumentParser()
ap.add_argument("run")
ap.add_argument("--state", default=None)
ap.add_argument("--tag", default=None)
ap.add_argument("--no-sim", action="store_true")
ap.add_argument("--declared", action="store_true", help="keep the currents the run's analysis declared (the components then keep their size)")
ap.add_argument("--out", default=os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "results", "debug", "ldo_layout", "engine_finish"))
a = ap.parse_args()
run = os.path.abspath(a.run)
f = a.state or (sorted(glob.glob(os.path.join(run, "snapshots", "*signoff*.json"))) or [os.path.join(run, "signoff", "layout_state.json")])[-1]
state = json.load(open(f))
state = state.get("state", state) if "components" not in state else state
name = state["design"]
tag = a.tag or name
wd = os.path.join(C.RUNS_DIR, "_scripted", f"ldo_finish_{tag}")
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
say = lambda *x: print(f"[{time.time() - t0:7.1f} s]", *x, file=sys.stderr, flush=True)
rec = {"design": name, "run": os.path.relpath(run, os.path.dirname(C.RUNS_DIR)), "state": os.path.basename(f), "generation": st.s.get("gen"),
       "declared_by_the_analysis_mA": (st.s.get("analysis") or {}).get("net_currents_mA")}


def paths():
    """RT-24 on the layout as it is: {net: ohm, drop, sense error}, or the reason there is none."""
    lvs = eng.lvs()
    if not lvs.get("match"):
        return {"lvs": lvs.get("result")}
    ex = eng.extract(rc=True)
    out = {}
    for r in K.load_current_paths(eng, ex, eng.net_currents(), True):
        if r["id"] == "RT-24" and isinstance(r.get("measured"), dict):
            for n, v in (r["measured"].get("nets") or {}).items():
                out[n] = {k: v.get(k) for k in ("current_mA", "pin_to_all_devices_ohm", "drop_mV", "limit_drop_mV", "strapped", "note") if v.get(k) is not None}
                if v.get("sense_terminals"):
                    out[n]["sense_error_mV"] = v["sense_terminals"].get("error_mV")
            out["_status"] = r["status"]
    return out


try:
    so = json.load(open(os.path.join(run, "signoff", "signoff.json")))
    views = (so.get("postsim") or {}).get("views") or {}
    rec["agent_layout"] = {"schematic": views.get("sch"), "extracted_C": views.get("pex"), "extracted_RC": views.get("rc")}
except Exception as e:
    rec["agent_layout"] = {"error": repr(e)[:200]}
sizes0 = {c: eng.size(c) for c, v in st.s["components"].items() if v.get("box")}
mc = None if a.declared else tb.measure_currents()
rec["measured_mA"] = mc and {"condition": mc.get("condition"), "nets": {n: v for n, v in (mc.get("nets") or {}).items() if v >= 0.1},
                            "devices": {n: v for n, v in (mc.get("devices") or {}).items() if v >= 0.1}, "error": mc.get("error")}
grown = {c: [list(sizes0[c]), list(eng.size(c))] for c in sizes0 if tuple(eng.size(c)) != tuple(sizes0[c])}
rec["components_that_change_size_with_the_measured_currents"] = grown
if grown:
    rec["note"] = "a component is drawn differently with the measured currents (trunk room, array build): this placement cannot be finished as it is"
else:
    say("paths before")
    rec["paths_before"] = paths()
    say("paths before done", json.dumps(rec["paths_before"])[:300])
    miss = tb.current_straps_missing()
    say("straps missing", miss)
    rec["straps_missing"] = [list(x) for x in miss]
    if miss or any(tb.routing_gaps().values()):               # nets the run left open are the flow's completion step too
        keep = tb._routing_state()
        g0 = sum(len(v) for v in tb.routing_gaps().values())
        r = tb.complete_routing()
        g1 = sum(len(v) for v in tb.routing_gaps().values())
        say("complete_routing done", json.dumps({k: r.get(k) for k in ("current_straps", "failed")})[:400], [g0, g1])
        rec["straps_restored"] = {"straps": r.get("current_straps"), "closed": [c["net"] for c in r.get("closed", [])], "failed": r.get("failed"),
                                  "sense_wires": r.get("sense_wires"),
                                  "open_nets_and_missing_pins": [g0, g1], "kept": g1 <= g0}
        if g1 > g0:
            tb._put_routing_state(keep)
            st.version += 1
    tb.stage = "verification"
    tb.call("worker", "trim_wires", {})
    eng.normalise_origin()
    rec["drc_errors"] = eng.drc_magic("all")["count"]
    rec["lvs_match"] = bool(eng.lvs().get("match"))
    con = eng.connectivity()
    rec["open_nets"] = sorted(n for n, v in con.items() if not v["connected"])
    say("drc", rec["drc_errors"], "lvs", rec["lvs_match"], "open", rec["open_nets"])
    rec["paths_after"] = paths()
    say("paths after", json.dumps(rec["paths_after"])[:300])
    bb = eng.comp_bbox()
    rec["size_um"] = [round(bb[2] - bb[0], 2), round(bb[3] - bb[1], 2)]
    if not a.no_sim and rec["lvs_match"]:
        ex = eng.extract(rc=True)
        sim = postsim.simulate(d.d, {"pex": ex["files"]["pex"], "rc": ex["files"].get("rc")}, os.path.join(wd, "sim", "final"))
        rec["after"] = {"extracted_C": sim.get("pex"), "extracted_RC": sim.get("rc")}
    try:
        tb.call("worker", "render", {"out": os.path.join(a.out, tag + ".png")})
    except Exception:
        pass
rec["seconds"] = round(time.time() - t0, 1)
json.dump(rec, open(os.path.join(a.out, tag + ".json"), "w"), indent=1)
json.dump(st.s, open(os.path.join(a.out, tag + "_state.json"), "w"))
brief = lambda v: v and {k: (round(v[k], 4) if isinstance(v.get(k), float) else v.get(k)) for k in ("in_regulation_at_full_load", "load_in_regulation_mA", "vout_imax_V", "load_reg_mV_per_mA", "dropout_imax_mV", "psrr_1kHz_imax_dB", "load_step_undershoot_mV", "error") if k in v}
print(json.dumps({k: rec.get(k) for k in ("design", "measured_mA", "components_that_change_size_with_the_measured_currents", "note", "paths_before", "straps_missing", "straps_restored",
                                         "drc_errors", "lvs_match", "open_nets", "paths_after", "size_um", "seconds")}, indent=1)[:6000])
for k in ("schematic", "extracted_C", "extracted_RC"):
    print("agent", k, brief((rec.get("agent_layout") or {}).get(k)))
for k in ("extracted_C", "extracted_RC"):
    print("after", k, brief((rec.get("after") or {}).get(k)))
