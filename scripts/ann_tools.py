#!/usr/bin/env python3
"""Layout labels (schema pll_layout_ann_v1) for the designs of Test_data/sky130-analog-designs: netlists, checks, guides.

  python3 scripts/ann_tools.py list                         the twelve designs: netlist, label folder, label status
  python3 scripts/ann_tools.py canon [design ...]           write <label folder>/netlist.spice: the design's own netlist made
                                                            canonical (parameters resolved, unused cells dropped, the i_ prefix of
                                                            internal nets removed). LDO, DAC, bandgap; the ADCs have theirs.
  python3 scripts/ann_tools.py dump <design> [cell ...]     one line per device / instance of the cells (default: all)
  python3 scripts/ann_tools.py check <design>               validate <label folder>/annotations.json against the netlist
  python3 scripts/ann_tools.py guide <design>               check, then write <label folder>/LAYOUT_GUIDE.md

Names in the labels are the names `dump` prints: device = instance name without the leading X; nets as in the netlist.
The label format is the one of the PLL and ADC datasets (adc_sizing/paper_designs/layout_ann/BRIEF.md); the label kinds and
net classes below add what LDOs, DACs and bandgaps need.
"""
import json, os, re, sys

SRC = os.environ.get("SKY130_DESIGNS", "/home/USER/Analog_layout/Test_data/sky130-analog-designs")
# design -> (family, source netlist, label folder, top cell or None = last cell)
DESIGNS = {
    "ldo_leung2004": ("ldo", "ldo/paper_designs/leung2004/ref/leung2004.spice", "ldo/paper_designs/leung2004/layout"),
    "ldo_yan2008": ("ldo", "ldo/paper_designs/yan2008/ref/yan2008.spice", "ldo/paper_designs/yan2008/layout"),
    "ldo_rinconmora1998": ("ldo", "ldo/paper_designs/rinconmora1998/ref/rinconmora1998.spice", "ldo/paper_designs/rinconmora1998/layout"),
    "dac_chin1994": ("dac", "dac/paper_designs/chin1994/ref/dac.spice", "dac/paper_designs/chin1994/layout"),
    "dac_wu2008": ("dac", "dac/paper_designs/wu2008/ref/dac.spice", "dac/paper_designs/wu2008/layout"),
    "dac_deveugele2006": ("dac", "dac/paper_designs/deveugele2006/ref/dac.spice", "dac/paper_designs/deveugele2006/layout"),
    "bgr_B22": ("bandgap", "bandgap/sizing/03_sizing_p2/B22/bgr_B22_sky130.spice", "bandgap/sizing/06_layout_labels/B22"),
    "bgr_B16": ("bandgap", "bandgap/sizing/03_sizing_p2/B16/bgr_B16_sky130.spice", "bandgap/sizing/06_layout_labels/B16"),
    "bgr_B21": ("bandgap", "bandgap/sizing/03_sizing_p2/B21/bgr_B21_sky130.spice", "bandgap/sizing/06_layout_labels/B21"),
    "adc_vanelzakker2010": ("adc", "adc/variants/vanelzakker2010/base/netlist.spice", "adc/variants/vanelzakker2010/base/layout"),
    "adc_prefasi2009": ("adc", "adc/variants/prefasi2009/base/netlist.spice", "adc/variants/prefasi2009/base/layout"),
    "adc_ryu2007": ("adc", "adc/variants/ryu2007/base/netlist.spice", "adc/variants/ryu2007/base/layout"),
}
KINDS = {"diff_pair", "cross_coupled", "matched_pair", "matched_switch", "replica", "ring_stage", "delay_match", "comparator", "sampling_switch", "repeated_slice",
         "current_mirror", "matched_bias", "cascode", "bias", "matched_res", "matched_cap", "cap_dac", "matched_array", "cap_bank", "loop_filter", "resistor", "decap",
         "well_iso", "guard_ring", "isolate", "sensitive_device", "digital", "driver",
         # added for LDOs, DACs and bandgaps
         "pass_device", "current_source_array", "switch_pair", "bjt_array", "compensation", "feedback_divider", "startup", "error_amp", "buffer"}
