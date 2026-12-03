#!/usr/bin/env python3
"""Labelled schematics and a layout guide for every PLL: what a layout engineer needs before drawing.

  python3 scripts/layout_guide.py [pll_schober2016 ...]      -> results/layout_guide/<pll>_labelled_schematic.pdf
                                                               results/layout_guide/<pll>_annotated.spice
                                                               results/layout_guide/<pll>_layout_guide.md
Sources: designs/<pll>/hier.json (the netlist as cells, and the designer's notes: role of each cell, device groups such as
differential pairs and mirrors, net classes, guard rings, floorplan) and designs/<pll>/design.json (net classes of the flat
design). What to DO with a group (pattern, dummies, ring, routing) is this project's rule per kind of group (RULE below),
plus what the extracted layouts of this project measured (knowledge/parasitics.json). Needs matplotlib.
"""
import json, os, re, sys, textwrap
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
OUT = os.path.join(ROOT, "results", "layout_guide")

# kind of group -> (label on the schematic, matching / pattern, dummies, protection, placement and routing)
RULE = {
 "diff_pair": ("DIFF PAIR", "match: common centroid (ABBA / BAAB), same orientation, same finger width", "dummy finger at both ends of every row",
               "own guard ring; own well when the body is tied to the tail", "drains and gates routed as mirror images, equal length and layers; nothing switching beside or over them"),
 "current_mirror": ("CURRENT MIRROR", "match: interdigitated in unit fingers (ratio = finger count), reference device in the middle, current in the same direction", "dummy finger at both ends",
                    "guard ring around the mirror", "sources on one wide strap (equal IR drop); gate net short, away from clocks"),
 "cascode": ("CASCODE", "same finger pitch as the device below it, placed directly above it", "dummies only when the device below has them", "inside the ring of its mirror / pair",
             "the node between the two devices is high impedance: abut or one short strap, no routing track"),
 "matched_pair": ("MATCHED PAIR", "match: identical units side by side (mirrored) or interdigitated, same orientation", "dummy finger at both ends", "shared guard ring",
                  "equal wire length, layers and neighbours to both"),
 "matched_switch": ("MATCHED SWITCHES", "match: identical units, interdigitated or mirrored about the output node", "dummy finger at both ends", "shared guard ring",
                    "control signals as an equal-length pair; the switched node short"),
 "matched_bias": ("MATCHED BIAS", "match: unit devices interdigitated", "dummy finger at both ends", "guard ring; away from switching blocks", "bias net short and shielded by distance; sources on one strap"),
 "replica": ("REPLICA", "match to its original: same unit, same orientation, same surroundings, placed next to it", "same dummies as the original", "inside the same guard ring as the original",
             "the same wire load on the replica node as on the original node"),
 "matched_cap": ("MATCHED CAPACITORS", "match: unit capacitors, common centroid", "dummy units around the array (they are shorted capacitors in this flow); NOT on a node of the oscillator",
                 "p+ ring on ground", "top plate (less stray capacitance) on the sensitive node; equal wire to each unit"),
 "cap_bank": ("CAPACITOR BANK", "identical unit capacitors, every member built from the same unit", "dummy units only when the members must match; none on an oscillator node",
              "p+ ring on ground", "each capacitor against the node it hangs on; wire on an oscillator node under about a tenth of the node's device capacitance"),
 "loop_filter": ("LOOP FILTER", "no matching needed; large capacitor as a block of its own", "none", "p+ ring on ground; no clock wire over or beside it",
                 "control node quiet: capacitance to ground harmless, coupling harmful; resistor and small capacitor at the control node"),
 "resistor": ("RESISTOR", "unit stripes of one width and length, serpentine in one direction", "dummy stripe on each side", "p+ ring on ground", "both ends away from clocks; contacts doubled"),
 "ring_stage": ("RING STAGE", "one stage = one cell (N below P, gates on shared poly); stages in ring order, the last next to the first; all stages identical",
                "none on node capacitors; a dummy stage only when the designer asks", "double guard ring around the whole ring (p+ inner, n-well outer)",
                "every ring node the same short wire; supply and control wires wide, several vias (supply path under 0.02 x V / I)"),
 "delay_match": ("DELAY-MATCHED BUFFERS", "identical cells, same orientation", "none", "inside the guard ring of the digital block", "equal wire length and load on the matched branches"),
 "digital": ("DIGITAL", "standard-cell style: one N row, one P row, in signal order", "none", "own guard ring; n-well and substrate taps along the rows (latch-up); away from analog blocks",
             "clock enters at the first stage that uses it; keep clocks off sensitive nets, cross them at right angles"),
 "cross_coupled": ("CROSS-COUPLED PAIR", "match: identical units mirrored about the centre line, or interdigitated", "dummy finger at both ends", "shared guard ring",
                   "the two cross connections equal in length and layers; they are the regenerative nodes: short"),
 "inverter": ("INVERTER / LOGIC STAGE", "no matching; N device below its P device, the common gate on one poly line (one stage cell)", "none", "inside the guard ring of its block",
              "output strap short; input from the side of the previous stage"),
 "current_source": ("CURRENT SOURCE", "match to the mirror that sets its gate voltage when there is one (same unit finger)", "dummy finger at both ends", "guard ring; away from switching blocks",
                    "source on a wide strap to the supply; gate net short and quiet"),
 "sensitive_device": ("SENSITIVE DEVICE", "no matching partner", "dummy at both ends when it sits in a row with others", "own guard ring", "short gate and drain wires, away from clocks and the supply of digital blocks"),
}
DEFAULT = ("GROUP", "see the note", "-", "-", "-")
PAL = ["#4c78a8", "#f58518", "#54a24b", "#b279a2", "#e45756", "#72b7b2", "#9d755d", "#eeca3b", "#ff9da6", "#79706e"]
strip = lambda n: n[1:] if n[:1] in "Xx" else n


