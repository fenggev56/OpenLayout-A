#!/usr/bin/env python3
"""The results page of the comparator work: results/debug/cmp_layout/index.html and summary.json.

  python3 scripts/cmp_layout_report.py [<evaluation tag> ...]          default: cmp_eval_v1 cmp_eval_v2

Per tag: the runs of scripts/eval_cmp_job.sh (logs/<tag>/<model>_runs.tsv); plus the model-free layouts of
tests/cmp_dataset_test.py --layout (before: results/debug/cmp_layout/model_free_before.json, after: runs/_scripted/
cmp_dataset_test/layout_results.json). Layout pictures are copied beside the page. `notes.py` in that folder (NOTES_TOP, NOTES_END:
HTML strings) is put above and below the tables when it exists. Needs PIL (the system python3).
"""
import glob, html, json, os, shutil, sys
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
OUT = os.path.join(ROOT, "results", "debug", "cmp_layout")
os.makedirs(OUT, exist_ok=True)
E = html.escape
MODEL = {"deepseek": "deepseek-flash, thinking off", "qwen": "Qwen3.5-9B, thinking off"}


def J(p, default=None):
    try:
        return json.load(open(p if os.path.isabs(p) else os.path.join(ROOT, p)))
    except Exception:
        return default


def runs(tag):
    out = []
    for tsv in sorted(glob.glob(os.path.join(ROOT, "logs", tag, "*_runs.tsv"))):
        model = os.path.basename(tsv).split("_runs")[0]
        for line in open(tsv).read().splitlines()[1:]:
            d, log = line.split("\t")
            txt = open(os.path.join(ROOT, log)).read() if os.path.exists(os.path.join(ROOT, log)) else ""
            rd = next((w.split()[-1] for w in txt.splitlines() if "run dir" in w), None)
            out.append({"tag": tag, "model": model, "design": d, "run": rd, "log": log})
    return out


def row_of(r):
    rd = r["run"]
    rec = J(os.path.join(rd, "run_record.json"), {}) if rd else {}
    so = rec.get("signoff") or {}
    first = J(os.path.join(rd, "signoff_before_target_round_1", "signoff.json")) if rd else None
    if first and not rec.get("wall_clock_s"):
        # a run that was stopped inside a debugger round: its record holds the round's layout, which the flow had not judged
        # yet. The sign-off it had before the first round is the last result that stands.
        so = first
        r["first_signoff_shown"] = True
    V = ((so.get("postsim") or {}).get("views") or {})
    sch, pex, rc = (V.get(k) or {} for k in ("sch", "pex", "rc"))
    key = next((k for k in sch if k.startswith("correct_of")), "correct_of_17")
    T = (so.get("postsim") or {}).get("targets") or {}
    met = lambda v: (sum(1 for t in T.get(v, []) if t["pass"]), len(T.get(v, []))) if T.get(v) else None
    fin = ((so.get("metrics") or {}).get("routing") or {}).get("final") or {}
    first = (rec.get("stages_first_pass") or {})
    dbg = (rec.get("stages") or {}).get("debug") or rec.get("debug") or {}
    r.update(done=bool(rec.get("wall_clock_s")), seconds=rec.get("wall_clock_s"), tokens=(rec.get("stats") or {}).get("tokens_total"),
             calls=(rec.get("stats") or {}).get("llm_calls"), clean=so.get("clean"),
             drc=[(so.get("drc_magic") or {}).get("count"), (so.get("drc_klayout") or {}).get("count")], lvs=(so.get("lvs") or {}).get("match"),
             key=key, right={v: x.get(key) for v, x in (("sch", sch), ("pex", pex), ("rc", rc))},
             corners={v: x.get("corners_correct_of_3") for v, x in (("sch", sch), ("pex", pex), ("rc", rc))},
             held={v: x.get("held_correct_of_10") for v, x in (("sch", sch), ("pex", pex), ("rc", rc))},
             offset={v: x.get("offset_mV") for v, x in (("sch", sch), ("pex", pex), ("rc", rc))},
             delay={v: x.get("delay_ps") for v, x in (("sch", sch), ("pex", pex), ("rc", rc))},
             power={v: x.get("power_uW") for v, x in (("sch", sch), ("pex", pex), ("rc", rc))},
             error={v: x.get("error") for v, x in (("pex", pex), ("rc", rc)) if x.get("error")},
             targets={v: met(v) for v in ("sch", "pex", "rc")}, size=[fin.get("width_um"), fin.get("height_um")], area=fin.get("area_um2"),
             null_offset={k: (so.get("null_offset") or {}).get(k) for k in ("before", "after", "pair", "legs_um", "skipped", "note")} if so.get("null_offset") else None,
             signed_off=bool(so.get("postsim") or so.get("lvs")),
             before_engine={k: v for k, v in (so.get("before_engine_steps") or {}).items() if k.startswith(("correct", "corners", "held", "offset"))} or None,
             mirror_routes={k: (so.get("mirror_routes") or {}).get(k) for k in ("before_fF", "after_fF", "kept")} if so.get("mirror_routes") else None,
             engine_before_routing=[x.get("step") for x in rec.get("completed_by_engine") or [] if isinstance(x, dict) and x.get("step")],
             engine=[list(x)[0] for x in rec.get("completed_by_engine") or [] if isinstance(x, dict)][:6],
             debug_rounds=[{k: x.get(k) for k in ("round", "result", "owner", "kind")} for x in (dbg.get("rounds") or [])] if isinstance(dbg, dict) else None)
    png = os.path.join(rd, "signoff", f"{r['design']}.png") if rd else None
    if png and os.path.exists(png):
        to = f"layout_{r['design']}_{r['model']}_{r['tag']}.png"
        shutil.copy(png, os.path.join(OUT, to))
        r["picture"] = to
    hw = f"{r['design']}_{r['model']}_{r['tag']}_how_it_works.html"
    if os.path.exists(os.path.join(OUT, hw)):
        r["how_it_works"] = hw
    return r


