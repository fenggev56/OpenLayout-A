#!/usr/bin/env python3
"""The page of the LDO layout work: results/debug/ldo_layout/{index.html, summary.json, summary.md}.

  source env.sh; $OLA_PY scripts/ldo_layout_report.py <evaluation tag> [<tag> ...]        e.g. ldo_eval_v1 ldo_eval_v2

Per tag the runs of scripts/eval_cmp_job.sh with an LDO design list (logs/<tag>/<model>_runs.tsv). Per design: the schematic
on the bench, then every run (drawn by, tag) on the C and the R+C netlist, coloured against the schematic as in
scripts/ldo_post_route_report.py. Then the variants: per topology what the sizings differ in and how much the layouts of one
model differ (area, outline, shape of the pass device, order of the components). `notes.py` in the result folder (NOTES_TOP,
NOTES_MID, NOTES_END: HTML strings) is put between the parts."""
import glob, html, json, os, re, shutil, sys, time
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
sys.path.insert(0, os.path.join(ROOT, "scripts"))
from ola import config as C, debug as DBG
import ldo_post_route_report as P
import ldo_eval_status as ST

OUT = os.path.join(ROOT, "results", "debug", "ldo_layout")
P.OUT = OUT
E = html.escape
LIMIT = P.LIMIT
MODEL = {"deepseek": "DeepSeek (thinking off)", "qwen": "Qwen3.5-9B (thinking off)"}
TOPO = lambda d: re.sub(r"^ldo_", "", d).rsplit("_", 2)[0] if re.search(r"_\d+$", d) else re.sub(r"^ldo_", "", d)
VAR = lambda d: "_".join(d.rsplit("_", 2)[1:]) if re.search(r"_\d+$", d) else ""


def J(p, default=None):
    try:
        return json.load(open(p))
    except Exception:
        return default


def layout_facts(rd, design):
    """What a finished layout looks like, from its saved state: outline, the pass device's rows and fingers, the components
    bottom to top / left to right, wire length."""
    st = J(os.path.join(rd, "signoff", "layout_state.json"))
    if not st:
        return None
    comps = {k: c for k, c in st["components"].items() if c.get("box")}
    if not comps:
        return None
    big = max(comps, key=lambda k: comps[k]["box"]["w"] * comps[k]["box"]["h"])
    try:                                                        # the pass device: the component of the device with the largest current
        from ola import postsim, design as DS
        cur = (postsim.operating_currents(DS.Design(design).d) or {}).get("devices") or {}
        top = max(cur, key=cur.get) if cur else None
        big = next((k for k, c in comps.items() if top in c["devices"]), big)
    except Exception:
        pass
    b = comps[big]
    rows_of = [r for r in b["rows"] if any(t != "DUM" for t in r)]
    main = max(rows_of, key=len) if rows_of else []
    n_main = sum(1 for r in rows_of if len(r) >= 0.5 * len(main))
    x0 = min(c["box"]["x"] for c in comps.values()); y0 = min(c["box"]["y"] for c in comps.values())
    x1 = max(c["box"]["x"] + c["box"]["w"] for c in comps.values()); y1 = max(c["box"]["y"] + c["box"]["h"] for c in comps.values())
    order = [k for k, c in sorted(comps.items(), key=lambda kc: (round(kc[1]["box"]["y"] / 10), kc[1]["box"]["x"]))]
    wire = sum(max(w["rect"][2] - w["rect"][0], w["rect"][3] - w["rect"][1]) for w in st["wires"])
    rel = lambda c: [round((c["box"]["x"] + c["box"]["w"] / 2 - x0) / max(x1 - x0, 1e-6), 2), round((c["box"]["y"] + c["box"]["h"] / 2 - y0) / max(y1 - y0, 1e-6), 2)]
    return {"components": len(comps), "groups": {k: sorted(c["devices"]) for k, c in comps.items()},
            "largest": {"name": big, "devices": b["devices"][:3], "rows": n_main, "units_per_row": len(main),
                        "box_um": [round(b["box"]["w"], 1), round(b["box"]["h"], 1)], "share_of_outline": round(b["box"]["w"] * b["box"]["h"] / max((x1 - x0) * (y1 - y0), 1e-6), 2),
                        "centre_rel": rel(b)},
            "outline_um": [round(x1 - x0, 1), round(y1 - y0, 1)], "aspect": round((x1 - x0) / max(y1 - y0, 1e-6), 2),
            "order": order, "wire_um": round(wire), "centres_rel": {k: rel(c) for k, c in comps.items()},
            "device_group": {dv: k for k, c in comps.items() for dv in c["devices"]}}


