#!/usr/bin/env python3
"""Collect the designs the evaluation uses, with the files they need, into one folder sorted by kind of circuit.

  python3 scripts/build_eval_set.py [--out /home/USER/Analog_layout/eval_set] [--force] [--guides <folder> ...]

--force rebuilds a set this script made before (its group folders, tools/, index and README are replaced). --guides: more
folders with <design>_annotated.spice / _labelled_schematic.pdf / _layout_guide.md (scripts/layout_guide.py), besides
results/layout_guide of this project.
The LDO, DAC, ADC and bandgap designs of Test_data/sky130-analog-designs (imported with scripts/import_sky130_designs.py) go
to ldo/, dac/, adc/ and bandgap/: agent_input/ as for a PLL, reference/ = their folders in that dataset, layout_guide/ = the
dataset's layout labels (annotations.json, LAYOUT_GUIDE.md) and this project's labelled netlist and schematic.

Everything is COPIED: designs/, constraints_pll/, results/layout_guide/ and Test_data stay as they are (the engine reads
them where they are). Per design:
  agent_input/   what the agents are given (designs/<name>: design.json, schematic.spice, pictures; a PLL also hier.json,
                 testbench.json, original.spice and the outside labels constraints.spice)
  reference/     the benchmark's own folder: reference layout (GDS, Magic), extracted netlists, simulation results, meta.json.
                 These are the ANSWERS: for scoring and post-layout comparison only, never to be shown to an agent.
  layout_eval_spec.json   the layout scorer's spec of the design (cells)
  layout_guide/  annotated netlist, labelled schematic and layout guide (PLLs)
tools/ holds what the evaluation runs: the reference flows (testbenches of the post-layout simulation) and the layout scorer.
"""
import argparse, csv, json, os, shutil, sys
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
TD = os.environ.get("OLA_TEST_DATA", "/home/USER/Analog_layout/Test_data")
PLL = os.path.join(TD, "pll_layout_opt", "dataset_building", "pll")
SKY = os.path.join(TD, "sky130-analog-designs")
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import ann_tools as A
# reference folders of the sky130-analog-designs families: name in reference/ -> path in the dataset ({p} = paper / design id)
SKY_REF = {"ldo": {"paper_design": "ldo/paper_designs/{p}", "design_module.py": "ldo/paper_designs/designs_new/{p}.py", "work": "ldo/paper_designs/work/{p}"},
           "dac": {"paper_design": "dac/paper_designs/{p}", "design_module.py": "dac/paper_designs/designs/{p}.py", "work": "dac/paper_designs/work/{p}"},
           "adc": {"variant_base": "adc/variants/{p}/base", "paper_design": "adc_sizing/paper_designs/{p}", "reference_layout": "adc/share_nvidia/layout/{p}_base",
                   "design_module.py": "adc_sizing/paper_designs/designs/{p}.py"},
           "bandgap": {"design": "bandgap/sizing/02_designs/{p}", "sizing": "bandgap/sizing/03_sizing_p2/{p}", "paper_layout_ref": "bandgap/sizing/05_layout_ref/{p}",
                       "pvt": "bandgap/sizing/05_pvt/{p}", "loop.json": "bandgap/sizing/12_loop/{p}.json", "testbench": "bandgap/testbench/{p}"}}
SKIP = shutil.ignore_patterns("__pycache__", "*.pyc", "*.bak", "*.bak_*", ".~lock*")
GROUP = {"ota": "amp", "opamp": "amp", "comparator": "cmp", "dac": "dac"}     # category of the medium-hard level -> folder
ORDER = ("device_level", "amp", "cmp", "dac", "adc", "bandgap", "ldo", "pll")
TITLE = {"device_level": "Device level: one matched structure (pair, mirror, array, ring)", "amp": "Amplifiers", "cmp": "Comparators",
         "dac": "DACs: the resistor-string DAC cell and three current-steering DACs (hierarchical)", "adc": "ADCs (hierarchical): SAR, continuous-time delta-sigma, pipeline",
         "bandgap": "Bandgap references", "ldo": "LDO regulators: 3 paper designs, and 5 more papers in 5 sizing variants each (`ldo_<paper>_<variant>`)", "pll": "PLLs (hierarchical: blocks, then the top level)"}


