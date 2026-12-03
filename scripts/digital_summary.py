#!/usr/bin/env python3
"""The results page of the digital flow and the width work of 2026-12-01: results/add_digital_flow/index.html, from the runs of
scripts/eval_digital_job.sh (logs/digital_deepseek, logs/digital_qwen), the model-free tests (tests/digital_flow_test.py,
tests/apr_flow_test.py) and the template index. Pictures are embedded; needs PIL (the system python3).

  python3 scripts/digital_summary.py
"""
import base64, html, io, json, os, re, shutil
from PIL import Image
Image.MAX_IMAGE_PIXELS = None
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
OUT = os.path.join(ROOT, "results", "add_digital_flow")
os.makedirs(OUT, exist_ok=True)
E = html.escape
BASE = {("deepseek", "pll_shi2007"): "runs/pll_shi2007/20261201_005035", ("deepseek", "adc_prefasi2009"): "runs/adc_prefasi2009/20261129_075553",
        ("qwen", "pll_shi2007"): "runs/pll_shi2007/20261201_054937", ("qwen", "adc_prefasi2009"): "runs/adc_prefasi2009/20261129_075553"}
MODEL = {"deepseek": "deepseek-flash, thinking off", "qwen": "Qwen3.5-9B, thinking off"}
ROOTS = {"pll_shi2007": "DV", "adc_prefasi2009": "DES"}


def J(path, default=None):
    p = path if os.path.isabs(path) else os.path.join(ROOT, path)
    try:
        return json.load(open(p))
    except Exception:
        return default


def img(path, cap, px=560):
    p = path if os.path.isabs(path) else os.path.join(ROOT, path)
    if not os.path.exists(p):
        return ""
    im = Image.open(p).convert("RGB")
    k = px / max(im.size)
    if k < 1:
        im = im.resize((round(im.size[0] * k), round(im.size[1] * k)), Image.LANCZOS)
    b = io.BytesIO()
    im.save(b, "PNG", optimize=True)
    return f'<figure><img src="data:image/png;base64,{base64.b64encode(b.getvalue()).decode()}" alt="{E(cap)}"><figcaption>{E(cap)}</figcaption></figure>'


def hms(s):
    s = int(round(s or 0))
    return f"{s // 3600}:{s % 3600 // 60:02d}:{s % 60:02d}"


def pct(a, b):
    return "-" if not a or not b else f"{100 * (b / a - 1):+.1f} %"


def run_dir(who, design):
    f = next((x for x in (os.path.join(ROOT, "logs", f"digital_{who}_{design.split('_')[0]}", f"{design}.log"),      # a run restarted by itself
                          os.path.join(ROOT, "logs", f"digital_{who}", f"{design}.log")) if os.path.exists(x)), None)
    if not f:
        return None
    m = re.search(r"run dir (\S+)", open(f).read())
    return os.path.relpath(m.group(1), ROOT) if m else None


def bbox_of(state):
    xs, ys = [], []
    for c in state["components"].values():
        b = c.get("box")
        if b:
            xs += [b["x"], b["x"] + b["w"]]
            ys += [b["y"], b["y"] + b["h"]]
    for w in state.get("wires", []):
        xs += [w["rect"][0], w["rect"][2]]
        ys += [w["rect"][1], w["rect"][3]]
    return max(xs) - min(xs), max(ys) - min(ys)


def hand_drawn(run, design):
    """Area of the block layouts of an earlier run that held the sub-circuit (a block shared with other devices by its share)."""
    specs, hier = J(f"{run}/blocks.json"), J(f"designs/{design}/hier.json")
    if not specs or not hier:
        return None
    alld = lambda n: list(n.get("devices", [])) + [d for c in n.get("children", []) for d in alld(c)]
    node = next(c for c in hier["tree"]["children"] if c["path"][-1] == ROOTS[design])
    target = set(alld(node))
    tot, rows = 0.0, []
    for k, sp in specs.items():
        st = J(f"{run}/blocks/{k}/layout_state.json")
        if not st:
            continue
        w, h = bbox_of(st)
        for ins in sp["instances"]:
            devs = set(ins["devmap"].values())
            n = len(devs & target)
            if n:
                tot += w * h * n / len(devs)
                rows.append({"block": ins["name"], "size": [round(w, 1), round(h, 1)], "share": f"{n}/{len(devs)}"})
    return {"area": round(tot), "blocks": rows, "transistors": len(target)}


