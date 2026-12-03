"""What an extracted netlist says about one net: the two kinds of parasitic capacitance, and the wire resistance.

  cap_table(pex, design)          {net: {"total_fF", "to_ground_fF", "coupling_fF", "partners": [[net, fF], ...]}}
       to_ground: capacitance to the substrate and to the nets that do not move (supply, bias); it only slows the net
       coupling:  capacitance to other signals; it slows the net AND carries their edges onto it (about double between
                  two nets that switch in opposite directions)
  res_table(rc, design, nets)     {net: {"driver_to_load_ohm", "wire_only_ohm", "gate_poly_ohm", "pin_to_devices_ohm", ...}}
       from the R+C netlist of Magic extresist: a net is a mesh of resistors between sub-nodes (NET.n3, NET.t7)
  critical_nets(design)           the nets worth looking at first: feedback loops, clocks, sensitive nets, matched pairs
  report(design, pex, rc, nets)   both tables for the critical nets (or the nets asked for), largest first
"""
import collections, re

SUB = re.compile(r"\.[tn]\d+$")
VAL = {"a": 1e-3, "f": 1.0, "p": 1e3, "n": 1e6, "u": 1e9, "": 1e15}


def base(n):
    return SUB.sub("", n)


def _fF(tok):
    m = re.fullmatch(r"([-+0-9.eE]+)([afpnuAFPNU]?)[fF]?", tok)
    return float(m.group(1)) * VAL[m.group(2).lower()] if m else None


def read(path):
    """(pins, devices [(name, model, nets, params)], caps [(a, b, fF)], resistors [(a, b, ohm)]) of an extracted netlist."""
    txt = re.sub(r"\n\+", " ", open(path).read()).splitlines()
    pins, devs, caps, res = [], [], [], []
    for l in txt:
        t = l.split()
        if not t:
            continue
        k = t[0][0].upper()
        if t[0].lower() == ".subckt":
            pins = t[2:]
        elif k == "X":
            i = next((j for j, x in enumerate(t) if x.lower().startswith("sky130_fd_pr__")), None)
            if i:
                devs.append((t[0], t[i].lower().replace("sky130_fd_pr__", ""), t[1:i], {a.split("=")[0].lower(): a.split("=")[1] for a in t[i + 1:] if "=" in a}))
        elif k == "C" and len(t) >= 4:
            v = _fF(t[3])
            if v is not None:
                caps.append((t[1], t[2], v))
        elif k == "R" and len(t) >= 4:
            try:
                res.append((t[1], t[2], float(t[3])))
            except ValueError:
                pass
    return pins, devs, caps, res


def quiet_nets(design):
    q = {"VSUBS", "0"}
    if design is not None:
        q |= {n for n in design.nets if design.net_type(n) in ("supply", "bias")}
    return q


def cap_table(pex, design=None, quiet=None):
    quiet = quiet_nets(design) if quiet is None else set(quiet)
    _, _, caps, _ = read(pex)
    T = collections.defaultdict(lambda: {"total_fF": 0.0, "to_ground_fF": 0.0, "coupling_fF": 0.0, "partners": collections.defaultdict(float)})
    for a, b, v in caps:
        a, b = base(a), base(b)
        if a == b:
            continue
        for n, o in ((a, b), (b, a)):
            r = T[n]
            r["total_fF"] += v
            r["to_ground_fF" if o in quiet else "coupling_fF"] += v
            r["partners"][o] += v
    out = {}
    for n, r in T.items():
        out[n] = {"total_fF": round(r["total_fF"], 2), "to_ground_fF": round(r["to_ground_fF"], 2), "coupling_fF": round(r["coupling_fF"], 2),
                  "partners": [[o, round(v, 2)] for o, v in sorted(r["partners"].items(), key=lambda kv: -kv[1])]}
    return out


