#!/usr/bin/env python3
"""Import the LDO, DAC, ADC and bandgap designs of Test_data/sky130-analog-designs into designs/<name>/.

  $OLA_PY scripts/import_sky130_designs.py [design ...]        (names as in scripts/ann_tools.py: ldo_leung2004, dac_wu2008, bgr_B21, ...)

Per design: design.json (flat top level), hier.json (cells, instance tree, the designer's layout labels the agents may read),
schematic.spice (flat), original.spice (hierarchical, canonical), and images/ (the schematic sheets of the dataset). The layout
labels come from <label folder>/annotations.json (scripts/ann_tools.py); without that file a design is imported without labels.
The same importer as the PLLs (ola/hier.py), with the devices these designs add: vertical PNP, 5 V MOS (g5v0d10v5), diffusion
resistor, parallel resistor units. "engine" in design.json says which of its device models the layout engine cannot draw yet.
"""
import json, math, os, re, shutil, sys
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from ola import config as C, design as DS, hier as H
import ann_tools as A

# what the engine draws today (ola/flow): 1.8 V MOS incl. low-Vt, 0.35 um high / xhigh poly resistor, MIM m3, the 3.4 um PNP
DRAWN = ("nfet_01v8", "pfet_01v8", "nfet_g5v0d10v5", "pfet_g5v0d10v5", "res_high_po_", "res_xhigh_po_", "cap_mim_m3_1", "pnp_05v5_W3p40L3p40")
EXTRA = {"nfet_g5v0d10v5": "nfet", "pfet_g5v0d10v5": "pfet", "res_generic_pd": "res", "res_generic_nd": "res", "pnp_05v5": "pnp"}
VDD = {"ldo_leung2004": 1.8, "ldo_yan2008": 1.5, "ldo_rinconmora1998": 1.8, "dac_chin1994": 1.8, "dac_wu2008": 1.8, "dac_deveugele2006": 1.8,
       "bgr_B22": 3.3, "bgr_B16": 3.3, "bgr_B21": 1.2, "adc_vanelzakker2010": 1.0, "adc_prefasi2009": 1.8, "adc_ryu2007": 1.8}
TITLE = {"ldo_leung2004": "LDO, Leung, Mok & Lau ISCAS 2004: two-stage, double pole-zero cancellation (1.8 V -> 1.6 V, 100 mA)",
         "ldo_yan2008": "LDO, Yan et al. ISCAS 2008: capacitor-multiplier compensation (1.5 V -> 1.2 V, 200 mA)",
         "ldo_rinconmora1998": "LDO, Rincon-Mora & Allen JSSC 1998: current-efficient buffer (1.8 V -> 1.5 V, 50 mA)",
         "dac_chin1994": "DAC, Chin & Wu JSSC 1994: 10 b 125 MHz, Vth-compensated master / slave current array",
         "dac_wu2008": "DAC, Wu, Palmers & Steyaert JSSC 2008: 6 b 3 GS/s binary-weighted, pseudo-segmented drivers",
         "dac_deveugele2006": "DAC, Deveugele & Steyaert JSSC 2006: 10 b 250 MS/s binary-weighted / pseudo-segmented current steering",
         "bgr_B22": "Bandgap, Buck et al. JSSC 2002: CMOS bandgap without resistors (3.3 V)",
         "bgr_B16": "Bandgap, Leung, Mok & Leung JSSC 2003: curvature-compensated (3.3 V)",
         "bgr_B21": "Bandgap, Banba et al. JSSC 1999: sub-1-V current-mode bandgap (1.2 V)",
         "adc_vanelzakker2010": "ADC, van Elzakker et al. JSSC 2010: 10 b 1 MS/s asynchronous charge-redistribution SAR",
         "adc_prefasi2009": "ADC, Prefasi et al. 2009: 3rd-order continuous-time delta-sigma",
         "adc_ryu2007": "ADC, Ryu et al. 2007: 10 b pipeline"}
SHEETS = {"ldo": "ldo/paper_designs/{p}/png", "dac": "dac/paper_designs/{p}/png", "adc": "adc_sizing/paper_designs/{p}/png", "bandgap": "bandgap/sizing/02_designs/{p}"}


