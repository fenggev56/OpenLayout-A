#!/usr/bin/env python3
"""Post-layout check of a finished hierarchical ADC run, in the debugger's order: every block alone, then the whole converter.

  $OLA_PY scripts/adc_block_check.py <run dir> [--out results/debug/adc_bench] [--par 6] [--blocks a,b] [--no-top]

No model is called and the run folder is not changed. For every block layout of the run: extraction (C and R+C), the quick
top task of the ADC bench with ONLY this block extracted and the rest of the converter schematic, and the block's own bench
when it is a cell that has one (ola/debug.measure_block -> ola/adcsim.module_sim); the rule-based ticket of the block
(debug.block_ticket). Then the whole extracted converter (adcsim.post_route on signoff/extracted_pex.spice) and the tickets of
the design (debug.top_tickets: blocks over their limit first, then the wires between blocks when the blocks do not explain
the loss). Writes <out>/<design>_<run>.json, .md and .html.
"""
import argparse, html, json, os, sys, time
from concurrent.futures import ThreadPoolExecutor

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from ola import adcsim as A, debug as DBG, design as D, checks as K


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("run")
    ap.add_argument("--out", default="results/debug/adc_bench")
    ap.add_argument("--par", type=int, default=6)
    ap.add_argument("--blocks", default="")
    ap.add_argument("--no-top", action="store_true")
    ap.add_argument("--reuse", action="store_true", help="take block measurements and the top result that are already in the work folder")
    ap.add_argument("--work", default=None, help="folder of the simulation files (default <out>/work/<design>_<run>)")
    a = ap.parse_args()
    run = os.path.abspath(a.run)
    name, stamp = os.path.basename(os.path.dirname(run)), os.path.basename(run)
    tb = A.testbench({"name": name})
    if tb is None:
        sys.exit(f"{name} has no ADC bench in the evaluation set")
    out = os.path.abspath(a.out)
    work = os.path.abspath(a.work or os.path.join(out, "work", f"{name}_{stamp}"))
    os.makedirs(work, exist_ok=True)
    specs = json.load(open(os.path.join(run, "blocks.json")))
    pick = [b for b in a.blocks.split(",") if b] or list(specs)
    t0 = time.time()
    home = os.path.join(work, "home")
    # the schematic once, before the blocks start in parallel
    sch = A.schematic_result(name, os.path.join(home, "sim", "sch"), os.path.join(home, "sim", "schematic_result.json"))
    print(f"schematic: {json.dumps({k: v for k, v in sch.items() if k != 'tasks'})[:400]}", flush=True)
    designs, meas = {}, {}

    def one(b):
        sp = specs[b]
        st = os.path.join(run, "blocks", b, "layout_state.json")
        if not os.path.exists(st):
            return b, {"error": "no finished layout of this block in the run"}
        d = designs[b] = D.Design(sp["design_name"], sp["design"])
        old = os.path.join(work, "blocks", b, "measure.json")
        try:
            if a.reuse and os.path.exists(old):
                m = json.load(open(old))
                m["module_sim"] = A.failed_as_lost(m.get("module_sim"))
            else:
                m = DBG.measure_block(name, sp, d, json.load(open(st)), os.path.join(work, "blocks", b), home)
        except Exception as e:
            m = {"error": f"{type(e).__name__}: {str(e)[:300]}"}
        ms = m.get("module_sim") or {}
        print(f"block {b}: {ms.get('f_out_change_pct')} points ({ms.get('view')}), {m.get('seconds')} s"
              + (f"  ERROR {ms.get('error') or m.get('error')}" if (ms.get('error') or m.get('error')) else ""), flush=True)
        return b, m
    with ThreadPoolExecutor(max_workers=a.par) as ex:
        futs = [ex.submit(one, b) for b in pick]
        top_f = None
        if not a.no_top:
            pex = os.path.join(run, "signoff", "extracted_pex.spice")
            rc = os.path.join(run, "signoff", "extracted_rc.spice")
            top_d = None
            try:
                top_d = D.Design(name, os.path.join(run, "top_design.json"))
            except Exception:
                pass
            saved = os.path.join(work, "top_result.json")
            earlier = os.path.join(out, f"{name}_{stamp}.json")          # the report of an earlier call holds the top result too
            if a.reuse and os.path.exists(saved):
                top_f = ex.submit(lambda: json.load(open(saved)))
            elif a.reuse and os.path.exists(earlier) and json.load(open(earlier)).get("top"):
                top_f = ex.submit(lambda: json.load(open(earlier))["top"])
            else:
                def top_run():
                    r = A.post_route(name, pex, os.path.join(work, "top"), top_d, None, rc if os.path.exists(rc) else None, dict(sch))
                    json.dump(r, open(saved, "w"), indent=1, default=str)
                    return r
                top_f = ex.submit(top_run)
        for f in futs:
            b, m = f.result()
            meas[b] = m
        sim = top_f.result() if top_f else None
    R = K.rules()
    tickets = DBG.top_tickets(name, {b: m for b, m in meas.items() if "error" not in m}, sim, designs=designs) if sim else \
        [t for t in (DBG.block_ticket(b, designs.get(b), m, R) for b, m in meas.items() if "error" not in m) if t]
    rec = {"design": name, "run": os.path.relpath(run), "bench": sim["bench"] if sim else None, "schematic": sch, "blocks": {}, "top": sim,
           "rules_top": A.rules(sim) if sim else None, "tickets": tickets, "seconds": round(time.time() - t0, 1)}
    for b, m in meas.items():
        ms = m.get("module_sim") or {}
        rec["blocks"][b] = {"cell": specs[b].get("cell"), "instances": len(specs[b]["instances"]), "devices": specs[b].get("n_devices"), "size_um": m.get("size_um"),
                            "change_points": ms.get("f_out_change_pct"), "view": ms.get("view"), "by_view": {v: c.get(A.KEY) for v, c in (ms.get("change_pct") or {}).items()},
                            "worse": (ms.get("worse") or {}).get(ms.get("view")) or [], "own_bench": [t for t in ms.get("tasks", []) if tb["tasks"][t]["level"] == "block"],
                            "rc_extraction": m.get("rc_extraction"), "error": ms.get("error") or m.get("error"), "seconds": m.get("seconds"),
                            "supply_paths_ohm": {n: v.get("max") for n, v in (m.get("supply_paths") or {}).items()}}
    os.makedirs(out, exist_ok=True)
    base = os.path.join(out, f"{name}_{stamp}")
    json.dump(rec, open(base + ".json", "w"), indent=1, default=str)
    md = report(rec, R)
    open(base + ".md", "w").write("\n".join(md) + "\n")
    open(base + ".html", "w").write(to_html(name, md))
    print(f"-> {base}.md / .html / .json   ({rec['seconds']} s)")