def critical_nets(design):
    from . import checks as K
    crit = set(K.all_loop_nets(design))
    for n, r in design.nets.items():
        if design.net_type(n) == "clock" or r.get("sensitive"):
            crit.add(n)
    for a, b in design.matched_net_pairs():
        crit |= {a, b}
    return {n for n in crit if n in design.nets and design.net_type(n) not in ("supply",)}


def res_table(rc, design=None, nets=None, max_nodes=4000):
    """Wire resistance per net from an R+C netlist. For a signal net: the largest resistance between a node that drives it
    (a drain or source) and a node it loads (a gate, a capacitor plate), with and without the gate poly (extresist lumps
    the whole poly finger into one resistor at the gate, about three times what a distributed gate presents). For a net
    that is a pin: the resistance from the pin to the drains / sources on it (the supply path)."""
    import numpy as np
    pins, devs, _, res = read(rc)
    byn = collections.defaultdict(list)
    for a, b, v in res:
        if base(a) == base(b):
            byn[base(a)].append((a, b, v))
    role = collections.defaultdict(set)                          # node -> {"ds", "g", "c", "r"}
    wsd = collections.defaultdict(float)                         # node -> width of the transistor fingers whose drain / source it is
    for name, model, dn, par in devs:
        for k, n in enumerate(dn):
            role[n].add(("ds", "g", "ds", "b")[k] if "fet" in model and len(dn) == 4 else "c" if "cap" in model else "r")
            if "fet" in model and len(dn) == 4 and k in (0, 2):
                try:
                    wsd[n] += float(par.get("w", 1.0)) * float(par.get("m", 1.0) or 1.0)
                except ValueError:
                    wsd[n] += 1.0
    out = {}
    for net in (nets if nets is not None else sorted(byn)):
        R = byn.get(net)
        if not R:
            continue
        nodes = sorted({a for a, _, _ in R} | {b for _, b, _ in R})
        if len(nodes) > max_nodes:
            out[net] = {"pieces": len(R), "note": f"{len(nodes)} nodes: too large to solve"}
            continue
        ix = {n: i for i, n in enumerate(nodes)}
        deg = collections.Counter(x for a, b, _ in R for x in (a, b))
        poly = lambda a, b: any(deg[x] == 1 and role.get(x) == {"g"} for x in (a, b))
        rec = {"pieces": len(R), "total_ohm": round(sum(v for *_, v in R)), "largest_piece_ohm": round(max(v for *_, v in R))}
        gp = [v for a, b, v in R if poly(a, b)]
        if gp:
            rec["gate_poly_ohm"] = round(max(gp))

        def lap(wire_only):
            G = np.zeros((len(nodes), len(nodes)))
            for a, b, v in R:
                g = 1.0 / max(1e-3 if (wire_only and poly(a, b)) else v, 1e-3)
                i, j = ix[a], ix[b]
                G[i, i] += g; G[j, j] += g; G[i, j] -= g; G[j, i] -= g
            return np.linalg.pinv(G)
        drv = [n for n in nodes if "ds" in role.get(n, ())]
        load = [n for n in nodes if role.get(n, set()) & {"g", "c"}]
        is_pin = net in pins and net in ix
        if is_pin and drv:
            P = lap(True)
            v = sorted(P[ix[net], ix[net]] + P[ix[d], ix[d]] - 2 * P[ix[net], ix[d]] for d in drv)
            rec["pin_to_devices_ohm"] = {"median": round(float(v[len(v) // 2]), 1), "max": round(float(v[-1]), 1), "terminals": len(v)}
            # what a current through the pin sees: all the drains / sources on the net draw it together, each in proportion to its
            # device width (one finger's own strip is tens of ohms; a thousand of them side by side are not)
            J = np.zeros(len(nodes))
            tot = sum(wsd.get(d, 1.0) for d in drv)
            for d in drv:
                J[ix[d]] -= wsd.get(d, 1.0) / tot
            J[ix[net]] += 1.0
            rec["pin_to_all_devices_ohm"] = round(float(J @ P @ J), 4)
        if drv and load and (design is None or design.net_type(net) not in ("supply",)):
            for key, wo in (("driver_to_load_ohm", False), ("wire_only_ohm", True)):
                P = lap(wo)
                rec[key] = round(float(max(P[ix[d], ix[d]] + P[ix[q], ix[q]] - 2 * P[ix[d], ix[q]] for d in drv for q in load)), 1)
        out[net] = rec
    return out


def load_paths(rc, currents, max_nodes=9000):
    """The path of a load current through the wires of a net, from an R+C netlist. currents: {net: mA}.
    Per net: the resistance between the pin and all drains / sources on the net taken together (each draws in proportion to its
    device width), the voltage that the current drops on it, and the SENSE ERROR: the part of that drop that also lies between
    the pin and a terminal that only senses the net (a resistor of a divider, a gate, a capacitor plate). A divider connected
    at the far end of the power strap regulates that point, and the pin is lower by the drop of the strap between them."""
    import numpy as np
    pins, devs, _, res = read(rc)
    byn = collections.defaultdict(list)
    for a, b, v in res:
        if base(a) == base(b) and base(a) in currents:
            byn[base(a)].append((a, b, v))
    wsd, sense = collections.defaultdict(float), collections.defaultdict(set)
    # the transistors the load current flows THROUGH have drain and source on two current nets (a pass device between input and
    # output). When there are such devices only they draw: a bias device with its source on the supply does not take a share of
    # 100 mA through its thin branch (that put 1.5 ohm of "shared path" on a supply whose pass device saw 0.23 ohm)
    through = any("fet" in model and len(dn) == 4 and base(dn[0]) in currents and base(dn[2]) in currents and base(dn[0]) != base(dn[2])
                  for _, model, dn, _ in devs)
    for name, model, dn, par in devs:
        fet = "fet" in model and len(dn) == 4
        carries = fet and (not through or (base(dn[0]) in currents and base(dn[2]) in currents and base(dn[0]) != base(dn[2])))
        for k, n in enumerate(dn):
            if base(n) not in currents:
                continue
            if fet and k in (0, 2) and not carries:
                # a drain or source of a device the load current does NOT flow through. On a supply it is a branch (judged by
                # RT-20). On any other current net it SENSES the net like a gate does: an amplifier whose sources stand on the
                # regulated output (0.13 ohm from the pin inside the pass device: load regulation 46 times the schematic's)
                sense[n].add("source or drain of another device")
                continue
            if fet and k in (0, 2):
                try:
                    wsd[n] += float(par.get("w", 1.0)) * float(par.get("m", 1.0) or 1.0)
                except ValueError:
                    wsd[n] += 1.0
            elif not (fet and k == 3):                          # a gate, a resistor end, a capacitor plate (not a body tie)
                sense[n].add("gate" if fet else "capacitor" if "cap" in model else "resistor" if "res" in model else model)
    out = {}
    for net, i_ma in currents.items():
        R = byn.get(net)
        if net not in pins:
            out[net] = {"current_mA": i_ma, "note": "not a pin of this cell: the current enters through a device, not measured here"}
            continue
        if not R:
            out[net] = {"current_mA": i_ma, "note": "no wire resistance extracted on this net"}
            continue
        nodes = sorted({a for a, _, _ in R} | {b for _, b, _ in R})
        if net not in nodes or len(nodes) > max_nodes:
            out[net] = {"current_mA": i_ma, "note": f"{len(nodes)} nodes: not solved"}
            continue
        ix = {n: i for i, n in enumerate(nodes)}
        G = np.zeros((len(nodes), len(nodes)))
        for a, b, v in R:
            g = 1.0 / max(v, 1e-3)
            i, j = ix[a], ix[b]
            G[i, i] += g; G[j, j] += g; G[i, j] -= g; G[j, i] -= g
        drv = [n for n in nodes if wsd.get(n)]
        if not drv:
            out[net] = {"current_mA": i_ma, "note": "no drain or source on this net"}
            continue
        tot = sum(wsd[d] for d in drv)
        J = np.zeros(len(nodes))
        for d in drv:
            J[ix[d]] -= wsd[d] / tot
        keep = [i for i in range(len(nodes)) if i != ix[net]]
        V = np.zeros(len(nodes))                                # node voltages for 1 A through the pin, the pin at 0
        try:
            V[keep] = np.linalg.solve(G[np.ix_(keep, keep)], J[keep])
        except np.linalg.LinAlgError:
            out[net] = {"current_mA": i_ma, "note": "the resistor network of this net is not connected"}
            continue
        r_eff = float(J @ V)                                    # sinks carry negative J and sit at negative V
        rec = {"current_mA": i_ma, "pin_to_all_devices_ohm": round(r_eff, 4), "drop_mV": round(r_eff * i_ma, 1), "drains_and_sources": len(drv),
               "worst_device_ohm": round(float(max(-V[ix[d]] for d in drv)), 3)}
        sn_ = [(n, float(-V[ix[n]])) for n in nodes if n in sense and n not in wsd]
        if sn_:
            n_w, r_w = max(sn_, key=lambda x: x[1])
            rec["sense_terminals"] = {"count": len(sn_), "kinds": sorted({k for n, _ in sn_ for k in sense[n]}),
                                      "shared_with_the_load_path_ohm": round(r_w, 4), "error_mV": round(r_w * i_ma, 1)}
        out[net] = rec
    return out


def report(design, pex, rc=None, nets=None, top=10, partners=5):
    """The parasitics of the critical nets (or of `nets`): capacitance to ground and coupling with its largest partners, the
    capacitance of the net's own devices, and the wire resistance when an R+C netlist is given."""
    from . import checks as K
    ct = cap_table(pex, design)
    crit = critical_nets(design)
    loop = K.all_loop_nets(design)
    # the critical nets in the order of what their wire does to the circuit: nets that drive a gate first (a stage output sets the
    # speed of a loop; a node inside a stage hardly does), each group by wire capacitance against the net's own devices
    drives = lambda n: any(c.endswith(".G") for c in design.nets[n].get("connections", []))
    rank = lambda n: (0 if drives(n) else 1, -(ct.get(n, {}).get("total_fF", 0.0) / max(K.device_load_fF(design, n), 0.5)))
    want = [n for n in (nets or sorted((n for n in crit if n in design.nets), key=rank)) if n in design.nets][: (len(nets) if nets else top)]
    rt = res_table(rc, design, want + [n for n in design.nets if design.net_type(n) == "supply"]) if rc else {}
    rows = []
    for n in want:
        c = ct.get(n, {"total_fF": 0.0, "to_ground_fF": 0.0, "coupling_fF": 0.0, "partners": []})
        dev = round(max(K.device_load_fF(design, n), 0.5), 2)
        r = {"net": n, "class": design.net_type(n), "on_feedback_loop": n in loop, "wire_C_fF": c["total_fF"], "to_ground_fF": c["to_ground_fF"],
             "coupling_fF": c["coupling_fF"], "largest_coupling": [p for p in c["partners"] if p[0] not in quiet_nets(design)][:partners],
             "device_C_fF": dev, "wire_over_device": round(c["total_fF"] / dev, 2)}
        if n in rt:
            r["resistance"] = rt[n]
        rows.append(r)
    out = {"nets": rows, "critical_nets": len(crit)}
    sup = {n: rt[n] for n in rt if design.net_type(n) == "supply" and "pin_to_devices_ohm" in rt[n]}
    if sup:
        out["supply_paths"] = {n: v["pin_to_devices_ohm"] for n, v in sup.items()}
    return out
