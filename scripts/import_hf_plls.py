#!/usr/bin/env python3
"""Import the PLL reproductions of the Hugging Face dataset fenggev566/sky130-pll-paper-designs (folder reproduction/: 3 papers x 20
sizing variants) into the evaluation set, in the format of the PLLs that are there (pll_schober2016, pll_shi2007, pll_williams2004).

  source env.sh && python3 scripts/import_hf_plls.py [<paper>/<variant> ...]   default: all 60 (source: HF_PLL_SRC, below)
  source env.sh && python3 scripts/import_hf_plls.py --bench [<design> ...]    the open-loop bench of ola/pllsim.py on each schematic
  python3 scripts/eval_set_tool.py index                                       then the index (and --index here for the sources)

Every variant becomes one hierarchical design pll_<paper>_<variant> (lower case) in <eval set>/pll/:
  agent_input/   design.json (flat top), hier.json, schematic.spice (flat), original.spice (the variant's own netlist),
                 testbench.json (the bench of ola/pllsim.py), constraints.spice (the layout labels), images/ (block diagram made from
                 hier.json, and the dataset's labelled sheet of each cell: variant/layout/png)
  layout_guide/  <name>_annotated.spice, _layout_guide.md, _labelled_schematic.pdf; dataset_labels/ (the variant's layout/ folder)
  reference/     variant_<variant>/ (the dataset's variant folder: netlist, LVS, results, its own decks), paper_design/ (the
                 paper-level files: README, summary, the paper's figures and die photo, RUN_INFO.md). The agents never see reference/.
Not taken over: reproduction/<paper>/logs (the session logs and transcripts of the sizing runs).

The testbench record (testbench.json) follows scripts/import_pll_tb.py: supplies, bias sources and digital codes as the variant's own
top-level deck sets them; each control pin at its closed-loop lock voltage at tt / 27 C (amourah2015: results/perf.json, brownlee2006:
results/cl/cl_tt_27.json, cao2008: the corner table of README.md, about the common mode of tb/tb_vco_ico_buf_div.sp); the output
frequency, divider pin and ratio of the variant's spec; two opposite nodes of the ring to start it.
cao2008 writes two resistors as parallel units (mult = m = 2 and 3, cell idac); the importer cannot read units in parallel, so they
are written out as single resistors (XR2_U1..3, XR1_U1..2) before the import, and netgen checks the flat design against the
dataset's own netlist (the units in parallel): it must match uniquely, as for every variant.
"""
import json, os, re, shutil, subprocess, sys, tempfile
HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, ROOT)
sys.path.insert(0, HERE)
from ola import config as C, hier as H

SRC = os.environ.get("HF_PLL_SRC", os.path.join(C.EVAL_SET, "pll", "reproduction"))
DATASET = "huggingface: fenggev566/sky130-pll-paper-designs (reproduction/)"
EV_PLL = os.path.join(C.EVAL_SET, "pll")
PAPER = {  # paper -> (folder of its variants, the folder's paper-level entries, title)
    "amourah2015": ("amourah2015/pll_variants", ("_paper_reference", "README.md", "overview.json", "overview.png"),
                    "Amourah & Whately, CICC 2015: switched-capacitor-filter, low-area, fast-locking PLL"),
    "brownlee2006": ("brownlee2006/pll_variants/brownlee2006", ("flow", "paper_reference", "README.md", "summary.png", "variants.json"),
                     "Brownlee, Hanumolu, Mayaram & Moon, JSSC 2006: 0.5-2.5 GHz PLL, fully differential supply-regulated tuning"),
    "cao2008": ("cao2008/pll_variants/cao2008", ("paper_reference", "README.md", "summary.json", "variants_overview.png"),
                "Cao, Li & Yan, JSSC 2008: 1-3 GHz ring-oscillator PLL with phase-noise preamplification"),
}
FLAVOUR = {"lp": "low power: 1x ring, loop impedance x1/0.6", "nom": "nominal: 1.4x ring, base loop",
           "lj": "low jitter: 2x ring, loop x1/1.6, ICP 160 uA"}


