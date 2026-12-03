#!/usr/bin/env python3
"""Before / after pictures of trim_wires on finished layouts: one self-contained HTML page.

  $OLA_PY scripts/trim_before_after_html.py --out results/debug/trim_wires_before_after.html \\
      "label=run folder" ["label=PLL run folder" ...]

A cell run: its sign-off snapshot is drawn, measured, trimmed (Toolbox.trim_wires: every wire cut back to its last connection,
matched pairs kept as equal as they were), drawn and measured again. A PLL run (it has top_design.json): the same on its top
level. Nothing in the run folder is changed; the work is done in runs/_scripted/trim_before_after/."""
import argparse, base64, glob, html, json, os, shutil, sys
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from ola import config as C, design as D, state as S, engine as E, tools as TL, metrics as M


def one(label, run, work):
    rec = json.load(open(os.path.join(run, "run_record.json")))
    name = rec["design"]
    top = os.path.exists(os.path.join(run, "top_design.json"))
    d = D.Design(name, os.path.join(run, "top_design.json")) if top else D.Design(name)
    out = os.path.join(work, label.replace(" ", "_").replace("/", "_"))
    shutil.rmtree(out, ignore_errors=True)
    os.makedirs(out)
    st = S.StateStore(d.name, out)
    st.restore(os.path.join(run, "signoff", "layout_state.json") if top else sorted(glob.glob(os.path.join(run, "snapshots", "*signoff*.json")))[-1])
    for w in st.s["wires"]:
        w.pop("stub", None)
    eng = E.Engine(d, st, os.path.join(out, "work"))
    tb = TL.Toolbox(d, st, eng, out)
    tb.stage, tb.top_level = "routing", top

    def facts(tag):
        bb = eng.layout_bbox()
        le = eng.loose_ends()
        f = {"w": round(bb[2] - bb[0], 2), "h": round(bb[3] - bb[1], 2), "area": round((bb[2] - bb[0]) * (bb[3] - bb[1]), 1),
             "wire": round(sum(max(w["rect"][2] - w["rect"][0], w["rect"][3] - w["rect"][1]) for w in st.s["wires"]), 1),
             "dead": le["dangling_um"], "stubs": round(sum(x["um"] for x in le["stubs"]), 1),
             "drc": eng.drc_magic("all")["count"], "kdrc": eng.drc_klayout()["count"], "lvs": eng.lvs().get("result"),
             "pairs": {"/".join(p["nets"]): p["length_diff_pct"] for p in M.routing(eng)["matched_net_pairs"] if p["length_diff_pct"] is not None}}
        try:
            ex = tb.extraction(False)
            f["net_C"] = round(sum(ex["net_C_fF"].values()), 1)
        except Exception:
            f["net_C"] = None
        f["png"] = os.path.join(out, tag + ".png")
        eng.render_gds(f["png"])
        return f
    b = facts("before")
    t = tb.trim_wires()
    a = facts("after")
    return {"label": label, "design": name, "run": os.path.relpath(run, C.ROOT) if hasattr(C, "ROOT") else run, "top": top, "model": rec.get("model"),
            "before": b, "after": a, "trim": {k: v for k, v in t.items() if k != "largest"}, "largest": t.get("largest", [])}


CSS = """
:root{--bg:#fbfbf9;--fg:#1d1d1b;--mut:#66665f;--line:#d9d8d2;--card:#ffffff;--good:#1f6f43;--acc:#8a4b14}
@media (prefers-color-scheme: dark){:root:not([data-theme="light"]){--bg:#161615;--fg:#ecebe6;--mut:#a3a29a;--line:#3a3a36;--card:#1f1f1d;--good:#6fcf97;--acc:#e0a36b}}
body{background:var(--bg);color:var(--fg);font:15px/1.5 system-ui,sans-serif;margin:0;padding:24px 16px}
main{max-width:1500px;margin:0 auto}h1{font-size:22px;margin:0 0 6px}h2{font-size:18px;margin:34px 0 4px}
p{max-width:70em;margin:6px 0}.mut{color:var(--mut)}.pair{display:grid;grid-template-columns:1fr 1fr;gap:14px;margin-top:10px}
@media (max-width:800px){.pair{grid-template-columns:1fr}}
figure{margin:0;background:var(--card);border:1px solid var(--line);border-radius:6px;padding:8px}
figure img{width:100%;height:auto;display:block;background:#fff;border-radius:3px}figcaption{font-size:13px;color:var(--mut);margin-top:6px}
table{border-collapse:collapse;margin:10px 0;font-size:14px}td,th{border-bottom:1px solid var(--line);padding:4px 12px 4px 0;text-align:left;vertical-align:top}
th{color:var(--mut);font-weight:600}td.n{text-align:right;font-variant-numeric:tabular-nums}.good{color:var(--good);font-weight:600}
code{font:13px ui-monospace,monospace}
"""


