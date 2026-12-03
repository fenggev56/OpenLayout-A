#!/usr/bin/env python3
"""Import the ten sized SKY130 comparators of the dataset `sky130-comparators` into the evaluation set (group cmp).

  $OLA_PY scripts/import_hf_comparators.py [--src <dataset root>] [id ...]

The dataset root holds <id>/ (spec.json, bench.json, netlist/, testbench/, results/, labels/, images/), tools/ (run.py,
measure.py, spiceinit), README.md, LABELS.md, MANIFEST.txt, designs.csv. Default root: <eval set>/cmp when the id folders are
still there (as downloaded), else <eval set>/tools/cmp_testbench/dataset (after the first import).

Per design <eval set>/cmp/<name>/:
  agent_input/design.json       devices (W and L on the 5 nm grid: the sizing run left them off grid), nets, pins, requirement and
                                targets; schematic.spice (the same devices in the dataset's line format, so its decks read it)
  agent_input/constraints.json  the dataset's layout labels in the format of ola/constraints.py: matched groups with matching,
                                dummies and protection, net classes and matched net pairs, placement and routing notes
  agent_input/images/           the dataset's schematic sheet (every wire) and its labelled sheet
  reference/                    the dataset's folder of the design, moved: testbenches, stored results, source netlists
  layout_eval_spec.json         what the layout scorer checks (the labels' eval_spec)
  layout_guide/                 the label files
and once: <eval set>/tools/cmp_testbench/dataset/ (the dataset's tools and documents, and <id> links to the reference folders, so
`python dataset/tools/run.py --check` still works there). Then `scripts/eval_set_tool.py link` and `index`.

The dataset has no reference layouts: `has_reference_layout` is False for these designs. The post-layout bench is
<eval set>/tools/cmp_testbench/bench.py (ola/postsim.py, level "cmp").
"""
import csv, json, math, os, re, shutil, subprocess, sys
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
from ola import config as C, design as DS

EV = C.EVAL_SET
BENCH = os.path.join(EV, "tools", "cmp_testbench")
NAMES = {740: "comp_lewis_gray", 1058: "comp_strongarm_wongyang", 1046: "comp_double_tail", 1077: "comp_cascode_double_tail",
         1038: "comp_track_latch", 1055: "comp_dynamic_bias", 1079: "comp_three_stage", 1075: "comp_aib_strongarm",
         747: "comp_bipolar_latch", 1034: "comp_hysteresis"}
# what the engine draws today (the list of scripts/import_sky130_designs.py)
DRAWN = ("nfet_01v8", "pfet_01v8", "nfet_g5v0d10v5", "pfet_g5v0d10v5", "res_high_po_", "res_xhigh_po_", "cap_mim_m3_1", "pnp_05v5_W3p40L3p40")
MAX_UNIT_W = 8.0
MIN_L = {"01v8": 0.15, "g5v0d10v5": 0.5}
KIND = {"CC2D": "diff_pair", "XC": "cross_coupled", "SW": "matched_switch", "ID": "matched_pair", "ARR-R": "current_mirror", "ARR": "current_mirror",
        "CC-R": "current_mirror", "RES": "matched_pair", "CAP": "matched_cap", "BJT": "matched_pair"}


def snap(x, lo=None):
    v = round(round(float(x) / C.GRID) * C.GRID, 3)
    return max(v, lo) if lo is not None else v


def source_root(arg=None):
    if arg:
        return os.path.abspath(arg)
    raw = os.path.join(EV, "cmp")
    if any(os.path.isdir(os.path.join(raw, str(i))) for i in NAMES):
        return raw
    return os.path.join(BENCH, "dataset")


