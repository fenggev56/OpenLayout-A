"""Design inputs for the agents, and the importer that builds them without leaking the reference layout.

Two separate things live here:

1. `import_design()`  (offline, run once per design by `scripts/import_designs.py`)
   Reads a benchmark folder in Test_data and writes `designs/<name>/design.json`. It copies ONLY
   schematic-level information: the design-intent netlist (`schematic.spice`, no dummies), pins, sizing
   text, requirement text and targets, and the matching notes. Everything that describes the reference
   layout is dropped: finger patterns, rows, groups, rings, reference results, and every sentence or clause
   of the description that talks about the layout (ABBA, rows, dummies, centroid, ...). What was dropped
   is written to `designs/_audit/<name>.json` for a human to check.

2. `Design`  (run time)
   The only design data the agents' tools can read. `guard_path()` refuses any path outside the
   allow-list, so no tool can open the reference GDS / .mag / placement of the design being worked on.
"""
import json, os, re

from . import config as C

LAYOUT_WORDS = re.compile(
    r"(ABBA|AABB|ABAB|BAAB|\bA\s+B\s+[AB]\b|\bA\s+A\s+B\b|interleav|interdigit|centroid|dumm|\brows?\b|stack|sub-array|"
    r"\bring|side-by-side|side by side|\bgrid\b|\bplaced\b|\bplacement\b|(?<!post-)\blayout\b|pattern|abut|\bsits?\b|\bsit\b|"
    r"\bM[A-Z0-9]+ M[A-Z0-9]+ M[A-Z0-9]+|\b\d\s*x\s*\d\b|cross-coupled 2|n-well with|in one n-well|in an n-well|surround)", re.I)

PATTERN_WORDS = re.compile(r"(ABBA|AABB|ABAB|BAAB|\bA\s+B\s+[AB]\b|\bA\s+A\s+B\b|interleav|interdigit|\brows?\b|\bM[A-Z0-9]+ M[A-Z0-9]+ M[A-Z0-9]+)", re.I)

MODELS = {"nfet_01v8": "nfet", "pfet_01v8": "pfet", "nfet_g5v0d10v5": "nfet", "pfet_g5v0d10v5": "pfet",
          "res_high_po": "res", "res_xhigh_po": "res", "cap_mim": "cap", "pnp_05v5": "pnp"}


def size_tag(model):
    """Devices of different flavour never share a row: low-Vt MOS and the 2 kOhm/sq poly resistor carry a tag in their size key."""
    wide = re.search(r"_po_(\dp\d\d)$", model)                       # poly resistors of another width than 0.35 um keep to themselves
    return (["lvt"] if model.endswith("_lvt") else ["hv"] if "g5v0d10v5" in model else ["xhigh"] if "res_xhigh" in model else []) + \
           (["w" + wide.group(1)] if wide and wide.group(1) != "0p35" else [])


# ----------------------------------------------------------------------------------------- path guard
def allowed_roots():
    return [os.path.realpath(C.DESIGNS_DIR), os.path.realpath(C.PDK_DIR), os.path.realpath(C.PRINCIPLES_DIR),
            os.path.realpath(C.RUNS_DIR)]


def guard_path(path):
    """Return the real path if an agent tool may read it; raise PermissionError otherwise."""
    rp = os.path.realpath(path)
    if os.path.realpath(C.TEST_DATA) == rp or rp.startswith(os.path.realpath(C.TEST_DATA) + os.sep):
        raise PermissionError(f"read blocked (reference layout area): {path}")
    ev = os.path.realpath(C.EVAL_SET)
    if rp == ev or rp.startswith(ev + os.sep):               # the evaluation set: only what is given to the agents, never reference/
        if "agent_input" in rp[len(ev):].split(os.sep) and "_audit" not in rp.split(os.sep):
            return rp
        raise PermissionError(f"read blocked (evaluation set outside agent_input: reference data and tools): {path}")
    if "_audit" in rp.split(os.sep):
        raise PermissionError(f"read blocked (import audit): {path}")
    if not any(rp == r or rp.startswith(r + os.sep) for r in allowed_roots()):
        raise PermissionError(f"read blocked (outside the agent sandbox): {path}")
    return rp