def page(rows, title, note):
    e = html.escape
    pc = lambda x, y: (f"{(y - x) / x * 100:+.0f} %" if x else "")
    h = [f"<!doctype html><html lang='en'><head><meta charset='utf-8'><meta name='viewport' content='width=device-width,initial-scale=1'><title>{e(title)}</title><style>{CSS}</style></head><body><main>",
         f"<h1>{e(title)}</h1><p>{e(note)}</p>",
         "<table><tr><th>Layout</th><th>Dead-end wire</th><th>Routed wire (um)</th><th>Outline (um)</th><th>Area (um2)</th><th>Wire capacitance on signal nets (fF)</th><th>DRC Magic / KLayout, LVS after</th></tr>"]
    for r in rows:
        b, a = r["before"], r["after"]
        clean = a["drc"] == 0 and a["kdrc"] == 0 and "match" in str(a["lvs"]).lower() and "not" not in str(a["lvs"]).lower()
        h.append(f"<tr><td>{e(r['label'])}</td><td class='n'>{b['dead']} um &rarr; {a['dead']} um</td><td class='n'>{b['wire']} &rarr; {a['wire']} ({pc(b['wire'], a['wire'])})</td>"
                 f"<td class='n'>{b['w']} x {b['h']} &rarr; {a['w']} x {a['h']}</td><td class='n'>{b['area']} &rarr; {a['area']} ({pc(b['area'], a['area'])})</td>"
                 f"<td class='n'>{b['net_C']} &rarr; {a['net_C']}</td><td class='{'good' if clean else ''}'>{a['drc']} / {a['kdrc']}, {e(str(a['lvs']))}</td></tr>")
    h.append("</table>")
    for r in rows:
        b, a, t = r["before"], r["after"], r["trim"]
        h.append(f"<h2>{e(r['label'])}</h2><p class='mut'><code>{e(r['design'])}</code>, run <code>{e(r['run'])}</code>{' (top level of the PLL)' if r['top'] else ''}, made by {e(str(r['model']))}.</p>")
        h.append(f"<p>{t.get('wires_shortened', 0)} wires cut back, {t.get('wires_removed', 0)} removed (attached at one place only), {t.get('vias_removed', 0)} vias removed. "
                 f"Most on: {e(', '.join(f'{n} {u} um' for n, u in list((t.get('by_net_um') or {}).items())[:6]))}.</p>")
        kept = [k for k in t.get("matched_pairs_kept_equal", []) if "um" in k]
        if kept:
            h.append("<p>Matched pairs kept equal (the net that lost more keeps this much of its cut-off end, inside the outline): " +
                     e("; ".join(f"{'/'.join(k['nets'])}: {k['um']} um on {k['kept_on']} (length difference {k['length_diff_pct']['before']} % before, "
                                 f"{k['length_diff_pct']['cut_to_the_last_connection']} % if cut fully, {k['length_diff_pct']['now']} % now)" for k in kept)) + ".</p>")
        worse = {k: (b["pairs"][k], a["pairs"].get(k)) for k in b["pairs"] if a["pairs"].get(k) is not None and a["pairs"][k] > b["pairs"][k] + 1.0 and a["pairs"][k] >= 5.0}
        if worse:
            h.append("<p>Pairs whose length difference is larger now (their equality depended on a dead end that would stick out of the outline): " +
                     e("; ".join(f"{k}: {v[0]} % -> {v[1]} %" for k, v in worse.items())) + ".</p>")
        img = lambda f: "data:image/png;base64," + base64.b64encode(open(f, "rb").read()).decode()
        h.append(f"<div class='pair'><figure><img src='{img(b['png'])}' alt='layout before the trim'><figcaption>Before: {b['w']} x {b['h']} um, {b['wire']} um of wire, {b['dead']} um of it dead ends</figcaption></figure>"
                 f"<figure><img src='{img(a['png'])}' alt='layout after the trim'><figcaption>After: {a['w']} x {a['h']} um, {a['wire']} um of wire, {a['stubs']} um kept as tuning stubs</figcaption></figure></div>")
    h.append("</main></body></html>")
    return "\n".join(h)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("items", nargs="+", help='"label=run folder"')
    ap.add_argument("--out", required=True)
    ap.add_argument("--title", default="Wires cut back to their last connection: before and after")
    ap.add_argument("--note", default="Each layout is one that a run signed off; trim_wires is applied to it afterwards. The same step now runs inside the flows at the end of routing.")
    a = ap.parse_args()
    work = os.path.join(C.RUNS_DIR, "_scripted", "trim_before_after")
    rows = []
    for it in a.items:
        label, run = it.split("=", 1)
        r = one(label, os.path.abspath(run), work)
        rows.append(r)
        print(label, "dead", r["before"]["dead"], "->", r["after"]["dead"], "area", r["before"]["area"], "->", r["after"]["area"], "wire", r["before"]["wire"], "->", r["after"]["wire"],
              "DRC", r["after"]["drc"], r["after"]["kdrc"], "LVS", r["after"]["lvs"], flush=True)
    json.dump(rows, open(os.path.join(work, "rows.json"), "w"), indent=1, default=str)
    os.makedirs(os.path.dirname(os.path.abspath(a.out)), exist_ok=True)
    open(a.out, "w").write(page(rows, a.title, a.note))
    print("wrote", a.out, round(os.path.getsize(a.out) / 1e6, 1), "MB")


if __name__ == "__main__":
    main()
