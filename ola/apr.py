"""A digital part of a mixed-signal design as a synthesized standard-cell block (2026-12-01).

A sub-circuit of the design that is plain synchronous logic (a divider after the prescaler, error correction, a deserializer,
a decoder: skills/digital/README.md says which) need not be drawn transistor by transistor. It is replaced by a block that
is synthesized from a Verilog template (skills/digital/templates), placed and routed with open-source tools (yosys, OpenROAD:
ola/digital.py) on the sky130 standard cells:

  1. `boundary`  the nets through which the sub-circuit talks to the rest, and its two supply nets
  2. `wrapper`   a Verilog module around the template: the chosen parameters, unused inputs tied, unused outputs left open,
                 one port per boundary net
  3. digital.build -> a macro: GDS / Magic cell, DRC and LVS clean by itself, every pin a full-height met3 column
  4. `replace`   in the flat top design the transistors of the sub-circuit are taken out and the transistors of the standard
                 cells are put in (so LVS, extraction and simulation of the whole design work as for any other block);
                 in the partition the sub-circuit becomes ONE block
  5. `block_state` the layout state of that block: one pre-built component (Engine._gen_macro) with its pin columns as wires

The function of the new block is the template's, not a proof against the transistors it replaces: the template's own
testbench (skills/digital/tb), and after layout the bench of the whole design (the divider still divides, the converter
still converts), are the checks.
"""
import copy, json, os, re

from . import config as C
from . import design as DS
from . import hier as H

SKILL_DIR = os.path.join(C.ROOT, "skills", "digital")
POWER, GROUND = "VPWR", "VGND"
# Isolation: a keep-clear band around the standard cells inside the block's own box. Nothing else is placed or routed there
# (the pin columns cross it), so the logic keeps this distance from the analog blocks beside it on every side, on top of the
# gap between blocks. Its supply pins are its own columns: the top level joins them to the supply net at the pin, not through
# another block's rail.
HALO = 0.0     # um of empty band inside the block's box around the cells. 0: the macro carries its own p-tap ring tied to its ground
               # (digital.build(isolation_ring=True)) and the top level keeps its gap between blocks; set it above 0 for more distance


def templates():
    """The template index (skills/digital/index.json): {name: record}."""
    p = os.path.join(SKILL_DIR, "index.json")
    if not os.path.exists(p):
        return {}
    return {t["name"]: t for t in json.load(open(p))}


def _safe(name):
    return re.sub(r"[^A-Za-z0-9_]", "_", str(name))


def resolve(top, hier, partition, target):
    """`target`: a hierarchy path ("DV", "DEC.CH1") or the name of a partition block -> (instance name, sorted device list)."""
    try:
        node = H._find(hier["tree"], str(target).split("."))
    except Exception:
        node = None
    if node is not None and node.get("path") and H._all_devices(node):
        return "_".join(node["path"]), sorted(H._all_devices(node)), node
    for b in partition:
        if b["name"] == target:
            ds = list(b.get("devices", [])) + [d for r in b.get("roots", []) for d in H._all_devices(H._find(hier["tree"], r.split(".")))]
            return _safe(b["name"]), sorted(ds), None
    raise ValueError(f"'{target}' is neither a hierarchy path nor a block of the partition")


