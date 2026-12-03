#!/usr/bin/env python3
"""The layouts of one evaluation job (scripts/eval_sets_job.sh) as PDFs with their post-route simulation and run time.

  python3 scripts/eval_sets_pdf.py --tsv logs/eval_sets_<tag>_runs.tsv --out results/debug/eval_<tag> [--title "..."]

Writes <out>/<design>.pdf (one page: result line, run time, the simulation table, the layout rendered from the sign-off GDS),
<out>.pdf (a summary page, then all of them) and <out>.md / <out>.csv (one row per design, also those that did not reach
sign-off). Run scripts/postsim_missing.py first for runs whose record has no simulation. Needs matplotlib and klayout."""
import argparse, csv, json, os, sys
import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
from matplotlib.backends.backend_pdf import PdfPages
from PIL import Image
Image.MAX_IMAGE_PIXELS = None
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import layout_debug_pdf as LD

ROOT = LD.ROOT


def hms(s):
    s = int(round(float(s)))
    return f"{s // 3600}:{s % 3600 // 60:02d}:{s % 60:02d}"


def load(tsv):
    rows = []
    for l in open(tsv).read().splitlines()[1:]:
        t = l.split("\t")
        if len(t) < 5:
            continue
        d, rd, s0, s1, sec = t[:5]
        i = {"design": d, "run_dir": rd, "start": s0, "end": s1, "job_s": float(sec), "state": "no run folder", "postsim": {}}
        rp = os.path.join(rd, "run_record.json") if rd else ""
        if rd and os.path.exists(rp):
            rec = json.load(open(rp))
            so = rec.get("signoff") or {}
            st = rec.get("stats") or {}
            size = so.get("size") or ((so.get("metrics") or {}).get("floorplan") or {})
            w, h = size.get("w_um", size.get("width_um")), size.get("h_um", size.get("height_um"))
            gds = os.path.join(rd, "signoff", f"{d}.gds")
            i.update(model=rec.get("model"), wall_s=rec.get("wall_clock_s"), run=os.path.relpath(rd, ROOT),
                     drc=f"{(so.get('drc_magic') or {}).get('count')} / {(so.get('drc_klayout') or {}).get('count')}" if so else "-",
                     lvs=("match" if (so.get("lvs") or {}).get("match") else str((so.get("lvs") or {}).get("result"))[:40]) if so else "-",
                     clean=bool(so.get("clean")), size=f"{w} x {h} um" if w else "-", area=size.get("area_um2"),
                     postsim=so.get("postsim") or {}, rc_note=(so.get("extract") or {}).get("rc_extraction") or "",
                     gds=gds if os.path.exists(gds) else None, llm_calls=st.get("llm_calls"), tool_calls=st.get("tool_calls"),
                     passed=so.get("passed"), fallbacks=rec.get("fallbacks") or [],
                     stopped=next((f"{k}: {str(v.get('stopped') or v.get('error'))[:90]}" for k, v in (rec.get("stages") or {}).items()
                                   if isinstance(v, dict) and (v.get("stopped") or v.get("error"))), ""))
            i["state"] = "clean" if i["clean"] else ("sign-off not clean" if so else "stopped before sign-off")
        rows.append(i)
    return rows


def key_numbers(i):
    """A few numbers of the simulation for the summary row: 'metric sch -> C -> R+C'."""
    rows, tg = LD.sim_rows(i.get("postsim") or {})
    out = []
    for k, a_, b, cb, c, cc in rows[:40]:
        if any(x in k for x in ("UGF", "ugb", "Vos", "vos", "ratio_OUT_at_VIN", "ID_mismatch", "offset_mV", "delay_10mV", "INL", "vref_27C", "tc_ppm_per_C", "functional",
                                "ratio_err_C", "dVBE", "Cg_fF", "gm_uS")):
            out.append(f"{k} {LD.eng(a_)} / {LD.eng(b)} / {LD.eng(c)}")
    return "; ".join(out[:5])


