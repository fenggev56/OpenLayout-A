#!/usr/bin/env python3
"""An evaluation job compared with earlier runs of the same designs: layout pictures with the post-route simulation as PDF,
and one table of both.

  python3 scripts/eval_compare_pdf.py --tsv logs/<tag>/runs.tsv --out /abs/results/debug/eval_<tag> \\
        --prev comp_strongarm=runs/comp_strongarm/20261129_175135 [--prev ...] [--new design=run] [--title "..."] [--what "what changed"]

`runs.tsv` (scripts/eval_fp_candidates_job.sh): design, kind, log, started; the run folder is read from the log. Cell runs
(run.py) and hierarchical runs (run_pll.py) are read alike. Writes
    <out>/<design>.pdf   page 1 the new layout, page 2 the earlier one; each with DRC / LVS, size, run time and the simulation
                         table (schematic, extracted C, extracted R+C)
    <out>.pdf            a summary page, then every page
    <out>.md, <out>.html the comparison: result, size, run time, time and rounds of the floorplan stage, tokens, simulation
    <out>.json           the numbers
--out must be an absolute path (KLayout writes the pictures from another folder). Needs matplotlib, PIL and klayout.
"""
import argparse, base64, glob, html, io, json, os, re, sys
import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
from matplotlib.backends.backend_pdf import PdfPages
from PIL import Image
Image.MAX_IMAGE_PIXELS = None
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import layout_debug_pdf as LD
import eval_sets_pdf as ES

ROOT = LD.ROOT
sys.path.insert(0, ROOT)
from ola import config as _C          # sets KLAYOUT_PATH / PDKPATH for the renderer when env.sh was not sourced
hms = ES.hms


def stage_times(rd):
    """Seconds per stage of a cell run from its event list (a stage lasts until the next one starts; the last until the last event)."""
    p = os.path.join(rd, "events.jsonl")
    if not os.path.exists(p):
        return {}
    marks, last = [], 0.0
    for l in open(p):
        try:
            e = json.loads(l)
        except Exception:
            continue
        if e.get("scope") and re.match(r"r\d+_c\d+$", str(e.get("scope"))):      # a floorplan candidate's event, copied in with its own clock
            continue
        last = max(last, e.get("t", 0))
        if e.get("event") == "stage" and (not marks or marks[-1][0] != e.get("stage")):
            marks.append((e.get("stage"), e.get("t", 0)))
    out = {}
    for k, (s, t) in enumerate(marks):
        out[s] = round(out.get(s, 0) + (marks[k + 1][1] if k + 1 < len(marks) else last) - t, 1)
    return out


def chain(rd):
    """A run and the runs it went on from (run_pll.py --resume), newest first."""
    out, seen = [], set()
    while rd and rd not in seen and os.path.exists(os.path.join(rd, "run_record.json")):
        seen.add(rd)
        out.append(rd)
        rf = json.load(open(os.path.join(rd, "run_record.json"))).get("resumed_from")
        rd = rf.get("run_dir") if isinstance(rf, dict) else (rf if isinstance(rf, str) else None)
    return out


