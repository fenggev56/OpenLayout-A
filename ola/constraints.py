"""Layout constraints from outside: schematic labels (matching, dummies, protection, net matching, descriptions) as one JSON file.

The same file format is written by a person, by another tool, or by the labelling model (ola/labeler.py), and read by the flow:
`designs/<design>/constraints.json`, or the file / folder named in $OLA_CONSTRAINTS (a folder holds <design>.json). When it is
there, every run of that design obeys it: the groups become matching groups of the design (the rules on matched devices, their
dummies and their symmetry then apply to them), net pairs become matched nets, net classes are set, and all texts are part of
the task the agents read.

{ "design": "pll_x", "source": "who wrote it",
  "description": "free text for the whole design",
  "cells": { "<cell or 'top'>": {
      "description": "what the cell does and what its layout must take care of",
      "groups": [ {"tag": "DP1", "kind": "diff_pair", "devices": ["M1", "M2"], "match": true,
                   "matching": "common centroid ABBA", "dummies": "one finger at both ends", "protection": "own guard ring",
                   "routing": "drains symmetric", "description": "input pair: offset is ..."} ],
      "nets": [ {"net": "INP", "class": "sensitive", "matched_with": "INN", "rule": "shielded, symmetric"} ],
      "guard_rings": [ {"around": ["M1", "M2"], "type": "p+ ring to VSS", "note": "..."} ] } } }
Device and net names of a cell are local; the flow maps them onto every instance of the cell (X<path>_<device>). A flat design
uses one cell entry named like the design or "top".
"""
import json, os, re

from . import config as C

MATCHED = {"diff_pair", "current_mirror", "matched_pair", "matched_switch", "matched_bias", "replica", "matched_cap", "cross_coupled", "delay_match"}
CLASSES = {"sensitive", "clock", "bias", "supply", "signal", "noisy"}


def wants(v, words=None):
    """Does a label ask for it? true / "yes" / a text that does not start with none / no / "-"; with `words`, a text that names one."""
    if isinstance(v, bool) or v is None:
        return bool(v)
    t = str(v).strip().lower()
    if not t or t in ("-", "no", "none", "false") or t.startswith(("none", "no ", "not ", "n/a")):
        return False
    return any(w in t for w in words) if words else True


def find(name):
    """The constraint file of a design: JSON, or a labelled netlist (.spice / .sp / .cir: labels in comment lines, see from_netlist)."""
    env = os.environ.get("OLA_CONSTRAINTS")
    here = [os.path.join(C.DESIGNS_DIR, name, "constraints" + e) for e in (".json", ".spice", ".sp", ".cir")]
    there = ([os.path.join(env, name + e) for e in (".json", ".spice", ".sp", ".cir")] if os.path.isdir(env) else [env]) if env else []
    return next((p for p in there + here if p and os.path.isfile(p)), None)


def read(path):
    return json.load(open(path)) if path.endswith(".json") else from_netlist(path)