# ----------------------------------------------------------------------------------------- netlist
def parse_netlist(text):
    """SPICE subcircuit -> (name, pins, {instance: device dict})."""
    name, pins, devs = None, [], {}
    for raw in text.splitlines():
        t = raw.split()
        if not t or t[0].startswith("*"):
            continue
        if t[0].lower() == ".subckt":
            name, pins = t[1], t[2:]
        elif t[0][0].upper() == "X":
            kv = {k.lower(): v for k, v in (w.split("=", 1) for w in t if "=" in w)}
            pos = [w for w in t[1:] if "=" not in w]
            model, nodes = pos[-1], pos[:-1]
            typ = next((v for k, v in MODELS.items() if k in model), "other")
            d = {"type": typ, "model": model}
            if typ in ("nfet", "pfet"):
                d.update(D=nodes[0], G=nodes[1], S=nodes[2], B=nodes[3], w=float(kv["w"]), l=float(kv["l"]),
                         m=int(float(kv.get("m", 1))))
            elif typ == "res":
                d.update(A=nodes[0], B_=nodes[1], SUB=nodes[2], l=float(kv["l"]), m=int(float(kv.get("m", 1))))
            elif typ == "cap":
                d.update(TOP=nodes[0], BOT=nodes[1], w=float(kv["w"]), l=float(kv["l"]), m=int(float(kv.get("m", 1))))
            elif typ == "pnp":
                d.update(C=nodes[0], B=nodes[1], E=nodes[2], m=int(float(kv.get("m", 1))))
            else:
                d.update(nodes=nodes, params=kv)
            devs[t[0]] = d
    return name, pins, devs


def terminals(d):
    """{terminal: net} of one device."""
    keys = {"nfet": "DGSB", "pfet": "DGSB"}.get(d["type"])
    if keys:
        return {k: d[k] for k in keys}
    if d["type"] == "res":
        return {"A": d["A"], "B": d["B_"], "SUB": d["SUB"]}
    if d["type"] == "cap":
        return {"TOP": d["TOP"], "BOT": d["BOT"]}
    if d["type"] in ("pnp", "npn"):
        return {"C": d["C"], "B": d["B"], "E": d["E"]}
    return {}


def symmetry_net_pairs(devs, pairs, supplies=()):
    """Net pairs that the circuit's own mirror symmetry implies and the notes do not list: [[a, b], ...].

    Two devices of the same kind and size are mirror images of each other when every terminal of one is on the same net as the
    other's, or on the partner net of a known pair, and at least one terminal IS on such a pair. If then exactly one terminal
    is left on two different nets without a partner, those two nets are partners as well. Repeated until nothing is added.
    A clocked latch behind a differential stage: the notes pair the stage outputs and the latch nodes, and the two nodes
    between the clocked switches and the cross-coupled pair follow; so do the set / reset nets of an SR latch behind it.
    Why: the router mirrors only what it knows as a pair, and the checks compare a pair's coupling to a net with its partner's
    coupling to that net's MIRROR. Without the pair the two halves are drawn differently and the comparison is made against
    the wrong net (2026-12-02, comparator block of adc_prefasi2009: LAT_Y1 / LAT_Y2 were single nets, one drawn on one side
    only, and the comparator kept 3 to 10 mV of offset that depended on its last decision)."""
    sup = set(supplies)
    mate = {}
    for a, b in pairs:
        mate[a], mate[b] = b, a
    sig = lambda d: (d.get("type"), d.get("model"), d.get("w"), d.get("l"), d.get("m", 1) or 1, d.get("nf"))
    by = {}
    for k, d in devs.items():
        by.setdefault(sig(d), []).append(k)
    new = []

    def views(d):
        t = terminals(d)
        if d["type"] in ("nfet", "pfet"):                    # source and drain may be written either way round
            return [t, {**t, "D": t["S"], "S": t["D"]}]
        if d["type"] == "res":
            return [t, {**t, "A": t["B"], "B": t["A"]}]
        return [t]
    for _ in range(12):
        added = False
        for names in by.values():
            if len(names) < 2:
                continue
            for i, k1 in enumerate(names):
                t1 = terminals(devs[k1])
                found = []
                for k2 in names:
                    if k2 == k1:
                        continue
                    for t2 in views(devs[k2]):
                        diff = [k for k in t1 if t1[k] != t2[k]]
                        known = [k for k in diff if mate.get(t1[k]) == t2[k]]
                        unknown = [k for k in diff if mate.get(t1[k]) != t2[k]]
                        if known and len(unknown) == 1:
                            a, b = t1[unknown[0]], t2[unknown[0]]
                            if a not in mate and b not in mate and a not in sup and b not in sup and unknown[0] not in ("B", "SUB"):
                                found.append((a, b))
                found = {tuple(sorted(f)) for f in found}
                if len(found) == 1:                           # one candidate only: no guess between two possible partners
                    a, b = next(iter(found))
                    mate[a], mate[b] = b, a
                    new.append([a, b])
                    added = True
        if not added:
            break
    return new


