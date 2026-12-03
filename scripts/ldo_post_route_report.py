#!/usr/bin/env python3
"""The page of the LDO post-route work: results/debug/ldo_post_route/{index.html, summary.json, summary.md}.

  source env.sh; $OLA_PY scripts/ldo_post_route_report.py

Reads what scripts/ldo_post_route.py wrote (layouts/<design>/<id>/result.json, layouts/<design>/schematic/result.json) and the
reference performance of the evaluation set (eval_set/ldo/<design>/reference/testbench/tb.json; reference data, read only by
this report and the post-route code). `notes.py` in the result folder (NOTES_TOP, NOTES_END: HTML strings) is put above and
below the tables when it exists."""
import glob, html, json, os, sys, time
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
from ola import config as C, debug as DBG

OUT = os.path.join(ROOT, "results", "debug", "ldo_post_route")
E = html.escape
LIMIT = float(DBG._rules().get("PS-10", {}).get("max_drop_pct", 20.0))
DESIGNS = ("ldo_leung2004", "ldo_rinconmora1998", "ldo_yan2008")
# metric of the bench, column head, digits, key of the reference performance
COLS = [("vout_imin_V", "VOUT no load (V)", 4, "vout_imin"), ("vout_imax_V", "VOUT full load (V)", 4, "vout_imax"),
        ("load_in_regulation_mA", "Largest load in regulation (mA)", 1, None), ("iq_imin_uA", "IQ no load (uA)", 2, "iq_imin_uA"),
        ("load_reg_mV_per_mA", "Load regulation (mV/mA)", 4, "load_reg_mV_per_mA"), ("line_reg_imax_mV_per_V", "Line regulation, full load (mV/V)", 2, "line_reg_imax_mV_per_V"),
        ("dropout_imax_mV", "Dropout, full load (mV)", 1, "dropout_imax_mV"), ("psrr_1kHz_imax_dB", "PSRR 1 kHz, full load (dB)", 1, "psrr_1000_imax_dB"),
        ("psrr_100kHz_imax_dB", "PSRR 100 kHz, full load (dB)", 1, "psrr_100000_imax_dB"), ("psrr_1MHz_imax_dB", "PSRR 1 MHz, full load (dB)", 1, "psrr_1000000_imax_dB"),
        ("load_step_undershoot_mV", "Load step undershoot (mV)", 2, None), ("load_step_overshoot_mV", "Load step overshoot (mV)", 2, None)]
ORDER = ["Claude (scripted flow, no skills)", "Claude (scripted flow, skills baseline)", "Qwen3.5-9B (thinking off)", "DeepSeek (thinking off)", "DeepSeek (thinking on)"]


def J(p, default=None):
    try:
        return json.load(open(p))
    except Exception:
        return default


def load():
    data = {}
    for d in DESIGNS:
        sch = (J(os.path.join(OUT, "layouts", d, "schematic", "result.json"), {}).get("views") or {}).get("sch") or {}
        ref = J(os.path.join(C.EVAL_SET, "ldo", d, "reference", "testbench", "tb.json"), {})
        rows = []
        for f in sorted(glob.glob(os.path.join(OUT, "layouts", d, "*", "result.json"))):
            r = J(f)
            if not r or "id" not in r:
                continue
            r["folder"] = os.path.relpath(os.path.dirname(f), OUT)
            V = r.get("views") or {}
            pex, rc = (V.get(k) if isinstance(V.get(k), dict) and "error" not in V.get(k) else None for k in ("pex", "rc"))
            r["pex"], r["rc"] = pex, rc
            r["worse"] = {}
            for v, x in (("pex", pex), ("rc", rc)):
                w = {}
                for m, a in sch.items():
                    if not isinstance(a, (int, float)) or x is None:
                        continue
                    b = x.get(m)
                    if b is None:
                        w[m] = None                                   # the schematic gives it, this netlist does not
                    elif isinstance(b, (int, float)):
                        p = DBG._worse_pct(m, a, b)
                        if p is not None:
                            w[m] = round(p, 1)
                r["worse"][v] = w
            r["over"] = {v: sorted((m for m, p in w.items() if p is None or p > LIMIT), key=lambda m: -(w[m] if w[m] is not None else 1e9))
                         for v, w in r["worse"].items()}
            rows.append(r)
        rows.sort(key=lambda r: (ORDER.index(r["by"]) if r["by"] in ORDER else 9, r["stamp"]))
        data[d] = {"schematic": sch, "reference": ref.get("reference_performance") or {}, "conditions": ref.get("conditions") or {}, "layouts": rows}
    return data


