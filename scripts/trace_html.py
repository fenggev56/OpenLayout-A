#!/usr/bin/env python3
"""One HTML page that shows how OpenLayout-A made a layout: every input, every output, every picture.

  python3 scripts/trace_html.py <run folder> [--out results/debug/<design>_<run>.html] [--max-image-px 1000]

What goes in, in the order it happened:
  - the design the agents were given (netlist, requirement, notes)
  - per stage: the system prompt, the task, the tools on offer, then every model reply (its reasoning, its text, its tool calls),
    every tool result exactly as the model received it, and the pictures (those the agent asked for with `render`, and with
    `run.py --trace` one picture after every call that changed the layout)
  - the rule gate and the reviewer's verdict of every round
  - the debugger's target round, if there was one (a run inside the run)
  - sign-off: DRC, LVS, parasitic extraction, post-route simulation, the final layout
The page is self-contained (pictures are embedded); long texts are folded and open on click. Needs PIL.
"""
import argparse, base64, glob, html, io, json, os, re, sys
from PIL import Image
Image.MAX_IMAGE_PIXELS = None

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
E = html.escape
MAXPX = 1000
COLOURS = 48                      # layout pictures have few colours: a small palette keeps the page light
_img_cache = {}

STAGE_INTRO = {
    "analysis": "The worker reads the design and writes down what matters for the layout: which devices must match, which nets are "
                "sensitive or noisy, which devices belong together. Nothing is drawn yet. The result (submit_analysis) is the plan the later "
                "stages work from.",
    "floorplan": "Since 2026-11-30 several workers make a floorplan at the same time, each in a different way; the best one by the rules "
                 "and the cost is reviewed, and when it does not pass, the workers improve that one (at most three such rounds). Their "
                 "episodes are shown one after the other below, the table after each round says which was taken. "
                 "A worker groups the devices into <b>components</b> (one array of fingers each, e.g. the input pair), chooses a shape for "
                 "each (rows, dummies, guard rings) and arranges the component boxes on the plane. The picture at this stage is a box diagram, "
                 "not real geometry. The floorplan rules (FP-..) check grouping, overlap, symmetry and area.",
    "placement": "One component at a time (several in parallel): the worker decides the order of the fingers inside the component "
                 "(common centroid, interdigitated, where the dummies go), and the engine draws the real transistor array. The placement rules "
                 "(PL-..) check centroid offsets, dummy and diffusion balance, and the component's own DRC.",
    "routing": "The worker connects the nets: it chooses which net goes on which track or column, on which metal layer, in what order "
               "(matched and sensitive nets first), places the pins, and equalises matched nets. The engine turns every <code>route</code> "
               "call into DRC-correct wires and vias or refuses it with the reason. DRC, LVS, parasitic extraction and simulation are "
               "tools the agent calls itself; the routing rules (RT-..) check the result.",
}
STAGE_INTRO["compaction"] = (
    "Since 2026-11-30, between placement and routing. Every component now has its real layout; put together as the floorplan planned them "
    "they can leave room (an empty band beside a large device, a box that became smaller in the placement). While the engine finds a move of "
    "a single component that makes the outline at least 2 % smaller, a worker gets a round: it may move components "
    "(<code>move_options</code>, <code>move_component</code>, <code>arrange</code>) and change the shape of the resistor and capacitor "
    "components (<code>shape_options</code>, <code>make_array</code>); transistor components keep what their placement decided. There is no "
    "reviewer here: the harness measures. A round is kept only if the outline is at least 1 % smaller (or equal with clearly shorter estimated "
    "wires) and no hard rule fails that passed before; otherwise the layout is put back as it was. The pictures are box diagrams.")
STAGE_INTRO.update({
    "architecture": "The worker looks at the hierarchy of the whole design and cuts it into <b>blocks</b>: which cells become a block of their own, "
                    "which small cells are merged, which large passive arrays stand alone. Every block is then laid out by its own team of agents "
                    "(the cell flow: floorplan, placement, routing), several blocks at a time.",
    "top_floorplan": "The finished blocks are arranged on the plane: rows and stacks of blocks, noisy blocks away from sensitive ones, blocks that "
                     "share nets side by side. Every arrangement is trial-routed, so its real outline and wire length are known before it is kept.",
    "top_routing": "The nets between the blocks are routed on tracks in the channels: which net on which track, matched pairs together, sensitive "
                   "nets away from clocks, supplies wide. Then DRC, LVS, extraction and the simulation of the whole design.",
})
ROLE_INTRO = {
    "debugger": "The debugger only reads: the degraded metrics, the extracted parasitics, the rules. It ends with a diagnosis (causes with "
                "their measured evidence, the stage that owns them, instructions), which becomes the ticket of the next round.",
    "worker": "The worker acts: it may call tools that change the layout.",
    "reviewer": "The reviewer only looks: it may measure, render and check, but not change anything. It ends with a verdict (PASS / FAIL) "
                "and a list of issues, which becomes the worker's task in the next round.",
}


def img(path, cap="", maxpx=None):
    """<figure> with the picture embedded (scaled down to maxpx, reduced to a small-palette PNG)."""
    maxpx = maxpx or MAXPX
    if path and not os.path.exists(path) and "/runs/" in path:       # a run recorded before the project folder was renamed or moved
        path = os.path.join(ROOT, "runs", path.split("/runs/", 1)[1])
    if not path or not os.path.exists(path):
        return f'<div class="missing">[picture not on disk: {E(os.path.basename(str(path)))}]</div>'
    key = (path, maxpx)
    if key not in _img_cache:
        im = Image.open(path).convert("RGB")
        w, h = im.size
        s = min(1.0, maxpx / max(w, h))
        if s < 1.0:
            im = im.resize((max(1, int(w * s)), max(1, int(h * s))), Image.LANCZOS)
        b = io.BytesIO()
        im.quantize(COLOURS).save(b, "PNG", optimize=True)
        _img_cache[key] = (base64.b64encode(b.getvalue()).decode(), im.size)
    data, (w, h) = _img_cache[key]
    return (f'<figure><img loading="lazy" src="data:image/png;base64,{data}" width="{w}" height="{h}" alt="{E(cap)}">'
            f'<figcaption>{E(cap)}</figcaption></figure>')


def _fmt(v, ind=0, width=110):
    """JSON with every value that fits on one line kept on one line."""
    one = json.dumps(v, default=str, ensure_ascii=False)
    if len(one) + ind <= width or not isinstance(v, (dict, list)) or not v:
        return one
    pad = " " * (ind + 1)
    if isinstance(v, dict):
        return "{\n" + ",\n".join(f"{pad}{json.dumps(k, ensure_ascii=False)}: {_fmt(x, ind + 1, width)}" for k, x in v.items()) + "\n" + " " * ind + "}"
    return "[\n" + ",\n".join(pad + _fmt(x, ind + 1, width) for x in v) + "\n" + " " * ind + "]"


def pretty(text, limit=None):
    """JSON text laid out for reading when it parses, else as it is."""
    if not isinstance(text, str):
        text = _fmt(text)
    else:
        try:
            text = _fmt(json.loads(text))
        except Exception:
            pass
    if limit and len(text) > limit:
        text = text[:limit] + f"\n... [{len(text) - limit} more characters]"
    return text


def _clock(s):
    """Seconds as m:ss or h:mm:ss."""
    s = int(round(float(s or 0)))
    return f"{s // 3600}:{s % 3600 // 60:02d}:{s % 60:02d}" if s >= 3600 else f"{s // 60}:{s % 60:02d}"


def _reply_key(role, stage, m):
    tcs = m.get("tool_calls") or []
    return tcs[0]["id"] if tcs else (role, stage, (m.get("content") or "")[:300])


def _args_key(args):
    try:
        return json.dumps(json.loads(args) if isinstance(args, str) else args, sort_keys=True, default=str)
    except Exception:
        return str(args)


def load_times(run, into=None):
    """When every model reply arrived and how long every tool call took, from the logs of a run folder (llm_calls.jsonl,
    tool_calls.jsonl). `into` = (replies, tools) of an earlier call adds to it. replies: {key of a reply: time, seconds, tokens};
    tools: {(role, stage, tool): [calls in the order they ended]}."""
    replies, tools = into or ({}, {})
    f = os.path.join(run, "llm_calls.jsonl")
    if os.path.exists(f):
        for l in open(f):
            try:
                d = json.loads(l)
            except Exception:
                continue
            u = d.get("usage") or {}
            replies[_reply_key(d.get("role"), d.get("stage"), d.get("reply") or {})] = {
                "t": d.get("t") or 0.0, "seconds": d.get("seconds") or 0.0, "in": u.get("prompt_tokens", 0), "out": u.get("completion_tokens", 0),
                "cached": u.get("cached_tokens", 0)}
    f = os.path.join(run, "tool_calls.jsonl")
    if os.path.exists(f):
        for l in open(f):
            try:
                d = json.loads(l)
            except Exception:
                continue
            # the debugger's tools run in the toolbox stage "verification"; its episode is filed under "debug"
            tools.setdefault((d.get("role"), "debug" if d.get("role") == "debugger" else d.get("stage"), d.get("tool")), []).append(
                {"t": d.get("t") or 0.0, "seconds": d.get("seconds") or 0.0, "args": _args_key(d.get("args")), "used": False})
    return replies, tools


def tool_seconds(times, role, stage, name, args, after):
    """Seconds the engine took for one tool call of a reply that arrived at `after` (the log has no call id: the call is found by
    role, stage, tool and arguments among the calls that started after the reply)."""
    if not times:
        return None
    cand = [c for c in times[1].get((role, stage, name), []) if not c["used"] and c["t"] - c["seconds"] >= after - 0.5]
    if not cand:
        return None
    k = _args_key(args)
    c = next((c for c in cand if c["args"] == k), cand[0])
    c["used"] = True
    return c



def fold(summary, body, open_=False, cls=""):
    return f'<details class="{cls}"{" open" if open_ else ""}><summary>{summary}</summary>{body}</details>'


def pre(text, cls=""):
    return f'<pre class="{cls}">{E(text)}</pre>'


def block(title, body_pre, long_at=900, cls=""):
    """A labelled text: shown open when short, folded when long."""
    n = len(body_pre)
    if n <= long_at:
        return f'<div class="lab {cls}">{title}</div>' + pre(body_pre, cls)
    return fold(f'<span class="lab {cls}">{title}</span> <span class="dim">({n:,} characters, click to open)</span>', pre(body_pre, cls), cls=cls)


