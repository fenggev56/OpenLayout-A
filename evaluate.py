#!/usr/bin/env python3
"""Evaluate finished runs against the reference layouts (spec section 8).

  python evaluate.py [run_dir ...]        default: the latest run of every design under runs/
  -> results/evaluation.json, results/EVALUATION.md

This is the ONLY program that opens the reference layouts in Test_data, and it runs after the agents are done.
To compare like with like, the reference layout is re-checked with the tools on THIS machine and measured by the
same code as our layout:
  DRC         Magic 8.3.681 on the reference .mag, KLayout 0.30.11 on the reference GDS
  parasitics  the reference .mag re-extracted with this Magic and the same commands as engine.extract()
  matching    centroid offset / bowl from the reference placement.json through metrics.matching_from_fingers()
The benchmark's own simulated gradient numbers (ngspice) are quoted next to these where they exist.
"""
import glob, json, os, re, shutil, subprocess, sys, tempfile
import xml.etree.ElementTree as ET

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
from ola import config as C
from ola import metrics as M
from ola import postsim
from ola.engine import net_caps
from ola.flow import maglib


def _by_model(run):
    """True when $OLA_EVAL_MODEL is unset or names the model of this run (so two models run side by side are not mixed up)."""
    want = os.environ.get("OLA_EVAL_MODEL")
    if not want:
        return True
    try:
        return json.load(open(os.path.join(run, "run_record.json"))).get("model") == want
    except Exception:
        return False


def latest_runs():
    out = []
    for d in sorted(glob.glob(os.path.join(C.RUNS_DIR, "*"))):
        runs = sorted(r for r in glob.glob(os.path.join(d, "*")) if os.path.exists(os.path.join(r, "signoff", "signoff.json")) and _by_model(r))
        if runs:
            out.append(runs[-1])
    return out


def reference(design):
    """Measure the reference layout with this machine's tools."""
    ref = os.path.join(C.TEST_DATA, design["level"], design["category"], design["name"])
    name = design["name"]
    out = {"dir": ref}
    b = json.load(open(os.path.join(ref, "build.json")))
    out["reported"] = {"size_um": b["size_um"], "area_um2": b["area_um2"], "drc_magic": b["drc_magic"], "lvs_netgen": b["lvs_netgen"]}
    xc = os.path.join(ref, "xcheck.json")
    if os.path.exists(xc):
        x = json.load(open(xc))
        out["reported"]["drc_klayout"] = x.get("drc_errors")
    out["width_um"], out["height_um"] = b["size_um"]
    out["area_um2"] = round(b["size_um"][0] * b["size_um"][1], 2)
    out["aspect_ratio"] = round(b["size_um"][0] / b["size_um"][1], 3)
    W = tempfile.mkdtemp(prefix="ola_ref_")
    for f in glob.glob(os.path.join(ref, "layout", "*.mag")):
        shutil.copy(f, W)
    if os.path.exists(os.path.join(W, "resgen.mag")):
        os.remove(os.path.join(W, "resgen.mag"))
    _, log = maglib.run_magic(f"load {name}\nselect top cell\ndrc on\ndrc style drc(full)\ndrc check\ndrc catchup\n"
                              'puts "DRCCOUNT [drc list count total]"', W, "drc")
    m = re.search(r"DRCCOUNT (\d+)", log)
    out["drc_magic"] = int(m.group(1)) if m else None
    _, log = maglib.run_magic(f"load {name}\nflatten {name}_flat\nload {name}_flat\ncellname rename {name}_flat {name}x\nextract all\n"
                              f"ext2spice cthresh 0\next2spice -o {name}_pex.spice\nputs EXTRACTED", W, "extract")
    pex = os.path.join(W, f"{name}_pex.spice")
    if os.path.exists(pex):
        Cn, _ = net_caps(pex)
        rows = []
        for a, bn in design["notes"]["matched_net_pairs"]:
            ca, cb = Cn.get(a, 0.0), Cn.get(bn, 0.0)
            rows.append({"nets": [a, bn], "C_fF": [round(ca, 3), round(cb, 3)], "diff_pct": round(abs(ca - cb) / max(1e-9, (ca + cb) / 2) * 100, 2)})
        out["matched_nets"] = rows
        out["net_C_fF"] = {n: round(v, 3) for n, v in sorted(Cn.items()) if n in design["nets"]}
    gds = os.path.join(ref, name + ".gds")
    rep = os.path.join(W, "kl.lyrdb")
    subprocess.run(["klayout", "-b", "-r", C.KL_DRC_DECK, "-rd", f"input={gds}", "-rd", f"top_cell={name}", "-rd", f"report={rep}",
                    "-rd", "feol=true", "-rd", "beol=true", "-rd", "offgrid=true", "-rd", "floating_met=false", "-rd", "seal=false",
                    "-rd", "thr=8"], cwd=W, capture_output=True, text=True, stdin=subprocess.DEVNULL)
    out["drc_klayout"] = len(list(ET.parse(rep).getroot().iter("item"))) if os.path.exists(rep) else None
    P = json.load(open(os.path.join(ref, "placement.json")))
    from ola.design import build_units
    units = build_units(design["devices"])
    tok = {m_: t for t, u in units.items() for m_ in u["members"]}
    by_emitter = {u["emitter"]: t for t, u in units.items() if u["type"] == "pnp"}

    def logical(f):
        """Reference unit name -> our token (resistor unit -> its chain, PNP cell -> the device with that emitter)."""
        d = f["dev"]
        if f.get("net") in by_emitter and not f["dummy"]:
            return by_emitter[f["net"]]
        for cand in (d, "X" + d):
            if cand in units:
                return cand
            if cand in tok:
                return tok[cand]
        return d
    fingers = [{**f, "dev": logical(f)} for f in P["fingers"]]
    pairs = [m_["devices"] for m_ in design["notes"]["matching"]]
    if any("group" in f for f in fingers):                      # medium-hard: one array per group
        res = []
        for g in sorted({f["group"] for f in fingers}):
            res += M.matching_from_fingers([f for f in fingers if f["group"] == g], pairs)
        out["matching"] = res
    else:
        out["matching"] = M.matching_from_fingers(fingers, pairs)
    mj = os.path.join(ref, "metrics.json")
    if os.path.exists(mj):
        out["simulated_gradient"] = json.load(open(mj)).get("gradient")
    shutil.rmtree(W, ignore_errors=True)
    return out


