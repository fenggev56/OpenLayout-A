"""Model clients and the tool-calling episode loop shared by all agents.

Three back ends, one interface (`LLM.chat(messages, tools) -> reply, usage, seconds`):
  local        vLLM server, chat completions, Qwen thinking through the chat template (the default)
  openai       OpenAI Responses API: reasoning models take function tools only there. The conversation is kept on our side
               (store=False); the model's reasoning items travel back encrypted so it keeps its chain of thought between tool calls
  openai-chat  a hosted OpenAI-compatible chat-completions API

Hosted back ends: the key comes from config.api_key() and is never logged; absolute paths are rewritten before a request leaves
the machine (the project folder becomes /workspace/ola, any home folder /home/user); parameters a model refuses are dropped and
remembered; a token budget for the whole process can be set (set_budget), after which agents stop and the flow falls back.
"""
import base64, json, re, threading, time

from openai import OpenAI

from . import config as C

ALIAS = "/workspace/ola"
_HOME = re.compile(r"/home/[^/\s\"']+")
_LOCK = threading.Lock()
BUDGET = {"limit": None, "used": 0, "calls": 0, "input": 0, "cached": 0, "output": 0, "reasoning": 0}
FATAL = None                    # set when the hosted API refuses the key or the quota is used up: no further calls are made
_UNSUPPORTED = {}               # (provider, model) -> parameters the model refused


def set_budget(tokens):
    BUDGET["limit"] = int(tokens) if tokens else None


def over_budget():
    return BUDGET["limit"] is not None and BUDGET["used"] >= BUDGET["limit"]


def status():
    return {"provider": C.PROVIDER, "model": C.MODEL_NAME, **{k: BUDGET[k] for k in ("calls", "input", "cached", "output", "reasoning")},
            "token_budget": BUDGET["limit"], "budget_used_up": over_budget(), "fatal_error": FATAL}


def scrub(text):
    """Text that leaves the machine carries no local folder or account name."""
    if not isinstance(text, str):
        return text
    return _HOME.sub("/home/user", text.replace(C.ROOT, ALIAS))


def unscrub(text):
    return text.replace(ALIAS, C.ROOT) if isinstance(text, str) else text