NET_CLS = {"sensitive", "reference", "bias", "clock", "comparator_out", "differential", "digital", "high_current", "supply", "analog", "cp_ctrl", "noisy"}
CELL_CLS = {"analog", "digital", "mixed", "passive", "struct"}
SUPPLY = re.compile(r"^(A|D)?(VDD|VSS|GND|VCC|VPWR|VGND|VREG)\w*$", re.I)


def label_dir(d):
    return os.path.join(SRC, DESIGNS[d][2])


def netlist_path(d):
    fam, src, lab = DESIGNS[d]
    return os.path.join(SRC, src) if fam == "adc" else os.path.join(SRC, lab, "netlist.spice")


# ----------------------------------------------------------------------------------------- netlist
def _join(text):
    out = []
    for l in text.splitlines():
        if l.startswith("+") and out:
            out[-1] += " " + l[1:].strip()
        else:
            out.append(l.rstrip())
    return out


def _val(expr, env):
    """A parameter value: a number, {name} or a simple expression of parameters."""
    s = str(expr).strip().strip("'").strip("{}").strip()
    try:
        return float(s)
    except ValueError:
        pass
    names = {k.lower(): v for k, v in env.items()}
    try:
        return float(eval(re.sub(r"[A-Za-z_]\w*", lambda m: repr(names[m.group(0).lower()]) if m.group(0).lower() in names else m.group(0), s),
                          {"__builtins__": {}}, {"sqrt": lambda x: x ** 0.5, "max": max, "min": min, "abs": abs}))
    except Exception:
        raise ValueError(f"cannot evaluate parameter '{expr}' with {env}")


def parse_raw(text):
    """-> ({cell: {"ports", "defaults", "lines": [(name, nodes, ref, params)], "order"}}, cell order)."""
    cells, cur, order = {}, None, []
    for l in _join(text):
        t = l.split()
        if not t or t[0].startswith("*"):
            continue
        k = t[0].lower()
        if k == ".subckt":
            pos = [w for w in t[2:] if "=" not in w]
            cur = {"ports": pos, "defaults": dict(w.split("=", 1) for w in t[2:] if "=" in w), "lines": []}
            cells[t[1]] = cur
            order.append(t[1])
        elif k == ".ends":
            cur = None
        elif k.startswith("."):
            continue
        elif cur is not None:
            pos = [w for w in t[1:] if "=" not in w]
            cur["lines"].append((t[0], pos[:-1], pos[-1], dict(w.split("=", 1) for w in t[1:] if "=" in w)))
    return cells, order


def canonical(text, top=None):
    """The netlist with every parameter a number, only the cells the top cell uses, internal nets without the i_ prefix."""
    cells, order = parse_raw(text)
    top = top or order[-1]
    out, made = [], {}
    strip = lambda n: n[2:] if n.startswith("i_") else n

    def build(cell, over):
        c = cells[cell]
        env = {}
        for k, v in c["defaults"].items():
            env[k] = _val(over.get(k, v), env) if k in over else _val(v, env)
        key = (cell, tuple(sorted((k, round(v, 9)) for k, v in env.items())))
        if key in made:
            return made[key]
        name = cell if not any(k[0] == cell for k in made) else f"{cell}_{sum(1 for k in made if k[0] == cell) + 1}"
        made[key] = name
        ports = [strip(p) for p in c["ports"]]
        if len(set(p.lower() for p in ports)) != len(ports):
            raise ValueError(f"{cell}: ports clash after removing i_")
        body = []
        for nm, nodes, ref, par in c["lines"]:
            if nm[0].upper() != "X":
                raise ValueError(f"{cell}: element {nm} is not a sub-circuit / PDK device instance")
            nodes = [strip(n) for n in nodes]
            if ref in cells:
                sub = build(ref, {k: _val(v, env) for k, v in par.items()})
                body.append(f"{nm} {' '.join(nodes)} {sub}")
            else:
                p = {k: _val(v, env) for k, v in par.items()}
                keep = [k for k in p if k.lower() in ("w", "l", "nf", "m", "mult")]
                body.append(f"{nm} {' '.join(nodes)} {ref} " + " ".join(f"{k}={p[k]:.6g}" for k in keep))
        out.append(f".subckt {name} {' '.join(ports)}\n" + "\n".join(body) + "\n.ends\n")
        return name
    build(top, {})
    return "\n".join(out), made[next(k for k in made if k[0] == top)]