def rules_table(rows):
    if not rows:
        return ""
    out = ['<table class="rules"><tr><th>Rule</th><th>Kind</th><th>Status</th><th>What it checks</th><th>Measured</th><th>Limit</th></tr>']
    for r in rows:
        if not isinstance(r, dict):
            continue
        st = r.get("status", "")
        out.append(f'<tr class="st-{E(st)}"><td>{E(str(r.get("id")))}{(" / " + E(str(r.get("object")))) if r.get("object") else ""}</td><td>{E(str(r.get("severity", "")))}</td>'
                   f'<td><b>{E(st)}</b></td><td>{E(str(r.get("rule", "")))}</td><td><code>{E(json.dumps(r.get("measured"), default=str)[:420])}</code></td>'
                   f'<td>{E(str(r.get("threshold", "")))}</td></tr>')
    return "\n".join(out) + "</table>"


def episode_html(ep, trace, anchor, shown_prompts, times=None):
    """One agent episode: prompt, task, then every model reply with its tool calls, results and pictures."""
    role, stage, tag, msgs = ep["role"], ep["stage"], ep["tag"], ep["messages"]
    H = [f'<section class="episode {E(role)}" id="{anchor}">',
         f'<h4>{E(role.capitalize())} episode: {E(stage)} / {E(tag)} <span class="dim">({ep["outcome"].get("steps")} model calls, ended with '
         f'<code>{E(str(ep["outcome"].get("ended")))}</code>)</span></h4>', f'<p class="dim">{ROLE_INTRO.get(role, "")}</p>']
    key = (role, stage)
    if key not in shown_prompts:
        shown_prompts[key] = anchor
        H.append(fold(f'<span class="lab in">INPUT: system prompt of the {E(role)} in the {E(stage)} stage</span> <span class="dim">({len(ep["system"]):,} characters: role, '
                      'rules of conduct, the layout principles and the skills for this stage)</span>', pre(ep["system"], "in"), cls="in"))
        tl = "".join(f'<tr><td><code>{E(t["function"]["name"])}</code></td><td>{E(t["function"].get("description", ""))}</td>'
                     f'<td><code>{E(", ".join(t["function"].get("parameters", {}).get("properties", {}).keys()))}</code></td></tr>' for t in ep["tools"])
        H.append(fold(f'<span class="lab in">INPUT: the {len(ep["tools"])} tools on offer</span> <span class="dim">(name, what it does, arguments)</span>',
                      f'<table class="tools"><tr><th>Tool</th><th>Description given to the model</th><th>Arguments</th></tr>{tl}</table>', cls="in"))
    else:
        H.append(f'<p class="dim">System prompt and tools: the same as in <a href="#{shown_prompts[key]}">the first {E(role)} episode of this stage</a>.</p>')
    results = {m.get("tool_call_id"): m for m in msgs if m["role"] == "tool"}
    glance, k = [], 0
    for m in msgs:
        if m["role"] != "assistant":
            continue
        k += 1
        for tc in m.get("tool_calls") or []:
            r = (results.get(tc["id"]) or {}).get("content") or ""
            try:
                rj = json.loads(r)
            except Exception:
                rj = {}
            ok = rj.get("ok", True) if isinstance(rj, dict) else True
            note = (rj.get("error") or rj.get("note") or "") if isinstance(rj, dict) else ""
            a_ = re.sub(r"\s+", " ", tc["function"].get("arguments") or "")
            glance.append(f'<tr class="st-{"PASS" if ok else "FAIL"}"><td>{k}</td><td><code>{E(tc["function"]["name"])}</code></td>'
                          f'<td><code>{E(a_[:170])}{"..." if len(a_) > 170 else ""}</code></td><td><b>{"ok" if ok else "refused"}</b></td>'
                          f'<td>{E(str(note)[:200])}</td></tr>')
    if glance:
        H.append(fold(f'<span class="lab">The {len(glance)} tool calls of this episode at a glance</span> <span class="dim">(model call, tool, arguments, accepted or refused)</span>',
                      '<table class="rules"><tr><th>Call</th><th>Tool</th><th>Arguments</th><th>Result</th><th>Error or note from the tool</th></tr>' + "".join(glance) + "</table>",
                      open_=len(glance) <= 14))
    n_call, t_first, t_last, i_time = 0, None, 0.0, len(H)
    for i, m in enumerate(msgs):
        if m["role"] == "system":
            continue
        if m["role"] == "user":
            c = m.get("content")
            first = not any(x["role"] == "assistant" for x in msgs[:i])
            if isinstance(c, list):                              # text with pictures: the task with the design's pictures, or a tool's picture
                for p in c:
                    if p.get("type") == "text" and first:
                        H.append(block("INPUT: the task", p.get("text") or "", long_at=30000, cls="in"))
                    elif p.get("type") == "image_path" and first:
                        H.append('<div class="lab in">INPUT: picture attached to the task (it came with the design; the model sees this image)</div>'
                                 + img(p["path"], os.path.basename(p["path"]), maxpx=max(MAXPX, 1500)))
                    elif p.get("type") == "image_path":
                        H.append('<div class="lab in">INPUT: the picture a tool returned (render or view_schematic; the model sees this image)</div>' + img(p["path"], os.path.basename(p["path"])))
                continue
            H.append(block("INPUT: the task" if first else "INPUT: message from the flow (a reminder or a nudge)", c or "", long_at=30000 if first else 900, cls="in"))
            continue
        if m["role"] == "assistant":
            n_call += 1
            ct = times[0].get(_reply_key(role, stage, m)) if times else None
            when, t_next = "", None
            if ct:
                when = (f' <span class="dim">· reply at {_clock(ct["t"])} after {ct["seconds"]:.1f} s · {ct["in"]:,} tokens in '
                        f'({ct["cached"]:,} cached), {ct["out"]:,} out</span>')
                t_next = ct["t"]
                t_first = ct["t"] - ct["seconds"] if t_first is None else t_first
                t_last = ct["t"]
            H.append(f'<div class="turn"><div class="turnhead">Model call {n_call}{when}</div>')
            if m.get("reasoning"):
                H.append(fold(f'<span class="lab out">OUTPUT: reasoning</span> <span class="dim">({len(m["reasoning"]):,} characters)</span>', pre(m["reasoning"], "think"), cls="out"))
            if (m.get("content") or "").strip():
                H.append('<div class="lab out">OUTPUT: text</div>' + pre(m["content"], "out"))
            for tc in m.get("tool_calls") or []:
                fn, args = tc["function"]["name"], tc["function"].get("arguments") or "{}"
                H.append(f'<div class="call"><div class="lab out">OUTPUT: tool call <code>{E(fn)}</code></div>' + pre(pretty(args), "out"))
                r = results.get(tc["id"])
                tt = tool_seconds(times, role, stage, fn, args, t_next) if t_next is not None else None
                took = ""
                if tt:
                    took = f' <span class="dim">(the engine took {tt["seconds"]:.1f} s)</span>' if tt["seconds"] >= 0.05 else ""
                    t_next, t_last = tt["t"], max(t_last, tt["t"])
                if r is not None:
                    txt = pretty(r.get("content") or "")
                    ok = '"ok": false' not in txt[:200]
                    H.append(block(f'INPUT: result of <code>{E(fn)}</code>' + ("" if ok else ' <span class="bad">(refused / error)</span>') + took, txt, long_at=1400, cls="in"))
                for t in trace.get(tc["id"], []):
                    H.append(img(t["image"], f'layout right after {fn} ({t["shows"]})'))
                H.append("</div>")
            H.append("</div>")
    if t_first is not None:
        H.insert(i_time, f'<p class="dim">Time: from {_clock(t_first)} to {_clock(t_last)} ({t_last - t_first:.0f} s).</p>')
    H.append("</section>")
    return "\n".join(H)


def compaction_html(st):
    """The rounds of the compaction step (from the run record): what the engine offered, what the worker's round measured."""
    H = []
    a, b = st.get("start") or {}, st.get("end") or {}
    if st.get("boxes_shrunk_to_content"):
        H.append('<div class="round">Boxes that were larger than their content were shrunk to it first: '
                 + E(", ".join(f"{x['component']} ({x['box_before']['w']} x {x['box_before']['h']} -> {x['box']['w']} x {x['box']['h']} um)" for x in st["boxes_shrunk_to_content"])) + ".</div>")
    for r in st.get("rounds") or []:
        bf, af = r.get("before") or {}, r.get("after") or {}
        res = "kept" if r.get("kept") else ("the worker changed nothing" if r.get("nothing_changed") else "put back")
        H.append(f'<div class="round"><b>Round {r.get("round")}</b>: the engine offered {len(r.get("options_offered") or [])} measured move option(s) '
                 f'(search {r.get("search_seconds")} s); worker {r.get("worker_steps")} model calls, ended with <code>{E(str(r.get("worker_ended")))}</code>, {r.get("seconds")} s. '
                 f'Outline {bf.get("width_um")} x {bf.get("height_um")} um = {bf.get("area_um2")} um2 ({round(100 * (bf.get("utilization") or 0))} % occupied) &rarr; '
                 f'{af.get("width_um")} x {af.get("height_um")} um = {af.get("area_um2")} um2 ({round(100 * (af.get("utilization") or 0))} % occupied), '
                 f'<b>{r.get("area_change_pct")} %</b>; estimated wire {bf.get("wirelength_estimate_um")} &rarr; {af.get("wirelength_estimate_um")} um. '
                 + (f'Reshaped: {E(str(r.get("reshaped")))}. ' if r.get("reshaped") else "")
                 + (f'New hard failures: {E(str(r.get("new_hard_failures")))} {E(str(r.get("new_placement_failures") or ""))}. ' if r.get("new_hard_failures") or r.get("new_placement_failures") else "")
                 + f'Result: <b class="st-{"PASS" if r.get("kept") else "FAIL"}">{res}</b>.')
        if r.get("options_offered"):
            H.append('<table class="tools"><tr><th>Option</th><th>Moves (component: from &rarr; to, new shape)</th><th>Area (um2)</th><th>Change</th><th>Estimated wire (um)</th></tr>'
                     + "".join(f'<tr><td>{o.get("option")}</td><td>' + E("; ".join(f"{m['component']}: ({m['from'][0]}, {m['from'][1]}) -> ({m['to'][0]}, {m['to'][1]})"
                                                                                + (f" as {m['new_shape']}" if m.get("new_shape") else "") for m in o.get("moves") or []))
                               + f'</td><td>{o.get("area_um2")}</td><td>{o.get("area_change_pct")} %</td><td>{o.get("wirelength_estimate_um")}</td></tr>' for o in r["options_offered"]) + "</table>")
        H.append("</div>")
    H.append(f'<div class="round">The step ended: <b>{E(str(st.get("ended")))}</b>. Outline at its start {a.get("area_um2")} um2 ({round(100 * (a.get("utilization") or 0))} % occupied), '
             f'at its end {b.get("area_um2")} um2 ({round(100 * (b.get("utilization") or 0))} % occupied)'
             + (f': <b>{st.get("area_change_pct")} %</b>' if st.get("area_change_pct") is not None else "") + f'; {st.get("kept_rounds", 0)} round(s) kept.</div>')
    return "\n".join(H)