def vdir(paper, var):
    return os.path.join(SRC, PAPER[paper][0], var)


def variants(paper):
    d = os.path.join(SRC, PAPER[paper][0])
    return sorted(v for v in os.listdir(d) if os.path.isdir(os.path.join(d, v)) and os.path.isdir(os.path.join(d, v, "netlist")))


def name_of(paper, var):
    return f"pll_{paper}_{var.lower()}"


def netlist_of(paper, var):
    nd = os.path.join(vdir(paper, var), "netlist")
    return os.path.join(nd, f"{var}.spice") if paper == "amourah2015" else os.path.join(nd, "pll.spice")


def units_written_out(src):
    """The netlist text with every resistor written as parallel units (mult = m = n > 1) written out as n single resistors."""
    out, done = [], []
    for l in open(src):
        t = l.split()
        if t and t[0][0] in "Xx" and any("res_" in x and "_po" in x for x in t):
            kv = {k.lower(): v for k, v in (x.split("=", 1) for x in t if "=" in x)}
            n = int(float(kv.get("mult", 1)))
            if n > 1 and int(float(kv.get("m", 1))) == n:
                rest = [x for x in t[1:] if not re.match(r"(?i)(mult|m)=", x)]
                out += [" ".join([f"{t[0]}_U{i}"] + rest + ["mult=1", "m=1"]) + "\n" for i in range(1, n + 1)]
                done.append(f"{t[0]} ({n} units)")
                continue
        out.append(l)
    return "".join(out), done


def same_circuit(flat, flat_name, orig, top):
    w = tempfile.mkdtemp(prefix="ola_hfpll_lvs_")
    try:
        r = subprocess.run(["netgen", "-batch", "lvs", f"{flat} {flat_name}", f"{orig} {top}", C.NETGEN_SETUP, os.path.join(w, "cmp.txt")],
                           cwd=w, capture_output=True, text=True, stdin=subprocess.DEVNULL)
        txt = (open(os.path.join(w, "cmp.txt")).read() if os.path.exists(os.path.join(w, "cmp.txt")) else "") + r.stdout
        return "Circuits match uniquely." in txt and "do not match" not in txt
    finally:
        shutil.rmtree(w, ignore_errors=True)


# ------------------------------------------------------------------------------------------------ the testbench record
def _num(x):
    """A source value of a deck: a number, or the last value of a pwl(...)."""
    m = re.match(r"(?i)pwl\((.*)\)", x)
    return float(m.group(1).split()[-1]) if m else float(x)


def deck_sources(deck, pins, skip):
    """Supply, bias and code sources of a top-level deck, on the pins of the top cell (pin names as in the deck's PLL instance)."""
    txt = re.sub(r"\n\+", " ", open(deck).read())
    src, vdd = [], None
    for l in txt.splitlines():
        t = l.split()
        if len(t) < 4 or t[0][0] not in "VI" or t[0].startswith(("VREFCK",)):
            continue
        if t[0][0] == "V" and t[2] == "0":
            node, val = t[1], " ".join(t[3:])
            if val.lower().startswith("pulse"):
                continue
            if node.upper().startswith("VDD_"):               # the deck's split supplies of one VDD pin
                vdd = _num(val)
                continue
            if node in pins and node not in skip:
                src.append({"pin": node, "kind": "v", "value": _num(val), **({"supply": True} if node.upper().startswith("VDD") else {})})
        elif t[0][0] == "I":
            frm, node, val = t[1], t[2], " ".join(t[3:])
            if node in pins and node not in skip:
                src.append({"pin": node, "kind": "i", "from": "VDD" if frm.upper().startswith("VDD") else "0", "value": _num(val)})
    if vdd is None:
        raise ValueError(f"{deck}: no VDD_* supply")
    return [{"pin": "VDD", "kind": "v", "value": vdd, "supply": True}] + src, vdd


