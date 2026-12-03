#!/usr/bin/env python3
"""One HTML page with the finished layout of every design, one column per model (e.g. thinking on beside thinking off).

  python3 scripts/layout_gallery_html.py --models "qwen3.5-9b=thinking on" "qwen3.5-9b-nothink=thinking off" \
      --since 20261128_0106 --out results/debug/eval_9b_gen2_layouts.html [--records eval_9b_gen2] [--title "..."]

For every design in designs/ and every model the page takes the latest run of that model (run_record.json: "model") that started
at or after --since and reached sign-off, and shows its sign-off picture with Magic DRC, KLayout DRC, LVS, outline, area, run time,
LLM calls and the generator styles the model changed. Runs still going and designs not started yet are listed as such.
Above the layouts of a design stands its schematic: the picture(s) in designs/<name>/images that the agents get with the task
(for a hierarchical design the block diagram, with the sheets of its cells folded below it).
--records <folder next to the page>: when <folder>/<design>__<model>.html exists (scripts/trace_html.py), the layout links to it;
--make-records writes the missing ones first (every input, reply, tool result and picture of the run; 3 to 20 MB each).
The page is self-contained (pictures embedded). It reads run folders only. Needs PIL.
"""
import argparse, base64, glob, html, io, json, os, re, subprocess, sys, time
from PIL import Image
Image.MAX_IMAGE_PIXELS = None

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
E = html.escape
DEFAULT_STYLE = {"supply": "ring", "tracks": "over", "ring_gap": "tight"}


def embed(path, maxpx, colours=64):
    im = Image.open(path).convert("RGB")
    w, h = im.size
    s = min(1.0, maxpx / max(w, h))
    if s < 1.0:
        im = im.resize((max(1, int(w * s)), max(1, int(h * s))), Image.LANCZOS)
    b = io.BytesIO()
    im.quantize(colours).save(b, "PNG", optimize=True)
    return base64.b64encode(b.getvalue()).decode(), im.size


def load(p):
    try:
        with open(p) as f:
            return json.load(f)
    except Exception:
        return None


def find_run(design, model, since):
    """(state, run folder, record, signoff): state is 'done', 'running' or 'none'."""
    running = None
    for r in sorted(glob.glob(os.path.join(ROOT, "runs", design, "2*")), reverse=True):
        if os.path.basename(r)[:len(since)] < since:
            break
        rec = load(os.path.join(r, "run_record.json"))
        if rec is None:
            # a run that has not written its record yet: it belongs to this model when its calls name the model
            if running is None and _calls_model(r) == model:
                running = r
            continue
        if rec.get("model") != model:
            continue
        so = load(os.path.join(r, "signoff", "signoff.json"))
        if so is not None:
            return "done", r, rec, so
        if running is None:           # the record is written from the start of a run: no sign-off yet means it is still going
            running = r
    return ("running", running, None, None) if running else ("none", None, None, None)


def _calls_model(run):
    """The model of a run that has no record yet: the job logs (logs/eval_<model>_cells_*.log, ..._plls*.log) name its folder."""
    for p in glob.glob(os.path.join(ROOT, "logs", "eval_*_cells_*.log")) + glob.glob(os.path.join(ROOT, "logs", "eval_*_plls*.log")):
        try:
            with open(p, errors="replace") as f:
                if run not in f.read():
                    continue
        except Exception:
            continue
        m = re.match(r"eval_(.+?)_(?:cells_\d+|plls.*)\.log$", os.path.basename(p))
        if m:
            return m.group(1)
    return None


def facts(rec, so):
    dm, dk, lvs = so.get("drc_magic") or {}, so.get("drc_klayout") or {}, so.get("lvs") or {}
    bb = dm.get("bbox_um")
    w = h = area = None
    if bb:
        w, h = bb[2] - bb[0], bb[3] - bb[1]
        area = w * h
    comps = ((so.get("metrics") or {}).get("components") or {})
    changed = {c: {k: v for k, v in (d.get("style") or {}).items() if DEFAULT_STYLE.get(k) != v} for c, d in comps.items()}
    changed = {c: v for c, v in changed.items() if v}
    st = rec.get("stats") or {}
    tg = so.get("targets") or {}
    ps = so.get("postsim") or {}
    return {
        "magic": dm.get("count"), "klayout": dk.get("count"), "lvs_ok": bool(lvs.get("match")), "lvs": lvs.get("result", "?"),
        "clean": bool(so.get("clean")), "w": w, "h": h, "area": area,
        "seconds": rec.get("wall_clock_s") or st.get("wall_clock_s"), "calls": st.get("llm_calls"), "tokens": st.get("tokens_total"),
        "tools": st.get("tool_calls"), "set_style": (st.get("tool_calls_by_name") or {}).get("set_style", 0), "styles": changed,
        "open": sorted((lvs.get("open_nets") or {}).keys()), "shorts": lvs.get("shorts") or [],
        "targets_checked": tg.get("checked"), "targets_lost": tg.get("lost_after_layout") or [], "targets_met": tg.get("met"),
        "postsim": ps,
    }


