#!/usr/bin/env python3
"""Every finished layout of every model, in high resolution, with its post-route simulation results: one PDF per model (one
layout per page, the simulation table above it), the PNGs, and postsim_results.md / .csv.

  source env.sh; python3 scripts/layout_debug_pdf.py [--models a,b] [--maxpx 9000] [--maxscale 240] [--out results/layouts/layout_debug]

For each model and design the latest run of that model with a sign-off GDS is taken (for the PLLs whose dummy capacitors were
repaired afterwards, the repaired GDS in runs/_resignoff). The GDS is rendered again by KLayout with the SKY130 colours, up to
`maxscale` px per um and `maxpx` px on the longer side, and put into the PDF without resampling (zoom in to see single wires).
Needs matplotlib (the system python3) and klayout (env.sh). Run it again after more runs have finished: pictures are re-rendered
only when the run changed."""
import argparse, glob, json, os, shutil, subprocess, sys, tempfile
from concurrent.futures import ThreadPoolExecutor
import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
from matplotlib.backends.backend_pdf import PdfPages
from PIL import Image
Image.MAX_IMAGE_PIXELS = None

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
RUNS, DESIGNS = os.path.join(ROOT, "runs"), os.path.join(ROOT, "designs")
RENDER = os.path.join(ROOT, "ola", "flow", "kl_render.py")
AMPS = ("ota_", "opamp_", "comp_")


def records():
    """{model: {design: info}} - the latest finished run of each design by each model."""
    out = {}
    cand = [d for d in glob.glob(os.path.join(RUNS, "*", "*")) if os.path.isdir(d) and not os.path.basename(os.path.dirname(d)).startswith("_")]
    cand += glob.glob(os.path.join(RUNS, "_api_smoke", "*"))
    for rd in sorted(cand, key=lambda d: os.path.basename(d)[-15:]):
        try:
            rec = json.load(open(os.path.join(rd, "run_record.json")))
        except Exception:
            continue
        name, model = rec.get("design"), rec.get("model")
        gds = os.path.join(rd, "signoff", f"{name}.gds")
        if not name or not model or not os.path.exists(gds) or not os.path.isdir(os.path.join(DESIGNS, name)):
            continue
        so, st, note = rec.get("signoff") or {}, rec.get("stages") or {}, []
        fixed = os.path.join(RUNS, "_resignoff", name, os.path.basename(rd), "signoff", f"{name}.gds")
        if os.path.exists(fixed):
            gds = fixed
            note.append("dummy capacitors repaired after the run")
            try:
                so = {**so, **json.load(open(os.path.join(os.path.dirname(fixed), "signoff.json")))}
            except Exception:
                pass
        size = so.get("size") or ((so.get("metrics") or {}).get("floorplan") or {})
        w, h = size.get("w_um", size.get("width_um")), size.get("h_um", size.get("height_um"))
        blocks = (st.get("blocks") or {}).get("blocks") or {}
        mfree = []                                             # parts of this layout that no agent made
        if blocks:
            notag = [k for k, v in blocks.items() if not (str(v.get("built_by")).startswith("agents") and "default routing" not in str(v.get("built_by")))]
            note.append(f"blocks by agents {len(blocks) - len(notag)}/{len(blocks)}")
            mfree += [f"block {k}: {str(blocks[k].get('built_by'))[:40]}" for k in notag]
            for s_ in ("top_floorplan", "top_routing"):
                fb = (st.get(s_) or {}).get("fallback")
                if fb:
                    note.append(f"{s_.replace('_', ' ')} completed by the engine, not the agents")
                    mfree.append(f"{s_.replace('_', ' ')} completed by the engine")
        if rec.get("fallbacks"):
            note.append("rule-based completion used: " + "; ".join(rec["fallbacks"])[:90])
            mfree.append("rule-based floorplan completion")
        if (((st.get("debug") or {}).get("strategies")) or {}).get("adopted"):
            mfree.append("a model-free strategy was adopted")
        prev = out.get(model, {}).get(name)
        if prev and not prev["model_free"] and mfree:          # an agents-only run of this design exists: a later run with model-free parts does not replace it
            continue
        out.setdefault(model, {})[name] = {"model_free": mfree, "postsim": so.get("postsim") or {},
                                           "rc_note": (so.get("extract") or {}).get("rc_extraction") or "",
            "run": os.path.relpath(rd, ROOT), "gds": gds, "mtime": os.path.getmtime(gds),
            "drc": f"{(so.get('drc_magic') or {}).get('count')} / {(so.get('drc_klayout') or {}).get('count')}",
            "lvs": str((so.get("lvs") or {}).get("result")), "clean": so.get("clean"),
            "size": f"{w} x {h} um" if w else "-", "area": size.get("area_um2"), "note": "; ".join(note)}
    return out