def tb_amourah(v, pins):
    p = json.load(open(os.path.join(v, "results", "perf.json")))
    s, t = p["spec"], p["corners"]["tt27"]
    src, vdd = deck_sources(os.path.join(v, "tb", "top", "tb_pll_rc_coldstart.sp"), pins, {"REF", "VC"})
    return {"vdd": vdd, "ground": ["VSS"], "sources": src, "ref": {"pin": "REF", "f_Hz": s["fref_Hz"]},
            "control": [{"pin": "VC", "lock_V": round(t["vc_lock_V"], 4), "step_V": 0.05}],
            "out": {"pin": "OUT", "f_Hz": s["fout_Hz"]}, "settle_s": 30e-9, "kick": [["N1", "N2"]],
            "lock_source": "results/perf.json corners.tt27.vc_lock_V (closed loop, RC filter: SELLA = 0 as in tb/top/tb_pll_rc_coldstart.sp)",
            "divider": {"N": s["ndiv"], "pin": None, "note": "the divider output DIV is not a pin of the top cell"}}


def tb_brownlee(v, pins):
    cl = json.load(open(os.path.join(v, "results", "cl", "cl_tt_27.json")))
    op = json.load(open(os.path.join(v, "spec", "spec.json")))["operating_point"]
    src, vdd = deck_sources(os.path.join(v, "tb", "top", "tb_pll_lock_cold_start.sp"), pins, {"REF", "VCP", "VCN"})
    return {"vdd": vdd, "ground": ["VSS"], "sources": src, "ref": {"pin": "REF", "f_Hz": op["fref_Hz"]},
            "control": [{"pin": "VCP", "lock_V": round(cl["vcp"], 4), "step_V": 0.05}, {"pin": "VCN", "lock_V": round(cl["vcn"], 4), "step_V": 0.05}],
            "out": {"pin": "OUT", "f_Hz": op["fout_Hz"]}, "div": {"pin": "DIV", "N": op["N"]}, "settle_s": 150e-9, "kick": [["R0", "R1"]],
            "lock_source": "results/cl/cl_tt_27.json vcp / vcn (closed loop, tt 27 C)"}


def tb_cao(v, pins):
    op = json.load(open(os.path.join(v, "spec", "spec.json")))["operating_point"]
    row = next(l for l in open(os.path.join(v, "README.md")) if l.startswith("| tt_27 "))
    vid = float(row.split("|")[6])                         # Vctrli_d at lock, tt 27 C (closed loop)
    vco = open(os.path.join(v, "tb", "tb_vco_ico_buf_div.sp")).read()
    cm = float(re.search(r"^VIP\s+VIP\s+0\s+\{([\d.]+)\s*\+\s*vid", vco, re.M).group(1))
    cmp_ = float(re.search(r"^VOP\s+VOP\s+0\s+\{([\d.]+)\s*\+\s*vpd", vco, re.M).group(1))
    src, vdd = deck_sources(os.path.join(v, "tb", "tb_top_pll_closed_loop.sp"), pins, {"REF", "VIP", "VIN", "VOP", "VON"})
    src += [{"pin": "VOP", "kind": "v", "value": cmp_}, {"pin": "VON", "kind": "v", "value": cmp_}]
    return {"vdd": vdd, "ground": ["VSS"], "sources": src, "ref": {"pin": "REF", "f_Hz": op["fref_Hz"]},
            "control": [{"pin": "VIP", "lock_V": round(cm + vid / 2, 4), "step_V": 0.05}, {"pin": "VIN", "lock_V": round(cm - vid / 2, 4), "step_V": 0.05}],
            "out": {"pin": "OUT", "f_Hz": op["fout_Hz"]}, "div": {"pin": "DIV", "N": op["N"]}, "settle_s": 40e-9, "kick": [["P0", "N0"]],
            "lock_source": f"README.md corner table, tt_27 Vctrli_d = {vid:+.3f} V (closed loop) about the common mode {cm} V of "
                           f"tb/tb_vco_ico_buf_div.sp; the proportional path VOP = VON = {cmp_} V (no phase error)"}


TB = {"amourah2015": tb_amourah, "brownlee2006": tb_brownlee, "cao2008": tb_cao}