def load(d):
    """Cells of a design as the labels see them: {cell: {"ports", "devices": [{name, kind, model|cell, nets, w, l, m}]}}, top."""
    cells, order = parse_raw(open(netlist_path(d)).read())
    out = {}
    for cn in order:
        devs = []
        for nm, nodes, ref, par in cells[cn]["lines"]:
            name = nm[1:] if nm[0] in "Xx" else nm
            p = {k.lower(): v for k, v in par.items()}
            if ref in cells:
                devs.append({"name": name, "kind": "inst", "cell": ref, "nets": nodes})
            else:
                f = lambda k: float(p[k]) if k in p else None
                m = int((f("m") or 1) * (f("nf") or 1)) if "fet" in ref else int(max(f("m") or 1, f("mult") or 1))
                devs.append({"name": name, "kind": "pmos" if "pfet" in ref else "nmos" if "nfet" in ref else "res" if "__res" in ref else "cap" if "__cap" in ref else "pnp" if "pnp" in ref else "dev",
                             "model": ref.replace("sky130_fd_pr__", ""), "nets": nodes, "w": (f("w") / (f("nf") or 1)) if f("w") else None, "l": f("l"), "m": m})
        out[cn] = {"ports": cells[cn]["ports"], "devices": devs}
    used = {x["cell"] for c in out.values() for x in c["devices"] if x["kind"] == "inst"}
    tops = [c for c in order if c not in used]
    return out, (tops[-1] if tops else order[-1])


def cell_nets(c):
    return set(c["ports"]) | {n for x in c["devices"] for n in x["nets"]}


def count(cells, cell):
    return sum(count(cells, x["cell"]) if x["kind"] == "inst" else x["m"] for x in cells[cell]["devices"])


def dump(d, which=()):
    cells, top = load(d)
    L = [f"# {d}: top cell {top}, {len(cells)} cells, {count(cells, top)} devices (fingers / units) flat"]
    for cn, c in cells.items():
        if which and cn not in which:
            continue
        L.append(f"\n.cell {cn}  ports: {' '.join(c['ports'])}   ({count(cells, cn)} devices flat)")
        for x in c["devices"]:
            if x["kind"] == "inst":
                L.append(f"  {x['name']:<10} inst {x['cell']:<12} " + " ".join(f"{p}={n}" for p, n in zip(cells[x['cell']]['ports'], x["nets"])))
            elif x["kind"] in ("pmos", "nmos"):
                L.append(f"  {x['name']:<10} {x['kind']} {x['model']:<18} d={x['nets'][0]} g={x['nets'][1]} s={x['nets'][2]} b={x['nets'][3]}  W={x['w']:g} L={x['l']:g} m={x['m']}")
            elif x["kind"] == "pnp":
                L.append(f"  {x['name']:<10} pnp  {x['model']:<18} c={x['nets'][0]} b={x['nets'][1]} e={x['nets'][2]}  m={x['m']}")
            else:
                sz = (f"W={x['w']:g} " if x["w"] else "") + (f"L={x['l']:g} " if x["l"] else "") + f"m={x['m']}"
                L.append(f"  {x['name']:<10} {x['kind']:<4} {x['model']:<18} " + " ".join(x["nets"]) + "  " + sz)
    return "\n".join(L)