def moves_html(mv):
    """The round for placement moves after the routing loop (record of stages.routing.placement_moves)."""
    if not mv or not mv.get("budget"):
        return ""
    H = ['<div class="lab">Optimisation round (after the review rounds)</div>',
         '<p class="intro">Three measured causes open this round: a net is long because its components stand apart and the engine finds a move that brings '
         'them together; a move of a single component makes the outline smaller; or wires outside the outline of the components add a tenth or more to '
         'it (a detour around everything, columns outside the channel). The worker may then move components (the wires of the nets on a moved '
         'component are removed and routed again) and route the named nets inside the outline. Kept only if DRC, LVS and connectivity stay clean, '
         'no more hard rules fail than before, and the routed outline, the long nets or all wire are measurably smaller; otherwise the routed layout '
         'from before is put back. The episode is the one tagged <code>moves_r1</code> above.</p>']
    for r in mv.get("rounds") or []:
        bf, af = r.get("before") or {}, r.get("after") or {}
        res = "kept" if r.get("kept") else ("the worker moved nothing" if r.get("nothing_changed") else "put back")
        H.append(f'<div class="round"><b>Optimisation round {r.get("round")}</b>: nets long because of the placement: '
                 + E(", ".join(f"{x['net']} ({x['routed_um']} um routed, components {x['spread_um']} um apart)" for x in r.get("long_nets") or []) or "none")
                 + f'; {r.get("wire_options")} wire option(s), {r.get("area_options")} area option(s). '
                 + ((f'Wires outside the components add {r["wires_outside_the_components"].get("growth_pct")} % to their outline ('
                     + E("; ".join(f"{sd['side']}: {sd['beyond_um']} um, nets {sorted({x['net'] for x in sd['nets']})}" for sd in r["wires_outside_the_components"].get("sides") or [])) + '). ')
                    if r.get("wires_outside_the_components") else "")
                 + f'Worker {r.get("worker_steps")} model calls, {r.get("seconds")} s. '
                 f'Long nets {r.get("long_nets_um", ["-", "-"])[0]} &rarr; {r.get("long_nets_um", ["-", "-"])[1]} um, all wire {bf.get("wire_um")} &rarr; {af.get("wire_um")} um, '
                 f'routed outline {bf.get("area_um2")} &rarr; {af.get("area_um2")} um2; hard rules failing {E(str(bf.get("hard_rules_failing")))} &rarr; {E(str(af.get("hard_rules_failing")))}. '
                 + (f'Moved: {E(str(r.get("moved")))}. ' if r.get("moved") else "")
                 + f'Result: <b class="st-{"PASS" if r.get("kept") else "FAIL"}">{res}</b>.</div>')
    H.append(f'<div class="round">Ended: {E(str(mv.get("ended") or mv.get("error")))}.</div>')
    return "\n".join(H)


def rounds_html(st):
    """Gate and review of every round of a stage (from the run record)."""
    H = []
    for r in st.get("rounds") or []:
        g, rv = r.get("gate") or {}, r.get("review") or ({"verdict": r.get("verdict"), "issues": r.get("issues")} if "verdict" in r else {})
        H.append(f'<div class="round"><b>Round {r.get("round")}</b>: worker {r.get("worker_steps")} model calls in {r.get("worker_seconds")} s, ended with '
                 f'<code>{E(str(r.get("worker_ended")))}</code>. Rule gate <b class="st-{E(str(g.get("gate")))}">{E(str(g.get("gate")))}</b> '
                 f'(hard failures {E(str(g.get("hard_failures")))}, warnings {E(str(g.get("soft_warnings")))}). Reviewer verdict '
                 f'<b class="st-{E(str(rv.get("verdict")))}">{E(str(rv.get("verdict")))}</b>. Round passed: <b>{r.get("passed")}</b>.')
        if r.get("candidates"):                                # the floorplan stage with several workers at once
            cs = r["candidates"]
            H.append(f'<div class="lab">The {len(cs)} workers of this round ran at the same time ({r.get("round_seconds")} s for the round, '
                     f'{r.get("sum_of_candidate_seconds")} s of worker time). '
                     + (f'The floorplan of worker {r.get("taken")} was put in place and reviewed.' if r.get("taken") else
                        'None made a floorplan better than the one in place; its review stands.') + '</div>'
                     '<table class="tools"><tr><th>Worker</th><th>Model calls</th><th>Seconds</th><th>Ended with</th><th>Hard rules failing</th><th>Warnings</th>'
                     '<th>Outline (um)</th><th>Area with channel (um2)</th><th>What it says it did</th></tr>'
                     + "".join(f'<tr><td>{c.get("k")}{" <b>(taken)</b>" if c.get("k") == r.get("taken") else ""}</td><td>{c.get("steps")}</td><td>{c.get("seconds")}</td>'
                               f'<td><code>{E(str(c.get("ended") or c.get("error")))[:60]}</code></td><td>{E(str(c.get("hard_failures")))}</td><td>{E(str(c.get("soft_warnings")))}</td>'
                               f'<td>{(c.get("metrics") or {}).get("width_um")} x {(c.get("metrics") or {}).get("height_um")}</td><td>{(c.get("cost_raw") or {}).get("area_um2")}</td>'
                               f'<td>{E(str(c.get("summary") or ""))[:400]}</td></tr>' for c in cs) + "</table>")
        if rv.get("issues"):
            H.append("<ul>" + "".join(f'<li><b>{E(str(it.get("rule_id") or ""))}</b> {E(str(it.get("object") or ""))}: {E(str(it.get("problem") or ""))} '
                                      f'<span class="dim">Fix: {E(str(it.get("fix") or ""))}</span></li>' for it in rv["issues"]) + "</ul>")
        H.append("</div>")
    if st.get("remaining_issues"):
        H.append('<div class="lab">Rules still failing or warning when the stage ended</div>' + rules_table(st["remaining_issues"]))
    return "\n".join(H)


def sim_table(ps):
    V = (ps or {}).get("views") or {}
    sch = V.get("sch") or {}
    if not sch:
        return "<p>No simulation result.</p>"
    T = (ps or {}).get("targets") or {}
    tg = {t["metric"]: t["target"] for t in T.get("sch", [])}
    ok = lambda v, m: next((t["pass"] for t in T.get(v, []) if t["metric"] == m), None)
    cell = lambda v, m: "-" if not isinstance((V.get(v) or {}).get(m), (int, float)) else f'{V[v][m]:.4g}' + ("" if ok(v, m) is None else (" ✓" if ok(v, m) else ' <b class="bad">✗</b>'))
    out = ['<table class="rules"><tr><th>Metric</th><th>Target</th><th>Schematic</th><th>Extracted C</th><th>Extracted R+C</th></tr>']
    for m, v in sch.items():
        if isinstance(v, (int, float)) and m != "runtime_s":
            out.append(f"<tr><td>{E(m)}</td><td>{E(str(tg.get(m, '')))}</td><td>{cell('sch', m)}</td><td>{cell('pex', m)}</td><td>{cell('rc', m)}</td></tr>")
    extra = [t for t in T.get("sch", []) if t["metric"] not in sch]
    for t in extra:
        row = [f"{x['value']:.4g} " + ("✓" if x["pass"] else "✗") if x else "-" for x in (next((y for y in T.get(v, []) if y["metric"] == t["metric"]), None) for v in ("sch", "pex", "rc"))]
        out.append(f"<tr><td>{E(t['metric'])}</td><td>{E(str(t['target']))}</td><td>{row[0]}</td><td>{row[1]}</td><td>{row[2]}</td></tr>")
    return "\n".join(out) + "</table>"


