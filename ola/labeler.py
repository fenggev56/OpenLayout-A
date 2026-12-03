"""Schematic labels written by the model: for every cell of a design, which devices form a differential pair, a mirror, a
ring stage ..., what must match, where dummies and guard rings go, which nets are sensitive or matched, and why.

The model sees the netlist of the cell and where it is used, nothing else (not the designer's notes). Its answer is JSON in
the format of ola/constraints.py, so it can be given straight back to the flow as constraints, or drawn by
scripts/layout_guide.py --labels. scores.json compares each answer with the designer's labels (which the model never sees).
"""
import json, os, re, time

from . import config as C

KINDS = ["diff_pair", "current_mirror", "cascode", "cross_coupled", "matched_pair", "matched_switch", "matched_bias", "replica", "matched_cap", "cap_bank",
         "loop_filter", "resistor", "ring_stage", "inverter", "delay_match", "digital", "current_source", "sensitive_device"]
SYSTEM = """You are an analog layout engineer. You read the schematic netlist of ONE cell and label it for the people (and tools) that will draw its layout.

Answer with one JSON object and nothing else:
{"description": "what the cell does and what its layout must take care of (2 sentences)",
 "groups": [{"tag": "DP1", "kind": "<one of: KINDS>", "devices": ["M1", "M2"], "match": true or false,
             "matching": "pattern, e.g. common centroid ABBA / interdigitated / none", "dummies": "where dummy devices go, or none",
             "protection": "guard ring, own well, shielding, or none", "routing": "what the wires of this group need",
             "description": "why: what goes wrong in the circuit if this is done badly"}],
 "nets": [{"net": "<net>", "class": "sensitive | clock | bias | supply | signal", "matched_with": "<net> or null", "rule": "how to route it"}],
 "guard_rings": [{"around": ["M1", "M2"], "type": "p+ ring to VSS / n-well ring to VDD / own n-well ...", "note": "why"}]}

Rules:
- Use only device and net names that appear in the netlist. Every transistor, capacitor and resistor belongs to exactly one group.
- A group holds devices that are laid out together. Devices that must match are in one group with "match": true.
- Decide from the connections: a common source that is not a supply with two different gates is a differential pair; a common gate with one
  diode-connected device is a current mirror; gates on each other's drains are cross-coupled; an N and a P device with the same gate and drain
  are an inverter; a cell that is one stage of a ring oscillator is a ring_stage.
- List only the nets that need care (sensitive, clocks, bias, matched pairs), not every net.
""".replace("KINDS", " | ".join(KINDS))
strip = lambda n: n[1:] if n[:1] in "Xx" else n
SAME = {"matched_switch": "matched_pair", "cross_coupled": "matched_pair", "matched_bias": "current_mirror", "inverter": "digital", "delay_match": "digital",
        "current_source": "current_mirror", "matched_cap": "cap_bank", "loop_filter": "cap_bank", "sensitive_device": "other", "cascode": "current_mirror", "replica": "current_mirror"}


def cell_text(name, hier, cell):
    cd = hier["cells"][cell]
    used = []

    def walk(t):
        if t["cell"] == cell:
            used.append("/".join(t["path"]) or "top")
        for ch in t["children"]:
            walk(ch)
    walk(hier["tree"])
    L = [f"Design {name}, cell `{cell}`, used {len(used)} time(s): {', '.join(used[:8])}.", f"Ports: {' '.join(cd['ports'])}", "Devices (name: type, drain gate source body | or its nets; size):"]
    for i in cd["insts"]:
        r, p = i["ref"].replace("sky130_fd_pr__", ""), i["params"]
        sz = " ".join(f"{k}={p[k]}" for k in ("w", "l", "m", "nf") if k in p and not (k in ("m", "nf") and str(p[k]) == "1"))
        L.append(f"  {strip(i['name'])}: {r}  {' '.join(i['nodes'])}  {sz}".rstrip())
    return "\n".join(L)


def parse(txt):
    m = re.search(r"\{.*\}", txt or "", re.S)
    if not m:
        return None
    try:
        j = json.loads(m.group(0))
    except Exception:
        return None
    if not isinstance(j, dict) or not isinstance(j.get("groups", []), list):
        return None
    j["groups"] = [g for g in j.get("groups", []) if isinstance(g, dict) and isinstance(g.get("devices"), list)]
    for k in ("nets", "guard_rings"):
        j[k] = [x for x in (j.get(k) or []) if isinstance(x, dict)]
    return j