class LLM:
    def __init__(self, base_url=None, model=None, temperature=0.3, top_p=0.9, thinking=True, max_tokens=6000, seed=None, provider=None):
        self.base = base_url or C.API_BASE
        self.provider = provider or ("openai" if "api.openai.com" in self.base and C.PROVIDER == "local" else C.PROVIDER)
        self.model = model or C.MODEL_NAME
        self.temperature, self.top_p, self.thinking, self.max_tokens, self.seed = temperature, top_p, thinking, max_tokens, seed
        if self.provider == "local":
            self.client = OpenAI(base_url=self.base, api_key="EMPTY", timeout=900)
        else:
            key = C.api_key()
            if not key:
                raise RuntimeError(f"no API key: set OLA_API_KEY, or put the key in {C.API_KEY_FILE} (chmod 600)")
            self.client = OpenAI(base_url=self.base, api_key=key, timeout=600, max_retries=6)
        self.hosted = self.provider != "local"

    # ------------------------------------------------------------------ message formats
    @staticmethod
    def _keep_images(messages):
        """Which pictures go out with a request: those of the task (the first user message: the schematic that came with the
        design) and the most recent C.MAX_IMAGES - them. A model server limits the pictures per request, and an old render of a
        layout that has changed since is of no use. Returns the set of (message index, part index) to send."""
        idx = [(mi, pi) for mi, m in enumerate(messages) if isinstance(m.get("content"), list)
               for pi, p in enumerate(m["content"]) if p.get("type") == "image_path"]
        first = next((mi for mi, m in enumerate(messages) if m.get("role") == "user"), None)
        keep = [x for x in idx if x[0] == first]
        rest = [x for x in idx if x[0] != first]
        room = max(0, C.MAX_IMAGES - len(keep))
        return set(keep + (rest[-room:] if room else []))

    def _wire(self, messages):
        """Internal messages -> chat-completions messages (image paths become base64 data URLs)."""
        fix = scrub if self.hosted else (lambda t: t)
        out = []
        keep = self._keep_images(messages)
        for mi, m in enumerate(messages):
            if isinstance(m.get("content"), list):
                parts = []
                for pi, p in enumerate(m["content"]):
                    if p.get("type") == "image_path" and (mi, pi) not in keep:
                        parts.append({"type": "text", "text": "[an earlier picture, no longer shown]"})
                    elif p.get("type") == "image_path":
                        b = base64.b64encode(open(p["path"], "rb").read()).decode()
                        parts.append({"type": "image_url", "image_url": {"url": "data:image/png;base64," + b}})
                    else:
                        parts.append({**p, "text": fix(p["text"])} if "text" in p else p)
                out.append({**{k: v for k, v in m.items() if k not in ("reasoning", "items")}, "content": parts})
            else:
                out.append({k: (fix(v) if k == "content" else v) for k, v in m.items() if k not in ("reasoning", "items")})
        return out

    @staticmethod
    def _wire_responses(messages):
        """Internal messages -> (instructions, input items) of the Responses API."""
        instr, items = None, []
        keep = LLM._keep_images(messages)
        for mi, m in enumerate(messages):
            role, c = m["role"], m.get("content")
            if role == "system":
                instr = scrub(c)
            elif role == "tool":
                items.append({"type": "function_call_output", "call_id": m["tool_call_id"], "output": scrub(c)})
            elif role == "assistant":
                if m.get("items"):                              # the model's own output of that turn (reasoning + calls), unchanged
                    items += m["items"]
                    continue
                if c:
                    items.append({"role": "assistant", "content": scrub(c)})
                for tc in m.get("tool_calls") or []:
                    items.append({"type": "function_call", "call_id": tc["id"], "name": tc["function"]["name"],
                                  "arguments": scrub(tc["function"]["arguments"])})
            elif isinstance(c, list):
                parts = []
                for pi, p in enumerate(c):
                    if p.get("type") == "image_path" and (mi, pi) not in keep:
                        parts.append({"type": "input_text", "text": "[an earlier picture, no longer shown]"})
                    elif p.get("type") == "image_path":
                        b = base64.b64encode(open(p["path"], "rb").read()).decode()
                        parts.append({"type": "input_image", "image_url": "data:image/png;base64," + b})
                    else:
                        parts.append({"type": "input_text", "text": scrub(p.get("text", ""))})
                items.append({"role": "user", "content": parts})
            else:
                items.append({"role": "user", "content": scrub(c)})
        return instr, items

    # ------------------------------------------------------------------ one request per back end
    def _chat_completions(self, messages, tools, tool_choice, skip):
        kw = dict(model=self.model, messages=self._wire(messages), temperature=self.temperature, top_p=self.top_p)
        if self.hosted:
            kw["max_completion_tokens"] = max(self.max_tokens, C.API_MAX_OUTPUT)
            if not self.thinking:                               # --no-thinking on a hosted model: no reasoning before the answer
                kw["reasoning_effort"] = "none"                 # (deepseek-flash: 0 reasoning tokens, about half the time per call)
        else:
            kw.update(max_tokens=self.max_tokens, extra_body={"top_k": 20, "chat_template_kwargs": {"enable_thinking": bool(self.thinking)}})
        if self.seed is not None:
            kw["seed"] = self.seed
        if tools:
            kw.update(tools=tools, tool_choice=tool_choice)
        for k in skip:
            kw.pop(k, None)
        r = self.client.chat.completions.create(**kw)
        m = r.choices[0].message
        reply = {"content": m.content or "", "reasoning": getattr(m, "reasoning_content", None) or getattr(m, "reasoning", None) or "",
                 "tool_calls": [{"id": tc.id, "type": "function", "function": {"name": tc.function.name, "arguments": tc.function.arguments}}
                                for tc in (m.tool_calls or [])],
                 "finish_reason": r.choices[0].finish_reason}
        usage = {"prompt_tokens": r.usage.prompt_tokens, "completion_tokens": r.usage.completion_tokens} if r.usage else {}
        if self.hosted and r.usage:
            d = getattr(r.usage, "prompt_tokens_details", None)
            usage["cached_tokens"] = getattr(d, "cached_tokens", 0) or 0
            for tc in reply["tool_calls"]:
                tc["function"]["arguments"] = unscrub(tc["function"]["arguments"])
        return reply, usage

    def _responses(self, messages, tools, tool_choice, skip):
        instr, items = self._wire_responses(messages)
        kw = dict(model=self.model, input=items, store=False, max_output_tokens=max(self.max_tokens, C.API_MAX_OUTPUT),
                  temperature=self.temperature, top_p=self.top_p,
                  reasoning={"effort": C.REASONING_EFFORT if self.thinking else "none", "summary": "auto"},
                  include=["reasoning.encrypted_content"])
        if instr:
            kw["instructions"] = instr
        if tools:
            kw.update(tools=[{"type": "function", "name": t["function"]["name"], "description": t["function"].get("description", ""),
                              "parameters": t["function"].get("parameters", {"type": "object", "properties": {}}), "strict": False} for t in tools],
                      tool_choice=tool_choice)
        for k in skip:
            if k == "reasoning.summary":
                kw.get("reasoning", {}).pop("summary", None)
            elif k.startswith("reasoning"):
                kw.pop("reasoning", None), kw.pop("include", None)
            else:
                kw.pop(k, None)
        r = self.client.responses.create(**kw)
        out = [i.model_dump(exclude_none=True) for i in r.output]
        calls = [i for i in out if i["type"] == "function_call"]
        text = "".join(p.get("text", "") for i in out if i["type"] == "message" for p in i.get("content", []) if p.get("type") == "output_text")
        think = "\n\n".join(p.get("text", "") for i in out if i["type"] == "reasoning" for p in i.get("summary", []))
        reply = {"content": text, "reasoning": think,
                 "tool_calls": [{"id": i["call_id"], "type": "function", "function": {"name": i["name"], "arguments": unscrub(i["arguments"])}} for i in calls],
                 "finish_reason": "length" if r.status == "incomplete" else ("tool_calls" if calls else "stop")}
        if calls:                                               # replayed as they are on the next request of the episode
            reply["items"] = [i for i in out if i["type"] in ("reasoning", "function_call")]
        u = r.usage
        usage = {}
        if u:
            di, do = getattr(u, "input_tokens_details", None), getattr(u, "output_tokens_details", None)
            usage = {"prompt_tokens": u.input_tokens, "completion_tokens": u.output_tokens,
                     "cached_tokens": getattr(di, "cached_tokens", 0) or 0, "reasoning_tokens": getattr(do, "reasoning_tokens", 0) or 0}
        return reply, usage

    # ------------------------------------------------------------------ public
    def chat(self, messages, tools=None, tool_choice="auto"):
        global FATAL
        if FATAL:
            raise RuntimeError(f"model API unavailable: {FATAL}")
        call = self._responses if self.provider == "openai" else self._chat_completions
        skip = _UNSUPPORTED.setdefault((self.provider, self.model), set())
        err, attempt = None, 0
        while attempt < 4:
            try:
                t0 = time.time()
                reply, usage = call(messages, tools, tool_choice, skip)
                with _LOCK:
                    BUDGET["calls"] += 1
                    BUDGET["input"] += usage.get("prompt_tokens", 0)
                    BUDGET["output"] += usage.get("completion_tokens", 0)
                    BUDGET["cached"] += usage.get("cached_tokens", 0)
                    BUDGET["reasoning"] += usage.get("reasoning_tokens", 0)
                    BUDGET["used"] += usage.get("prompt_tokens", 0) + usage.get("completion_tokens", 0)
                return reply, usage, time.time() - t0
            except Exception as e:
                err = e
                code = getattr(e, "status_code", None)
                body = getattr(e, "body", None) if isinstance(getattr(e, "body", None), dict) else {}
                msg = str(e)
                if self.hosted and code == 400:
                    param = body.get("param") or (re.search(r"parameter: '([\w.]+)'", msg) or [None, None])[1]
                    if param and ("nsupported" in msg or "not supported" in msg) and param not in skip and param not in ("model", "input", "messages", "tools"):
                        skip.add(param)                         # e.g. temperature on a reasoning model: leave it out from now on
                        continue
                    raise RuntimeError(f"the API rejected the request: {msg[:400]}")
                if self.hosted and (code in (401, 403) or "insufficient_quota" in msg):
                    FATAL = msg[:300]
                    raise RuntimeError(f"model API unavailable: {FATAL}")
                attempt += 1
                time.sleep(3 * attempt)                          # server hiccup: back off and retry
        raise RuntimeError(f"LLM call failed after retries: {err}")


