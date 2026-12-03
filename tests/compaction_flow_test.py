"""The two flow steps around the move tools, with a stand-in for the worker (no model): Run.compaction between placement and
routing, and Run.routing_moves after the routing loop.

  python tests/compaction_flow_test.py
State: runs/ldo_leung2004/20261130_122118 (its placed layout, and its signed-off layout)."""
import json, os, shutil, sys
os.environ["OLA_BALANCE"] = "1"
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
from ola import config as C, workflow as W, tools as TL, metrics as M, compact as CP

fails = []
def check(ok, what):
    print(("ok   " if ok else "FAIL ") + what)
    if not ok:
        fails.append(what)

base = os.path.join(C.ROOT, "runs/ldo_leung2004/20261130_122118")
script = {"calls": []}
def fake_episode(llm, log, tb, role, stage, tag, system, user, tools, final_tools, max_steps=40, **k):
    """The worker's stand-in: the tool calls of script["calls"], then finish_stage."""
    script.setdefault("tasks", []).append((stage, tag, user, [t["function"]["name"] for t in tools]))
    n = 0
    for name, args in script["calls"]:
        r = tb.call(role, name, args)
        script.setdefault("results", []).append((name, r))
        n += 1
    return {"steps": n + 1, "ended": "finish_stage", "final": {"summary": "stand-in"}}, None
W.run_episode = fake_episode

def new_run(tag, **cfg):
    out = os.path.join(C.RUNS_DIR, "_scripted", f"compaction_flow_test_{tag}")
    shutil.rmtree(out, ignore_errors=True)
    return W.Run("ldo_leung2004", run_dir=out, cfg={"compaction_rounds": 2, "routing_move_rounds": 1, **cfg})

# ---------------------------------------------------------------- compaction: a round that applies the best option is kept
r = new_run("keep")
r.resume_after_placement(base)
a0 = M.floorplan(r.eng)["area_um2"]
script.update(calls=[("move_options", {"apply": 1})], tasks=[], results=[])
out = r.compaction()
a1 = M.floorplan(r.eng)["area_um2"]
check(out["rounds"] and out["rounds"][0]["kept"] and a1 <= 0.85 * a0, f"the round is kept: {a0} -> {a1} um2 ({out.get('area_change_pct')} %)")
check(out["ended"].startswith("no move") and len(out["rounds"]) == 1, f"the step ends when the search offers no further move, without a second worker round ({out['ended']})")
st, tag, task, tools = script["tasks"][0]
check(st == "compaction" and "COMPACTION round 1" in task and "move_options(goal='area', apply=1)" in task, "the task names the measured options")
check("move_component" in tools and "route" not in tools and "create_component" not in tools, "the worker gets the move tools, not the floorplan's grouping tools or the router")
check(r.record["stages"]["compaction"]["kept_rounds"] == 1 and os.path.exists(os.path.join(r.run_dir, "snapshots")), "the step is in the run record")
check(r.store.s["stage"] == "compaction", "the stage of the layout state is 'compaction'")

# ---------------------------------------------------------------- compaction: a round that makes it larger is put back
r = new_run("putback")
r.resume_after_placement(base)
a0 = M.floorplan(r.eng)["area_um2"]
script.update(calls=[("move_component", {"component": "ST2", "x": -30, "y": 0})], tasks=[], results=[])
out = r.compaction()
check(script["results"][0][1].get("ok") and not out["rounds"][0]["kept"] and abs(M.floorplan(r.eng)["area_um2"] - a0) < 1.0,
      f"a move that makes the outline larger is put back ({out['rounds'][0]['area_change_pct']} %); the step ends: {out['ended']}")
# a refused call puts another state object in the store: the flow must still see what the worker did afterwards
r = new_run("refused_then_good")
r.resume_after_placement(base)
a0 = M.floorplan(r.eng)["area_um2"]
script.update(calls=[("move_component", {"component": "ST2", "x": 30, "y": 40}), ("move_options", {"apply": 1})], tasks=[], results=[])
out = r.compaction()
check(script["results"][0][1].get("ok") is False and out["rounds"][0]["kept"] and not out["rounds"][0]["nothing_changed"] and M.floorplan(r.eng)["area_um2"] <= 0.85 * a0,
      f"after a refused move the round's real result is measured and kept ({out['rounds'][0]['area_change_pct']} %)")