def from_netlist(path):
    """A schematic netlist with labels in comment lines -> constraints. The labels (the form scripts/layout_guide.py writes):
        * CELL <name>                                    (or the labels stand directly above / inside `.subckt <name>`)
        * DESCRIPTION: free text                         (also `* ROLE:`)
        * [DP1 DIFF PAIR] M1 M2                          a group: tag, kind, devices
        *    MATCHING: ...   DUMMIES: ...   PROTECTION: ...   ROUTING: ...   NOTE: ...
        * [GUARD RING] around M1 M2: p+ ring to VSS. why
        * [NET INP] sensitive, matched with INN: shield it
    Any other comment line of a cell is kept as description, so plain sentences reach the agents too."""
    import re
    cons, cell, g = {"design": os.path.basename(path).split(".")[0], "source": f"labelled netlist {os.path.basename(path)}", "cells": {}}, None, None
    cur = lambda: cons["cells"].setdefault(cell or "top", {"description": "", "groups": [], "nets": [], "guard_rings": []})
    for raw in open(path):
        l = raw.rstrip("\n")
        m = re.match(r"\.subckt\s+(\S+)", l, re.I)
        if m:
            cell, g = m.group(1), None
            cur()
            continue
        if re.match(r"\.ends", l, re.I):
            cell, g = None, None
            continue
        if not l.startswith("*"):
            continue
        t = l[1:].strip()
        m = re.match(r"CELL\s+(\S+)", t)
        if m:
            cell, g = m.group(1), None
            cur()
            continue
        m = re.match(r"\[GUARD RING\]\s*(?:around)?\s*([^:]*):?\s*(.*)", t, re.I)
        if m:
            cur()["guard_rings"].append({"around": m.group(1).replace(",", " ").split(), "type": m.group(2).split(".")[0].strip(), "note": m.group(2)})
            continue
        m = re.match(r"\[NET\s+(\S+)\]\s*(.*)", t, re.I)
        if m:
            head, _, rule = m.group(2).partition(":")
            mw = re.search(r"matched with\s+([\w.<>\[\]]+)", head, re.I)
            cls = "sensitive" if "sensitive" in head.lower() else (re.match(r"\s*([A-Za-z_]+)", head) or [None, ""])[1].lower()
            cur()["nets"].append({"net": m.group(1), "class": cls, "matched_with": mw.group(1) if mw else None, "rule": rule.strip()})
            continue
        m = re.match(r"\[(\S+)\s+([^\]]+)\]\s*(.*)", t)
        if m:
            g = {"tag": m.group(1), "kind": m.group(2).strip().lower().replace(" / ", "_").replace(" ", "_").replace("-", "_"), "devices": m.group(3).replace(",", " ").split()}
            g["kind"] = {"matched_switches": "matched_switch", "matched_capacitors": "matched_cap", "capacitor_bank": "cap_bank", "cross_coupled_pair": "cross_coupled",
                         "inverter_logic_stage": "inverter", "delay_matched_buffers": "delay_match"}.get(g["kind"], g["kind"])
            cur()["groups"].append(g)
            continue
        m = re.match(r"(MATCHING|DUMMIES|PROTECTION|ROUTING|NOTE|DESCRIPTION|ROLE)\s*:\s*(.*)", t, re.I)
        if m:
            k = {"note": "description", "role": "description"}.get(m.group(1).lower(), m.group(1).lower())
            tgt = g if (g is not None and k != "description") or (g is not None and m.group(1).lower() == "note") else cur()
            tgt[k] = (tgt.get(k, "") + " " + m.group(2)).strip()
            continue
        if t and not set(t) <= set("=-* ") and cell and not t.startswith(("GENERAL", "NETS OF", "Per group", "Lines starting")):
            cur()["description"] = (cur()["description"] + " " + t).strip()
    return cons


def _instances(hier):
    """{cell: [(device prefix, net map)]} from the hierarchy of an imported design."""
    out = {}

    def walk(t):
        out.setdefault(t["cell"], []).append(("_".join(t["path"]) + "_" if t["path"] else "", t.get("portmap", {}), "_".join(t["path"])))
        for ch in t["children"]:
            walk(ch)
    walk(hier["tree"])
    return out