def report(rec, R):
    lim = R.get("RT-19", {}).get("max_change_pct", 10.0)
    L = [f"# {rec['design']}: post-layout check, blocks first, then the whole converter", "",
         f"Run `{rec['run']}`. {rec['bench'] or ''}", "",
         f"The index: {A.LABEL}. A block is over its limit (RT-19) below {100 - lim:g}.", "",
         "## 1. Every block alone (this block extracted, the rest schematic)", "",
         "| Block | Cell | Instances | Devices | Size (um) | Index, extracted C | Index, extracted R+C | Own bench | Worst metric (schematic -> with this block extracted) | Verdict |",
         "|---|---|---|---|---|---|---|---|---|---|"]
    idx = lambda x: "-" if x is None else f"{100 + x:.1f}"
    order = sorted(rec["blocks"].items(), key=lambda kv: (kv[1]["change_points"] is None, kv[1]["change_points"] or 0))
    for b, r in order:
        w = r["worse"][0] if r["worse"] else None
        wt = f"{w['metric']}: {w['schematic']} -> {w['post_layout']} ({w['ratio']} x allowed)" if w else "-"
        verdict = ("did not simulate: " + str(r["error"])[:80]) if (r["error"] and r["change_points"] is None) else \
            ("OVER the limit" + (": the bench does not run with this block extracted" if r["error"] else "") if (r["change_points"] or 0) < -lim else "within the limit")
        size = "-" if not r["size_um"] else f"{r['size_um'][0]} x {r['size_um'][1]}"
        L.append(f"| `{b}` | {r['cell'] or 'group'} | {r['instances']} | {r['devices']} | {size} | {idx(r['by_view'].get('pex'))} | {idx(r['by_view'].get('rc'))} | "
                 f"{', '.join(r['own_bench']) or '-'} | {wt} | {verdict} |")
    over = [b for b, r in order if (r["change_points"] or 0) < -lim]
    L += ["", f"{len(over)} of {len(order)} blocks are over the limit alone" + (": " + ", ".join(f"`{b}`" for b in over) if over else "") + "."]
    if rec.get("top"):
        L += ["", "## 2. The whole converter extracted", ""]
        bad = [f"{v}: {r['error']}" for v, r in rec["top"]["views"].items() if isinstance(r, dict) and "error" in r and v != "sch"]
        if bad:
            L += ["**The bench does not run on the extracted converter** (it runs on the schematic): " + "; ".join(str(b)[:200] for b in bad)
                  + ". The task measures decision edges; none were found, so the loop does not work after layout.", ""]
        L += A.table(rec["top"])
        L += ["", "Rules: " + "; ".join(f"{r['id']} {r['status']}" for r in rec["rules_top"]) + "."]
    L += ["", "## 3. Tickets (who has to act)", ""]
    if not rec["tickets"]:
        L.append("None: every block is within its limit and the blocks explain the whole converter.")
    for t in rec["tickets"]:
        o = t["owner"]
        L += [f"### {o['level']}" + (f" `{o['block']}`" if o.get("block") else "") + f", stage {o.get('stage')}", "",
              f"Target: {t.get('target')}. Expected gain: {t.get('expected_gain')}.", ""]
        for c in t["causes"]:
            L.append(f"- cause **{c['cause']}**: {c['what']}")
            for n in (c.get("nets") or [])[:6]:
                L.append("  - " + ", ".join(f"{k} {v}" for k, v in n.items() if v not in (None, [], "")))
        mm = t["evidence"].get("metrics_that_moved") or []
        if mm:
            L += ["", "| Metric | Schematic | Post-layout | Allowed change | Share of it used |", "|---|---|---|---|---|"]
            L += [f"| {w['metric']} | {w['schematic']} | {w['post_layout']} | {w['allowed']} | {w['ratio']} |" for w in mm]
        L += [""] + [f"{i + 1}. {x}" for i, x in enumerate(t["instruction"])] + [""]
    L += ["", f"Compute time: {rec['seconds']} s (no model call)."]
    return L