def tool_calls(run, tool):
    out = []
    p = os.path.join(ROOT, run, "tool_calls.jsonl")
    if os.path.exists(p):
        for l in open(p):
            try:
                c = json.loads(l)
            except Exception:
                continue
            if c.get("tool") == tool:
                out.append(c)
    return out


def pins_from_events(run):
    """The record's top_floorplan entry is rewritten by a later floorplan (area round); the event of the alignment stays."""
    out = []
    p = os.path.join(ROOT, run or "", "events.jsonl")
    if run and os.path.exists(p):
        for l in open(p):
            if '"apr_pins_aligned"' in l:
                e = json.loads(l)
                out.append({"block": e["block"], "moved": True, "misalignment_um": e["misalignment_um"], "top_wire_um": e["wire_um"],
                            "note": "before the area round changed the floorplan; not aligned again afterwards"})
    return out or None


def macro_png(run, tag):
    """Close-up pictures of the synthesized blocks of a run (KLayout, the same renderer as the sign-off pictures)."""
    import subprocess, tempfile
    out = []
    ap = (J(f"{run}/apr_state.json", {}) or {}).get("apr", {})
    for k, v in ap.items():
        gds = (v.get("macro") or {}).get("gds")
        if not gds or not os.path.exists(gds):
            continue
        png = os.path.join(OUT, f"macro_{tag}_{k}.png")
        top = os.path.basename(gds)[:-4]
        with tempfile.TemporaryDirectory() as d:
            os.makedirs(os.path.join(d, top))
            shutil.copy(gds, os.path.join(d, top, top + ".gds"))
            subprocess.run(["klayout", "-b", "-r", os.path.join(ROOT, "ola", "flow", "kl_render.py"), "-rd", f"designs={top}", "-rd", f"root={d}",
                            "-rd", "maxpx=900", "-rd", f"out={png}"], cwd=d, capture_output=True, text=True, stdin=subprocess.DEVNULL,
                           env={**os.environ, "QT_QPA_PLATFORM": "offscreen"})
        if os.path.exists(png):
            sz = v["macro"].get("size_um")
            out.append((os.path.relpath(png, ROOT), f"synthesized block {k} (template {v.get('template')}): {sz[0]} x {sz[1]} um, {v['macro'].get('cells')} cells"))
    return out


def size_of(rec):
    bb = ((rec.get("signoff") or {}).get("drc_magic") or {}).get("bbox_um")
    return (round(bb[2] - bb[0], 2), round(bb[3] - bb[1], 2)) if bb else None


def post(rec, run=None):
    pr = (rec.get("stages") or {}).get("post_route") or {}
    if not pr.get("ran"):
        return "not run" + (f" ({E(str(pr.get('note'))[:90])})" if pr.get("note") else "")
    cmp_ = dict(pr.get("compare") or {})
    out = []
    fx = J(f"{run}/signoff/postsim_rc_ports_fixed.json") if run else None      # scripts/rc_view_again.py (ground port of the R+C netlist)
    if fx and fx.get("compare_rc"):
        cmp_["rc"] = fx["compare_rc"]
    for view, lab in (("pex", "extracted C"), ("rc", "extracted R+C")):
        v = cmp_.get(view) or {}
        if v.get("error"):
            out.append(f"{lab}: {E(str(v['error'])[:90])}")
            continue
        ch = v.get("change_pct") or {}
        if ch:
            key = [k for k in ("f_out_Hz", "swing_V", "power_W") if k in ch] or sorted(ch, key=lambda k: -abs(ch[k] or 0))[:3]
            out.append(f"{lab}: " + ", ".join(f"{E(k)} {ch[k]:+.1f} %" for k in key if isinstance(ch.get(k), (int, float)))
                       + (" <span class='dim'>(simulated again with the ground port of the R+C netlist repaired)</span>" if view == "rc" and fx and fx.get("compare_rc") else ""))
    if not out:
        worst = pr.get("worst") or pr.get("degraded") or pr.get("summary")
        out.append(E(json.dumps(worst, default=str)[:260]) if worst else "ran")
    return "<br>".join(out)