def boundary(top, devices):
    """The nets of `devices` that something else in the design also uses (or that are pins of the design), split into the
    supplies and the signals; and what would stop a standard-cell block: -> {"signals", "power", "ground", "internal", "why_not"}."""
    devs, inside = top["devices"], set(devices)
    mine, other = {}, set(top["pins"])
    for n, d in devs.items():
        for term, net in DS.terminals(d).items():
            if n in inside:
                mine.setdefault(net, []).append(f"{n}.{term}")
            else:
                other.add(net)
    sup = set(top["notes"].get("supply_nets") or [])
    shared = sorted(n for n in mine if n in other)
    gnd = [n for n in shared if n in sup and re.match(r"(A|D)?(VSS|GND)", n, re.I)]
    pwr = [n for n in shared if n in sup and n not in gnd]
    why = []
    kinds = {devs[d]["type"] for d in inside}
    if kinds - {"nfet", "pfet"}:
        why.append(f"it holds {sorted(kinds - {'nfet', 'pfet'})}: only transistor logic can become standard cells")
    models = {devs[d]["model"] for d in inside}
    if any("g5v0" in m or "03v3" in m or "05v0" in m for m in models):
        why.append("it has high-voltage devices; the standard cells here are the 1.8 V library")
    if len(pwr) != 1 or len(gnd) != 1:
        why.append(f"a standard-cell block has one supply and one ground; this one touches supplies {pwr} and grounds {gnd}")
    sig = [n for n in shared if n not in sup]
    ds_in = {n for n in sig if any(c.split(".")[1] in ("D", "S") for c in mine[n])}
    ds_out = {net for n, d in devs.items() if n not in inside for term, net in DS.terminals(d).items() if term in ("D", "S")} | set(top["pins"])
    return {"signals": sig, "power": pwr[0] if len(pwr) == 1 else None, "ground": gnd[0] if len(gnd) == 1 else None,
            "internal": sorted(n for n in mine if n not in other), "why_not": why,
            "driven_inside_only": sorted(n for n in sig if n in ds_in and n not in ds_out)}


def port_bits(ports):
    """digital.synth ports [{"name", "dir", "width"}] -> {bit name: dir}: a bus port `d` of width 4 is d[0] .. d[3]."""
    out = {}
    for p in ports:
        w = int(p.get("width", 1) or 1)
        d = "input" if str(p.get("dir", p.get("direction", ""))).lower().startswith("in") else "output"
        for i in range(w):
            out[p["name"] if w == 1 else f"{p['name']}[{i}]"] = d
    return out


def check_map(ports, port_nets, tie, bnd, unused=(), driven_inside=(), roles=None, net_type=None, driven_outside=(), tie_default=None):
    """Is `port_nets` {template port bit: net of the design} a complete connection of the block? -> list of problems (empty = fine).
    unused: boundary nets the new block does not need (an inverted clock the template makes itself). Only a net that something
    outside the block drives may be left out: a net only the old block drove (driven_inside) would float."""
    bits = port_bits(ports)
    bad = []
    for n in unused:
        if n in driven_inside:
            bad.append(f"net {n} is driven only by this sub-circuit: it cannot be left unconnected, map an output to it")
        if n in port_nets.values():
            bad.append(f"net {n} is both connected and listed as unused")
    for b in list(port_nets) + list(tie or {}):
        if b not in bits:
            bad.append(f"the template has no port '{b}' (ports: {sorted(bits)})")
    used = list(port_nets.values())
    for n in bnd["signals"]:
        if n not in used and n not in unused:
            bad.append(f"net {n} of the block is connected to no port (connect it, or list it in `unused` if the new block does not need this input)")
    for n in set(used):
        if used.count(n) > 1 and sum(1 for b, x in port_nets.items() if x == n and bits.get(b) == "output") > 1:
            bad.append(f"net {n} would be driven by more than one output")
        if n not in bnd["signals"] and n not in bnd["internal"]:
            bad.append(f"net {n} is not a net of this block (its nets: {bnd['signals']})")
    for b, n in port_nets.items():
        if bits.get(b) == "input" and n in driven_inside:
            bad.append(f"port '{b}' is an input but net {n} is driven only by this sub-circuit: nothing would drive it")
        if bits.get(b) == "output" and n in driven_outside:
            bad.append(f"port '{b}' is an output but net {n} is driven from outside the block: two drivers on one net. An input of the old "
                       f"block that the new one does not need goes into `unused`")
    # clocks go to clock inputs and nothing else: a clock (or an inverted clock) on a data or control input is sampled while it
    # changes, and a data net on the clock input clocks nothing sensible
    roles, net_type = roles or {}, net_type or {}
    role = lambda b_: roles.get(b_.split("[")[0])
    for b, n in port_nets.items():
        if bits.get(b) != "input" or not roles:
            continue
        if net_type.get(n) == "clock" and role(b) != "clock":
            bad.append(f"net {n} is a clock, but '{b}' is a {role(b) or 'data'} input, not the clock input: connect a clock only to the clock port "
                       f"({[x for x in bits if role(x) == 'clock']}). A second or inverted clock the standard cells do not need goes into `unused`; "
                       f"an input with no net of its own is tied (`tie`)")
        if role(b) == "clock" and net_type.get(n) not in ("clock", None) and n not in [x for x in net_type if net_type[x] == "clock"]:
            bad.append(f"'{b}' is the clock input but net {n} is a {net_type.get(n)} net: the clock nets of this block are "
                       f"{[x for x in bnd['signals'] if net_type.get(x) == 'clock']}")
    for n in unused:
        if n not in bnd["signals"]:
            bad.append(f"`unused` lists nets of the DESIGN that the new block leaves unconnected; '{n}' is not a boundary net of this block "
                       f"(an output port nobody needs is simply left out of `ports`)")
    for b, v in (tie or {}).items():                       # an unused input has ONE harmless value (index.json: tie_when_unused)
        if bits.get(b) == "output":                        # seen with Qwen 9B: `tie: {valid: 0}` ended as a yosys error
            bad.append(f"'{b}' is an OUTPUT of the template: outputs are never tied; one nobody needs is simply left out of `ports`")
            continue
        want = (tie_default or {}).get(b.split("[")[0])
        if want == "must be connected":
            bad.append(f"input '{b}' cannot be tied: the block does nothing useful without a real signal on it. If the circuit has no such "
                       f"signal, this template does not fit this sub-circuit")
        elif want is not None and int(v) != int(want):
            bad.append(f"input '{b}' is tied to {int(want)} when it is not used, not to {int(v)} (tie = {{'{b}': {int(want)}}})")
    for b, d in bits.items():
        if d == "input" and b not in port_nets and b not in (tie or {}):
            want = (tie_default or {}).get(b.split("[")[0])
            hint = f"tie = {{'{b}': {want}}}" if want in (0, 1) else f"tie = {{'{b}': 0 or 1}}"
            bad.append(f"input '{b}' is neither connected nor tied ({hint})")
    return bad