def passed(r, v="pex"):
    t = (r.get("targets") or {}).get(v)
    return bool(t and t[0] == t[1] and t[1])


def n(x, nd=2):
    return "-" if x is None else (f"{x:.{nd}f}".rstrip("0").rstrip(".") if isinstance(x, float) else str(x))


def table(rows, title, note=""):
    H = [f"<h3>{E(title)}</h3>", f"<p>{note}</p>" if note else "", "<table><tr><th>Design</th><th>State</th><th>DRC / LVS</th><th>Targets met<br>sch / C / R+C</th>"
         "<th>Right decisions<br>sch / C / R+C</th><th>Corners<br>C / R+C</th><th>Held input<br>C / R+C</th><th>Offset mV<br>sch / C / R+C</th>"
         "<th>Delay ps<br>sch / C / R+C</th><th>Agents' layout before the engine's sign-off steps (C)<br>right / corners / held / offset mV</th>"
         "<th>Engine steps</th><th>Offset trim by the engine</th><th>Size um</th><th>Time</th><th>Tokens</th><th>Page</th></tr>"]
    for r in rows:
        t = r.get("targets") or {}
        tm = " / ".join(f"{x[0]} of {x[1]}" if x else "-" for x in (t.get("sch"), t.get("pex"), t.get("rc")))
        ok = passed(r, "pex") and passed(r, "rc")
        no = r.get("null_offset") or {}
        trim = (f"{n(no.get('before'), 3)} &rarr; {n(no.get('after'), 3)} mV on {'/'.join(no.get('pair') or [])}" if no.get("pair") else E(str(no.get("skipped") or no.get("note") or "-"))[:90])
        verdict = "<b class=ok>passes after layout</b>" if ok else "<b class=bad>fails after layout</b>"
        state = verdict if r.get("done") else (verdict + "<br>(first sign-off; the run was stopped or is still in its debugger rounds)" if r.get("signed_off") else "not finished")
        be = r.get("before_engine") or {}
        bkey = next((k for k in be if k.startswith("correct_of")), None)
        before = f"{n(be.get(bkey))} / {n(be.get('corners_correct_of_3'))} / {n(be.get('held_correct_of_10'))} / {n(be.get('offset_mV'), 3)}" if be else "-"
        mrr = r.get("mirror_routes") or {}
        steps = ", ".join(r.get("engine_before_routing") or []) + ((("; " if r.get("engine_before_routing") else "") + f"mirror step {n(mrr.get('before_fF'), 2)} &rarr; {n(mrr.get('after_fF'), 2)} fF"
                                                                   + ("" if mrr.get("kept") else " (not kept)")) if mrr else "")
        tsec = r.get("seconds")
        tt = f"{int(tsec // 60)}:{int(tsec % 60):02d}" if tsec else "-"
        tok = f"{r['tokens'] / 1e6:.1f} M" if r.get("tokens") else "-"
        link = (f"<a href={r['how_it_works']}>how it works</a>" if r.get("how_it_works") else "") + (f" <a href={r['picture']}>layout</a>" if r.get("picture") else "")
        lv = "match" if r.get("lvs") else "-" if r.get("lvs") is None else "NO"
        H.append(f"<tr><td>{E(r['design'])}</td><td>{state}</td><td>{n(r['drc'][0])}/{n(r['drc'][1])} / {lv}</td><td>{tm}</td>"
                 f"<td>{n(r['right']['sch'])} / {n(r['right']['pex'])} / {n(r['right']['rc'])}</td><td>{n(r['corners']['pex'])} / {n(r['corners']['rc'])}</td>"
                 f"<td>{n(r['held']['pex'])} / {n(r['held']['rc'])}</td><td>{n(r['offset']['sch'], 3)} / {n(r['offset']['pex'], 3)} / {n(r['offset']['rc'], 3)}</td>"
                 f"<td>{n(r['delay']['sch'], 0)} / {n(r['delay']['pex'], 0)} / {n(r['delay']['rc'], 0)}</td><td>{before}</td><td>{steps or '-'}</td><td>{trim}</td>"
                 f"<td>{n(r['size'][0], 1)} x {n(r['size'][1], 1)}</td><td>{tt}</td><td>{tok}</td><td>{link}</td></tr>")
    H.append("</table>")
    return "\n".join(H)


