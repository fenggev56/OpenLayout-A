#!/usr/bin/env python3
"""Import the Hugging Face dataset fenggev566/sky130-ldo-paper-designs (5 LDOs x 5 sizing variants) into the evaluation set.

  python3 scripts/import_hf_ldos.py [<paper>/<variant> ...]      (default: all 25; source: Test_data/sky130-ldo-paper-designs)

Every variant becomes one flat design, ldo_<paper>_<variant> (e.g. ldo_cao2021_fom_1), in <eval set>/ldo/, the same way as the
three LDOs of sky130-analog-designs:
  agent_input/   design.json, schematic.spice, original.spice, hier.json, images/ (the variant's schematic sheet), constraints.spice
                 (scripts/import_sky130_designs.py, with the design's layout labels; scripts/layout_guide.py for the labels file)
  reference/     variant/ (the dataset's variant folder: sized netlist, LVS, performance at 9 corners, its own decks under tb/),
                 design/ (spec_targets.json, config.json, DESIGN_NOTES.md, README.md, summary.csv, paper figures),
                 testbench/tb.json (the conditions for tools/ldo_testbench/bench.py, from the variant's own op deck)
  layout_guide/  <name>_annotated.spice, _layout_guide.md, _labelled_schematic.pdf; dataset_labels/ (annotations.json,
                 LAYOUT_GUIDE.md of the design, the variant's labelled schematic)
Then: python3 scripts/eval_set_tool.py index (and this script's --index to fill in the dataset source of the new rows).
"""
import json, os, re, shutil, subprocess, sys
HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, ROOT)
sys.path.insert(0, HERE)
from ola import config as C
import ann_tools as A
import import_sky130_designs as I

SRC = os.environ.get("HF_LDO_SRC", "/home/USER/Analog_layout/Test_data/sky130-ldo-paper-designs")
DATASET = "huggingface: fenggev566/sky130-ldo-paper-designs"
PAPERS = ("cao2021", "chen2007", "desai2018", "kim2023", "leung2003")
VARIANTS = {"fom_1": "best figure of merit", "iq_1": "lowest quiescent current", "dv_1": "smallest load-step deviation",
            "psrr_1": "best PSRR", "dropout_1": "lowest dropout"}
SHORT = {"cao2021": "Cao, Yang, Li, Ding & Qu TCAS-II 2021: impedance-adapting NMOS LDO",
         "chen2007": "Chen et al. A-SSCC 2007: capacitor-free, dual-loop OTA + OTIA",
         "desai2018": "Desai et al. SSC-L 2018: NMOS cap-less, common-gate EA + current-reused dynamic bias",
         "kim2023": "Kim, Javed, Min & Roh TCAS-II 2023: nA quiescent current, adaptive ultra-low-power mode",
         "leung2003": "Leung & Mok JSSC 2003: capacitor-free, damping-factor-control compensation"}
EV_LDO = os.path.join(C.EVAL_SET, "ldo")
VAR_OF = {}                                                # name -> (paper, variant)
_netlist0 = A.netlist_path
A.netlist_path = lambda d: os.path.join(SRC, *VAR_OF[d], "netlist.spice") if d in VAR_OF else _netlist0(d)


def name_of(paper, var):
    return f"ldo_{paper}_{var}"


def amps(x):
    return f"{x * 1e3:g} mA" if x < 1 else f"{x:g} A"


def tb_conditions(paper, var, spec, perf):
    """The bench's conditions from the variant's own op deck (bias sources differ per variant) and its operating point."""
    op = perf["operating_point"]
    vbias, ibias, extra = {}, {}, []
    for l in open(os.path.join(SRC, paper, var, "tb", "top", "02_op.sp")):
        t = l.split()
        if not t or t[0][0] not in "VIEGRCBvi" or t[0] in ("VDD", "VSS", "CL", "RESR", "IL") or t[0].startswith("X"):
            continue
        if t[0][0] == "V" and len(t) == 5 and t[0] == "V" + t[1] and t[2] == "0" and t[3] == "dc":
            vbias[t[1]] = float(t[4])
        elif t[0][0] == "I" and len(t) == 5 and t[0] == "I" + t[2] and t[1] == "VDD" and t[3] == "dc":
            ibias[t[2]] = float(t[4])
        else:
            extra.append(l.strip())
    return {"vin": op["vin_V"], "vin_range": spec["operating_point"]["vin_range_V"], "vbias": vbias, "ibias": ibias,
            "imin": op["imin_A"], "imax": op["imax_A"], "cl": op["cl_F"], "esr": op["esr_ohm"], "edge": op["edge_s"],
            "hold": spec["operating_point"]["step_hold_s"], "extra": extra, "vout_target": op["vout_target_V"],
            "loop_breaks": spec.get("loop_breaks", [])}


def pass_device(devs):
    wide = lambda x: float(x.get("w") or 0) * float(x.get("m") or 1)
    on_out = [(n, x) for n, x in devs.items() if "VOUT" in (x.get("D"), x.get("S")) and x.get("G")]
    return max(on_out, key=lambda t: wide(t[1])) if on_out else (None, None)