def run_html(run, level=2, prefix="", toc=None, chain=True, stages=("analysis", "floorplan", "placement", "compaction", "routing")):
    """The stages of one run folder (also used for the debugger's run inside the run)."""
    rec = json.load(open(os.path.join(run, "run_record.json")))
    eps = [json.load(open(f)) | {"_file": os.path.basename(f)} for f in sorted(glob.glob(os.path.join(run, "episodes", "*.json")))]
    trace = {}
    tf = os.path.join(run, "trace", "index.jsonl")
    if os.path.exists(tf):
        for l in open(tf):
            t = json.loads(l)
            trace.setdefault(t["call_id"], []).append(t)
    # a run that went on from an earlier run: the stages it took over (and the earlier routing attempt) are shown from that run
    rf = rec.get("resumed_from") or {}
    prev = rf.get("run_dir") if chain and rf.get("run_dir") and os.path.isdir(os.path.join(rf["run_dir"], "episodes")) else None
    prev_eps = []
    if prev:
        prev_eps = [json.load(open(f)) | {"_prev": True} for f in sorted(glob.glob(os.path.join(prev, "episodes", "*.json")))]
        pt = os.path.join(prev, "trace", "index.jsonl")
        if os.path.exists(pt):
            for l in open(pt):
                t = json.loads(l)
                trace.setdefault(t["call_id"], []).append(t)
        prev_rec = json.load(open(os.path.join(prev, "run_record.json")))
    usage = {}
    for lf in ([os.path.join(prev, "llm_calls.jsonl")] if prev else []) + [os.path.join(run, "llm_calls.jsonl")]:
      if os.path.exists(lf):
        for l in open(lf):
            try:
                d = json.loads(l)
            except Exception:
                continue
            u = usage.setdefault(d.get("stage"), {"calls": 0, "tokens": 0, "seconds": 0.0})
            u["calls"] += 1
            u["tokens"] += (d.get("usage") or {}).get("prompt_tokens", 0) + (d.get("usage") or {}).get("completion_tokens", 0)
            u["seconds"] += d.get("seconds") or 0
    H, shown = [], {}
    times = load_times(run, load_times(prev) if prev else None)
    # a debugger round that was adopted put ITS stage results into this run's record: the first pass is then told from the event log
    adopted = any(r.get("result") == "adopted" for k in ("target_debug", "area_debug") for r in ((rec.get("stages") or {}).get(k) or {}).get("rounds", []))
    first = rec.get("stages_first_pass") or {}
    events = []
    if adopted and os.path.exists(os.path.join(run, "events.jsonl")):
        for l in open(os.path.join(run, "events.jsonl")):
            try:
                events.append(json.loads(l))
            except Exception:
                pass

    def ev_rounds(stage, scope=None):
        rs = [e for e in events if e.get("event") == "round" and e.get("stage") == stage and e.get("scope") == scope]
        out = [f'<div class="round"><b>Round {e.get("round")}</b> (ended at {_clock(e["t"])}): rule gate <b class="st-{E(str(e.get("gate")))}">{E(str(e.get("gate")))}</b>, '
               f'reviewer verdict <b class="st-{E(str(e.get("verdict")))}">{E(str(e.get("verdict")))}</b>. Round passed: <b>{e.get("passed")}</b>.</div>' for e in rs]
        for e in events:
            if e.get("stage") == stage and e.get("scope") == scope and e.get("event") in ("stalled", "rollback", "limit_reached"):
                what = {"stalled": f"two rounds in a row improved nothing; best round {e.get('best_round')}", "rollback": f"the layout went back to round {e.get('to_round')}",
                        "limit_reached": f"the stage ended with rules still open: {', '.join(map(str, e.get('remaining') or []))}"}[e["event"]]
                out.append(f'<div class="round">At {_clock(e["t"])}: {E(what)}.</div>')
        return "\n".join(out)
    hN = lambda n, text, anchor: f'<h{n} id="{anchor}">{text}</h{n}>'
    taken = (rec.get("resumed_from") or {}).get("stages_taken_over") or []
    for stage in stages:
        st = rec.get("stages", {}).get(stage)
        from_events = adopted and stage != "analysis" and stage not in first
        if adopted and stage in first:
            st = first[stage]
        mine = [e for e in eps if e["stage"] == stage]
        if not mine and st is None:
            continue
        a = f"{prefix}{stage}"
        u = usage.get(stage, {})
        H.append(hN(level, f"Stage: {stage}", a))
        if toc is not None:
            toc.append((level, a, f"Stage: {stage}"))
        earlier = [e for e in prev_eps if e["stage"] == stage] if prev else []
        if stage in taken and not mine and not earlier:
            H.append(f"<p>Taken over unchanged from the earlier run (<code>{E(os.path.relpath(rf.get('run_dir', ''), ROOT))}</code>): not done again here.</p>")
            continue
        H.append(f'<p class="intro">{STAGE_INTRO.get(stage, "")}</p>')
        if earlier:
            H.append(f'<p class="intro"><b>Two runs.</b> ' + ("This stage was done in " if not mine else "The first attempt at this stage was made in ")
                     + f'<code>{E(os.path.relpath(prev, ROOT))}</code>' + ("; the run shown on this page took its result over unchanged." if not mine else
                       f', which stopped with rules still failing. The run <code>{E(os.path.relpath(run, ROOT))}</code> then went on from the wires already drawn. '
                       'Both are shown, the first attempt first.') + "</p>")
            if not mine:
                st = prev_rec.get("stages", {}).get(stage) or st
            mine = earlier + mine
        if u:
            H.append(f'<p class="dim">This stage: {u["calls"]} model calls, {u["tokens"] / 1e6:.2f} M tokens, {u["seconds"]:.0f} s of model time.</p>')
        used, desc = {}, {}
        for e in mine:
            for t in e["tools"]:
                desc[t["function"]["name"]] = t["function"].get("description", "")
            for m in e["messages"]:
                for tc in (m.get("tool_calls") or []) if m["role"] == "assistant" else []:
                    key = (tc["function"]["name"], e["role"])
                    used[key] = used.get(key, 0) + 1
        if used:
            names = sorted({n for n, _ in used}, key=lambda n: -(used.get((n, "worker"), 0) + used.get((n, "reviewer"), 0)))
            H.append(fold('<span class="lab">The tools used in this stage, most used first</span> <span class="dim">(how often by the worker / the reviewer, and what each does)</span>',
                          '<table class="tools"><tr><th>Tool</th><th>Worker</th><th>Reviewer</th><th>What it does (the description the model gets)</th></tr>'
                          + "".join(f'<tr><td><code>{E(n)}</code></td><td>{used.get((n, "worker"), 0)}</td><td>{used.get((n, "reviewer"), 0)}</td><td>{E(desc.get(n, ""))}</td></tr>' for n in names)
                          + "</table>", open_=True))
        if stage == "placement":
            comps = []
            for e in mine:
                c = re.sub(r"_r\d+$", "", e["tag"])
                if c not in comps:
                    comps.append(c)
            for c in comps:
                ac = f"{a}-{c}"
                H.append(hN(level + 1, f"Component {E(c)}", ac))
                if toc is not None:
                    toc.append((level + 1, ac, f"Component {c}"))
                for k, e in enumerate(x for x in mine if re.sub(r"_r\d+$", "", x["tag"]) == c):
                    H.append(episode_html(e, trace, f"{ac}-{e['role']}-{k}", shown, times))
                cs = ((st or {}).get("components") or {}).get(c)
                if from_events:
                    H.append(ev_rounds(stage, c))
                elif cs:
                    H.append(rounds_html(cs))
        else:
            cut = False
            for k, e in enumerate(mine):
                if earlier and not e.get("_prev") and not cut:           # between the first attempt and the continuation
                    cut = True
                    ps_ = prev_rec.get("stages", {}).get(stage)
                    if isinstance(ps_, dict):
                        H.append('<div class="lab">How the first attempt ended</div>' + rounds_html(ps_))
                    H.append(f'<h{level + 1} id="{a}-continued">The routing continued (second run)</h{level + 1}>')
                    if toc is not None:
                        toc.append((level + 1, f"{a}-continued", "The routing continued"))
                H.append(episode_html(e, trace, f"{a}-{e['role']}-{k}", shown, times))
            if stage == "analysis" and isinstance(st, dict):
                H.append(fold('<span class="lab">Result of the analysis (what the later stages work from)</span>', pre(pretty(st, 20000))))
            elif stage == "compaction" and isinstance(st, dict):
                H.append(compaction_html(st))
            elif from_events:
                H.append(ev_rounds(stage))
            elif isinstance(st, dict):
                H.append(rounds_html(st))
                if stage == "routing":
                    H.append(moves_html(st.get("placement_moves")))
        snap = sorted(glob.glob(os.path.join(run, "snapshots", f"*_{stage}_done.json")))
    return rec, "\n".join(H)


STAGE_NAMES = {"verification": "sign-off (DRC, LVS, extraction, simulation)"}


def time_html(run, rec, rounds=(), prefix="", clock=True):
    """Where the time of one run folder went (from its events.jsonl): per stage, per review round, per tool.
    rounds: [(label, anchor, record of a debugger round)] done after the first sign-off, whose time is part of the run's wall clock."""
    f = os.path.join(run, "events.jsonl")
    if not os.path.exists(f):
        return ""
    ev = []
    for l in open(f):
        try:
            ev.append(json.loads(l))
        except Exception:
            pass
    if not ev:
        return ""
    total = float(rec.get("wall_clock_s") or ev[-1]["t"])
    later = sum(float(r.get("seconds") or 0) for _, _, r in rounds)
    starts = []                                                      # the stages in the order they began
    for e in ev:
        if e.get("event") == "stage" and e.get("component") is None and e.get("scope") is None and e["stage"] not in [x[0] for x in starts]:
            starts.append((e["stage"], e["t"]))
    main_end = max(total - later, starts[-1][1] if starts else 0.0)
    st = {}
    for e in ev:
        if e.get("event") == "llm":
            u = st.setdefault(e.get("stage"), {})
            u["calls"] = u.get("calls", 0) + 1
            u["model_s"] = u.get("model_s", 0.0) + (e.get("seconds") or 0)
            u["tokens"] = u.get("tokens", 0) + (e.get("prompt_tokens") or 0) + (e.get("completion_tokens") or 0)
        elif e.get("event") == "tool":
            u = st.setdefault(e.get("stage"), {})
            u["tools"] = u.get("tools", 0) + 1
            u["tool_s"] = u.get("tool_s", 0.0) + (e.get("seconds") or 0)
    H = []
    if clock and rec.get("started"):
        try:
            import datetime
            t0 = datetime.datetime.strptime(rec["started"], "%Y%m%d_%H%M%S")
            H.append(f"<p>Started {t0:%Y-%m-%d %H:%M:%S}, ended {t0 + datetime.timedelta(seconds=total):%H:%M:%S}: <b>{_clock(total)}</b> "
                     f"({total:.0f} s) of wall clock.</p>")
        except Exception:
            pass
    pct = lambda x: f"{100 * x / total:.0f} %" if total else "-"
    rows = []
    for i, (stg, t0) in enumerate(starts):
        t1 = starts[i + 1][1] if i + 1 < len(starts) else main_end
        u = st.get(stg, {})
        nr = sum(1 for e in ev if e.get("event") == "round" and e.get("stage") == stg) or ""
        a = "signoff" if stg == "verification" else stg
        rows.append(f"<tr><td><a href='#{prefix}{a}'>{E(STAGE_NAMES.get(stg, stg))}</a></td><td>{_clock(t0)}</td><td><b>{_clock(t1 - t0)}</b> ({t1 - t0:.0f} s)</td>"
                    f"<td>{pct(t1 - t0)}</td><td>{nr}</td><td>{u.get('calls', '')}</td><td>{u.get('model_s', 0):.0f} s</td><td>{u.get('tools', '')}</td>"
                    f"<td>{u.get('tool_s', 0):.0f} s</td><td>{u.get('tokens', 0) / 1e6:.2f} M</td></tr>")
    t = main_end
    for label, anchor, r in rounds:
        sec = float(r.get("seconds") or 0)
        rows.append(f"<tr><td><a href='#{anchor}'>{E(label)}</a> <span class='dim'>({E(str(r.get('result', '')))})</span></td><td>{_clock(t)}</td>"
                    f"<td><b>{_clock(sec)}</b> ({sec:.0f} s)</td><td>{pct(sec)}</td><td colspan='6' class='dim'>a run of its own: its stages are timed in its section</td></tr>")
        t += sec
    rows.append(f"<tr><td><b>whole run</b></td><td>0:00</td><td><b>{_clock(total)}</b> ({total:.0f} s)</td><td>100 %</td><td></td>"
                f"<td>{sum(u.get('calls', 0) for u in st.values())}</td><td>{sum(u.get('model_s', 0) for u in st.values()):.0f} s</td>"
                f"<td>{sum(u.get('tools', 0) for u in st.values())}</td><td>{sum(u.get('tool_s', 0) for u in st.values()):.0f} s</td>"
                f"<td>{sum(u.get('tokens', 0) for u in st.values()) / 1e6:.2f} M</td></tr>")
    H.append('<table class="rules"><tr><th>Part of the run</th><th>Began at</th><th>Wall clock</th><th>Share</th><th>Review rounds</th><th>Model calls</th>'
             '<th>Model time</th><th>Tool calls</th><th>Tool time</th><th>Tokens</th></tr>' + "".join(rows) + "</table>")
    H.append('<p class="dim">Times are counted from the start of the run (inside a debugger round: from the start of that round). Model time is the time '
             'spent waiting for the model, tool time the time the engine took to carry out the calls (drawing, routing, DRC, LVS, extraction, simulation). '
             'In the placement stage several components are worked on at once, so the two can add up to more than the wall clock; what is left of a stage '
             'is the rule gate, the snapshots and the pictures saved after every step. The totals in the last row count this run folder only.</p>')
    # every review round
    last, rr = {}, []
    for e in ev:
        if e.get("event") == "stage":
            last.setdefault((e["stage"], e.get("scope")), e["t"])
        elif e.get("event") == "round":
            k = (e["stage"], e.get("scope"))
            b = last.get(k, last.get((e["stage"], None), 0.0))
            rr.append(f"<tr class='st-{'PASS' if e.get('passed') else 'FAIL'}'><td>{E(e['stage'])}{(' / ' + E(str(e['scope']))) if e.get('scope') else ''}</td><td>{e.get('round')}</td>"
                      f"<td>{'passed' if e.get('passed') else 'not passed'}</td><td>{_clock(b)}</td><td>{_clock(e['t'])}</td><td>{e['t'] - b:.0f} s</td>"
                      f"<td>{E(str(e.get('gate')))}</td><td>{E(str(e.get('verdict')))}</td></tr>")
            last[k] = e["t"]
    if rr:
        H.append(fold(f'<span class="lab">Every review round with its time</span> <span class="dim">({len(rr)} rounds: worker episode, rule gate, reviewer episode)</span>',
                      '<table class="rules"><tr><th>Stage / component</th><th>Round</th><th>Result</th><th>Began</th><th>Ended</th><th>Lasted</th><th>Rule gate</th>'
                      '<th>Reviewer</th></tr>' + "".join(rr) + "</table>", open_=len(rr) <= 24))
    # the tools by time
    tl = {}
    for e in ev:
        if e.get("event") == "tool":
            u = tl.setdefault(e.get("tool"), [0, 0.0, 0.0])
            u[0] += 1
            u[1] += e.get("seconds") or 0
            u[2] = max(u[2], e.get("seconds") or 0)
    top = sorted(tl.items(), key=lambda kv: -kv[1][1])[:15]
    if top:
        H.append(fold('<span class="lab">The tools that took the most time</span> <span class="dim">(calls, total, mean, longest call)</span>',
                      '<table class="rules"><tr><th>Tool</th><th>Calls</th><th>Total</th><th>Mean</th><th>Longest call</th></tr>'
                      + "".join(f"<tr><td><code>{E(str(k))}</code></td><td>{v[0]}</td><td>{v[1]:.0f} s</td><td>{v[1] / v[0]:.1f} s</td><td>{v[2]:.1f} s</td></tr>" for k, v in top)
                      + "</table>"))
    return "\n".join(H)