def free_table(d, title, note=""):
    if not d:
        return ""
    H = [f"<h3>{E(title)}</h3>", f"<p>{note}</p>" if note else "", "<table><tr><th>Design</th><th>DRC / LVS</th><th>Right decisions<br>C / R+C</th><th>Corners<br>C / R+C</th>"
         "<th>Held input<br>C / R+C</th><th>Offset mV<br>C / R+C</th><th>Delay ps<br>sch / C / R+C</th><th>Offset trim</th><th>Size um</th></tr>"]
    for name, x in d.items():
        lo, sim = x.get("layout") or {}, x.get("sim") or {}
        g = lambda v, k: (sim.get(v) or {}).get(k) if isinstance(sim.get(v), dict) else None
        key = next((k for k in (sim.get("sch") or {}) if k.startswith("correct_of")), "correct_of_17") if isinstance(sim.get("sch"), dict) else "correct_of_17"
        no = lo.get("null_offset") or {}
        trim = f"{n(no.get('before'), 3)} &rarr; {n(no.get('after'), 3)} mV" if no.get("pair") else E(str(no.get("skipped") or no.get("note") or "-"))[:80]
        H.append(f"<tr><td>{E(name)}</td><td>{n(lo.get('magic_drc'))}/{n(lo.get('klayout_drc'))} / {E(str(lo.get('lvs', lo.get('error', '-')))[:22])}</td>"
                 f"<td>{n(g('pex', key))} / {n(g('rc', key))}</td><td>{n(g('pex', 'corners_correct_of_3'))} / {n(g('rc', 'corners_correct_of_3'))}</td>"
                 f"<td>{n(g('pex', 'held_correct_of_10'))} / {n(g('rc', 'held_correct_of_10'))}</td><td>{n(g('pex', 'offset_mV'), 3)} / {n(g('rc', 'offset_mV'), 3)}</td>"
                 f"<td>{n(g('sch', 'delay_ps'), 0)} / {n(g('pex', 'delay_ps'), 0)} / {n(g('rc', 'delay_ps'), 0)}</td><td>{trim}</td>"
                 f"<td>{' x '.join(n(v, 1) for v in (lo.get('size_um') or []))}</td></tr>")
    H.append("</table>")
    return "\n".join(H)