def kind_of(ref):
    r = ref.lower()
    return "nfet" if "nfet" in r else "pfet" if "pfet" in r else "cap" if "cap" in r else "res" if "res" in r else "pnp" if "pnp" in r else "sub"


LABELS = None        # --labels <file>: labels in the format of ola/constraints.py (written by the labelling model or by a person)


def rule_of(g):
    """(label, matching, dummies, protection, routing) of a group: its own texts when it carries them, else the rule of its kind."""
    r = RULE.get(g.get("kind"), DEFAULT)
    if any(g.get(k) for k in ("matching", "dummies", "protection", "routing")):
        return (r[0] if g.get("kind") in RULE else str(g.get("kind", "GROUP")).upper().replace("_", " "),
                str(g.get("matching") or "-"), str(g.get("dummies") or "-"), str(g.get("protection") or "-"), str(g.get("routing") or "-"))
    return r


def load(name):
    H = json.load(open(os.path.join(ROOT, "designs", name, "hier.json")))
    D = json.load(open(os.path.join(ROOT, "designs", name, "design.json")))
    cells, guide = H["cells"], H["guide"]
    if LABELS:                                               # every label from the file; the designer's notes are not used
        lab = json.load(open(LABELS))
        info = {}
        for c in cells:
            x = lab.get("cells", {}).get(c, {})
            info[c] = {"role": x.get("description", ""), "class": lab.get("source", ""), "nets": x.get("nets", []), "guard_rings": x.get("guard_rings", []), "instances": [],
                       "groups": [{**g, "devices": [str(d) for d in g.get("devices", [])], "tag": str(g.get("tag", "G")), "kind": str(g.get("kind", "")),
                                   "note": g.get("description", "")} for g in x.get("groups", [])]}

        def walk_(t):
            info[t["cell"]]["instances"].append("/".join(t["path"]) or "top") if t["cell"] in info else None
            for ch in t["children"]:
                walk_(ch)
        walk_(H["tree"])
        guide = {"general": [f"Labels written by: {lab.get('source', '?')} (file {os.path.relpath(LABELS, ROOT)}). The designer's notes were not used for them."],
                 "floorplan": guide.get("floorplan", {}), "cells": {}}
        return H, D, cells, guide, info, H["tree"]["cell"]
    info = {c: {"role": "", "class": "", "groups": [], "nets": [], "guard_rings": [], "instances": []} for c in cells}
    for c, g in guide["cells"].items():
        if c in info:
            info[c].update({k: g.get(k, info[c][k]) for k in ("role", "class", "nets", "guard_rings")})
            info[c]["groups"] = [dict(x) for x in g.get("groups", [])]

    def walk(t):
        if t["cell"] in info:
            info[t["cell"]]["instances"].append("/".join(t["path"]) or "top")
        for ch in t["children"]:
            walk(ch)
    walk(H["tree"])
    # groups written at a higher level with path names (PFD_DFFU_M20) belong on the sheet of the cell that holds the devices
    nodes = []

    def collect(t):
        if t["path"]:
            nodes.append(("_".join(t["path"]) + "_", t["cell"], "/".join(t["path"])))
        for ch in t["children"]:
            collect(ch)
    collect(H["tree"])
    nodes.sort(key=lambda x: -len(x[0]))
    top = H["tree"]["cell"]
    keep = []
    for g in info[top]["groups"]:
        local = {strip(i["name"]) for i in cells[top]["insts"]}
        if all(strip(d) in local for d in g["devices"]):
            keep.append(g)
            continue
        by = {}
        for d in g["devices"]:
            hit = next(((p, c, path) for p, c, path in nodes if strip(d).startswith(p)), None)
            if hit:
                by.setdefault((hit[1], hit[2]), []).append(strip(d)[len(hit[0]):])
        for (c, path), ds in by.items():
            if c in info and not any(x["tag"] == g["tag"] for x in info[c]["groups"]):
                info[c]["groups"].append({**g, "devices": ds, "from": path, "partners": [x for x in g["devices"] if not strip(x).startswith(path.replace("/", "_") + "_")]})
    info[top]["groups"] = keep
    parents = {}
    def par(t):
        for ch in t["children"]:
            parents.setdefault(ch["cell"], []).append(t["cell"])
            par(ch)
    par(H["tree"])
    blocks = guide.get("floorplan", {}).get("blocks", [])
    for c in cells:                                          # what the notes leave unlabelled is read from the netlist
        new = detect(cells[c], {strip(d) for g in info[c]["groups"] for d in g["devices"]})
        ring = len(info[c]["instances"]) >= 3 and any(re.search(r"(?i)vco|cco|ring|osc", p_) for p_ in parents.get(c, []))
        for g in new:
            if ring and g["kind"] == "inverter":
                g["kind"] = "ring_stage"
                g["note"] = f"One stage of the ring ({len(info[c]['instances'])} identical copies). " + g["note"]
        info[c]["groups"] += new
        if not info[c]["role"]:                              # no role written for the cell: the floorplan note of the block that holds it
            pre = [x.replace("/", "_") for x in info[c]["instances"]]
            b = next((b for b in blocks if any(i == p_ or i.startswith(p_ + "_") or p_.startswith(i + "_") or p_ == i for i in b["insts"] for p_ in pre)), None)
            if b:
                info[c]["role"] = f"(floorplan note of block {b['tag']}) {b.get('note', '')}"
    return H, D, cells, guide, info, top