def copy(src, dst):
    if os.path.isdir(src):
        shutil.copytree(src, dst, ignore=SKIP, symlinks=True)
    else:
        os.makedirs(os.path.dirname(dst), exist_ok=True)
        shutil.copy2(src, dst)


def size(p):
    return sum(os.path.getsize(os.path.join(d, f)) for d, _, fs in os.walk(p) for f in fs if not os.path.islink(os.path.join(d, f)))


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", default="/home/USER/Analog_layout/eval_set")
    ap.add_argument("--force", action="store_true")
    ap.add_argument("--guides", nargs="*", default=[])
    ap.add_argument("--index-only", action="store_true")
    a = ap.parse_args()
    out = a.out
    dd = os.path.join(ROOT, "designs")
    if a.index_only or any(os.path.islink(os.path.join(dd, n)) for n in os.listdir(dd)):
        return reindex(out)                                # the set is the source now: never copy over it, never remove from it
    mine = list(ORDER) + ["tools", "index.json", "index.csv", "README.md"]
    if os.path.isdir(out) and os.listdir(out):
        if not a.force or not os.path.exists(os.path.join(out, "index.json")):
            sys.exit(f"{out} is not empty: --force rebuilds a set made by this script; else remove it or give another --out")
        for f in os.listdir(out):
            if f in mine:
                p = os.path.join(out, f)
                shutil.rmtree(p) if os.path.isdir(p) else os.remove(p)
    os.makedirs(out, exist_ok=True)
    guides = [os.path.join(ROOT, "results", "layout_guide")] + [os.path.abspath(g) for g in a.guides]

    def guide_files(name):
        seen = {}
        for g in guides:
            for f in sorted(os.listdir(g)) if os.path.isdir(g) else []:
                if f.startswith(name + "_") and f not in seen:
                    seen[f] = os.path.join(g, f)
        return seen
    rows = []
    for name in sorted(os.listdir(os.path.join(ROOT, "designs"))):
        dj = os.path.join(ROOT, "designs", name, "design.json")
        if name.startswith("_") or not os.path.exists(dj):
            continue
        d = json.load(open(dj))
        level, cat = d.get("level"), d.get("category")
        sky = name in A.DESIGNS
        if level == "pll" or sky:
            rel = os.path.join(level, name)
        elif level == "device-level":
            rel = os.path.join("device_level", cat, name)
        else:
            rel = os.path.join(GROUP.get(cat, cat), name)
        dst = os.path.join(out, rel)
        copy(os.path.join(ROOT, "designs", name), os.path.join(dst, "agent_input"))
        src = []
        has_layout = None
        if sky:
            paper = name.split("_", 1)[1]
            for to, sub in SKY_REF[level].items():
                p = os.path.join(SKY, sub.format(p=paper))
                if os.path.exists(p):
                    copy(p, os.path.join(dst, "reference", to))
                    src.append(os.path.relpath(p, TD))
            has_layout = os.path.isdir(os.path.join(dst, "reference", "reference_layout"))
            lab = A.label_dir(name)
            for f in sorted(os.listdir(lab)) if os.path.isdir(lab) else []:
                if os.path.isfile(os.path.join(lab, f)):
                    copy(os.path.join(lab, f), os.path.join(dst, "layout_guide", "dataset_labels", f))
            for f, p in guide_files(name).items():
                copy(p, os.path.join(dst, "layout_guide", f))
                if f.endswith("_annotated.spice"):
                    copy(p, os.path.join(dst, "agent_input", "constraints.spice"))
        elif level == "pll":
            lab = os.path.join(ROOT, "constraints_pll", name + ".spice")
            if os.path.exists(lab):
                copy(lab, os.path.join(dst, "agent_input", "constraints.spice"))
            for sub, to in ((os.path.join("pll_variants", cat, "base"), "variant_base"), (os.path.join("paper_designs", cat), "paper_design")):
                if os.path.isdir(os.path.join(PLL, sub)):
                    copy(os.path.join(PLL, sub), os.path.join(dst, "reference", to))
                    src.append(os.path.relpath(os.path.join(PLL, sub), TD))
            for f, p in guide_files(name).items():
                copy(p, os.path.join(dst, "layout_guide", f))
        else:
            ref = os.path.join(TD, level, cat, name)
            copy(ref, os.path.join(dst, "reference"))
            src.append(os.path.relpath(ref, TD))
            spec = os.path.join(TD, "layout_eval", "specs", name + ".json")
            if os.path.exists(spec):
                copy(spec, os.path.join(dst, "layout_eval_spec.json"))
        kinds = sorted({v.get("type") for v in (d.get("devices") or {}).values() if isinstance(v, dict) and v.get("type")}) if isinstance(d.get("devices"), dict) else []
        rows.append({"design": name, "group": rel.split(os.sep)[0], "path": rel, "level": level, "category": cat, "title": d.get("title", ""),
                     "devices": len(d.get("devices") or []), "nets": len(d.get("nets") or []), "pins": len(d.get("pins") or []), "device_types": " ".join(kinds),
                     "has_reference_layout": os.path.isdir(os.path.join(dst, "reference")) if has_layout is None else has_layout,
                     "has_layout_labels": os.path.exists(os.path.join(dst, "agent_input", "constraints.spice")) or bool((d.get("notes") or {}).get("matching")),
                     "sensitive_nets": len((d.get("notes") or {}).get("sensitive_nets") or []),
                     "engine_cannot_draw_yet": "; ".join((d.get("engine") or {}).get("not_drawn_yet") or []), "test_data_source": "; ".join(src),
                     "size_MB": round(size(dst) / 1e6, 2)})
    # what the evaluation runs
    for level in ("device-level", "medium-hard-level"):
        copy(os.path.join(TD, level, "flow"), os.path.join(out, "tools", level, "flow"))
        if os.path.isdir(os.path.join(TD, level, "open_flow")):
            copy(os.path.join(TD, level, "open_flow"), os.path.join(out, "tools", level, "open_flow"))
    le = os.path.join(TD, "layout_eval")
    os.makedirs(os.path.join(out, "tools", "layout_eval"))
    for f in sorted(os.listdir(le)):
        if f.endswith((".py", ".md")):
            copy(os.path.join(le, f), os.path.join(out, "tools", "layout_eval", f))
    bt = os.path.join(SKY, "bandgap", "testbench")
    if os.path.isdir(bt):
        for f in ("run_tb.sh", "measure.py", "README.md"):
            if os.path.exists(os.path.join(bt, f)):
                copy(os.path.join(bt, f), os.path.join(out, "tools", "bandgap_testbench", f))
    used = {r["design"] for r in rows}
    for f in sorted(os.listdir(os.path.join(le, "specs"))):
        if os.path.splitext(f)[0] in used:
            copy(os.path.join(le, "specs", f), os.path.join(out, "tools", "layout_eval", "specs", f))
    write_index(out, rows)