CSS = """
:root{--bg:#fbfbf9;--fg:#1c1d1f;--dim:#666b73;--line:#d9dbdf;--in:#eef4fb;--inb:#9bbbe0;--out:#f3f7ee;--outb:#a9c98e;--think:#faf6ea;--bad:#b3261e;--ok:#1d6b34;--card:#fff}
@media (prefers-color-scheme: dark){:root:not([data-theme="light"]){--bg:#16181b;--fg:#e6e7e9;--dim:#9aa0a8;--line:#353940;--in:#1b2634;--inb:#3d5f88;--out:#1d2a1c;--outb:#4d7040;--think:#2a2618;--bad:#ff8a80;--ok:#7fd69a;--card:#1d2024}}
:root[data-theme="dark"]{--bg:#16181b;--fg:#e6e7e9;--dim:#9aa0a8;--line:#353940;--in:#1b2634;--inb:#3d5f88;--out:#1d2a1c;--outb:#4d7040;--think:#2a2618;--bad:#ff8a80;--ok:#7fd69a;--card:#1d2024}
*{box-sizing:border-box}body{margin:0;background:var(--bg);color:var(--fg);font:15px/1.5 system-ui,-apple-system,Segoe UI,Roboto,sans-serif}
#wrap{display:flex;gap:24px;max-width:1500px;margin:0 auto;padding:0 16px}
nav{position:sticky;top:0;align-self:flex-start;width:270px;max-height:100vh;overflow:auto;padding:16px 0;font-size:13px;flex:none}
nav a{display:block;color:var(--fg);text-decoration:none;padding:2px 0}nav a:hover{text-decoration:underline}nav .l3{padding-left:14px;color:var(--dim)}nav .l4{padding-left:28px;color:var(--dim)}
main{flex:1;min-width:0;padding:16px 0 80px}
h1{font-size:26px;margin:8px 0 4px}h2{font-size:21px;margin:38px 0 8px;padding-top:10px;border-top:2px solid var(--line)}h3{font-size:17px;margin:26px 0 6px}h4{font-size:15px;margin:0 0 4px}
p{margin:6px 0}.dim{color:var(--dim);font-weight:400}.intro{max-width:95ch}.bad{color:var(--bad)}
pre{margin:4px 0 10px;padding:8px 10px;border:1px solid var(--line);border-radius:6px;background:var(--card);overflow:auto;max-height:520px;font:12.5px/1.45 ui-monospace,SFMono-Regular,Menlo,Consolas,monospace;white-space:pre-wrap;word-break:break-word}
pre.in{background:var(--in);border-color:var(--inb)}pre.out{background:var(--out);border-color:var(--outb)}pre.think{background:var(--think)}
code{font:12.5px ui-monospace,SFMono-Regular,Menlo,Consolas,monospace}
.lab{font-size:12px;font-weight:700;letter-spacing:.03em;margin-top:8px}.lab.in{color:#2c5d93}.lab.out{color:#3f6b22}
@media (prefers-color-scheme: dark){:root:not([data-theme="light"]) .lab.in{color:#8fb8ea}:root:not([data-theme="light"]) .lab.out{color:#a8d48a}}
details{margin:4px 0 8px}summary{cursor:pointer}details>pre,details>table{margin-top:6px}
.episode{border:1px solid var(--line);border-left:5px solid var(--inb);border-radius:8px;padding:12px 14px;margin:14px 0;background:var(--card)}
.episode.reviewer{border-left-color:#c79a3a}
.turn{border-top:1px dashed var(--line);margin-top:12px;padding-top:6px}.turnhead{font-weight:700;color:var(--dim);font-size:13px}
.call{margin:6px 0 6px 14px;padding-left:10px;border-left:3px solid var(--outb)}
figure{margin:8px 0 14px}figure img{max-width:100%;height:auto;border:1px solid var(--line);border-radius:4px;background:#fff}figcaption{font-size:12px;color:var(--dim)}
table{border-collapse:collapse;font-size:13px;margin:6px 0 12px;display:block;overflow:auto;max-width:100%}th,td{border:1px solid var(--line);padding:4px 7px;text-align:left;vertical-align:top}th{background:var(--card)}
.st-FAIL,.st-False{color:var(--bad)}.st-PASS,.st-True{color:var(--ok)}tr.st-FAIL td:nth-child(3){color:var(--bad)}tr.st-PASS td:nth-child(3){color:var(--ok)}tr.st-WARN td:nth-child(3){color:#a86a00}
.round{border:1px solid var(--line);border-radius:6px;padding:8px 10px;margin:8px 0;background:var(--card)}
.flow{display:flex;flex-wrap:wrap;gap:6px;align-items:center;margin:10px 0}.flow div{border:1px solid var(--line);border-radius:6px;padding:6px 10px;background:var(--card);font-size:13px}.flow span{color:var(--dim)}
.missing{color:var(--dim);font-style:italic}
@media (max-width:900px){#wrap{display:block}nav{position:static;width:auto;max-height:none}}
"""


def page(title, sub, nav, parts):
    return f"""<!doctype html><html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>{E(title)}</title><style>{CSS}</style></head><body><div id="wrap"><nav>{nav}</nav>
<main><h1>{title}</h1><p class="dim">{sub}</p>{chr(10).join(parts)}</main></div></body></html>"""