def num(x, nd):
    if x is None:
        return "–"
    return f"{x:.{nd}f}"


def cell(r, v, m, nd):
    x = r.get(v)
    if x is None:
        return '<td class="na">–</td>'
    val = x.get(m)
    w = r["worse"][v].get(m, 0)
    cls = "bad" if (m in x and val is None) or (w is not None and w > LIMIT) else "ok" if (w is not None and w < -LIMIT) else ""
    tip = "" if w is None or m not in r["worse"][v] else f' title="{w:+.1f} % worse than the schematic"'
    return f'<td class="{cls}"{tip}>{num(val, nd) if val is not None else "none"}</td>'


def verdict(r):
    """One line per layout: does it regulate at full load on both netlists, and how many bench numbers are over the limit."""
    if r.get("lvs") != "Circuits match uniquely.":
        return "not simulated", "bad"
    if r["pex"] is None or r["rc"] is None:
        return "simulation failed", "bad"
    reg = [bool(r[v].get("in_regulation_at_full_load")) for v in ("pex", "rc")]
    if not all(reg):
        return "out of regulation at full load (" + ", ".join(n for n, ok in zip(("C", "R+C"), reg) if not ok) + ")", "bad"
    n = [len(r["over"]["pex"]), len(r["over"]["rc"])]
    if n == [0, 0]:
        return "regulates; every number within %g %% of the schematic" % LIMIT, "ok"
    return f"regulates; over the limit: {n[0]} (C), {n[1]} (R+C)", "warn"


def latest(rows):
    """Per drawer the latest finished layout that was simulated."""
    out = {}
    for r in rows:
        if r["pex"] is not None:
            out[r["by"]] = r
    return [out[b] for b in ORDER if b in out]


def table(d, D, rows, small=False):
    sch, ref = D["schematic"], D["reference"]
    h = ['<table><tr><th>Drawn by</th><th>Layout</th><th>Area (um²)</th><th>Netlist</th>'] + [f"<th>{E(c[1])}</th>" for c in COLS] + ["<th>Result</th></tr>"]
    h.append('<tr class="sch"><td colspan="3">Reference performance of the evaluation set</td><td>schematic</td>'
             + "".join(f"<td>{num(ref.get(c[3]), c[2]) if c[3] else '–'}</td>" for c in COLS) + "<td></td></tr>")
    h.append('<tr class="sch"><td colspan="3">Schematic on this bench</td><td>schematic</td>' + "".join(f"<td>{num(sch.get(c[0]), c[2])}</td>" for c in COLS) + "<td></td></tr>")
    for r in rows:
        vt, vc = verdict(r)
        name = r["stamp"] if r["kind"] == "openlayout" else r["flow"]
        pic = f'<a href="{E(r["folder"])}/layout.png">{E(name)}</a>' if os.path.exists(os.path.join(OUT, r["folder"], "layout.png")) else E(name)
        h.append(f'<tr class="top"><td rowspan="2">{E(r["by"])}</td><td rowspan="2">{pic}</td><td rowspan="2">{num(r.get("area_um2"), 0)}</td><td>C</td>'
                 + "".join(cell(r, "pex", c[0], c[2]) for c in COLS) + f'<td rowspan="2" class="{vc}">{E(vt)}</td></tr>')
        h.append("<tr><td>R+C</td>" + "".join(cell(r, "rc", c[0], c[2]) for c in COLS) + "</tr>")
    h.append("</table>")
    return "\n".join(h)


def pictures(rows):
    from PIL import Image
    h = ['<div class="pics">']
    for r in rows:
        src = os.path.join(OUT, r["folder"], "layout.png")
        if not os.path.exists(src):
            continue
        th = os.path.join(OUT, r["folder"], "layout_small.png")
        try:
            if not os.path.exists(th) or os.path.getmtime(th) < os.path.getmtime(src):
                im = Image.open(src).convert("RGB")
                im.thumbnail((520, 520))
                im.save(th)
            name = r["stamp"] if r["kind"] == "openlayout" else r["flow"]
            bb = r.get("bbox_um") or ["?", "?"]
            h.append(f'<figure><a href="{E(r["folder"])}/layout.png"><img src="{E(r["folder"])}/layout_small.png" alt="layout"></a>'
                     f'<figcaption>{E(r["by"])}<br>{E(name)} · {bb[0]} × {bb[1]} um</figcaption></figure>')
        except Exception as e:
            h.append(f"<p>picture of {E(r['id'])} not readable ({E(repr(e)[:80])})</p>")
    h.append("</div>")
    return "\n".join(h)