def images(name, fam, paper, dst, cells, top):
    """The variant's own schematic sheet (xschem, no labels drawn), as for the other LDOs."""
    p, v = VAR_OF[name]
    src = os.path.join(SRC, p, v, "png", f"{p}.png")
    out = os.path.join(dst, "images")
    shutil.rmtree(out, ignore_errors=True)
    if not os.path.exists(src):
        return 0
    os.makedirs(out)
    from PIL import Image
    Image.MAX_IMAGE_PIXELS = None
    im = Image.open(src).convert("RGB")
    k = 2400 / max(im.size)
    if k < 1:
        im = im.resize((round(im.size[0] * k), round(im.size[1] * k)))
    im.save(os.path.join(out, f"{p}.png"), optimize=True)
    json.dump({"design": name, "images": [{"file": f"{p}.png", "kind": "schematic", "cell": top, "title": f"{name}: schematic sheet of cell {top}",
               "how_to_read": "The dataset's own schematic sheet of this cell (xschem): every device with its W / L / m and every net name. No layout labels are drawn on it; the labels are in the task text.",
               "labels_drawn_on_sheet": False, "size_px": list(im.size)}]}, open(os.path.join(out, "images.json"), "w"), indent=1)
    return 1


I.images = images


def copy(src, dst):
    if os.path.isdir(src):
        shutil.copytree(src, dst, ignore=shutil.ignore_patterns("__pycache__", "*.pyc"), dirs_exist_ok=True)
    elif os.path.exists(src):
        os.makedirs(os.path.dirname(dst), exist_ok=True)
        shutil.copy2(src, dst)


def one(paper, var):
    name = name_of(paper, var)
    ev = os.path.join(EV_LDO, name)
    if os.path.exists(ev):
        sys.exit(f"{ev} exists already: remove it first to import {name} again")
    spec = json.load(open(os.path.join(SRC, paper, "spec_targets.json")))
    perf = json.load(open(os.path.join(SRC, paper, var, "perf.json")))["std"]
    tb = tb_conditions(paper, var, spec, perf)
    vsrc = os.path.join(SRC, paper, var)
    A.DESIGNS[name] = ("ldo", os.path.join(vsrc, "netlist.spice"), os.path.join(SRC, paper, "layout"))
    VAR_OF[name] = (paper, var)
    vin, vout, imax = tb["vin"], tb["vout_target"], tb["imax"]
    I.TITLE[name] = f"LDO, {SHORT[paper]} ({vin:g} V -> {vout:g} V, {amps(imax)}); sizing variant {var} ({VARIANTS[var]})"
    I.VDD[name] = vin
    out = I.one(name)                                      # -> designs/<name>/ (a real folder)
    dd = os.path.join(C.DESIGNS_DIR, name)
    d = json.load(open(os.path.join(dd, "design.json")))
    d["category"] = paper
    d["sizing"] = f"variant {var} of 20 sizings of the same topology: {VARIANTS[var]}"
    d["source"] = {"dataset": DATASET, "netlist": f"{paper}/{var}/netlist.spice", "labels": f"{paper}/layout/annotations.json"}
    gnd = next((x for x in d["pins"] if x.upper() in ("VSS", "GND")), "VSS")
    for n, x in d["devices"].items():                     # as scripts/import_hf_comparators.py: an nfet whose body is not ground
        if x.get("type") == "nfet" and x.get("B") not in (gnd, None):
            d["engine"]["not_drawn_yet"].append(f"{n}: nfet body on {x['B']} (needs an isolated p-well in a deep n-well)")
    pn, pdev = pass_device(d["devices"])
    if pdev:
        d.setdefault("notes", {})["net_currents_mA"] = {pdev[k]: round(imax * 1e3, 3) for k in ("S", "D") if pdev.get(k)}
    json.dump(d, open(os.path.join(dd, "design.json"), "w"), indent=1)
    h = json.load(open(os.path.join(dd, "hier.json")))
    h["source"] = {"topology": paper, "variant": var, "family": "ldo", "dataset": DATASET}
    json.dump(h, open(os.path.join(dd, "hier.json"), "w"), indent=1)
    # the labels file of the agents (constraints.spice) and the layout guide
    r = subprocess.run([sys.executable, os.path.join(HERE, "layout_guide.py"), name], capture_output=True, text=True)
    if r.returncode:
        print(r.stdout, r.stderr)
        sys.exit(f"{name}: layout_guide.py failed")
    lg = os.path.join(ROOT, "results", "layout_guide")
    # into the set: designs/<name> becomes a link to <set>/ldo/<name>/agent_input
    subprocess.run([sys.executable, os.path.join(HERE, "eval_set_tool.py"), "add", name, "ldo"], check=True, capture_output=True)
    for suf in ("_annotated.spice", "_layout_guide.md", "_labelled_schematic.pdf"):
        copy(os.path.join(lg, name + suf), os.path.join(ev, "layout_guide", name + suf))
    copy(os.path.join(lg, name + "_annotated.spice"), os.path.join(ev, "agent_input", "constraints.spice"))
    for f in ("annotations.json", "LAYOUT_GUIDE.md"):
        copy(os.path.join(SRC, paper, "layout", f), os.path.join(ev, "layout_guide", "dataset_labels", f))
    copy(os.path.join(vsrc, "layout"), os.path.join(ev, "layout_guide", "dataset_labels", "variant"))
    # reference: the answers and the bench conditions
    copy(vsrc, os.path.join(ev, "reference", "variant"))
    for f in os.listdir(os.path.join(SRC, paper)):
        p = os.path.join(SRC, paper, f)
        if f not in VARIANTS and f != "layout":
            copy(p, os.path.join(ev, "reference", "design", f))
    rec = {"design": name, "bench": "tools/ldo_testbench/bench.py", "conditions": dict(tb, pass_=None),
           "dataset_performance": {k: v for k, v in perf.items() if not isinstance(v, (dict, list)) and k not in ("schema", "notes", "knob_changes")},
           "dataset_performance_note": "the dataset's own metrics of this variant at tt / 27 C (reference/variant/perf.json, std), measured with its own decks (reference/variant/tb/); names and definitions differ from bench.py",
           "source": f"{DATASET}: {paper}/{var} (tb/top/02_op.sp for the bias sources, perf.json for the operating point)"}
    rec["conditions"].pop("pass_")
    rec["conditions"]["pass"] = pn[1:] if pn else None
    if paper == "cao2021":
        rec["conditions_note"] = "VC (2.5 V controller supply) is a bias source here: bench.py counts only the VDD current in IQ, the dataset counts VC too"
    os.makedirs(os.path.join(ev, "reference", "testbench"), exist_ok=True)
    json.dump(rec, open(os.path.join(ev, "reference", "testbench", "tb.json"), "w"), indent=1)
    print(f"{name}: in the set; pass device {pn}, tb vbias {tb['vbias']} ibias {tb['ibias']} extra {len(tb['extra'])} lines")
    return name