def digital_html(run, rec, toc):
    """Section of a hierarchical page: the sub-circuits this run built by synthesis and place-and-route (apr_state.json)."""
    import subprocess, tempfile
    st = os.path.join(run, "apr_state.json")
    if not os.path.exists(st):
        return ""
    ap = (json.load(open(st)) or {}).get("apr") or {}
    if not ap:
        return ""
    name = rec["design"]
    toc.append((2, "digital", "Digital parts by synthesis"))
    P = ['<h2 id="digital">Digital parts: synthesis and place-and-route</h2>']
    P.append("""<p class="intro">Plain clocked logic at modest speed (a divider, a deserializer, a decoder) is not drawn transistor by transistor.
In the architecture stage the worker asks <code>digital_candidates</code> which sub-circuits of the hierarchy qualify (only logic gates, one supply,
no matched or analog device; phase detectors, prescalers, comparators and clock generators stay custom). For a candidate it calls
<code>synthesize_block</code> with a <b>Verilog template</b> from <code>skills/digital/templates</code>, the template's parameters, and the
<b>connection</b>: which port goes to which net of the design. The tool refuses a connection that leaves a net open, puts a clock on a data
input, or drives a net twice. Then everything is deterministic:</p>
<div class="flow"><div>1. yosys<br><span>template &rarr; sky130 standard cells</span></div>&rarr;<div>2. OpenROAD<br><span>floorplan, placement, routing on met1 / met2</span></div>&rarr;
<div>3. Magic<br><span>DRC of the block</span></div>&rarr;<div>4. netgen<br><span>LVS against the cells as transistors</span></div>&rarr;
<div>5. design<br><span>the hand-drawn transistors are replaced by the cells' transistors</span></div>&rarr;
<div>6. top level<br><span>one more block: pins are met3 columns, own supply, p-tap ring</span></div></div>
<p class="intro">From then on the block is treated like every other block: it is placed in the floorplan, it can be rebuilt in another outline
(<code>reshape_block</code>), its pins are moved along its edge to where their nets go (<code>align_block_pins</code>), and the LVS of the whole
design covers its transistors. It counts as a noisy block for the floorplan rules. What this does <b>not</b> prove: that the template's function
equals the function of the hand-drawn sub-circuit. The connection check and the top-level simulation are the only evidence for that.</p>""")
    idx = {t["name"]: t for t in (json.load(open(os.path.join(ROOT, "skills", "digital", "index.json"))) if os.path.exists(os.path.join(ROOT, "skills", "digital", "index.json")) else [])}
    calls = []
    tc = os.path.join(run, "tool_calls.jsonl")
    if os.path.exists(tc):
        for l in open(tc):
            if '"synthesize_block"' in l:
                try:
                    calls.append(json.loads(l))
                except Exception:
                    pass
    events = []
    if os.path.exists(os.path.join(run, "events.jsonl")):
        for l in open(os.path.join(run, "events.jsonl")):
            if '"apr_' in l or '"synthesized_block"' in l or '"block_reshape"' in l:
                try:
                    events.append(json.loads(l))
                except Exception:
                    pass
    for k, v in ap.items():
        m = v.get("macro") or {}
        t = idx.get(v.get("template"), {})
        P.append(f'<h3 id="digital_{E(k)}">Block {E(k)}: template <code>{E(str(v.get("template")))}</code></h3>')
        toc.append((3, f"digital_{k}", f"Block {k}"))
        mine = calls if len(ap) == 1 else [c for c in calls if (c.get("args") or {}).get("instance") in (v.get("instance"), k)]
        isok = lambda c: (c.get("result") or {}).get("ok") is True
        first = next((i for i, c in enumerate(mine) if isok(c)), None)
        before, after = (mine[:first], mine[first + 1:]) if first is not None else (mine, [])
        bad = before
        calls_text = (f"{len(mine)} call(s) to <code>synthesize_block</code>. Call {first + 1} built the block"
                      + (f"; the {len(before)} before it were refused with a reason (below)" if before else " (the first one)")
                      + (f". After that the agent called the tool {len(after)} more time(s) for a block that was already built "
                         f"(different spellings of the instance name, or the same call again); all were refused and changed nothing" if after else ".")
                      ) if first is not None else f"{len(mine)} call(s), none accepted"
        tm = m.get("timing") or {}
        rows = [("What the template replaces", E(str(t.get("replaces", "-")))),
                ("Parameters", E(json.dumps(v.get("params") or {}))),
                ("Connection (template port &rarr; net of the design)", E(", ".join(f"{a} -> {b}" for a, b in (v.get("ports") or {}).items()))),
                ("Inputs tied to a constant", E(json.dumps(v.get("tie") or {}))),
                ("Supply", E(", ".join(f"{a} -> {b}" for a, b in (v.get("pin_nets") or {}).items() if a in ("VPWR", "VGND")))),
                ("Transistors", f"{v.get('transistors_before')} hand-drawn before &rarr; {v.get('transistors_after')} in {m.get('cells')} standard cells "
                                f"({E(', '.join(f'{n} x {a}' for a, n in (m.get('device_models') or {}).items()))})"),
                ("Outline", f"{m.get('size_um', ['?', '?'])[0]} x {m.get('size_um', ['?', '?'])[1]} um = {m['size_um'][0] * m['size_um'][1]:,.0f} um2, "
                            f"utilization {m.get('utilization')}, cell area {m.get('cell_area_um2')} um2" if m.get("size_um") else "-"),
                ("Checks of the block", f"Magic DRC {m.get('drc_magic')}, KLayout DRC {m.get('drc_klayout')}, LVS "
                                        f"{'match' if (m.get('lvs') or {}).get('match') else 'NO MATCH'}, routing violations {m.get('route_violations')}, "
                                        f"antenna {m.get('antenna_violations')}, p-tap ring {'yes' if m.get('isolation_ring') else 'no'}"),
                ("Timing (tool estimate, typical corner)", f"clock period {tm.get('period_ns')} ns, setup slack {tm.get('wns_ns')} ns, hold slack {tm.get('hold_wns_ns')} ns"),
                ("Pins", E(", ".join(f"{q['name']} ({q['dir']}) at x {q['x']} um" for q in m.get("pins") or []))),
                ("Calls of the agent", calls_text)]
        P.append('<table class="rules">' + "".join(f"<tr><th>{a}</th><td>{b}</td></tr>" for a, b in rows) + "</table>")
        gds = m.get("gds")
        if gds and os.path.exists(gds) and os.environ.get("KLAYOUT_PATH"):
            top = os.path.basename(gds)[:-4]
            with tempfile.TemporaryDirectory() as d:
                os.makedirs(os.path.join(d, top))
                import shutil as _sh
                _sh.copy(gds, os.path.join(d, top, top + ".gds"))
                png = os.path.join(d, "macro.png")
                subprocess.run(["klayout", "-b", "-r", os.path.join(ROOT, "ola", "flow", "kl_render.py"), "-rd", f"designs={top}", "-rd", f"root={d}",
                                "-rd", "maxpx=1000", "-rd", f"out={png}"], cwd=d, capture_output=True, text=True, stdin=subprocess.DEVNULL,
                               env={**os.environ, "QT_QPA_PLATFORM": "offscreen"})
                if os.path.exists(png):
                    P.append(img(png, f"block {k} as built: standard-cell rows, supply columns at the left and right edge, the signal pins as full-height met3 columns, "
                                      f"the p-tap ring around it", maxpx=700))
        if bad:
            P.append(fold(f'<span class="lab">The {len(bad)} refused call(s) and what the tool answered</span>',
                          "".join(block("call", pretty(c.get("args"), 3000)) + block("answer", pretty((c.get("result") or {}).get("error") or c.get("result"), 3000)) for c in bad)))
        for nm, lab in ((v.get("verilog"), "The Verilog wrapper that connects the template to the design"),
                        (os.path.join(ROOT, "skills", "digital", t["file"]) if t.get("file") else None, f"The template {t.get('file', '')}"),
                        (m.get("netlist_final"), "The gate-level netlist after place-and-route")):
            if nm and os.path.exists(nm):
                P.append(fold(f'<span class="lab">{E(lab)}</span>', pre(open(nm).read()[:20000])))
        ev = [e for e in events if e.get("block") == k]
        if ev:
            li = []
            for e in ev:
                if e["event"] == "apr_pins_aligned":
                    li.append(f"<li>{_clock(e['t'])}: pins moved to face the floorplan: misalignment {e['misalignment_um'][0]} &rarr; {e['misalignment_um'][1]} um, "
                              f"trial-route wire {e['wire_um'][0]} &rarr; {e['wire_um'][1]} um</li>")
                elif e["event"] == "synthesized_block":
                    li.append(f"<li>{_clock(e['t'])}: built: {e.get('cells')} cells, {e.get('size_um')} um</li>")
                else:
                    li.append(f"<li>{_clock(e['t'])}: {E(e['event'])} {E(json.dumps({a: b for a, b in e.items() if a not in ('t', 'event', 'block')}, default=str)[:300])}</li>")
            P.append('<div class="lab">What happened to the block during the run</div><ul>' + "".join(li) + "</ul>")
    fx = os.path.join(run, "signoff", "postsim_rc_ports_fixed.json")
    if os.path.exists(fx):
        f = json.load(open(fx))
        P.append("<p class='intro'><b>Note on the R+C simulation of this run.</b> The run's own R+C view failed (\""
                 + E(str(((f.get("before_the_fix") or {}).get("view") or {}).get("error")))
                 + "\"): Magic extresist had named the ground net after a node inside a standard cell and dropped the ground port, so the bench left the "
                 "circuit without ground. The netlist was repaired afterwards (<code>ola/engine.py rc_ports</code>, now part of every extraction) and "
                 + ("the view simulated again: " + E(json.dumps((f.get("compare_rc") or {}).get("change_pct"))) + " against the schematic.</p>"
                    if (f.get("compare_rc") or {}).get("change_pct") else
                    "the view simulated again, and it gave no number this time either: " + E(str((f.get("compare_rc") or {}).get("error"))) + ".</p>"))
    return "".join(P)