def classify_nets(pins, devs, matching, noisy_hint=()):
    """Net types from the netlist and the matching notes.

    supply            VDD/VSS-like nets (bodies, rails)
    differential_pair distinct gate or drain nets of a matched pair (they must be routed as a matched pair)
    bias              gate net of a diode-connected device or a current-source gate (IB*, VB*, VC*): DC voltage
    sensitive         high-impedance internal nodes (drains that are not on a diode device) and all pair nets
    clock             CLK* nets (noisy)
    signal            everything else
    Returns ({net: {...}}, [[netA, netB], ...] matched net pairs)."""
    nets = {}
    for n, d in devs.items():
        for term, net in terminals(d).items():
            nets.setdefault(net, {"connections": []})["connections"].append(f"{n}.{term}")
    def signature(net):
        """What hangs on a net: sorted (device type, terminal) list. Two nets are a matched pair only if it is the same."""
        return sorted((devs[c.split(".")[0]]["type"], c.split(".")[1]) for c in nets[net]["connections"])
    for p_ in pins:
        nets.setdefault(p_, {"connections": []})
    supplies = {n for n in nets if re.fullmatch(r"(A?VDD\w*|A?VSS\w*|GND\w*|VCC\w*)", n, re.I)}
    pairs = []
    for a, b in matching:
        A, B = devs.get(a), devs.get(b)
        if not A or not B or A["type"] not in ("nfet", "pfet"):
            continue
        if A["G"] == B["G"]:
            continue                                   # a mirror pair: matched devices, but its nets are not a matched pair
        for t in ("G", "D"):
            if A[t] != B[t] and A[t] not in supplies and B[t] not in supplies and [A[t], B[t]] not in pairs \
                    and [B[t], A[t]] not in pairs and signature(A[t]) == signature(B[t]):
                pairs.append([A[t], B[t]])             # only nets with the same kind of connections can be routed as a pair
    pair_nets = {n for p in pairs for n in p}
    diode_gate = {d["G"] for d in devs.values() if d["type"] in ("nfet", "pfet") and d["G"] == d["D"]}
    for net, info in nets.items():
        gates = [c for c in info["connections"] if c.endswith(".G")]
        drains = [c for c in info["connections"] if c.endswith(".D")]
        if net in supplies:
            typ = "supply"
        elif re.match(r"(CLK|CK|PHI)", net, re.I) or net in noisy_hint:
            typ = "clock"
        elif net in pair_nets:
            typ = "differential_pair"
        elif net in diode_gate and drains and len({c.split(".")[0] for c in drains}) > 1:
            typ = "signal"                             # a mirror node that is also a signal path (e.g. the first-stage output)
        elif net in diode_gate or re.match(r"(IB|VB\d|VBIAS|VBN|VBP|VC[NP]?$|VBC|IREF|VREF)", net, re.I):
            typ = "bias"
        else:
            typ = "signal"
        info["type"] = typ
        info["is_pin"] = net in pins
        info["carries"] = ("supply current" if typ == "supply" else
                           "DC bias voltage (keep short, away from switching nets)" if typ == "bias" else
                           "clock (noisy: keep away from analog signals)" if typ == "clock" else
                           "current" if (drains and not gates) else "voltage")
        info["sensitive"] = typ == "differential_pair" or (typ == "signal" and bool(drains) and not info["is_pin"])
        info["matched_with"] = next((p[1] if p[0] == net else p[0] for p in pairs if net in p), None)
    return nets, pairs