def bench_reference(names):
    """Run tools/ldo_testbench/bench.py on each schematic: the bench's numbers become reference_performance (as for the other LDOs)."""
    from concurrent.futures import ThreadPoolExecutor
    sys.path.insert(0, os.path.join(C.EVAL_SET, "tools", "ldo_testbench"))
    import bench
    pdk = os.environ.get("PDKPATH") or os.path.join(os.environ["PDK_ROOT"], "sky130A")
    ng = os.environ.get("OLA_NGSPICE") or shutil.which("ngspice")

    def go(name):
        ev = os.path.join(EV_LDO, name)
        f = os.path.join(ev, "reference", "testbench", "tb.json")
        rec = json.load(open(f))
        dj = json.load(open(os.path.join(ev, "agent_input", "design.json")))
        work = os.path.join(ev, "reference", "testbench", "schematic_run")
        try:
            r = bench.run(os.path.join(ev, "agent_input", "schematic.spice"), dj["name"], dj["pins"], rec["conditions"], work, ng, pdk)
        except Exception as e:
            r = {"error": f"{type(e).__name__}: {e}"}
        shutil.rmtree(work, ignore_errors=True)
        rec["reference_performance"] = r
        rec["reference_performance_note"] = "tools/ldo_testbench/bench.py on agent_input/schematic.spice (tt, 27 C)"
        json.dump(rec, open(f, "w"), indent=1)
        return name, r
    with ThreadPoolExecutor(6) as ex:
        for name, r in ex.map(go, names):
            print(name, json.dumps({k: (round(v, 4) if isinstance(v, float) else v) for k, v in list(r.items())[:8]}))


def index_sources():
    """Fill in test_data_source / has_reference_layout of the imported rows and write the index again."""
    import build_eval_set as B
    rows = json.load(open(os.path.join(C.EVAL_SET, "index.json")))
    for r in rows:
        m = re.match(r"ldo_(\w+?\d{4})_(\w+_\d)$", r["design"])
        if m and m.group(1) in PAPERS:
            r["test_data_source"] = f"sky130-ldo-paper-designs/{m.group(1)}/{m.group(2)} ({DATASET}); sky130-ldo-paper-designs/{m.group(1)}"
            r["has_reference_layout"] = False
    B.write_index(C.EVAL_SET, rows)


if __name__ == "__main__":
    a = sys.argv[1:]
    if a and a[0] == "--index":
        index_sources()
        sys.exit(0)
    if a and a[0] == "--bench":
        bench_reference(a[1:] or [name_of(p, v) for p in PAPERS for v in VARIANTS])
        sys.exit(0)
    todo = [tuple(x.split("/")) for x in a] or [(p, v) for p in PAPERS for v in VARIANTS]
    for p, v in todo:
        one(p, v)