def main_hier(run, a):
    """A hierarchical run (a PLL): the top-level stages on one page, and one page per block that was laid out in this run
    (<out stem>_blocks/<block>.html), linked from the block table."""
    rec = json.load(open(os.path.join(run, "run_record.json")))
    name = rec["design"]
    out = a.out or os.path.join(ROOT, "results", "debug", f"{name}_{os.path.basename(run)}.html")
    os.makedirs(os.path.dirname(out), exist_ok=True)
    bdir = os.path.splitext(out)[0] + "_blocks"
    toc, P = [], []
    P.append('<h2 id="how">How OpenLayout-A lays out a hierarchical design</h2>')
    toc.append((2, "how", "How it works"))
    P.append("""<p class="intro">A design of a few hundred devices is not laid out flat. The flow has five steps: <b>architecture</b> (cut the
hierarchy into blocks), <b>blocks</b> (every block is a small layout of its own, made by its own worker and reviewer with the cell flow:
floorplan, placement, routing; several blocks at a time), <b>top floorplan</b> (arrange the finished blocks), <b>top routing</b> (connect them),
<b>sign-off</b> (DRC, LVS, extraction and simulation of the whole design against its schematic). After sign-off the <b>debugger</b> may reopen a
block or the top floorplan with a ticket. The agents work as on a cell: they call tools, a deterministic engine draws, written rules are
measured after every worker episode.</p>
<div class="flow"><div>1. architecture<br><span>blocks from the hierarchy</span></div>→<div>2. blocks<br><span>one cell flow each, in parallel</span></div>→
<div>3. top floorplan<br><span>arrange the blocks</span></div>→<div>4. top routing<br><span>nets between blocks</span></div>→
<div>5. sign-off<br><span>whole design</span></div>→<div>6. debugger<br><span>tickets for a block or the top</span></div></div>
<p class="intro">Blue boxes went <b>into</b> the model, green boxes came <b>out</b> of it; long texts open on click.</p>""")
    P.append('<h2 id="design">The input: the design</h2>')
    toc.append((2, "design", "The input: the design"))
    D = json.load(open(os.path.join(ROOT, "designs", name, "design.json")))
    P.append(f"<p><b>{E(name)}</b>: {E(str(D.get('title', '')))}. {E(str(D.get('description', ''))[:900])}</p>")
    idx = os.path.join(ROOT, "designs", name, "images", "images.json")
    if os.path.exists(idx):
        imgs = json.load(open(idx)).get("images", [])
        for i in imgs[:1]:
            P.append(f'<p><b>{E(str(i.get("title")))}</b>. {E(str(i.get("how_to_read", "")))}</p>'
                     + img(os.path.join(ROOT, "designs", name, "images", i["file"]), i["file"], maxpx=max(MAXPX, 1900)))
        P.append(fold(f'<span class="lab in">The labelled sheets of the cells ({len(imgs) - 1} pictures)</span>',
                      "".join(f'<p><b>{E(str(i.get("title")))}</b></p>' + img(os.path.join(ROOT, "designs", name, "images", i["file"]), i["file"], maxpx=max(MAXPX, 1500)) for i in imgs[1:])))
    P.append(fold(f'<span class="lab in">Flat netlist</span> <span class="dim">({len(D.get("netlist", "")):,} characters)</span>', pre(D.get("netlist", "")[:80000], "in")))
    so = rec.get("signoff") or {}
    P.append('<h2 id="summary">This run at a glance</h2>')
    toc.append((2, "summary", "This run at a glance"))
    P.append(f"<p>Model <b>{E(str(rec.get('model')))}</b>, run folder <code>{E(os.path.relpath(run, ROOT))}</code>, wall clock {rec.get('wall_clock_s')} s. Sign-off: "
             f"Magic DRC {(so.get('drc_magic') or {}).get('count')}, KLayout DRC {(so.get('drc_klayout') or {}).get('count')}, LVS "
             f"<b>{E(str((so.get('lvs') or {}).get('result')))}</b>; clean <b>{so.get('clean')}</b>; size {E(str(so.get('size')))}."
             + (f" Resumed from <code>{E(os.path.relpath(rec['resumed_from']['run_dir'], ROOT))}</code>: {len(rec['resumed_from'].get('blocks_reused') or [])} "
                "blocks were taken over from it." if (rec.get("resumed_from") or {}).get("run_dir") else "") + "</p>")
    fp = os.path.join(run, "signoff", f"{name}.png")
    if os.path.exists(fp):
        P.append(img(fp, "the final layout (sign-off)", maxpx=max(MAXPX, 1700)))
    tm = time_html(run, rec)
    if tm:
        P.append('<h2 id="time">Where the time went</h2>' + tm)
        toc.append((2, "time", "Where the time went"))
    # ---- architecture
    _, body = run_html(run, 2, "", toc, chain=False, stages=("architecture",))
    P.append(body)
    P.append(digital_html(run, rec, toc))
    # ---- blocks
    P.append('<h2 id="blocks">Stage: blocks</h2>')
    toc.append((2, "blocks", "Stage: blocks"))
    P.append('<p class="intro">Every block is a layout of its own, made with the cell flow. The table says who built each block and how its attempts '
             'ended; a block laid out in this run links to its own page with every step.</p>')
    blocks = ((rec.get("stages") or {}).get("blocks") or {}).get("blocks") or {}
    rows = []
    os.makedirs(bdir, exist_ok=True)
    for b, v in blocks.items():
        link = ""
        agents = sorted(d for d in glob.glob(os.path.join(run, "blocks", b, "agent_*")) if os.path.exists(os.path.join(d, "run_record.json")))
        if agents:
            pages = []
            for ad in agents:
                btoc = []
                try:
                    brec, bbody = run_html(ad, 2, "", btoc, chain=False)
                except Exception as e:
                    continue
                bso = brec.get("signoff") or {}
                parts = [f"<p>Block <b>{E(b)}</b> of <code>{E(name)}</code>, attempt <code>{E(os.path.basename(ad))}</code>: Magic DRC "
                         f"{(bso.get('drc_magic') or {}).get('count')}, LVS {E(str((bso.get('lvs') or {}).get('result')))}. "
                         f'<a href="../{E(os.path.basename(out))}#blocks">Back to the top level</a>.</p>']
                bp = os.path.join(ad, "signoff", f"{brec['design']}.png")
                if os.path.exists(bp):
                    parts.append(img(bp, f"block {b}, {os.path.basename(ad)}", maxpx=max(MAXPX, 1400)))
                parts.append(bbody)
                fn = f"{b}_{os.path.basename(ad)}.html"
                nav = f"<b>{E(b)}</b><br><span class='dim'>{E(os.path.basename(ad))}</span><hr>" + "".join(f'<a class="l{lv}" href="#{a_}">{E(t)}</a>' for lv, a_, t in btoc)
                open(os.path.join(bdir, fn), "w").write(page(f"Block <code>{E(b)}</code> of {E(name)}", f"Every step of this block's layout. Model {E(str(brec.get('model')))}.", nav, parts))
                pages.append(f'<a href="{E(os.path.basename(bdir))}/{E(fn)}">{E(os.path.basename(ad))}</a>')
            link = ", ".join(pages)
        att = "; ".join(f"DRC {x.get('magic_drc')}/{x.get('klayout_drc')}, LVS {str(x.get('lvs'))[:22]}" + (", time budget used up" if x.get("stopped_by_time_budget") else "")
                        + (f", {str(x.get('error'))[:50]}" if x.get("error") else "") for x in v.get("attempts") or [])
        rows.append(f"<tr><td><b>{E(b)}</b></td><td>{E(str(v.get('built_by')))}</td><td>{E(att)}</td><td>{link or '<span class=dim>taken over from an earlier run</span>'}</td></tr>")
    P.append('<table class="rules"><tr><th>Block</th><th>Built by</th><th>Attempts in this run</th><th>Every step</th></tr>' + "".join(rows) + "</table>")
    # ---- top level
    _, body = run_html(run, 2, "", toc, chain=False, stages=("top_floorplan", "top_routing"))
    P.append(body)
    dbg = (rec.get("stages") or {}).get("debug")
    if dbg:
        P.append('<h2 id="debug">Debugger after sign-off</h2>' + pre(pretty(dbg, 20000)))
        toc.append((2, "debug", "Debugger"))
    # ---- sign-off
    P.append('<h2 id="signoff">Sign-off of the whole design</h2>')
    toc.append((2, "signoff", "Sign-off"))
    P.append(f"<p>Magic DRC <b>{(so.get('drc_magic') or {}).get('count')}</b>, KLayout DRC <b>{(so.get('drc_klayout') or {}).get('count')}</b>, LVS "
             f"<b>{E(str((so.get('lvs') or {}).get('result')))}</b>.</p>")
    ps = so.get("postsim") or {}
    if ps.get("views"):
        P.append(f'<div class="lab">Post-route simulation ({E(str(ps.get("bench", "")))})</div>' + sim_table(ps))
        P.append(fold('<span class="lab">Comparison with the schematic, and the nets with the most wire capacitance</span>',
                      pre(pretty({k: ps.get(k) for k in ("compare", "most_wire_capacitance_fF", "breakdown", "notes")}, 30000))))
    nav = f"<b>{E(name)}</b><br><span class='dim'>{E(str(rec.get('model')))}</span><hr>" + "".join(f'<a class="l{lv}" href="#{a_}">{E(t)}</a>' for lv, a_, t in toc)
    html_ = page(f"How OpenLayout-A laid out <code>{E(name)}</code>", f"The top level of one hierarchical run, in the order it happened; every block has a page of its own. "
                 f"Model {E(str(rec.get('model')))}; run <code>{E(os.path.relpath(run, ROOT))}</code>.", nav, P)
    open(out, "w").write(html_)
    nb = len(glob.glob(os.path.join(bdir, "*.html")))
    print(f"{out} ({os.path.getsize(out) / 1e6:.1f} MB, {html_.count('<figure>')} pictures, {html_.count('class=' + chr(34) + 'turn' + chr(34))} model calls) + {nb} block page(s) in {bdir}")