# ----------------------------------------------------------------------------------------- labels
def check(d):
    """Problems of <label folder>/annotations.json (empty list = valid) and its counts."""
    p = os.path.join(label_dir(d), "annotations.json")
    if not os.path.exists(p):
        return [f"no {p}"], {}
    try:
        a = json.load(open(p))
    except Exception as e:
        return [f"not JSON: {e}"], {}
    cells, top = load(d)
    bad = []
    if a.get("schema") != "pll_layout_ann_v1":
        bad.append("schema must be pll_layout_ann_v1")
    if a.get("top") != top:
        bad.append(f"top must be '{top}'")
    if not a.get("general"):
        bad.append("general: design-wide rules are missing")
    ac = a.get("cells", {})
    for cn in cells:
        if cn not in ac:
            bad.append(f"cell {cn} is missing")
    n_g = n_r = n_n = n_s = 0
    for cn, c in ac.items():
        if cn not in cells:
            bad.append(f"cell {cn} is not in the netlist")
            continue
        names = {x["name"] for x in cells[cn]["devices"]}
        nets = cell_nets(cells[cn])
        if not c.get("role"):
            bad.append(f"{cn}: role missing")
        if c.get("cls") not in CELL_CLS:
            bad.append(f"{cn}: cls must be one of {sorted(CELL_CLS)}")
        tags = set()
        for g in c.get("groups", []):
            n_g += 1
            t = g.get("tag")
            if not t or t in tags:
                bad.append(f"{cn}: group tag missing or used twice: {t}")
            tags.add(t)
            if g.get("kind") not in KINDS:
                bad.append(f"{cn}/{t}: unknown kind {g.get('kind')}")
            if not g.get("note"):
                bad.append(f"{cn}/{t}: note missing")
            miss = [x for x in g.get("devices", []) if x not in names]
            if miss or not g.get("devices"):
                bad.append(f"{cn}/{t}: devices not in the cell: {miss or 'none given'}")
        for g in c.get("guard_rings", []):
            n_r += 1
            t = g.get("tag")
            if not t or t in tags:
                bad.append(f"{cn}: ring tag missing or used twice: {t}")
            tags.add(t)
            if not g.get("note") or not g.get("type"):
                bad.append(f"{cn}/{t}: type and note are required")
            miss = [x for x in g.get("around", []) if x != "*" and x not in names]
            if miss or not g.get("around"):
                bad.append(f"{cn}/{t}: around: not in the cell: {miss or 'none given'}")
        seen = set()
        for n in c.get("nets", []):
            n_n += 1
            if n.get("net") not in nets:
                bad.append(f"{cn}: net {n.get('net')} is not in the cell")
            if n.get("net") in seen:
                bad.append(f"{cn}: net {n.get('net')} labelled twice")
            seen.add(n.get("net"))
            if n.get("cls") not in NET_CLS:
                bad.append(f"{cn}: net {n.get('net')}: unknown class {n.get('cls')}")
            if not n.get("rule"):
                bad.append(f"{cn}: net {n.get('net')}: rule missing")
            n_s += n.get("cls") == "sensitive"
            for m in re.findall(r"[Ee]qual[- ]length(?: ?/ ?load)? with (\w+)", n.get("rule", "")):
                if m not in nets:
                    bad.append(f"{cn}: net {n.get('net')}: 'equal length with {m}' names a net that is not in the cell")
    fp = a.get("floorplan", {})
    insts = {x["name"] for x in cells[top]["devices"]}
    cov = [i for b in fp.get("blocks", []) for i in b.get("insts", [])]
    for i in cov:
        if i not in insts:
            bad.append(f"floorplan: {i} is not a device / instance of the top cell")
    if len(cov) != len(set(cov)):
        bad.append("floorplan: an instance is in two blocks")
    if insts - set(cov):
        bad.append(f"floorplan: top-level devices / instances in no block: {sorted(insts - set(cov))[:12]}")
    return bad, {"cells": len(ac), "groups": n_g, "guard_rings": n_r, "nets": n_n, "sensitive_nets": n_s, "floorplan_blocks": len(fp.get("blocks", []))}