def mirror_pairs(devs, known):
    """Current-mirror pairs that the design notes do not list: MOS devices with the same type, W, L, gate net and
    source net, where one of them is diode-connected. This is schematic knowledge, not layout knowledge."""
    out = []
    mos = {n: d for n, d in devs.items() if d["type"] in ("nfet", "pfet")}
    have = {frozenset(p) for p in known}
    for a, A in mos.items():
        if A["G"] != A["D"]:
            continue
        for b, B in mos.items():
            if b == a or frozenset((a, b)) in have:
                continue
            if all(A[k] == B[k] for k in ("type", "w", "l", "G", "S", "B")):
                have.add(frozenset((a, b)))
                out.append([b, a] if B["m"] >= A["m"] else [a, b])
    return out


def build_units(devs):
    """Placeable units. A token is what the worker writes into an array row; it must appear `count` times.

      MOS       token = device name, count = fingers m
      MIM cap   token = device name, count = unit capacitors m
      PNP       token = device name, count = unit cells m
      resistor  a series chain X<name>_0 .. X<name>_k is ONE token <name> with count = number of unit stripes
                (a single unit can also be addressed by its own device name, e.g. XRA_2)
    """
    units, chains = {}, {}
    for n, d in devs.items():
        t = d["type"]
        if t in ("nfet", "pfet"):
            units[n] = {"type": t, "count": d["m"], "members": [n], "size": [d["w"], d["l"]] + size_tag(d["model"]), "body": d["B"],
                        "model": d["model"]}
        elif t == "cap":
            units[n] = {"type": t, "count": d["m"], "members": [n], "size": [d["w"], d["l"]], "body": None, "model": d["model"],
                        "top": d["TOP"], "bot": d["BOT"]}
        elif t == "pnp":
            units[n] = {"type": t, "count": d["m"], "members": [n], "size": [], "body": d["C"], "model": d["model"], "emitter": d["E"]}
        elif t == "res":
            m = re.fullmatch(r"X(.+)_(\d+)", n)
            key = m.group(1) if m else n
            chains.setdefault(key, []).append((int(m.group(2)) if m else 0, n))
    for key, mem in chains.items():
        mem.sort()
        d0 = devs[mem[0][1]]
        units[key] = {"type": "res", "count": len(mem), "members": [n for _, n in mem], "size": [d0["l"]] + size_tag(d0["model"]), "body": d0["SUB"],
                      "model": d0["model"]}
    return units


# ----------------------------------------------------------------------------------------- folded resistors
# PDK model of a poly resistor stripe: R = rs * (l - dl) / weff + 2 * rhead. Per extra stripe a fold loses dl of effective length
# and gains two heads; head_um is what two heads are worth in um of body. Stripe length that keeps the resistance:
#   l_s = L / k + (k - 1) / k * (dl - head_um).        xhigh-po 0.35 um: sky130_fd_pr__res_xhigh_po (rhead0 = 188.2 / (weff + 1.41)
# Ohm, rs = 2000 Ohm/sq, weff = 0.271 um -> 224 Ohm for two heads = 0.0304 um of body; dl = 0.0592).
# A model that is not listed is folded into stripes of L / k (the total drawn length is the netlist length).
FOLD_MODEL = {"sky130_fd_pr__res_xhigh_po_0p35": {"dl": 0.0592, "head_um": 0.0304}}


def fold_length(model, L, k):
    """Length of each of k series stripes that replace one stripe of length L (0.005 um grid)."""
    c = FOLD_MODEL.get(model)
    ls = L / k + ((k - 1) / k * (c["dl"] - c["head_um"]) if c and k > 1 else 0.0)
    return round(round(ls / 0.005) * 0.005, 3)