def ours(run_dir):
    R = json.load(open(os.path.join(run_dir, "run_record.json")))
    so = R.get("signoff", {})
    st = R.get("stages", {})
    fin = so.get("metrics", {}).get("routing", {}).get("final", {})
    stats = R.get("stats", {})
    comps = so.get("metrics", {}).get("components", {})
    rounds = {"floorplan": st.get("floorplan", {}).get("n_rounds"),
              "placement": {c: v.get("n_rounds") for c, v in st.get("placement", {}).get("components", {}).items()},
              "routing": st.get("routing", {}).get("n_rounds")}
    agree = [x.get("reviewer_agrees_with_gate") for s in ("floorplan", "routing") for x in st.get(s, {}).get("rounds", [])]
    agree += [x.get("reviewer_agrees_with_gate") for v in st.get("placement", {}).get("components", {}).values() for x in v.get("rounds", [])]
    agree = [a for a in agree if a is not None]
    # a run resumed from another run's approved floorplan: add what analysis + floorplan cost there
    extra = {"seconds": 0.0, "llm": 0, "tools": 0, "tokens": 0}
    rf = R.get("resumed_from")
    if rf and os.path.exists(os.path.join(HERE, rf["run_dir"], "events.jsonl")):
        ev = [json.loads(l) for l in open(os.path.join(HERE, rf["run_dir"], "events.jsonl"))]
        t_end = next((e["t"] for e in ev if e["event"] == "stage" and e["stage"] == "placement"), None)
        if t_end:
            fp = [e for e in ev if e["t"] <= t_end]
            extra = {"seconds": t_end, "llm": sum(e["event"] == "llm" for e in fp), "tools": sum(e["event"] == "tool" for e in fp),
                     "tokens": sum(e.get("prompt_tokens", 0) + e.get("completion_tokens", 0) for e in fp if e["event"] == "llm")}
    stats = {**stats, "tool_calls": (stats.get("tool_calls") or 0) + extra["tools"], "llm_calls": (stats.get("llm_calls") or 0) + extra["llm"],
             "tokens_total": (stats.get("tokens_total") or 0) + extra["tokens"]}
    R = {**R, "wall_clock_s": round((R.get("wall_clock_s") or 0) + extra["seconds"], 1)}
    fp_rounds = st.get("floorplan", {}).get("rounds") or []
    return {"run_dir": run_dir, "resumed_from": rf and rf["run_dir"],
            "drc_magic": so.get("drc_magic", {}).get("count"), "drc_klayout": so.get("drc_klayout", {}).get("count"),
            "lvs": so.get("lvs", {}).get("result"), "clean": so.get("clean"),
            "width_um": fin.get("width_um"), "height_um": fin.get("height_um"), "area_um2": fin.get("area_um2"),
            "aspect_ratio": fin.get("aspect_ratio"), "utilization": fin.get("utilization"),
            "matching": [p for m in comps.values() for p in m.get("matched_pairs", [])],
            "matched_nets": so.get("extract", {}).get("matched_nets"), "net_C_fF": so.get("extract", {}).get("net_C_fF"),
            "components": {n: {"rows": m["rows_bottom_to_top"], "rings": m["rings_inner_to_outer"], "size_um": m["size_um"]} for n, m in comps.items()},
            "stage_passed": {"floorplan": st.get("floorplan", {}).get("passed"), "placement": st.get("placement", {}).get("passed"),
                             "routing": st.get("routing", {}).get("passed")},
            "review_rounds": rounds, "review_rounds_total": (rounds["floorplan"] or 0) + sum(v or 0 for v in rounds["placement"].values()) + (rounds["routing"] or 0),
            "reviewer_first_verdict_agrees_with_gate": f"{sum(agree)}/{len(agree)}" if agree else None,
            # floorplan rules are judged when the floorplan is approved (after routing the boxes are shifted and columns added)
            "rules_failing_at_signoff": {**{s: sorted({r["id"] for r in res if r["status"] == "FAIL"})
                                            for s, res in so.get("rules", {}).items() if isinstance(res, list)},
                                         **({"floorplan": fp_rounds[-1]["gate"]["hard_failures"]} if fp_rounds else {})},
            "rules_warning_at_signoff": {s: sorted({r["id"] for r in res if r["status"] == "WARN"})
                                         for s, res in so.get("rules", {}).items() if isinstance(res, list)},
            "fallbacks": R.get("fallbacks", []), "tool_calls": stats.get("tool_calls"), "llm_calls": stats.get("llm_calls"),
            "tokens": stats.get("tokens_total"), "tokens_by_role": stats.get("tokens"), "wall_clock_s": R.get("wall_clock_s")}