def reference(hier, cell):
    """The designer's labels of a cell (hier.json guide), or None. Used for scoring only: the model never sees them."""
    g = (hier.get("guide", {}).get("cells") or {}).get(cell)
    if not g or not (g.get("groups") or g.get("nets")):
        return None
    return {"groups": [{k: x.get(k) for k in ("tag", "kind", "devices", "note")} for x in g.get("groups", [])], "nets": g.get("nets", []), "guard_rings": g.get("guard_rings", [])}


def score(lab, ref, cd):
    """How the model's labels agree with the designer's: over the designer's groups, the share whose devices the model also put
    into one group (grouping) and of those the share with the same kind (kind); the share of the designer's nets the model
    lists (nets) with the same class (net_class); and whether every device is in exactly one group and all names exist."""
    if lab is None:
        return {"valid": False}
    names = {strip(i["name"]) for i in cd["insts"]}
    prim = {strip(i["name"]) for i in cd["insts"] if i["ref"].startswith("sky130")}
    of = {}
    for k, g in enumerate(lab["groups"]):
        for d in g["devices"]:
            of.setdefault(strip(str(d)), []).append(k)
    out = {"valid": True, "unknown_names": sorted(set(of) - names)[:6], "devices_labelled": round(len(set(of) & prim) / max(1, len(prim)), 2),
           "devices_in_two_groups": sum(1 for v in of.values() if len(v) > 1)}
    if ref:
        norm = lambda k: SAME.get(k, k)
        grp = kind = 0
        rg = [g for g in ref["groups"] if all(strip(x) in names for x in g["devices"])]
        for g in rg:
            ks = [of.get(strip(x), [None])[0] for x in g["devices"]]
            if ks[0] is not None and len(set(ks)) == 1:
                grp += 1
                kind += norm(lab["groups"][ks[0]].get("kind")) == norm(g["kind"])
        mn = {str(n.get("net")): str(n.get("class", "")).lower() for n in lab["nets"]}
        rn = [n for n in ref["nets"] if n.get("net")]
        hit = [n for n in rn if n["net"] in mn]
        out.update(reference_groups=len(rg), grouping=round(grp / len(rg), 2) if rg else None, kind=round(kind / grp, 2) if grp else None,
                   reference_nets=len(rn), nets=round(len(hit) / len(rn), 2) if rn else None,
                   net_class=round(sum(mn[n["net"]] == str(n.get("class", "")).lower() for n in hit) / len(hit), 2) if hit else None)
    return out


def label_design(name, llm, out_dir, cells=None, log=print):
    """Label every cell of an imported hierarchical design. -> the labels (constraints format); files in out_dir; training records."""
    from . import llm as LM
    hier = json.load(open(os.path.join(C.DESIGNS_DIR, name, "hier.json")))
    os.makedirs(out_dir, exist_ok=True)
    cons = {"design": name, "source": f"labelling model {C.MODEL_NAME}", "cells": {}}
    rows = []
    for cell, cd in hier["cells"].items():
        if cells and cell not in cells:
            continue
        user = cell_text(name, hier, cell)
        t0, raw, lab, tries = time.time(), "", None, 0
        while lab is None and tries < 2:
            tries += 1
            try:
                reply, usage, _ = llm.chat([{"role": "system", "content": SYSTEM}, {"role": "user", "content": user + ("" if tries == 1 else "\n\nAnswer with the JSON object only.")}])
                raw = reply.get("content") or ""
            except Exception as e:
                raw = f"ERROR {e!r}"[:300]
                break
            lab = parse(raw)
        ref = reference(hier, cell)
        sc = score(lab, ref, cd)
        if lab:
            cons["cells"][cell] = lab
        rows.append({"cell": cell, "devices": len(cd["insts"]), "groups": len(lab["groups"]) if lab else None, **sc})
        log(f"  {cell}: " + json.dumps({k: v for k, v in rows[-1].items() if k != 'cell'}))
    json.dump(cons, open(os.path.join(out_dir, "labels.json"), "w"), indent=1)
    json.dump({"design": name, "model": C.MODEL_NAME, "cells": rows, "llm": LM.status()}, open(os.path.join(out_dir, "scores.json"), "w"), indent=1)
    return cons, rows