def fold_plan(d, above, seg):
    """{device: k}: which resistors of design dict d to fold, and into how many stripes. Per poly type: when one resistor is longer
    than `above`, the unit length is that of the shortest resistor of the type divided so that it is about `seg` um, and every
    resistor of the type gets round(L / unit) stripes (a ratio of resistors is then a ratio of stripe counts)."""
    out = {}
    if not above or above <= 0:
        return out
    by = {}
    for n, x in d["devices"].items():
        if x.get("type") == "res" and "po_" in x.get("model", "") and not re.fullmatch(r"X(.+)_(\d+)", n) and not x.get("folded_from"):
            by.setdefault(x["model"], []).append(n)
    for model, names in by.items():
        Ls = {n: d["devices"][n]["l"] for n in names}
        if max(Ls.values()) <= above:
            continue
        ref = min(Ls.values())
        unit = ref / max(1, round(ref / seg)) if ref >= seg * 0.75 else seg
        for n, L in Ls.items():
            k = max(1, round(L / unit))
            if k > 1 and not any(f"X{n[1:] if n[:1] == 'X' else n}_{i}" in d["devices"] for i in range(k)):
                out[n] = k
    return out


def apply_folds(d, folds):
    """Fold resistors of design dict d in place: device X<n> of length L becomes the chain X<n>_0 .. X<n>_{k-1} (one placeable
    token <n> with k stripes, see build_units) over new internal nets <n>_f1 .. <n>_f{k-1}. Matching notes and outside labels
    that named the resistor name the token; the flat netlist is rewritten. Returns what was done."""
    rep = {}
    if not folds:
        return rep
    devs, new = d["devices"], {}
    ren = {}
    for n, x in devs.items():
        k = int(folds.get(n, 1))
        if k <= 1 or x.get("type") != "res":
            new[n] = x
            continue
        base = n[1:] if n[:1] == "X" else n
        ls = fold_length(x["model"], x["l"], k)
        nets = [x["A"]] + [f"{base}_f{i}" for i in range(1, k)] + [x["B_"]]
        names = [f"X{base}_{i}" for i in range(k)]
        for i, nm in enumerate(names):
            new[nm] = {**x, "A": nets[i], "B_": nets[i + 1], "l": ls, "folded_from": {"device": n, "l": x["l"], "stripes": k}}
        for i in range(1, k):
            d["nets"][nets[i]] = {"connections": [f"{names[i - 1]}.B_", f"{names[i]}.A"], "type": "signal", "is_pin": False,
                                  "carries": "voltage (a node inside a folded resistor: the track that joins two of its stripes)",
                                  "sensitive": False, "matched_with": None}
        for end, old_t, new_t in ((x["A"], f"{n}.A", f"{names[0]}.A"), (x["B_"], f"{n}.B_", f"{names[-1]}.B_")):
            c = d["nets"].get(end, {}).get("connections")
            if isinstance(c, list):
                d["nets"][end]["connections"] = [new_t if t == old_t else t for t in c]
        ren[n] = base
        rep[n] = {"stripes": k, "stripe_um": ls, "netlist_um": x["l"], "token": base, "drawn_total_um": round(ls * k, 3)}
    devs.clear()
    devs.update(new)
    notes = d.setdefault("notes", {})
    for m in notes.get("matching", []) + notes.get("outside_groups", []):
        if any(t in ren for t in m.get("devices", [])):
            m["devices"] = [ren.get(t, t) for t in m["devices"]]
    lines = []
    for l in d.get("netlist", "").splitlines():
        t = l.split()
        if t and t[0] in ren:
            base = ren[t[0]]
            for i in range(int(folds[t[0]])):
                x = devs[f"X{base}_{i}"]
                lines.append(f"X{base}_{i} {x['A']} {x['B_']} {x['SUB']} {x['model']} L={x['l']:g} mult=1 m=1")
        else:
            lines.append(l)
    d["netlist"] = "\n".join(lines) + "\n"
    if rep:
        notes["general"] = (notes.get("general") or "") + (
            " Long resistors are folded: " + "; ".join(f"{n} ({v['netlist_um']:g} um) is the chain {v['token']} of {v['stripes']} stripes of "
                                                       f"{v['stripe_um']:g} um in series" for n, v in rep.items())
            + ". The stripes of a chain are one component; give it the rows that fit the floorplan (make_array n_rows). The stripe length is "
              "set so that the chain has the resistance of the one long stripe.")
        d["folds"] = rep
    return rep