def main():
    data = load()
    lay = J(os.path.join(OUT, "layouts.json"), {})
    notes = {}
    nf = os.path.join(OUT, "notes.py")
    if os.path.exists(nf):
        exec(open(nf).read(), notes)
    n_all = sum(len(D["layouts"]) for D in data.values())
    n_sim = sum(1 for D in data.values() for r in D["layouts"] if r["pex"] is not None and r["rc"] is not None)
    css = """
:root{--bg:#fbfbfa;--fg:#1c1c1c;--mut:#666;--line:#d9d9d6;--bad:#f6d5d0;--ok:#d9efd9;--warn:#fbeecb;--sch:#eeeef2;--link:#1a55a5}
@media (prefers-color-scheme: dark){:root:not([data-theme="light"]){--bg:#16171a;--fg:#e6e6e6;--mut:#a0a0a0;--line:#3a3b40;--bad:#5a2a26;--ok:#23482a;--warn:#57481d;--sch:#24262c;--link:#8ab4f8}}
:root[data-theme="dark"]{--bg:#16171a;--fg:#e6e6e6;--mut:#a0a0a0;--line:#3a3b40;--bad:#5a2a26;--ok:#23482a;--warn:#57481d;--sch:#24262c;--link:#8ab4f8}
body{background:var(--bg);color:var(--fg);font:14px/1.5 system-ui,sans-serif;margin:0;padding:24px 16px 60px}
main{max-width:1500px;margin:0 auto}h1{font-size:24px;margin:0 0 4px}h2{font-size:19px;margin:34px 0 8px;border-bottom:1px solid var(--line);padding-bottom:4px}
h3{font-size:15px;margin:20px 0 6px}p,li{max-width:980px}.mut{color:var(--mut)}a{color:var(--link)}
.wrap{overflow-x:auto}table{border-collapse:collapse;font-size:12px;margin:8px 0 14px;white-space:nowrap}
th,td{border:1px solid var(--line);padding:3px 6px;text-align:right}th{white-space:normal;max-width:92px;vertical-align:bottom;font-weight:600}
td:first-child,td:nth-child(2),th:first-child,th:nth-child(2){text-align:left}tr.sch td{background:var(--sch)}tr.top td{border-top:2px solid var(--line)}
td.bad{background:var(--bad)}td.ok{background:var(--ok)}td.warn{background:var(--warn)}td.na{color:var(--mut)}
td[rowspan]{white-space:normal;max-width:210px;text-align:left}td[rowspan]:nth-child(3){text-align:right}
.pics{display:flex;flex-wrap:wrap;gap:14px}.pics figure{margin:0;max-width:300px}.pics img{max-width:300px;max-height:300px;border:1px solid var(--line);background:#fff}
figcaption{font-size:12px;color:var(--mut)}code{font-size:12px}
"""
    H = [f"<!doctype html><html lang='en'><head><meta charset='utf-8'><meta name='viewport' content='width=device-width, initial-scale=1'>"
         f"<title>LDO post-route results</title><style>{css}</style></head><body><main>",
         "<h1>LDO layouts after parasitic extraction</h1>",
         f"<p class='mut'>{n_all} finished layouts of the three LDOs of the evaluation set, {n_sim} simulated on both extracted netlists. "
         f"Written {time.strftime('%Y-%m-%d %H:%M')}.</p>", notes.get("NOTES_TOP", "")]
    H.append("<h2>Latest finished layout of every drawer</h2>"
             f"<p>Two rows per layout: the netlist with all extracted capacitors (C) and the one with wire resistance as well (R+C). "
             f"A red cell is more than {LIMIT:g} % worse than the schematic on this bench (or cannot be measured); a green one is more than {LIMIT:g} % better. "
             "Hover over a number for the change. PSRR changes are counted as ripple ratios.</p>")
    for d in DESIGNS:
        D = data[d]
        c = D["conditions"]
        H.append(f"<h3>{d}</h3><p class='mut'>Supply {c.get('vin')} V, load {float(c.get('imin', 0)) * 1e3:g} to {float(c.get('imax', 0)) * 1e3:g} mA, "
                 f"output capacitor {float(c.get('cl', 0)) * 1e6:g} uF with {c.get('esr')} ohm.</p>")
        H.append("<div class='wrap'>" + table(d, D, latest(D["layouts"])) + "</div>")
        H.append(pictures(latest(D["layouts"])))
    H.append(notes.get("NOTES_MID", ""))
    H.append("<h2>Every finished layout</h2>")
    for d in DESIGNS:
        H.append(f"<h3>{d}</h3><div class='wrap'>" + table(d, data[d], data[d]["layouts"]) + "</div>")
    left = lay.get("left_out") or []
    if left:
        H.append("<h2>Runs left out</h2><table><tr><th>Design</th><th>Run</th><th>Drawn by</th><th>Why</th></tr>"
                 + "".join(f"<tr><td>{E(x['design'])}</td><td>{E(x['run'])}</td><td style='text-align:left'>{E(x.get('by', ''))}</td><td style='text-align:left'>{E(x['why'])}</td></tr>" for x in left)
                 + "</table>")
    H.append(notes.get("NOTES_END", ""))
    H.append("</main></body></html>")
    open(os.path.join(OUT, "index.html"), "w").write("\n".join(H))

    # summary.json and summary.md
    S = {"written": time.strftime("%Y-%m-%d %H:%M"), "limit_pct": LIMIT, "designs": {}}
    md = ["# LDO layouts after parasitic extraction", "",
          f"{n_all} finished layouts, {n_sim} simulated on both extracted netlists. Limit for 'worse than the schematic': {LIMIT:g} %.", ""]
    for d in DESIGNS:
        D = data[d]
        S["designs"][d] = {"schematic": D["schematic"], "reference_performance": D["reference"], "layouts": [
            {k: r.get(k) for k in ("id", "by", "kind", "source", "stamp", "area_um2", "bbox_um", "lvs", "generation", "tokens", "wall_clock_s", "netlists",
                                   "C_netlist_same_as_the_runs_own", "run_had_postsim", "rc_error", "pex", "rc", "worse", "over")} | {"result": verdict(r)[0]}
            for r in D["layouts"]]}
        md += [f"## {d}", "", "Latest finished layout of every drawer (C / R+C; schematic in the first row).", "",
               "| Drawn by | Layout | Area um² | VOUT full load V | Largest load in regulation mA | Load reg mV/mA | Line reg full load mV/V | Dropout mV | PSRR 1 kHz full load dB | Undershoot mV | Result |",
               "|---|---|---|---|---|---|---|---|---|---|---|"]
        s = D["schematic"]
        f = lambda x, nd: "–" if x is None else f"{x:.{nd}f}"
        keys = [("vout_imax_V", 4), ("load_in_regulation_mA", 0), ("load_reg_mV_per_mA", 4), ("line_reg_imax_mV_per_V", 2), ("dropout_imax_mV", 0),
                ("psrr_1kHz_imax_dB", 1), ("load_step_undershoot_mV", 1)]
        md.append("| schematic | | | " + " | ".join(f(s.get(k), nd) for k, nd in keys) + " | |")
        for r in latest(D["layouts"]):
            two = lambda k, nd: f"{f((r['pex'] or {}).get(k), nd)} / {f((r['rc'] or {}).get(k), nd)}"
            md.append(f"| {r['by']} | {r['stamp'] if r['kind'] == 'openlayout' else r['flow']} | {f(r.get('area_um2'), 0)} | "
                      + " | ".join(two(k, nd) for k, nd in keys) + f" | {verdict(r)[0]} |")
        md.append("")
    json.dump(S, open(os.path.join(OUT, "summary.json"), "w"), indent=1, default=str)
    open(os.path.join(OUT, "summary.md"), "w").write("\n".join(md) + "\n")
    print(open(os.path.join(OUT, "summary.md")).read())
    for d in DESIGNS:
        for r in data[d]["layouts"]:
            print(d, "|", r["by"], "|", r["stamp"], "|", verdict(r)[0], "| C over:", r["over"].get("pex"), "| R+C over:", r["over"].get("rc"))


if __name__ == "__main__":
    main()
