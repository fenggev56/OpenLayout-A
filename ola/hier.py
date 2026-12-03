"""Hierarchical designs (PLLs): import, partition into blocks, block designs, and assembly of block layouts.

A PLL netlist is a tree of sub-circuits with 150-300 transistors. One agent team cannot lay that out as one flat
design, so the work is split the way a layout team splits it:

  import_pll()        offline. Reads the hierarchical netlist and the designer's notes, flattens it, and writes
                      designs/pll_<name>/design.json (the flat top design), hier.json (the tree and the notes) and
                      schematic.spice (flat). Devices wider than 8 um are split into equal fingers.
  default_partition() the tree cut into blocks of at most `max_dev` devices. A block is either a CELL block (one
                      sub-circuit; every instance of it reuses ONE layout) or a GROUP block (several small instances
                      and loose devices laid out together). The architect agent may regroup.
  make_blocks()       one design.json per block (local names), with the map from local to flat names per instance.
  instantiate()       copies a finished block layout into the top layout state at an offset, renamed to flat names.

Names. Flat device: X + instance path + device, joined by "_" (XPFD_DFFU_M1). Flat net: a top-level net keeps its
name; an internal net is the instance path + net, joined by "_" (PFD_DFFU_n5).

What the agents get from the designer's notes: the role of each cell, which devices form a mirror / pair / switch
group and why, and the class and rule of each net. What they do NOT get: the suggested finger patterns, dummy
counts and row arrangements (`pattern`, `match`, `dummies` in the notes) - choosing those is the agents' job.
"""
import copy, json, math, os, re

from . import config as C
from . import design as DS

MAX_UNIT_W = 8.0
KIND_WORD = {"pll": "PLL", "dac": "DAC", "adc": "ADC", "ldo": "LDO", "bandgap": "bandgap reference"}     # level of a hierarchical design -> its name in the texts
MATCH_KINDS = ("current_mirror", "matched_pair", "diff_pair", "matched_switch", "matched_cap", "replica", "matched_bias", "ring_stage")
NET_CLASS = {"sensitive": "sensitive", "bias": "bias", "clock": "clock", "cp_ctrl": "cp_ctrl", "supply": "supply", "digital": "digital"}


# ----------------------------------------------------------------------------------------- netlist
def parse_hier(text):
    """Hierarchical SPICE -> ({cell: {"ports": [...], "insts": [{"name", "nodes", "ref", "params"}]}}, top cell name)."""
    cells, cur, top = {}, None, None
    for raw in text.replace("\n+", " ").splitlines():
        t = raw.split()
        if not t or t[0].startswith("*"):
            continue
        k = t[0].lower()
        if k == ".subckt":
            cur = {"ports": t[2:], "insts": []}
            cells[t[1]] = cur
            top = t[1]
        elif k == ".ends":
            cur = None
        elif cur is not None and t[0][0].upper() == "X":
            pos = [w for w in t[1:] if "=" not in w]
            cur["insts"].append({"name": t[0], "nodes": pos[:-1], "ref": pos[-1],
                                 "params": {a.lower(): b for a, b in (w.split("=", 1) for w in t[1:] if "=" in w)}})
        elif cur is not None:
            raise ValueError(f"unsupported element in a sub-circuit: {raw}")
    return cells, top


def _device(inst):
    """A primitive instance -> the device dict of design.json (wide MOS split into equal fingers)."""
    model, nodes, kv = inst["ref"], inst["nodes"], inst["params"]
    typ = next((v for k, v in DS.MODELS.items() if k in model), None)
    if typ is None:
        raise ValueError(f"unsupported device model {model}")
    d = {"type": typ, "model": model}
    if typ in ("nfet", "pfet"):
        w, m, nf = float(kv["w"]), int(float(kv.get("m", 1))), int(float(kv.get("nf", 1)))
        if nf != 1:
            w, m = w / nf, m * nf
        if w > MAX_UNIT_W + 1e-9:                         # one finger per <= 8 um, all equal
            n = math.ceil(w / MAX_UNIT_W - 1e-9)
            d["split_from"] = {"w": w, "m": m}
            w, m = round(w / n, 3), m * n
        d.update(D=nodes[0], G=nodes[1], S=nodes[2], B=nodes[3], w=w, l=float(kv["l"]), m=m)
    elif typ == "res":
        if int(float(kv.get("mult", 1))) != 1 or int(float(kv.get("m", 1))) != 1:
            raise ValueError("parallel resistor units (mult / m > 1) are not supported")
        d.update(A=nodes[0], B_=nodes[1], SUB=nodes[2], l=float(kv["l"]), m=1)
    elif typ == "cap":
        d.update(TOP=nodes[0], BOT=nodes[1], w=float(kv["w"]), l=float(kv["l"]), m=int(float(kv.get("m", 1))))
    else:
        raise ValueError(f"unsupported device type {typ}")
    return d


