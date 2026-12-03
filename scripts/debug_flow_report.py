#!/usr/bin/env python3
"""The debugger compared on the same layouts: one page and one table for an evaluation made with scripts/debug_flow_eval.sh.

  python3 scripts/debug_flow_report.py --tsv logs/debug_flow/<tag>_runs.tsv --out results/debug/debug_flow_add [--pages]

Per design: the base run (every agent as configured, no debugger round) and the debugger's rounds on its layout with the debugger
agent thinking off and thinking on. For each: DRC / LVS, size, the simulated metrics (schematic, extracted C, extracted R+C),
which of them are degraded (more than 20 % worse than the schematic, a lost target, or not measurable), what the debugger
diagnosed, which stage was done again, whether the round was kept, time and tokens.
Writes <out>/index.html (self-contained), <out>/summary.md, <out>/summary.json; with --pages also the step-by-step page of every
run (scripts/trace_html.py): <out>/<design>_base.html, <out>/<design>_debugger_thinking_<on|off>.html. Needs PIL (system python3)."""
import argparse, csv, glob, html, json, os, subprocess, sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import trace_html as T

E = html.escape


def rec_of(run):
    try:
        return json.load(open(os.path.join(run, "run_record.json")))
    except Exception:
        return None


def run_dir_from_log(log):
    try:
        for l in open(log):
            if "] run dir " in l:
                return l.split("] run dir ", 1)[1].split()[0].strip()
    except Exception:
        pass
    return None


def tokens(run):
    """(tokens, model calls) of a run folder and of the rounds inside it, per role."""
    out = {}
    for f in [os.path.join(run, "run_record.json")] + sorted(glob.glob(os.path.join(run, "*_round_*", "run_record.json"))):
        try:
            st = (json.load(open(f)).get("stats") or {}).get("tokens") or {}
        except Exception:
            continue
        for role, v in st.items():
            o = out.setdefault(role, {"tokens": 0, "calls": 0, "seconds": 0.0})
            o["tokens"] += v.get("prompt", 0) + v.get("completion", 0)
            o["calls"] += v.get("calls", 0)
            o["seconds"] += v.get("seconds", 0.0)
    return out


def degraded(so):
    sys.path.insert(0, ROOT)
    try:
        from ola import debug as DBG
        d = DBG.degraded(so)
        return d, DBG.perf_miss(d)
    except Exception:
        return [], None


def facts(run):
    """What the tables show of one run folder."""
    rec = rec_of(run)
    if not rec:
        return None
    so = rec.get("signoff") or {}
    fin = (((so.get("metrics") or {}).get("routing") or {}).get("final") or {})
    deg, miss = degraded(so)
    tk = tokens(run)
    td = (rec.get("stages") or {}).get("target_debug") or {}
    return {"run": os.path.relpath(run, ROOT), "design": rec.get("design"), "model": rec.get("model"),
            "drc_magic": (so.get("drc_magic") or {}).get("count"), "drc_klayout": (so.get("drc_klayout") or {}).get("count"),
            "lvs": (so.get("lvs") or {}).get("result"), "clean": so.get("clean"),
            "size_um": [fin.get("width_um"), fin.get("height_um")], "area_um2": fin.get("area_um2"),
            "views": ((so.get("postsim") or {}).get("views") or {}), "degraded": deg, "miss": miss,
            "wall_clock_s": rec.get("wall_clock_s"), "tokens": tk, "tokens_total": sum(v["tokens"] for v in tk.values()),
            "rounds": td.get("rounds") or [], "ended": td.get("ended"), "debugger_thinking": td.get("debugger_thinking"),
            "before": (rec.get("stages") or {}).get("performance_before_debug")}


def fmt(v):
    if v is None:
        return "-"
    if isinstance(v, (int, float)):
        return f"{v:.4g}"
    return E(str(v))