def devices(text):
    """The sized subcircuit -> (cell, pins, {instance: device}, [lines of the snapped schematic], what was changed)."""
    cell, pins, devs, lines, changed = None, [], {}, [], []
    for raw in re.sub(r"\n\+", " ", text).splitlines():
        t = raw.split()
        if not t or t[0].startswith("*"):
            continue
        if t[0].lower() == ".subckt":
            cell, pins = t[1], t[2:]
            continue
        if t[0][0] not in "Xx":
            continue
        kv = {k.lower(): v for k, v in (w.split("=", 1) for w in t if "=" in w)}
        pos = [w for w in t[1:] if "=" not in w]
        model, nodes = pos[-1], pos[:-1]
        typ = next((v for k, v in DS.MODELS.items() if k in model), None)
        m = int(round(float(kv.get("m", kv.get("mult", 1)))))
        if typ in ("nfet", "pfet"):
            w0, l0 = float(kv["w"]), float(kv["l"])
            w, l = snap(w0, 0.42), snap(l0, MIN_L["g5v0d10v5" if "g5v0d10v5" in model else "01v8"])
            d = {"type": typ, "model": model}
            if w > MAX_UNIT_W + 1e-9:                      # one finger no wider than the generator draws: n equal units
                n = math.ceil(w / MAX_UNIT_W - 1e-9)
                d["split_from"] = {"w": w, "m": m}
                w, m = snap(w / n), m * n
            d.update(D=nodes[0], G=nodes[1], S=nodes[2], B=nodes[3], w=w, l=l, m=m)
            if abs(snap(w0, 0.42) - w0) > 1e-9 or abs(l - l0) > 1e-9 or "split_from" in d:
                changed.append({"device": t[0], "W_dataset": w0, "L_dataset": l0, "W": w, "L": l, "m": m})
            lines.append(f"{t[0]} {' '.join(nodes)} {model} L={l:g} W={w:g} nf=1 ad={w * 0.29:.4g} as={w * 0.29:.4g} pd={2 * (w + 0.29):.4g} ps={2 * (w + 0.29):.4g} "
                         f"nrd={0.29 / w:.4g} nrs={0.29 / w:.4g} sa=0 sb=0 sd=0 mult={m} m={m}")
        elif typ == "res":
            l0 = float(kv["l"])
            l = snap(l0)
            d = {"type": "res", "model": model, "A": nodes[0], "B_": nodes[1], "SUB": nodes[2], "l": l, "m": m}
            if abs(l - l0) > 1e-9:
                changed.append({"device": t[0], "L_dataset": l0, "L": l})
            lines.append(f"{t[0]} {' '.join(nodes)} {model} L={l:g} mult={m} m={m}")
        elif typ == "cap":
            w0, l0 = float(kv["w"]), float(kv["l"])
            w, l = snap(w0), snap(l0)
            m = int(round(float(kv.get("mf", kv.get("m", 1)))))
            d = {"type": "cap", "model": model, "TOP": nodes[0], "BOT": nodes[1], "w": w, "l": l, "m": m}
            if abs(w - w0) > 1e-9 or abs(l - l0) > 1e-9:
                changed.append({"device": t[0], "W_dataset": w0, "L_dataset": l0, "W": w, "L": l})
            lines.append(f"{t[0]} {' '.join(nodes)} {model} W={w:g} L={l:g} MF={m} m={m}")
        elif "npn" in model or "pnp" in model:             # collector, base, emitter, substrate
            d = {"type": "pnp" if "pnp" in model else "npn", "model": model, "C": nodes[0], "B": nodes[1], "E": nodes[2], "SUB": nodes[3] if len(nodes) > 3 else None, "m": m}
            lines.append(f"{t[0]} {' '.join(nodes)} {model} m={m} mult={m}")
        else:
            raise ValueError(f"unsupported device model {model}")
        devs[t[0]] = d
    return cell, pins, devs, lines, changed