def common_units(devs, groups):
    """One finger width for the transistors of a matched group. The import splits every wide device by itself (ceil(W / 8 um)
    fingers), so a mirror of W = 23.49 and 11.74 um came out as fingers of 7.83 and 5.87 um, two different units that can
    neither share a row nor be interdigitated, although 5.87 um divides both. groups: lists of flat device names that must
    match. For each group of one type, model and L the largest unit <= MAX_UNIT_W that divides every member's total width
    (within 0.5 %) is used: the finger count changes, the total width does not. Returns {device: (fingers before, after)}."""
    out = {}
    for g in groups:
        ds = [devs[n] for n in g if n in devs and devs[n]["type"] in ("nfet", "pfet")]
        if len(ds) < 2 or len({(d["type"], d["model"], d["l"]) for d in ds}) != 1:
            continue
        tot = {n: devs[n]["w"] * devs[n]["m"] for n in g if n in devs and devs[n]["type"] in ("nfet", "pfet")}
        per = {n: (devs[n].get("split_from") or {"w": devs[n]["w"], "m": devs[n]["m"]}) for n in tot}       # as in the netlist
        wmin = min(p["w"] for p in per.values())
        unit = None
        for j in range(1, 65):
            u = wmin / j
            if u > MAX_UNIT_W + 1e-9:
                continue
            if u < 0.42:
                break
            if all(abs(p["w"] / u - round(p["w"] / u)) <= 0.005 * round(p["w"] / u) + 1e-9 and round(p["w"] / u) >= 1 for p in per.values()):
                unit = u
                break
        if unit is None or all(abs(devs[n]["w"] - unit) < 1e-6 for n in tot):
            continue
        for n, p in per.items():
            k = round(p["w"] / unit)
            d = devs[n]
            before = d["m"]
            d["split_from"] = {"w": p["w"], "m": p["m"]}
            d["w"], d["m"] = round(p["w"] / k, 3), p["m"] * k
            if d["m"] != before:
                out[n] = (before, d["m"])
    return out


def _nm(s):
    return s[1:] if s[:1].upper() == "X" else s


def flatten(cells, top):
    """-> (devices {flat name: device dict + path/cell}, tree). tree node: {"path", "cell", "portmap", "devices" (own),
    "children", "n"}; portmap = cell port -> flat net."""
    devs = {}

    def walk(cell, path, netmap):
        node = {"path": path, "cell": cell, "portmap": dict(netmap), "devices": [], "children": [], "n": 0}
        for inst in cells[cell]["insts"]:
            nm = _nm(inst["name"])
            actual = [netmap.get(n, "_".join(path + [n])) for n in inst["nodes"]]
            if inst["ref"] in cells:
                sub = cells[inst["ref"]]
                if len(sub["ports"]) != len(actual):
                    raise ValueError(f"{'.'.join(path + [nm])}: {len(actual)} nets for {len(sub['ports'])} ports of {inst['ref']}")
                ch = walk(inst["ref"], path + [nm], dict(zip(sub["ports"], actual)))
                node["children"].append(ch)
                node["n"] += ch["n"]
            else:
                d = _device({**inst, "nodes": actual})
                name = "X" + "_".join(path + [nm])
                if d["type"] == "res" and re.search(r"_\d+$", name):
                    name += "r"                               # X<name>_<i> is reserved for the unit stripes of a resistor chain
                if name in devs:
                    raise ValueError(f"flat device name clash: {name}")
                d.update(path=path + [nm], cell=cell)
                devs[name] = d
                node["devices"].append(name)
                node["n"] += 1
        return node
    tree = walk(top, [], {p: p for p in cells[top]["ports"]})
    return devs, tree


def flat_netlist(name, pins, devs):
    L = [f".subckt {name} " + " ".join(pins)]
    for n, d in devs.items():
        if d["type"] in ("nfet", "pfet"):
            L.append(f"{n} {d['D']} {d['G']} {d['S']} {d['B']} {d['model']} W={d['w']:g} L={d['l']:g} m={d['m']}")
        elif d["type"] == "res":
            L.append(f"{n} {d['A']} {d['B_']} {d['SUB']} {d['model']} L={d['l']:g} mult=1 m=1")
        elif d["type"] == "cap":
            L.append(f"{n} {d['TOP']} {d['BOT']} {d['model']} W={d['w']:g} L={d['l']:g} m={d['m']}")
    return "\n".join(L) + "\n.ends\n"


def _nodes(tree):
    yield tree
    for c in tree["children"]:
        yield from _nodes(c)


# ----------------------------------------------------------------------------------------- designer's notes
def guide_for_agents(ann):
    """The part of the designer's notes the agents may read (see the module docstring)."""
    cells = {}
    pre = str(ann.get("design", "")) + "_"
    for cn, c in ann.get("cells", {}).items():
        cn = cn[len(pre):] if pre != "_" and cn.startswith(pre) else cn
        cells[cn] = {"role": c.get("role", ""), "class": c.get("cls", ""),
                     "groups": [{"tag": g.get("tag"), "kind": g.get("kind"), "devices": g.get("devices", []), "note": g.get("note", "")}
                                for g in c.get("groups", [])],
                     "nets": [{"net": n["net"], "class": n.get("cls", ""), "rule": n.get("rule", "")} for n in c.get("nets", [])],
                     "guard_rings": [{"around": g.get("around"), "type": g.get("type"), "note": g.get("note", "")} for g in c.get("guard_rings", [])]}
    fp = ann.get("floorplan", {})
    return {"general": ann.get("general", []), "cells": cells,
            "floorplan": {"blocks": [{"tag": b["tag"], "insts": b["insts"], "note": b.get("note", "")} for b in fp.get("blocks", [])],
                          "notes": fp.get("notes", [])},
            "withheld": ["pattern", "match", "dummies", "sizes"]}


