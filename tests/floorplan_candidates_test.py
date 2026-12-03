#!/usr/bin/env python3
"""The floorplan stage with several workers at once (workflow.Run.floorplan_candidates): which candidate is taken, when the
review runs, when the rounds end. No model and no layout tool: the candidates, the rule gate and the reviewer are stand-ins.

  $OLA_PY tests/floorplan_candidates_test.py
"""
import json, os, sys, tempfile
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from ola.workflow import Run
from ola import prompts as PR

fails = []


def check(name, cond, got=None):
    print(("ok   " if cond else "FAIL ") + name + ("" if cond else f"   got: {got}"))
    if not cond:
        fails.append(name)


def make(script, verdicts, n=3, optimise=3, **cfg):
    """A run whose candidates come from `script`: per round a list of (mark, hard failures, warnings, area) or None (no result)."""
    td = tempfile.mkdtemp()
    r = Run("cm_n_1to1", run_dir=td, cfg={"floorplan_candidates": n, "floorplan_optimize": optimise, **cfg})
    r.set_stage("floorplan")
    calls = {"review": 0, "rounds": [], "feedback": [], "accept": []}

    def run_cands(rnd, start, feedback, optimise_, accept=None):
        calls["rounds"].append(rnd)
        calls["feedback"].append(feedback)
        out = []
        for k, c in enumerate(script[rnd - 1], 1):
            if c is None:
                out.append({"round": rnd, "k": k, "error": "no result"})
                continue
            mark, hard, soft, area = c
            hard = hard if isinstance(hard, list) else ["FP-01"] * hard      # a number = that many failures of a rule that is not about quality
            st = json.load(open(start))
            st["components"] = {"A": {"mark": mark, "hard": hard, "soft": soft}}
            p = os.path.join(td, f"cand_r{rnd}_c{k}.json")
            json.dump(st, open(p, "w"))
            out.append({"round": rnd, "k": k, "steps": 5, "ended": "finish_stage", "seconds": 1.0 + k, "summary": f"candidate {mark}", "incomplete": 0,
                        "gate": {"gate": "FAIL" if hard else "PASS", "hard_failures": list(hard), "soft_warnings": ["FP-09"] * soft},
                        "cost_raw": {"area_um2": area, "wire_estimate_um": 100.0}, "metrics": {"area_um2": area}, "state": p, "arrangements": 2})
        calls["accept"].append([bool(accept(c)) if (accept and c.get("gate")) else None for c in out])
        return out

    def gate(stage, component=None, tb=None):
        c = (r.store.s["components"].get("A") or {"hard": ["FP-01"], "soft": 0})
        res = [{"id": x, "status": "FAIL", "rule": "stand-in", "measured": {}, "fix": "do it"} for x in c["hard"]]
        return res, {"gate": "FAIL" if c["hard"] else "PASS", "hard_failures": list(c["hard"]), "soft_warnings": ["FP-09"] * c["soft"]}

    def review(stage, rnd, scope, ws, summ, tb=None, log=None):
        v = verdicts[calls["review"]]
        calls["review"] += 1
        return {"verdict": v, "first_verdict": v, "issues": [] if v == "PASS" else [{"rule_id": "FP-03", "object": "A", "problem": "p", "measured": "m", "fix": "f", "severity": "major"}],
                "summary": ws}
    r._run_candidates, r.gate, r.review = run_cands, gate, review
    return r, calls


# 1. the best of the first round passes: one round, one review
r, c = make([[("a", 1, 0, 100.0), ("b", 0, 1, 300.0), ("c", 0, 0, 200.0)]], ["PASS"])
out = r.floorplan_candidates()
check("round 1: the candidate without failures and warnings is taken, whatever its area", out["rounds"][0]["taken"] == 3 and r.store.s["components"]["A"]["mark"] == "c", out["rounds"][0]["taken"])
check("it passes in one round with one review", out["passed"] and out["n_rounds"] == 1 and c["review"] == 1, (out["passed"], out["n_rounds"], c["review"]))
check("the record lists every candidate", len(out["rounds"][0]["candidates"]) == 3 and out["workers_per_round"] == 3)

# 2. equal by the rules: the smaller cost wins
r, c = make([[("a", 0, 0, 300.0), ("b", 0, 0, 120.0), ("c", 0, 0, 200.0)]], ["PASS"])
out = r.floorplan_candidates()
check("equal by the rules: the smallest cost is taken", out["rounds"][0]["taken"] == 2, out["rounds"][0]["taken"])

# 3. the best does not pass the review: the next round starts from it with the findings; an unchanged floorplan is not new, a
#    changed one that is no worse by the rules and at most 10 % costlier takes its place
r, c = make([[("a", 0, 0, 100.0), ("b", 0, 1, 90.0), ("c", 1, 0, 80.0)],
             [("a", 0, 0, 100.0), ("d", 0, 1, 50.0), ("e", 0, 0, 105.0)]], ["FAIL", "PASS"])