def page(pp_list, i, png, dpi, title):
    im = Image.open(png).convert("RGB")
    W, H = im.size
    SL = LD.sim_lines(i)
    fw = max(W / dpi, 8.5)
    z = min(2.2, fw / 8.5)
    head = (0.80 + 0.105 * len(SL) + 0.1) * z
    fh = H / dpi + head
    fig = plt.figure(figsize=(fw, fh))
    ax = fig.add_axes([(fw - W / dpi) / 2 / fw, 0, (W / dpi) / fw, (H / dpi) / fh])
    ax.imshow(im, interpolation="none")
    ax.axis("off")
    fig.text(0.01, 1 - 0.08 * z / fh, f"{i['design']}   |   {i.get('model')}", fontsize=10 * z, weight="bold", va="top")
    fig.text(0.01, 1 - 0.27 * z / fh, f"Magic / KLayout DRC {i['drc']}, LVS {i['lvs']}   |   {i['size']}, {i['area']} um2   |   {i['run']}", fontsize=5.5 * z, va="top")
    fig.text(0.01, 1 - 0.42 * z / fh, f"Run time {hms(i['wall_s'] or i['job_s'])} h:mm:ss ({i['wall_s'] or i['job_s']:.0f} s; started {i['start']}, ended {i['end']})"
             f"   |   {i.get('llm_calls')} model calls, {i.get('tool_calls')} tool calls"
             + ("   |   simulation added after the run" if (i.get("postsim") or {}).get("added_after_run") else ""), fontsize=5.5 * z, va="top")
    for k_, line in enumerate(SL):
        fig.text(0.01, 1 - (0.80 + 0.105 * k_) * z / fh, line, fontsize=5.6 * z, family="monospace", va="top", weight="bold" if k_ in (0, 1) else "normal")
    for pp in pp_list:
        pp.savefig(fig, dpi=dpi)
    plt.close(fig)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--tsv", required=True)
    ap.add_argument("--out", required=True)
    ap.add_argument("--title", default="")
    ap.add_argument("--maxpx", type=int, default=7000)
    ap.add_argument("--maxscale", type=float, default=240)
    ap.add_argument("--dpi", type=int, default=600)
    a = ap.parse_args()
    rows = load(a.tsv)
    os.makedirs(a.out, exist_ok=True)
    os.makedirs(os.path.join(a.out, "png"), exist_ok=True)
    for i in rows:
        if i.get("gds"):
            i["png"] = os.path.join(a.out, "png", i["design"] + ".png")
            stamp, src = i["png"] + ".src", f"{i['gds']} {os.path.getmtime(i['gds'])} {a.maxpx} {a.maxscale}"
            if not (os.path.exists(i["png"]) and os.path.exists(stamp) and open(stamp).read() == src):
                try:
                    LD.render(i["gds"], i["png"], a.maxpx, a.maxscale)
                    open(stamp, "w").write(src)
                except Exception as e:
                    print("render failed:", i["design"], str(e)[:200])
                    i.pop("png")
            if i.get("png") and os.path.exists(i["png"] + ".size"):
                w, h = map(float, open(i["png"] + ".size").read().split())
                i["size"], i["area"] = f"{w:g} x {h:g} um", round(w * h, 1)
    title = a.title or f"Evaluation {os.path.basename(a.out)}"
    n_clean = sum(1 for i in rows if i["state"] == "clean")
    n_sim = sum(1 for i in rows if "views" in (i.get("postsim") or {}))
    tot = sum(i.get("wall_s") or i["job_s"] for i in rows)
    with PdfPages(a.out + ".pdf") as allpp:
        fig = plt.figure(figsize=(11, max(4, 1.6 + 0.24 * len(rows))))
        fh = fig.get_figheight()
        fig.text(0.03, 1 - 0.4 / fh, title, fontsize=13, weight="bold", va="top")
        fig.text(0.03, 1 - 0.75 / fh, f"{len(rows)} designs; {n_clean} DRC and LVS clean; {n_sim} with a post-route simulation; run times add up to {hms(tot)} "
                 f"(the job ran several at a time). Columns: design, result, Magic / KLayout DRC, LVS, size, run time.", fontsize=7, va="top")
        for k, i in enumerate(rows):
            fig.text(0.03, 1 - (1.15 + 0.24 * k) / fh,
                     f"{i['design']:<20} {i['state']:<26} DRC {i.get('drc', '-'):<9} LVS {i.get('lvs', '-')[:12]:<13} {str(i.get('size', '-')):<24} {hms(i.get('wall_s') or i['job_s']):>8}"
                     + (f"   {i['stopped']}" if i.get("stopped") and i["state"] != "clean" else ""), fontsize=6.3, family="monospace", va="top")
        allpp.savefig(fig)
        plt.close(fig)
        for i in rows:
            if i.get("png"):
                with PdfPages(os.path.join(a.out, i["design"] + ".pdf")) as one:
                    page([one, allpp], i, i["png"], a.dpi, title)
    md = [f"# {title}", "", f"{len(rows)} designs; {n_clean} DRC and LVS clean; {n_sim} with a post-route simulation. Run time = wall clock of the run "
          "(model calls, tools, sign-off, extraction, simulation). Simulation numbers: schematic / extracted C / extracted R+C.", "",
          "| Design | Result | Magic / KLayout DRC | LVS | Size | Run time (h:mm:ss) | Model calls | Post-route simulation | Run |", "|---|---|---|---|---|---|---|---|---|"]
    with open(a.out + ".csv", "w", newline="") as f:
        w_ = csv.writer(f)
        w_.writerow(["design", "result", "drc_magic_klayout", "lvs", "size", "area_um2", "run_time_s", "llm_calls", "tool_calls", "metric", "schematic", "extracted_C",
                     "change_C_pct", "extracted_RC", "change_RC_pct", "run"])
        for i in rows:
            t = i.get("wall_s") or i["job_s"]
            ps = i.get("postsim") or {}
            sim = key_numbers(i) or ("no bench" if not ps else str(ps.get("error") or "no result")[:60])
            md.append(f"| {i['design']} | {i['state']}{(' (' + i['stopped'] + ')') if i.get('stopped') and i['state'] != 'clean' else ''} | {i.get('drc', '-')} | {i.get('lvs', '-')} | "
                      f"{i.get('size', '-')} | {hms(t)} | {i.get('llm_calls')} | {sim} | `{i.get('run', '-')}` |")
            srows, _ = LD.sim_rows(ps)
            base = [i["design"], i["state"], i.get("drc"), i.get("lvs"), i.get("size"), i.get("area"), round(t), i.get("llm_calls"), i.get("tool_calls")]
            if not srows:
                w_.writerow(base + ["", "", "", "", "", "", i.get("run")])
            for k, a_, b, cb, c, cc in srows:
                w_.writerow(base + [k, a_, b, cb, c, cc, i.get("run")])
    open(a.out + ".md", "w").write("\n".join(md) + "\n")
    print(f"wrote {a.out}.pdf ({os.path.getsize(a.out + '.pdf') / 1e6:.1f} MB), {sum(1 for i in rows if i.get('png'))} design PDFs in {a.out}/, {a.out}.md, {a.out}.csv")


if __name__ == "__main__":
    main()