def _same_unit(a, b):
    """Same unit AND able to share one component (MOS: same body; MIM: same top plate; resistor: same substrate net)."""
    key = {"nfet": "B", "pfet": "B", "cap": "TOP", "res": "SUB"}[a["type"]]
    return a["type"] == b["type"] and a["model"] == b["model"] and all(a.get(k) == b.get(k) for k in ("w", "l")) and a[key] == b[key]


def notes_from_guide(guide, devs, tree, top_cell):
    """Flat matching pairs, matched net pairs and net classes from the cell notes, applied to every instance of each cell."""
    pairs, npairs, cls, rules = [], [], {}, {}
    for node in _nodes(tree):
        g = guide["cells"].get(node["cell"])
        if not g:
            continue
        pre = "_".join(node["path"])
        flat = lambda n: "X" + (pre + "_" if pre else "") + n
        net = lambda n: node["portmap"].get(n, (pre + "_" if pre else "") + n)
        for grp in g["groups"]:
            if grp["kind"] not in MATCH_KINDS:
                continue
            names = [flat(x) for x in grp["devices"]]
            names = [x for x in names if x in devs]
            for a, b in zip(names, names[1:]):
                if _same_unit(devs[a], devs[b]) and [a, b] not in pairs and [b, a] not in pairs:
                    pairs.append([a, b])
        for nn in g["nets"]:
            f = net(nn["net"])
            c = NET_CLASS.get(nn["class"])
            if c and (f not in cls or node["cell"] == top_cell):
                cls[f] = c
                rules[f] = nn["rule"]
            m = re.search(r"[Ee]qual[- ]length(?: ?/ ?load)? with (\w+)", nn["rule"])
            if m:
                p = [f, net(m.group(1))]
                if p[0] != p[1] and p not in npairs and p[::-1] not in npairs:
                    npairs.append(p)
    return pairs, npairs, cls, rules


def _classify(pins, devs, matching, npairs, cls, rules):
    nets, auto_pairs = DS.classify_nets(pins, devs, matching)
    for p in npairs:
        if all(n in nets for n in p) and p not in auto_pairs and p[::-1] not in auto_pairs:
            auto_pairs.append(p)
    for n, c in cls.items():
        if n not in nets or nets[n]["type"] == "supply":
            continue
        i = nets[n]
        if c == "clock":
            i["type"], i["carries"], i["sensitive"] = "clock", "clock (noisy: keep away from analog signals)", False
        elif c == "bias":
            i["type"], i["carries"] = "bias", "DC bias voltage (keep short, away from switching nets)"
        elif c == "sensitive":
            i["sensitive"] = True
        elif c in ("cp_ctrl", "digital"):
            i["type"], i["sensitive"] = ("signal" if i["type"] != "differential_pair" else i["type"]), False
        i["designer_class"], i["designer_rule"] = c, rules.get(n, "")
    if cls:                                               # with designer's notes, they decide what is sensitive: the internal nodes of
        for n, i in nets.items():                         # digital cells are not, although they are high-impedance drains
            if "designer_class" not in i and i["type"] != "differential_pair":
                i["sensitive"] = False
    for n, i in nets.items():
        i["matched_with"] = next((p[1] if p[0] == n else p[0] for p in auto_pairs if n in p), None)
    return nets, auto_pairs


def _notes(matching, derived, nets, pairs, extra=""):
    return {"matching": [{"devices": p, "note": "must match: same unit size, common-centroid or interdigitated, dummies at the row ends",
                          "source": "derived from the netlist: current mirror (same gate, source, W and L)" if p in derived else "designer's notes"}
                         for p in matching],
            "matched_net_pairs": pairs,
            "sensitive_nets": sorted(n for n, i in nets.items() if i["sensitive"]),
            "supply_nets": sorted(n for n, i in nets.items() if i["type"] == "supply"),
            "bias_nets": sorted(n for n, i in nets.items() if i["type"] == "bias"),
            "noisy_nets": sorted(n for n, i in nets.items() if i["type"] == "clock"),
            "general": "The netlist is authoritative for W, L and finger count m (one finger = one unit of W x L). "
                       "Layout dummies are added to the LVS netlist automatically." + extra}