def schematic_html(design, a):
    """The pictures the agents were given with the design (designs/<name>/images): the first one shown, further ones folded."""
    d = os.path.join(ROOT, "designs", design, "images")
    lst = (load(os.path.join(d, "images.json")) or {}).get("images") or []
    lst = [e for e in lst if os.path.exists(os.path.join(d, e.get("file", "")))]
    if not lst:
        return ""

    def fig(e, maxpx):
        data, (w, h) = embed(os.path.join(d, e["file"]), maxpx, colours=96)
        cap = e.get("title") or e["file"]
        return (f'<figure class="sch"><img loading="lazy" src="data:image/png;base64,{data}" width="{w}" height="{h}" alt="{E(cap)}">'
                f'<figcaption>{E(cap)}</figcaption></figure>')
    first, rest = lst[0], lst[1:]
    kind = "block diagram" if first.get("kind") == "block_diagram" else "schematic"
    out = [f'<div class="schem"><h4>{kind} <span class="dim">· the picture the agents get with the design</span></h4>', fig(first, a.schematic_px)]
    if first.get("how_to_read"):
        out.append(f'<p class="note">{E(first["how_to_read"])}</p>')
    if rest:
        out.append(f'<details><summary>{len(rest)} more sheet(s): the schematic of every cell</summary>'
                   + "".join(fig(e, a.sheet_px) for e in rest) + "</details>")
    out.append("</div>")
    return "".join(out)


def dur(s):
    if s is None:
        return "–"
    s = int(s)
    return f"{s // 3600} h {s % 3600 // 60:02d} min" if s >= 3600 else f"{s // 60} min {s % 60:02d} s"


def num(v, d=0):
    return "–" if v is None else f"{v:,.{d}f}"


CSS = """
:root{--bg:#f6f7f9;--card:#fff;--ink:#1b1f24;--dim:#5b6470;--line:#d9dee5;--ok:#1a7f37;--bad:#c0392b;--warn:#9a6700;--acc:#0b5cad;--chip:#eef1f5}
@media (prefers-color-scheme: dark){:root{--bg:#14171b;--card:#1c2026;--ink:#e6e9ee;--dim:#9aa4b2;--line:#323943;--ok:#4cc26b;--bad:#ff7b6b;--warn:#e0b341;--acc:#6db3f2;--chip:#262c34}}
*{box-sizing:border-box}
body{margin:0;background:var(--bg);color:var(--ink);font:15px/1.5 system-ui,-apple-system,"Segoe UI",Roboto,sans-serif}
main{max-width:1700px;margin:0 auto;padding:24px 20px 80px}
h1{font-size:24px;margin:0 0 4px}h2{font-size:18px;margin:36px 0 10px}h3{font-size:16px;margin:0}
.dim{color:var(--dim)}.ok{color:var(--ok)}.bad{color:var(--bad)}.warn{color:var(--warn)}
a{color:var(--acc)}
.tiles{display:flex;flex-wrap:wrap;gap:12px;margin:18px 0}
.tile{background:var(--card);border:1px solid var(--line);border-radius:8px;padding:12px 16px;min-width:210px}
.tile b{display:block;font-size:22px}.tile span{color:var(--dim);font-size:13px}
.scroll{overflow-x:auto;background:var(--card);border:1px solid var(--line);border-radius:8px}
table{border-collapse:collapse;width:100%;font-size:14px}
th,td{padding:6px 10px;border-bottom:1px solid var(--line);text-align:right;white-space:nowrap;font-variant-numeric:tabular-nums}
th{font-weight:600;color:var(--dim);background:var(--chip);position:sticky;top:0}
th:first-child,td:first-child{text-align:left}td.l,th.l{text-align:left}
tr:last-child td{border-bottom:0}th.grp{text-align:center;border-left:1px solid var(--line)}td.sep,th.sep{border-left:1px solid var(--line)}
.design{background:var(--card);border:1px solid var(--line);border-radius:8px;margin:14px 0;padding:14px 16px}
.design>header{display:flex;flex-wrap:wrap;gap:10px;align-items:baseline;margin-bottom:10px}
.cols{display:grid;grid-template-columns:repeat(auto-fit,minmax(340px,1fr));gap:16px}
.run h4{margin:0 0 6px;font-size:14px}
.chip{display:inline-block;background:var(--chip);border-radius:10px;padding:1px 9px;font-size:12.5px;margin:0 4px 4px 0}
.chip.ok{color:var(--ok)}.chip.bad{color:var(--bad)}
figure{margin:8px 0 0}
figure img{max-width:100%;height:auto;max-height:620px;object-fit:contain;display:block;background:#fff;border:1px solid var(--line);border-radius:4px;cursor:zoom-in}
.schem{margin:0 0 14px;padding-bottom:12px;border-bottom:1px solid var(--line)}.schem h4{margin:0 0 6px;font-size:14px}
figure.sch{margin:6px 0}figure.sch img{max-height:560px;width:auto}
figcaption{font-size:13px;color:var(--dim);margin-top:4px}
details{margin-top:8px}summary{cursor:pointer;color:var(--acc);font-size:14px}
.note{font-size:13px;color:var(--dim);margin:6px 0 0}
.empty{border:1px dashed var(--line);border-radius:6px;padding:28px 12px;text-align:center;color:var(--dim)}
#zoom{position:fixed;inset:0;background:rgba(0,0,0,.86);display:none;overflow:auto;z-index:9;cursor:zoom-out;padding:20px}
#zoom img{display:block;margin:0 auto;background:#fff;max-width:none}
#zoom.fit img{max-width:100%;max-height:calc(100vh - 40px);object-fit:contain}
.filter{margin:10px 0}.filter label{margin-right:14px;font-size:14px}
"""