def wrapper(name, template, ports, params, port_nets, tie):
    """Verilog of the block: module <name> with one single-bit port per connected template bit, the template inside it."""
    bits = port_bits(ports)
    pin = {b: _safe(re.sub(r"\[(\d+)\]", r"_\1", b)) for b in port_nets}      # dout[3] -> dout_3: a plain name in Verilog, DEF and SPICE
    L = [f"// {name}: template {template} with {params or 'its default parameters'}; made by ola/apr.py",
         f"module {name} (" + ", ".join(pin[b] for b in port_nets) + ");"]
    for b in port_nets:
        L.append(f"  {'input' if bits[b] == 'input' else 'output'} {pin[b]};")
    conns = []
    for p in ports:
        w = int(p.get("width", 1) or 1)
        names = [p["name"]] if w == 1 else [f"{p['name']}[{i}]" for i in range(w)]
        sig = []
        for b in names:
            if b in port_nets:
                sig.append(pin[b])
            elif b in (tie or {}):
                sig.append("1'b1" if int(tie[b]) else "1'b0")
            else:
                sig.append(None)                           # an output nobody uses: left open, its logic is removed
        if all(x is None for x in sig):
            conns.append(f".{p['name']}()")
        elif w == 1:
            conns.append(f".{p['name']}({sig[0]})")
        else:
            wn = f"w_{_safe(p['name'])}"
            L.append(f"  wire [{w - 1}:0] {wn};")
            for i, x in enumerate(sig):
                if x is None:
                    continue
                L.append(f"  assign {x} = {wn}[{i}];" if not str(p.get("dir", p.get("direction", ""))).lower().startswith("in") else f"  assign {wn}[{i}] = {x};")
            conns.append(f".{p['name']}({wn})")
    par = ("#(" + ", ".join(f".{k}({v})" for k, v in (params or {}).items()) + ") ") if params else ""
    L.append(f"  {template} {par}u ({', '.join(conns)});")
    L.append("endmodule")
    return "\n".join(L) + "\n", pin


_NUM = re.compile(r"^([0-9.eE+-]+)([a-zA-Z]*)$")