def detect(cd, have):
    """Groups read from the netlist of one cell, for the devices no designer group covers."""
    sup = lambda n: n.upper() in ("VDD", "VSS", "GND", "VREG", "AVDD", "AVSS", "DVDD", "DVSS", "0")
    M = [(strip(i["name"]), kind_of(i["ref"]), i["nodes"], i["params"]) for i in cd["insts"] if strip(i["name"]) not in have]
    fet = [m for m in M if m[1] in ("nfet", "pfet")]
    same = lambda a, b: a[1] == b[1] and a[3].get("w") == b[3].get("w") and a[3].get("l") == b[3].get("l")
    used, out = set(), []

    def add(kind, ds, note):
        out.append({"tag": f"A{len(out) + 1}", "kind": kind, "devices": ds, "note": note + " Found in the netlist; the designer's notes do not list it."})
        used.update(ds)
    for a in fet:
        for b in fet:
            if a[0] < b[0] and same(a, b) and not {a[0], b[0]} & used:
                if a[2][1] == b[2][0] and b[2][1] == a[2][0] and a[2][0] != a[2][1]:
                    add("cross_coupled", [a[0], b[0]], "Each gate on the other's drain.")
                elif a[2][2] == b[2][2] and not sup(a[2][2]) and a[2][1] != b[2][1] and a[2][0] != b[2][0]:
                    add("diff_pair", [a[0], b[0]], f"Common source {a[2][2]}, inputs {a[2][1]} / {b[2][1]}.")
    by = {}
    for m in fet:
        if m[0] not in used:
            by.setdefault((m[1], m[2][1], m[2][2]), []).append(m)
    for (k, g, sr), ms in by.items():
        if len(ms) >= 2 and any(m[2][0] == m[2][1] for m in ms):
            add("current_mirror", [m[0] for m in ms], f"Common gate {g} with a diode-connected device.")
    for n in [m for m in fet if m[1] == "nfet"]:
        for q in [m for m in fet if m[1] == "pfet"]:
            if n[2][1] == q[2][1] and n[2][0] == q[2][0] and not {n[0], q[0]} & used:
                add("inverter", [n[0], q[0]], f"Gate {n[2][1]}, output {n[2][0]}.")
    ports = set(cd["ports"])
    for g in [g for g in out if g["kind"] == "inverter"]:      # devices in series with the inverter (stack, bypass) belong to the same stage
        grew = True
        while grew:
            grew = False
            inner = {n for m in fet if m[0] in g["devices"] for n in (m[2][0], m[2][2]) if n not in ports and not sup(n)}
            for m in fet:
                if m[0] not in used and {m[2][0], m[2][2]} & inner:
                    g["devices"].append(m[0])
                    used.add(m[0])
                    grew = True
        if len(g["devices"]) > 2:
            g["note"] = "Stacked / current-controlled stage: " + g["note"]
    for m in fet:
        if m[0] not in used and sup(m[2][2]) and m[2][0] != m[2][1] and re.match(r"(?i)(v?[np]?b(ias)?\d*|[np]bias\w*|vb[np]?\w*|ib\w*)$", m[2][1]):
            add("current_source", [m[0]], f"Gate on the bias net {m[2][1]}.")
    caps = [m[0] for m in M if m[1] == "cap"]
    res = [m[0] for m in M if m[1] == "res"]
    if caps:
        add("cap_bank", caps, "Capacitors of this cell.")
    if res:
        add("resistor", res, "Resistors of this cell.")
    return out