out = r.floorplan_candidates()
check("round 2 gets the findings of the review", c["feedback"][0] is None and c["feedback"][1] and c["feedback"][1][0]["rule_id"] == "FP-03", c["feedback"])
check("round 2: the changed floorplan that is no worse by the rules is taken (5 % costlier), not the unchanged one", out["rounds"][1]["taken"] == 3 and r.store.s["components"]["A"]["mark"] == "e", out["rounds"][1]["taken"])
check("passes in round 2 with two reviews", out["passed"] and out["n_rounds"] == 2 and c["review"] == 2)

# 4. a changed floorplan that is worse by the rules, or much costlier, is not taken; two rounds without a better one end the stage
r, c = make([[("a", 0, 0, 100.0), None, None],
             [("b", 0, 1, 50.0), ("c", 0, 0, 130.0), ("a", 0, 0, 100.0)],
             [("d", 1, 0, 10.0), ("a", 0, 0, 100.0), None],
             [("z", 0, 0, 1.0)] * 3], ["FAIL", "PASS", "PASS"])
out = r.floorplan_candidates()
check("nothing better in rounds 2 and 3: the first floorplan stays", r.store.s["components"]["A"]["mark"] == "a" and [x["taken"] for x in out["rounds"]] == [1, None, None], [x["taken"] for x in out["rounds"]])
check("the stage ends after two rounds without a better floorplan, not passed, reviewed once", not out["passed"] and out["n_rounds"] == 3 and c["review"] == 1 and c["rounds"] == [1, 2, 3], (out["n_rounds"], c["review"]))
check("a round without a new floorplan keeps the earlier review", out["rounds"][1]["review"].get("reused_from_round") == 1)

# 5. hard rules fail: the gate's failures go to the next round even when the reviewer names none of them
r, c = make([[("a", 1, 0, 100.0)] * 3, [("b", 0, 0, 100.0)] * 3], ["FAIL", "PASS"])
out = r.floorplan_candidates()
check("a failing hard rule is part of the next round's findings", any(f.get("rule_id") == "FP-01" and f.get("source") == "gate" for f in c["feedback"][1]), c["feedback"][1])
check("fewer hard failures always replace the floorplan in place", out["rounds"][1]["taken"] == 1 and out["passed"])

# 6. at most 1 + R rounds; an improvement round that removes no hard-rule failure is the last one
script6 = [[("a", 2, 0, 100.0)] * 3, [("b", 1, 0, 100.0)] * 3, [("c", 1, 0, 95.0)] * 3, [("d", 1, 0, 90.0)] * 3, [("e", 0, 0, 1.0)] * 3]
r, c = make(script6, ["FAIL"] * 5, floorplan_stop_no_gain=False)
out = r.floorplan_candidates()
check("three optimisation rounds at most (without the stop rule)", out["n_rounds"] == 4 and c["rounds"] == [1, 2, 3, 4] and not out["passed"] and out["ended_by"] == "rounds_used_up", (c["rounds"], out["ended_by"]))
r, c = make(script6, ["FAIL"] * 5)
out = r.floorplan_candidates()
check("round 2 removes a hard-rule failure, round 3 none: the stage ends after round 3", out["n_rounds"] == 3 and out["ended_by"] == "no_hard_rule_removed" and not out["passed"], (out["n_rounds"], out["ended_by"]))
check("the floorplan of that last round is in place, and it is not reviewed again", r.store.s["components"]["A"]["mark"] == "c" and c["review"] == 2
      and out["rounds"][2]["review"].get("reused_from_round") == 2, (r.store.s["components"]["A"]["mark"], c["review"]))
r, c = make([[("a", 1, 0, 100.0)] * 3, [("a", 1, 0, 100.0)] * 3, [("b", 0, 0, 100.0)] * 3], ["FAIL", "PASS"])
out = r.floorplan_candidates()
check("no worker of round 2 mends the hard rule: no round 3", out["n_rounds"] == 2 and c["rounds"] == [1, 2] and out["ended_by"] == "no_hard_rule_removed", c["rounds"])
r, c = make([[("a", 0, 0, 100.0)] * 3, [("a", 0, 0, 100.0)] * 3, [("b", 0, 0, 100.0)] * 3], ["FAIL", "PASS"])
out = r.floorplan_candidates()
check("the stop rule is about hard rules only: a floorplan the reviewer alone turns down goes on to round 3 and passes", out["passed"] and out["n_rounds"] == 3, (out["passed"], out["n_rounds"]))

# 6b. which worker's floorplan ends a round at once (the first that meets all hard rules and can be taken)
r, c = make([[("a", 1, 0, 100.0), ("b", 0, 1, 90.0), ("c", 0, 0, 80.0)],
             [("c", 0, 0, 80.0), ("d", 0, 0, 84.0), ("e", 0, 0, 120.0)]], ["FAIL", "PASS"])