def one_run(who, design):
    run = run_dir(who, design)
    base = BASE[(who, design)]
    rec, brec = (J(f"{run}/run_record.json", {}) if run else {}), J(f"{base}/run_record.json", {})
    ap = (J(f"{run}/apr_state.json", {}) or {}).get("apr", {}) if run else {}
    so = rec.get("signoff") or {}
    calls = tool_calls(run, "synthesize_block") if run else []
    arch_calls = [c for c in calls if c.get("stage") == "architecture"]
    st = rec.get("stages") or {}
    b = st.get("blocks") or {}
    return {"who": who, "design": design, "run": run, "base": base, "rec": rec, "brec": brec, "apr": ap, "signoff": so,
            "finished": bool(so) and so.get("clean") is not None and rec.get("wall_clock_s") is not None, "calls": arch_calls,
            "refused": [c for c in arch_calls if (c.get("result") or {}).get("ok") is False or "error" in (c.get("result") or {})],
            "blocks": b, "pins": (st.get("top_floorplan") or {}).get("synthesized_block_pins") or pins_from_events(run), "size": size_of(rec), "bsize": size_of(brec),
            "hand": hand_drawn(base, design), "wall": rec.get("wall_clock_s"), "llm": rec.get("llm") or {}}


def main():
    runs = [one_run(w, d) for w in ("deepseek", "qwen") for d in ("pll_shi2007", "adc_prefasi2009")]
    tm = J("skills/digital/index.json", [])
    H = ["""<!doctype html><html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>Digital blocks and wire width</title><style>
:root{--bg:#fff;--fg:#1b1b1b;--dim:#666;--line:#d6d6d6;--head:#f1f1f1;--ok:#1d6b2f;--bad:#9c2a1e;--code:#f0f0f0}
@media (prefers-color-scheme: dark){:root{--bg:#16181b;--fg:#e4e4e4;--dim:#9a9a9a;--line:#3a3d42;--head:#24272b;--ok:#6fcf8a;--bad:#ef8a7c;--code:#262a2f}}
body{font:15px/1.55 system-ui,sans-serif;max-width:1120px;margin:28px auto;padding:0 16px;color:var(--fg);background:var(--bg)}
h1{font-size:24px}h2{font-size:19px;margin-top:34px;border-bottom:1px solid var(--line);padding-bottom:4px}h3{font-size:16px;margin-top:22px}
table{border-collapse:collapse;width:100%;margin:10px 0;font-size:14px}th,td{border:1px solid var(--line);padding:5px 8px;text-align:left;vertical-align:top}
th{background:var(--head)}code{background:var(--code);padding:1px 4px;border-radius:3px;font-size:13px}.dim{color:var(--dim)}
.ok{color:var(--ok);font-weight:600}.bad{color:var(--bad);font-weight:600}figure{margin:10px 0;display:inline-block;vertical-align:top;max-width:100%}
figure img{max-width:100%;height:auto;border:1px solid var(--line);background:#fff}figcaption{font-size:13px;color:var(--dim)}.two{display:flex;gap:14px;flex-wrap:wrap}
.wrap{overflow-x:auto}</style></head><body>
<h1>Digital parts as synthesized standard-cell blocks, and wire width</h1>
<p class="dim">OpenLayout-A, 2026-12-01. Designs: <code>pll_shi2007</code> and <code>adc_prefasi2009</code> of the evaluation set. Models: deepseek-flash and Qwen3.5-9B, thinking off.</p>"""]
    H.append(NOTES_TOP)
    # ---------------------------------------------------------------- area
    H.append("""<h2>1. Area: hand-drawn against synthesized</h2>
<p>Hand-drawn = the block layouts of the earlier clean run that held the sub-circuit (sum of their bounding boxes; a block shared with other devices counts by its
share of devices). Synthesized = the whole macro outline with its supply columns and isolation ring. The channels and gaps between the hand-drawn blocks are not counted.</p>
<div class="wrap"><table><tr><th>Digital part</th><th>Hand-drawn in</th><th>Hand-drawn</th><th>Synthesized</th><th>Change</th></tr>""")
    seen = set()
    for r in runs:
        h, a = r["hand"], next(iter(r["apr"].values()), None)
        key = (r["base"], r["design"])
        if not h or key in seen:
            continue
        seen.add(key)
        m = (a or {}).get("macro") or J({"pll_shi2007": "runs/_scripted/apr_flow_test/apr/DV/build/macro.json",
                                           "adc_prefasi2009": "runs/_scripted/apr_adc_probe/apr/DES/build/macro.json"}[r["design"]], {})
        ma = m["size_um"][0] * m["size_um"][1] if m.get("size_um") else None
        H.append(f"<tr><td><code>{E(r['design'])}</code> {E(ROOTS[r['design']])}</td><td><code>{E(r['base'])}</code></td>"
                 f"<td>{h['area']:,} um2 in {len(h['blocks'])} block instances, {h['transistors']} transistors</td>"
                 + (f"<td>{m['size_um'][0]} x {m['size_um'][1]} um = {ma:,.0f} um2, {m.get('cells')} cells, {m.get('devices')} transistors</td><td><b>{pct(h['area'], ma)}</b></td>" if ma else "<td>-</td><td>-</td>")
                 + "</tr>")
    H.append("</table></div>")
    # ---------------------------------------------------------------- model runs
    H.append("""<h2>2. Runs with the agents</h2>
<p>Each run resumes the last clean run of the design (the "run it starts from") with a digital-only architecture round: the partition and the block layouts stay, the
agent decides which sub-circuits to synthesize, only what changes is laid out again, and the top level is done by the model under test.</p>
<div class="wrap"><table><tr><th>Design, model</th><th>Synthesized by the agent</th><th>Blocks</th><th>Pins aligned with the floorplan</th><th>Outline, area</th><th>Sign-off</th>
<th>Post-route simulation</th><th>Time, tokens</th></tr>""")
    for r in runs:
        if not r["run"]:
            H.append(f"<tr><td><code>{E(r['design'])}</code><br>{E(MODEL[r['who']])}</td><td colspan='7'>not started</td></tr>")
            continue
        syn = "; ".join(f"<code>{E(k)}</code>: template <code>{E(v['template'])}</code> {E(json.dumps(v.get('params') or {}))}, {v['macro'].get('cells')} cells, "
                        f"{v['macro']['size_um'][0]} x {v['macro']['size_um'][1]} um, replaces {v.get('transistors_before')} transistors" for k, v in r["apr"].items()) or \
              "<span class='bad'>nothing</span>"
        syn += f"<br><span class='dim'>{len(r['calls'])} call(s) to synthesize_block, {len(r['refused'])} refused with a reason</span>"
        b = r["blocks"]
        blk = (f"{b.get('n_layouts')} layouts: {len(b.get('by_agents') or [])} by agents (reused or new), {len(b.get('by_synthesis') or [])} by synthesis"
               + (f", scripted fallback {E(', '.join(b.get('by_scripted_fallback')))}" if b.get("by_scripted_fallback") else "")
               + (f", <span class='bad'>failed {E(', '.join(b.get('failed')))}</span>" if b.get("failed") else "")) if b.get("n_layouts") else "in progress"
        pins = "; ".join((f"{E(x['block'])}: misalignment {x['misalignment_um'][0]} &rarr; {x['misalignment_um'][1]} um, top wire {x['top_wire_um'][0]} &rarr; {x['top_wire_um'][1]} um"
                           + (f" <span class='dim'>({E(x['note'])})</span>" if x.get("note") else "")
                          if x.get("moved") else f"{E(x['block'])}: not moved ({E(str(x.get('why'))[:80])})") for x in (r["pins"] or [])) or "-"
        if r["size"]:
            a1, a0 = r["size"][0] * r["size"][1], (r["bsize"][0] * r["bsize"][1] if r["bsize"] else None)
            sz = f"{r['size'][0]} x {r['size'][1]} um<br><b>{a1:,.0f} um2</b>" + (f"<br>run it starts from: {a0:,.0f} um2 ({pct(a0, a1)})" if a0 else "")
        else:
            sz = "-"
        so = r["signoff"]
        sg = (f"<span class='{'ok' if so.get('clean') else 'bad'}'>{'clean' if so.get('clean') else 'NOT clean'}</span>: Magic DRC {(so.get('drc_magic') or {}).get('count')}, "
              f"KLayout DRC {(so.get('drc_klayout') or {}).get('count')}, LVS {E(str((so.get('lvs') or {}).get('result')))}") if r["finished"] else "run not finished"
        tok = r["llm"]
        tt = (f"{hms(r['wall'])}" if r["wall"] else "-") + (f"<br>{((tok.get('input') or 0) + (tok.get('output') or 0)) / 1e6:.1f} M tokens" if tok.get("input") else "")
        H.append(f"<tr><td><code>{E(r['design'])}</code><br>{E(MODEL[r['who']])}<br><code>{E(r['run'])}</code></td><td>{syn}</td><td>{blk}</td><td>{pins}</td><td>{sz}</td>"
                 f"<td>{sg}</td><td>{post(r['rec'], r['run']) if r['finished'] else '-'}<br><span class='dim'>run it starts from: {post(r['brec'])}</span></td><td>{tt}</td></tr>")
    H.append("</table></div>")
    H.append(NOTES_RUNS)
    for r in runs:
        if r["run"] and r["finished"]:
            new, old = os.path.join(r["run"], "signoff", f"{r['design']}.png"), os.path.join(r["base"], "signoff", f"{r['design']}.png")
            tag = f"{r['design']}_{r['who']}"
            for src, nm in ((new, f"layout_{tag}_digital.png"), (old, f"layout_{tag}_before.png")):
                if os.path.exists(os.path.join(ROOT, src)):
                    shutil.copy(os.path.join(ROOT, src), os.path.join(OUT, nm))
            H.append(f"<h3>{E(r['design'])}, {E(MODEL[r['who']])}</h3><div class='two'>"
                     + img(new, f"with the synthesized block: {r['size'][0]} x {r['size'][1]} um" if r["size"] else "with the synthesized block", 520)
                     + img(old, f"the run it starts from: {r['bsize'][0]} x {r['bsize'][1]} um" if r["bsize"] else "the run it starts from", 520)
                     + "".join(img(a, c, 300) for a, c in macro_png(r["run"], tag)) + "</div>")
    # ---------------------------------------------------------------- the flow by itself
    H.append("""<h2>3. The synthesis and place-and-route flow by itself (no model)</h2>
<p><code>tests/digital_flow_test.py</code>: every build below is Magic DRC clean and LVS-clean against the cells expanded to transistors, every pin a full-height met3
column, no met4 / met5.</p><div class="wrap"><table><tr><th>Build</th><th>Cells</th><th>Transistors</th><th>Outline</th><th>Utilization</th><th>DRC / LVS</th><th>Time</th></tr>""")
    td = os.path.join(ROOT, "runs", "_scripted", "digital_flow_test")
    for n in sorted(os.listdir(td)) if os.path.isdir(td) else []:
        m = J(os.path.join(td, n, "macro.json"))
        if m:
            H.append(f"<tr><td><code>{E(n)}</code></td><td>{m.get('cells')}</td><td>{m.get('devices')}</td><td>{m['size_um'][0]} x {m['size_um'][1]} um</td><td>{m.get('utilization')}</td>"
                     f"<td>{m.get('drc_magic')} / {'match' if (m.get('lvs') or {}).get('match') else 'NO'}</td><td>{m.get('seconds')} s</td></tr>")
    H.append("</table></div>")
    H.append(NOTES_FLOW)
    H.append(img("runs/_scripted/apr_flow_test/signoff/pll_shi2007.png", "tests/apr_flow_test.py: pll_shi2007 with its divide-by-7 as a synthesized block (the small dense cell left of the middle), "
                                                                         "packed, routed and signed off without a model", 520))
    # ---------------------------------------------------------------- templates
    H.append("""<h2>4. The Verilog templates</h2><div class="wrap"><table><tr><th>Template</th><th>For</th><th>Replaces</th><th>Parameters</th><th>Cells, area with defaults</th></tr>""")
    for t in tm:
        H.append(f"<tr><td><code>{E(t['name'])}</code></td><td>{E(', '.join(t.get('circuit_types') or []))}</td><td>{E(str(t.get('replaces')))}</td>"
                 f"<td>{E(', '.join(str(p['name']) + '=' + str(p.get('default')) for p in t.get('parameters') or []))}</td>"
                 f"<td>{t.get('cells_default')}, {t.get('area_um2_default')} um2</td></tr>")
    H.append("</table></div>")
    H.append(NOTES_END)
    H.append("</body></html>")
    open(os.path.join(OUT, "index.html"), "w").write("\n".join(H))
    json.dump([{k: v for k, v in r.items() if k in ("who", "design", "run", "base", "size", "bsize", "hand", "wall", "finished")}
               | {"synthesized": {k: {"template": v["template"], "params": v.get("params"), "cells": v["macro"].get("cells"), "size_um": v["macro"].get("size_um")}
                                  for k, v in r["apr"].items()}, "pins": r["pins"],
                  "signoff": {"clean": r["signoff"].get("clean"), "drc_magic": (r["signoff"].get("drc_magic") or {}).get("count"),
                              "lvs": (r["signoff"].get("lvs") or {}).get("result")}} for r in runs], open(os.path.join(OUT, "runs.json"), "w"), indent=1, default=str)
    print("wrote", os.path.join(OUT, "index.html"), os.path.getsize(os.path.join(OUT, "index.html")) // 1024, "kB")


NOTES_TOP = ""
NOTES_RUNS = ""
NOTES_FLOW = ""
NOTES_END = ""
for _f in ("notes.py",):                                   # the hand-written text of the page (results/add_digital_flow/notes.py)
    _p = os.path.join(OUT, _f)
    if os.path.exists(_p):
        exec(open(_p).read())

if __name__ == "__main__":
    main()