# ------------------------------------------------------------------------------------------------ pictures
def images(name, v, paper):
    """As scripts/prepare_images.pll_images, with the labelled cell sheets of this variant (layout/png)."""
    import prepare_images as PI
    from PIL import Image
    Image.MAX_IMAGE_PIXELS = None
    out = os.path.join(C.DESIGNS_DIR, name, "images")
    os.makedirs(out, exist_ok=True)
    roles = {}
    ann = json.load(open(os.path.join(v, "layout", "annotations.json")))
    for k, x in (ann.get("cells") or {}).items():
        if isinstance(x, dict) and x.get("role"):
            roles[re.sub(rf"^{paper}_", "", k)] = x["role"]
    imgs = [PI.block_diagram(name, out, roles)]
    hj = json.load(open(os.path.join(C.DESIGNS_DIR, name, "hier.json")))
    for cell in hj["cells"]:
        if cell == hj["top"]:
            continue
        f = next((p for p in (os.path.join(v, "layout", "png", f"{cell}.png"), os.path.join(v, "layout", "png", f"{paper}_{cell}.png")) if os.path.exists(p)), None)
        if not f:
            continue
        im = Image.open(f).convert("RGB")
        k = min(1.0, PI.MAXSIDE / max(im.size))
        if k < 1:
            im = im.resize((int(im.size[0] * k), int(im.size[1] * k)), Image.LANCZOS)
        im.save(os.path.join(out, f"block_{cell}.png"), optimize=True)
        imgs.append({"file": f"block_{cell}.png", "kind": "schematic", "cell": cell, "title": f"{name} / cell {cell}: device-level schematic with layout labels",
                     "how_to_read": "The cell's devices and connections. Dashed boxes with a tag = matched groups (red = pairs, switches, ring stages; blue = "
                                    "mirrors and bias; purple = R and C); green double frame = guard ring or own well; thick coloured wires = critical nets. "
                                    "The LAYOUT NOTES panel gives the role of the cell, each group's pattern and dummies, the rings, and a rule per net."})
    for i in imgs:
        i["size_px"] = list(Image.open(os.path.join(out, i["file"])).size)
    json.dump({"design": name, "images": imgs}, open(os.path.join(out, "images.json"), "w"), indent=1)
    return len(imgs)


def copy(src, dst):
    if os.path.isdir(src):
        shutil.copytree(src, dst, ignore=shutil.ignore_patterns("__pycache__", "*.pyc"), dirs_exist_ok=True)
    elif os.path.exists(src):
        os.makedirs(os.path.dirname(dst), exist_ok=True)
        shutil.copy2(src, dst)