JS = """
const z=document.getElementById('zoom'),zi=z.querySelector('img');
document.querySelectorAll('figure img').forEach(i=>i.addEventListener('click',()=>{zi.src=i.src;z.className='fit';z.style.display='block'}));
zi.addEventListener('click',e=>{e.stopPropagation();z.classList.toggle('fit')});
z.addEventListener('click',()=>{z.style.display='none'});
document.addEventListener('keydown',e=>{if(e.key==='Escape')z.style.display='none'});
const f=document.getElementById('only');
f&&f.addEventListener('change',()=>document.querySelectorAll('.design').forEach(d=>{d.style.display=(!f.checked||d.dataset.clean==='0')?'':'none'}));
"""


def status_html(f):
    if f["clean"]:
        return '<span class="ok">clean</span>'
    why = []
    if f["magic"]:
        why.append(f"Magic DRC {f['magic']}")
    if f["klayout"]:
        why.append(f"KLayout DRC {f['klayout']}")
    if not f["lvs_ok"]:
        why.append("LVS")
    return f'<span class="bad">{E(", ".join(why) or "not clean")}</span>'


def run_card(design, label, model, state, run, rec, so, a, out_dir):
    head = f"<h4>{E(label)} <span class='dim'>· {E(model)}</span></h4>"
    if state == "none":
        return f'<div class="run">{head}<div class="empty">not started yet</div></div>'
    if state == "running":
        return f'<div class="run">{head}<div class="empty">no sign-off yet: run {E(os.path.basename(run))} is still going</div></div>'
    f = facts(rec, so)
    chips = [f'<span class="chip {"ok" if not f["magic"] else "bad"}">Magic DRC {f["magic"]}</span>',
             f'<span class="chip {"ok" if not f["klayout"] else "bad"}">KLayout DRC {f["klayout"]}</span>',
             f'<span class="chip {"ok" if f["lvs_ok"] else "bad"}">LVS: {E(f["lvs"])}</span>']
    if f["area"] is not None:
        chips.append(f'<span class="chip">{f["w"]:.2f} × {f["h"]:.2f} µm = {num(f["area"])} µm²</span>')
    chips.append(f'<span class="chip">{dur(f["seconds"])}</span>')
    if f["calls"] is not None:
        chips.append(f'<span class="chip">{f["calls"]} LLM calls, {num((f["tokens"] or 0) / 1e6, 1)} M tokens</span>')
    notes = []
    if f["open"]:
        notes.append("open nets: " + ", ".join(f["open"]))
    if f["shorts"]:
        notes.append("shorts: " + json.dumps(f["shorts"])[:200])
    if f["targets_lost"]:
        notes.append("targets lost after layout: " + ", ".join(map(str, f["targets_lost"])))
    if f["styles"]:
        notes.append("generator styles changed by the model: " + "; ".join(
            f"{c} ({', '.join(f'{k}={v}' for k, v in s.items())})" for c, s in sorted(f["styles"].items())))
    elif f["set_style"]:
        notes.append(f"set_style called {f['set_style']}× (final layout uses the default styles)")
    name = design
    pic = os.path.join(run, "signoff", f"{name}.png")
    if os.path.exists(pic):
        data, (w, h) = embed(pic, a.max_image_px)
        fig = (f'<figure><img loading="lazy" src="data:image/png;base64,{data}" width="{w}" height="{h}" '
               f'alt="{E(design)} layout, {E(label)}"></figure>')
    else:
        fig = '<div class="empty">no layout picture in the sign-off folder</div>'
    rel = os.path.relpath(run, ROOT)
    links = [f'<span class="dim">{E(rel)}</span>']
    if a.records:
        recf = os.path.join(a.records, f"{design}__{model}.html")
        if os.path.exists(os.path.join(out_dir, recf)):
            links.append(f'<a href="{E(recf)}">step-by-step record</a>')
    return (f'<div class="run">{head}<div>{"".join(chips)}</div>{fig}'
            + "".join(f'<p class="note">{E(n)}</p>' for n in notes)
            + f'<p class="note">{" · ".join(links)}</p></div>')


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--models", nargs="+", required=True, help='served model names, each optionally "name=label"')
    ap.add_argument("--since", default="", help="only runs whose folder name (date_time) is at or after this, e.g. 20261128_0106")
    ap.add_argument("--out", required=True)
    ap.add_argument("--records", default=None, help="folder (relative to the page) with the trace_html.py pages <design>__<model>.html")
    ap.add_argument("--title", default="Finished layouts")
    ap.add_argument("--note", default="", help="one paragraph under the title (plain text)")
    ap.add_argument("--max-image-px", type=int, default=1500)
    ap.add_argument("--no-schematic", action="store_true", help="leave out the schematic pictures of designs/<name>/images")
    ap.add_argument("--schematic-px", type=int, default=1900, help="longer side of the embedded schematic")
    ap.add_argument("--sheet-px", type=int, default=1500, help="longer side of the folded further sheets (cells of a hierarchical design)")
    ap.add_argument("--make-records", action="store_true", help="write the missing --records pages with scripts/trace_html.py first")
    ap.add_argument("--record-image-px", type=int, default=700, help="picture size inside the record pages")
    ap.add_argument("--designs", nargs="+", default=None, help="only these designs (default: every design of designs/)")
    a = ap.parse_args()
    models = [(m.split("=", 1) + [m])[:2] if "=" in m else [m, m] for m in a.models]
    out = os.path.abspath(a.out)
    out_dir = os.path.dirname(out)
    designs = sorted(d for d in os.listdir(os.path.join(ROOT, "designs"))
                     if not d.startswith("_") and os.path.isdir(os.path.join(ROOT, "designs", d)))
    designs = [d for d in designs if not d.startswith("pll_")] + [d for d in designs if d.startswith("pll_")]
    if a.designs:
        designs = [d for d in designs if d in a.designs]

    found = {d: {m: find_run(d, m, a.since) for m, _ in models} for d in designs}
    F = {d: {m: (facts(v[2], v[3]) if v[0] == "done" else None) for m, v in found[d].items()} for d in designs}

    if a.records and a.make_records:      # the step-by-step page of every finished run that has none yet (or an older one)
        os.makedirs(os.path.join(out_dir, a.records), exist_ok=True)
        for d in designs:
            for m, _ in models:
                st, run = found[d][m][0], found[d][m][1]
                recf = os.path.join(out_dir, a.records, f"{d}__{m}.html")
                if st != "done" or (os.path.exists(recf) and os.path.getmtime(recf) >= os.path.getmtime(os.path.join(run, "run_record.json"))):
                    continue
                r = subprocess.run([sys.executable, os.path.join(ROOT, "scripts", "trace_html.py"), run, "--out", recf,
                                    "--max-image-px", str(a.record_image_px)], capture_output=True, text=True)
                print((r.stdout.strip().splitlines() or [f"record of {d} ({m}) failed: {r.stderr.strip()[-300:]}"])[-1], flush=True)

    # ---- totals per model
    tiles = []
    for m, label in models:
        done = [F[d][m] for d in designs if F[d][m]]
        clean = [f for f in done if f["clean"]]
        running = sum(1 for d in designs if found[d][m][0] == "running")
        secs = sum(f["seconds"] or 0 for f in done)
        tiles.append(f'<div class="tile"><span>{E(label)}</span><b>{len(clean)} of {len(done)} clean</b>'
                     f'<span>{len(done)} of {len(designs)} designs finished'
                     + (f', {running} running' if running else '') + f'<br>run time of the finished runs, summed: {dur(secs)}</span></div>')
    if len(models) == 2:
        (m1, l1), (m2, l2) = models
        both = [d for d in designs if F[d][m1] and F[d][m2] and F[d][m1]["clean"] and F[d][m2]["clean"]
                and F[d][m1]["area"] and F[d][m2]["area"]]
        if both:
            a1, a2 = sum(F[d][m1]["area"] for d in both), sum(F[d][m2]["area"] for d in both)
            tiles.append(f'<div class="tile"><span>area, the {len(both)} designs clean in both</span><b>{num(a1)} vs {num(a2)} µm²</b>'
                         f'<span>{E(l1)} vs {E(l2)}</span></div>')

    # ---- table
    cols = ["status", "area µm²", "time", "LLM calls"]
    th1 = '<th rowspan="2">design</th>' + "".join(f'<th class="grp" colspan="{len(cols)}">{E(l)}</th>' for _, l in models)
    th2 = "".join("".join(f'<th class="{"sep" if i == 0 else ""}">{c}</th>' for i, c in enumerate(cols)) for _ in models)
    rows = []
    for d in designs:
        tds = [f'<td><a href="#{E(d)}">{E(d)}</a></td>']
        for m, _ in models:
            st, run = found[d][m][0], found[d][m][1]
            f = F[d][m]
            if f:
                tds += [f'<td class="sep l">{status_html(f)}</td>', f'<td>{num(f["area"])}</td>', f'<td>{dur(f["seconds"])}</td>',
                        f'<td>{f["calls"] if f["calls"] is not None else "–"}</td>']
            else:
                tds += [f'<td class="sep l dim">{"running" if st == "running" else "not started"}</td>', "<td>–</td>", "<td>–</td>", "<td>–</td>"]
        rows.append("<tr>" + "".join(tds) + "</tr>")
    table = f'<div class="scroll"><table><thead><tr>{th1}</tr><tr>{th2}</tr></thead><tbody>{"".join(rows)}</tbody></table></div>'

    # ---- one card per design
    cards = []
    for d in designs:
        if all(found[d][m][0] == "none" for m, _ in models):
            continue
        fs = [F[d][m] for m, _ in models if F[d][m]]
        allclean = bool(fs) and all(f["clean"] for f in fs) and len(fs) == len(models)
        cards.append(f'<section class="design" id="{E(d)}" data-clean="{1 if allclean else 0}"><header><h3>{E(d)}</h3></header>'
                     + ("" if a.no_schematic else schematic_html(d, a)) + '<div class="cols">'
                     + "".join(run_card(d, l, m, *found[d][m], a, out_dir) for m, l in models) + "</div></section>")

    stamp = time.strftime("%Y-%m-%d %H:%M")
    page = f"""<!doctype html><html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>{E(a.title)}</title><style>{CSS}</style></head><body><main>
<h1>{E(a.title)}</h1>
<p class="dim">{E(a.note)} Page written {stamp}; runs started at or after {E(a.since or "any time")}. Above the layouts of each design is its schematic as the agents
received it; each layout picture is the sign-off layout of that run (click any picture to enlarge, click again for full size).</p>
<div class="tiles">{"".join(tiles)}</div>
<h2>All designs</h2>{table}
<h2>Schematics and layouts</h2>
<div class="filter"><label><input type="checkbox" id="only"> show only designs that are not clean in every column</label></div>
{"".join(cards)}
</main><div id="zoom"><img alt="enlarged layout"></div><script>{JS}</script></body></html>"""
    os.makedirs(out_dir, exist_ok=True)
    tmp = out + ".tmp"
    with open(tmp, "w") as fh:
        fh.write(page)
    os.replace(tmp, out)
    nd = sum(1 for d in designs for m, _ in models if F[d][m])
    print(f"wrote {out} ({os.path.getsize(out) / 1e6:.1f} MB): {nd} finished runs of {len(designs)} designs x {len(models)} models")


if __name__ == "__main__":
    main()