def write_index(out, rows):
    json.dump(rows, open(os.path.join(out, "index.json"), "w"), indent=1)
    with open(os.path.join(out, "index.csv"), "w", newline="") as f:
        w = csv.DictWriter(f, fieldnames=list(rows[0]))
        w.writeheader()
        w.writerows(rows)
    groups = {}
    for r in rows:
        groups.setdefault(r["group"], []).append(r)
    md = ["# Evaluation set of OpenLayout-A", "",
          f"{len(rows)} designs in SKY130A. This folder is the source: `OpenLayout-A/designs/<name>` is a link to the design's `agent_input/` here, and the",
          "scoring and post-layout code reads `reference/` and `tools/` here (`OLA_EVAL_SET`, `ola/config.py`). A change here changes what is evaluated.",
          "`OpenLayout-A/scripts/eval_set_tool.py` keeps the links (`link`, `check`), adds a design (`add`) and rewrites this index (`index`).", "",
          "| Folder | Designs | What |", "|---|---|---|"]
    for g in ORDER:
        if g in groups:
            md.append(f"| `{g}/` | {len(groups[g])} | {TITLE[g]} |")
    cant = [r for r in rows if r["engine_cannot_draw_yet"]]
    md += ["| `tools/` | | the reference flows (testbenches of the post-layout simulation, per benchmark level), the layout scorer with its specs, the bandgap "
           "testbench runner, the LDO bench (`ldo_testbench/`) and the ADC benches (`adc_testbench/`) |", "",
           "The ADC, bandgap and LDO designs and three of the DACs come from `Test_data/sky130-analog-designs` (paper circuits re-designed in SKY130A). Their",
           "testbenches are here too: the bandgap decks in each design's `reference/testbench/`, one LDO bench for the three LDOs (`tools/ldo_testbench/`), and",
           "the ADCs' own benches for the whole converter and for single blocks (`tools/adc_testbench/`, task table per design in `reference/testbench/tb.json`).",
           "The three DACs from that dataset have no bench here yet.", "",
           "The other 25 LDOs are the dataset `sky130-ldo-paper-designs` (Hugging Face `fenggev566/sky130-ldo-paper-designs`, raw copy in",
           "`Test_data/sky130-ldo-paper-designs`): five LDO papers (`cao2021`, `chen2007`, `desai2018`, `kim2023`, `leung2003`) moved to SKY130A, each in five",
           "sizings of the same topology, the best of 20 on one metric (`fom_1`, `iq_1`, `dv_1`, `psrr_1`, `dropout_1`); no reference layouts. They use the",
           "same LDO bench, with the conditions of each variant in `reference/testbench/tb.json`; `reference/variant/` holds the dataset's own decks and",
           "results at 9 PVT corners (`OpenLayout-A/scripts/import_hf_ldos.py`).", "",
           "Ten of the comparators (`level` cmp) are the dataset `sky130-comparators` (ten topologies from textbooks and papers, sized in SKY130; no",
           "reference layouts). Each has its own decks in `reference/testbench/` (decision test at tt, ss, ff, offset search, held-input check); the bench",
           "that runs them on a schematic or an extracted netlist is `tools/cmp_testbench/bench.py`, and `tools/cmp_testbench/dataset/` holds the dataset's",
           "own tools and documents (`scripts/import_hf_comparators.py`).", ""]
    if cant:
        md += ["Device models the layout engine cannot draw yet (the design is described completely, but a run stops at these devices):", ""]
        md += [f"- `{r['design']}`: {r['engine_cannot_draw_yet']}" for r in cant] + [""]
    md += ["## Using a design in OpenLayout-A", "",
           "Every design here is linked into `OpenLayout-A/designs/` (`scripts/eval_set_tool.py link`); its labels are `agent_input/constraints.spice`.",
           "A flat design (cells, `ldo_*`, `bgr_*`) runs with `run.py <name>`, a hierarchical one (`pll_*`, `dac_*` of this kind, `adc_*`) with `run_pll.py <name>`.",
           "A model evaluation takes the 35 cells and 3 PLLs unless `CELL_LEVELS` adds more (`scripts/eval_model_job.sh`).", "",
           "## Inside a design folder", "",
           "| Part | Content | Who may read it |", "|---|---|---|",
           "| `agent_input/` | `design.json` (devices, nets, pins, matching notes, requirement and targets), `schematic.spice`, `images/` (schematic sheets with every wire; for a hierarchical design the pictures of its structure: `architecture.png` and `paper_<figure>.png` where the dataset has them, `top_block_diagram.png` drawn from the netlist hierarchy, see `OpenLayout-A/scripts/prepare_arch_images.py`; no label-only symbol sheets, no die photos). A PLL also has `hier.json` (cells and instances), `original.spice` (the hierarchical netlist), `testbench.json` (how the PLL is operated and measured) and `constraints.spice` (the labels given from outside) | the agents |",
           "| `reference/` | the benchmark's own folder: reference layout (`*.gds`, `layout/*.mag`), extracted netlists, `sim.json`, `meta.json`, pictures. For a PLL: `variant_base/` (netlist, sizing, performance, reference layout) and `paper_design/` | scoring and comparison only. These are the answers: never give them to an agent |",
           "| `layout_eval_spec.json` | what the layout scorer checks on this cell (matching groups, symmetry, dummies, rings) | the scorer |",
           "| `layout_guide/` | the labelled netlist (`*_annotated.spice`: matched groups, dummies, guard rings, and per net its class and routing rule, e.g. which nets are sensitive and must be shielded), labelled schematic and layout guide; `dataset_labels/` holds the source labels (`annotations.json`, schema `pll_layout_ann_v1`) | label evaluation; the agents get the same labels as `agent_input/constraints.spice` |", "",
           "`index.csv` / `index.json` list every design with its folder, benchmark level and category, size and the place in `Test_data` it came from.", ""]
    for g in ORDER:
        if g not in groups:
            continue
        md += [f"## {g}", "", "| Design | Category | Devices | Nets | Sensitive nets | Title |", "|---|---|---|---|---|---|"]
        md += [f"| `{r['path']}` | {r['category']} | {r['devices']} | {r['nets']} | {r['sensitive_nets']} | {r['title']} |" for r in groups[g]]
        md.append("")
    open(os.path.join(out, "README.md"), "w").write("\n".join(md))
    print(f"{len(rows)} designs -> {out}: " + ", ".join(f"{g} {len(v)}" for g, v in groups.items()) + f"; {round(size(out) / 1e6, 1)} MB")