def labels(cell, info):
    """{device: [(tag, kind, colour index)]} for one cell."""
    out = {}
    for i, g in enumerate(info[cell]["groups"]):
        for d in g["devices"]:
            out.setdefault(strip(d), []).append((g["tag"], g["kind"], i))
    return out


def size(p):
    w, l, m, nf = p.get("w"), p.get("l"), p.get("m", "1"), p.get("nf", "1")
    f = int(float(m)) * int(float(nf))
    return (f"{w}/{l}" if w else f"L={l}" if l else "") + (f" x{f}" if f > 1 else "")


def spice(name, cells, guide, info, top, D):
    L = [f"* {name}: schematic netlist with layout labels (scripts/layout_guide.py). Lines starting with '*' are labels.",
         "* Per group: [TAG KIND] devices | matching | dummies | protection | placement and routing | designer's note", "*"]
    L += ["* GENERAL: " + x for g in guide.get("general", []) for x in textwrap.wrap(g, 150)] + ["*"]
    for c, cd in cells.items():
        I = info[c]
        L += ["*" + "=" * 110, f"* CELL {c}   class: {I['class'] or '-'}   used as: {', '.join(I['instances'][:6]) or '-'}"]
        L += ["* ROLE: " + x for x in textwrap.wrap(I["role"], 150)]
        for g in I["groups"]:
            r = rule_of(g)
            L += [f"* [{g['tag']} {r[0]}] {' '.join(g['devices'])}", f"*    MATCHING:   {r[1]}", f"*    DUMMIES:    {r[2]}", f"*    PROTECTION: {r[3]}", f"*    ROUTING:    {r[4]}"]
            L += ["*    NOTE:       " + x for x in textwrap.wrap(g.get("note", ""), 140)]
        for gr in I["guard_rings"]:
            L.append(f"* [GUARD RING] around {' '.join(gr.get('around', []))}: {gr.get('type', '')}. {gr.get('note', '')}")
        for n in I["nets"]:
            L.append(f"* [NET {n['net']}] {n.get('class', '')}: {n.get('rule', '')}")
        lab = labels(c, info)
        L.append(f".subckt {c} {' '.join(cd['ports'])}")
        for i in cd["insts"]:
            tags = " ".join(f"{t}:{RULE.get(k, DEFAULT)[0]}" for t, k, _ in lab.get(strip(i["name"]), []))
            L.append(f"{i['name']} {' '.join(i['nodes'])} {i['ref']} " + " ".join(f"{k}={v}" for k, v in i["params"].items() if k in ("w", "l", "m", "nf", "mult"))
                     + (f"   $ {tags}" if tags else ""))
        L += [".ends", ""]
    L += ["*" + "=" * 110, "* NETS OF THE WHOLE DESIGN that need care (class: rule)"]
    for n, r in D["nets"].items():
        if r.get("designer_rule") or r.get("sensitive") or r.get("matched_with"):
            L.append(f"* [NET {n}] {r.get('designer_class') or r.get('type')}" + (f", matched with {r['matched_with']}" if r.get("matched_with") else "")
                     + (", SENSITIVE" if r.get("sensitive") else "") + f": {r.get('designer_rule') or r.get('carries', '')}")
    open(os.path.join(OUT, f"{name}_annotated.spice"), "w").write("\n".join(L) + "\n")