def render(gds, png, maxpx, maxscale):
    tmp = tempfile.mkdtemp(prefix="render_")
    try:
        os.makedirs(os.path.join(tmp, "x"))
        shutil.copy(gds, os.path.join(tmp, "x", "x.gds"))
        r = subprocess.run(["klayout", "-b", "-r", RENDER, "-rd", "designs=x", "-rd", f"root={tmp}", "-rd", f"maxpx={maxpx}", "-rd", f"maxscale={maxscale}",
                            "-rd", f"out={png}"], cwd=tmp, capture_output=True, text=True, stdin=subprocess.DEVNULL,
                           env={**os.environ, "QT_QPA_PLATFORM": "offscreen"})
        if not os.path.exists(png):
            raise RuntimeError("render failed: " + (r.stdout + r.stderr)[-400:])
        import re
        m = re.search(r"RENDER x ([\d.]+) x ([\d.]+) um", r.stdout)
        if m:                                                  # the outline of the GDS itself (the run record holds the floorplan's box for cells)
            open(png + ".size", "w").write(f"{m.group(1)} {m.group(2)}")
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
    return png


def eng(v):
    """A number with an SI prefix, 4 significant digits."""
    if not isinstance(v, (int, float)):
        return "-"
    if v == 0:
        return "0"
    for lim, suf in ((1e9, "G"), (1e6, "M"), (1e3, "k"), (1, ""), (1e-3, "m"), (1e-6, "u"), (1e-9, "n"), (1e-12, "p"), (1e-15, "f")):
        if abs(v) >= lim:
            return f"{v / lim:.4g}{suf}"
    return f"{v:.3g}"


def sim_rows(ps):
    """Post-route simulation of one layout as rows (metric, schematic, C, change %, R+C, change %) and target rows."""
    V = ps.get("views") or {}
    sch, pex, rc = (V.get(k) or {} for k in ("sch", "pex", "rc"))
    rows = []
    for k, a_ in sch.items():
        if k == "runtime_s" or not isinstance(a_, (int, float)):
            continue
        def ch(b):
            # no percentage against a schematic value that is zero up to solver noise (an offset of 6e-11 uV)
            return round(100 * (b - a_) / abs(a_), 2) if isinstance(b, (int, float)) and abs(a_) > 1e-6 else None
        rows.append((k, a_, pex.get(k), ch(pex.get(k)), rc.get(k), ch(rc.get(k))))
    T, tg = ps.get("targets") or {}, []
    for t in T.get("sch") or []:
        row = [t.get("metric"), t.get("target")]
        for v in ("sch", "pex", "rc"):
            x = next((y for y in T.get(v) or [] if y.get("metric") == t.get("metric")), None)
            row.append(None if x is None else (x.get("value"), x.get("pass")))
        tg.append(row)
    return rows, tg


def sim_lines(i):
    """The text block printed above a layout."""
    ps = i.get("postsim") or {}
    rows, tg = sim_rows(ps)
    if not rows:
        return ["Post-route simulation: no result in the run record" + (f" ({str(ps.get('error') or ps.get('skipped'))[:100]})" if ps.get("error") or ps.get("skipped") else "")]
    pc = lambda x: "-" if x is None else f"{x:+.2f} %"
    L = ["Post-route simulation (ngspice): schematic against the layout's extracted netlist"
         + (f". Bench: {ps['bench']}" if ps.get("bench") else ""),
         f"{'metric':<24}{'schematic':>12}{'extracted C':>14}{'change':>11}{'extracted R+C':>16}{'change':>11}"]
    L += [f"{k:<24}{eng(a_):>12}{eng(b):>14}{pc(cb):>11}{eng(c):>16}{pc(cc):>11}" for k, a_, b, cb, c, cc in rows]
    if tg:
        cell = lambda x: "-" if x is None else f"{eng(x[0])} {'pass' if x[1] else 'FAIL'}"
        L += ["", f"{'target':<24}{'':>12}{'schematic':>14}{'':>11}{'extracted C':>16}{'R+C':>15}"]
        L += [f"{str(m_):<14}{str(t_):>22}{cell(a_):>14}{'':>11}{cell(b):>16}{cell(c):>15}" for m_, t_, a_, b, c in tg]
    notes = [str(n_) for n_ in ps.get("notes") or []] + ([f"no R+C view: {i['rc_note']}"] if i.get("rc_note") and not (ps.get("views") or {}).get("rc") else [])
    if notes:
        L += ["", "Notes: " + "; ".join(notes)[:200]]
    return L