def device(inst):
    """ola.hier._device plus PNP, 5 V MOS, diffusion resistor and parallel resistor units."""
    model, nodes, kv = inst["ref"], inst["nodes"], inst["params"]
    typ = next((v for k, v in list(DS.MODELS.items()) + list(EXTRA.items()) if k in model), None)
    if typ is None:
        raise ValueError(f"unsupported device model {model}")
    if typ in ("nfet", "pfet", "cap"):
        if any(k in model for k in DS.MODELS):
            return H_device(inst)
        w, m, nf = float(kv["w"]), int(float(kv.get("m", 1)) * float(kv.get("mult", 1)) if "mult" in kv and kv.get("mult") != kv.get("m") else float(kv.get("m", 1))), int(float(kv.get("nf", 1)))
        if nf != 1:
            w, m = w / nf, m * nf
        d = {"type": typ, "model": model}
        if w > H.MAX_UNIT_W + 1e-9:
            n = math.ceil(w / H.MAX_UNIT_W - 1e-9)
            d["split_from"] = {"w": w, "m": m}
            w, m = round(w / n, 3), m * n
        d.update(D=nodes[0], G=nodes[1], S=nodes[2], B=nodes[3], w=w, l=float(kv["l"]), m=m)
        return d
    if typ == "pnp":
        return {"type": "pnp", "model": model, "C": nodes[0], "B": nodes[1], "E": nodes[2], "m": int(float(kv.get("m", 1)))}
    d = {"type": "res", "model": model, "A": nodes[0], "B_": nodes[1], "SUB": nodes[2], "l": float(kv["l"]), "m": 1}
    if "w" in kv:
        d["w"] = float(kv["w"])
    return d


H_device = H._device
H._device = device
_same0 = H._same_unit
H._same_unit = lambda a, b: a["type"] == b["type"] == "pnp" and a["model"] == b["model"] if "pnp" in (a["type"], b["type"]) else _same0(a, b)
_flat0 = H.flat_netlist


def flat_netlist(name, pins, devs):
    L = _flat0(name, pins, {n: d for n, d in devs.items() if d["type"] != "pnp"}).rstrip().splitlines()[:-1]
    L += [f"{n} {d['C']} {d['B']} {d['E']} {d['model']} m={d['m']}" for n, d in devs.items() if d["type"] == "pnp"]
    return "\n".join(L) + "\n.ends\n"


def parallel_units(text):
    """A poly resistor with m / mult = k is k stripes in parallel: written as k devices (name + p1 .. pk), so that the layout
    draws k stripes and LVS compares k with k. Returns (netlist, {name without X: [new names]})."""
    out, par = [], {}
    for l in text.replace("\n+", " ").splitlines():
        t = l.split()
        if t and t[0][:1] in "Xx" and any("__res_" in w for w in t):
            kv = {a.lower(): b for a, b in (w.split("=", 1) for w in t[1:] if "=" in w)}
            k = int(max(float(kv.get("mult", 1)), float(kv.get("m", 1))))
            if k > 1:
                rest = " ".join(w for w in t[1:] if w.split("=")[0].lower() not in ("m", "mult"))
                par[t[0][1:]] = [f"{t[0][1:]}p{i}" for i in range(1, k + 1)]
                out += [f"{t[0]}p{i} {rest} mult=1 m=1" for i in range(1, k + 1)]
                continue
        out.append(l)
    return "\n".join(out) + "\n", par


def images(name, fam, paper, dst, cells, top):
    """The schematic sheets of the dataset as the design's pictures (top sheet first), longer side at most 2400 px."""
    src = os.path.join(A.SRC, SHEETS[fam].format(p=paper))
    out = os.path.join(dst, "images")
    shutil.rmtree(out, ignore_errors=True)
    if not os.path.isdir(src):
        return 0
    pngs = sorted(f for f in os.listdir(src) if f.endswith(".png"))
    order = [f for f in pngs if os.path.splitext(f)[0] in (top, paper, name)] + [f for f in pngs if os.path.splitext(f)[0] not in (top, paper, name)]
    if not order:
        return 0
    os.makedirs(out)
    recs = []
    try:
        from PIL import Image
        Image.MAX_IMAGE_PIXELS = None
    except ImportError:
        Image = None
    for f in order:
        cell = os.path.splitext(f)[0]
        if Image:
            im = Image.open(os.path.join(src, f)).convert("RGB")
            k = 2400 / max(im.size)
            if k < 1:
                im = im.resize((round(im.size[0] * k), round(im.size[1] * k)))
            im.save(os.path.join(out, f), optimize=True)
            size = list(im.size)
        else:
            shutil.copy(os.path.join(src, f), os.path.join(out, f))
            size = None
        recs.append({"file": f, "kind": "schematic", "cell": cell if cell in cells else top,
                     "title": f"{name}: schematic sheet of cell {cell}" if cell in cells else f"{name}: {cell}",
                     "how_to_read": "The dataset's own schematic sheet of this cell (xschem): every device with its W / L / m and every net name. No layout labels are drawn on it; the labels are in the task text.",
                     "labels_drawn_on_sheet": False, **({"size_px": size} if size else {})})
    json.dump({"design": name, "images": recs}, open(os.path.join(out, "images.json"), "w"), indent=1)
    return len(recs)