# ----------------------------------------------------------------------------------------- sanitiser
def _split_outside_parens(s, seps):
    out, depth, cur, i = [], 0, "", 0
    while i < len(s):
        ch = s[i]
        depth += ch == "("
        depth -= ch == ")"
        hit = next((sp for sp in seps if depth == 0 and s.startswith(sp, i)), None)
        if hit:
            out.append((cur, hit))
            cur = ""
            i += len(hit)
            continue
        cur += ch
        i += 1
    out.append((cur, ""))
    return out


def sanitise(text, LAYOUT_WORDS=LAYOUT_WORDS):
    """Drop every sentence / clause that describes the reference layout. Returns (kept, dropped list)."""
    kept, dropped = [], []
    for sent in re.split(r"(?<=[.])\s+(?=[A-Z(])", text.strip()):
        if not LAYOUT_WORDS.search(sent):
            kept.append(sent)
            continue
        parts = _split_outside_parens(sent, [", ", "; ", ": "])
        good = []
        for clause, sep in parts:
            if LAYOUT_WORDS.search(clause):
                dropped.append(clause.strip())
                break                                   # everything after a layout clause in a sentence goes too
            good.append((clause, sep))
        if len(good) < len(parts):
            dropped += [c.strip() for c, _ in parts[len(good) + 1:] if c.strip()]
        s = "".join(c + sp for c, sp in good).rstrip(",;: ")
        if s and len(s.split()) >= 4:
            kept.append(s if s.endswith(".") else s + ".")
        elif s:
            dropped.append(s)
    return " ".join(kept), dropped


def sanitise_title(title, fallback=None):
    head = _split_outside_parens(title, [", "])[0][0]
    head = re.sub(r"\s*\([^)]*\)", lambda m: "" if LAYOUT_WORDS.search(m.group(0)) else m.group(0), head)
    head = re.split(r"\s+-\s+", head)[0].strip()
    if LAYOUT_WORDS.search(head) or re.search(r"\bA B\b|guard|common.centroid", head, re.I):
        return (fallback or "analog cell").replace("_", " ")
    return head


# ----------------------------------------------------------------------------------------- importer
def import_design(level, category, name, match, extra=None):
    """Build designs/<name>/design.json from the benchmark folder. `match` comes from the reference
    flow's design table (matching notes are design intent, not layout)."""
    src = os.path.join(C.TEST_DATA, level, category, name)
    meta = json.load(open(os.path.join(src, "meta.json")))
    netlist = open(os.path.join(src, "schematic.spice")).read()
    netlist = "\n".join(l for l in netlist.splitlines() if not l.startswith("*")) + "\n"
    sub, pins, devs = parse_netlist(netlist)
    norm = lambda n: n if n in devs else ("X" + n if "X" + n in devs else n)
    matching = [[norm(a), norm(b)] for a, b in match]
    derived = mirror_pairs(devs, matching)
    matching += derived
    desc, dropped_d = sanitise(meta.get("description", ""))
    sizing, dropped_s = sanitise(meta.get("sizing", ""))
    req = meta.get("requirement", {})
    if isinstance(req, list):                         # medium-hard: list of targets with reference results -> targets only
        requirement = {"text": "; ".join(f"{r['label']} {r['target']}" for r in req),
                       "targets": {r["metric"]: r["target"] for r in req}}
    else:
        rtext, dropped_r = sanitise(req.get("text", ""), PATTERN_WORDS)     # requirements are design intent: drop explicit patterns only
        requirement = {"text": rtext, "targets": req.get("targets", {})}
        dropped_d += dropped_r
    nets, pairs = classify_nets(pins, devs, matching)
    cascode = (extra or {}).get("cascode_nodes", [])
    for n in cascode:
        if n in nets:
            nets[n]["sensitive"] = True
    out = {
        "name": name, "level": level, "category": category, "title": sanitise_title(meta.get("title", name), category),
        "description": desc, "sizing": sizing, "requirement": requirement,
        "pins": pins, "netlist": netlist, "devices": devs,
        "notes": {
            "matching": [{"devices": p, "note": "must match: same unit size, common-centroid or interdigitated, dummies at the row ends",
                          "source": "derived from the netlist: current mirror (same gate, source, W and L)" if p in derived else "design notes"}
                         for p in matching],
            "matched_net_pairs": pairs,
            "sensitive_nets": sorted(n for n, i in nets.items() if i["sensitive"]),
            "supply_nets": sorted(n for n, i in nets.items() if i["type"] == "supply"),
            "bias_nets": sorted(n for n, i in nets.items() if i["type"] == "bias"),
            "noisy_nets": sorted(n for n, i in nets.items() if i["type"] == "clock"),
            "general": "The netlist is authoritative for W, L and finger count m (one finger = one unit of W x L). "
                       "Layout dummies are added to the LVS netlist automatically.",
        },
        "nets": nets,
        "pdk": {"name": "sky130A", "vdd_V": 1.8, "grid_um": C.GRID},
    }
    dst = os.path.join(C.DESIGNS_DIR, name)
    os.makedirs(dst, exist_ok=True)
    json.dump(out, open(os.path.join(dst, "design.json"), "w"), indent=1)
    open(os.path.join(dst, "schematic.spice"), "w").write(netlist)
    os.makedirs(os.path.join(C.DESIGNS_DIR, "_audit"), exist_ok=True)
    json.dump({"source": src, "title_in": meta.get("title"), "title_out": out["title"],
               "dropped_from_description_and_requirement": dropped_d, "dropped_from_sizing": dropped_s,
               "fields_never_copied": ["structure/groups (finger patterns, rows, rings)", "layout", "placement.json",
                                       "*.gds", "*.mag", "front_end/back_end/performance results", "checks", "parasitics"]},
              open(os.path.join(C.DESIGNS_DIR, "_audit", name + ".json"), "w"), indent=1)
    return out