def _um(v):
    """A W or L value of a SPICE line in um: 0.65, 650000u (the library's micro-micro form), 6.5e-07, 650n."""
    m = _NUM.match(str(v).strip())
    if not m:
        raise ValueError(f"cannot read the size '{v}'")
    x, unit = float(m.group(1)), m.group(2).lower()
    x *= {"": 1.0, "u": 1.0, "n": 1e-3, "p": 1e-6, "m": 1e3}.get(unit, 1.0)
    if x > 1e3:                                            # 650000u: the cell library writes um * 1e6
        x /= 1e6
    elif x < 1e-3:                                         # metres
        x *= 1e6
    return round(x, 4)


def spice_devices(path, cell):
    """The flat transistor netlist of a macro (digital.build: "netlist_spice") -> (pin list, [(name, model, D, G, S, B, w, l, m)])."""
    text = re.sub(r"\n\+", " ", open(path).read())
    m = re.search(rf"(?im)^\.subckt\s+{re.escape(cell)}\s+(.*?)$(.*?)^\.ends", text, re.S)
    if not m:
        raise ValueError(f"no .subckt {cell} in {path}")
    pins, out = m.group(1).split(), []
    for line in m.group(2).splitlines():
        t = line.split()
        if not t or t[0][0] in "*.":
            continue
        if t[0][0] not in "xXmM" or len(t) < 6:
            raise ValueError(f"unsupported line in the macro netlist: {line[:80]}")
        kv = {a.split("=")[0].lower(): a.split("=")[1] for a in t[6:] if "=" in a}
        model = t[5]
        if "fet" not in model:
            raise ValueError(f"the macro holds a device that is not a transistor ({model}): this cell is not supported")
        mult = int(float(kv.get("m", kv.get("mult", kv.get("nf", 1))) or 1))
        out.append((t[0], model, t[1], t[2], t[3], t[4], _um(kv["w"]), _um(kv["l"]), max(1, mult)))
    return pins, out


def replace(top, hier, partition, inst, old_devices, macro, pin_nets, node=None, tag=None):
    """Take `old_devices` out of the flat design and put the transistors of the macro in; the partition gets ONE block `inst`
    with them. pin_nets: {macro pin name: net of the design} (supplies included). Changes top, hier and partition in place.
    -> the new partition block."""
    devs = top["devices"]
    old = set(old_devices)
    pins, items = spice_devices(macro["netlist_spice"], macro["top"])
    miss = [p for p in pins if p not in pin_nets]
    if miss:
        raise ValueError(f"macro pins without a net of the design: {miss}")
    taken = {n for d_name, d in devs.items() if d_name not in old for n in DS.terminals(d).values()} | set(top["pins"])
    low = {n.lower() for n in taken}

    def net(n):
        if n in pin_nets:
            return pin_nets[n]
        f = f"{inst}_{_safe(n)}"
        while f.lower() in low and f not in made:
            f += "_a"
        made[f] = n
        return f
    made, new = {}, {}
    for name, model, d_, g_, s_, b_, w, l, m in items:
        dn = f"X{inst}_{_safe(name.lstrip('xXmM') or name)}"
        while dn in devs or dn in new:
            dn += "_a"
        new[dn] = {"type": "nfet" if "nfet" in model else "pfet", "model": model, "D": net(d_), "G": net(g_), "S": net(s_), "B": net(b_),
                   "w": w, "l": l, "m": m, "path": [inst, dn[1 + len(inst) + 1:]], "cell": f"apr_{macro['top']}"}
    for d in old:
        devs.pop(d, None)
    devs.update(new)
    # ---- the hierarchy tree: the replaced sub-circuit is gone from it (its devices no longer exist)
    def prune(n):
        n["devices"] = [d for d in n.get("devices", []) if d not in old]
        n["children"] = [c for c in n.get("children", []) if (prune(c) or True) and (c.get("devices") or c.get("children"))]
        n["n"] = len(n["devices"]) + sum(c.get("n", 0) for c in n["children"])
    prune(hier["tree"])
    hier.setdefault("apr", {})[inst] = {"devices": sorted(new), "cell": macro["top"]}
    # ---- the partition: every block loses the replaced devices; empty blocks go; the macro is one block
    keep = []
    for b in partition:
        roots = []
        for r in b.get("roots", []):
            try:
                if H._all_devices(H._find(hier["tree"], r.split("."))):
                    roots.append(r)
            except Exception:
                pass                                        # the path was pruned
        b2 = {**b, "roots": roots, "devices": [d for d in b.get("devices", []) if d not in old]}
        if b2["roots"] or b2["devices"]:
            keep.append(b2)
    blk = {"name": inst, "roots": [], "devices": sorted(new), "tag": tag, "apr": {"macro": macro["top"]}}
    partition[:] = keep + [blk]
    # ---- nets, notes and the netlist of the flat design follow the devices
    conn = {}
    for n, d in devs.items():
        for term, x in DS.terminals(d).items():
            conn.setdefault(x, []).append(f"{n}.{term}")
    nets = {}
    for x, c in conn.items():
        info = copy.deepcopy(top["nets"].get(x)) if x in top["nets"] else {"type": "signal", "is_pin": x in top["pins"], "carries": "voltage",
                                                                           "sensitive": False, "matched_with": None, "inside_block": inst}
        info["connections"] = c
        nets[x] = info
    for x in top["pins"]:
        nets.setdefault(x, {**copy.deepcopy(top["nets"].get(x, {"type": "signal", "carries": "voltage", "sensitive": False, "matched_with": None})),
                            "connections": [], "is_pin": True})
    top["nets"] = nets
    nt = top["notes"]
    nt["matching"] = [m_ for m_ in nt.get("matching", []) if all(d in devs for d in m_.get("devices", []))]
    nt["matched_net_pairs"] = [p for p in nt.get("matched_net_pairs", []) if p[0] in nets and p[1] in nets]
    for k in ("sensitive_nets", "supply_nets", "bias_nets", "noisy_nets"):
        if isinstance(nt.get(k), list):
            nt[k] = [x for x in nt[k] if x in nets]
    for x, info in nets.items():
        if info.get("matched_with") and info["matched_with"] not in nets:
            info["matched_with"] = None
    top["netlist"] = H.flat_netlist(top["name"], top["pins"], devs)
    hier["_devs"] = devs
    return blk


