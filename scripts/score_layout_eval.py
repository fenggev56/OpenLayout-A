#!/usr/bin/env python3
"""Score the agents' layouts with the benchmark's placement scorer (Test_data/layout_eval) and compare with the reference layouts.

  scripts/score_layout_eval.py [design ...] [--rescore] [--jobs N]

For every design with a finished run (the latest run with signoff/<design>.gds), the scorer reduces our GDS to a placement
(KLayout extraction) and scores it with the same spec as the reference (specs/<design>.json). The reference layout's placement
is rescored here WITHOUT the model judgement (metric 18), which our layouts do not have, so both columns hold the same metrics.

  results/layout_eval/<design>/            placement.json, eval.json, eval.md of our layout
  results/layout_eval/_reference/<design>/ eval of the reference placement, same metrics
  results/layout_eval/summary.md, summary.csv, summary.json

Evaluation only: this script reads the benchmark folder; the agents never do. Nothing is written into Test_data.
"""
import argparse, csv, glob, json, os, subprocess, sys
from concurrent.futures import ThreadPoolExecutor

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
from ola import config as C

LE = os.path.join(C.TEST_DATA, "layout_eval")
OUT = os.path.join(ROOT, "results", "layout_eval")
GROUPS = ["Matching", "Protection", "Global rationale", "Area", "Wirelength", "Symmetry", "Routability", "Noise / thermal", "Process"]


# The benchmark keeps some reference layouts weak on purpose, as the low end of a comparison pair (ABBA vs AABB / ABAB, centroid vs
# naive mirror, optimised vs sequential, stacked vs split cascode, dummy ring vs none). The agents get the netlist only, not the
# intended style, so beating these references says little. They are marked and averaged separately.
def weak_reference(name):
    return any(k in name for k in ("aabb", "abab", "_seq", "naive", "split")) or name == "bjt_3x3"


def _by_model(run):
    """True when $OLA_EVAL_MODEL is unset or names the model of this run (so two models run side by side are not mixed up)."""
    want = os.environ.get("OLA_EVAL_MODEL")
    if not want:
        return True
    try:
        return json.load(open(os.path.join(run, "run_record.json"))).get("model") == want
    except Exception:
        return False


def latest_run(name):
    runs = sorted(d for d in glob.glob(os.path.join(C.RUNS_DIR, name, "*")) if os.path.exists(os.path.join(d, "signoff", name + ".gds")) and _by_model(d))
    return runs[-1] if runs else None


def scoring_schematic(run, name, out):
    """The netlist of OUR layout (the design's devices plus the dummies the agents added) for the scorer's device naming.
    Only names change: our dummies (XD_<component>_<i>, XRD_.., XCD_.., XQD_..) get the DUM tag the scorer recognises."""
    import re
    src = os.path.join(run, "signoff", "schematic_lvs.spice")
    if not os.path.exists(src):
        src = os.path.join(C.DESIGNS_DIR, name, "schematic.spice")
    os.makedirs(out, exist_ok=True)
    dst = os.path.join(out, "schematic_scoring.spice")
    open(dst, "w").write("\n".join(re.sub(r"^X([RCQ]?)D_", r"X\1DUM_", l) for l in open(src).read().splitlines()) + "\n")
    return dst