def scripted(name):
    """The fixed, non-LLM policy of tests/scripted_flow.py through the same tools: what the tool layer gives without any agent."""
    sys.path.insert(0, os.path.join(HERE, "tests"))
    import scripted_flow
    rd = os.path.join(HERE, "results", "scripted_baseline", name)
    shutil.rmtree(rd, ignore_errors=True)
    os.makedirs(rd)
    try:
        s, tb = scripted_flow.run(name, rd, verbose=False)
    except Exception as e:
        return {"error": repr(e)}
    tb.eng.normalise_origin()
    m = M.routing(tb.eng)
    ex = tb.eng.extract(rc=False)
    fin = m["final"]
    return {"drc_magic": s["magic_drc"], "drc_klayout": s["klayout_drc"], "lvs": s["lvs"], "width_um": fin["width_um"], "height_um": fin["height_um"],
            "area_um2": fin["area_um2"], "aspect_ratio": fin["aspect_ratio"],
            "matching": [p for n in tb.s["components"] for p in M.component(tb.eng, n)["matched_pairs"]],
            "matched_nets": ex["matched_nets"], "hard_failures": {k: s[k]["hard_failures"] for k in ("floorplan", "placement", "routing")},
            "components": {n: [" ".join(r) for r in c["rows"]] for n, c in tb.s["components"].items()}}


