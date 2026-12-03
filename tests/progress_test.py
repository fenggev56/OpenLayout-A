#!/usr/bin/env python3
"""The lines a run prints while it runs (ola/progress.py, called from RunLog.event).

  python tests/progress_test.py

 1  label(): design, block of a hierarchical design, debugger round; a floorplan candidate prints nothing
 2  the events of recorded runs (a cell, a hierarchical design) give stage, round and block lines
 3  RunLog prints an event when it is logged; a parallel agent's line names its component; no line contains the words
    the status scripts search a log for ("run dir", "done:")
 4  after a silence the run says where it still is, and stops saying so when it has finished
 5  OLA_PROGRESS=0: no lines
"""
import glob, io, json, os, shutil, subprocess, sys, time
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
os.environ["OLA_PROGRESS_HEARTBEAT"] = "2"
os.environ.pop("OLA_PROGRESS", None)
from ola import config as C, progress as P, runlog as RL

fails = []


def check(name, ok, info=""):
    print(("PASS" if ok else "FAIL"), name, info)
    if not ok:
        fails.append(name)


# 1
R = C.RUNS_DIR
check("1 a cell run", P.label(os.path.join(R, "ldo_x", "20260101_000000")) == "ldo_x")
check("1 a block run", P.label(os.path.join(R, "pll_y", "20260101_000000", "blocks", "CP", "agent_1")) == "pll_y / block CP", P.label(os.path.join(R, "pll_y", "20260101_000000", "blocks", "CP", "agent_1")))
check("1 a debugger round", P.label(os.path.join(R, "ldo_x", "20260101_000000", "target_round_2")) == "ldo_x / debugger round 2 (target)")
check("1 a floorplan candidate is silent", P.label(os.path.join(R, "ldo_x", "20260101_000000", "floorplan_candidates", "r1_c2")) is None)

# 2 recorded runs, when there are any
def replay(run):
    out = []
    for l in open(os.path.join(run, "events.jsonl")):
        t = P.line(json.loads(l))
        if t:
            out.append(t)
    return out


cells = [r for r in sorted(glob.glob(os.path.join(R, "ldo_*", "2*")) + glob.glob(os.path.join(R, "comp_*", "2*"))) if os.path.exists(os.path.join(r, "run_record.json")) and os.path.exists(os.path.join(r, "events.jsonl"))]
tops = [r for r in sorted(glob.glob(os.path.join(R, "pll_*", "2*"))) if os.path.exists(os.path.join(r, "blocks.json")) and os.path.exists(os.path.join(r, "run_record.json"))]
if cells:
    ls = replay(cells[-1])
    check("2 a cell run: stages and rounds", any(x.startswith("stage floorplan") for x in ls) and any("rule gate" in x for x in ls), f"{len(ls)} lines from {os.path.relpath(cells[-1], R)}")
    n_ev = sum(1 for _ in open(os.path.join(cells[-1], "events.jsonl")))
    check("2 a small share of the events is printed", len(ls) < 0.2 * n_ev, f"{len(ls)} of {n_ev}")
if tops:
    ls = replay(tops[-1])
    check("2 a hierarchical run: blocks and top stages", any(x.startswith("block ") and "finished" in x for x in ls) and any(x.startswith("stage top_") for x in ls), f"{len(ls)} lines from {os.path.relpath(tops[-1], R)}")

# 3 .. 4
wd = os.path.join(R, "_scripted", "progress_test")
shutil.rmtree(wd, ignore_errors=True)
old, sys.stdout = sys.stdout, io.StringIO()
try:
    lg = RL.RunLog(wd)
    lg.event("progress", text="run starts: 12 devices")
    lg.event("stage", stage="placement", component="DP1")
    lg.event("llm", role="worker", stage="placement")
    lg.event("tool", role="worker", stage="placement", tool="make_array", ok=True, seconds=0.1)
    ch = lg.child("DP1")
    ch.event("round", stage="placement", round=1, passed=True, gate="PASS", verdict="PASS")
    lg.event("tool_exception", error="boom")
    first = sys.stdout.getvalue()
    time.sleep(3.6)
    beat = sys.stdout.getvalue()[len(first):]
    lg.event("run_done", text="DRC and LVS clean, 5 s")
    mark = len(sys.stdout.getvalue())
    time.sleep(3.2)
    after = sys.stdout.getvalue()[mark:]
finally:
    txt, sys.stdout = sys.stdout.getvalue(), old
print(txt, end="")
lines = first.strip().splitlines()
check("3 one line per main event, none for model and tool calls", len(lines) == 4, str(len(lines)))
check("3 the line names the run and the stage", "progress_test | placement: component DP1 starts" in first)
check("3 a parallel agent's line names its component", "placement [DP1] round 1: rule gate PASS, reviewer PASS -> passed" in first)
check("3 a problem is said, and that the run goes on", "problem, the run goes on (tool_exception): boom" in first)
check("3 no words the status scripts search for", "run dir" not in txt and "done:" not in txt)
check("4 a line after a silence: where the run is", "still in placement (after round 1): last step make_array" in beat and "1 model calls, 1 tool calls" in beat, beat.strip()[-110:])
check("4 none after the run has finished", "still in" not in after and "run finished: DRC and LVS clean" in txt)
check("3 the events file is as before", sum(1 for _ in open(os.path.join(wd, "events.jsonl"))) == 7)

# 5
r = subprocess.run([sys.executable, "-c", "import sys; sys.path.insert(0, %r)\nfrom ola import runlog as RL\nl = RL.RunLog(%r)\nl.event('stage', stage='routing')\nl.event('run_done')" % (ROOT, wd + "_off")],
                   capture_output=True, text=True, env={**os.environ, "OLA_PROGRESS": "0"})
check("5 OLA_PROGRESS=0 prints nothing", r.returncode == 0 and r.stdout.strip() == "", (r.stdout + r.stderr)[-200:])
shutil.rmtree(wd, ignore_errors=True), shutil.rmtree(wd + "_off", ignore_errors=True)
print("\n%d failure(s)" % len(fails), fails if fails else "")
sys.exit(1 if fails else 0)