# ------------------------------------------------------------------------------------------------ one variant
def one(paper, var):
    name, v = name_of(paper, var), vdir(paper, var)
    ev, dd = os.path.join(EV_PLL, name), os.path.join(C.DESIGNS_DIR, name)
    if os.path.lexists(ev) or os.path.lexists(dd):
        sys.exit(f"{name}: {ev} or designs/{name} exists already: remove both to import it again")
    orig = netlist_of(paper, var)
    text, written = units_written_out(orig)
    stage = tempfile.mkdtemp(prefix="ola_hfpll_")
    try:
        sd = os.path.join(stage, paper, var.lower())
        os.makedirs(sd)
        open(os.path.join(sd, "netlist.spice"), "w").write(text)
        os.symlink(os.path.join(v, "layout"), os.path.join(sd, "layout"))
        out = H.import_pll(stage, paper, var.lower())    # -> designs/<name>/ design.json, hier.json, schematic.spice, original.spice
    finally:
        shutil.rmtree(stage, ignore_errors=True)
    assert out["name"] == name, (out["name"], name)
    shutil.copy2(orig, os.path.join(dd, "original.spice"))      # the dataset's own netlist, as it is
    d, hj = H.load(name)
    if not same_circuit(os.path.join(dd, "schematic.spice"), name, orig, hj["top"]):
        sys.exit(f"{name}: the flat netlist is not the dataset's netlist (netgen)")
    blocks = H.default_partition(hj)
    bad = H.check_partition(hj, d["devices"], blocks)
    if bad:
        sys.exit(f"{name}: the default partition is not valid: {bad[:2]}")
    tb = TB[paper](v, d["pins"])
    tb["bench"] = "open loop: control pins held at lock (and lock -/+ step), reference input low; measured on pins"
    tb["source"] = f"{DATASET}: {PAPER[paper][0]}/{var}: {tb.pop('lock_source')}; supplies, bias sources and codes of its top-level deck"
    missing = [p for p in d["pins"] if p not in ("VSS",) and p not in {s["pin"] for s in tb["sources"]} | {c["pin"] for c in tb["control"]}
               | {tb["ref"]["pin"], tb["out"]["pin"]} | ({tb["div"]["pin"]} if tb.get("div") else set())]
    tb["open_pins"] = missing                              # left open by the bench (1 fF): outputs and loop-filter nodes the control pins replace
    json.dump(tb, open(os.path.join(dd, "testbench.json"), "w"), indent=1)
    # the design record
    dj = json.load(open(os.path.join(dd, "design.json")))
    spec = json.load(open(os.path.join(v, "results", "perf.json")))["spec"] if paper == "amourah2015" else \
        json.load(open(os.path.join(v, "spec", "spec.json")))
    if paper == "amourah2015":
        opp = {"fout_Hz": spec["fout_Hz"], "fref_Hz": spec["fref_Hz"], "N": spec["ndiv"], "vdd_V": spec["vdd_V"]}
        what = FLAVOUR.get(var.split("_")[-1], var)
    elif paper == "brownlee2006":
        opp = {k: spec["operating_point"][k] for k in ("fout_Hz", "fref_Hz", "N", "vdd_V")}
        what = spec.get("tagline", "")
    else:
        opp = {**{k: spec["operating_point"][k] for k in ("fout_Hz", "fref_Hz", "N")}, "vdd_V": 1.8, "vddh_V": 2.3}
        what = f"{spec.get('name', '')}: phase-noise preamplification A = {spec['operating_point'].get('A')}, mode {spec['operating_point'].get('mode')}"
    dj["title"] = f"PLL, {PAPER[paper][2]} ({opp['fout_Hz'] / 1e9:g} GHz from {opp['fref_Hz'] / 1e6:g} MHz, N = {opp['N']}); sizing variant {var}"
    dj["category"] = paper
    dj["sizing"] = f"variant {var} of 20 sizings of the same topology: {what}"
    dj["operating_point"] = opp
    dj["source"] = {"dataset": DATASET, "netlist": os.path.relpath(orig, SRC), "labels": os.path.relpath(os.path.join(v, "layout", "annotations.json"), SRC),
                    **({"netlist_note": "parallel resistor units written out as single resistors for the import: " + ", ".join(written)
                        + "; original.spice is the dataset's netlist as it is (netgen: the same circuit)"} if written else {})}
    json.dump(dj, open(os.path.join(dd, "design.json"), "w"), indent=1)
    hh = json.load(open(os.path.join(dd, "hier.json")))
    hh["source"] = {"topology": paper, "variant": var, "family": "pll", "dataset": DATASET}
    json.dump(hh, open(os.path.join(dd, "hier.json"), "w"), indent=1)
    n_img = images(name, v, paper)
    # the labels file of the agents (constraints.spice) and the layout guide
    r = subprocess.run([sys.executable, os.path.join(HERE, "layout_guide.py"), name], capture_output=True, text=True)
    if r.returncode:
        print(r.stdout[-2000:], r.stderr[-2000:])
        sys.exit(f"{name}: layout_guide.py failed")
    lg = os.path.join(ROOT, "results", "layout_guide")
    subprocess.run([sys.executable, os.path.join(HERE, "eval_set_tool.py"), "add", name, "pll"], check=True, capture_output=True)
    for suf in ("_annotated.spice", "_layout_guide.md", "_labelled_schematic.pdf"):
        copy(os.path.join(lg, name + suf), os.path.join(ev, "layout_guide", name + suf))
    copy(os.path.join(lg, name + "_annotated.spice"), os.path.join(ev, "agent_input", "constraints.spice"))
    copy(os.path.join(v, "layout"), os.path.join(ev, "layout_guide", "dataset_labels"))
    # reference: the answers (the agents never see them)
    copy(v, os.path.join(ev, "reference", f"variant_{var}"))
    pdir = os.path.join(SRC, PAPER[paper][0])
    for f in PAPER[paper][1]:
        copy(os.path.join(pdir, f), os.path.join(ev, "reference", "paper_design", f))
    copy(os.path.join(SRC, paper, "RUN_INFO.md"), os.path.join(ev, "reference", "paper_design", "RUN_INFO.md"))
    print(f"{name}: {len(d['devices'])} devices, {len(blocks)} blocks, {n_img} pictures; control "
          f"{ {c['pin']: c['lock_V'] for c in tb['control']} }, out {tb['out']['f_Hz'] / 1e9:g} GHz; open pins {missing}"
          + (f"; written out: {written}" if written else ""))
    return name