def reindex(out):
    """The set is the source (designs/<name> are links into it): nothing is copied or removed; the index and the README are
    written again from what the set holds. A design folder that is not in the index yet is added from its place in the set."""
    old = {r["design"]: r for r in json.load(open(os.path.join(out, "index.json")))} if os.path.exists(os.path.join(out, "index.json")) else {}
    rows = []
    for dp, dn, fn in os.walk(out):
        if os.path.basename(dp) == "agent_input" and "design.json" in fn:
            dn[:] = []
            d = json.load(open(os.path.join(dp, "design.json")))
            dst = os.path.dirname(dp)
            rel = os.path.relpath(dst, out)
            r = dict(old.get(d["name"], {}))
            kinds = sorted({v.get("type") for v in (d.get("devices") or {}).values() if isinstance(v, dict) and v.get("type")})
            r.update({"design": d["name"], "group": rel.split(os.sep)[0], "path": rel, "level": d.get("level"), "category": d.get("category"), "title": d.get("title", ""),
                      "devices": len(d.get("devices") or []), "nets": len(d.get("nets") or []), "pins": len(d.get("pins") or []), "device_types": " ".join(kinds),
                      "has_reference_layout": r.get("has_reference_layout", os.path.isdir(os.path.join(dst, "reference"))),
                      "has_layout_labels": os.path.exists(os.path.join(dp, "constraints.spice")) or bool((d.get("notes") or {}).get("matching")),
                      "sensitive_nets": len((d.get("notes") or {}).get("sensitive_nets") or []),
                      "engine_cannot_draw_yet": "; ".join((d.get("engine") or {}).get("not_drawn_yet") or []),
                      "test_data_source": r.get("test_data_source", ""), "size_MB": round(size(dst) / 1e6, 2)})
            rows.append(r)
        elif os.path.basename(dp) in ("reference", "tools", "layout_guide"):
            dn[:] = []
    rows.sort(key=lambda r: (r["path"].split(os.sep)[0] == "pll", r["design"]))
    write_index(out, rows)


if __name__ == "__main__":
    main()