# ----------------------------------------------------------------------------------------- importer
def import_pll(src, name, variant="base"):
    """designs/pll_<name>/: design.json (flat top), hier.json, schematic.spice (flat), original.spice."""
    vdir = os.path.join(src, name, variant)
    text = open(os.path.join(vdir, "netlist.spice")).read()
    cells, top = parse_hier(text)
    devs, tree = flatten(cells, top)
    pins = cells[top]["ports"]
    nets_all = {n for d in devs.values() for n in DS.terminals(d).values()} | set(pins)
    low = {}
    for n in nets_all:                                   # two different nets must not flatten to one name (or differ only in case)
        if low.setdefault(n.lower(), n) != n:
            raise ValueError(f"flat net names clash: {n} / {low[n.lower()]}")
    ann_p = os.path.join(vdir, "layout", "annotations.json")
    guide = guide_for_agents(json.load(open(ann_p))) if os.path.exists(ann_p) else {"general": [], "cells": {}, "floorplan": {"blocks": [], "notes": []}}
    pairs, npairs, cls, rules = notes_from_guide(guide, devs, tree, top)
    derived = DS.mirror_pairs(devs, pairs)
    matching = pairs + derived
    nets, net_pairs = _classify(pins, devs, matching, npairs, cls, rules)
    dname = f"pll_{name}" + ("" if variant == "base" else f"_{variant}")
    netlist = flat_netlist(dname, pins, devs)
    perf = {}
    pp = os.path.join(vdir, "perf.json")
    if os.path.exists(pp):
        p = json.load(open(pp))
        perf = {k: p[k] for k in ("operating_point",) if k in p}
    role = guide["cells"].get(top, {}).get("role", "")
    out = {"name": dname, "level": "pll", "category": name, "title": f"PLL {name} ({variant})",
           "description": role, "sizing": "", "requirement": {"text": " ".join(guide["general"]), "targets": {}},
           "pins": pins, "netlist": netlist, "devices": devs,
           "notes": _notes(matching, derived, nets, net_pairs), "nets": nets,
           "pdk": {"name": "sky130A", "vdd_V": 1.8, "grid_um": C.GRID}, "operating_point": perf.get("operating_point")}
    dst = os.path.join(C.DESIGNS_DIR, dname)
    os.makedirs(dst, exist_ok=True)
    json.dump(out, open(os.path.join(dst, "design.json"), "w"), indent=1)
    open(os.path.join(dst, "schematic.spice"), "w").write(netlist)
    open(os.path.join(dst, "original.spice"), "w").write(text)
    json.dump({"design": dname, "source": {"topology": name, "variant": variant}, "top": top, "cells": cells, "tree": tree, "guide": guide,
               "split_devices": {n: d["split_from"] for n, d in devs.items() if "split_from" in d}},
              open(os.path.join(dst, "hier.json"), "w"), indent=1)
    return out


# ----------------------------------------------------------------------------------------- partition
def _find(tree, path):
    node = tree
    for p in path:
        node = next(c for c in node["children"] if c["path"][-1] == p)
    return node


def _all_devices(node):
    return node["devices"] + [d for c in node["children"] for d in _all_devices(c)]


def load(dname):
    """(flat top design dict, hier dict) of an imported hierarchical design."""
    d = os.path.join(C.DESIGNS_DIR, dname)
    top = json.load(open(os.path.join(d, "design.json")))
    hier = json.load(open(os.path.join(d, "hier.json")))
    hier["_devs"] = top["devices"]
    top["_dir"] = d                                         # where its pictures are (images/)
    from . import constraints as CN                         # labels and constraints given from outside (constraints.py)
    CN.apply_file(top, hier)
    return top, hier


def default_partition(hier, max_dev=40, small=6):
    """[{"name", "roots": [instance path as 'A.B'], "devices": [loose flat devices]}]: the tree cut top-down until every
    piece has at most max_dev devices; pieces of at most `small` devices are then merged with the other small pieces of
    the same floorplan group of the designer's notes (or of the same parent)."""
    tree, guide = hier["tree"], hier["guide"]
    tag_of = {}
    for b in guide["floorplan"]["blocks"]:
        for i in b["insts"]:
            tag_of[i] = b["tag"]

    def tag(path, dev=None):
        if dev and dev[1:] in tag_of:
            return tag_of[dev[1:]]
        for k in range(len(path), 0, -1):
            if "_".join(path[:k]) in tag_of:
                return tag_of["_".join(path[:k])]
        return None
    pieces = []                                           # (kind, path, devices, n, tag)

    def cut(node):
        if node["path"] and node["n"] <= max_dev:
            pieces.append({"roots": [".".join(node["path"])], "devices": [], "n": node["n"], "tag": tag(node["path"], _all_devices(node)[0]),
                           "parent": ".".join(node["path"][:-1])})
            return
        for c in node["children"]:
            cut(c)
        if node["devices"]:
            pieces.append({"roots": [], "devices": list(node["devices"]), "n": len(node["devices"]),
                           "tag": tag(node["path"], node["devices"][0]), "parent": ".".join(node["path"])})
    cut(tree)
    devs = hier.get("_devs") or {}
    def passive(p):
        ds = p["devices"] + [d for r in p["roots"] for d in _all_devices(_find(tree, r.split(".")))]
        return bool(devs) and all(devs[d]["type"] in ("cap", "res") for d in ds)
    big = [p for p in pieces if p["n"] > small or passive(p)]
    groups = {}
    for p in pieces:
        if p["n"] <= small and not passive(p):
            groups.setdefault(p["tag"] or ("parent:" + p["parent"]), []).append(p)
    blocks = []
    for p in big:
        blocks.append({"roots": p["roots"], "devices": p["devices"], "tag": p["tag"]})
    for key, ps in groups.items():
        n = sum(p["n"] for p in ps)
        host = next((b for b in blocks if b["tag"] == key and len(b["roots"]) == 1 and not b["devices"]
                     and _find(tree, b["roots"][0].split("."))["n"] + n <= max_dev + 4
                     and sum(1 for o in blocks if o["roots"] == b["roots"]) == 1
                     and not _reused(tree, b["roots"][0], blocks)), None) if n <= small else None
        merged = {"roots": [r for p in ps for r in p["roots"]], "devices": [d for p in ps for d in p["devices"]], "tag": ps[0]["tag"]}
        if host:
            host["roots"] += merged["roots"]
            host["devices"] += merged["devices"]
        elif n <= max_dev + 4:
            blocks.append(merged)
        else:
            # Many small cells in one group (31 clock buffers of 5 devices, a delay line of 57 four-device stages): one block of
            # hundreds of devices is too much for a block run (seen: 154 and 406 devices, the fixed policy could not finish
            # either). They are packed into even blocks of at most max_dev devices, cells of one kind together, in name order.
            nat = lambda s: [int(x) if x.isdigit() else x for x in re.split(r"(\d+)", s)]
            cell = lambda p: _find(tree, p["roots"][0].split("."))["cell"] if p["roots"] else ""
            order = sorted(ps, key=lambda p: (cell(p), nat(p["roots"][0] if p["roots"] else p["devices"][0])))
            k = math.ceil(n / max_dev)
            share, cur, acc, done = n / k, [], 0, 0
            for p in order:
                if cur and (acc + p["n"] > max_dev or (acc >= share - 1e-9 and done < k - 1)):
                    blocks.append({"roots": [r for q in cur for r in q["roots"]], "devices": [d for q in cur for d in q["devices"]], "tag": cur[0]["tag"]})
                    cur, acc, done = [], 0, done + 1
                cur.append(p)
                acc += p["n"]
            if cur:
                blocks.append({"roots": [r for q in cur for r in q["roots"]], "devices": [d for q in cur for d in q["devices"]], "tag": cur[0]["tag"]})
    blocks = split_dominant(hier, devs, blocks) if devs else blocks
    used = set()
    for b in blocks:
        base = b.pop("name", None) or ((b["roots"][0].replace(".", "_") if b["roots"] else "TOP") if len(b["roots"]) + len(b["devices"]) == 1 else
                                       ((b["tag"] or "G") + "_" + (b["roots"][0].replace(".", "_") if b["roots"] else "glue")))
        nm, k = base, 2
        while nm in used:
            nm, k = f"{base}{k}", k + 1
        used.add(nm)
        b["name"] = nm
    return blocks