def score_one(name, rescore):
    d = json.load(open(os.path.join(C.DESIGNS_DIR, name, "design.json")))
    run = latest_run(name)
    if not run:
        return name, {"error": "no finished run"}
    out = os.path.join(OUT, name)
    sch = scoring_schematic(run, name, out)
    res = {"run": os.path.relpath(run, ROOT), "level": d["level"], "category": d["category"]}
    ev = os.path.join(out, "eval.json")
    stamp = os.path.join(out, "run.txt")
    if rescore or not os.path.exists(ev) or not os.path.exists(stamp) or open(stamp).read().strip() != res["run"]:
        r = subprocess.run([sys.executable, os.path.join(LE, "score.py"), "--gds", os.path.join(run, "signoff", name + ".gds"), "--top", name,
                            "--schematic", sch, "-o", out], capture_output=True, text=True, cwd=LE)
        if os.path.exists(os.path.join(out, "_extract", "extract.lvsdb")):      # 10-100 MB each and not needed again
            os.remove(os.path.join(out, "_extract", "extract.lvsdb"))
        if r.returncode or not os.path.exists(ev):
            return name, {**res, "error": (r.stdout + r.stderr)[-600:]}
        open(stamp, "w").write(res["run"] + "\n")
    res["ours"] = json.load(open(ev))
    rp = os.path.join(LE, "results", d["level"], d["category"], name, "placement.json")
    if os.path.exists(rp):
        ro = os.path.join(OUT, "_reference", name)
        if rescore or not os.path.exists(os.path.join(ro, "eval.json")):
            os.makedirs(ro, exist_ok=True)
            r = subprocess.run([sys.executable, os.path.join(LE, "score.py"), rp, "-o", ro], capture_output=True, text=True, cwd=LE)
            if r.returncode:
                res["reference_error"] = (r.stdout + r.stderr)[-400:]
        if os.path.exists(os.path.join(ro, "eval.json")):
            res["reference"] = json.load(open(os.path.join(ro, "eval.json")))
        pub = os.path.join(LE, "results", d["level"], d["category"], name, "eval.json")
        if os.path.exists(pub):
            res["reference_published_overall"] = json.load(open(pub))["overall"]      # with the model judgement
    so = os.path.join(run, "signoff", "signoff.json")
    if os.path.exists(so):
        s = json.load(open(so))
        res["signoff"] = {"magic_drc": s.get("drc_magic", {}).get("count"), "klayout_drc": s.get("drc_klayout", {}).get("count"),
                          "lvs": s.get("lvs", {}).get("result")}
    res["scorer_lvs"] = res["ours"]["source"].rsplit("LVS: ", 1)[-1].rstrip(")")
    return name, res


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("designs", nargs="*")
    ap.add_argument("--rescore", action="store_true")
    ap.add_argument("--jobs", type=int, default=6)
    a = ap.parse_args()
    names = a.designs or sorted(n for n in os.listdir(C.DESIGNS_DIR) if os.path.exists(os.path.join(C.DESIGNS_DIR, n, "design.json")))
    os.makedirs(OUT, exist_ok=True)
    with ThreadPoolExecutor(a.jobs) as ex:
        R = dict(ex.map(lambda n: score_one(n, a.rescore), names))
    json.dump({n: {k: (v if k not in ("ours", "reference") else {"overall": v["overall"], "groups": v["groups"],
                                                                 "metrics": {m: x["score"] for m, x in v["metrics"].items()},
                                                                 "source": v.get("source")})
                   for k, v in r.items()} for n, r in R.items()}, open(os.path.join(OUT, "summary.json"), "w"), indent=1)
    f = lambda x: "-" if x is None else f"{x:.1f}"
    rows = [(n, r) for n, r in sorted(R.items(), key=lambda kv: (kv[1].get("level", "z"), kv[1].get("category", ""), kv[0]))]
    L = ["# Placement scores of the agents' layouts (Test_data/layout_eval)", "",
         "Scores are 0-100, higher is better. `ours` is the latest finished agent run of each design; `ref` is the benchmark's reference",
         "layout scored with the same code and spec. Neither column includes the model judgement (metric 18), so the reference numbers",
         "here differ slightly from `Test_data/layout_eval/results/summary.md` (given in the last column).", "",
         "Reference `weak` = a layout the benchmark keeps weak on purpose (AABB, ABAB, sequential, naive, split, no dummy ring) as the low",
         "end of a comparison pair. The agents see only the netlist, so they draw the same layout for both members of a pair.", "",
         "| Design | Reference | Category | Sign-off (Magic / KLayout DRC, LVS) | Overall ours | Overall ref | Diff | " +
         " | ".join(f"{g} ours / ref" for g in GROUPS) + " | Ref with judge | Scorer's KLayout compare |", "|---|---|---|---|---|---|---|" + "---|" * (len(GROUPS) + 2)]
    with open(os.path.join(OUT, "summary.csv"), "w", newline="") as fc:
        w = csv.writer(fc)
        w.writerow(["design", "reference", "level", "category", "run", "magic_drc", "klayout_drc", "lvs", "overall_ours", "overall_ref"] +
                   [f"{g} {s}" for g in GROUPS for s in ("ours", "ref")])
        for n, r in rows:
            if "ours" not in r:
                L.append(f"| `{n}` | {'weak' if weak_reference(n) else 'good'} | {r.get('category', '')} | {r.get('error', '')[:80]} |" + " |" * (len(GROUPS) + 5))
                continue
            o, ref, so = r["ours"], r.get("reference"), r.get("signoff", {})
            lv = "match" if "match uniquely" in str(so.get("lvs")) else str(so.get("lvs"))[:30]
            L.append(f"| `{n}` | {'weak' if weak_reference(n) else 'good'} | {r['category']} | {so.get('magic_drc')} / {so.get('klayout_drc')}, {lv} | {f(o['overall'])} | {f(ref['overall']) if ref else '-'} | "
                     f"{o['overall'] - ref['overall']:+.1f}" if ref else "-")
            L[-1] += " | " + " | ".join(f"{f(o['groups'].get(g))} / {f(ref['groups'].get(g)) if ref else '-'}" for g in GROUPS) + \
                     f" | {f(r.get('reference_published_overall'))} | {'match' if 'Congrat' in r.get('scorer_lvs', '') else r.get('scorer_lvs', '')} |"
            w.writerow([n, "weak" if weak_reference(n) else "good", r["level"], r["category"], r["run"], so.get("magic_drc"), so.get("klayout_drc"), lv, o["overall"], ref["overall"] if ref else ""] +
                       [x for g in GROUPS for x in (o["groups"].get(g), ref["groups"].get(g) if ref else None)])
    L += ["", "| Set | Designs | Mean overall ours | Mean overall ref | Ours higher (by more than 1) | Within 1 | Ours lower (by more than 1) |", "|---|---|---|---|---|---|---|"]
    for label, keep in (("All scored", lambda n: True), ("Good references only", lambda n: not weak_reference(n)), ("Weak references only", weak_reference)):
        ok = [(r["ours"]["overall"], r["reference"]["overall"]) for n, r in rows if "ours" in r and "reference" in r and keep(n)]
        if ok:
            L.append(f"| {label} | {len(ok)} | {sum(a for a, _ in ok) / len(ok):.1f} | {sum(b for _, b in ok) / len(ok):.1f} | "
                     f"{sum(a > b + 1 for a, b in ok)} | {sum(abs(a - b) <= 1 for a, b in ok)} | {sum(a < b - 1 for a, b in ok)} |")
    good = [(n, r) for n, r in rows if "ours" in r and "reference" in r and not weak_reference(n)]
    if good:
        L += ["", "Mean group scores, good references only (ours / ref): " + "; ".join(
            f"{g} {sum(x) / len(x):.1f} / {sum(y) / len(y):.1f}" for g in GROUPS
            for x, y in [([r['ours']['groups'][g] for _, r in good if r['ours']['groups'].get(g) is not None and r['reference']['groups'].get(g) is not None],
                          [r['reference']['groups'][g] for _, r in good if r['ours']['groups'].get(g) is not None and r['reference']['groups'].get(g) is not None])] if x) + "."]
    open(os.path.join(OUT, "summary.md"), "w").write("\n".join(L) + "\n")
    print("\n".join(L[5:]))


if __name__ == "__main__":
    main()