def guide(d):
    a = json.load(open(os.path.join(label_dir(d), "annotations.json")))
    cells, top = load(d)
    L = [f"# Layout guide: {d}", "", f"Top cell `{a['top']}`, {len(cells)} cells, {count(cells, top)} devices flat. Labels: `annotations.json` (schema `{a['schema']}`); "
         "netlist: `netlist.spice` (ADC: `../netlist.spice`). Device names are instance names without the leading X.", "", "## Design-wide rules", ""]
    L += [f"- {g}" for g in a.get("general", [])]
    fp = a.get("floorplan", {})
    L += ["", "## Floorplan", "", "| Block | Instances | Note |", "|---|---|---|"]
    L += [f"| {b['tag']} | {', '.join(b['insts'])} | {b.get('note', '')} |" for b in fp.get("blocks", [])]
    L += [""] + [f"- {n}" for n in fp.get("notes", [])]
    sens = [(cn, n) for cn, c in a["cells"].items() for n in c.get("nets", []) if n["cls"] == "sensitive"]
    if sens:
        L += ["", "## Sensitive nets (shield them)", "", "| Cell | Net | Rule |", "|---|---|---|"]
        L += [f"| {cn} | `{n['net']}` | {n['rule']} |" for cn, n in sens]
    for cn, c in a["cells"].items():
        L += ["", f"## Cell `{cn}` ({c.get('cls')})", "", c.get("role", ""), ""]
        if c.get("groups"):
            L += ["| Tag | Kind | Devices | Match / pattern | Dummies | Note |", "|---|---|---|---|---|---|"]
            L += [f"| {g['tag']} | {g['kind']} | {' '.join(g['devices'])} | {'; '.join(x for x in (g.get('match'), g.get('pattern'), g.get('orient')) if x)} | {g.get('dummies', '')} | {g['note']} |"
                  for g in c["groups"]]
        if c.get("guard_rings"):
            L += ["", "| Ring | Around | Type | Why |", "|---|---|---|---|"]
            L += [f"| {g['tag']} | {' '.join(g['around'])} | {g['type']} | {g['note']} |" for g in c["guard_rings"]]
        if c.get("nets"):
            L += ["", "| Net | Class | Routing rule |", "|---|---|---|"]
            L += [f"| `{n['net']}` | {n['cls']} | {n['rule']} |" for n in c["nets"]]
        L += [""] + [f"- {n}" for n in c.get("notes", [])]
    open(os.path.join(label_dir(d), "LAYOUT_GUIDE.md"), "w").write("\n".join(L) + "\n")


def main():
    a = sys.argv[1:]
    if not a or a[0] == "list":
        for d, (fam, src, lab) in DESIGNS.items():
            has = os.path.exists(os.path.join(SRC, lab, "annotations.json"))
            bad, n = check(d) if has else ([], {})
            print(f"{d:<22} {fam:<8} labels: {'yes' if has else 'NO '} {('valid ' + json.dumps(n)) if has and not bad else (str(len(bad)) + ' problems') if has else ''}  {lab}")
    elif a[0] == "canon":
        for d in a[1:] or [x for x, v in DESIGNS.items() if v[0] != "adc"]:
            fam, src, lab = DESIGNS[d]
            text, top = canonical(open(os.path.join(SRC, src)).read())
            os.makedirs(os.path.join(SRC, lab), exist_ok=True)
            head = f"* {d}: canonical netlist for the layout labels, made from {src} by OpenLayout-A/scripts/ann_tools.py canon\n" \
                   "* (parameters resolved, only the cells the top cell uses, internal nets without the i_ prefix). Top cell: " + top + "\n"
            open(os.path.join(SRC, lab, "netlist.spice"), "w").write(head + text)
            cells, t2 = load(d)
            print(f"{d}: top {t2}, {len(cells)} cells, {count(cells, t2)} devices flat -> {os.path.join(lab, 'netlist.spice')}")
    elif a[0] == "dump":
        print(dump(a[1], a[2:]))
    elif a[0] in ("check", "guide"):
        bad, n = check(a[1])
        for b in bad:
            print("PROBLEM", b)
        print(f"{a[1]}: {len(bad)} annotation problems; {json.dumps(n)}")
        if a[0] == "guide" and not bad:
            guide(a[1])
            print("wrote", os.path.join(label_dir(a[1]), "LAYOUT_GUIDE.md"))
        sys.exit(1 if bad else 0)


if __name__ == "__main__":
    main()
