#!/usr/bin/env python3
"""Copy the final layouts to results/layouts/ and rewrite the results table in README.md from results/evaluation.json.

  python evaluate.py && python scripts/publish_results.py"""
import json, os, re, shutil, sys

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
E = json.load(open(os.path.join(ROOT, "results", "evaluation.json")))
out = os.path.join(ROOT, "results", "layouts")
os.makedirs(out, exist_ok=True)
rows = []
order = sorted(E, key=lambda n: (E[n]["level"] != "device-level", n))
for n in order:
    v = E[n]
    o, r, b = v["ours"], v["reference"], v.get("scripted_baseline", {})
    so = os.path.join(o["run_dir"], "signoff")
    for f, g in ((f"{n}.png", f"{n}.png"), (f"{n}_floorplan.png", f"{n}_floorplan.png"), (f"{n}.gds", f"{n}.gds")):
        if os.path.exists(os.path.join(so, f)):
            shutil.copy(os.path.join(so, f), os.path.join(out, g))
    if os.path.exists(os.path.join(o["run_dir"], "report.md")):
        shutil.copy(os.path.join(o["run_dir"], "report.md"), os.path.join(out, f"{n}_report.md"))
    tg = v.get("postsim", {}).get("targets", {})
    t = lambda c: f"{sum(x['pass'] for x in tg[c])}/{len(tg[c])}" if tg.get(c) else "n/a"
    views = v.get("postsim", {}).get("views", {})
    sim = "no" if not views or "error" in views else ("C and R+C" if "rc" in views and "error" not in views["rc"] else "C only")
    kinds = sorted({d["type"] for d in json.load(open(os.path.join(ROOT, "designs", n, "design.json")))["devices"].values()})
    rows.append(f"| `{n}` | {', '.join(kinds)} | {o['drc_magic']} / {o['drc_klayout']} | {'match' if o['lvs'] == 'Circuits match uniquely.' else o['lvs']} | "
                f"{o['area_um2']} | {r['area_um2']} | {o.get('area_vs_reference')} | {sim} | {t('rc') if tg.get('rc') else t('pex')} | {t('ref_rc')} | "
                f"{o['review_rounds_total']} | {round(o['wall_clock_s'] / 60, 1)} |")
table = ("| Design | Devices | DRC Magic / KLayout | LVS | Area (um2) | Reference area | Area / ref. | Post-layout sim | Targets met (ours) | Targets met (reference) | Review rounds | Minutes |\n"
         "|---|---|---|---|---|---|---|---|---|---|---|---|\n" + "\n".join(rows))
p = os.path.join(ROOT, "README.md")
s = open(p).read()
a, b = s.index("<!-- RESULTS:BEGIN -->"), s.index("<!-- RESULTS:END -->")
s = s[:a] + "<!-- RESULTS:BEGIN -->\n" + table + "\n" + s[b:]
open(p, "w").write(s)
print(table)