def constraints(name, lab, devs, nets):
    """The dataset's labels as constraints (ola/constraints.py)."""
    dn = lambda x: x if x in devs else "X" + x
    groups = []
    for g in lab["groups"]:
        code = (g.get("codes") or {}).get("matching", "--")
        members = [dn(m) for m in g["members"]]
        warn = g.get("size_warning")
        same = len({(devs[m]["type"], devs[m].get("w"), devs[m].get("l")) for m in members if m in devs}) == 1
        matched = len(members) >= 2 and code in KIND and not warn and same
        ring = g.get("guard_ring") or ""
        groups.append({"tag": g["id"], "kind": KIND[code] if matched else re.sub(r"[^a-z0-9]+", "_", (g.get("category") or "other").lower()), "devices": members,
                       "match": matched, "matching": g.get("matching") if matched else None,
                       "dummies": g.get("dummies") if (g.get("codes") or {}).get("dummies", "--") != "--" else None,
                       "protection": ring or None,
                       "description": f"{g.get('title', '')} (priority {g.get('priority', 'none')})"
                                      + (f". Size note of the labels: {warn}" if warn else "")
                                      + ("" if matched or len(members) < 2 or warn else ". The members differ in unit size: not one array of identical units")})
    sym = {a: b for p in (lab.get("symmetry") or {}).get("net_pairs", []) for a, b in (p, p[::-1])}
    N, cls = lab.get("nets") or {}, {}
    for key, c in (("supply", "supply"), ("bias", "bias"), ("outputs", "signal"), ("data", "signal"), ("derived_clocks", "clock"), ("clocks", "clock"),
                   ("tail", "sensitive"), ("capacitor_nodes", "sensitive"), ("cm_sense", "sensitive"), ("high_impedance", "sensitive"),
                   ("preamp_nodes", "sensitive"), ("latch_nodes", "sensitive"), ("inputs", "sensitive")):
        for n in N.get(key, []):
            cls[n] = c                                    # later lines win: an output that is a latch node is sensitive
    for n in lab.get("critical_nets", []):
        if cls.get(n) not in ("clock", "supply"):
            cls[n] = "sensitive"
    rules = {}
    for note in lab.get("routing_notes", []):
        head = note.split(":")[0]
        for n in nets:
            if re.search(rf"(?<![A-Za-z0-9_]){re.escape(n)}(?![A-Za-z0-9_])", head) and nets[n].get("type") != "supply":
                rules.setdefault(n, []).append(note)
    rows = []
    for n in nets:
        if n in cls or n in sym or n in rules:
            r = {"net": n, "class": cls.get(n, "signal")}
            if sym.get(n) in nets and sym[n] != n:
                r["matched_with"] = sym[n]
            if rules.get(n):
                r["rule"] = " ".join(rules[n][:2])
            rows.append(r)
    desc = lab.get("description", "") + " Placement notes of the labels: " + " ".join(lab.get("placement_notes", []))
    general = [x for x in lab.get("routing_notes", []) if not any(x in (r.get("rule") or "") for r in rows)]
    if general:
        desc += " Routing notes: " + " ".join(general)
    return {"design": name, "source": "layout labels of the dataset sky130-comparators (labels/cmp_<id>_layout_labels.json; legend: LABELS.md)",
            "description": "", "cells": {name: {"description": desc, "groups": groups, "nets": rows, "guard_rings": []}}}