def load(tags):
    data = {}
    for tag in tags:
        for r in ST.rows(tag):
            d = r["design"]
            D = data.setdefault(d, {"schematic": None, "layouts": []})
            V = r["views"]
            sch = V.get("sch") if isinstance(V.get("sch"), dict) and "error" not in V["sch"] else None
            if sch and not D["schematic"]:
                D["schematic"] = sch
            pex, rc = (V.get(k) if isinstance(V.get(k), dict) and "error" not in V[k] else None for k in ("pex", "rc"))
            folder = os.path.join("layouts", d, f"{r['model']}_{tag}")
            os.makedirs(os.path.join(OUT, folder), exist_ok=True)
            png = os.path.join(r["run"] or "", "signoff", d + ".png")
            if os.path.exists(png) and not os.path.exists(os.path.join(OUT, folder, "layout.png")):
                shutil.copy(png, os.path.join(OUT, folder, "layout.png"))
            row = {"id": f"{d}__{r['model']}_{tag}", "design": d, "by": MODEL.get(r["model"], r["model"]), "model": r["model"], "tag": tag, "kind": "openlayout",
                   "stamp": tag, "flow": tag, "folder": folder, "run": r["run"] and os.path.relpath(r["run"], ROOT), "done": r["done"], "state": r["stage"],
                   "clean": r["clean"], "drc": r["drc"], "lvs": "Circuits match uniquely." if r["lvs"] else ("no match" if r["lvs"] is False else None),
                   "area_um2": r["area"], "bbox_um": r["bbox"], "tokens": r["tokens"], "seconds": r["seconds"], "pex": pex, "rc": rc,
                   "completed_by_engine": r["completed_by_engine"], "facts": layout_facts(r["run"], d) if r["run"] and r["done"] else None, "worse": {}, "over": {}}
            D["layouts"].append(row)
    for d, D in data.items():
        sch = D["schematic"] or (J(os.path.join(OUT, "schematic_bench.json"), {}) or {}).get(d) or {}
        D["schematic"] = sch if "error" not in sch else {}
        tb = J(os.path.join(C.EVAL_SET, "ldo", d, "reference", "testbench", "tb.json"), {})
        D["reference"], D["conditions"], D["dataset"] = tb.get("reference_performance") or {}, tb.get("conditions") or {}, tb.get("dataset_performance") or {}
        for r in D["layouts"]:
            for v in ("pex", "rc"):
                w = {}
                for m, a in D["schematic"].items():
                    x = r[v]
                    if not isinstance(a, (int, float)) or x is None:
                        continue
                    b = x.get(m)
                    if b is None:
                        w[m] = None
                    elif isinstance(b, (int, float)):
                        p = DBG._worse_pct(m, a, b)
                        if p is not None:
                            w[m] = round(p, 1)
                r["worse"][v] = w
                r["over"][v] = sorted((m for m, p in w.items() if p is None or p > LIMIT), key=lambda m: -(w[m] if w[m] is not None else 1e9))
    return data


def verdict(r):
    if not r["done"]:
        return f"not finished (at {r['state']})", "na"
    if not r["clean"]:
        return f"not clean: DRC {r['drc']}, LVS {r['lvs']}", "bad"
    return P.verdict(r)


def works(r):
    return bool(r["done"] and r["clean"] and r["pex"] and r["rc"] and r["pex"].get("in_regulation_at_full_load") and r["rc"].get("in_regulation_at_full_load"))


def table(d, D, rows):
    P.verdict = verdict_plain
    return P.table(d, D, rows)


_pv = P.verdict
def verdict_plain(r):
    if not r.get("done", True):
        return f"not finished (at {r.get('state')})", "na"
    if r.get("clean") is False:
        return f"not clean: DRC {r['drc']}, LVS {r['lvs']}", "bad"
    return _pv(r)