# ----------------------------------------------------------------------------------------- run time
class Design:
    """Read-only view of designs/<name>/design.json."""

    def __init__(self, name, path=None):
        """`path`: a design.json outside designs/ (the blocks of a hierarchical design live in its run folder)."""
        path = guard_path(path or os.path.join(C.DESIGNS_DIR, name, "design.json"))
        self.d = json.load(open(path))
        self.d["_dir"] = os.path.dirname(path)
        from . import constraints as _CN                     # labels and constraints given from outside (constraints.py)
        hp = os.path.join(os.path.dirname(path), "hier.json")   # a design that came with a hierarchy: labels of its cells apply to every instance
        _CN.apply_file(self.d, json.load(open(hp)) if os.path.exists(hp) and self.d.get("level") != "pll_block" else None)
        self.name = self.d["name"]
        self.pins = self.d["pins"]
        self.devices = self.d["devices"]
        self.nets = self.d["nets"]
        self.notes = self.d["notes"]

        self.images = self._images()

        self.units = build_units(self.devices)
        self._token = {m: t for t, u in self.units.items() for m in u["members"]}
        self.ground = next((n for n in self.notes.get("supply_nets", []) if re.match(r"(A?VSS|GND)", n, re.I)), None) or \
            next((u["body"] for u in self.units.values() if u["type"] in ("nfet", "res") and u["body"]), None)

    def _images(self):
        """The pictures a layout engineer gets with the design (scripts/prepare_images.py): [{file, path, kind, cell, title, how_to_read}].
        kind 'block_diagram' = the top level of a hierarchical design (blocks, connections, signal flow); kind 'schematic' = the
        device-level sheet of a cell with its layout labels. A block of a hierarchical design carries its own list in design.json
        ("images", written by hier.make_blocks); a design in designs/ has images/images.json. Empty when there are none."""
        out = []
        if isinstance(self.d.get("images"), list):
            out = [dict(i) for i in self.d["images"] if i.get("path") and os.path.exists(i["path"])]
        else:
            idx = os.path.join(self.d["_dir"], "images", "images.json")
            if os.path.exists(idx):
                try:
                    for i in json.load(open(idx)).get("images", []):
                        p_ = os.path.join(self.d["_dir"], "images", i["file"])
                        if os.path.exists(p_):
                            out.append({**i, "path": p_})
                except Exception:
                    out = []
        return out

    def fold(self, folds):
        """Fold resistors of this design ({device: stripes}, design.apply_folds) and rebuild what is derived from the devices."""
        if not folds or self.d.get("folds"):
            return self.d.get("folds") or {}
        rep = apply_folds(self.d, folds)
        self.units = build_units(self.devices)
        self._token = {m: t for t, u in self.units.items() for m in u["members"]}
        return rep

    def images_for(self, cell=None, kind=None):
        return [i for i in self.images if (cell is None or i.get("cell") == cell) and (kind is None or i.get("kind") == kind)]

    def token_of(self, name):
        """Placeable unit name for a device name or a token (None if unknown)."""
        if name in self.units:
            return name
        return self._token.get(name)

    def unit_type(self, token):
        return self.units[token]["type"]

    def mos(self, n):
        d = self.devices[n]
        return d if d["type"] in ("nfet", "pfet") else None

    def matched_groups(self):
        """The matching groups as they are given: a pair, or more devices (a mirror with several outputs, a group labelled from outside)."""
        return [m["devices"] for m in self.notes["matching"]]

    def matched_pairs(self):
        """Pairs of devices that must match, always two names each. A group of more than two counts as the pairs of its neighbours
        (A B C -> A/B, B/C): every member is then tied to the group, which is all the callers need (same component, same unit)."""
        out, seen = [], set()
        for g in self.matched_groups():
            if len(g) == 2:
                chains = [g]
            else:                                              # a labelled group may mix sizes (a mirror ratioed by width): only devices
                by = {}                                        # of one unit can share a component, so they pair within their size
                for x in g:
                    d = self.devices.get(x, {})
                    by.setdefault((d.get("type"), d.get("model"), d.get("w"), d.get("l"), d.get("B") or d.get("TOP") or d.get("SUB")), []).append(x)
                chains = list(by.values())
            for ch in chains:
                for a, b in zip(ch, ch[1:]):
                    if a != b and frozenset((a, b)) not in seen:
                        seen.add(frozenset((a, b)))
                        out.append([a, b])
        return out

    def matched_devices(self):
        return {x for p in self.matched_pairs() for x in p}

    def matched_net_pairs(self):
        return self.notes["matched_net_pairs"]

    def row_gcd(self, tokens):
        """The row counts a transistor / resistor component of these devices can take are the divisors of this number: the
        greatest common divisor of the unit counts of its devices, without the SMALL size groups (an eighth of the largest
        group or less: patterns.make_rows draws those in as many rows as their own fingers allow)."""
        import math
        by = {}
        for t in tokens:
            u = self.units.get(t) or {}
            by.setdefault(str(u.get("size")), []).append(int(u.get("count") or 0))
        big = max((sum(v) for v in by.values()), default=0)
        g = 0
        for v in by.values():
            if len(by) > 1 and sum(v) * 8 <= big:
                continue
            for c in v:
                g = math.gcd(g, c)
        return max(1, g)

    def mirror_net_pairs(self):
        """The matched net pairs of the notes plus the pairs the circuit's mirror symmetry implies (symmetry_net_pairs), the
        latter between INTERNAL nets only: not a pin, a supply or a bias net (a regulator's output and its reference are the two
        gates of one pair, and nobody wants them drawn alike). For drawing two halves as mirror images and for comparing what
        they couple to; the rules that judge matching keep to matched_net_pairs. Without declared pairs: none."""
        if getattr(self, "_mirror_pairs", None) is None:
            base = [list(p) for p in self.notes["matched_net_pairs"]]
            extra = []
            if base and C.MIRROR_CLOSURE:
                sup = [n for n in self.nets if self.net_type(n) == "supply"]
                skip = set(self.pins) | set(sup) | {n for n in self.nets if self.net_type(n) == "bias"}
                extra = [p for p in symmetry_net_pairs(self.devices, base, sup) if p[0] not in skip and p[1] not in skip]
            self._mirror_pairs = base + extra
        return self._mirror_pairs

    def net_type(self, net):
        return self.nets.get(net, {}).get("type", "signal")