def est_area(d):
    """Rough footprint of one flat device in um2 (drawn area with its spacing), for partition decisions only."""
    if d["type"] == "cap":
        return (d["w"] + 2.0) * (d["l"] + 2.0) * d.get("m", 1)
    if d["type"] == "res":
        return (d.get("w", 0.35) + 1.0) * (d["l"] + 4.0) * d.get("m", 1) * d.get("mult", 1)
    if d["type"] == "pnp":
        return 9.6 * 9.6 * d.get("m", 1)                    # the PDK's PNP cell on its pitch
    return (d.get("w", 0.35) + 1.0) * (d["l"] + 1.0) * d.get("m", 1) * 2.0


def dominant_passive(devs, ds, min_area=2000.0, share=0.6, min_rest=100.0):
    """The one passive device (a capacitor or resistor array) that takes most of a block, or None.
    A block made of one big array and a few small parts has a box with a large empty corner: the array sets one side of the box
    and the small parts cannot fill the other. As a block of its own the array is a full rectangle, and the small parts become
    a small block that the top level can put wherever there is room."""
    if len(ds) < 2:
        return None
    a = {d: est_area(devs[d]) for d in ds}
    big = max(ds, key=lambda d: a[d])
    rest = sum(a.values()) - a[big]
    if devs[big]["type"] in ("cap", "res") and a[big] >= min_area and a[big] >= share * (a[big] + rest) and rest >= min_rest:
        return big
    return None


def take_out(hier, b, take, base=None):
    """Block `b` cut in two: the devices `take`, and the rest (which keeps whole sub-circuits where it can)."""
    tree = hier["tree"]
    base = base or b.get("name") or (b["roots"][0].replace(".", "_") if b["roots"] else (b.get("tag") or "G"))
    roots, loose = [], list(b["devices"])
    for r in b["roots"]:
        node = _find(tree, r.split("."))
        if not set(take) & set(_all_devices(node)):
            roots.append(r)
            continue
        loose += node["devices"]
        for c in node["children"]:
            if set(take) & set(_all_devices(c)):
                loose += _all_devices(c)
            else:
                roots.append(".".join(c["path"]))
    rest = {"roots": roots, "devices": [d for d in loose if d not in take], "tag": b.get("tag")}
    rest["name"] = f"{base}_S" if len(roots) + len(rest["devices"]) > 1 or not roots else roots[0].replace(".", "_")
    return [{"roots": [], "devices": list(take), "tag": b.get("tag"), "name": f"{base}_{take[0].split('_')[-1]}"}, rest]


def split_dominant(hier, devs, blocks, **kw):
    """Blocks with a dominant passive array are cut in two: the array, and the rest."""
    tree, out = hier["tree"], []
    for b in blocks:
        ds = list(b["devices"]) + [d for r in b["roots"] for d in _all_devices(_find(tree, r.split(".")))]
        big = dominant_passive(devs, ds, **kw)
        if big is None or (len(b["roots"]) == 1 and not b["devices"] and _reused(tree, b["roots"][0], blocks)):
            out.append(b)
        else:
            out += take_out(hier, b, [big])
    return out


def _reused(tree, root, blocks):
    cell = _find(tree, root.split("."))["cell"]
    return sum(1 for b in blocks if len(b["roots"]) == 1 and not b["devices"] and _find(tree, b["roots"][0].split("."))["cell"] == cell) > 1


def check_partition(hier, flat_devs, blocks):
    """Every flat device in exactly one block. Returns a list of problems (empty = valid)."""
    seen, bad = {}, []
    for b in blocks:
        ds = list(b.get("devices", []))
        for r in b.get("roots", []):
            try:
                ds += _all_devices(_find(hier["tree"], r.split(".")))
            except StopIteration:
                bad.append(f"block {b['name']}: no instance '{r}'")
        for d in ds:
            if d not in flat_devs:
                bad.append(f"block {b['name']}: unknown device {d}")
            elif d in seen:
                bad.append(f"device {d} is in blocks {seen[d]} and {b['name']}")
            seen[d] = b["name"]
        if not ds:
            bad.append(f"block {b['name']} is empty")
    missing = [d for d in flat_devs if d not in seen]
    if missing:
        bad.append(f"{len(missing)} devices are in no block, e.g. {missing[:6]}")
    return bad