def macro_component(macro, pin_nets, devices):
    """The one component of a synthesized block (Engine._gen_macro reads "macro")."""
    W, Hh = macro["size_um"]
    h = HALO
    Wb, Hb = round(W + 2 * h, 3), round(Hh + 2 * h, 3)
    mv = lambda r: [round(r[0] + h, 3), round(r[1] + h, 3), round(r[2] + h, 3), round(r[3] + h, 3)]
    return {"devices": list(devices), "rows": [], "rings": [], "fixed": True, "orient": "R0", "offset": None,
            "box": {"x": 0.0, "y": 0.0, "w": Wb, "h": Hb},
            "macro": {"cell": macro["top"], "mag_dir": macro["mag_dir"], "size_um": [Wb, Hb], "origin": [h, h], "cell_size_um": [W, Hh],
                      "gds": macro.get("gds"),
                      "pins": [{"net": pin_nets[p["name"]], "x": round(p["x"] + h, 3), "y0": 0.0, "y1": Hb, "width": p.get("width", 0.4),
                                "name": p["name"]} for p in macro["pins"]],
                      "obstructions": {k: [mv(r) for r in v] for k, v in (macro.get("obstructions") or {}).items() if k in ("met2", "met3")}}}


def block_state(design, macro, pin_nets, work):
    """The finished layout state of a synthesized block for its Design (the block's own net names): the macro as one
    component, each pin column drawn as a met3 wire over the macro's own column, and the pin labels. -> (state, engine)"""
    from .engine import Engine
    from .state import StateStore
    st = StateStore(design.name, work)
    eng = Engine(design, st, os.path.join(work, "work"))
    st.s["components"]["APR"] = macro_component(macro, pin_nets, sorted(design.devices))
    st.s["stage"] = "verification"
    st.s["floorplan_approved"] = True
    st.version += 1
    seen = set()
    for p in st.s["components"]["APR"]["macro"]["pins"]:      # the columns over the whole box: through the keep-clear band too
        net, w = p["net"], float(p.get("width", 0.4))
        eng.route(net, "met3", [[p["x"], round(p["y0"] + w / 2, 3)], [p["x"], round(p["y1"] - w / 2, 3)]], w, extend=False)
        if net in design.pins and net not in seen:
            eng.add_pin(net, "met3", p["x"], round(p["y1"] - 0.2 - w / 2, 3))
            seen.add(net)
    return st.s, eng