def info(design, rd, kind):
    i = {"design": design, "run": os.path.relpath(rd, ROOT) if rd else None, "kind": kind, "state": "no run", "postsim": {}}
    rp = os.path.join(rd or "", "run_record.json")
    if not rd or not os.path.exists(rp):
        return i
    rec = json.load(open(rp))
    so, st, sg = rec.get("signoff") or {}, rec.get("stats") or {}, rec.get("stages") or {}
    size = so.get("size") or ((so.get("metrics") or {}).get("floorplan") or {})
    w, h = size.get("w_um", size.get("width_um")), size.get("h_um", size.get("height_um"))
    gds = os.path.join(rd, "signoff", f"{design}.gds")
    llm = rec.get("llm") or {}
    tok = (llm.get("input", 0) + llm.get("output", 0)) or st.get("tokens_total")
    i.update(model=rec.get("model"), wall_s=rec.get("wall_clock_s"), job_s=rec.get("wall_clock_s") or 0, start=rec.get("started"), end="",
             drc=f"{(so.get('drc_magic') or {}).get('count')} / {(so.get('drc_klayout') or {}).get('count')}" if so else "-",
             lvs=("match" if (so.get("lvs") or {}).get("match") else str((so.get("lvs") or {}).get("result"))[:40]) if so else "-",
             clean=bool(so.get("clean")), size=f"{w} x {h} um" if w else "-", area=size.get("area_um2") or (round(w * h, 1) if w else None),
             postsim=so.get("postsim") or {}, rc_note=(so.get("extract") or {}).get("rc_extraction") or "", gds=gds if os.path.exists(gds) else None,
             llm_calls=st.get("llm_calls") or llm.get("calls"), tool_calls=st.get("tool_calls"), tokens=tok, resumed=bool(rec.get("resumed_from")),
             budget_used_up=bool(llm.get("budget_used_up")))
    i["state"] = "clean" if i["clean"] else ("sign-off not clean" if so else "stopped before sign-off")
    ch = chain(rd)
    if len(ch) > 1:                                          # a resumed run: time and tokens of every part count
        parts = [json.load(open(os.path.join(x, "run_record.json"))) for x in ch]
        i["wall_s"] = round(sum((p.get("wall_clock_s") or (p.get("stats") or {}).get("wall_clock_s") or 0) for p in parts), 1)
        i["tokens"] = sum(((p.get("llm") or {}).get("input", 0) + (p.get("llm") or {}).get("output", 0)) or (p.get("stats") or {}).get("tokens_total") or 0 for p in parts)
        i["parts"] = [os.path.relpath(x, ROOT) for x in ch]
        i["resumed"] = False
    if kind == "cell":
        fp = sg.get("floorplan") or {}
        tm = stage_times(rd)
        i["stage_s"] = tm
        i["floorplan"] = {"passed": fp.get("passed"), "rounds": fp.get("n_rounds"), "workers": fp.get("workers_per_round", 1),
                          "seconds": tm.get("floorplan"), "sum_of_worker_seconds": fp.get("sum_of_candidate_seconds") or round(sum(x.get("worker_seconds") or 0 for x in fp.get("rounds", [])), 1),
                          "taken": [x.get("taken") for x in fp.get("rounds", [])] if fp.get("workers_per_round") else None,
                          "round_seconds": [x.get("round_seconds") for x in fp.get("rounds", [])] if fp.get("workers_per_round") else None,
                          "stopped_early": fp.get("workers_stopped_early"), "ended_by": fp.get("ended_by"), "arrangement_search": fp.get("arrangement_search")}
        i["passed"] = {s: (sg.get(s) or {}).get("passed") for s in ("floorplan", "placement", "routing")}
        # compaction between placement and routing, placement moves after the routing loop, the area round after sign-off
        cp, mv, ad = sg.get("compaction") or {}, (sg.get("routing") or {}).get("placement_moves") or {}, sg.get("area_debug") or {}
        mr = (so.get("metrics") or {}).get("routing") or {}
        fpm, fin = (so.get("metrics") or {}).get("floorplan") or {}, mr.get("final") or {}
        i["outline"] = {"components_um2": fpm.get("area_um2"), "components_utilization": fpm.get("utilization"), "routed_um2": fin.get("area_um2"),
                        "routed_utilization": fin.get("utilization"),
                        "wire_um": round(sum((v.get("total_length_um") or 0) for v in (mr.get("nets") or {}).values()), 1) if mr.get("nets") else None}
        i["compaction"] = {"budget": cp.get("budget"), "start": cp.get("start"), "end": cp.get("end"), "ended": cp.get("ended"), "seconds": tm.get("compaction"),
                           "shrunk": [x.get("component") for x in cp.get("boxes_shrunk_to_content") or []],
                           "rounds": [{k: r.get(k) for k in ("round", "kept", "nothing_changed", "area_change_pct", "reshaped", "worker_steps", "seconds", "new_hard_failures")}
                                      | {"area": [r["before"]["area_um2"], r["after"]["area_um2"]], "wire": [r["before"]["wirelength_estimate_um"], r["after"]["wirelength_estimate_um"]],
                                         "options": len(r.get("options_offered") or [])} for r in cp.get("rounds") or []]} if cp else None
        i["moves"] = {"budget": mv.get("budget"), "ended": mv.get("ended") or mv.get("error"), "long_nets": [x.get("net") for x in mv.get("long_nets") or []],
                      "rounds": [{k: r.get(k) for k in ("round", "kept", "nothing_changed", "long_nets_um", "moved", "new_hard_failures", "worker_steps", "seconds")}
                                 | {"long_nets": [x.get("net") for x in r.get("long_nets") or []], "wire": [r["before"]["wire_um"], r["after"]["wire_um"]],
                                    "outside": (r.get("wires_outside_the_components") or {}).get("growth_pct"),
                                    "area": [r["before"]["area_um2"], r["after"]["area_um2"]]} for r in mv.get("rounds") or []]} if mv else None
        i["area_round"] = {"ended": ad.get("ended"), "rounds": [{k: r.get(k) for k in ("round", "owner_stage", "causes", "result", "seconds")}
                                                                 | {"area": [(r.get("before") or {}).get("area_um2"), (r.get("after") or {}).get("area_um2")]}
                                                                 for r in ad.get("rounds") or []]} if ad else None
    else:
        bl = (sg.get("blocks") or {})
        fps, n_att, pas, rounds = [], 0, 0, 0
        for a in sorted(x for c_ in ch for x in glob.glob(os.path.join(c_, "blocks", "*", "agent_*", "run_record.json"))):
            try:
                r_ = json.load(open(a))
            except Exception:
                continue
            f_ = (r_.get("stages") or {}).get("floorplan")
            if not f_:
                continue
            n_att += 1
            pas += bool(f_.get("passed"))
            rounds += f_.get("n_rounds") or 0
            fps.append(stage_times(os.path.dirname(a)).get("floorplan") or 0)
        i["floorplan"] = {"block_runs": n_att, "passed": pas, "rounds": rounds, "seconds_sum": round(sum(fps), 1),
                          "seconds_mean": round(sum(fps) / len(fps), 1) if fps else None, "workers": (rec.get("config") or {}).get("block_cfg", {}).get("floorplan_candidates")}
        i["blocks"] = {"layouts": bl.get("n_layouts"), "by_agents": len(bl.get("by_agents") or []) if isinstance(bl.get("by_agents"), list) else bl.get("by_agents"),
                       "failed": bl.get("failed"), "wall_clock_s": bl.get("wall_clock_s"), "sum_of_block_seconds": bl.get("sum_of_block_seconds")}
        # block layouts that are not this evaluation's work: a resumed run finishes failed blocks from the attempts of any earlier run
        names = {os.path.basename(x) for x in ch}
        other = sorted(k for k, v in (bl.get("blocks") or {}).items()
                       for m_ in [re.search(r"attempt \d+ of (\d{8}_\d{6}(?:_\d+)?)", str(v.get("built_by")))] if m_ and m_.group(1) not in names)
        i["blocks"]["from_runs_outside_this_one"] = other
        i["blocks"]["finished_by_the_engine"] = sorted(k for k, v in (bl.get("blocks") or {}).items() if "finished by the engine" in str(v.get("built_by")))
        i["stage_s"] = {s: (sg.get(s) or {}).get("seconds") for s in ("architecture", "top_floorplan", "top_routing", "post_route")}
        i["stage_s"]["blocks"] = sum((json.load(open(os.path.join(x, "run_record.json"))).get("stages") or {}).get("blocks", {}).get("wall_clock_s") or 0 for x in ch) or bl.get("wall_clock_s")
        i["passed"] = {s: (sg.get(s) or {}).get("passed") for s in ("architecture", "top_floorplan", "top_routing")}
    return i