def to_html(title, md):
    """A plain page: headings, paragraphs, lists and tables of the markdown above (no external files)."""
    H, tab, lst = [], False, False
    esc = lambda s: __import__("re").sub(r"\*\*(.+?)\*\*", r"<b>\1</b>", __import__("re").sub(r"`([^`]+)`", r"<code>\1</code>", html.escape(s)))

    def close():
        nonlocal tab, lst
        if tab:
            H.append("</table>")
            tab = False
        if lst:
            H.append("</ul>")
            lst = False
    for ln in md:
        if ln.startswith("|"):
            cells = [c.strip() for c in ln.strip().strip("|").split("|")]
            if set("".join(cells)) <= set("-: "):
                continue
            if not tab:
                close()
                H.append("<table>")
                tab = True
                H.append("<tr>" + "".join(f"<th>{esc(c)}</th>" for c in cells) + "</tr>")
            else:
                cls = ' class="bad"' if ("OVER the limit" in ln or "did not simulate" in ln) else ""
                H.append(f"<tr{cls}>" + "".join(f"<td>{esc(c)}</td>" for c in cells) + "</tr>")
            continue
        if ln.lstrip().startswith("- "):
            if tab:
                close()
            if not lst:
                H.append("<ul>")
                lst = True
            H.append(f"<li>{esc(ln.lstrip()[2:])}</li>")
            continue
        close()
        if ln.startswith("#"):
            n = len(ln) - len(ln.lstrip("#"))
            H.append(f"<h{n}>{esc(ln[n:].strip())}</h{n}>")
        elif ln.strip():
            H.append(f"<p>{esc(ln)}</p>")
    close()
    css = ("body{font:14px/1.45 system-ui,sans-serif;margin:24px auto;max-width:1500px;padding:0 16px;color:#1c1c1c;background:#fff}"
           "table{border-collapse:collapse;margin:10px 0;font-size:13px}th,td{border:1px solid #c9c9c9;padding:4px 8px;text-align:left;vertical-align:top}"
           "th{background:#eef1f4}tr.bad td{background:#fde9e7}code{background:#f1f1f1;padding:0 3px;border-radius:3px}h1{font-size:22px}h2{font-size:18px;margin-top:28px}h3{font-size:15px}")
    return f"<!doctype html><html><head><meta charset='utf-8'><title>{html.escape(title)}: ADC block check</title><style>{css}</style></head><body>" + "\n".join(H) + "</body></html>\n"


if __name__ == "__main__":
    main()