def apply(d, cons, hier=None):
    """Put the constraints into a design dict (in memory). Returns what was applied and what did not fit."""
    rep = {"groups": 0, "net_pairs": 0, "nets": 0, "unknown_devices": [], "unknown_nets": [], "source": cons.get("source")}
    notes = d.setdefault("notes", {})
    for k in ("matching", "matched_net_pairs", "sensitive_nets", "noisy_nets"):
        notes.setdefault(k, [])
    inst = _instances(hier) if hier else {}
    text = [cons["description"]] if cons.get("description") else []
    strip = lambda n: n[1:] if n[:1] in "Xx" else n
    for cell, cc in (cons.get("cells") or {}).items():
        places = inst.get(cell) or [("", {}, "")]
        if cc.get("description"):
            text.append(f"{cell}: {cc['description']}")
        for pre, pmap, path in places:
            dev = lambda n: next((x for x in ("X" + pre + strip(n), pre + strip(n), n, "X" + strip(n)) if x in d["devices"]), None)
            net = lambda n: pmap.get(n) or next((x for x in (pre + n, n) if x in d["nets"]), None)
            for g in cc.get("groups", []):
                ds = [dev(x) for x in g.get("devices", [])]
                if None in ds:
                    rep["unknown_devices"] += [f"{cell}:{x}" for x, y in zip(g["devices"], ds) if y is None]
                    ds = [x for x in ds if x]
                words = "; ".join(f"{k}: {g[k]}" for k in ("matching", "dummies", "protection", "routing", "description") if g.get(k) not in (None, "", False))
                dum, ring = wants(g.get("dummies")), wants(g.get("guard_ring")) or wants(g.get("protection"), ("ring", "well"))
                mt = (str(g.get("pattern") or "") + " " + str(g.get("matching") or "")).lower()
                pat = "common_centroid" if re.search(r"centroid|abba|baab", mt) else "interdigitated" if re.search(r"interdig|abab", mt) else None
                if ds:                                       # rule FP-17 checks each of these, whatever the size or mix of the group
                    notes.setdefault("outside_groups", []).append(
                        {"tag": str(g.get("tag", "")), "kind": str(g.get("kind", "")), "devices": ds, "match": bool(g.get("match") or g.get("kind") in MATCHED),
                         "dummies": dum, "ring": ring, "pattern": pat, "text": words,
                         "shield": wants(g.get("shield")) or wants(g.get("protection"), ("shield", "away", "distance", "isolat", "separat", "far from"))})
                if (g.get("match") or g.get("kind") in MATCHED or dum or ring) and len(ds) >= 2 and len({d["devices"][x]["type"] for x in ds}) == 1:
                    # one component for the group; rule FP-17 reads the two flags from the note (it travels with the group into the blocks)
                    note = f"[{g.get('tag', '')} {g.get('kind', '')}] {{dummies:{'yes' if dum else 'no'}}} {{ring:{'yes' if ring else 'no'}}} {words}"
                    old_ = next((m for m in notes["matching"] if set(m["devices"]) == set(ds)), None)
                    if old_ is None:
                        notes["matching"].append({"devices": ds, "note": note, "source": "external constraints"})
                    else:
                        old_["note"], old_["source"] = note + " | " + old_.get("note", ""), "external constraints"
                    rep["groups"] += 1
                if words:
                    text.append(f"{path or cell} {g.get('tag', '')} ({g.get('kind', '')}; {', '.join(ds)}): {words}")
            for n in cc.get("nets", []):
                a = net(n.get("net", ""))
                if a is None:
                    rep["unknown_nets"].append(f"{cell}:{n.get('net')}")
                    continue
                r = d["nets"][a]
                cls = str(n.get("class", "")).lower()
                if cls == "sensitive":
                    r["sensitive"] = True
                    if a not in notes["sensitive_nets"]:
                        notes["sensitive_nets"].append(a)
                elif cls in ("clock", "noisy") and r.get("type") not in ("supply",):
                    r["type"] = "clock"
                    if a not in notes["noisy_nets"]:
                        notes["noisy_nets"].append(a)
                if n.get("rule"):
                    r["designer_rule"] = (r.get("designer_rule") + " | " if r.get("designer_rule") else "") + n["rule"]
                rep["nets"] += 1
                b = net(n["matched_with"]) if n.get("matched_with") else None
                if b and a != b and not any(set(p) == {a, b} for p in notes["matched_net_pairs"]):
                    notes["matched_net_pairs"].append([a, b])
                    r["matched_with"], d["nets"][b]["matched_with"] = b, a
                    rep["net_pairs"] += 1
            for gr in cc.get("guard_rings", []):
                text.append(f"{path or cell} guard ring around {', '.join(gr.get('around', []))}: {gr.get('type', '')}. {gr.get('note', '')}")
    if text:
        req = d.get("requirement")
        add = "\n\nConstraints given from outside (" + str(cons.get("source") or "no source named") + "); they are part of the requirement:\n- " + "\n- ".join(text[:120])
        if isinstance(req, dict):
            req["text"] = (req.get("text") or "") + add
        else:
            d["requirement"] = (req or "") + add
    d["constraints"] = rep
    return rep


def apply_file(d, hier=None):
    """Apply the constraint file of design d, when there is one (a block of a hierarchical design gets them through its top level)."""
    if d.get("constraints") is not None or d.get("level") == "pll_block":
        return None
    p = find(d.get("name", ""))
    if not p:
        return None
    return apply(d, read(p), hier)