def one(i, src):
    name = NAMES[i]
    dst = os.path.join(EV, "cmp", name)
    ref = os.path.join(dst, "reference")
    raw = os.path.join(src, str(i))
    if not os.path.isdir(ref):
        if not os.path.isdir(raw) or os.path.islink(raw):
            raise FileNotFoundError(f"{raw}: no dataset folder for {i}")
        os.makedirs(dst, exist_ok=True)
        shutil.move(raw, ref)
    spec, bench = json.load(open(os.path.join(ref, "spec.json"))), json.load(open(os.path.join(ref, "bench.json")))
    lab = json.load(open(os.path.join(ref, "labels", f"cmp_{i}_layout_labels.json")))
    cell, pins, devs, lines, changed = devices(open(os.path.join(ref, "netlist", f"cmp_{i}_sky130.spice")).read())
    netlist = f".subckt {name} " + " ".join(pins) + "\n" + "\n".join(lines) + "\n.ends\n"
    dn = lambda x: x if x in devs else "X" + x
    pairs = [[dn(a) for a in g["members"]] for g in lab["groups"] if len(g["members"]) == 2 and not g.get("size_warning")
             and len({(devs[dn(m)]["type"], devs[dn(m)].get("w"), devs[dn(m)].get("l")) for m in g["members"]}) == 1]
    nets, net_pairs = DS.classify_nets(pins, devs, pairs)
    for n in (lab.get("nets") or {}).get("clocks", []) + (lab.get("nets") or {}).get("derived_clocks", []):
        if n in nets and nets[n]["type"] != "supply":
            nets[n]["type"], nets[n]["carries"] = "clock", "clock (noisy: keep away from analog signals)"
    models = sorted({d["model"].replace("sky130_fd_pr__", "") for d in devs.values()})
    missing = [m for m in models if not any(m.startswith(k) for k in DRAWN)]
    gnd = next((p_ for p_ in pins if p_.lower() in ("vss", "gnd", "vssa")), None)
    # an NMOS whose body is not ground needs its own p-well inside a deep n-well: in the plain substrate its body tap would
    # short that net to ground (the layout then never passes LVS)
    missing += [f"{n}: nfet body on {d_['B']} (needs an isolated p-well in a deep n-well)" for n, d_ in devs.items() if d_["type"] == "nfet" and gnd and d_["B"] != gnd]
    clocked = bench["kind"] == "clocked"
    n_dec = bench["nsteps"]
    held = bool((bench.get("held_check") or {}).get("applicable"))
    vdd = bench["vdd_nominal"]
    out_names = [x for x in (bench["outputs"].get("pos"), bench["outputs"].get("neg")) if x]
    req = (f"{'Clocked' if clocked else 'Continuous-time'} comparator, VDD {vdd:g} V, input common mode {bench['vcm_frac']:g} x VDD"
           + (f", clock period {bench['period_s'] * 1e9:g} ns" if clocked else f", one decision per {bench['period_s'] * 1e9:g} ns")
           + f", 10 fF on each output pin. Decision outputs: {' / '.join(out_names)}"
           + ("" if all(o in pins for o in out_names) else " (internal nets: they are measured inside the cell and must keep their names)")
           + f". Decision test: {n_dec} decisions at +-50, +-10 and +-1 mV, every one right at the corners tt, ss and ff (1 mV resolution)"
           + ("; held-input check: a DC input of +1 mV, then -1 mV, 5 periods each, all 10 decisions right (no memory of the last decision)" if held else "")
           + ". Delay, power, regeneration time constant, kickback and systematic offset are measured on the schematic and after layout.")
    targets = {f"correct_of_{n_dec}": f">= {n_dec}", "corners_correct_of_3": ">= 3"}
    if held:
        targets["held_correct_of_10"] = ">= 10"
    out = {"name": name, "level": "cmp", "category": "comparator", "title": spec["title"], "description": lab.get("description", ""),
           "sizing": "Sized for 1 mV resolution at tt, ss and ff (ngspice in the loop, matched devices share one W, L and m). W and L are the "
                     "sizing run's values on the 5 nm grid.",
           "requirement": {"text": req, "targets": targets}, "pins": pins, "netlist": netlist, "devices": devs,
           "notes": {"matching": [{"devices": p, "note": "must match: same unit size, common-centroid or interdigitated, dummies at the row ends", "source": "dataset labels"} for p in pairs],
                     "matched_net_pairs": net_pairs,
                     "sensitive_nets": sorted(n for n, x in nets.items() if x["sensitive"]),
                     "supply_nets": sorted(n for n, x in nets.items() if x["type"] == "supply"),
                     "bias_nets": sorted(n for n, x in nets.items() if x["type"] == "bias"),
                     "noisy_nets": sorted(n for n, x in nets.items() if x["type"] == "clock"),
                     "general": "The netlist is authoritative for W, L and finger count m (one finger = one unit of W x L). "
                                "Layout dummies are added to the LVS netlist automatically."},
           "nets": nets, "pdk": {"name": "sky130A", "vdd_V": vdd, "grid_um": C.GRID},
           "source": {"dataset": "sky130-comparators", "id": i, "cell": cell, "kind": bench["kind"], "outputs": bench["outputs"],
                      "sizes_put_on_grid": changed},
           "engine": {"device_models": models, "not_drawn_yet": missing}}
    ai = os.path.join(dst, "agent_input")
    os.makedirs(os.path.join(ai, "images"), exist_ok=True)
    json.dump(out, open(os.path.join(ai, "design.json"), "w"), indent=1)
    open(os.path.join(ai, "schematic.spice"), "w").write(netlist)
    json.dump(constraints(name, lab, devs, nets), open(os.path.join(ai, "constraints.json"), "w"), indent=1)
    imgs = []
    for f, to, kind, title, how in (
            (f"cmp_{i}_schematic.png", "schematic.png", "schematic", "device-level schematic with the sized values",
             "Every device and every wire of the cell. A device named MM3 on the sheet is XMM3 in the netlist (QQ, RR, CC likewise). "
             "The values on the sheet are the sizing run's; design.json has them on the 5 nm grid."),
            (f"cmp_{i}_schematic_labeled.png", "schematic_labelled.png", "schematic", "the same schematic with the layout labels",
             "A coloured outline and a tag (group id and role) on every device, the symmetry axis where the drawing is symmetric, and a "
             "legend with the groups: matching code, dummies, guard ring. The same labels are in the requirement text.")):
        p = os.path.join(ref, "images", f)
        if os.path.exists(p):
            shutil.copy(p, os.path.join(ai, "images", to))
            try:
                from PIL import Image
                size = list(Image.open(p).size)
            except Exception:
                size = None
            imgs.append({"file": to, "kind": kind, "cell": name, "title": f"{name}: {title}", "how_to_read": how,
                         "labels_drawn_on_sheet": "labelled" in to, **({"size_px": size} if size else {})})
    json.dump({"design": name, "images": imgs}, open(os.path.join(ai, "images", "images.json"), "w"), indent=1)
    json.dump(dict(lab.get("eval_spec") or {}, _source=f"sky130-comparators labels (cmp_{i}_layout_labels.json, eval_spec)"),
              open(os.path.join(dst, "layout_eval_spec.json"), "w"), indent=1)
    lg = os.path.join(dst, "layout_guide", "dataset_labels")
    os.makedirs(lg, exist_ok=True)
    for f in os.listdir(os.path.join(ref, "labels")):
        shutil.copy(os.path.join(ref, "labels", f), lg)
    units = sum(d.get("m", 1) for d in devs.values())
    print(f"{i:5d} {name:26s} {len(devs):2d} devices ({units} units) {len(nets):2d} nets {len(pins)} pins; matched pairs {len(pairs)}; "
          f"sizes put on the grid: {len(changed)}; engine cannot draw yet: {missing or 'nothing'}")
    return name, i