r = new_run("refused_then_worse")
r.resume_after_placement(base)
a0 = M.floorplan(r.eng)["area_um2"]
script.update(calls=[("move_component", {"component": "ST2", "x": 30, "y": 40}), ("move_component", {"component": "ST2", "x": -30, "y": 0})], tasks=[], results=[])
out = r.compaction()
check(not out["rounds"][0]["kept"] and not out["rounds"][0]["nothing_changed"] and abs(M.floorplan(r.eng)["area_um2"] - a0) < 1.0,
      f"after a refused move a move that makes the outline larger is still put back ({out['rounds'][0]['area_change_pct']} %)")
script.update(calls=[], tasks=[], results=[])
r = new_run("nothing")
r.resume_after_placement(base)
out = r.compaction()
check(out["rounds"][0]["nothing_changed"] and not out["rounds"][0]["kept"] and len(out["rounds"]) == 1, "a worker that changes nothing ends the step after one round")
script.update(calls=[], tasks=[], results=[])
r = new_run("off", compaction_rounds=0)
r.resume_after_placement(base)
check(r.compaction()["rounds"] == [] and not script["tasks"], "compaction_rounds = 0 switches the step off")

# ---------------------------------------------------------------- routing moves on the finished layout
r = new_run("moves")
r.resume_from_signoff(base)
r.set_stage("routing")
check("compaction" in r._skip, "a run that goes on from a routed layout skips the compaction")
m0 = M.routing(r.eng)
w0, f0 = round(sum(v["total_length_um"] for v in m0["nets"].values()), 1), m0["final"]["area_um2"]
def moves_and_reroute():
    pass
script.update(calls=[("move_options", {"goal": "area", "apply": 1})], tasks=[], results=[])
orig = W.run_episode
def ep2(llm, log, tb, role, stage, tag, *a, **k):
    out_, _ = orig(llm, log, tb, role, stage, tag, *a, **k)
    res = script["results"][-1][1]
    if res.get("wires_removed_of_nets"):
        tb.call(role, "auto_route", {"nets": res["wires_removed_of_nets"]})
    return out_, None
W.run_episode = ep2
out = r.routing_moves()
W.run_episode = orig
rd = out["rounds"][0] if out["rounds"] else {}
print("     ", json.dumps({k: rd.get(k) for k in ("before", "after", "long_nets_um", "new_hard_failures", "kept", "moved")})[:700])
check(bool(out["rounds"]), f"the round runs: long nets {[x['net'] for x in rd.get('long_nets', [])]}, {rd.get('wire_options')} wire and {rd.get('area_options')} area option(s)")
st, tag, task, tools = script["tasks"][0]
check(st == "routing" and "OPTIMISATION round" in task and "move_options" in tools and "auto_route" in tools, "the task and the tools of the round")
m1 = M.routing(r.eng)
if rd.get("kept"):
    check(m1["final"]["area_um2"] <= 0.98 * f0 or rd["after"]["wire_um"] <= 0.97 * rd["before"]["wire_um"], f"kept: outline {f0} -> {m1['final']['area_um2']} um2, wire {rd['before']['wire_um']} -> {rd['after']['wire_um']} um")
    check(rd["after"]["open_nets"] == 0 and len(rd["after"]["hard_rules_failing"]) <= len(rd["before"]["hard_rules_failing"])
          and not {"RT-01", "RT-02", "RT-03", "RT-04", "RT-23"} & set(rd["new_hard_failures"]),
          f"every net connected, DRC / LVS rules pass, no more hard rules fail than before ({rd['before']['hard_rules_failing']} -> {rd['after']['hard_rules_failing']})")
else:
    check(abs(m1["final"]["area_um2"] - f0) < 1.0, f"not kept (new failures {rd.get('new_hard_failures')}): the routed layout from before is back")
drc, lvs = r.eng.drc_magic("all"), r.eng.lvs()
check(drc["count"] == 0 and lvs.get("match"), f"the layout after the round: Magic DRC {drc['count']}, LVS {lvs.get('result')}")
check(r.tb.call(TL.WORKER, "move_options", {}).get("ok") is False, "after the round the move tools refuse again")
print("\n%d failure(s)" % len(fails))
sys.exit(1 if fails else 0)