def check(model=None):
    """One cheap request that proves the key and the model name before a long run starts. Returns an error text or None."""
    try:
        LLM(model=model).client.models.retrieve(model or C.MODEL_NAME)
        return None
    except Exception as e:
        return str(e)[:300]


def add_cli(ap):
    ap.add_argument("--provider", choices=["local", "openai", "openai-chat"], default=None,
                    help="model back end (default: local vLLM server). openai = OpenAI Responses API with the key from $OLA_API_KEY or "
                         + C.API_KEY_FILE)
    ap.add_argument("--model", default=None, help="model name, e.g. gpt-6.2-sol")
    ap.add_argument("--effort", default=None, help="reasoning effort of a hosted reasoning model: none | low | medium | high")
    ap.add_argument("--api-base", default=None, help="base URL of the hosted API (openai-chat)")
    ap.add_argument("--token-budget", type=float, default=0,
                    help="stop calling the model after this many million tokens (input + output) in this process; 0 = no limit")


    ap.add_argument("--fp-candidates", type=int, default=None,
                    help="floorplan stage of a cell: workers that make a floorplan at the same time, the best one is reviewed "
                         f"(default {C.FP_CANDIDATES}; 1 = one worker per round, the earlier loop; also OLA_FP_CANDIDATES)")
    ap.add_argument("--fp-optimize", type=int, default=None,
                    help=f"rounds in which the best floorplan is improved by the workers when it does not pass (default {C.FP_OPTIMIZE})")