def variants(data, model):
    """Per topology: what the variants' layouts by one model differ in."""
    topo = {}
    for d, D in data.items():
        for r in D["layouts"]:
            if r["model"] == model and r["facts"]:
                topo.setdefault(TOPO(d), {})[VAR(d)] = r           # the last tag wins
    out = {}
    for t, V in sorted(topo.items()):
        if len(V) < 2:
            continue
        names = sorted(V)
        base = V[names[0]]["facts"]
        rows = []
        for v in names:
            f = V[v]["facts"]
            same_groups = sorted(map(tuple, f["groups"].values())) == sorted(map(tuple, base["groups"].values()))
            # how far each DEVICE sits from where it sits in the first variant, in shares of the outline
            mv = []
            for dv, k in f["device_group"].items():
                kb = base["device_group"].get(dv)
                if kb:
                    a, b = f["centres_rel"][k], base["centres_rel"][kb]
                    mv.append(((a[0] - b[0]) ** 2 + (a[1] - b[1]) ** 2) ** 0.5)
            rows.append({"variant": v, "run": V[v]["run"], "area_um2": V[v]["area_um2"], "outline_um": f["outline_um"], "aspect": f["aspect"],
                         "components": f["components"], "same_grouping_as_first": same_groups, "pass_device": f["largest"], "wire_um": f["wire_um"],
                         "mean_device_shift_vs_first": round(sum(mv) / len(mv), 2) if mv else None, "works": works(V[v]),
                         "over_rc": len(V[v]["over"].get("rc", []))})
        areas = [r["area_um2"] for r in rows if r["area_um2"]]
        out[t] = {"rows": rows, "area_spread": round(max(areas) / min(areas), 2) if areas else None}
    return out


