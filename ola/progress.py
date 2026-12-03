"""What a run is doing, printed while it runs.

Every run already records its steps as events (ola/runlog.py -> <run>/events.jsonl). This module turns the main ones into one
line each on standard output, so that somebody watching a terminal or a log file sees which stage a run is in, what each
review round decided and what the checks found, without opening the run folder:

  [14:02:11 +00:03:20] ldo_kim2023_dv_1 | stage floorplan
  [14:06:02 +00:07:11] ldo_kim2023_dv_1 | placement: component DP1 starts
  [14:05:40 +00:06:49] ldo_kim2023_dv_1 | floorplan round 1: rule gate PASS, reviewer PASS -> passed
  [14:21:07 +00:22:16] pll_shi2007 / block CP_BI | routing round 2: rule gate FAIL, reviewer FAIL -> not passed
  [14:26:07 +00:27:16] pll_shi2007 | still in top_routing (after round 1): last step route_top 4 min ago; 212 model calls, 96 tool calls

It works for every flow and circuit type, because it reads the events and nothing else: cells (workflow.Run), blocks of a
hierarchical design (their lines carry the block's name), the top level (pllflow.PllRun) and debugger rounds. A flow can also
say something in its own words: log.event("progress", text="...").

  OLA_PROGRESS=0              no lines at all
  OLA_PROGRESS_HEARTBEAT=300  seconds without a line after which "still in ..." is printed (0 = never)
  OLA_PROGRESS_DETAIL=1       also one line per agent episode (worker / reviewer finished, how many steps)

Nothing here can stop a run: the caller (RunLog.event) ignores every error of this module.
"""
import os, sys, threading, time

ON = os.environ.get("OLA_PROGRESS", "1") != "0"
HEARTBEAT = float(os.environ.get("OLA_PROGRESS_HEARTBEAT", "300") or 0)
DETAIL = os.environ.get("OLA_PROGRESS_DETAIL", "0") == "1"
_out = threading.Lock()
ENGINE_STEPS = {"null_offset": "the offset of the matched pair is measured and trimmed", "equalise": "the first decision after start-up is equalised",
                "mirror_routes": "wires that couple unequally are drawn again as mirror images", "keep_axis": "the matched pair is put back on the symmetry axis",
                "keep_sides": "the two halves are put back on their sides of the axis"}


def label(run_dir):
    """The name a run's lines carry, from where its folder is: <design>, <design> / block <k>, ... debugger round n.
    None for a floorplan candidate (a process of its own whose output goes to a file of the run)."""
    try:
        from . import config as C
        rel = os.path.relpath(os.path.abspath(run_dir), C.RUNS_DIR)
    except Exception:
        rel = os.path.basename(run_dir)
    parts = [p for p in rel.split(os.sep) if p and p != "."]
    if not parts or parts[0] == "..":
        return os.path.basename(os.path.abspath(run_dir))
    if "floorplan_candidates" in parts:
        return None
    if parts[0] == "_scripted":
        return parts[1] if len(parts) > 1 else "scripted"
    out, i = [parts[0]], 2
    while i < len(parts):
        p = parts[i]
        if p == "blocks" and i + 1 < len(parts):
            out.append("block " + parts[i + 1])
            i += 2
            if i < len(parts) and not parts[i].startswith("agent_"):
                out.append(parts[i].replace("_", " "))
            i += 1
            continue
        if "_round_" in p:
            kind, n = p.split("_round_", 1)
            out.append(f"debugger round {n} ({kind})")
        i += 1
    return " / ".join(out)


def _hms(s):
    s = int(max(0, s))
    return f"{s // 3600:02d}:{s % 3600 // 60:02d}:{s % 60:02d}"


def _ago(s):
    s = int(max(0, s))
    return f"{s} s" if s < 90 else f"{s // 60} min"


def _short(v, n=160):
    s = str(v)
    return s if len(s) <= n else s[:n - 3] + "..."