def apply_cli(a):
    """Returns True when a hosted API is used (no local server to wait for)."""
    if getattr(a, "fp_candidates", None):
        C.FP_CANDIDATES = max(1, int(a.fp_candidates))
    if getattr(a, "fp_optimize", None) is not None:
        C.FP_OPTIMIZE = max(0, int(a.fp_optimize))
    C.use_provider(a.provider, a.model, a.effort, a.api_base)
    set_budget(a.token_budget * 1e6 if a.token_budget else None)
    return C.PROVIDER != "local"


def _changes_layout(toolbox, name):
    """Whether a tool changes the layout (its spec says `mutates`), for the tool sets of both flows."""
    for mod in (getattr(toolbox, "SPEC_BY_NAME", None),):
        if mod and name in mod:
            return bool(mod[name].get("mutates"))
    try:
        from . import tools as _T
        if name in _T.SPEC_BY_NAME:
            return bool(_T.SPEC_BY_NAME[name].get("mutates"))
        from . import pllflow as _P
        return bool((_P.SPEC_BY_NAME.get(name) or {}).get("mutates"))
    except Exception:
        return False


def run_episode(llm, log, toolbox, role, stage, tag, system, user, tools, final_tools, max_steps=40, max_result_chars=7000, wrap_up=()):
    """Tool-calling loop. `final_tools`: {name: handler(args) -> (accepted: bool, feedback: dict)}.

    Returns (outcome dict, messages). outcome["final"] holds the accepted final-tool arguments, or None when the
    step budget ran out."""
    messages = [{"role": "system", "content": system}, {"role": "user", "content": user}]
    log.md(f"\n---\n### {stage} / {role} / {tag}\n\n**task:** {user if isinstance(user, str) else '[multi-part prompt]'}\n")
    sent = 0
    outcome = {"final": None, "steps": 0, "ended": "step_budget", "nudges": 0}
    last_sig, repeat = None, 0
    seen_calls = {}                                                             # (tool, arguments) -> times called in this episode
    for step in range(max_steps):
        if getattr(llm, "deadline", None) and time.time() > llm.deadline:      # the run's time budget is used up: stop here
            outcome["ended"] = "time_budget"
            break
        if over_budget() or FATAL:                                              # hosted API: token budget used up, or key / quota refused
            outcome["ended"] = "token_budget" if over_budget() else "llm_unavailable"
            break
        if step in wrap_up and step > 0:                                        # an episode that must end with a verdict: say how much is left
            left = max_steps - step
            messages.append({"role": "user", "content": f"You have used {step} of {max_steps} model calls; {left} are left. "
                             + ("Stop measuring: " if left <= max(2, max_steps // 4) else "Measure only what you still need, then ")
                             + "call " + " or ".join(final_tools) + " with what you have found. An episode that ends without it is lost."})
        reply, usage, dt = llm.chat(messages, tools)
        log.llm(role, stage, [{k: v for k, v in m.items() if k != "items"} for m in messages[sent:]],
                {k: v for k, v in reply.items() if k != "items"}, usage, dt)
        sent = len(messages) + 1
        outcome["steps"] = step + 1
        amsg = {"role": "assistant", "content": reply["content"]}
        if reply.get("reasoning"):                                              # kept for the record only: never sent back (see _wire)
            amsg["reasoning"] = reply["reasoning"]
        if reply["tool_calls"]:
            amsg["tool_calls"] = reply["tool_calls"]
        if reply.get("items"):                                                  # Responses API: the turn's reasoning + calls, replayed as is
            amsg["items"] = reply["items"]
        messages.append(amsg)
        if not reply["tool_calls"]:
            outcome["nudges"] += 1
            if outcome["nudges"] > 4:
                outcome["ended"] = "no_tool_calls"
                break
            cut = reply.get("finish_reason") == "length"
            messages.append({"role": "user", "content":
                             ("Your reply was cut off before any tool call: you were thinking too long. Decide now. " if cut else "")
                             + "You must act through tool calls. Call the next tool now; when the task is complete call "
                             + " or ".join(final_tools) + "."})
            continue
        images, done = [], False
        for tc in reply["tool_calls"]:
            name = tc["function"]["name"]
            try:
                args = json.loads(tc["function"]["arguments"] or "{}")
                if not isinstance(args, dict):
                    raise ValueError("arguments must be a JSON object")
            except Exception as e:
                res = {"ok": False, "error": f"arguments are not valid JSON: {e}"}
                messages.append({"role": "tool", "tool_call_id": tc["id"], "content": json.dumps(res)})
                continue
            sig = name + json.dumps(args, sort_keys=True)
            repeat = repeat + 1 if sig == last_sig else 0
            last_sig = sig
            if name in final_tools:
                try:
                    ok, res = final_tools[name](args)
                except Exception as e:                    # malformed arguments (a string where an object is expected, ...): ask again
                    ok, res = False, {"ok": False, "accepted": False,
                                      "error": f"the arguments of {name} have the wrong structure ({type(e).__name__}: {e}). Follow the tool's schema exactly."}
                log.tool(role, stage, name, args, res, 0.0)
                if ok:
                    outcome.update(final=args, ended=name, final_feedback=res)
                    done = True
            else:
                res = toolbox.call(role, name, args, call_id=tc["id"]) if C.TRACE and (hasattr(toolbox, "_trace") or hasattr(toolbox, "_track_top")) else toolbox.call(role, name, args)
                if repeat >= 2:
                    res = {**res, "note": "You repeated the same call three times with the same result. Do something different."}
                # going in circles (A, B, A, B, ...): the same call that changes the layout, made for the 4th time in one episode,
                # is named; the 7th ends the episode. Holds for every stage and level (cell, block, top level of a hierarchy).
                if res.get("ok") and _changes_layout(toolbox, name):
                    seen_calls[sig] = seen_calls.get(sig, 0) + 1
                    k = seen_calls[sig]
                    if k >= 4 and not res.get("note"):
                        res = {**res, "note": f"This exact {name} call has now been made {k} times in this episode: you are going in circles. "
                                              "Keep what works and change only what a failing rule names (check_rules shows it), or finish the stage "
                                              "and say what could not be solved."}
                    if k >= 7:
                        outcome["ended"], outcome["why"] = "no_progress", f"the same {name} call was made {k} times in this episode"
                        done = True
                if res.get("image"):
                    images.append(res["image"])
                if getattr(toolbox, "no_progress", None):                      # the tools see the agent going in circles: end the episode
                    outcome["ended"], outcome["why"] = "no_progress", toolbox.no_progress
                    toolbox.no_progress = None
                    done = True
            text = json.dumps(res, default=str)
            if len(text) > max_result_chars:
                text = text[:max_result_chars] + f'... [truncated, {len(text)} chars; ask for a narrower scope]'
            messages.append({"role": "tool", "tool_call_id": tc["id"], "content": text})
            if done:
                break
        if images:
            messages.append({"role": "user", "content": [{"type": "text", "text": "Rendered image(s) from the render tool:"}]
                             + [{"type": "image_path", "path": p} for p in images]})
        if done:
            break
    log.episode(role, stage, tag, system, tools, [{k: v for k, v in m.items() if k != "items"} for m in messages], outcome)
    log.event("episode_end", role=role, stage=stage, tag=tag, ended=outcome["ended"], steps=outcome["steps"])
    return outcome, messages
