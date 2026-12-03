#!/usr/bin/env python3
"""Architecture pictures of the hierarchical designs: what the agents get to see of the STRUCTURE of a design.

  python3 scripts/prepare_arch_images.py [design ...]        default: every hierarchical design in designs/ (hier.json)

A picture of the top level is only of use to a floorplan when it shows which block is connected to which and how the signal
flows. The top sheet of the dataset's schematics does not (block symbols side by side, connections by net label only), so it
is no longer given to the agents. Per design, into designs/<name>/images/ (= <evaluation set>/.../<name>/agent_input/images):

  architecture.png        kind "architecture": the dataset's own architecture drawing of the design (reference/paper_design/arch.png:
                          blocks with device counts and supply domain, every net between them as a line, symmetry axis, layout
                          notes), with the table "box -> instances of the netlist" from arch.json in images.json
  paper_<figure>.png      kind "paper_figure": the circuit and block-diagram figures of the paper the design is taken from
                          (reference/paper_design/paper_arch). Figures of measurements and tables are left out; the die photo
                          (paper_layout/) is a layout and is never copied
  top_block_diagram.png   kind "block_diagram": generated from hier.json (scripts/prepare_images.block_diagram): one box per block
                          instance with its instance name, an arrow per net from driver to reader, the feedback paths
The label-only top sheet (kind "schematic" of the top cell) is taken out of images.json and deleted; the sheets of the cells
(devices with real wires) stay. An import script: it reads the reference folder of the evaluation set; no run does.
Needs PIL and matplotlib (the system python3).
"""
import json, os, re, sys
from PIL import Image
Image.MAX_IMAGE_PIXELS = None
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
sys.path.insert(0, os.path.join(ROOT, "scripts"))
from ola import config as C
MAXSIDE = 2400
# figures of a paper that show structure (kept) and those that show measurements (left out)
KEEP = re.compile(r"(block_diagram|schematic|architecture|concept|modulator|controller|comparator|opamp|op_amp|dac|mdac|adc|charging|"
                  r"isolation|shifter|inputs|operation|quantizer|loop_filter|bias)", re.I)
DROP = re.compile(r"(measured|spectra|spectrum|snr|sndr|two_tone|fft|table|energy_per|power_scaling|waveform|performance|loop_gain|"
                  r"micrograph|die|photo|layout|chip)", re.I)
MAIN = re.compile(r"(core_schematic|block_diagram|architecture)", re.I)


def save(src, dst):
    im = Image.open(src).convert("RGB")
    k = MAXSIDE / max(im.size)
    if k < 1:
        im = im.resize((round(im.size[0] * k), round(im.size[1] * k)), Image.LANCZOS)
    im.save(dst, optimize=True)
    return list(im.size)


