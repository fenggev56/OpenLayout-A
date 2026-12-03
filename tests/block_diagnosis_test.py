#!/usr/bin/env python3
"""The debugger agent on one block of a hierarchical design (ola/diagnose.py): the plumbing, with a scripted stand-in for the
model. Needs a finished PLL run with a block that costs more than RT-19 allows (default: the vco of
runs/pll_williams2004/20261128_192005).

  python tests/block_diagnosis_test.py [<run dir> <block>]"""
import json, os, shutil, sys

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
from ola import config as C
from ola import debug as DBG
from ola import diagnose as DG
from ola.design import Design

run = sys.argv[1] if len(sys.argv) > 1 else os.path.join(C.RUNS_DIR, "pll_williams2004", "20261128_192005")
block = sys.argv[2] if len(sys.argv) > 2 else "vco"
bdir = os.path.join(run, "blocks", block)
fails = []


def check(ok, msg, info=""):
    print(("ok   " if ok else "FAIL ") + msg, info, flush=True)
    if not ok:
        fails.append(msg)


if not os.path.exists(os.path.join(bdir, "measure_0", "measure.json")):
    print(f"skipped: no measurement of block {block} in {run}")
    sys.exit(0)
spec = json.load(open(os.path.join(run, "blocks.json")))[block] if os.path.exists(os.path.join(run, "blocks.json")) else {}
dj = json.load(open(os.path.join(bdir, "design.json")))
d = Design(dj["name"], os.path.join(bdir, "design.json"))
state = json.load(open(os.path.join(bdir, "layout_state.json")))
meas = json.load(open(os.path.join(bdir, "measure_0", "measure.json")))
t0 = DBG.block_ticket(block, d, meas)
check(t0 is not None, "the rules write a ticket for this block", t0 and (t0["owner"], [c["cause"] for c in t0["causes"]]))
net = next(n["net"] for n in meas["nets"] if n["net"] in d.nets)


class Stub:
    """Answers like a model that measures one net and then submits."""
    thinking, deadline = False, None

    def __init__(self, script):
        self.script, self.n = script, 0

    def chat(self, messages, tools=None, tool_choice="auto"):
        calls = self.script[min(self.n, len(self.script) - 1)]
        self.n += 1
        return ({"content": "", "reasoning": "", "finish_reason": "tool_calls",
                 "tool_calls": [{"id": f"c{self.n}_{i}", "type": "function", "function": {"name": nm, "arguments": json.dumps(ar)}} for i, (nm, ar) in enumerate(calls)]},
                {"prompt_tokens": 10, "completion_tokens": 5}, 0.01)


diag = {"summary": f"The loop net {net} carries too much wire.", "owner_stage": "routing",
        "causes": [{"cause": "wire_capacitance_on_a_loop_net", "metrics": ["output frequency"], "evidence": "wire 12.3 fF against 4.1 fF of devices (get_parasitics)", "nets": [net]}],
        "instructions": [f"clear_routes('{net}') and route it first, on the track nearest to its pins"], "expected_gain": "about half of the loss"}
wd = os.path.join(C.RUNS_DIR, "_scripted", "block_diagnosis_test")
shutil.rmtree(wd, ignore_errors=True)
# 1: a diagnosis without a measurement is sent back; after a measurement it is taken
s1 = Stub([[("submit_diagnosis", diag)], [("get_parasitics", {"net": net})], [("submit_diagnosis", diag)]])
t1 = DG.block_diagnosis(s1, d, state, meas, t0, os.path.join(wd, "a"), block, "b1")
check(t1.get("by", "").startswith("debugger agent") and t1["agent"]["submitted"] and t1["agent"]["rejections"] == 1, "a diagnosis is taken only after the agent measured",
      t1.get("agent"))
check(t1["owner"]["stage"] == "routing" and t1["instruction"] == diag["instructions"] and t1["instruction_by_rule"] == t0["instruction"],
      "the ticket carries the agent's owner stage and instructions; the rule's stay beside them")
check(t1["causes"][0]["cause"] == "wire_capacitance_on_a_loop_net" and "evidence" in t1 and "Debugger ticket" in DBG.text(t1), "the ticket still reads as a block ticket")
check(os.path.exists(os.path.join(wd, "a", "episodes")) and len(os.listdir(os.path.join(wd, "a", "episodes"))) == 1, "the episode is saved in the block's folder")
# 2: a net that does not exist is refused; an agent that never submits leaves the rule's ticket
bad = {**diag, "causes": [{**diag["causes"][0], "nets": ["NO_SUCH_NET"]}]}
s2 = Stub([[("get_parasitics", {"net": net})], [("submit_diagnosis", bad)], [("submit_diagnosis", bad)], [("submit_diagnosis", diag)]])
t2 = DG.block_diagnosis(s2, d, state, meas, t0, os.path.join(wd, "b"), block, "b1")
check(t2["agent"]["rejections"] == 2 and t2["agent"]["submitted"], "unknown nets are sent back", t2["agent"])
s3 = Stub([[("get_net_info", {"net": net})]])
t3 = DG.block_diagnosis(s3, d, state, meas, t0, os.path.join(wd, "c"), block, "b1", max_steps=6)
check(t3["instruction"] == t0["instruction"] and t3["agent"]["submitted"] is False and "by" not in t3, "without a diagnosis the rule's ticket is used", t3["agent"])
msgs = json.load(open(os.path.join(wd, "c", "episodes", sorted(os.listdir(os.path.join(wd, "c", "episodes")))[0])))["messages"]
check(any(m["role"] == "user" and "model calls" in str(m.get("content")) and "are left" in str(m.get("content")) for m in msgs[2:]), "the agent is told how many calls are left")

print(f"{len(fails)} failure(s)")
sys.exit(1 if fails else 0)