def one(name):
    fam, src, lab = A.DESIGNS[name]
    paper = name.split("_", 1)[1]
    text, par = parallel_units(open(A.netlist_path(name)).read())
    cells, top = H.parse_hier(text)
    devs, tree = H.flatten(cells, top)
    pins = cells[top]["ports"]
    low = {}
    for n in {n for d in devs.values() for n in DS.terminals(d).values()} | set(pins):
        if low.setdefault(n.lower(), n) != n:
            raise ValueError(f"flat net names clash: {n} / {low[n.lower()]}")
    ann_p = os.path.join(A.label_dir(name), "annotations.json")
    ann = json.load(open(ann_p)) if os.path.exists(ann_p) else None
    if ann and par:                                       # a label on a resistor of k parallel units is a label on its k devices
        for cell in ann.get("cells", {}).values():
            for g in cell.get("groups", []) + cell.get("guard_rings", []):
                for key in ("devices", "around"):
                    if key in g:
                        g[key] = [y for x in g[key] for y in par.get(x, [x])]
    guide = H.guide_for_agents(ann) if ann else {"general": [], "cells": {}, "floorplan": {"blocks": [], "notes": []}}
    groups = []                                           # the labelled matching groups, per instance of their cell, in flat names
    for node in H._nodes(tree):
        pre = "_".join(node["path"])
        for grp in guide["cells"].get(node["cell"], {}).get("groups", []):
            if grp["kind"] in H.MATCH_KINDS:
                groups.append(["X" + (pre + "_" if pre else "") + x for x in grp["devices"]])
    refit = H.common_units(devs, groups)
    pairs, npairs, cls, rules = H.notes_from_guide(guide, devs, tree, top)
    derived = DS.mirror_pairs(devs, pairs)
    matching = pairs + derived
    nets, net_pairs = H._classify(pins, devs, matching, npairs, cls, rules)
    netlist = flat_netlist(name, pins, devs)
    models = sorted({d["model"].replace("sky130_fd_pr__", "") for d in devs.values()})
    missing = [m for m in models if not any(m.startswith(k) for k in DRAWN)]
    role = guide["cells"].get(top, {}).get("role", "")
    out = {"name": name, "level": fam, "category": paper, "title": TITLE[name], "description": role, "sizing": "",
           "requirement": {"text": " ".join(guide["general"]), "targets": {}}, "pins": pins, "netlist": netlist, "devices": devs,
           "notes": H._notes(matching, derived, nets, net_pairs), "nets": nets,
           "pdk": {"name": "sky130A", "vdd_V": VDD[name], "grid_um": C.GRID},
           "source": {"dataset": "Test_data/sky130-analog-designs", "netlist": os.path.relpath(A.netlist_path(name), A.SRC), "labels": os.path.join(lab, "annotations.json") if ann else None},
           "engine": {"device_models": models, "not_drawn_yet": missing}}
    try:                                                  # the nets that carry load current (rules RT-24 / RT-25, strap_net)
        from add_net_currents import currents_for
        cur = currents_for(name, devs)
        if cur:
            out["notes"]["net_currents_mA"] = cur
    except Exception as e:
        print(f"{name}: load currents not added ({e})")
    dst = os.path.join(C.DESIGNS_DIR, name)
    os.makedirs(dst, exist_ok=True)
    json.dump(out, open(os.path.join(dst, "design.json"), "w"), indent=1)
    open(os.path.join(dst, "schematic.spice"), "w").write(netlist)
    open(os.path.join(dst, "original.spice"), "w").write(text)
    json.dump({"design": name, "source": {"topology": paper, "variant": "base", "family": fam}, "top": top, "cells": cells, "tree": tree, "guide": guide,
               "split_devices": {n: d["split_from"] for n, d in devs.items() if "split_from" in d}}, open(os.path.join(dst, "hier.json"), "w"), indent=1)
    n_img = images(name, fam, paper, dst, cells, top)
    units = sum(d.get("m", 1) for d in devs.values())
    print(f"{name}: {len(cells)} cells, {len(devs)} devices ({units} fingers / units), {len(out['nets'])} nets, {len(matching)} matched pairs "
          f"({len(pairs)} from the labels), {len(net_pairs)} matched net pairs, {len(out['notes']['sensitive_nets'])} sensitive nets, {n_img} pictures; "
          f"labels: {'yes' if ann else 'NONE'}; engine cannot draw yet: {missing or 'nothing'}"
          + (f"; one finger width for {len(refit)} devices of matched groups: {dict(list(refit.items())[:6])}" if refit else ""))
    return out


if __name__ == "__main__":
    bad = 0
    for n in sys.argv[1:] or list(A.DESIGNS):
        try:
            one(n)
        except Exception as e:
            bad += 1
            print(f"{n}: FAILED {type(e).__name__}: {e}")
    try:                                                  # hierarchical designs: the pictures of the STRUCTURE instead of the label-only top sheet
        import prepare_arch_images as PA
        for n in sys.argv[1:] or list(A.DESIGNS):
            print(PA.one(n))
    except Exception as e:
        print(f"architecture pictures not prepared ({e!r}); run scripts/prepare_arch_images.py")
    sys.exit(1 if bad else 0)