def metric_table(cols):
    """cols: [(label, views dict, degraded list)] -> one table, a metric per row, C and R+C per column; degraded cells are marked."""
    sch = next((c[1].get("sch") for c in cols if isinstance(c[1].get("sch"), dict)), {}) or {}
    names = [m for m, v in sch.items() if isinstance(v, (int, float))]
    H = ['<table class="rules"><tr><th rowspan="2">Metric</th><th rowspan="2">Schematic</th>'
         + "".join(f'<th colspan="2">{E(l)}</th>' for l, _, _ in cols) + "</tr><tr>" + "<th>C</th><th>R+C</th>" * len(cols) + "</tr>"]
    for m in names:
        row = [f"<td>{E(m)}</td><td>{fmt(sch.get(m))}</td>"]
        for _, V, deg in cols:
            d = next((x for x in deg if x["metric"] == m), None)
            for v, key in (("pex", "worse_pct_C"), ("rc", "worse_pct_RC")):
                view = V.get(v) if isinstance(V.get(v), dict) else {}
                val = view.get(m) if "error" not in view else None
                bad = d is not None and ((d.get(key) or 0) > 20 or (m in view and val is None) or (key not in d and "target" in d.get("why", "")))
                w = f' <span class="dim">({d[key]:+.0f} %)</span>' if d is not None and isinstance(d.get(key), (int, float)) and abs(d[key]) >= 1 else ""
                row.append(f'<td class="{"st-FAIL" if bad else ""}">{"not measurable" if (m in view and val is None) else fmt(val)}{w}</td>')
        H.append("<tr>" + "".join(row) + "</tr>")
    return "\n".join(H) + "</table>"


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--tsv", required=True)
    ap.add_argument("--out", default=os.path.join(ROOT, "results", "debug", "debug_flow_add"))
    ap.add_argument("--pages", action="store_true", help="also write the step-by-step page of every run")
    ap.add_argument("--title", default="The debugger loop on post-route performance")
    a = ap.parse_args()
    os.makedirs(a.out, exist_ok=True)
    rows = list(csv.DictReader(open(a.tsv), delimiter="\t"))
    designs = {}
    for r in rows:
        d = designs.setdefault(r["design"], {"base": os.path.join(ROOT, r["base"]) if not os.path.isabs(r["base"]) else r["base"], "variants": {}})
        rd = run_dir_from_log(os.path.join(ROOT, r["log"]) if not os.path.isabs(r["log"]) else r["log"])
        if rd:
            d["variants"][r["variant"]] = rd
    S, P, toc = {}, [], []
    P.append('<h2 id="what">What was run</h2>')
    toc.append((2, "what", "What was run"))
    P.append("""<p class="intro">Every design was first laid out once by the agents (worker and reviewer, thinking off; no debugger round): the
<b>base</b> layout. On that same layout the <b>debugger</b> then ran twice, as two separate runs: once with the debugger agent thinking
off and once thinking on; every other agent stayed thinking off. A debugger round is: (1) the post-layout simulation is compared with
the schematic; a metric counts as <b>degraded</b> when it is more than 20 % worse with extracted capacitors (C) or with resistors and
capacitors (R+C), when a target the schematic meets is lost, or when it can no longer be measured; (2) the debugger agent reads these
numbers and the extracted parasitics, digs with read-only tools and submits a diagnosis: causes with measured evidence, the stage that
owns them, instructions; (3) that stage and the ones after it are done again by the worker and reviewer with the diagnosis as their
ticket; (4) the new layout is kept only if it is DRC- and LVS-clean and loses less performance. Up to two rounds; the second starts from
the layout that was kept. "Loss" in the tables is one number for a layout: every degraded metric counts its excess over the 20 % limit
(capped at 10 per metric), so 0 means nothing is degraded.</p>""")
    # ---------------------------------------------------------------- summary
    P.append('<h2 id="summary">Summary</h2>')
    toc.append((2, "summary", "Summary"))
    srows, md = [], ["| Design | Run | DRC (Magic / KLayout) | LVS | Area (um2) | Degraded metrics | Loss | Debugger rounds | Time | Tokens |", "|---|---|---|---|---|---|---|---|---|---|"]
    for name, d in designs.items():
        runs = [("base (no debugger)", d["base"])] + [(f"debugger, thinking {v}", d["variants"][v]) for v in ("off", "on") if v in d["variants"]]
        S[name] = {}
        for lab, rd in runs:
            f = facts(rd)
            if not f:
                srows.append(f"<tr><td>{E(name)}</td><td>{E(lab)}</td><td colspan='8' class='dim'>no record yet ({E(os.path.relpath(rd, ROOT))})</td></tr>")
                continue
            S[name][lab] = f
            rd_txt = "; ".join(f"round {r.get('round')}: {r.get('owner_stage')} done again, {'kept' if r.get('result') == 'adopted' else 'not kept'}"
                               for r in f["rounds"]) or ("-" if lab.startswith("base") else (f["ended"] or "-"))
            lvs = "match" if "match uniquely" in str(f["lvs"]) else str(f["lvs"])
            srows.append(f"<tr><td><a href='#{E(name)}'>{E(name)}</a></td><td>{E(lab)}</td><td>{f['drc_magic']} / {f['drc_klayout']}</td><td>{E(lvs)}</td>"
                         f"<td>{fmt(f['area_um2'])}</td><td>{len(f['degraded'])}</td><td><b>{fmt(f['miss'])}</b></td><td>{E(rd_txt)}</td>"
                         f"<td>{T._clock(f['wall_clock_s'] or 0)}</td><td>{f['tokens_total'] / 1e6:.1f} M</td></tr>")
            md.append(f"| {name} | {lab} | {f['drc_magic']} / {f['drc_klayout']} | {lvs} | {fmt(f['area_um2'])} | {len(f['degraded'])} | {fmt(f['miss'])} | {rd_txt} | "
                      f"{T._clock(f['wall_clock_s'] or 0)} | {f['tokens_total'] / 1e6:.1f} M |")
    P.append('<table class="rules"><tr><th>Design</th><th>Run</th><th>DRC (Magic / KLayout)</th><th>LVS</th><th>Area (um2)</th><th>Degraded metrics</th>'
             '<th>Loss</th><th>Debugger rounds</th><th>Time</th><th>Tokens</th></tr>' + "".join(srows) + "</table>")
    P.append('<p class="dim">Time and tokens of a debugger run cover its rounds only (diagnosis, the stage done again, sign-off and simulation of the new layout); '
             'the base run is not counted again.</p>')
    # ---------------------------------------------------------------- per design
    for name, d in designs.items():
        F = S.get(name) or {}
        P.append(f'<h2 id="{E(name)}">{E(name)}</h2>')
        toc.append((2, name, name))
        cols = [(lab.replace(" (no debugger)", ""), f["views"], f["degraded"]) for lab, f in F.items() if f["views"]]
        if cols:
            P.append('<h3>Simulated metrics</h3><p class="dim">Red: degraded (more than 20 % worse than the schematic, a lost target, or not measurable). '
                     'In brackets: how much worse than the schematic.</p>' + metric_table(cols))
        else:
            P.append("<p>No post-layout simulation in these runs.</p>")
        for lab, f in F.items():
            if lab.startswith("base"):
                continue
            a_ = f"{name}-{'on' if lab.endswith('on') else 'off'}"
            P.append(f'<h3 id="{E(a_)}">{E(lab)}</h3>')
            toc.append((3, a_, lab))
            dbg = f["tokens"].get("debugger") or {}
            P.append(f"<p>Run <code>{E(f['run'])}</code>. Loss before {fmt((f.get('before') or {}).get('miss'))}, after <b>{fmt(f['miss'])}</b>. "
                     f"The debugger agent used {dbg.get('calls', 0)} model calls, {dbg.get('tokens', 0) / 1e6:.2f} M tokens and {dbg.get('seconds', 0):.0f} s of model time. "
                     f"The loop ended with: {E(str(f['ended']))}.</p>")
            for r in f["rounds"]:
                dg = r.get("diagnosis") or {}
                ag = dg.get("agent") or {}
                P.append(f'<div class="round"><b>Round {r.get("round")}</b>: diagnosis by {E(str(dg.get("by")))} '
                         f'({ag.get("steps")} model calls, diagnosis {fmt(dg.get("seconds"))} s). Owner stage <b>{E(str(r.get("owner_stage")))}</b>, '
                         f'done again in {fmt(r.get("seconds"))} s. Loss {fmt((r.get("before") or {}).get("miss"))} &rarr; {fmt((r.get("after") or {}).get("miss"))}; '
                         f'degraded {len((r.get("before") or {}).get("degraded") or [])} &rarr; {len((r.get("after") or {}).get("degraded") or [])}; '
                         f'clean after: {r.get("clean_after")}. Result: <b class="{"st-PASS" if r.get("result") == "adopted" else "st-FAIL"}">{E(str(r.get("result")))}</b>.'
                         + (f"<p><b>Diagnosis.</b> {E(str(dg.get('summary')))}</p>" if dg.get("summary") else "")
                         + ("<p><b>Causes named:</b> " + E(", ".join(map(str, r.get("causes") or []))) + "</p>" if r.get("causes") else "")
                         + ("<p><b>Instructions to the worker:</b></p><ul>" + "".join(f"<li>{E(str(i))}</li>" for i in dg.get("instruction") or []) + "</ul>" if dg.get("instruction") else "")
                         + (f'<p class="bad">{E(str(r.get("error")))}</p>' if r.get("error") else "") + "</div>")
            if not f["rounds"]:
                P.append(f"<p>No round was run: {E(str(f['ended']))}.</p>")
        pics = []
        for lab, f in F.items():
            p = os.path.join(ROOT, f["run"], "signoff", f"{name}.png")
            if os.path.exists(p):
                pics.append(T.img(p, f"{name}: {lab}, {fmt(f['area_um2'])} um2", maxpx=900))
        if pics:
            P.append("<h3>Layouts</h3>" + "".join(pics))
        if a.pages:
            links = []
            for lab, f in F.items():
                fn = f"{name}_{'base' if lab.startswith('base') else 'debugger_thinking_' + ('on' if lab.endswith('on') else 'off')}.html"
                cmd = [sys.executable, os.path.join(ROOT, "scripts", "trace_html.py"), os.path.join(ROOT, f["run"]), "--out", os.path.join(a.out, fn)]
                if not lab.startswith("base"):
                    cmd.append("--no-chain")
                r = subprocess.run(cmd, capture_output=True, text=True)
                if r.returncode == 0:
                    links.append(f'<a href="{E(fn)}">{E(lab)}: every step</a>')
                else:
                    links.append(f'<span class="dim">{E(lab)}: page not built ({E((r.stderr or "").strip().splitlines()[-1][:160] if r.stderr else "error")})</span>')
            P.append("<p>" + " &middot; ".join(links) + "</p>")
        else:
            P.append("<p class='dim'>Step-by-step pages: " + ", ".join(f"<code>{E(name)}_{'base' if lab.startswith('base') else 'debugger_thinking_' + ('on' if lab.endswith('on') else 'off')}.html</code>"
                                                                      for lab in F) + " in this folder (when built with --pages).</p>")
    nav = "<b>Debugger loop</b><hr>" + "".join(f'<a class="l{lv}" href="#{E(a_)}">{E(t)}</a>' for lv, a_, t in toc)
    page = T.page(E(a.title), "The same finished layouts, debugged twice: debugger agent thinking off and thinking on.", nav, P)
    open(os.path.join(a.out, "index.html"), "w").write(page)
    open(os.path.join(a.out, "summary.md"), "w").write("# " + a.title + "\n\n" + "\n".join(md) + "\n")
    json.dump(S, open(os.path.join(a.out, "summary.json"), "w"), indent=1, default=str)
    print(f"{os.path.join(a.out, 'index.html')} ({os.path.getsize(os.path.join(a.out, 'index.html')) / 1e6:.1f} MB); summary.md, summary.json")


if __name__ == "__main__":
    main()
