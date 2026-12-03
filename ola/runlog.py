"""Run logging: every prompt, model reply, tool call, tool result and review verdict of a run.

  <run>/events.jsonl        one line per event, in order (stage changes, LLM calls, tool calls, verdicts)
  <run>/llm_calls.jsonl     full request (new messages only, images as paths) and reply (content, reasoning, tool calls, usage)
  <run>/tool_calls.jsonl    role, stage, tool, arguments, result, duration
  <run>/episodes/*.json     one file per agent episode: system prompt, tool schemas, the whole message list (SFT / RL ready)
  <run>/transcript.md       the same, readable
The main events are also printed while the run goes on (ola/progress.py; OLA_PROGRESS=0 turns that off).
"""
import json, os, threading, time


class RunLog:
    def __init__(self, run_dir):
        self.dir = run_dir
        os.makedirs(os.path.join(run_dir, "episodes"), exist_ok=True)
        self.t0 = time.time()
        self.tokens = {}                     # role -> {prompt, completion, calls}
        self.tool_counts = {}
        self.n_episode = 0
        self._md = open(os.path.join(run_dir, "transcript.md"), "a")
        self._lock = threading.RLock()            # several agents may log at once (parallel placement)
        self.scope = None                         # set on child logs: the component an agent works on
        try:                                      # the lines a run prints while it runs (ola/progress.py); never a reason to stop
            from .progress import Progress
            self.progress = Progress(run_dir)
        except Exception:
            self.progress = None

    def child(self, scope):
        """A log for one of several agents working in parallel: same counters and .jsonl files, its own readable
        transcript (transcript_<scope>.md), and every record tagged with the scope."""
        c = RunLog.__new__(RunLog)
        c.__dict__.update(self.__dict__)
        c.scope = scope
        c._md = open(os.path.join(self.dir, f"transcript_{scope}.md"), "a")
        c._parent = self
        return c

    def _w(self, name, rec):
        if self.scope and "scope" not in rec:
            rec = {**rec, "scope": self.scope}
        with self._lock:
            with open(os.path.join(self.dir, name), "a") as f:
                f.write(json.dumps(rec, default=str) + "\n")

    def event(self, kind, **kw):
        rec = {"t": round(time.time() - self.t0, 2), "event": kind, **kw}
        self._w("events.jsonl", rec)
        p = getattr(self, "progress", None)
        if p is not None:
            try:
                p.event(rec, self.scope)
            except Exception:
                pass
        return rec

    def md(self, text):
        with self._lock:
            self._md.write(text + "\n")
            self._md.flush()

    def llm(self, role, stage, new_messages, reply, usage, dt):
        with self._lock:
            u = self.tokens.setdefault(role, {"prompt": 0, "completion": 0, "calls": 0, "seconds": 0.0})
            u["prompt"] += usage.get("prompt_tokens", 0)
            u["completion"] += usage.get("completion_tokens", 0)
            u["calls"] += 1
            for k in ("cached_tokens", "reasoning_tokens"):                    # hosted APIs report these
                if usage.get(k):
                    u[k] = u.get(k, 0) + usage[k]
            u["seconds"] = round(u["seconds"] + dt, 2)
        self._w("llm_calls.jsonl", {"t": round(time.time() - self.t0, 2), "role": role, "stage": stage, "new_messages": new_messages,
                                    "reply": reply, "usage": usage, "seconds": round(dt, 2)})
        self.event("llm", role=role, stage=stage, seconds=round(dt, 2), **usage,
                   tool_calls=[tc["function"]["name"] for tc in reply.get("tool_calls") or []])
        if reply.get("reasoning"):
            self.md(f"<details><summary>{role} thinking ({usage.get('completion_tokens', 0)} tokens, {dt:.1f} s)</summary>\n\n{reply['reasoning'].strip()}\n\n</details>\n")
        if reply.get("content"):
            self.md(f"**{role}:** {reply['content'].strip()}\n")

    def tool(self, role, stage, name, args, result, dt):
        k = f"{role}:{name}"
        with self._lock:
            self.tool_counts[k] = self.tool_counts.get(k, 0) + 1
        self._w("tool_calls.jsonl", {"t": round(time.time() - self.t0, 2), "role": role, "stage": stage, "tool": name, "args": args,
                                     "result": result, "seconds": dt})
        self.event("tool", role=role, stage=stage, tool=name, ok=bool(result.get("ok")), seconds=dt)
        res = json.dumps(result, default=str)
        self.md(f"- `{role}` **{name}**(`{json.dumps(args, default=str)[:300]}`) -> `{res[:700]}{'...' if len(res) > 700 else ''}`")

    def episode(self, role, stage, tag, system, tools, messages, outcome):
        root = getattr(self, "_parent", self)
        with self._lock:
            root.n_episode += 1
            n = root.n_episode
        path = os.path.join(self.dir, "episodes", f"{n:03d}_{stage}_{role}_{tag}.json")
        json.dump({"role": role, "stage": stage, "tag": tag, "system": system, "tools": tools, "messages": messages, "outcome": outcome},
                  open(path, "w"), indent=1, default=str)
        return path

    def stats(self):
        return {"wall_clock_s": round(time.time() - self.t0, 1), "tokens": self.tokens,
                "tokens_total": sum(v["prompt"] + v["completion"] for v in self.tokens.values()),
                "llm_calls": sum(v["calls"] for v in self.tokens.values()),
                "tool_calls": sum(self.tool_counts.values()), "tool_calls_by_name": dict(sorted(self.tool_counts.items()))}