def simulate(run_dir, redo=False):
    """Post-layout simulation of one run (cached in <run>/signoff/postsim.json)."""
    p = os.path.join(run_dir, "signoff", "postsim.json")
    if os.path.exists(p) and not redo:
        return json.load(open(p))
    try:
        return postsim.run_for(run_dir)
    except Exception as e:
        return {"views": {"error": f"{type(e).__name__}: {e}"}}


def fmt_num(v):
    if v is None:
        return "-"
    if isinstance(v, str):
        return v
    a = abs(v)
    return f"{v:.4g}" if (a >= 1e-3 and a < 1e5) or a == 0 else f"{v:.3e}"


def fmt_match(ms):
    return "; ".join(f"{'/'.join(m['pair'])}: dx {m['centroid_dx_um']}, dy {m['centroid_dy_um']}, bowl {m['bowl_uV_per_mV_mm']}" for m in ms) or "-"


def fmt_c(rows):
    return "; ".join(f"{'/'.join(r['nets'])}: {r['diff_pct']} % ({r['C_fF'][0]} / {r['C_fF'][1]} fF)" for r in rows or []) or "-"


def main():
    global PREV
    pj = os.path.join(HERE, "results", "evaluation.json")
    PREV = json.load(open(pj)) if os.path.exists(pj) else {}
    args = [a for a in sys.argv[1:] if not a.startswith("--")]
    runs = args or latest_runs()
    # the hierarchical PLLs have their own summary (scripts/pll_summary.py) and no flat reference build
    runs = [r for r in runs if not os.path.basename(os.path.dirname(os.path.abspath(r))).startswith(("pll_", "_"))]
    models = sorted({json.load(open(os.path.join(r, "run_record.json"))).get("model") or "?" for r in runs})
    out = {}
    for rd in runs:
        rec = json.load(open(os.path.join(rd, "run_record.json")))
        design = json.load(open(os.path.join(C.DESIGNS_DIR, rec["design"], "design.json")))
        o, r = ours(rd), reference(design)
        if o["area_um2"] and r["area_um2"]:
            o["area_vs_reference"] = round(o["area_um2"] / r["area_um2"], 3)
        out[rec["design"]] = {"level": design["level"], "ours": o, "reference": r}
        if "--no-baseline" not in sys.argv:
            prev = PREV.get(rec["design"], {}).get("scripted_baseline")
            out[rec["design"]]["scripted_baseline"] = prev if (prev and "error" not in prev and "--rebaseline" not in sys.argv) \
                else scripted(rec["design"])
    if "--no-sim" not in sys.argv and postsim.available():
        from concurrent.futures import ThreadPoolExecutor
        with ThreadPoolExecutor(8) as ex:
            sims = list(ex.map(lambda rd: simulate(rd, "--resim" in sys.argv), runs))
        for rd, sm in zip(runs, sims):
            name = json.load(open(os.path.join(rd, "run_record.json")))["design"]
            out[name]["postsim"] = sm
    os.makedirs(os.path.join(HERE, "results"), exist_ok=True)
    json.dump(out, open(os.path.join(HERE, "results", "evaluation.json"), "w"), indent=1)
    L = ["# OpenLayout-A evaluation", "",
         f"Backbone: {', '.join(models)}. Reference = the benchmark's own layout, re-measured on this machine (Magic 8.3.681, KLayout 0.30.11, netgen 1.5.323).",
         "", "## Sign-off and size", "",
         "| Design | Level | Magic DRC | KLayout DRC | netgen LVS | Size (um) | Area (um2) | Aspect | Ref. size (um) | Ref. area | Ref. aspect | Area / ref. | Ref. DRC (Magic / KLayout) |",
         "|---|---|---|---|---|---|---|---|---|---|---|---|---|"]
    for n, e in out.items():
        o, r = e["ours"], e["reference"]
        L.append(f"| {n} | {e['level']} | {o['drc_magic']} | {o['drc_klayout']} | {o['lvs']} | {o['width_um']} x {o['height_um']} | {o['area_um2']} | "
                 f"{o['aspect_ratio']} | {r['width_um']} x {r['height_um']} | {r['area_um2']} | {r['aspect_ratio']} | {o.get('area_vs_reference')} | "
                 f"{r['drc_magic']} / {r['drc_klayout']} |")
    L += ["", "## Matching and parasitics", "",
          "Centroid offsets in um: 1 um = 1 uV of Vth mismatch per 1 mV/mm linear gradient. Bowl = quadratic-gradient mismatch, same unit.",
          "Matched-net C = extracted wiring capacitance of the two nets of a matched pair (Magic, C only), and their difference.", "",
          "| Design | Matching (ours) | Matching (reference) | Matched-net C difference (ours) | Matched-net C difference (reference) |", "|---|---|---|---|---|"]
    for n, e in out.items():
        o, r = e["ours"], e["reference"]
        L.append(f"| {n} | {fmt_match(o['matching'])} | {fmt_match(r['matching'])} | {fmt_c(o['matched_nets'])} | {fmt_c(r.get('matched_nets'))} |")
    L += ["", "Reference gradient sensitivity as simulated by the benchmark (its own ngspice run):", ""]
    for n, e in out.items():
        g = e["reference"].get("simulated_gradient")
        L.append(f"- {n}: {json.dumps({k: v for k, v in g.items() if k != 'unit'}) if g else 'not available for this block'}")
    if any("postsim" in e for e in out.values()):
        L += ["", "## Post-layout simulation (ngspice, the benchmark's testbenches)", "",
              "Columns: schematic; our layout with extracted C; our layout with extracted R+C; the reference layout with C and with R+C. "
              "All five are simulated here with the same ngspice (" + os.path.basename(os.path.dirname(os.path.dirname(postsim.NGSPICE)))
              + ", tt, 27 C, 1.8 V).", ""]
        for n, e in out.items():
            sm = e.get("postsim", {})
            v = sm.get("views", {})
            if "error" in v or not v:
                L += [f"**{n}**: not simulated ({v.get('error', 'no result')})", ""]
                continue
            cols = [c for c in ("sch", "pex", "rc", "ref_pex", "ref_rc")]
            head = {"sch": "schematic", "pex": "ours C", "rc": "ours R+C", "ref_pex": "reference C", "ref_rc": "reference R+C"}
            keys = [k for k in next((x for x in v.values() if "error" not in x), {}) if not re.match(r"^(v|i)\d+$", k)]
            L += [f"**{n}**", "", "| Metric | " + " | ".join(head[c] for c in cols) + " |", "|---|" + "---|" * len(cols)]
            for k in keys[:14]:
                L.append(f"| {k} | " + " | ".join(fmt_num(v.get(c, {}).get(k)) if "error" not in v.get(c, {"error": 1}) else
                                                 ("not available" if c not in v else "failed") for c in cols) + " |")
            errs = {c: v[c]["error"] for c in v if "error" in v[c]}
            if errs:
                L.append("")
                L.append(f"Failed views: {errs}")
            tg = sm.get("targets", {})
            if any(tg.values()):
                L += ["", "Requirement targets met: " + "; ".join(
                    f"{head[c]} {sum(t['pass'] for t in tg[c])}/{len(tg[c])}" + (" (fails: " + ", ".join(t["metric"] for t in tg[c] if not t["pass"]) + ")"
                                                                               if not all(t["pass"] for t in tg[c]) else "")
                    for c in cols if tg.get(c))]
            g = sm.get("gradient")
            if g and "error" not in g:
                rg = e["reference"].get("simulated_gradient") or {}
                L += ["", f"Simulated gradient sensitivity of our placement ({g.get('unit', '').split(' (')[0]}): "
                      + "; ".join(f"{ax} {json.dumps(g[ax])}" for ax in ("x", "y", "bowl") if ax in g)
                      + ". Reference layout (benchmark's own run): " + ("; ".join(f"{ax} {json.dumps(rg[ax])}" for ax in ("x", "y", "bowl") if ax in rg) or "-") + "."]
            L.append("")
    if any("scripted_baseline" in e for e in out.values()):
        L += ["", "## Baseline: the same tools driven by a fixed script (no LLM)", "",
              "`tests/scripted_flow.py`: one component per device type and W/L, common-centroid rows, a vertical stack, one met3 column per net "
              "in the right channel. It shows what the tool layer gives by itself, so the agents' own contribution can be seen.", "",
              "| Design | Magic DRC | KLayout DRC | LVS | Size (um) | Area (um2) | Aspect | Hard rules failing | Matched-net C difference |", "|---|---|---|---|---|---|---|---|---|"]
        for n, e in out.items():
            b = e.get("scripted_baseline", {})
            if "error" in b or not b:
                L.append(f"| {n} | error: {b.get('error')} | | | | | | | |")
                continue
            L.append(f"| {n} | {b['drc_magic']} | {b['drc_klayout']} | {b['lvs']} | {b['width_um']} x {b['height_um']} | {b['area_um2']} | {b['aspect_ratio']} | "
                     f"{sorted(x for v in b['hard_failures'].values() for x in v)} | {fmt_c(b['matched_nets'])} |")
    L += ["", "## Agent effort", "",
          "| Design | Stages passed review (FP / PL / RT) | Review rounds (FP / PL per component / RT) | Reviewer's first verdict agrees with the rule gate | Tool calls | LLM calls | Tokens | Wall-clock (s) | Fallbacks |",
          "|---|---|---|---|---|---|---|---|---|"]
    for n, e in out.items():
        o = e["ours"]
        sp, rr = o["stage_passed"], o["review_rounds"]
        L.append(f"| {n} | {sp['floorplan']} / {sp['placement']} / {sp['routing']} | {rr['floorplan']} / {rr['placement']} / {rr['routing']} | "
                 f"{o['reviewer_first_verdict_agrees_with_gate']} | {o['tool_calls']} | {o['llm_calls']} | {o['tokens']} | {o['wall_clock_s']} | {len(o['fallbacks'])} |")
    for n, e in out.items():
        if e["ours"].get("resumed_from"):
            L += ["", f"`{n}`: placement and routing were run on the floorplan approved in `{e['ours']['resumed_from']}` (see `runs/_superseded/README.md`); "
                  "the tool calls, LLM calls, tokens and time above include that run's analysis and floorplan stages."]
    L += ["", "## Rules still failing or warning at sign-off", ""]
    for n, e in out.items():
        o = e["ours"]
        L.append(f"- **{n}**: FAIL {o['rules_failing_at_signoff']}; WARN {o['rules_warning_at_signoff']}")
    L += ["", "## Chosen arrangements", ""]
    for n, e in out.items():
        for c, v in e["ours"]["components"].items():
            L.append(f"- {n} / {c}: rows (bottom to top) {v['rows']}, rings {v['rings']}, {v['size_um'][0]} x {v['size_um'][1]} um")
    L += ["", "## How to read this", "",
          "- One run per design. The agents sample (temperature 0.3 / 0.6), so results vary from run to run: four complete runs of "
          "`cm_n_1to1` during development were all DRC- and LVS-clean and gave 161, 161, 161 and 183 um2. Earlier and stopped runs are "
          "listed in `runs/_superseded/README.md`.",
          "- The reference numbers were re-measured here, so its DRC counts and capacitances are from Magic 8.3.681 / KLayout 0.30.11, "
          "not from the benchmark's own reports.",
          "- Matching: both layouts are measured by `metrics.matching_from_fingers`. Centroid offsets compare directly. The bowl number "
          "is normalised by the array it is computed in (one array per component for us and for the medium-hard reference; one array "
          "for the whole cell in the device-level reference), so small differences between equal patterns are not meaningful.",
          "- A matched net pair is two nets with the same kind of connections (INP / INN, OUTP / OUTN).",
          "- Post-layout simulation uses ngspice 41 (conda-forge); the benchmark's own numbers were made with ngspice 42. R+C extraction "
          "(Magic extresist) crashes on the PNP arrays with Magic 8.3.681, so those have no R+C view of our layout.",
          "- The rule thresholds (`principles/rules.json`) were chosen for this project and tuned during these tests.",
          "- LVS compares against the design netlist plus the dummy devices the layout adds, as the reference flow does."]
    L += ["", "Run directories:", ""] + [f"- {n}: `{e['ours']['run_dir']}`" for n, e in out.items()]
    open(os.path.join(HERE, "results", "EVALUATION.md"), "w").write("\n".join(L) + "\n")
    print("\n".join(L))


if __name__ == "__main__":
    main()