def order(n):
    return (0 if n.startswith("pll_") else 1 if n.startswith(AMPS) else 2, n)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--models", default="")
    ap.add_argument("--maxpx", type=int, default=9000)
    ap.add_argument("--maxscale", type=float, default=240)
    ap.add_argument("--out", default=os.path.join(ROOT, "results", "layouts", "layout_debug"))
    ap.add_argument("--agents-only", default="", metavar="MODELS",
                    help="comma-separated models (or 'all') whose layouts with model-free parts (a block by the scripted policy or the default router, "
                         "a top level completed by the engine, a rule-completed floorplan) are left out")
    ap.add_argument("--dpi", type=int, default=600, help="only sets the page size (pixels / dpi inches); the picture is stored pixel for pixel")
    a = ap.parse_args()
    R = records()
    models = [m for m in a.models.split(",") if m] or sorted(R)
    strict = sorted(R) if a.agents_only == "all" else [m for m in a.agents_only.split(",") if m]
    removed = {}
    for m in strict:
        for n in [n for n, i in R.get(m, {}).items() if i["model_free"]]:
            removed.setdefault(m, {})[n] = R[m].pop(n)
            for f in (os.path.join(a.out, "png", m, n + e) for e in (".png", ".png.src", ".png.size")):
                if os.path.exists(f):
                    os.remove(f)
    jobs = []
    for m in models:
        for n, i in R.get(m, {}).items():
            i["png"] = os.path.join(a.out, "png", m, n + ".png")
            os.makedirs(os.path.dirname(i["png"]), exist_ok=True)
            stamp = i["png"] + ".src"
            src = f"{i['gds']} {i['mtime']} {a.maxpx} {a.maxscale}"
            if not (os.path.exists(i["png"]) and os.path.exists(i["png"] + ".size") and os.path.exists(stamp) and open(stamp).read() == src):
                jobs.append((i, stamp, src))
    def do(j):
        i, stamp, src = j
        render(i["gds"], i["png"], a.maxpx, a.maxscale)
        open(stamp, "w").write(src)
    with ThreadPoolExecutor(8) as ex:
        list(ex.map(do, jobs))
    print(f"rendered {len(jobs)} picture(s)")
    for m in models:
        for n, i in R.get(m, {}).items():
            if os.path.exists(i["png"] + ".size"):
                w, h = map(float, open(i["png"] + ".size").read().split())
                i["size"], i["area"] = f"{w:g} x {h:g} um", round(w * h, 1)
    index = ["# Layouts by model, high resolution", "",
             "One PDF per model, one layout per page, rendered from the sign-off GDS (`scripts/layout_debug_pdf.py`), with the post-route simulation "
             "results (schematic, extracted C, extracted R+C) printed above each layout. The PNGs are in `png/<model>/`; all simulation results are "
             "also in `postsim_results.md` and `postsim_results.csv`.", ""]
    for m in models:
        D = R.get(m, {})
        if not D:
            continue
        names = sorted(D, key=order)
        pdf = os.path.join(a.out, f"{m}.pdf")
        with PdfPages(pdf) as pp:
            # first page: the list
            fig = plt.figure(figsize=(11, max(4, 1.2 + 0.24 * len(names))))
            fig.text(0.03, 1 - 0.5 / fig.get_figheight(), f"{m}: {len(names)} finished layouts" + (" (agents only)" if m in strict else ""), fontsize=15, weight="bold", va="top")
            y = 1 - 1.0 / fig.get_figheight()
            for k, n in enumerate(names):
                i = D[n]
                fig.text(0.03, y - k * 0.24 / fig.get_figheight(),
                         f"{k + 2:>3}  {n:<20} DRC {i['drc']:<8} LVS {'match' if 'match uniquely' in i['lvs'] else i['lvs'][:22]:<8} {i['size']:<22} {i['run']}"
                         + (f"   [{i['note']}]" if i["note"] else ""), fontsize=6.5, family="monospace", va="top")
            pp.savefig(fig)
            plt.close(fig)
            for n in names:
                i = D[n]
                im = Image.open(i["png"]).convert("RGB")
                W, H = im.size
                SL = sim_lines(i)
                fw = max(W / a.dpi, 8.5)
                z = min(2.2, fw / 8.5)                         # text grows with the page, so it reads the same on a wide PLL page
                head = (0.62 + 0.105 * len(SL) + 0.1) * z
                fh = H / a.dpi + head
                fig = plt.figure(figsize=(fw, fh))
                ax = fig.add_axes([(fw - W / a.dpi) / 2 / fw, 0, (W / a.dpi) / fw, (H / a.dpi) / fh])
                ax.imshow(im, interpolation="none")
                ax.axis("off")
                fig.text(0.01, 1 - 0.08 * z / fh, f"{n}   |   {m}", fontsize=10 * z, weight="bold", va="top")
                fig.text(0.01, 1 - 0.27 * z / fh, f"Magic / KLayout DRC {i['drc']}, LVS {i['lvs']}   |   {i['size']}, {i['area']} um2   |   {W} x {H} px   |   {i['run']}"
                         + (f"\n{i['note']}" if i["note"] else ""), fontsize=5.5 * z, va="top")
                for k_, line in enumerate(SL):
                    fig.text(0.01, 1 - (0.62 + 0.105 * k_) * z / fh, line, fontsize=5.6 * z, family="monospace", va="top", weight="bold" if k_ in (0, 1) else "normal")
                pp.savefig(fig, dpi=a.dpi)
                plt.close(fig)
        mb = os.path.getsize(pdf) / 1e6
        print(f"{m}: {len(names)} layouts -> {pdf} ({mb:.1f} MB)")
        index += [f"## {m} ({len(names)} layouts, `{m}.pdf`, {mb:.0f} MB)", ""]
        if m in strict:
            index += ["Agents-only: layouts with a part that no agent made are left out"
                      + (": " + "; ".join(f"`{n}` ({', '.join(i['model_free'])}; `{i['run']}`)" for n, i in sorted(removed.get(m, {}).items())) + "." if removed.get(m) else " (none had one)."), ""]
        index += [ "| Page | Design | Magic / KLayout DRC | LVS | Size | Picture (px) | Run | Note |", "|---|---|---|---|---|---|---|---|"]
        for k, n in enumerate(names):
            i = D[n]
            index.append(f"| {k + 2} | {n} | {i['drc']} | {i['lvs']} | {i['size']} | {'x'.join(map(str, Image.open(i['png']).size))} | `{i['run']}` | {i['note']} |")
        index.append("")
    import csv
    with open(os.path.join(a.out, "postsim_results.csv"), "w", newline="") as f:
        w_ = csv.writer(f)
        w_.writerow(["model", "design", "run", "metric", "schematic", "extracted_C", "change_C_pct", "extracted_RC", "change_RC_pct"])
        md = ["# Post-route simulation of every finished layout, by model", "",
              "Schematic against the layout's extracted netlist (C only, and R+C), simulated with ngspice. Change = (layout - schematic) / |schematic|. "
              "The same tables are printed above each layout in the PDFs; `postsim_results.csv` holds them as data.", ""]
        for m in models:
            if not R.get(m):
                continue
            md += [f"## {m}", ""]
            for n in sorted(R[m], key=order):
                i = R[m][n]
                rows, tg = sim_rows(i.get("postsim") or {})
                md += [f"### {n} (`{i['run']}`)", ""]
                if not rows:
                    md += ["No simulation result in the run record.", ""]
                    continue
                md += ["| Metric | Schematic | Extracted C | Change | Extracted R+C | Change |", "|---|---|---|---|---|---|"]
                for k, a_, b, cb, c, cc in rows:
                    w_.writerow([m, n, i["run"], k, a_, b, cb, c, cc])
                    md.append(f"| {k} | {eng(a_)} | {eng(b)} | {'-' if cb is None else f'{cb:+.2f} %'} | {eng(c)} | {'-' if cc is None else f'{cc:+.2f} %'} |")
                bad = [f"{t[0]} ({t[1]}) fails in " + ", ".join(v for v, x in zip(("schematic", "C", "R+C"), t[2:]) if x and not x[1]) for t in tg if any(x and not x[1] for x in t[2:])]
                if tg:
                    md += ["", f"Targets: {len(tg)} checked; " + ("all pass in every view that was simulated." if not bad else "; ".join(bad) + ".")]
                if i.get("rc_note") and not ((i.get("postsim") or {}).get("views") or {}).get("rc"):
                    md += ["", f"No R+C view: {i['rc_note']}."]
                md.append("")
        open(os.path.join(a.out, "postsim_results.md"), "w").write("\n".join(md) + "\n")
    pdfs = [os.path.join(a.out, f"{m}.pdf") for m in sorted(R) if os.path.exists(os.path.join(a.out, f"{m}.pdf"))]
    if shutil.which("pdfunite") and len(pdfs) > 1:              # all models in one file as well
        subprocess.run(["pdfunite", *pdfs, os.path.join(a.out, "all_models.pdf")], check=False)
        index[2] += " `all_models.pdf` holds all of them in one file."
    open(os.path.join(a.out, "README.md"), "w").write("\n".join(index) + "\n")


if __name__ == "__main__":
    main()