def markdown(name, cells, guide, info, top, D, know):
    L = [f"# Layout guide: {name}", "", "Made by `scripts/layout_guide.py` from the designer's notes in `designs/" + name + "/hier.json` and this project's rule per kind of group. "
         f"Labelled schematic: `{name}_labelled_schematic.pdf`; netlist with the same labels: `{name}_annotated.spice`.", "", "## Whole design", ""]
    L += [f"- {g}" for g in guide.get("general", [])]
    fp = guide.get("floorplan", {})
    L += ["", "## Floorplan and signal flow", ""] + [f"- {x}" for x in fp.get("notes", [])]
    L += ["", "| Block | Holds | Placement note |", "|---|---|---|"] + [f"| {b['tag']} | {', '.join(b['insts'][:8])}{' ...' if len(b['insts']) > 8 else ''} | {b.get('note', '')} |" for b in fp.get("blocks", [])]
    L += ["", "## Nets that need care", "", "| Net | Class | Matched with | Rule |", "|---|---|---|---|"]
    for n, r in D["nets"].items():
        if r.get("designer_rule") or r.get("sensitive") or r.get("matched_with"):
            L.append(f"| `{n}` | {r.get('designer_class') or r.get('type')}{' (sensitive)' if r.get('sensitive') else ''} | {r.get('matched_with') or ''} | {r.get('designer_rule') or r.get('carries', '')} |")
    L += ["", "## What each kind of label means for the layout", "", "| Label | Matching and pattern | Dummies | Protection | Placement and routing |", "|---|---|---|---|---|"]
    used = {g["kind"] for c in info for g in info[c]["groups"]}
    L += [f"| {RULE[k][0]} | {RULE[k][1]} | {RULE[k][2]} | {RULE[k][3]} | {RULE[k][4]} |" for k in RULE if k in used]
    if know:
        nb = know["numbers"]
        L += ["", "## Measured on the layouts of this project", "",
              f"- A ring oscillator loses about k r / (1 + k r) of its frequency, r = wire / device capacitance on a ring node, k = {nb['loop_k']}: "
              f"r = {nb['loop_wire_over_device_for_5pct']} costs 5 %, r = {nb.get('loop_wire_over_device_for_10pct')} costs 10 %, r = {nb.get('loop_wire_over_device_for_20pct')} costs 20 %.",
              f"- Routed wire carries about {nb['wire_fF_per_um_dense']} fF/um in dense routing.",
              "- A dummy capacitor on a ring node costs frequency (about 0.8 fF per small unit even when shorted): none there.",
              "- The supply path of the oscillator: resistance from pin to devices x its current under 2 % of the supply."]
        for row in know.get("supply_points", []):
            if name in row["layout"]:
                for s, v in row["supplies"].items():
                    L.append(f"  - measured on `{row['layout']}`: {s} {v['current_mA']} mA, {v['pin_to_devices_ohm_median']} Ohm from pin to devices = {v['drop_pct_of_supply']} % drop; allowed for 2 %: {v['ohm_for_2pct_drop']} Ohm.")
    L += ["", "## Cell by cell", ""]
    for c, cd in cells.items():
        I = info[c]
        nd = sum(1 for i in cd["insts"] if kind_of(i["ref"]) != "sub")
        L += [f"### `{c}` ({I['class'] or '-'}; {nd} devices; used as {', '.join(I['instances'][:5]) or '-'})", "", I["role"], ""]
        if I["groups"]:
            L += ["| Tag | Label | Devices | Matching | Dummies | Protection | Routing | Designer's note |", "|---|---|---|---|---|---|---|---|"]
            for g in I["groups"]:
                r = rule_of(g)
                L.append(f"| {g['tag']} | {r[0]} | {', '.join(g['devices'])} | {r[1]} | {r[2]} | {r[3]} | {r[4]} | {g.get('note', '')} |")
            L.append("")
        L += [f"- Guard ring around {', '.join(gr.get('around', []))}: {gr.get('type', '')}. {gr.get('note', '')}" for gr in I["guard_rings"]]
        L += [f"- Net `{n['net']}` ({n.get('class', '')}): {n.get('rule', '')}" for n in I["nets"]] + [""]
    open(os.path.join(OUT, f"{name}_layout_guide.md"), "w").write("\n".join(L) + "\n")