def finish_table():
    """The table of scripts/cmp_engine_finish.py: an agent's layout (or only its placement) taken through the engine's own steps."""
    rows = [J(f) for f in sorted(glob.glob(os.path.join(OUT, "engine_finish", "*.json"))) if not f.endswith("_state.json")]
    rows = [r for r in rows if r and r.get("after")]
    if not rows:
        return "", {}
    full = lambda m, k: bool(m) and m.get(k) is not None
    good = lambda m: bool(m) and all(m.get(k) == int(k.rsplit("_", 1)[-1]) for k in m if k.startswith(("correct_of", "corners_correct_of", "held_correct_of")))
    g = lambda m, k, nd=2: n((m or {}).get(k), nd)
    key = lambda m: next((k for k in (m or {}) if k.startswith("correct_of")), "correct_of_17")
    what = {"signoff": "the agent's layout, then the steps before sign-off", "route": "the agent's placement, routed and finished by the engine"}
    H = ["<h3>The engine's steps on the layouts the 9B model ended with (no model in this table)</h3>",
         "<p>Each failed layout of the third evaluation taken through the steps the flow has had since 06:00 on 2026-12-02 "
         "(<code>scripts/cmp_engine_finish.py</code>). <b>signoff</b>: the layout as the agent left it, then the single nets that couple "
         "unequally drawn again as their own mirror image and the offset trim. <b>route</b>: only the agent's placement is kept; the "
         "components are put back on the axis and turned so that each net of a pair keeps its side, then one <code>auto_route</code> and "
         "the same two steps. The agent runs themselves were made before these steps existed.</p>",
         "<table><tr><th>Design</th><th>Mode</th><th>Agent's layout<br>right / corners / held / offset mV</th><th>Halves differ by (fF)<br>before &rarr; after the mirror step</th>"
         "<th>Offset trim (mV)</th><th>After, C<br>right / corners / held / offset mV / delay ps</th><th>After, R+C</th><th>DRC / LVS</th><th>Result</th><th>Layout</th></tr>"]
    S = {}
    for r in rows:
        ag = (r.get("agent_layout") or {}).get("extracted_C") or {}
        c, rc = r["after"].get("extracted_C") or {}, r["after"].get("extracted_RC") or {}
        mr, nb = r.get("mirror_routes") or {}, r.get("null_offset") or {}
        ok = good(c) and good(rc) and not r.get("drc_errors") and r.get("lvs_match")
        S[f"{r['design']}/{r['mode']}"] = bool(ok)
        line = lambda m: f"{g(m, key(m))} / {g(m, 'corners_correct_of_3')} / {g(m, 'held_correct_of_10')} / {g(m, 'offset_mV', 3)}"
        trim = f"{n(nb.get('before'), 3)} &rarr; {n(nb.get('after'), 3)}" + (f" ({'/'.join(nb['pair'])} on {E(str(nb.get('aggressor')))})" if nb.get("pair") else "") \
            if nb.get("before") is not None else E(str(nb.get("skipped") or "-"))[:70]
        hb = (r.get("halves_differ_fF_before") or {}).get("worst")
        pic = f"{r['design']}_{r['mode']}.png"
        H.append(f"<tr><td>{E(r['design'])}</td><td>{E(r['mode'])}</td><td>{line(ag)}</td>"
                 f"<td>{n(mr.get('before_fF', hb), 3)} &rarr; {n(mr.get('after_fF', hb), 3)}{'' if mr.get('kept') else ' (nothing kept)' if mr else ''}</td><td>{trim}</td>"
                 f"<td>{line(c)} / {g(c, 'delay_ps', 0)}</td><td>{line(rc)} / {g(rc, 'delay_ps', 0)}</td><td>{n(r.get('drc_errors'))} / {'match' if r.get('lvs_match') else 'NO'}</td>"
                 f"<td>{'<b class=ok>passes</b>' if ok else '<b class=bad>fails</b>'}</td>"
                 f"<td>{'<a href=engine_finish/' + pic + '>picture</a>' if os.path.exists(os.path.join(OUT, 'engine_finish', pic)) else ''}</td></tr>")
    H.append("</table>")
    return "\n".join(H), S