# ----------------------------------------------------------------------------------------- block designs
def block_images(top, hier, cell, devices, limit=3, instances=None):
    """The pictures of a block: the labelled sheet of its cell, or for a group block the sheets of the top-level cells its devices
    come from (largest share first), and after them the picture of the whole design's structure (kind 'architecture', else
    'block_diagram'), so that the block's team sees where the block sits and what its pins lead to; `instances` (the block's
    instance names) says in which box of the architecture drawing ("this_block_is_in").
    [{file, path, kind, cell, title, how_to_read}] from designs/<design>/images/images.json."""
    base = os.path.join(top.get("_dir") or "", "images")
    idx = os.path.join(base, "images.json")
    if not os.path.exists(idx):
        return []
    try:
        every = json.load(open(idx)).get("images", [])
        sheets = {i["cell"]: i for i in every if i.get("kind") == "schematic"}
    except Exception:
        return []
    whole = next((i for i in every if i.get("kind") == "architecture"), None) or next((i for i in every if i.get("kind") == "block_diagram"), None)
    extra = []
    if whole and os.path.exists(os.path.join(base, whole["file"])):
        w = {k: v for k, v in whole.items() if k != "boxes"}
        ins = set(instances or [])
        if ins:
            inbox = [lab for lab, names in (whole.get("boxes") or {}).items() if ins & set(names)]
            w["this_block_is_in"] = inbox or (sorted(ins) if whole.get("kind") == "block_diagram" else [])
            w["block_instances"] = sorted(ins)
        extra = [{**w, "path": os.path.join(base, whole["file"])}]
    want = []
    if cell and cell in sheets:
        want = [cell]
    else:
        share, devs = {}, set(devices)

        def walk(node, owner):
            own = owner or (node["cell"] if node.get("path") else None)        # the cell of the top-level instance
            for dname in node.get("devices") or []:
                if dname in devs:
                    for c_ in dict.fromkeys([node["cell"], own]):
                        if c_ in sheets:
                            share[c_] = share.get(c_, 0) + 1
            for ch in node.get("children") or []:
                walk(ch, own)
        walk(hier.get("tree") or {}, None)
        want = [c_ for c_, _ in sorted(share.items(), key=lambda kv: -kv[1])][:limit]
    return [{**sheets[c_], "path": os.path.join(base, sheets[c_]["file"])} for c_ in want if os.path.exists(os.path.join(base, sheets[c_]["file"]))] + extra