out = r.floorplan_candidates()
check("round 1: every floorplan without a hard failure can end the round, one with a failure cannot", c["accept"][0] == [False, True, True], c["accept"][0])
check("improvement round: not the unchanged one, not the 50 % costlier one, the changed one within 10 % can", c["accept"][1] == [False, True, False], c["accept"][1])

# 6d. floorplans that fail quality rules (utilization FP-04, aspect FP-05, symmetry FP-08) are ranked by cost, 1.5 times per
#     failing rule, not by the number of failing rules; a rule that makes it no floorplan at all (overlap, ...) always loses
r, c = make([[("big", ["FP-04", "FP-05"], 0, 300.0), ("small", ["FP-04", "FP-05", "FP-08"], 0, 100.0), ("broken", ["FP-06"], 0, 10.0)]], ["FAIL"], optimise=0)
out = r.floorplan_candidates()
check("a third of the area outweighs one more failing quality rule; an overlap loses whatever its area", out["rounds"][0]["taken"] == 2, (out["rounds"][0]["taken"], [x.get("key") for x in c.get("keys", [])]))
r, c = make([[("a", ["FP-04", "FP-08"], 0, 100.0), ("b", ["FP-04"], 0, 110.0), ("c", ["FP-04"], 0, 400.0)]], ["FAIL"], optimise=0)
out = r.floorplan_candidates()
check("at about the same cost the floorplan with fewer failing rules is taken", out["rounds"][0]["taken"] == 2, out["rounds"][0]["taken"])
r, c = make([[("a", ["FP-04"], 0, 50.0), ("b", 0, 3, 500.0), ("c", ["FP-04"], 0, 40.0)]], ["PASS"])
out = r.floorplan_candidates()
check("a floorplan without a hard failure is taken before any that fails one, whatever its cost and warnings", out["rounds"][0]["taken"] == 2 and out["passed"], out["rounds"][0]["taken"])

# 6c. the round runner itself, with stand-in worker processes (tests/fake_candidate.py: sleeps, then writes its result)
import time
fake = [sys.executable, os.path.join(os.path.dirname(os.path.abspath(__file__)), "fake_candidate.py")]
def real(plan, **cfg):
    td = tempfile.mkdtemp()
    r = Run("cm_n_1to1", run_dir=td, cfg={"floorplan_candidates": 3, "floorplan_straggler_min_s": 1.0, "fake_plan": plan, **cfg})
    r.set_stage("floorplan")
    r.candidate_cmd = fake
    start = r.store.snapshot("start")
    t0 = time.time()
    out = r._run_candidates(1, start, None, False, lambda c: not c["gate"]["hard_failures"])
    return r, out, time.time() - t0
r, out, dt = real({"1": [1.0, 1], "2": [2.0, 0], "3": [40.0, 0]})
check("the first floorplan that meets the hard rules ends the round: workers 1 and 2 have a result, worker 3 is stopped",
      bool(out[0].get("gate")) and bool(out[1].get("gate")) and not out[2].get("gate") and "worker 2" in (out[2].get("stopped_early") or "") and dt < 8, (dt, out[2]))
check("the tokens and tool calls of the stopped worker count in the run (from its logs)",
      out[2]["tokens"]["worker"]["prompt"] == 1000 and out[2]["tool_counts"] == {"worker:arrange": 1} and r.log.tokens["worker"]["prompt"] == 3000, (out[2].get("tokens"), r.log.tokens))
r, out, dt = real({"1": [1.0, 1], "2": [2.0, 1], "3": [40.0, 0]})
check("nobody passes: the last worker gets 1.3 times the time of the others (here at least 1 s), then it is stopped",
      not out[2].get("gate") and "other 2 workers" in (out[2].get("stopped_early") or "") and 2.5 < dt < 9, (dt, out[2].get("stopped_early")))
r, out, dt = real({"1": [1.0, 1], "2": [1.5, 1], "3": [2.0, 1]})
check("a worker that is done within that time is not stopped", all(c.get("gate") for c in out) and dt < 8, dt)
r, out, dt = real({"1": [0.5, 1], "2": [1.0, 1], "3": [4.0, 0]}, floorplan_straggler=0)
check("floorplan_straggler = 0: the round waits for every worker", all(c.get("gate") for c in out) and dt > 3.5, dt)

# 7. no candidate gave a result: the caller falls back to the loop with one worker
r, c = make([[None, None, None]], [])
check("no result in round 1 -> None", r.floorplan_candidates() is None)

# 8. the workers of a round are told different ways of working
d = [PR.floorplan_direction(k, 3, False) for k in (1, 2, 3)]
o = [PR.floorplan_direction(k, 3, True) for k in (1, 2, 3)]
check("three different directions per round, other ones for improving", len(set(d)) == 3 and len(set(o)) == 3 and not set(d) & set(o) and PR.floorplan_direction(1, 1, False) == "")

print(f"\n{len(fails)} failure(s)")
sys.exit(1 if fails else 0)
