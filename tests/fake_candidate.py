#!/usr/bin/env python3
"""A stand-in for one floorplan worker process (ola.fpcand), for tests/floorplan_candidates_test.py: it writes one model call
and one tool call to its logs, sleeps, and writes a result. cfg["fake_plan"][k] = [seconds, number of hard rules failing]."""
import json, os, sys, time
spec = json.load(open(sys.argv[1]))
d, k = spec["dir"], spec["k"]
secs, hard = spec["cfg"]["fake_plan"][str(k)]
use = {"prompt_tokens": 1000, "completion_tokens": 10, "cached_tokens": 900}
open(os.path.join(d, "llm_calls.jsonl"), "w").write(json.dumps({"t": 0.1, "role": "worker", "stage": "floorplan", "usage": use, "seconds": 0.5}) + "\n")
open(os.path.join(d, "tool_calls.jsonl"), "w").write(json.dumps({"t": 0.2, "role": "worker", "stage": "floorplan", "tool": "arrange", "args": {}, "result": {}, "seconds": 0.0}) + "\n")
time.sleep(secs)
st = os.path.join(d, "state.json")
json.dump(json.load(open(spec["cfg"]["start_state"])), open(st, "w"))
json.dump({"round": spec["round"], "k": k, "steps": 1, "ended": "finish_stage", "seconds": secs, "incomplete": 0, "state": st,
           "gate": {"gate": "FAIL" if hard else "PASS", "hard_failures": ["FP-01"] * hard, "soft_warnings": []},
           "cost_raw": {"area_um2": 100.0, "wire_estimate_um": 10.0}, "metrics": {},
           "tokens": {"worker": {"prompt": 1000, "completion": 10, "calls": 1, "seconds": 0.5, "cached_tokens": 900}},
           "tool_counts": {"worker:arrange": 1}, "llm": {"calls": 1, "input": 1000, "cached": 900, "output": 10, "reasoning": 0}},
          open(os.path.join(d, "result.json"), "w"))
