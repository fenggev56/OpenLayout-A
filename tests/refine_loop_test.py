#!/usr/bin/env python3
"""The refinement loop without a model: a scripted "worker" stands in for the LLM.

  1. a round in which nothing is changed is not kept (the cost did not fall);
  2. a round that breaks a hard rule (a net cleared) is put back: the layout is as before;
  3. a round that lowers the cost (two matched nets made equal in length, or a shorter wire) is kept;
  4. budgets: 0 rounds = no refinement; the record says what happened in every round.

  python tests/refine_loop_test.py
"""
import json, os, shutil, sys
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from ola import config as C, scripted as SF, refine as RF
from ola.workflow import Run

fails = []


def check(what, cond, info=""):
    print(("ok   " if cond else "FAIL ") + what, str(info)[:300], flush=True)
    if not cond:
        fails.append(what)


class Script:
    """Stands in for the LLM: plays a list of tool calls, then finish_stage."""
    deadline = None

    def __init__(self, calls):
        self.calls, self.i = list(calls) + [("finish_stage", {"summary": "done"})], 0

    def chat(self, messages, tools=None, tool_choice="auto"):
        name, args = self.calls[min(self.i, len(self.calls) - 1)]
        self.i += 1
        return ({"content": "", "reasoning": "", "finish_reason": "tool_calls",
                 "tool_calls": [{"id": f"c{self.i}", "type": "function", "function": {"name": name, "arguments": json.dumps(args)}}]},
                {"prompt_tokens": 0, "completion_tokens": 0}, 0.0)


name = "dp_n_abba"
out = os.path.join(C.RUNS_DIR, "_scripted", "refine_test")
shutil.rmtree(out, ignore_errors=True)
_, tb = SF.run(name, os.path.join(out, "built"), verbose=False)
r = Run(name, os.path.join(out, "run"), {"refine": RF.parse_budget("routing=1"), "refine_steps": 6})
r.store, r.eng, r.tb = tb.store, tb.eng, tb
tb.log = r.log
r.set_stage("routing")
check("budget parsing", RF.parse_budget("2")["placement"] == 2 and RF.parse_budget("floorplan=3") == {"floorplan": 3} and RF.parse_budget("") == {})
n_wires = len(tb.s["wires"])

r.worker = Script([])                                              # 1. nothing changed
o = r.refine("routing")
check("a round without a change is not kept", len(o["rounds"]) == 1 and not o["rounds"][0]["kept"] and len(tb.s["wires"]) == n_wires,
      {k: o["rounds"][0][k] for k in ("cost_before", "cost_after", "kept")})

net = next(n for n, v in tb.eng.connectivity().items() if v["connected"] and any(w["net"] == n for w in tb.s["wires"]))
r.worker = Script([("clear_routes", {"net": net})])                # 2. a hard rule broken
o = r.refine("routing")
check("a round that breaks a hard rule is put back", not o["rounds"][0]["kept"] and o["rounds"][0]["hard_failures_after"] and
      len(tb.s["wires"]) == n_wires and tb.eng.connectivity(net)["connected"], o["rounds"][0]["hard_failures_after"])

c0 = RF.cost(tb, "routing")                                       # 3. a real gain: drop the longest pin stub or equalise a pair, whichever exists
pairs = [p for p in __import__("ola.metrics", fromlist=["routing"]).routing(tb.eng).get("matched_net_pairs", []) if (p.get("diff_pct") or 0) > 0.5]
if pairs:
    r.worker = Script([("match_length", {"net_a": pairs[0]["nets"][0], "net_b": pairs[0]["nets"][1]})])
    o = r.refine("routing")
    check("a round that equalises a matched pair is kept", o["rounds"][0]["kept"], {k: o["rounds"][0][k] for k in ("cost_before", "cost_after", "parts_after")})
else:
    print("     (no unequal matched pair in this layout: the kept-round case is covered by the floorplan test below)")

r.cfg["refine"]["routing"] = 0                                     # 4. no budget
o = r.refine("routing")
check("budget 0: no refinement", o["budget"] == 0 and not o["rounds"])

# ---- floorplan: an unmatched capacitor drawn with dummies; the scripted worker removes them -> smaller outline -> kept
from ola import design as D, state as S, engine as E, tools as TL
r2 = Run("opamp_miller", os.path.join(out, "run2"), {"refine": {"floorplan": 2}, "refine_steps": 8})
tb2 = r2.tb
tb2.stage = "floorplan"
d = r2.design
key = lambda n: (d.units[n]["type"], d.units[n]["body"])
groups = {}
for n in d.units:
    groups.setdefault(key(n), []).append(n)
comps = []
for i, (k, devs) in enumerate(groups.items()):
    res = tb2.call("worker", "create_component", {"name": f"G{i}", "devices": devs})
    if not res.get("ok"):
        for j, dv in enumerate(devs):
            tb2.call("worker", "create_component", {"name": f"G{i}_{j}", "devices": [dv]})
tb2.call("worker", "setup_components", {})
names = list(tb2.s["components"])
tb2.call("worker", "arrange", {"rows": [[n] for n in names]})
cap = next(n for n, c in tb2.s["components"].items() if d.units[c["devices"][0]]["type"] == "cap")
a0 = RF.cost(tb2, "floorplan")["raw"]["area_um2"]
r2.worker = Script([("make_array", {"component": cap, "n_rows": 2, "dummies": False}), ("arrange", {"rows": [[n] for n in names]})])
o = r2.refine("floorplan")
a1 = RF.cost(tb2, "floorplan")["raw"]["area_um2"]
check("a round that removes the dummies of an unmatched capacitor is kept", o["rounds"] and o["rounds"][0]["kept"] and a1 < a0,
      f"area {a0} -> {a1}; cost {o['rounds'][0]['cost_before']} -> {o['rounds'][0]['cost_after']}" if o["rounds"] else o)
check("the record has start, rounds and end", "start" in o and "end" in o and o["kept_rounds"] >= 1, {k: o.get(k) for k in ("start", "end", "kept_rounds")})
print(f"{len(fails)} failure(s)")
sys.exit(1 if fails else 0)