def main():
    tags = sys.argv[1:] or ["cmp_eval_v1", "cmp_eval_v2"]
    R = [row_of(r) for t in tags for r in runs(t)]
    notes = {}
    np_ = os.path.join(OUT, "notes.py")
    if os.path.exists(np_):
        exec(open(np_).read(), notes)
    before = J(os.path.join(OUT, "model_free_before.json"), {})
    after = J(os.path.join(ROOT, "runs", "_scripted", "cmp_dataset_test", "layout_results.json"), {})
    if after:
        json.dump(after, open(os.path.join(OUT, "model_free_after.json"), "w"), indent=1, default=str)
    H = ["<!doctype html><html><head><meta charset=utf-8><title>Comparator layouts</title><style>"
         "body{font-family:system-ui,sans-serif;max-width:1500px;margin:24px auto;padding:0 16px;line-height:1.45;color:#1a1a1a}"
         "table{border-collapse:collapse;font-size:13px;margin:8px 0 18px}td,th{border:1px solid #c8c8c8;padding:4px 8px;text-align:left;vertical-align:top}"
         "th{background:#f0f0f0}.ok{color:#0a6b2d}.bad{color:#a11}code{background:#f3f3f3;padding:0 3px}img{max-width:100%}"
         ".pics{display:flex;flex-wrap:wrap;gap:14px}.pics figure{margin:0;width:230px;font-size:12px}</style></head><body>",
         "<h1>Comparators: layouts that still work after layout</h1>", notes.get("NOTES_TOP", "")]
    S = {}
    for t in tags:
        for m in sorted({r["model"] for r in R if r["tag"] == t}):
            rows = [r for r in R if r["tag"] == t and r["model"] == m]
            fin = [r for r in rows if r.get("done")]
            sgn = [r for r in rows if r.get("signed_off")]
            ok = [r for r in sgn if passed(r, "pex") and passed(r, "rc")]
            S[f"{t}/{m}"] = {"runs": len(rows), "finished": len(fin), "signed_off": len(sgn), "clean": sum(bool(r.get("clean")) for r in sgn), "pass_after_layout": len(ok),
                             "passing": [r["design"] for r in ok], "tokens_M": round(sum(r.get("tokens") or 0 for r in rows) / 1e6, 1),
                             "hours": round(sum(r.get("seconds") or 0 for r in fin) / 3600, 2)}
            sm = S[f"{t}/{m}"]
            H.append(table(rows, f"{t}: {MODEL.get(m, m)}", f"{len(sgn)} of {len(rows)} runs reached a sign-off ({len(fin)} ran to their end), {sm['clean']} with a clean sign-off, "
                           f"<b>{len(ok)} meet every target on both extracted views</b>; {sm['tokens_M']} M tokens."))
    ft, fs = finish_table()
    H.append(ft)
    if fs:
        S["engine_finish"] = fs
    H.append(free_table(before, "Without a model, before the changes (fixed policy)", "Stored on 2026-12-02 before generation 5."))
    H.append(free_table(after, "Without a model, with the changes (fixed policy, OLA_BALANCE=1)"))
    pics = [r for r in R if r.get("picture")]
    if pics:
        fig = lambda r: (f"<figure><a href={r['picture']}><img src={r['picture']}></a><figcaption>{E(r['design'])}, {E(r['model'])}, {E(r['tag'])}"
                         + (" (passes)" if passed(r, "pex") and passed(r, "rc") else "") + "</figcaption></figure>")
        H.append("<h3>Layouts</h3><div class=pics>" + "".join(fig(r) for r in pics) + "</div>")
    H += [notes.get("NOTES_END", ""), "</body></html>"]
    open(os.path.join(OUT, "index.html"), "w").write("\n".join(H))
    json.dump({"summary": S, "runs": R}, open(os.path.join(OUT, "summary.json"), "w"), indent=1, default=str)
    for k, v in S.items():
        print(k, v)


if __name__ == "__main__":
    main()
