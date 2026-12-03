#!/usr/bin/env python3
"""Evaluate finished PLL layouts against the schematic labels (matching, dummies, protection), programmatically.

  $OLA_PY scripts/eval_labels.py [<run> ...] [--labels results/layout_guide]      -> results/PLL_label_eval.md, .json

Labels: <labels folder>/<pll>_annotated.spice (the labelled netlists of scripts/layout_guide.py; any file ola/constraints.py reads).
Per layout: (1) rule FP-17 on the sign-off layout: how many labelled groups are followed, and what the others miss;
(2) the placement scorer (ola/layout_eval.py) with the labelled groups as its matched groups: matching, protection, symmetry.
"""
import collections, json, os, shutil, sys, tempfile
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
from concurrent.futures import ThreadPoolExecutor
from ola import config as C, constraints as CN, design as D, engine as E, checks as K, hier as H, layout_eval as LE
from ola.state import StateStore

RUNS = ["pll_schober2016/20261126_151242", "pll_shi2007/20261125_230829", "pll_williams2004/20261125_230829",
        "pll_schober2016/20261126_014940", "pll_shi2007/20261125_231318", "pll_williams2004/20261125_231318"]


def one(run, labels, out):
    run = run if os.path.isabs(run) else os.path.join(C.RUNS_DIR, run)
    rec = json.load(open(os.path.join(run, "run_record.json")))
    name = rec["design"]
    wd = os.path.join(out, name + "_" + os.path.basename(run))
    shutil.rmtree(wd, ignore_errors=True)
    os.makedirs(wd)
    top = json.load(open(os.path.join(run, "top_design.json")))
    top.pop("constraints", None)
    top.get("notes", {}).pop("outside_groups", None)          # a run made with labels already carries them: apply them once
    hier = json.load(open(os.path.join(C.DESIGNS_DIR, name, "hier.json")))
    rep = CN.apply(top, CN.read(os.path.join(labels, name + "_annotated.spice")), hier)
    json.dump(top, open(os.path.join(wd, "top_design.json"), "w"))
    d = D.Design(name, os.path.join(wd, "top_design.json"))
    st = StateStore(name, os.path.join(wd, "state"))
    st.s = json.load(open(os.path.join(run, "signoff", "layout_state.json")))
    eng = E.Engine(d, st, os.path.join(wd, "work"))
    lab = K.outside_labels(eng)
    kinds = collections.Counter()
    for m in lab["not_followed"]:
        for q in m["problems"]:
            kinds["dummies" if "dummies" in q else "guard ring" if "guard ring" in q else "one component" if "ONE component" in q else "pattern" if "pattern" in q or "centroid" in q
                  else "shielding" if "shielding" in q else "other"] += 1
    res = {"design": name, "run": os.path.relpath(run, ROOT), "model": rec.get("model"), "labels": {"groups": rep["groups"], "unknown_devices": len(rep["unknown_devices"])},
           "followed": lab["followed"], "labelled_groups": lab["groups_labelled_from_outside"], "missing_by_kind": dict(kinds)}
    sch = os.path.join(run, "signoff", "schematic_lvs.spice")
    if not os.path.exists(sch):
        sch = os.path.join(wd, "netlist.spice")
        open(sch, "w").write(eng.lvs_netlist())
    res["scorer"] = LE.score(os.path.join(run, "signoff", name + ".gds"), name, sch, LE.spec(d), os.path.join(wd, "score"))
    return res


def main():
    labels = os.path.join(ROOT, "results", "layout_guide")
    if "--labels" in sys.argv:
        i = sys.argv.index("--labels")
        labels = os.path.abspath(sys.argv[i + 1])
        del sys.argv[i:i + 2]
    out = os.path.join(C.RUNS_DIR, "_label_eval")
    runs = sys.argv[1:] or RUNS
    with ThreadPoolExecutor(6) as ex:
        rows = list(ex.map(lambda r: one(r, labels, out), runs))
    g = lambda r, k: (r["scorer"].get("groups") or {}).get(k)
    L = ["# PLL layouts against the schematic labels", "",
         f"Labels: `{os.path.relpath(labels, ROOT)}/<pll>_annotated.spice`. Followed = rule FP-17 on the sign-off layout (one component per device type of a labelled group, its "
         "pattern, dummies, guard ring, shielding distance where the label asks). Scores: the placement scorer with the labelled groups as its matched groups (0 to 100).", "",
         "| Design | Model | Run | Labelled groups followed | What the others miss | Matching | Protection | Symmetry | Noise / thermal | Process | Scorer overall |", "|---|---|---|---|---|---|---|---|---|---|---|"]
    for r in rows:
        miss = ", ".join(f"{k} {v}" for k, v in sorted(r["missing_by_kind"].items(), key=lambda kv: -kv[1])) or "-"
        sc = "scorer failed: " + r["scorer"]["error"][-80:] if r["scorer"].get("error") else None
        L.append(f"| {r['design']} | {r['model']} | `{os.path.basename(r['run'])}` | {r['followed']} / {r['labelled_groups']} | {miss} | "
                 + (f"{sc} | | | | | |" if sc else f"{g(r, 'Matching')} | {g(r, 'Protection')} | {g(r, 'Symmetry') if g(r, 'Symmetry') is not None else 'n/a'} | {g(r, 'Noise / thermal')} | {g(r, 'Process')} | {r['scorer'].get('overall')} |"))
    open(os.path.join(ROOT, "results", "PLL_label_eval.md"), "w").write("\n".join(L) + "\n")
    json.dump(rows, open(os.path.join(ROOT, "results", "pll_label_eval.json"), "w"), indent=1, default=str)
    print("\n".join(L))


if __name__ == "__main__":
    main()
