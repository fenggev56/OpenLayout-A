#!/usr/bin/env python3
"""A stage loop ends when a round changes nothing, and does not review the same layout twice (workflow.Run.loop, cfg
"stop_unchanged"). No model and no layout tool: the worker's episode, the rule gate and the reviewer are stand-ins.

  $OLA_PY tests/loop_unchanged_test.py
"""
import os, sys, tempfile
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from ola import workflow as WF
from ola.state import layout_signature, failing_signature

fails = []


def check(name, cond, got=None):
    print(("ok   " if cond else "FAIL ") + name + ("" if cond else f"   got: {got}"))
    if not cond:
        fails.append(name)


def make(script, verdicts, **cfg):
    """script: per round (layout mark, value measured by the failing hard rule or None = no hard rule fails)."""
    r = WF.Run("cm_n_1to1", run_dir=tempfile.mkdtemp(), cfg={"max_rounds": 5, "stall_rounds": 2, **cfg})
    r.set_stage("routing")
    calls = {"review": 0, "episodes": 0}

    def episode(llm, log, tb, role, stage, tag, system, user, tools, final, max_steps=0, **kw):
        k = min(calls["episodes"], len(script) - 1)
        calls["episodes"] += 1
        r.store.s["pins"] = [{"net": script[k][0], "layer": "met3", "rect": [0, 0, 1, 1]}]       # the layout this round leaves
        r.store.s["history"].append({"t": calls["episodes"], "action": "something"})                # never part of the signature
        return {"final": None, "steps": 3, "ended": "step_budget"}, []

    def gate(stage, component=None, tb=None):
        mark = r.store.s["pins"][0]["net"] if r.store.s.get("pins") else None
        val = next((v for m, v in script if m == mark), None)
        res = [] if val is None else [{"id": "RT-05", "status": "FAIL", "rule": "stand-in", "measured": {"diff_pct": val}}]
        return res, {"gate": "FAIL" if res else "PASS", "hard_failures": [x["id"] for x in res], "soft_warnings": []}

    def review(stage, rnd, scope, ws, summ, tb=None, log=None):
        v = verdicts[min(calls["review"], len(verdicts) - 1)]
        calls["review"] += 1
        return {"verdict": v, "first_verdict": v, "issues": [], "summary": f"review {calls['review']}"}
    WF.run_episode = episode
    r.gate, r.review = gate, review
    r.tb.restore_best_routing = lambda: None
    r.tb.restore_best_checked = lambda n: None
    return r, calls


task = lambda fb, rnd: "task"
r, c = make([("A", 1.0), ("A", 1.0), ("B", 0.5)], ["FAIL"])
out = r.loop("routing", task)
check("the worker's changes were put back (same layout as round 1): the stage ends after round 2", out["n_rounds"] == 2 and out["ended_by"] == "nothing_changed", (out["n_rounds"], out["ended_by"]))
check("that layout is not reviewed a second time", c["review"] == 1 and out["rounds"][1]["review"].get("reused_from_round") == 1 and out["rounds"][1].get("reviewed") is False, c["review"])
check("the record says what did not change", out["rounds"][1].get("nothing_changed") == "layout")

r, c = make([("A", 1.0), ("B", 1.0), ("C", 0.5)], ["FAIL"])
out = r.loop("routing", task)
check("another layout, but the same hard rule fails with the same value: the stage ends after round 2, one review", out["n_rounds"] == 2 and c["review"] == 1
      and out["rounds"][1].get("nothing_changed") == "failing rules and their values", (out["n_rounds"], c["review"]))

r, c = make([("A", 1.0), ("B", 2.0), ("C", 3.0), ("D", 0.1)], ["FAIL"])
out = r.loop("routing", task)
check("the measured value changes every round: every round is reviewed, and the stall rule ends the stage as before", out["n_rounds"] == 3 and c["review"] == 3 and out["ended_by"] == "stalled", (out["n_rounds"], c["review"], out["ended_by"]))

r, c = make([("A", 1.0), ("B", 0.5), ("A", 1.0)], ["FAIL"])
out = r.loop("routing", task)
check("round 3 brings back the layout of round 1: it ends there, the review of round 1 stands", out["n_rounds"] == 3 and c["review"] == 2 and out["rounds"][2]["review"].get("reused_from_round") == 1, (out["n_rounds"], c["review"]))

r, c = make([("A", None), ("B", None)], ["FAIL", "PASS"])
out = r.loop("routing", task)
check("no hard rule fails and the layout changed after the review: it is reviewed again and can pass", out["passed"] and out["n_rounds"] == 2 and c["review"] == 2 and out["ended_by"] == "passed", (out["passed"], c["review"]))

r, c = make([("A", None), ("A", None)], ["FAIL", "PASS"])
out = r.loop("routing", task)
check("no hard rule fails, the reviewer turned the layout down and the worker left it as it was: the stage ends, not passed", not out["passed"] and out["n_rounds"] == 2 and c["review"] == 1, (out["passed"], c["review"]))

r, c = make([("A", 1.0), ("A", 1.0), ("A", 1.0), ("A", 1.0)], ["FAIL"], stop_unchanged=False)
out = r.loop("routing", task)
check("stop_unchanged off: the rounds and reviews of before", out["n_rounds"] == 3 and c["review"] == 3, (out["n_rounds"], c["review"]))

# the signatures
s1 = {"components": {"A": {"rows": [["M1"]], "box": {"x": 0, "y": 0, "w": 1, "h": 1}}}, "wires": [{"id": "R1.0", "route": "R1", "net": "X", "layer": "met2", "rect": [0, 0, 1, 1], "kind": "wire"},
                                                                                             {"id": "R2.0", "route": "R2", "net": "Y", "layer": "met3", "rect": [2, 0, 3, 1], "kind": "wire"}],
      "vias": [], "pins": [], "history": [1], "next_id": 3}
s2 = {**s1, "wires": [{**s1["wires"][1], "id": "R9.0", "route": "R9"}, {**s1["wires"][0], "id": "R8.0", "route": "R8"}], "history": [1, 2, 3], "next_id": 10}
s3 = {**s1, "wires": [{**s1["wires"][0], "rect": [0, 0, 1.5, 1]}, s1["wires"][1]]}
check("the same wires routed again (other ids, other order, longer history) are the same layout", layout_signature(s1) == layout_signature(s2))
check("a wire 0.5 um longer is another layout", layout_signature(s1) != layout_signature(s3))
s4 = {**s1, "components": {"A": s1["components"]["A"], "B": {"rows": [["M2"]]}}}
check("one component's signature does not move when another component changes", layout_signature(s1, "A") == layout_signature(s4, "A") and layout_signature(s1) != layout_signature(s4))
f = lambda v, st="FAIL": [{"id": "RT-05", "status": st, "measured": {"diff_pct": v}}, {"id": "RT-08", "status": "WARN", "measured": 3}]
check("failing rules: equal with equal values, different with another value, warnings do not count", failing_signature(f(1.0)) == failing_signature(f(1.0)) != failing_signature(f(1.1))
      and failing_signature(f(1.0, "WARN")) == failing_signature([]))

print(f"\n{len(fails)} failure(s)")
sys.exit(1 if fails else 0)