def pdf(name, cells, guide, info, top, D):
    import matplotlib
    matplotlib.use("Agg")
    matplotlib.rcParams.update({"pdf.fonttype": 42, "font.family": "DejaVu Sans"})
    import matplotlib.pyplot as plt
    from matplotlib.backends.backend_pdf import PdfPages
    from matplotlib.patches import FancyBboxPatch, Rectangle
    INK, MUTED, LINE = "#1a1a1a", "#5f6368", "#c9ced6"
    wrap = lambda s, n: "\n".join(textwrap.wrap(str(s), n)) or ""
    out = os.path.join(OUT, f"{name}_labelled_schematic.pdf")
    with PdfPages(out) as pp:
        # ---- page 1: the blocks in signal order with their placement notes
        fig = plt.figure(figsize=(16, 10))
        fig.text(0.03, 0.965, f"{name}: blocks, signal flow and placement", fontsize=16, fontweight="bold", color=INK, va="top")
        fp = guide.get("floorplan", {})
        y = 0.925
        for x in fp.get("notes", [])[:6]:
            t = wrap(x, 205)
            fig.text(0.03, y, "• " + t, fontsize=8.2, color=INK, va="top")
            y -= 0.017 * (t.count("\n") + 1) + 0.004
        blocks = fp.get("blocks", [])
        ax = fig.add_axes([0.03, 0.03, 0.94, max(0.3, y - 0.05)])
        ax.set_xlim(0, 100); ax.set_ylim(0, 100); ax.axis("off")
        n = max(1, len(blocks)); cols = 3 if n > 4 else 2; rows = -(-n // cols)
        bw, bh = 100 / cols - 2, 100 / rows - 3
        for i, b in enumerate(blocks):
            cx, cy = (i % cols) * (bw + 2), 100 - (i // cols + 1) * (bh + 3) + 3
            ax.add_patch(FancyBboxPatch((cx, cy), bw, bh, boxstyle="round,pad=0.01,rounding_size=1", fc="#f4f7fb", ec=PAL[i % len(PAL)], lw=1.6))
            ax.text(cx + 1, cy + bh - 2, f"{b['tag']}", fontsize=13, fontweight="bold", color=PAL[i % len(PAL)], va="top")
            ax.text(cx + 6, cy + bh - 2.4, wrap(", ".join(b["insts"][:10]) + (" ..." if len(b["insts"]) > 10 else ""), 62 if cols == 3 else 95), fontsize=8.5, fontweight="bold", color=INK, va="top")
            ax.text(cx + 1, cy + bh - 12, wrap(b.get("note", ""), 72 if cols == 3 else 110), fontsize=7.8, color=INK, va="top", linespacing=1.3)
        pp.savefig(fig); plt.close(fig)
        # ---- one page per cell: devices as symbols (P above N), coloured by group, with the labels and what to do
        for c, cd in cells.items():
            I = info[c]
            lab = labels(c, info)
            devs = [(strip(i["name"]), kind_of(i["ref"]), i) for i in cd["insts"]]
            order = {d: k for k, g in enumerate(I["groups"]) for d in map(strip, g["devices"])}
            rowsd = {"pfet": [], "nfet": [], "other": []}
            for d in sorted(devs, key=lambda x: (order.get(x[0], 99), x[0])):
                rowsd[d[1] if d[1] in ("pfet", "nfet") else "other"].append(d)
            fig = plt.figure(figsize=(16, 10))
            fig.text(0.03, 0.972, f"{name} / cell {c}", fontsize=15, fontweight="bold", color=INK, va="top")
            fig.text(0.03, 0.945, wrap(f"[{I['class'] or '-'}]  used as: {', '.join(I['instances'][:8]) or '-'}.  {I['role']}", 215), fontsize=8.3, color=MUTED, va="top")
            ax = fig.add_axes([0.03, 0.44, 0.94, 0.455])
            ax.set_xlim(0, 100); ax.set_ylim(0, 100); ax.axis("off")
            per = max(8, max(len(v) for v in rowsd.values()))
            per = min(per, 16)
            bands = [(k, v[j:j + per]) for k, v in (("pfet", rowsd["pfet"]), ("other", rowsd["other"]), ("nfet", rowsd["nfet"])) for j in range(0, len(v), per)]
            bandh = 100 / max(1, len(bands))
            for bi, (k, row) in enumerate(bands):
                yb = 100 - (bi + 1) * bandh
                ax.text(0, yb + bandh - 1, {"pfet": "PMOS (n-well)", "nfet": "NMOS (substrate)", "other": "passives and sub-cells"}[k], fontsize=7.5, color=MUTED, va="top")
                sw = 100 / per
                for j, (dn, kd, inst) in enumerate(row):
                    x0, w_, h_ = j * sw + 0.6, sw - 1.2, bandh * 0.52
                    y0 = yb + bandh * 0.26
                    gs = lab.get(dn, [])
                    col = PAL[gs[0][2] % len(PAL)] if gs else "#9aa0a6"
                    ax.add_patch(Rectangle((x0, y0), w_, h_, fc=col + "30" if gs else "#f3f4f6", ec=col, lw=1.6 if gs else 0.8))
                    nd = inst["nodes"]
                    ringed = {strip(x) for gr in I["guard_rings"] for x in gr.get("around", [])}
                    rl = [RULE.get(k_, DEFAULT) for _, k_, _ in gs]
                    badge = " · ".join(b_ for b_, on in (("MATCH", any(r_[1].startswith("match") for r_ in rl)),
                                                          ("DUMMIES", any(r_[2] and not r_[2].startswith(("none", "-")) for r_ in rl)),
                                                          ("GUARD RING", dn in ringed or any("guard ring" in r_[3] and "inside" not in r_[3] for r_ in rl))) if on)
                    if kd in ("nfet", "pfet"):                 # a small transistor symbol in the middle of the box
                        cx, cy, u, v = x0 + w_ * 0.5, y0 + h_ * 0.5, w_ * 0.09, h_ * 0.16
                        for xs_, ys_ in (((cx - u, cx - u), (cy - v, cy + v)), ((cx - 0.4 * u, cx - 0.4 * u), (cy - v, cy + v)), ((cx - 2.6 * u, cx - u), (cy, cy)),
                                         ((cx - 0.4 * u, cx + u), (cy + 0.7 * v, cy + 0.7 * v)), ((cx + u, cx + u), (cy + 0.7 * v, cy + 2.0 * v)),
                                         ((cx - 0.4 * u, cx + u), (cy - 0.7 * v, cy - 0.7 * v)), ((cx + u, cx + u), (cy - 0.7 * v, cy - 2.0 * v))):
                            ax.plot(xs_, ys_, color=INK, lw=0.9, solid_capstyle="butt")
                        if kd == "pfet":
                            ax.plot([cx - 1.35 * u], [cy], marker="o", ms=3.2, mfc="white", mec=INK, mew=0.8)
                    if kd in ("nfet", "pfet"):
                        dnet, gnet, snet, bnet = nd[:4]
                        topn, botn = (snet, dnet) if kd == "pfet" else (dnet, snet)
                        ax.text(x0 + w_ / 2, y0 + h_ - 0.8, ("S " if kd == "pfet" else "D ") + topn, ha="center", va="top", fontsize=6.2, color=INK)
                        ax.text(x0 + w_ / 2, y0 + 0.8, ("D " if kd == "pfet" else "S ") + botn, ha="center", va="bottom", fontsize=6.2, color=INK)
                        ax.text(x0 + 0.4, y0 + h_ / 2, "G " + gnet, ha="left", va="center", fontsize=6.2, color=INK, rotation=0)
                        body = "" if bnet in ("VDD", "VSS") else f"B {bnet}"
                    else:
                        ax.text(x0 + w_ / 2, y0 + h_ / 2, "\n".join(nd[:6]), ha="center", va="center", fontsize=6.0, color=INK)
                        body = ""
                    ax.text(x0 + w_ / 2, y0 + h_ + 0.6, dn, ha="center", va="bottom", fontsize=7.6, fontweight="bold", color=INK)
                    ax.text(x0 + w_ / 2, y0 - 0.6, (size(inst["params"]) if kd != "sub" else inst["ref"]) + (f"  {body}" if body else ""), ha="center", va="top", fontsize=5.8, color=MUTED)
                    if gs:
                        ax.text(x0 + w_ - 0.3, y0 + h_ / 2, "\n".join(t for t, _, _ in gs), ha="right", va="center", fontsize=6.6, fontweight="bold", color=col)
                        ax.text(x0 + w_ / 2, y0 - 2.6, "\n".join(RULE.get(k_, DEFAULT)[0] for _, k_, _ in gs[:2]) + (f"\n{badge}" if badge else ""), ha="center", va="top",
                                fontsize=5.6, fontweight="bold", color=col, linespacing=1.15)
            # the labels: one line block per group
            yl, x_l = 0.415, 0.03
            fig.text(x_l, yl, "Label   devices   →   matching  |  dummies  |  protection  |  placement and routing  |  designer's note", fontsize=8.2, fontweight="bold", color=INK, va="top")
            yl -= 0.022
            for gi, g in enumerate(I["groups"]):
                r = rule_of(g)
                col = PAL[gi % len(PAL)]
                head = f"{g['tag']}  {r[0]}:  {', '.join(g['devices'])}" + (f"   (with {', '.join(map(str, g['partners'][:6]))})" if g.get("partners") else "")
                bodyt = wrap(f"Matching: {r[1]}.  Dummies: {r[2]}.  Protection: {r[3]}.  Routing: {r[4]}.  Note: {g.get('note', '')}", 235)
                need = 0.0165 + 0.0122 * (bodyt.count("\n") + 1) + 0.004
                if yl - need < 0.02:
                    fig.text(x_l, yl, "... more groups: see the layout guide (.md)", fontsize=7.5, color=MUTED, va="top")
                    break
                fig.patches.append(Rectangle((x_l, yl - 0.012), 0.008, 0.011, transform=fig.transFigure, fc=col, ec=col))
                fig.text(x_l + 0.012, yl, head, fontsize=8.0, fontweight="bold", color=col, va="top")
                fig.text(x_l + 0.012, yl - 0.0165, bodyt, fontsize=6.9, color=INK, va="top", linespacing=1.25)
                yl -= need
            extra = [f"Guard ring around {', '.join(gr.get('around', []))}: {gr.get('type', '')}. {gr.get('note', '')}" for gr in I["guard_rings"]] + \
                    [f"Net {n['net']} ({n.get('class', '')}): {n.get('rule', '')}" for n in I["nets"]]
            for e in extra:
                t = wrap("▪ " + e, 235)
                need = 0.0122 * (t.count("\n") + 1) + 0.003
                if yl - need < 0.015:
                    break
                fig.text(x_l, yl, t, fontsize=6.9, color=INK, va="top", linespacing=1.25)
                yl -= need
            pp.savefig(fig); plt.close(fig)
    return out


def main():
    global LABELS, OUT
    if "--labels" in sys.argv:
        i = sys.argv.index("--labels")
        LABELS = os.path.abspath(sys.argv[i + 1])
        OUT = os.path.join(ROOT, "results", "layout_guide_model", os.path.basename(os.path.dirname(LABELS)))
        del sys.argv[i:i + 2]
    os.makedirs(OUT, exist_ok=True)
    names = sys.argv[1:] or sorted(d for d in os.listdir(os.path.join(ROOT, "designs")) if d.startswith("pll_"))
    kf = os.path.join(ROOT, "knowledge", "parasitics.json")
    know = json.load(open(kf)) if os.path.exists(kf) else None
    for name in names:
        H, D, cells, guide, info, top = load(name)
        spice(name, cells, guide, info, top, D)
        markdown(name, cells, guide, info, top, D, know)
        f = pdf(name, cells, guide, info, top, D)
        ng = sum(len(info[c]["groups"]) for c in info)
        print(f"{name}: {len(cells)} cells, {ng} labelled groups -> {os.path.relpath(f, ROOT)} ({os.path.getsize(f) / 1e3:.0f} kB), _annotated.spice, _layout_guide.md")


if __name__ == "__main__":
    main()