def shared(src):
    """The dataset's tools and documents, once, with <id> links to the reference folders."""
    ds = os.path.join(BENCH, "dataset")
    os.makedirs(ds, exist_ok=True)
    if os.path.abspath(src) != os.path.abspath(ds):
        for f in ("tools", "README.md", "LABELS.md", "MANIFEST.txt", "designs.csv", ".gitattributes"):
            p = os.path.join(src, f)
            if os.path.exists(p) and not os.path.exists(os.path.join(ds, f)):
                shutil.move(p, os.path.join(ds, f))
        hc = os.path.join(src, ".cache", "huggingface")       # the download's bookkeeping: stale once the files are moved
        if os.path.isdir(hc):
            shutil.rmtree(hc)
            if not os.listdir(os.path.join(src, ".cache")):
                os.rmdir(os.path.join(src, ".cache"))
    for i, name in NAMES.items():
        ln = os.path.join(ds, str(i))
        if os.path.isdir(os.path.join(EV, "cmp", name, "reference")) and not os.path.lexists(ln):
            os.symlink(os.path.relpath(os.path.join(EV, "cmp", name, "reference"), ds), ln)


def main():
    a = sys.argv[1:]
    src = source_root(a[a.index("--src") + 1] if "--src" in a else None)
    ids = [int(x) for x in a if x.isdigit()] or list(NAMES)
    bad = 0
    for i in ids:
        try:
            one(i, src)
        except Exception as e:
            bad += 1
            print(f"{i}: FAILED {type(e).__name__}: {e}")
    shared(src)
    tool = os.path.join(ROOT, "scripts", "eval_set_tool.py")
    subprocess.call([sys.executable, tool, "index"])
    subprocess.call([sys.executable, tool, "link"])
    idx = json.load(open(os.path.join(EV, "index.json")))
    for r in idx:
        if r["design"] in NAMES.values():
            r["has_reference_layout"] = False
            r["test_data_source"] = "sky130-comparators (Hugging Face dataset), id " + str(next(k for k, v in NAMES.items() if v == r["design"]))
    sys.path.insert(0, os.path.join(ROOT, "scripts"))
    import build_eval_set as B
    B.write_index(EV, idx)
    sys.exit(1 if bad else 0)


if __name__ == "__main__":
    main()