def main():
    global MAXPX
    ap = argparse.ArgumentParser()
    ap.add_argument("run")
    ap.add_argument("--out", default=None)
    ap.add_argument("--max-image-px", type=int, default=900, help="longer side of the step pictures (the final layout is shown larger)")
    ap.add_argument("--no-chain", action="store_true", help="a run that went on from an earlier run: do not repeat the stages of that run on this page")
    a = ap.parse_args()
    MAXPX = a.max_image_px
    run = os.path.abspath(a.run)
    toc = []
    hier = os.path.exists(os.path.join(run, "blocks.json")) or "blocks" in (json.load(open(os.path.join(run, "run_record.json"))).get("stages") or {})
    if hier:
        return main_hier(run, a)
    rec, body = run_html(run, 2, "", toc, chain=not a.no_chain)
    name = rec["design"]
    D = json.load(open(os.path.join(ROOT, "designs", name, "design.json")))
    so = rec.get("signoff") or {}
    out = a.out or os.path.join(ROOT, "results", "debug", f"{name}_{os.path.basename(run)}.html")
    os.makedirs(os.path.dirname(out), exist_ok=True)

    P = []
    # ------------------------------------------------------------------ how it works
    P.append('<h2 id="how">How OpenLayout-A works</h2>')
    toc.insert(0, (2, "how", "How OpenLayout-A works"))
    P.append("""<p class="intro">OpenLayout-A makes an analog layout the way a small team would. A language model plays two roles, a
<b>worker</b> and a <b>reviewer</b>. Neither of them draws polygons. They call <b>tools</b>; a deterministic <b>engine</b> behind the tools
turns each decision (which devices form a component, in what finger order, which net on which track) into exact, DRC-correct geometry in
the SKY130A process, or refuses the call and says why. After every worker episode a <b>rule gate</b> measures the layout against written
rules (the ids FP-, PL-, RT- below); hard rules must pass, soft rules warn.</p>
<div class="flow"><div>1. analysis<br><span>read the design, plan</span></div>→<div>2. floorplan<br><span>components, shapes, boxes</span></div>→
<div>3. placement<br><span>finger order per component</span></div>→<div>4. routing<br><span>wires, pins, matched nets</span></div>→
<div>5. sign-off<br><span>DRC, LVS, extraction, simulation</span></div>→<div>6. debugger<br><span>reopen a stage if targets are lost</span></div></div>
<p class="intro">Stages 2 to 4 are each a <b>review loop</b>: worker episode → rule gate → reviewer episode → pass, or another round with the
reviewer's issues as the new task (at most 5 rounds; the loop also stops when two rounds in a row improve nothing). An <b>episode</b> is one
conversation with the model: it receives a system prompt (its role, the layout principles and skills for the stage), a task, and a list of
tools; it answers with tool calls, receives the results, and goes on until it calls the stage's final tool or runs out of steps.</p>
<p class="intro"><b>How to read this page.</b> Blue boxes are what went <b>into</b> the model (prompts, tasks, tool results, pictures). Green boxes
are what came <b>out</b> of it (its reasoning, its text, its tool calls). Long texts are folded: click to open. Every model call carries the
time its reply arrived (counted from the start of the run), how long the model took and the tokens; a tool result says how long the engine took when
that was more than a moment. Pictures labelled "layout right
after ..." were saved by the trace after each call that changed the layout; pictures labelled "the picture the render tool returned" are
ones the agent itself asked for and looked at.</p>""")

    # ------------------------------------------------------------------ the design
    P.append('<h2 id="design">The input: the design</h2>')
    toc.insert(1, (2, "design", "The input: the design"))
    P.append(f"<p><b>{E(name)}</b>: {E(str(D.get('title', '')))}. {E(str(D.get('description', '')))}</p>")
    P.append('<div class="lab in">Netlist (authoritative for W, L and the finger count m)</div>' + pre(D.get("netlist", ""), "in"))
    P.append(block("Requirement (targets, constraints)", pretty(D.get("requirement"), 8000), long_at=2500, cls="in"))
    P.append(block("Notes derived from the design (matching, matched nets, sensitive and noisy nets)", pretty(D.get("notes"), 8000), long_at=2500, cls="in"))
    idx = os.path.join(ROOT, "designs", name, "images", "images.json")
    if os.path.exists(idx):
        P.append('<div class="lab in">Pictures that come with the design (what a layout engineer is handed; attached to the analysis and floorplan tasks)</div>')
        for i in json.load(open(idx)).get("images", [])[:4]:
            P.append(f'<p><b>{E(str(i.get("title")))}</b>. {E(str(i.get("how_to_read", "")))}</p>'
                     + img(os.path.join(ROOT, "designs", name, "images", i["file"]), i["file"], maxpx=max(MAXPX, 1700)))

    # ------------------------------------------------------------------ summary
    P.append('<h2 id="summary">This run at a glance</h2>')
    toc.insert(2, (2, "summary", "This run at a glance"))
    cfg = rec.get("config") or {}
    tgt = (so.get("targets") or {})
    P.append(f"<p>Model <b>{E(str(rec.get('model')))}</b>, run folder <code>{E(os.path.relpath(run, ROOT))}</code>, wall clock {rec.get('wall_clock_s')} s. "
             f"Sign-off: Magic DRC {(so.get('drc_magic') or {}).get('count')}, KLayout DRC {(so.get('drc_klayout') or {}).get('count')}, LVS "
             f"<b>{E(str((so.get('lvs') or {}).get('result')))}</b>; clean <b>{so.get('clean')}</b>, passed (clean and no target lost) <b>{so.get('passed')}</b>; "
             f"targets lost after layout: {E(str([t['metric'] for t in tgt.get('lost_after_layout') or []]))}.</p>")
    rows = []
    for stg in ("analysis", "floorplan", "placement", "routing"):
        st = (rec.get("stages") or {}).get(stg)
        if isinstance(st, dict):
            comps = st.get("components")
            rows.append(f"<tr><td><a href='#{stg}'>{stg}</a></td><td>{st.get('n_rounds', '-')}</td><td>{st.get('passed', '-')}</td>"
                        f"<td>{E(', '.join(f'{k}: {v.get(chr(110) + chr(95) + chr(114) + chr(111) + chr(117) + chr(110) + chr(100) + chr(115))}' for k, v in comps.items())) if comps else ''}</td></tr>")
    kept = [(k.split("_")[0], r.get("round")) for k in ("target_debug", "area_debug") for r in ((rec.get("stages") or {}).get(k) or {}).get("rounds", [])
            if r.get("result") == "adopted"]
    if kept:
        P.append(f'<p>The layout that was kept is the one of the debugger\'s <a href="#{kept[-1][0]}-round-{kept[-1][1]}">{kept[-1][0]} round {kept[-1][1]}</a>; '
                 'the table shows the stages of that layout. The rounds of the first pass are in the time table below and in the stage sections.</p>')
    P.append('<table class="rules"><tr><th>Stage</th><th>Review rounds</th><th>Passed</th><th>Rounds per component</th></tr>' + "".join(rows) + "</table>")
    fp = os.path.join(run, "signoff", f"{name}.png")
    if os.path.exists(fp):
        P.append(img(fp, "the final layout (sign-off)", maxpx=max(MAXPX, 1400)))
    KINDS = (("target", "target_debug", "The layout above was clean, but its post-layout simulation was worse than the schematic: a metric more than "
              "20 % worse, a target lost, or a metric that could not be measured any more. The debugger agent read the measurements, looked for the "
              "cause in the parasitics and wrote a ticket; the stage that owns the cause was done again by the agents, with the ticket at the top of "
              "their task. The new layout replaces the old one only if it is clean and loses less."),
             ("area", "area_debug", "The layout above was clean, but its outline was loosely filled. The debugger wrote a ticket that names why (a loose "
              "floorplan, wires or pins outside the floorplan), and the stage that owns the cause was done again by the agents, with the ticket at the top "
              "of their task. The new layout replaces the old one only if it is clean, smaller and loses no more targets."))
    later = []                                                   # the debugger's rounds, in the order they were run
    for kind, key, intro in KINDS:
        for sub in sorted(glob.glob(os.path.join(run, f"{kind}_round_*")), key=lambda d: int(d.rsplit("_", 1)[-1])):
            n = os.path.basename(sub).split("_")[-1]
            rnd = next((r for r in ((rec.get("stages") or {}).get(key) or {}).get("rounds", []) if str(r.get("round")) == n), None)
            later.append((kind, n, sub, intro, rnd or {}))
    P.append('<h2 id="time">Where the time went</h2>')
    toc.insert(3, (2, "time", "Where the time went"))
    P.append(time_html(run, rec, [(f"debugger: {kind} round {n}", f"{kind}-round-{n}", rnd) for kind, n, _, _, rnd in later]))
    P.append(body)

    # ------------------------------------------------------------------ the debugger's rounds
    td = (rec.get("stages") or {}).get("target_debug")
    for kind, n, sub, intro, rnd in later:
        a_, px = f"{kind}-round-{n}", f"{kind[0]}r{n}-"
        toc.append((2, a_, f"Debugger: {kind} round {n}"))
        P.append(f'<h2 id="{a_}">Debugger: {kind} round {n}</h2>')
        P.append(f'<p class="intro">{intro}</p>')
        for k_, f_ in enumerate(sorted(glob.glob(os.path.join(run, "episodes", f"*_debug_debugger_r{n}.json"))) if kind == "target" else []):
            P.append(f'<h3 id="{px}diagnosis">The debugger agent\'s diagnosis</h3>')         # the episode that wrote the ticket
            toc.append((3, f"{px}diagnosis", "Diagnosis (debugger agent)"))
            P.append(episode_html(json.load(open(f_)), {}, f"{px}debugger-{k_}", {}, load_times(run)))
        tk = next((t for t in (os.path.join(run, f"ticket_{kind}_{n}.json"), os.path.join(run, f"ticket_{kind}s_{n}.json")) if os.path.exists(t)), None)
        if tk:
            P.append(block("The ticket (input to the agents of this round)", pretty(json.load(open(tk)), 12000), long_at=3000, cls="in"))
        if rnd:
            P.append(block("What the round measured, and whether it was adopted", pretty(rnd), long_at=3000))
        before = os.path.join(run, f"signoff_before_{kind}_round_{n}", f"{name}.png")
        if os.path.exists(before):
            P.append(img(before, f"the layout before {kind} round {n} (replaced by the round's layout)", maxpx=max(MAXPX, 1400)))
        if os.path.exists(os.path.join(sub, "run_record.json")):
            sub_toc = []
            rec2, body2 = run_html(sub, 3, px, sub_toc, chain=False)        # its earlier stages are the ones shown above
            P.append(f'<h3 id="{px}time">Time of {kind} round {n}</h3>' + time_html(sub, rec2, prefix=px))
            toc.append((3, f"{px}time", f"Time of round {n}"))
            toc += sub_toc
            P.append(body2)
            so2 = rec2.get("signoff") or {}
            P.append(f'<h3 id="{px}signoff">Sign-off of {kind} round {n}</h3>')
            toc.append((3, f"{px}signoff", f"Sign-off of round {n}"))
            P.append(f"<p>Magic DRC {(so2.get('drc_magic') or {}).get('count')}, KLayout DRC {(so2.get('drc_klayout') or {}).get('count')}, LVS "
                     f"{E(str((so2.get('lvs') or {}).get('result')))}.</p>" + sim_table(so2.get("postsim")))
            p2 = os.path.join(sub, "signoff", f"{name}.png")
            if os.path.exists(p2):
                P.append(img(p2, f"layout of {kind} round {n}", maxpx=max(MAXPX, 1400)))
    if td and not glob.glob(os.path.join(run, "target_round_*")):
        P.append(f'<h2 id="target-debug">Debugger</h2><p>{E(str(td.get("ended")))}</p>')
        toc.append((2, "target-debug", "Debugger"))

    # ------------------------------------------------------------------ sign-off
    P.append('<h2 id="signoff">Sign-off: verification, parasitic extraction, post-route simulation</h2>')
    toc.append((2, "signoff", "Sign-off"))
    P.append('<p class="intro">No model is involved here. The flow runs Magic DRC, KLayout DRC and netgen LVS on the finished layout, extracts the '
             'parasitic capacitors (C) and resistors (R+C) with Magic, and simulates the schematic and both extracted netlists on the same '
             'testbench with ngspice. "Clean" means DRC and LVS pass; "passed" also needs every target the schematic meets to be met by the layout.</p>')
    P.append(f"<p>Magic DRC <b>{(so.get('drc_magic') or {}).get('count')}</b>, KLayout DRC <b>{(so.get('drc_klayout') or {}).get('count')}</b>, LVS "
             f"<b>{E(str((so.get('lvs') or {}).get('result')))}</b> (devices layout / schematic {E(str((so.get('lvs') or {}).get('devices_layout_vs_schematic')))}).</p>")
    ex = so.get("extract") or {}
    if ex:
        P.append('<h3 id="extract">Parasitic extraction</h3>')
        toc.append((3, "extract", "Parasitic extraction"))
        P.append('<div class="lab">Wire capacitance per net (fF)</div>' + pre(pretty(ex.get("net_C_fF"))))
        P.append('<div class="lab">Largest coupling capacitors (fF)</div>' + pre(pretty(ex.get("coupling_fF"))))
        P.append('<div class="lab">Matched nets: capacitance of the two nets of each pair</div>' + pre(pretty(ex.get("matched_nets"))))
        for k, lab in (("pex", "Extracted netlist, capacitors only"), ("rc", "Extracted netlist, resistors and capacitors")):
            f = os.path.join(run, "signoff", f"extracted_{k}.spice")
            if os.path.exists(f):
                t = open(f).read()
                P.append(fold(f'<span class="lab">{lab}</span> <span class="dim">({len(t):,} characters)</span>', pre(t[:60000] + ("\n... [cut]" if len(t) > 60000 else ""))))
    P.append('<h3 id="postsim">Post-route simulation</h3>')
    toc.append((3, "postsim", "Post-route simulation"))
    P.append(sim_table(so.get("postsim")))
    R = so.get("rules") or {}
    for stg in ("floorplan", "placement", "routing"):
        if R.get(stg):
            P.append(fold(f'<span class="lab">All {stg} rules on the final layout</span> <span class="dim">({len(R[stg])} rows)</span>', rules_table(R[stg])))
    for f, cap in ((f"{name}_floorplan.png", "the final floorplan (component boxes)"), (f"{name}.png", "the final layout")):
        p = os.path.join(run, "signoff", f)
        if os.path.exists(p):
            P.append(img(p, cap, maxpx=max(MAXPX, 1600)))

    nav = "".join(f'<a class="l{lv}" href="#{a_}">{E(t)}</a>' for lv, a_, t in toc)
    page = f"""<!doctype html><html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>OpenLayout-A trace: {E(name)}</title><style>{CSS}</style></head><body><div id="wrap"><nav><b>{E(name)}</b><br><span class="dim">{E(str(rec.get('model')))}</span><hr>{nav}</nav>
<main><h1>How OpenLayout-A laid out <code>{E(name)}</code></h1>
<p class="dim">Every input, output and picture of one run, in the order it happened. Model {E(str(rec.get('model')))}; run <code>{E(os.path.relpath(run, ROOT))}</code>.</p>
{chr(10).join(P)}</main></div></body></html>"""
    open(out, "w").write(page)
    print(f"{out} ({os.path.getsize(out) / 1e6:.1f} MB, {page.count('<figure>')} pictures, {page.count('class=' + chr(34) + 'turn' + chr(34))} model calls)")


if __name__ == "__main__":
    main()