def main(tags):
    data = load(tags)
    notes = {}
    nf = os.path.join(OUT, "notes.py")
    if os.path.exists(nf):
        exec(open(nf).read(), notes)
    sizing = J(os.path.join(OUT, "variant_sizing.json"), {})
    css = open(os.path.join(ROOT, "scripts", "ldo_post_route_report.py")).read().split('css = """', 1)[1].split('"""', 1)[0]
    H = [f"<!doctype html><html lang='en'><head><meta charset='utf-8'><meta name='viewport' content='width=device-width, initial-scale=1'>"
         f"<title>LDO layout results</title><style>{css}\ntd.na{{color:var(--mut)}}</style></head><body><main>", "<h1>LDO layouts by the agents, after extraction</h1>",
         f"<p class='mut'>Evaluations {', '.join(tags)}. Written {time.strftime('%Y-%m-%d %H:%M')}.</p>", notes.get("NOTES_TOP", "")]
    # ---- summary table
    H.append("<h2>Summary</h2><table><tr><th>Evaluation</th><th>Drawn by</th><th>Runs</th><th>Finished</th><th>Clean (DRC 0 / 0, LVS)</th>"
             "<th>Regulates at full load on C and R+C</th><th>Every number within %g %% on C</th><th>… and on R+C</th><th>Tokens (M)</th></tr>" % LIMIT)
    S = {"written": time.strftime("%Y-%m-%d %H:%M"), "tags": tags, "limit_pct": LIMIT, "summary": [], "designs": {}}
    for tag in tags:
        for m in MODEL:
            R = [r for D in data.values() for r in D["layouts"] if r["tag"] == tag and r["model"] == m]
            if not R:
                continue
            row = {"tag": tag, "model": m, "runs": len(R), "finished": sum(1 for r in R if r["done"]), "clean": sum(1 for r in R if r["done"] and r["clean"]),
                   "regulates": sum(1 for r in R if works(r)), "within_limit_C": sum(1 for r in R if works(r) and not r["over"].get("pex")),
                   "within_limit_RC": sum(1 for r in R if works(r) and not r["over"].get("pex") and not r["over"].get("rc")),
                   "tokens_M": round(sum(r["tokens"] or 0 for r in R) / 1e6, 1)}
            S["summary"].append(row)
            H.append(f"<tr><td>{E(tag)}</td><td style='text-align:left'>{E(MODEL[m])}</td><td>{row['runs']}</td><td>{row['finished']}</td><td>{row['clean']}</td>"
                     f"<td>{row['regulates']}</td><td>{row['within_limit_C']}</td><td>{row['within_limit_RC']}</td><td>{row['tokens_M']}</td></tr>")
    H.append("</table>")
    H.append(notes.get("NOTES_MID", ""))
    # ---- variants
    H.append("<h2>The variants of one topology</h2>")
    Vall = {}
    for m in MODEL:
        Vm = variants(data, m)
        Vall[m] = Vm
        if not Vm:
            continue
        H.append(f"<h3>Layouts by {E(MODEL[m])}</h3>")
        for t, v in Vm.items():
            H.append(f"<p><b>{E(t)}</b>: area differs by a factor of {v['area_spread']} between its variants.</p><div class='wrap'><table><tr><th>Variant</th><th>Area (um²)</th>"
                     "<th>Outline (um)</th><th>Width / height</th><th>Components</th><th>Same device grouping as the first variant</th><th>Largest component: rows × units</th>"
                     "<th>its box (um)</th><th>its share of the outline</th><th>Mean shift of a device against the first variant (share of the outline)</th>"
                     "<th>Wire (um)</th><th>Regulates on C and R+C</th><th>Numbers over the limit on R+C</th></tr>")
            for r in v["rows"]:
                p = r["pass_device"]
                H.append(f"<tr><td>{E(r['variant'])}</td><td>{P.num(r['area_um2'], 0)}</td><td>{r['outline_um'][0]} × {r['outline_um'][1]}</td><td>{r['aspect']}</td><td>{r['components']}</td>"
                         f"<td>{'yes' if r['same_grouping_as_first'] else 'no'}</td><td>{p['rows']} × {p['units_per_row']}</td><td>{p['box_um'][0]} × {p['box_um'][1]}</td>"
                         f"<td>{p['share_of_outline']}</td><td>{P.num(r['mean_device_shift_vs_first'], 2)}</td><td>{r['wire_um']}</td>"
                         f"<td>{'yes' if r['works'] else 'no'}</td><td>{r['over_rc']}</td></tr>")
            H.append("</table></div>")
    if sizing:
        H.append("<h3>What the variants differ in (netlists)</h3><table><tr><th>Topology</th><th>Devices</th><th>Devices whose size differs between variants</th>"
                 "<th>Same device names</th><th>Same nets</th><th>Pass device: finger W × L × count per variant</th></tr>")
        for t, s in sizing.items():
            big = max((c for c in s["changed"] if c["type"] in ("nfet", "pfet")), key=lambda c: max((x[0] * x[2]) if x else 0 for x in c["w_l_m"]), default=None)
            H.append(f"<tr><td>{E(t)}</td><td>{s['devices']}</td><td>{len(s['changed'])}</td><td>{'yes' if s['same_devices'] else 'no'}</td><td>{'yes' if s['same_nets'] else 'no'}</td>"
                     f"<td style='text-align:left;white-space:normal;max-width:520px'>{E(big['device']) + ': ' + ', '.join(f'{v}: {x[0]} × {x[1]} × {x[2]}' for v, x in zip(s['variants'], big['w_l_m']) if x) if big else ''}</td></tr>")
        H.append("</table>")
    H.append(notes.get("NOTES_VARIANTS", ""))
    # ---- per design
    H.append("<h2>Every design</h2><p>Two rows per layout: the netlist with all extracted capacitors (C) and the one with wire resistance as well (R+C). "
             f"Red: more than {LIMIT:g} % worse than the schematic on this bench, or not measurable; green: more than {LIMIT:g} % better. Hover for the change.</p>")
    for d in sorted(data, key=lambda x: (TOPO(x), VAR(x))):
        D = data[d]
        c = D["conditions"]
        H.append(f"<h3>{d}</h3><p class='mut'>Supply {c.get('vin')} V, load {float(c.get('imin', 0)) * 1e3:g} to {float(c.get('imax', 0)) * 1e3:g} mA, "
                 f"output capacitor {float(c.get('cl', 0)) * 1e12:g} pF.</p><div class='wrap'>" + table(d, D, D["layouts"]) + "</div>")
        H.append(P.pictures([r for r in D["layouts"] if r["done"]]))
        S["designs"][d] = {"schematic": D["schematic"], "layouts": [{k: r.get(k) for k in ("id", "by", "tag", "run", "done", "state", "clean", "drc", "lvs", "area_um2", "bbox_um", "tokens",
                                                                                           "seconds", "pex", "rc", "over", "facts", "completed_by_engine")}
                                                                    | {"result": verdict(r)[0], "regulates": works(r)} for r in D["layouts"]]}
    H.append(notes.get("NOTES_END", ""))
    H.append("</main></body></html>")
    open(os.path.join(OUT, "index.html"), "w").write("\n".join(H))
    S["variants"] = Vall
    json.dump(S, open(os.path.join(OUT, "summary.json"), "w"), indent=1, default=str)
    md = ["# LDO layouts by the agents, after extraction", "", "| Evaluation | Drawn by | Runs | Finished | Clean | Regulates on C and R+C | Within limit on C | and on R+C | Tokens (M) |",
          "|---|---|---|---|---|---|---|---|---|"]
    md += [f"| {r['tag']} | {MODEL[r['model']]} | {r['runs']} | {r['finished']} | {r['clean']} | {r['regulates']} | {r['within_limit_C']} | {r['within_limit_RC']} | {r['tokens_M']} |" for r in S["summary"]]
    open(os.path.join(OUT, "summary.md"), "w").write("\n".join(md) + "\n")
    print("\n".join(md))


if __name__ == "__main__":
    main(sys.argv[1:] or ["ldo_eval_v1"])