def line(rec, scope=None):
    """The text of one event, or None when the event is not a step somebody watching needs to see."""
    k = rec.get("event")
    g = rec.get
    sc = g("scope") or scope
    at = f" [{sc}]" if sc else ""
    if k == "progress":
        return str(g("text", ""))
    if k == "stage":
        return f"{g('stage')}: component {g('component')} starts" if g("component") else f"stage {g('stage')}"
    if k == "currents_measured":
        return "currents measured on the schematic at full load" + (f" ({_short(g('condition'), 80)})" if g("condition") else "") + (f": {_short(g('error'), 120)}" if g("error") else "")
    if k == "floorplan_candidates":
        keys = g("keys") or {}
        return f"floorplan round {g('round')}: {len(keys)} worker(s) made a floorplan at the same time" + (f", candidate {g('taken')} goes to the review" if g("taken") is not None else ", none could be taken")
    if k == "round":
        return (f"{g('stage')}{at} round {g('round')}: rule gate {g('gate')}, reviewer {g('verdict')} -> " + ("passed" if g("passed") else "not passed"))
    if k == "stalled":
        return f"{g('stage')}{at}: stopped after {g('rounds_done')} round(s), round {g('best_round')} is kept" + (f" ({_short(g('why'), 90)})" if g("why") else "")
    if k == "limit_reached":
        rem = g("remaining") or []
        return f"{g('stage')}{at}: no more rounds; rules still not met: {', '.join(map(str, rem[:12]))}" + (" ..." if len(rem) > 12 else "") if rem else f"{g('stage')}{at}: no more rounds"
    if k == "time_budget":
        return f"{g('stage')}{at}: the time budget of the run is used up after {g('rounds_done')} round(s)"
    if k == "rollback":
        return f"{g('stage')}{at}: back to the layout of round {g('to_round')}"
    if k == "complete_routing":
        bits = [f"{n_} {len(g(key) or [])}" for key, n_ in (("closed", "nets closed"), ("pins_labelled", "pins labelled"), ("pin_columns", "pin columns"), ("failed", "left open")) if g(key)]
        return "the engine finished what the agents left in the routing: " + (", ".join(bits) if bits else "nothing to do")
    if k in ("null_offset", "equalise", "mirror_routes", "keep_axis", "keep_sides"):
        if g("skipped"):
            return None
        return "engine step before sign-off: " + ENGINE_STEPS[k]
    if k == "episode_end" and DETAIL:
        return f"{g('stage')}{at}: {g('role')} finished ({g('ended')}, {g('steps')} steps)"
    if k == "synthesized_block":
        sz = g("size_um") or ["?", "?"]
        return f"block {g('block')} synthesized from template {g('template')}: {g('cells')} standard cells, {sz[0]} x {sz[1]} um"
    if k == "block_done":
        return f"block {g('block')} is finished ({_short(g('built_by'), 70)}, {_ago(g('seconds') or 0)})"
    if k == "block_reopened":
        return f"block {g('block')} goes back to its {g('stage')} stage with a ticket from the debugger ({_short(', '.join(map(str, g('causes') or [])), 100)})"
    if k == "block_diagnosis":
        return f"block {g('block')}: diagnosis by {g('by')}" + (f" ({_short(g('error'), 100)})" if g("error") else "")
    if k == "block_reshape":
        return f"block {g('block')} is given another shape for the top floorplan"
    if k == "stage_done":
        return f"{g('stage')} finished" + (f" ({_ago(g('seconds'))})" if g("seconds") is not None else "")
    if k == "run_done":
        return "run finished" + (f": {_short(g('text'), 300)}" if g("text") else "")
    if k and (k.endswith("_error") or k in ("engine_fault", "tool_exception")):
        return f"problem, the run goes on ({k}): {_short(g('error') or g('why') or '', 200)}"
    return None


class Progress:
    """The printer of one run (RunLog holds it; the logs of agents working in parallel inside that run share it)."""

    def __init__(self, run_dir):
        self.label = label(run_dir)
        self.on = ON and self.label is not None
        self.t0 = self.last_line = self.last_event = time.time()
        self.stage, self.round, self.last_step = None, None, None
        self.calls = self.tools = 0
        self.done = False
        self._beat = None

    def say(self, text):
        if not self.on or not text:
            return
        now = time.time()
        with _out:
            sys.stdout.write(f"[{time.strftime('%H:%M:%S', time.localtime(now))} +{_hms(now - self.t0)}] {self.label} | {text}\n")
            sys.stdout.flush()
        self.last_line = now

    def event(self, rec, scope=None):
        if not self.on:
            return
        k = rec.get("event")
        self.last_event = time.time()
        if k == "llm":
            self.calls += 1
            return
        if k == "tool":
            self.tools += 1
            self.last_step = (rec.get("tool"), self.last_event)
            return
        if k == "stage":
            self.stage, self.round = rec.get("stage"), None
            if HEARTBEAT > 0 and self._beat is None:
                self._beat = threading.Thread(target=self._heartbeat, daemon=True)
                self._beat.start()
        elif k == "round":
            self.round = rec.get("round")
        elif k == "run_done":
            self.done = True
        self.say(line(rec, scope))

    def _heartbeat(self):
        while not self.done:
            time.sleep(min(15.0, max(1.0, HEARTBEAT / 4)))
            now = time.time()
            if self.done or now - self.last_event > 3 * 3600:        # a run that ended without saying so
                return
            if now - self.last_line >= HEARTBEAT:
                step = f"last step {self.last_step[0]} {_ago(now - self.last_step[1])} ago" if self.last_step else "no tool call yet"
                self.say(f"still in {self.stage}" + (f" (after round {self.round})" if self.round else "") + f": {step}; {self.calls} model calls, {self.tools} tool calls so far")