def one(name):
    out = os.path.realpath(os.path.join(ROOT, "designs", name))
    if not os.path.exists(os.path.join(out, "hier.json")) or json.load(open(os.path.join(out, "design.json"))).get("level") not in C.HIER_LEVELS:
        return f"{name}: not laid out as a hierarchy of blocks (its sheet shows every device and wire), nothing to do"
    ref = os.path.join(os.path.dirname(out), "reference", "paper_design")
    img = os.path.join(out, "images")
    os.makedirs(img, exist_ok=True)
    idx = os.path.join(img, "images.json")
    old = json.load(open(idx)).get("images", []) if os.path.exists(idx) else []
    H = json.load(open(os.path.join(out, "hier.json")))
    top = H["top"]
    new, did = [], []
    # 1. the dataset's architecture drawing
    ap = os.path.join(ref, "arch.png")
    if os.path.exists(ap):
        size = save(ap, os.path.join(img, "architecture.png"))
        rec = {"file": "architecture.png", "kind": "architecture", "cell": top, "title": f"{name}: architecture (blocks, every connection between them, layout notes)",
               "how_to_read": "One box per function block with its devices, device area and supply domain; a line is a net between blocks (red = "
                              "analog, dashed green = clock, grey = digital, dotted purple = bias) with its name; the dash-dotted line is the "
                              "symmetry axis of the differential signal path; dashed frames are loops. The notes below the drawing name the "
                              "matching groups, the critical nets and the loops. `boxes` maps every box to the block instances of the netlist.",
               "size_px": size}
        aj = os.path.join(ref, "arch.json")
        if os.path.exists(aj):
            try:
                A = json.load(open(aj))
                have = {i["name"] for i in H["cells"][top]["insts"]}
                real = lambda n: n if n in have else ("X" + n if "X" + n in have else n)      # the drawing drops the X of an instance name
                rec["boxes"] = {re.sub(r"\s+", " ", b["label"]): [real(n) for n in b["instances"]] for b in A.get("blocks", []) if b.get("instances")}
                if A.get("title"):
                    rec["title"] = f"{name}: {A['title'].split(' - ')[0].split(': ', 1)[-1]} - architecture (blocks, every connection, layout notes)"
            except Exception as e:
                did.append(f"arch.json not read ({e!r})")
        new.append(rec)
    # 2. the paper's own figures of the structure
    pa = os.path.join(ref, "paper_arch")
    figs = [f for f in sorted(os.listdir(pa)) if f.endswith(".png") and KEEP.search(f) and not DROP.search(f)] if os.path.isdir(pa) else []
    first = re.compile(r"(core_schematic|sar_block_diagram|^fig\d+[a-z]?_block_diagram|architecture)", re.I)   # the figure of the WHOLE circuit first
    figs.sort(key=lambda f: (0 if first.search(f) else 1 if MAIN.search(f) else 2, f))
    for f in figs:
        dst = "paper_" + f
        size = save(os.path.join(pa, f), os.path.join(img, dst))
        what = re.sub(r"^fig\d+[a-z]?_", "", os.path.splitext(f)[0]).replace("_", " ")
        new.append({"file": dst, "kind": "paper_figure", "cell": top, "figure": os.path.splitext(f)[0], "title": f"{name}: figure of the paper, {what}",
                    "how_to_read": "A figure of the paper this design is taken from: the circuit as its authors drew it (signal path, loops, which "
                                   "block feeds which). Names are the paper's, not the netlist's; sizes and the exact connections are in the netlist.",
                    "size_px": size})
    # 3. the block diagram generated from the netlist hierarchy (instance names, driver -> reader)
    if any(i.get("kind") == "block_diagram" for i in old) and "--redraw" not in sys.argv:
        new += [i for i in old if i.get("kind") == "block_diagram"]            # e.g. a PLL's, drawn by prepare_images.py with the roles of its cells
    else:
        try:
            import prepare_images as PI
            rec = PI.block_diagram(name, img, {})
            rec["size_px"] = save(os.path.join(img, rec["file"]), os.path.join(img, rec["file"]))
            new.append(rec)
        except Exception as e:
            did.append(f"block diagram not drawn ({e!r})")
            new += [i for i in old if i.get("kind") == "block_diagram"]
    # 4. the sheets of the cells stay; the label-only top sheet goes
    for i in old:
        if i.get("kind") in ("architecture", "paper_figure", "block_diagram"):
            continue
        if i.get("kind") == "schematic" and i.get("cell") == top and not i.get("labels_drawn_on_sheet", True):
            p = os.path.join(img, i["file"])
            if os.path.exists(p):
                os.remove(p)
            did.append(f"label-only top sheet {i['file']} removed")
            continue
        new.append(i)
    for f in os.listdir(img):                                # pictures of an earlier call that are no longer listed
        if f.startswith("paper_") and f not in {i["file"] for i in new}:
            os.remove(os.path.join(img, f))
    json.dump({"design": name, "images": new}, open(idx, "w"), indent=1)
    kinds = {}
    for i in new:
        kinds[i["kind"]] = kinds.get(i["kind"], 0) + 1
    return f"{name}: {kinds}" + ("; " + "; ".join(did) if did else "")


if __name__ == "__main__":
    names = [a for a in sys.argv[1:] if not a.startswith("--")] or sorted(n for n in os.listdir(os.path.join(ROOT, "designs")) if os.path.exists(os.path.join(ROOT, "designs", n, "hier.json")))
    for n in names:
        try:
            print(one(n))
        except Exception as e:
            print(f"{n}: FAILED {e!r}")