def make_blocks(top, hier, blocks, out_dir):
    """Write one design.json per block template under out_dir/<template>/ and return
    {template: {"design": path, "cell", "n_devices", "instances": [{"name", "devmap", "netmap"}], "tag"}}.

    A block with one root instance and no loose devices is a CELL block: its template is the sub-circuit (with ports
    that the instance ties together merged), named in the cell's own net names, and all instances of that cell with
    the same ties share it. Anything else is a GROUP block with flat names and one instance."""
    devs, tree, guide = top["devices"], hier["tree"], hier["guide"]
    flat_pairs = top["notes"]["matched_net_pairs"]
    templates = {}
    for b in blocks:
        cellblock = len(b["roots"]) == 1 and not b["devices"]
        if cellblock:
            node = _find(tree, b["roots"][0].split("."))
            ports = hier["cells"][node["cell"]]["ports"]
            first = {}
            ties = tuple(first.setdefault(node["portmap"][p], i) for i, p in enumerate(ports))
            key = ("cell", node["cell"], ties)
            pre = "_".join(node["path"]) + "_"
            port_of = {}
            for p in ports:
                port_of.setdefault(node["portmap"][p], p)          # flat net -> local name (the first port tied to it)
            netmap_inv = lambda f: port_of[f] if f in port_of else (f[len(pre):] if f.startswith(pre) else f)
            devmap = {"X" + d[1 + len(pre):]: d for d in _all_devices(node)}
            inst_name = "_".join(node["path"])
        else:
            key = ("group", b["name"])
            ds = list(b["devices"]) + [d for r in b["roots"] for d in _all_devices(_find(tree, r.split(".")))]
            devmap = {d: d for d in ds}
            netmap_inv = lambda f: f
            inst_name = b["name"]
        local = {}
        for ln, fn in devmap.items():
            d = copy.deepcopy(devs[fn])
            for k in ("D", "G", "S", "B", "A", "B_", "SUB", "TOP", "BOT"):
                if k in d:
                    d[k] = netmap_inv(d[k])
            local[ln] = d
        netmap = {}
        for ln, fn in devmap.items():
            for k in ("D", "G", "S", "B", "A", "B_", "SUB", "TOP", "BOT"):
                if k in devs[fn]:
                    netmap[local[ln][k]] = devs[fn][k]
        gnd = next((n for n in top["notes"]["supply_nets"] if re.match(r"(A?VSS|GND)", n, re.I)), None)
        if gnd and gnd not in netmap.values():            # e.g. a capacitor between two signal nets: the block still needs ground
            ln = gnd if gnd not in netmap else gnd + "_SUB"
            netmap[ln] = gnd
        t = templates.setdefault(key, {"name": None, "block_names": [], "cell": key[1] if cellblock else None, "local": local,
                                       "instances": [], "tag": b.get("tag"), "kind": key[0]})
        t["block_names"].append(b["name"])
        t["instances"].append({"name": inst_name, "devmap": devmap, "netmap": netmap})
    used, out = set(), {}
    outside = {}                                          # flat net -> set of instance names touching it
    for key, t in templates.items():
        for ins in t["instances"]:
            for f in set(ins["netmap"].values()):
                outside.setdefault(f, set()).add(ins["name"])
    # closure of the matched net pairs: a template's pairs are the union over its instances, and the flat design gets every image
    tpairs = {k: [] for k in templates}
    changed = True
    while changed:
        changed = False
        for key, t in templates.items():
            for ins in t["instances"]:
                inv = {f: l for l, f in ins["netmap"].items()}
                for a, b_ in flat_pairs:
                    if a in inv and b_ in inv and inv[a] != inv[b_]:
                        p = [inv[a], inv[b_]]
                        if p not in tpairs[key] and p[::-1] not in tpairs[key]:
                            tpairs[key].append(p)
                            changed = True
                for la, lb in tpairs[key]:
                    if la in ins["netmap"] and lb in ins["netmap"]:
                        p = [ins["netmap"][la], ins["netmap"][lb]]
                        if p[0] != p[1] and p not in flat_pairs and p[::-1] not in flat_pairs:
                            flat_pairs.append(p)
                            changed = True
    for key, t in templates.items():
        base = t["cell"] if t["kind"] == "cell" else t["block_names"][0]
        nm, k = base, 2
        while nm in used:
            nm, k = f"{base}_v{k}", k + 1
        used.add(nm)
        ins0 = t["instances"][0]
        local = t["local"]
        lnets = set(ins0["netmap"])                        # device nets, plus the ground net when no device of the block uses it
        # pins: nets seen outside the block (by another block instance or as a top pin), in any instance of the template
        pins = [n for n in sorted(lnets) if any(len(outside[i["netmap"][n]]) > 1 or i["netmap"][n] in top["pins"] for i in t["instances"])]
        pins.sort(key=lambda n: (0 if re.match(r"A?VDD", n, re.I) else 1 if re.match(r"(A?VSS|GND)", n, re.I) else 2, n))
        fm = top["notes"]["matching"]
        inv_d = {f: l for l, f in ins0["devmap"].items()}
        matching = []
        for m in fm:                                         # a group of n devices (labels from outside may hold more than two) as pairs
            ds_ = [inv_d[x] for x in m["devices"] if x in inv_d]
            matching += [[ds_[0], x] for x in ds_[1:] if [ds_[0], x] not in matching]
        derived = DS.mirror_pairs(local, matching)
        matching += derived
        cls, rules = {}, {}
        for ln, fn in ins0["netmap"].items():
            i = top["nets"].get(fn, {})
            if i.get("designer_class"):
                cls[ln], rules[ln] = i["designer_class"], i.get("designer_rule", "")
        nets, pairs = _classify(pins, local, matching, tpairs[key], cls, rules)
        cells_here = sorted({d["cell"] for d in local.values()})
        role = " ".join(f"[{c}] {guide['cells'][c]['role']}" for c in cells_here if guide["cells"].get(c, {}).get("role"))
        groups = []
        for c in cells_here:
            for g in guide["cells"].get(c, {}).get("groups", []):
                groups.append(f"{g['kind']} ({', '.join(g['devices'])}, cell {c}): {g['note']}")
        rings = [f"{g.get('type')}: {g.get('note')}" for c in cells_here for g in guide["cells"].get(c, {}).get("guard_rings", [])]
        fp_note = next((b_["note"] for b_ in guide["floorplan"]["blocks"] if b_["tag"] == t["tag"]), "")
        dname = f"{top['name']}__{nm}"
        # the hierarchical flow is not only for PLLs: the texts name the kind of design the block belongs to, and the skill packs
        # are chosen by it (prompts.packs_for), so a block of a DAC does not get the oscillator and charge-pump skills
        kw_ = KIND_WORD.get(top.get("level"), "design")
        design = {"name": dname, "level": "pll_block", "parent_level": top.get("level", "pll"), "category": top["category"], "title": f"block {nm} of {top['title']}",
                  "description": role or f"Block {nm}.",
                  "sizing": "", "requirement": {"text": " ".join(x for x in [
                      ("Designer's notes on the device groups: " + " | ".join(groups)) if groups else "",
                      ("Guard rings wanted: " + " | ".join(rings)) if rings else "",
                      (f"Place in the {kw_}: " + fp_note) if fp_note else "",
                      f"This layout is used {len(t['instances'])} times in the {kw_} ({', '.join(i['name'] for i in t['instances'])}), so it must work "
                      "with any neighbour." if len(t["instances"]) > 1 else ""] if x), "targets": {}},
                  "pins": pins, "netlist": flat_netlist(dname, pins, local), "devices": local,
                  "notes": _notes(matching, derived, nets, pairs,
                                  f" This is one block of a {kw_}: every pin must end on a met3 column that runs the full height of the block, so "
                                  "the top level can reach it from above or below."),
                  "nets": nets, "pdk": top["pdk"],
                  "block": {"pll": top["name"], "kind_word": kw_, "template": nm, "kind": t["kind"], "cell": t["cell"], "floorplan_tag": t["tag"],
                            "instances": [i["name"] for i in t["instances"]]}}
        og = [{**g, "devices": [inv_d[x] for x in g["devices"] if x in inv_d]} for g in top["notes"].get("outside_groups", []) if any(x in inv_d for x in g["devices"])]
        if og:                                               # labels given from outside (constraints.py), in this block's own device names
            design["notes"]["outside_groups"] = og
            design["requirement"]["text"] = (design["requirement"].get("text") or "") + "\n\nLabels given from outside for this block; they are part of the requirement:\n- " + \
                "\n- ".join(f"{g.get('tag', '')} ({g.get('kind', '')}; {', '.join(g['devices'])}): {g.get('text', '')}" for g in og)
        imgs = block_images(top, hier, t["cell"], [inv_d.get(x, x) for x in local] + list(inv_d), instances=[i["name"] for i in t["instances"]])
        if imgs:                                             # the sheets of the cells this block is made of (designs/<pll>/images)
            design["images"] = imgs
        d = os.path.join(out_dir, nm)
        os.makedirs(d, exist_ok=True)
        json.dump(design, open(os.path.join(d, "design.json"), "w"), indent=1)
        open(os.path.join(d, "schematic.spice"), "w").write(design["netlist"])
        out[nm] = {"design": os.path.join(d, "design.json"), "design_name": dname, "kind": t["kind"], "cell": t["cell"], "n_devices": len(local),
                   "pins": pins, "tag": t["tag"], "instances": t["instances"]}
    return out