def sim_brief(i, most=6):
    """The simulation in a few words: 'metric: schematic / C (change) / R+C (change)', the largest changes first."""
    rows, tg = LD.sim_rows(i.get("postsim") or {})
    if not rows:
        ps = i.get("postsim") or {}
        return "no result" + (f" ({str(ps.get('error') or ps.get('skipped'))[:80]})" if ps.get("error") or ps.get("skipped") else "")
    worst = lambda r: max(abs(r[3] or 0), abs(r[5] or 0))
    rows = sorted([r for r in rows if not re.search(r"_(lo|hi)_Hz$|runtime", r[0])], key=worst, reverse=True)[:most]
    pc = lambda x: "" if x is None else f" ({x:+.1f} %)"
    out = [f"{k}: {LD.eng(a)} / {LD.eng(b)}{pc(cb)} / {LD.eng(c)}{pc(cc)}" for k, a, b, cb, c, cc in rows]
    lost = [f"{t[0]} {t[1]}" for t in tg if any(x is not None and not x[1] for x in t[3:]) and (t[2] is None or t[2][1])]
    return "; ".join(out) + (f". Targets lost after layout: {lost}" if lost else (". All targets kept" if tg else ""))


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--tsv", required=True)
    ap.add_argument("--out", required=True)
    ap.add_argument("--prev", action="append", default=[], help="design=run folder of the earlier result")
    ap.add_argument("--new", action="append", default=[], help="design=run folder, when it is not the one named in the log (a resumed run)")
    ap.add_argument("--base", action="append", default=[], help="design=run folder of a third, still earlier result (optional)")
    ap.add_argument("--labels", default="new,previous,before", help="names of the three sets (the new runs, --prev, --base), separated by | or ,")
    ap.add_argument("--title", default="")
    ap.add_argument("--what", default="", help="one paragraph: what is different in the new runs")
    ap.add_argument("--maxpx", type=int, default=7000)
    ap.add_argument("--maxscale", type=float, default=240)
    ap.add_argument("--dpi", type=int, default=600)
    a = ap.parse_args()
    if not os.path.isabs(a.out):
        sys.exit("--out must be an absolute path")
    prev = dict(p.split("=", 1) for p in a.prev)
    base = dict(p.split("=", 1) for p in a.base)
    L_NEW, L_OLD, L_BASE = ([x.strip() for x in a.labels.split("|" if "|" in a.labels else ",")] + ["new", "previous", "before"])[:3]
    third = {}

    def sets(d, new, old):
        """The runs of one design to show, newest first: [(label, info)]."""
        return [(L_NEW, new), (L_OLD, old)] + ([(L_BASE, third[d])] if d in third else [])
    pairs = []
    for l in open(a.tsv).read().splitlines()[1:]:
        t = l.split("\t")
        if len(t) < 3:
            continue
        d, kind, log = t[0], ("hier" if t[1] != "cell" else "cell"), os.path.join(ROOT, t[2])
        m = re.search(r"run dir (\S+)", open(log).read()) if os.path.exists(log) else None
        newd = dict(p.split("=", 1) for p in a.new).get(d)
        new = info(d, (newd if os.path.isabs(newd) else os.path.join(ROOT, newd)) if newd else (m.group(1) if m else None), kind)
        new["log_started"] = t[3] if len(t) > 3 else ""
        old = info(d, os.path.join(ROOT, prev[d]) if d in prev and not os.path.isabs(prev[d]) else prev.get(d), kind)
        pairs.append((d, new, old))
        if d in base:
            third[d] = info(d, base[d] if os.path.isabs(base[d]) else os.path.join(ROOT, base[d]), kind)
    os.makedirs(os.path.join(a.out, "png"), exist_ok=True)
    for d, new, old in pairs:
        for tag, i in zip(("new", "previous", "before"), [x[1] for x in sets(d, new, old)]):
            if not i.get("gds"):
                continue
            i["png"] = os.path.join(a.out, "png", f"{d}_{tag}.png")
            stamp, src = i["png"] + ".src", f"{i['gds']} {os.path.getmtime(i['gds'])} {a.maxpx} {a.maxscale}"
            if not (os.path.exists(i["png"]) and os.path.exists(stamp) and open(stamp).read() == src):
                try:
                    LD.render(i["gds"], i["png"], a.maxpx, a.maxscale)
                    open(stamp, "w").write(src)
                except Exception as e:
                    print("render failed:", d, tag, str(e)[:200])
                    i.pop("png")
            if i.get("png") and os.path.exists(i["png"] + ".size"):
                w, h = map(float, open(i["png"] + ".size").read().split())
                i["size"], i["area"] = f"{w:g} x {h:g} um", round(w * h, 1)
    title = a.title or f"Evaluation {os.path.basename(a.out)}"
    fpt = lambda i: "-" if not i.get("floorplan") else (
        f"{hms(i['floorplan']['seconds'] or 0)}, {i['floorplan']['rounds']} round(s) x {i['floorplan']['workers']} worker(s), {'passed' if i['floorplan']['passed'] else 'NOT passed'}"
        + (f", {i['floorplan']['stopped_early']} worker(s) stopped early" if i['floorplan'].get('stopped_early') else "")
        + (f", ended: {i['floorplan']['ended_by'].replace('_', ' ')}" if i['floorplan'].get('ended_by') not in (None, 'passed') else "")
        if i["kind"] == "cell" else
        f"{i['floorplan']['block_runs']} block runs: {hms(i['floorplan']['seconds_sum'])} summed, mean {i['floorplan']['seconds_mean']} s, {i['floorplan']['passed']} passed, {i['floorplan']['rounds']} rounds"
        + (f"; {len(i['blocks']['from_runs_outside_this_one'])} of {i['blocks']['layouts']} block layouts taken from EARLIER runs ({', '.join(i['blocks']['from_runs_outside_this_one'])})"
           if (i.get("blocks") or {}).get("from_runs_outside_this_one") else ""))
    tk = lambda i: "-" if not i.get("tokens") else f"{i['tokens'] / 1e6:.1f} M"
    tm = lambda i: "-" if not i.get("wall_s") else hms(i["wall_s"]) + (f" ({len(i['parts'])} parts: resumed)" if i.get("parts") else "")
    # ---- PDFs
    with PdfPages(a.out + ".pdf") as allpp:
        nset = 3 if third else 2
        fig = plt.figure(figsize=(11, max(4.5, 2.2 + (0.12 + 0.2 * nset) * len(pairs))))
        fh = fig.get_figheight()
        fig.text(0.03, 1 - 0.4 / fh, title, fontsize=13, weight="bold", va="top")
        if a.what:
            import textwrap
            for k, line in enumerate(textwrap.wrap(a.what, 170)[:5]):
                fig.text(0.03, 1 - (0.75 + 0.17 * k) / fh, line, fontsize=6.5, va="top")
        fig.text(0.03, 1 - 1.7 / fh, f"{'design':<20}{'':<28}{'result':<22}{'DRC':<9}{'LVS':<8}{'size':<24}{'area um2':>10}{'run time':>10}{'tokens':>9}", fontsize=6.3, family="monospace", va="top", weight="bold")
        for k, (d, new, old) in enumerate(pairs):
            for j, (tag, i) in enumerate(sets(d, new, old)):
                fig.text(0.03, 1 - (1.95 + (0.12 + 0.2 * nset) * k + 0.2 * j) / fh,
                         f"{d if j == 0 else '':<20}{tag[:27]:<28}{i['state']:<22}{i.get('drc', '-'):<9}{str(i.get('lvs', '-'))[:7]:<8}{str(i.get('size', '-')):<24}{str(i.get('area') or '-'):>10}"
                         f"{(hms(i['wall_s']) if i.get('wall_s') else '-'):>10}{tk(i):>9}", fontsize=6.3, family="monospace", va="top")
        allpp.savefig(fig)
        plt.close(fig)
        for d, new, old in pairs:
            if not (new.get("png") or old.get("png")):
                continue
            with PdfPages(os.path.join(a.out, d + ".pdf")) as one:
                for tag, i in [(t.upper(), x) for t, x in sets(d, new, old)]:
                    if i.get("png"):
                        ES.page([one, allpp], {**i, "design": f"{d}  [{tag}]"}, i["png"], a.dpi, title)
    # ---- table
    md = [f"# {title}", ""]
    if a.what:
        md += [a.what, ""]
    md += ["Run time = wall clock of the run (model calls, tools, sign-off, extraction, simulation). Simulation: schematic / extracted C (change) / "
           "extracted R+C (change), the metrics that changed most.", "",
           "| Design | Run | Result | Magic / KLayout DRC | LVS | Size | Area um2 | Run time | Floorplan stage | Stages passed | Tokens | Post-route simulation |",
           "|---|---|---|---|---|---|---|---|---|---|---|---|"]
    for d, new, old in pairs:
        for j, (tag, i) in enumerate(sets(d, new, old)):
            ps = ", ".join(f"{k} {'yes' if v else 'NO' if v is not None else '-'}" for k, v in (i.get("passed") or {}).items())
            md.append(f"| {d if j == 0 else ''} | {tag}: `{i.get('run')}` | {i['state']} | {i.get('drc', '-')} | {i.get('lvs', '-')} | {i.get('size', '-')} | {i.get('area') or '-'} | "
                      f"{tm(i)} | {fpt(i)} | {ps} | {tk(i)} | {sim_brief(i)} |")
    f0 = lambda c: "-" if c is None else f"{c:.0f}"
    if any(n["kind"] == "cell" for _, n, _ in pairs):
        md += ["", "## Time per stage, cells (seconds)", "", "Routing includes the round for placement moves, sign-off, extraction and the post-route simulation.", "",
               "| Design | Run | analysis | floorplan | placement | compaction | routing, sign-off, simulation |", "|---|---|---|---|---|---|---|"]
        for d, new, old in pairs:
            for j, (tag, i) in enumerate(sets(d, new, old)):
                if i["kind"] == "cell":
                    s_ = i.get("stage_s") or {}
                    md.append(f"| {d if j == 0 else ''} | {tag} | {f0(s_.get('analysis'))} | {f0(s_.get('floorplan'))} | {f0(s_.get('placement'))} | {f0(s_.get('compaction'))} | "
                              f"{f0((s_.get('routing') or 0) + (s_.get('verification') or 0) if s_.get('routing') is not None else None)} |")
        if any((i.get("compaction") or i.get("moves") or i.get("area_round")) for d, new, old in pairs for _, i in sets(d, new, old)):
            pc = lambda v: "-" if v is None else f"{round(100 * v)} %"
            def cpt(i):
                c = i.get("compaction")
                if not c:
                    return "off (or a run before the step existed)"
                if not c["rounds"]:
                    return f"no round: {c.get('ended') or '-'}"
                return "; ".join(f"round {r['round']}: {r['area'][0]} -> {r['area'][1]} um2 ({r['area_change_pct']} %), estimated wire {r['wire'][0]} -> {r['wire'][1]} um, "
                                 + ("kept" if r["kept"] else ("nothing changed" if r.get("nothing_changed") else "put back"))
                                 + (f", reshaped {r['reshaped']}" if r.get("reshaped") else "") + f", {r['worker_steps']} calls, {r['seconds']} s" for r in c["rounds"]) \
                    + f". Ended: {c.get('ended')}"
            def mvt(i):
                m_ = i.get("moves")
                if not m_ or not m_.get("budget"):
                    return "off (or a run before the step existed)"
                if not m_["rounds"]:
                    return f"no round: {m_.get('ended') or '-'}"
                return "; ".join(f"round {r['round']}: " + (f"wires outside the components +{r['outside']} % outline, " if r.get("outside") else "")
                                 + f"long nets {r['long_nets']} {r['long_nets_um'][0]} -> {r['long_nets_um'][1]} um, all wire {r['wire'][0]} -> {r['wire'][1]} um, "
                                 f"routed outline {r['area'][0]} -> {r['area'][1]} um2, " + ("kept" if r["kept"] else ("nothing moved" if r.get("nothing_changed") else "put back"))
                                 + (f", moved {r['moved']}" if r.get("moved") else "") + f", {r['worker_steps']} calls, {r['seconds']} s" for r in m_["rounds"])
            def art(i):
                a_ = i.get("area_round")
                if not a_:
                    return "-"
                if not a_["rounds"]:
                    return f"no round: {a_.get('ended') or '-'}"
                return "; ".join(f"round {r['round']} ({r['owner_stage']}: {', '.join(r.get('causes') or [])}): {r['area'][0]} -> {r['area'][1]} um2, {r.get('result')}, {r.get('seconds')} s" for r in a_["rounds"])
            md += ["", "## Area and wire: compaction, placement moves, area round", "",
                   "Outline of the components = bounding box of the component boxes at sign-off; routed outline = with every wire. Occupied = share of the outline "
                   "covered by components. Wire = all routed wire of the cell.", "",
                   "| Design | Run | Outline of the components (occupied) | Routed outline (occupied) | Wire um | Compaction after placement | Optimisation round after routing | Area round after sign-off |",
                   "|---|---|---|---|---|---|---|---|"]
            for d, new, old in pairs:
                for j, (tag, i) in enumerate(sets(d, new, old)):
                    if i["kind"] == "cell":
                        o_ = i.get("outline") or {}
                        md.append(f"| {d if j == 0 else ''} | {tag} | {o_.get('components_um2') or '-'} um2 ({pc(o_.get('components_utilization'))}) | "
                                  f"{o_.get('routed_um2') or '-'} um2 ({pc(o_.get('routed_utilization'))}) | {o_.get('wire_um') or '-'} | {cpt(i)} | {mvt(i)} | {art(i)} |")
    if any(n["kind"] != "cell" for _, n, _ in pairs):
        md += ["", "## Time per stage, hierarchical designs (seconds)", "", "Blocks: wall clock of the block stage (several blocks at a time), summed over the parts of a resumed run.", "",
               "| Design | Run | architecture | blocks | top floorplan | top routing | post-route extraction and simulation |", "|---|---|---|---|---|---|---|"]
        for d, new, old in pairs:
            for j, (tag, i) in enumerate(sets(d, new, old)):
                if i["kind"] != "cell":
                    s_ = i.get("stage_s") or {}
                    md.append(f"| {d if j == 0 else ''} | {tag} | " + " | ".join(f0(s_.get(k)) for k in ("architecture", "blocks", "top_floorplan", "top_routing", "post_route")) + " |")
    open(a.out + ".md", "w").write("\n".join(md) + "\n")
    json.dump([{"design": d, "labels": [t for t, _ in sets(d, new, old)], "new": {k: v for k, v in new.items() if k != "postsim"} | {"sim": LD.sim_rows(new.get("postsim") or {})[0]},
                "previous": {k: v for k, v in old.items() if k != "postsim"} | {"sim": LD.sim_rows(old.get("postsim") or {})[0]}}
               | ({"before": {k: v for k, v in third[d].items() if k != "postsim"} | {"sim": LD.sim_rows(third[d].get("postsim") or {})[0]}} if d in third else {})
               for d, new, old in pairs],
              open(a.out + ".json", "w"), indent=1, default=str)
    # ---- HTML (pictures embedded, small)
    def thumb(p):
        im = Image.open(p).convert("RGB")
        im.thumbnail((900, 900))
        b = io.BytesIO()
        im.save(b, "JPEG", quality=80)
        return "data:image/jpeg;base64," + base64.b64encode(b.getvalue()).decode()
    E = html.escape
    H = ["<!doctype html><meta charset='utf-8'><title>" + E(title) + "</title><style>body{font:14px/1.45 system-ui,sans-serif;margin:24px;max-width:1500px;color:#1b1b1b;background:#fff}"
         "table{border-collapse:collapse;margin:10px 0}td,th{border:1px solid #c8c8c8;padding:4px 8px;vertical-align:top;font-size:13px}th{background:#eee}"
         "pre{font-size:11.5px;background:#f6f6f6;padding:8px;overflow-x:auto}img{max-width:100%;border:1px solid #ccc}.two{display:grid;grid-template-columns:1fr 1fr;gap:16px}"
         "h2{margin-top:34px;border-top:2px solid #444;padding-top:10px}.bad{color:#b00020;font-weight:600}.ok{color:#1b6e2d;font-weight:600}</style>",
         f"<h1>{E(title)}</h1>", f"<p>{E(a.what)}</p>" if a.what else "",
         "<table><tr><th>Design</th><th>Run</th><th>Result</th><th>DRC Magic / KLayout</th><th>LVS</th><th>Size</th><th>Area um2</th><th>Run time</th><th>Floorplan stage</th><th>Tokens</th></tr>"]
    for d, new, old in pairs:
        for j, (tag, i) in enumerate(sets(d, new, old)):
            H.append(f"<tr><td>{E(d) if j == 0 else ''}</td><td>{E(tag)}<br><code>{E(str(i.get('run')))}</code></td><td class='{'ok' if i['state'] == 'clean' else 'bad'}'>{E(i['state'])}</td>"
                     f"<td>{E(str(i.get('drc', '-')))}</td><td>{E(str(i.get('lvs', '-')))}</td><td>{E(str(i.get('size', '-')))}</td><td>{i.get('area') or '-'}</td><td>{E(tm(i))}</td>"
                     f"<td>{E(fpt(i))}</td><td>{tk(i)}</td></tr>")
    H.append("</table>")
    for d, new, old in pairs:
        H.append(f"<h2>{E(d)}</h2><div class='two'" + (" style='grid-template-columns:1fr 1fr 1fr'" if d in third else "") + ">")
        for tag, i in sets(d, new, old):
            H.append(f"<div><h3>{E(tag)}: {E(i['state'])}, {E(str(i.get('size', '-')))}, {E(tm(i))}</h3><p><code>{E(str(i.get('run')))}</code> &middot; {E(str(i.get('model')))} &middot; floorplan stage: {E(fpt(i))}</p>")
            if i.get("png"):
                H.append(f"<img src='{thumb(i['png'])}' alt='layout of {E(d)} ({tag.lower()})'>")
            H.append("<pre>" + E("\n".join(LD.sim_lines(i))) + "</pre></div>")
        H.append("</div>")
    open(a.out + ".html", "w").write("\n".join(H))
    print(f"wrote {a.out}.pdf ({os.path.getsize(a.out + '.pdf') / 1e6:.1f} MB), {a.out}/<design>.pdf, {a.out}.md, {a.out}.html, {a.out}.json")


if __name__ == "__main__":
    main()