# ------------------------------------------------------------------------------------------------ bench check
def bench(names):
    """The open-loop bench of ola/pllsim.py on each schematic: does the VCO run near the variant's output frequency with the
    control pins at lock? -> reference/testbench_check.json"""
    from concurrent.futures import ThreadPoolExecutor
    from ola import pllsim as PS

    def go(name):
        ev = os.path.join(EV_PLL, name)
        d = {"name": name, "_dir": os.path.join(ev, "agent_input")}
        w = tempfile.mkdtemp(prefix="ola_hfpll_tb_")
        try:
            r = PS.simulate(d, {"sch": os.path.join(ev, "agent_input", "schematic.spice")}, w)
        except Exception as e:
            r = {"error": f"{type(e).__name__}: {e}"}
        finally:
            shutil.rmtree(w, ignore_errors=True)
        tb = json.load(open(os.path.join(ev, "agent_input", "testbench.json")))
        s = (r or {}).get("sch") or {}
        f = s.get("f_out_Hz")
        rec = {"design": name, "bench": "ola/pllsim.py simulate, view sch", "result": r,
               "f_target_Hz": tb["out"]["f_Hz"], "f_error_pct": round(100 * (f / tb["out"]["f_Hz"] - 1), 2) if f else None}
        json.dump(rec, open(os.path.join(ev, "reference", "testbench_check.json"), "w"), indent=1, default=str)
        return name, rec
    with ThreadPoolExecutor(int(os.environ.get("OLA_SIM_PAR", "6"))) as ex:
        for name, rec in ex.map(go, names):
            s = (rec["result"] or {}).get("sch") or {}
            print(f"{name}: f_out {s.get('f_out_Hz', 0) / 1e9:.4g} GHz (target {rec['f_target_Hz'] / 1e9:g}, {rec['f_error_pct']} %), "
                  f"divide ratio {s.get('divide_ratio')}, power {s.get('power_W')}" + (f"; ERROR {rec['result'].get('error')}" if rec["result"].get("error") else ""))


def index_sources():
    import build_eval_set as B
    rows = json.load(open(os.path.join(C.EVAL_SET, "index.json")))
    for r in rows:
        m = re.match(r"pll_(amourah2015|brownlee2006|cao2008)_(\w+)$", r["design"])
        if m:
            r["test_data_source"] = f"{DATASET}: {PAPER[m.group(1)][0]}/{m.group(2)}"
            r["has_reference_layout"] = False
    B.write_index(C.EVAL_SET, rows)


if __name__ == "__main__":
    a = sys.argv[1:]
    if a and a[0] == "--index":
        index_sources()
        sys.exit(0)
    if a and a[0] == "--bench":
        bench(a[1:] or sorted(d for d in os.listdir(EV_PLL) if re.match(r"pll_(amourah2015|brownlee2006|cao2008)_", d)))
        sys.exit(0)
    todo = [tuple(x.split("/")) for x in a] or [(p, v) for p in PAPER for v in variants(p)]
    for p, v in todo:
        one(p, v)