# ----------------------------------------------------------------------------------------- assembly
def instantiate(top_state, block_state, inst, dx, dy, pairs=None, pairing=None):
    """Copy a finished block layout into the top layout state, moved by (dx, dy) and renamed to flat names.
    pairs: {component: the matched net pairs of the BLOCK's design between its nets (block net names)}. Every copied component
    carries them (flat names) as
    "net_pairs", and Engine._gen_mos draws it with these instead of the pairs of the top design: the block was routed on the
    tracks its own design gave, and a pair that exists only inside the block is unknown at the top.
    pairing: {component: the mirror map the block drew it with (Engine.comp_pairing), block names}; carried as "block_pairing"
    (flat names, None = not mirrored) for the same reason."""
    dm, nm = inst["devmap"], inst["netmap"]
    pre = inst["name"]
    sh = lambda r: [round(r[0] + dx, 3), round(r[1] + dy, 3), round(r[2] + dx, 3), round(r[3] + dy, 3)]

    def tok(t):
        if t == "DUM":
            return t
        if t in dm:
            return dm[t]
        if "X" + t in dm:                                  # a resistor chain token (the name without the X)
            return dm["X" + t][1:]
        raise KeyError(f"{pre}: token {t} has no flat name")
    for cn, c in block_state["components"].items():
        if not c.get("box"):
            continue
        n = copy.deepcopy(c)
        n["devices"] = [tok(t) for t in c["devices"]]
        n["rows"] = [[tok(t) for t in row] for row in c["rows"]]
        if c.get("macro"):                                 # a pre-built cell: its pin columns carry flat net names at the top
            n["macro"] = {**c["macro"], "pins": [{**p_, "net": nm.get(p_["net"], p_["net"])} for p_ in c["macro"]["pins"]]}
        n["rings"] = [{**r, "net": nm.get(r["net"], r["net"])} for r in c["rings"]]
        n["box"] = {**c["box"], "x": round(c["box"]["x"] + dx, 3), "y": round(c["box"]["y"] + dy, 3)}
        n["fixed"], n["block"] = True, pre
        n["drawn"] = {k: block_state.get(k) for k in ("gen", "dummy_strips", "style")}   # Engine.opt: drawn as its block drew it
        if pairs is not None:
            n["net_pairs"] = [[nm.get(x, x), nm.get(y, y)] for x, y in pairs.get(cn, [])]
        if pairing is not None and cn in pairing:
            p_ = pairing[cn]
            n["block_pairing"] = None if p_ is None else {"mate": {tok(a): tok(b) for a, b in p_["mate"].items()},
                                                          "net": {nm.get(a, a): nm.get(b, b) for a, b in p_["net"].items()}}
        if ((c.get("style") or {}).get("build") or (block_state.get("style") or {}).get("build")) == "grid":
            n["net_alias"] = {v: k for k, v in nm.items() if v != k}      # the grid build orders pin bars by net name: the block's names
        if block_state.get("cap_dummies") != "shorted" and any("DUM" in row for row in c["rows"]):
            n["dummy_metal"] = True                        # a block laid out before 2026-11-26: Engine._gen_cap keeps its old metal
        top_state["components"][f"{pre}_{cn}"] = n
    for w in block_state["wires"]:
        top_state["wires"].append({**w, "id": f"{pre}.{w['id']}", "route": f"{pre}.{w['route']}", "net": nm[w["net"]], "rect": sh(w["rect"]),
                                   "block": pre})
    for v in block_state["vias"]:
        top_state["vias"].append({**v, "id": f"{pre}.{v['id']}", "route": f"{pre}.{v['route']}", "net": nm[v["net"]],
                                  "x": round(v["x"] + dx, 3), "y": round(v["y"] + dy, 3), "box": sh(v["box"]), "lo_pad": sh(v["lo_pad"]),
                                  "hi_pad": sh(v["hi_pad"]), "block": pre})
    return top_state
