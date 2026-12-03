"""Deterministic layout engine: LayoutState (JSON) -> DRC-correct geometry -> Magic / netgen / KLayout.

The LLM decides *what* and *where* (grouping, finger order, rings, boxes, which net goes on which layer
at which coordinate). This module turns those decisions into exact geometry:

  components  rows of MOS fingers drawn by the vendored `arraygen.MosArray` (one array per row, rows centred),
              one horizontal met2 track per net per row band (the component's *terminals*), tap / guard rings.
  routing     Manhattan wires on met2 / met3 / met4. Every wire is checked against all other shapes of its
              layer BEFORE it is committed (shorts, spacing, notches). Vias are placed automatically where a
              new wire overlaps a shape of the same net on the next layer, and same-net met2 tracks are
              extended to reach a vertical met3 wire.
  checks      net connectivity (opens / shorts) on the tagged shapes, without running Magic.
  sign-off    Magic DRC with rule id, text and location per violation; netgen LVS; Magic extraction (C and
              R+C); KLayout DRC; GDS; PNG.
"""
import json, math, os, re, shutil, subprocess, time
import xml.etree.ElementTree as ET

from . import config as C
from . import pdk
from . import design as DS_
from .flow import arraygen as ag
from .flow import maglib

G = C.GRID
RING_GAP, NW_ENC = 0.45, 0.18
LU_SPAN = 29.0                                         # um between two taps of an array: the furthest diffusion is then under 15 um from one
RING_GAP_TIGHT = 0.30                                  # style ring_gap='tight' of a MOS component (checked by DRC on every design)
TW = ag.TW
EPS = 1e-6

LAYERS = {
    "met2": {"magic": "metal2", "min_w": 0.14, "space": 0.14, "wide_space": 0.28, "area": 0.0676, "default_w": 0.30, "pitch": 0.50, "i": 2},
    "met3": {"magic": "metal3", "min_w": 0.30, "space": 0.30, "wide_space": 0.40, "area": 0.240, "default_w": 0.40, "pitch": 0.80, "i": 3},
    "met4": {"magic": "metal4", "min_w": 0.30, "space": 0.30, "wide_space": 0.40, "area": 0.240, "default_w": 0.40, "pitch": 0.80, "i": 4},
    # the thick top metal: the only layer that is free above MIM capacitors (their plates are met3 / met4), so wires that pass
    # OVER blocks use it
    "met5": {"magic": "metal5", "min_w": 1.60, "space": 1.60, "wide_space": 1.60, "area": 4.0, "default_w": 1.60, "pitch": 3.20, "i": 5},
}
LAYER_ALIAS = {"m2": "met2", "m3": "met3", "m4": "met4", "m5": "met5", "metal2": "met2", "metal3": "met3", "metal4": "met4", "metal5": "met5"}
# Magic contact boxes carry the cut surround: via2 0.20 + 2 x 0.04, via3 0.20 + 2 x 0.06
# "cut" / "space": the cut and its spacing inside the contact box; a box of n x cut + (n - 1) x space + (box - cut) holds n cuts in a row
VIAS = {
    ("met2", "met3"): {"name": "via2", "magic": "via2", "box": 0.28, "lo_ext": 0.045, "lo_all": 0.0, "hi_all": 0.025, "cut": 0.2, "space": 0.2},
    ("met3", "met4"): {"name": "via3", "magic": "via3", "box": 0.32, "lo_ext": 0.0, "lo_all": 0.03, "hi_all": 0.035, "cut": 0.2, "space": 0.2},
    # via4: 0.8 cut + 2 x 0.19 met4 surround in the box; met5 overlaps the box by 0.12 (met5.3 - via4.4)
    ("met4", "met5"): {"name": "via4", "magic": "via4", "box": 1.18, "lo_ext": 0.0, "lo_all": 0.0, "hi_all": 0.12},
}
ORIENTS = ("R0", "MY", "MX", "R180")


HALO_MIN_MA = 10.0               # a transistor array with at least this much current in a drain / source net gets trunk room
TRUNK_HALO = 9.2                 # um kept free above and below such an array: a trunk of 8 um with 0.6 um on either side
WIDE_UM = 2.0                    # a wire at least this wide is a current path: via arrays as large as the overlap
MAX_WIRE_UM = 30.0               # the widest single wire a tool draws. An agent that passes 20000 means nm; the wire was checked and its via
                                 # arrays were computed all the same, minutes per call and then hours (seen 2026-11-29). Wider paths: strap_net


def check_width(W, what="width"):
    """A wire width in um that a tool was given. Raises EngineError above MAX_WIRE_UM: the answer must come at once."""
    try:
        W = float(W)
    except Exception:
        raise EngineError(f"{what} must be a number in um, got {W!r}")
    if W > MAX_WIRE_UM:
        raise EngineError(f"{what} {W:g} um: widths are in MICROMETRES and the widest single wire is {MAX_WIRE_UM:g} um. A path that must carry a "
                          f"large current is not one very wide wire: use strap_net(net, component) (several stripes on two layers with full via "
                          f"arrays), or route a 5 .. {MAX_WIRE_UM:g} um wire. Sending a larger number gives the same answer.")
    return W
GRID_MAX_UNITS = 128             # a component with more fingers is not drawn in the grid build (measured: 128 fingers 4 s, 256 fingers 22 s, 1353 fingers 1000 s)

class EngineError(Exception):
    """A request the engine refuses. The message is written for the agent: what is wrong and how to fix it."""


def sn(v):
    return round(round(v / G) * G, 3)


def rect_gap(a, b):
    dx = max(b[0] - a[2], a[0] - b[2], 0.0)
    dy = max(b[1] - a[3], a[1] - b[3], 0.0)
    return math.hypot(dx, dy)


def overlap(a, b):
    x0, y0, x1, y1 = max(a[0], b[0]), max(a[1], b[1]), min(a[2], b[2]), min(a[3], b[3])
    return (x0, y0, x1, y1) if x1 - x0 > EPS and y1 - y0 > EPS else None


def touches(a, b):
    """Share area or an edge of positive length."""
    w = min(a[2], b[2]) - max(a[0], b[0])
    h = min(a[3], b[3]) - max(a[1], b[1])
    return (w > EPS and h > -EPS) or (h > EPS and w > -EPS)


def union_box(boxes):
    return (min(b[0] for b in boxes), min(b[1] for b in boxes), max(b[2] for b in boxes), max(b[3] for b in boxes))


def expand(b, d):
    return (b[0] - d, b[1] - d, b[2] + d, b[3] + d)


def shift(b, dx, dy):
    return (round(b[0] + dx, 3), round(b[1] + dy, 3), round(b[2] + dx, 3), round(b[3] + dy, 3))


def r3(b):
    return [round(v, 3) for v in b]


class Engine:
    def __init__(self, design, store, work_dir, fold=False):
        """fold=True (the flow of a flat cell passes it): a new layout plans the folding of its long resistors (design.fold_plan)
        and keeps the plan in the state, key "folds". Whatever plan a state holds is applied to the design here, so a stored
        layout is always rebuilt with the stripes it was made with; a state without the key has no folded resistor."""
        self.design, self.store, self.work = design, store, work_dir
        os.makedirs(work_dir, exist_ok=True)
        if "folds" not in store.s:
            store.s["folds"] = DS_.fold_plan(design.d, C.RES_FOLD_UM, C.RES_SEG_UM) if (fold and not store.s.get("components")) else {}
        if store.s.get("folds"):
            design.fold(store.s["folds"])
        self._gen_cache = {}
        self._res_cells = {}
        self.rc_error = None
        self._tag_cache = (None, None)
        self._placed_cache = {}
        self._frozen = None                               # see frozen(): {"gen": {component: geometry}, "gap": {(a, b): um}}

    @property
    def s(self):
        return self.store.s

    # ======================================================================== components
    RING_OK = {"nfet": ([], ["p"], ["p", "nw"]), "pfet": ([], ["n"], ["n", "p"]), "res": ([], ["p"], ["p", "nw"]),
               "cap": ([], ["p"], ["p", "nw"]), "pnp": ([],)}
    KIND_NAME = {"nfet": "NMOS", "pfet": "PMOS", "res": "resistor", "cap": "MIM capacitor", "pnp": "PNP"}

    def validate_component(self, cname, comp):
        """Check a component against the netlist. Returns (kind, body net)."""
        D = self.design
        if not comp["devices"]:
            raise EngineError("a component needs at least one device")
        for d in comp["devices"]:
            if d not in D.units:
                raise EngineError(f"unknown device '{d}'. Placeable devices: {sorted(D.units)}")
        if comp.get("macro"):                                # a pre-built cell (a synthesized standard-cell block, ola/apr.py)
            return "macro", None
        kinds = {D.units[d]["type"] for d in comp["devices"]}
        if comp.get("cmos"):
            # a CMOS stage cell (make_stages): N rows below P rows in ONE component, gates on shared poly. For the rest of the engine it
            # is an NMOS component on the substrate net (p+ tap ring); its n-well and well tap are drawn by the generator
            if kinds != {"nfet", "pfet"}:
                raise EngineError(f"a stage cell holds NMOS and PMOS devices, got {sorted(kinds)}")
            for row in comp["rows"]:
                if len({D.units[t]["type"] for t in row if t != "DUM"}) > 1:
                    raise EngineError(f"a row of a stage cell holds one device type; row {row} mixes N and P")
            for k_ in ("nfet", "pfet"):
                if len({D.units[d]["body"] for d in comp["devices"] if D.units[d]["type"] == k_}) > 1:
                    raise EngineError("the N devices of a stage cell share one body net, and so do its P devices")
            kinds = {"nfet"}
            bodies = {D.units[d]["body"] for d in comp["devices"] if D.units[d]["type"] == "nfet"}
        else:
            bodies = {D.units[d]["body"] for d in comp["devices"]}
        if len(kinds) > 1:
            raise EngineError(f"a component holds ONE device type, got {sorted(self.KIND_NAME[k] for k in kinds)}. NMOS, PMOS, resistors, "
                              "capacitors and PNPs each need their own component")
        kind = kinds.pop()
        if len(bodies) > 1:
            raise EngineError(f"devices with different body nets {sorted(map(str, bodies))} cannot share a component (wells at different potential)")
        body = bodies.pop()
        if kind == "cap":
            tops = {D.units[d]["top"] for d in comp["devices"]}
            sizes = {tuple(D.units[d]["size"]) for d in comp["devices"]}
            if len(tops) > 1 or len(sizes) > 1:
                raise EngineError(f"capacitors in one component share one top-plate net and one unit size (top nets {sorted(tops)}, sizes {sorted(sizes)}); "
                                  "make one component per top-plate net and size")
            body = D.ground
            if body is None:
                raise EngineError("the design has no ground net for the capacitor dummies and ring")
        if kind == "pnp":
            for d in comp["devices"]:
                x = D.devices[d]
                if x["B"] != x["C"]:
                    raise EngineError(f"{d}: this generator draws diode-connected PNPs (base tied to collector); {d} has base {x['B']}, collector {x['C']}")
        need = {d: D.units[d]["count"] for d in comp["devices"]}
        have, used = {}, set()
        grid = kind in ("cap", "pnp")
        for r, row in enumerate(comp["rows"]):
            act = [t for t in row if t != "DUM"]
            if not act and not grid:
                raise EngineError(f"row {r} has only dummies")
            for t in act:
                tok = t if t in need else (D.token_of(t) if kind == "res" else None)
                if tok not in need:
                    raise EngineError(f"row {r}: token '{t}' is not a device of component {cname} (devices: {comp['devices']}; dummy = 'DUM')")
                if tok != t:
                    if t in used:
                        raise EngineError(f"resistor unit {t} is placed twice")
                    used.add(t)
                have[tok] = have.get(tok, 0) + 1
            sz = {tuple(D.units[t if t in need else D.token_of(t)]["size"]) for t in act}
            if len(sz) > 1:
                raise EngineError(f"row {r} mixes devices of different size {sorted(sz)}; every row must hold one size (use one row per size)")
        if kind == "res" and any(len(row) < 2 for row in comp["rows"]):
            raise EngineError("a resistor row needs at least 2 stripes: one stripe alone is narrower than the minimum poly-resistor implant "
                              "(rpm.1, 1.27 um) and can never pass DRC. Put a dummy stripe on each side, rows [['DUM', '<unit>', 'DUM']] "
                              "(dummies are wanted at both ends of a resistor row anyway), or group this resistor with others in one component")
        if kind == "pnp" and len({len(r) for r in comp["rows"]}) > 1:
            raise EngineError(f"a {self.KIND_NAME[kind]} array is a grid: every row needs the same number of cells (got {[len(r) for r in comp['rows']]}); "
                              "pad short rows with DUM")
        if kind == "cap" and any(not r for r in comp["rows"]):
            raise EngineError("a capacitor row needs at least one unit")
        bad = {d: (have.get(d, 0), m) for d, m in need.items() if have.get(d, 0) != m}
        if bad:
            what = {"nfet": "fingers m", "pfet": "fingers m", "res": "unit stripes of the chain", "cap": "unit capacitors m", "pnp": "unit cells m"}[kind]
            raise EngineError(f"unit count mismatch (placed, required by the netlist: {what}): " +
                              ", ".join(f"{d}: {a} placed, needs {b}" for d, (a, b) in bad.items()) +
                              ". Each device must appear exactly that many times over all rows."
                              + (" With this many units do not write the rows by hand: make_array(component, pattern='common_centroid' | "
                                 "'interdigitated' | 'center_ref', n_rows=N) builds the pattern with the right counts; shape_options lists "
                                 "the row counts that work. The unit (finger) size comes from the netlist and cannot be changed here."
                                 if sum(need.values()) > 16 else ""))
        seq = [r["type"] for r in comp["rings"]]
        if seq not in self.RING_OK[kind]:
            msg = {"nfet": "[p] p+ substrate tap ring, or [p, nw] with an outer n-well guard ring",
                   "pfet": "[n] n+ well-tap ring inside the n-well, or [n, p] with an outer p+ substrate ring",
                   "res": "[p] p+ substrate ring, or [p, nw]", "cap": "[p] p+ substrate ring, or [p, nw]",
                   "pnp": "none: every PNP cell carries its own base and collector rings"}[kind]
            raise EngineError(f"ring order {seq} is not valid for a {self.KIND_NAME[kind]} component. Allowed (inner to outer): {msg}")
        # The net of a ring is not free. A p+ ring taps the substrate, which is ONE node for the whole chip: on any other net it
        # shorts that net to the substrate (a worker put a p+ ring on VDD around a PMOS pass device: VDD and VSS were one net in
        # the extraction, and no wire showed it; 2026-11-30). The n+ ring of a PMOS component taps its n-well, the body of its
        # devices.
        sub = self.substrate_nets()
        for r in comp["rings"]:
            if r["type"] == "p" and sub and r["net"] not in sub and not (kind == "nfet" and r["net"] == body):
                raise EngineError(f"a p+ ring taps the substrate: its net must be {sorted(sub)}, not '{r['net']}' (that would short {r['net']} to the "
                                  f"substrate). For component {cname}: add_guard_ring(component='{cname}', type='p', net='{sorted(sub)[0]}')")
            if r["type"] == "n" and kind == "pfet" and body and r["net"] != body:
                raise EngineError(f"the n+ ring of a PMOS component taps its n-well, the body of its devices: its net must be '{body}', not '{r['net']}'")
        return kind, body

    def substrate_nets(self):
        """The nets tied to the p-substrate in this design: the bodies of its NMOS devices and the substrate terminals of its
        resistors and capacitors. Empty when the netlist names none."""
        if getattr(self, "_sub_nets", None) is None:
            out = set()
            for d in self.design.devices.values():
                if d.get("type") == "nfet" and d.get("B"):
                    out.add(d["B"])
                if d.get("SUB"):
                    out.add(d["SUB"])
            self._sub_nets = out
        return self._sub_nets

    @staticmethod
    def oriented(rows, orient):
        rows = [list(r) for r in rows]
        if orient in ("MY", "R180"):
            rows = [r[::-1] for r in rows]
        if orient in ("MX", "R180"):
            rows = rows[::-1]
        return rows

    STYLE_KEYS = {"supply": ("ring", "track"), "tracks": ("over", "packed", "one_per_net"), "ring_gap": ("tight", "wide"),
                  "rows": ("mirrored", "stacked"), "vias": ("double", "single"), "build": ("array", "grid")}
    STYLE_DEFAULT = {3: {"supply": "ring", "tracks": "over", "ring_gap": "tight", "rows": "mirrored", "vias": "double", "build": "array"},
                     2: {"supply": "ring", "tracks": "over", "ring_gap": "tight", "rows": "stacked", "vias": "single", "build": "array"},
                     0: {"supply": "track", "tracks": "one_per_net", "ring_gap": "wide", "rows": "stacked", "vias": "single", "build": "array"}}

    def comp_pairing(self, comp):
        """The mirror map of a component's matched devices (pairing). A component copied from a block keeps the one its block was
        drawn with ("block_pairing", set by hier.instantiate): the block's own design can hold a matched net pair the top design
        does not (adc_prefasi2009, block F6_glue_S_S: OA3_XN-OA3_NA, derived inside the block), and then the same devices would be
        drawn unmirrored in the block and mirrored at the top, so the copied wires would not land on them (_check_copies)."""
        return comp["block_pairing"] if "block_pairing" in comp else self.pairing(comp["devices"])

    def pairing(self, devices):
        """{"mate": {device: partner}, "net": {net: partner net}} of the matched pairs among `devices` (two devices each, same
        size): the mirror map of a row that holds them (arraygen._mirror_orient). The nets pair up terminal by terminal (drain
        with drain, source with source, gate with gate) and through the design's matched net pairs; a net with two different
        partners ends the pairing (None): such a group has no single mirror image."""
        D = self.design
        dv = set(devices)
        mate, net = {}, {}

        def tie(a, b):
            if a == b:
                return True
            for x, y in ((a, b), (b, a)):
                if net.get(x, y) != y:
                    return False
                net[x] = y
            return True
        for a, b in D.matched_pairs():
            if a in dv and b in dv and a not in mate and b not in mate:
                da, db = D.devices[a], D.devices[b]
                if (da.get("w"), da.get("l")) != (db.get("w"), db.get("l")):
                    continue
                mate[a], mate[b] = b, a
                if not all(tie(da[t], db[t]) for t in "DSG"):
                    return None
        if not mate:
            return None
        for a, b in D.matched_net_pairs():
            if (a in net or b in net) and not tie(a, b):
                return None
        if any(net.get(n, n) != n and D.net_type(n) == "supply" for n in net):
            return None
        return {"mate": mate, "net": net}

    def style(self, comp):
        """How a component's rows are drawn (make_array / set_style choose it per component):
        supply    'ring': source / drain strips and dummy gates on the net of the tap ring run straight into the ring, no track
                  of their own; 'track': every net has a track (the ring net's tracks are tied to the ring at both ends)
        tracks    'over' (default): the source / drain tracks lie on metal 2 over the diffusion, each along the whole row (every
                  finger has the same metal above it), as many as the finger width holds (1 from 0.32 um, 2 from 0.82 um, ...);
                  the other nets get a row below as before. No riser at all on those nets.
                  'one_per_net': every track in its own row below (source / drain) or above (gate) the diffusion, nothing over
                  the devices; 'packed': as one_per_net, but two nets whose risers stand apart share a row (one row less and
                  shorter risers), each then reachable from its own side only
        ring_gap  'tight': the tap ring as close as the spacing rules allow; 'wide': 0.45 um of clearance
        rows      'mirrored': rows are taken in pairs and the upper row of a pair is drawn upside down, so the gates of both rows
                  face ONE channel between them and the source / drain sides face the tap ring (the classic drawing of a pair or a
                  mirror). A gate net has one track in the channel for both rows wherever the two rows' risers do not have to
                  cross (always when the fingers above each other are on the same gate net); otherwise it keeps a track per row,
                  and the tracks of a matched pair are ordered so that each net is once the near and once the far one. Both rows
                  then send the ring's net straight into the ring. 'stacked': every row upright with its own gate tracks.
        vias      'double': a track over the diffusion is 0.6 um wide and joined to every strip with two via1 cuts, where the
                  finger width holds the tracks at that size (0.64 um for one, 1.44 um for two); 'single': 0.3 um, one cut
        build     'array' (default): the generator of this engine, everything above. 'grid' (MOS components of one polarity):
                  the rows are drawn on a 0.46 um grid with shared diffusion, one poly bar per run of fingers on one gate net and
                  a tap strip between the rows, and every net of the component is wired INSIDE it on metal 1 / metal 2 (rows
                  above each other are joined over the devices). Each net shows one pin bar on metal 2 over a tap strip. Less
                  wire capacitance than 'array'. The component's tap ring (add_tap) is drawn as the outer tap strips closed at
                  both sides; without a ring only the strips above and below every row remain. The other keys do not apply.
        A layout keeps the defaults of the generation it was started with (state "gen"): 3 = everything above; 2 (2026-11-28) =
        'stacked' rows and 'single' vias; none = 'track' / 'one_per_net' / 'wide' and no choice. Its routing depends on them."""
        gen = self.opt(comp, "gen") or 0
        new = gen >= 2
        d = dict(self.STYLE_DEFAULT.get(min(gen, 3), self.STYLE_DEFAULT[0]))      # generation 4 has the styles of 3 (it adds tap bars)
        if new:                                               # a default for the whole layout (state "style"), then the component's own choice
            for src in (self.opt(comp, "style") or {}, comp.get("style") or {}):
                d.update({k: v for k, v in src.items() if k in self.STYLE_KEYS and v in self.STYLE_KEYS[k]})
        return d

    def opt(self, comp, key):
        """A drawing option of the layout ("gen", "dummy_strips", "style") as it holds for this component. A component copied
        from a block keeps the options of the block's own layout (hier.instantiate writes them to "drawn"): the copied wires only
        land on a component drawn the way the block drew it, and the blocks of one hierarchy need not share a generation (a
        resumed run reuses old blocks beside blocks drawn again; 2026-12-02 a converter lost its top level to that)."""
        d = comp.get("drawn")
        return d[key] if d and key in d else self.s.get(key)

    @staticmethod
    def channel_tracks(lo, hi, groups=None):
        """The gate tracks of the channel between a row and the flipped row above it, bottom to top: [(net, side)], side 'S' =
        one track for both rows, 'L' / 'U' = the track of the lower / upper row only.
        lo, hi: [(x of the gate riser, gate net)] of the two rows. A riser of the lower row comes up to its track, one of the
        upper row comes down to its track; where two risers stand closer than a metal spacing in x they must not pass each
        other, so the lower one's track has to lie below the upper one's (or they share a track on one net, standing exactly
        above each other). Nets that would have to be both below and above each other (a pair in ABBA over BAAB) cannot share:
        each gets a track per row, lower tracks first and upper tracks in the SAME net order, so every net of a matched pair is
        once the track next to its fingers and once the far one (what the twisted pair of the classic drawing achieves)."""
        near = ag.M1W + 0.14
        nets_lo = list(dict.fromkeys(n for _, n in lo))
        nets_hi = list(dict.fromkeys(n for _, n in hi))
        nets = ag.group_order(list(dict.fromkeys(nets_lo + nets_hi)), groups)
        below = {n: set() for n in nets}                     # below[a] = nets whose upper-row riser meets a lower-row riser of a
        split = set()
        for xl, a in lo:
            for xu, b in hi:
                d = abs(xl - xu)
                if d >= near - 1e-6:
                    continue
                if a != b:
                    below[a].add(b)
                elif d > 1e-3:                               # same net, not in line: two pads a sliver apart on one track
                    split.add(a)
        # nets on a cycle of `below` cannot have one track each: split them
        def reach(a, seen):
            for b in below[a]:
                if b not in seen:
                    seen.add(b)
                    reach(b, seen)
            return seen
        for n in nets:
            if n in reach(n, set()):
                split.add(n)
        for g in groups or ():                               # a matched pair is split together or not at all
            if any(n in split for n in g):
                split |= {n for n in g if n in nets}
        nodes = [(n, "L") for n in nets if n in split and n in nets_lo] + [(n, "S") for n in nets if n not in split] \
            + [(n, "U") for n in nets if n in split and n in nets_hi]
        before = {nd: set() for nd in nodes}                 # before[nd] = nodes that must lie below nd
        lo_node = {n: ((n, "L") if n in split else (n, "S")) for n in nets_lo}
        hi_node = {n: ((n, "U") if n in split else (n, "S")) for n in nets_hi}
        for a in nets_lo:
            for b in below[a]:
                if lo_node[a] != hi_node[b]:
                    before[hi_node[b]].add(lo_node[a])
        out, left = [], list(nodes)
        while left:                                          # Kahn, keeping the listed order (lower tracks, shared, upper tracks) on ties
            nd = next((m for m in left if not (before[m] - set(out))), None)
            if nd is None:
                raise EngineError("internal: no order for the gate tracks of a mirrored row pair")
            out.append(nd)
            left.remove(nd)
        return out

    # ------------------------------------------------------------------------ per-type generators
    # each returns: c (Canvas with the drawn shapes), raw {(net, y): {kind, row, xs}}, fingers, dummies, diff_boxes,
    # active_boxes, row_info, extra (net-tagged shapes on met3/met4), cells [(cell, x, y, name)], body_boxes, cell_files
    def _gen_mos(self, cname, comp, rows, kind, body):
        D = self.design
        mg = comp["net_pairs"] if comp.get("net_pairs") is not None else D.matched_net_pairs()   # a copied block component: its block's pairs
        # nets a dummy may load: the supplies. Only for layouts started with this orientation rule (the state says so).
        quiet = {n for n in D.nets if D.net_type(n) == "supply"} if self.opt(comp, "dummy_strips") == "quiet" else None
        sym = self.comp_pairing(comp) if (self.opt(comp, "gen") or 0) >= 5 and kind in ("nfet", "pfet") else None
        sty = self.style(comp)
        ring_net = comp["rings"][0]["net"] if comp.get("rings") else None
        compact = not comp.get("cmos")                         # a stage cell keeps its tracks: its rows share poly and a tap strip

        mirrored = compact and sty["rows"] == "mirrored" and len(rows) >= 2
        flip = {r: (mirrored and r % 2 == 1) for r in range(len(rows))}          # pairs (0, 1), (2, 3), ...: the upper row upside down
        # The ring net carries load current THROUGH this component (the supply of a pass device): every row keeps a track of it.
        # Strips that run straight into the ring have no track for the current straps to land on: the bottom row of a three-row
        # pass device (a third of its fingers) was fed through the ring alone, 1.9 ohm against 0.3 ohm for the rows with a track,
        # and the layout lost 110 mV of dropout at 100 mA (ldo_leung2004, 2026-11-30). From generation 3, as the trunk room.
        hot_nets = {n for n, dv in self.current_carriers().items() if set(comp["devices"]) & dv} \
            if (kind in ("nfet", "pfet") and (self.opt(comp, "gen") or 0) >= 3) else set()
        ring_hot = bool(ring_net) and ring_net in hot_nets
        chan = {}                                                                 # row -> {"g_rows", "ng"} of a pair's shared gate channel

        def kw(r):
            """The compact options of row r: packed tracks; and no track for the ring net where its riser has a free way into
            the ring: source / drain strips of the bottom row (down) and of a flipped top row (up), gates of an upright top row."""
            if not compact:
                return {}
            ring_ok = sty["supply"] == "ring" and ring_net
            last = r == len(rows) - 1
            direct = {"sd": {ring_net} if ring_ok and not ring_hot and ((r == 0 and not flip[r]) or (last and flip[r])) else set(),
                      "g": {ring_net} if ring_ok and last and not flip[r] and r not in chan else set()}
            return {"pack": sty["tracks"] == "packed", "over": sty["tracks"] == "over", "direct": direct, "flip": flip[r],
                    "wide": sty["vias"] == "double", "fill": hot_nets, **chan.get(r, {})}
        specs = []
        for r, toks in enumerate(rows):
            act = [t for t in toks if t != "DUM"]
            w, l = D.devices[act[0]]["w"], D.devices[act[0]]["l"]
            devs = {t: {k: D.devices[t][k] for k in "DGSB"} for t in set(act)}
            model = D.devices[act[0]]["model"]
            rk, rb = (D.units[act[0]]["type"], D.units[act[0]]["body"]) if comp.get("cmos") else (kind, body)
            A = ag.MosArray(rk, [toks], devs, w, l, dummy_net=rb, groups=mg, lvt=model.endswith("_lvt"), hv="g5v0d10v5" in model, quiet=quiet, sym=sym, **{**kw(r), "flip": False})
            A.draw(ag.Canvas(), 0, 0)
            specs.append((toks, devs, w, l, A.x1, model, rk, rb, [(f["x"], rb if f["dummy"] else devs[f["dev"]]["G"]) for f in A.fingers]))
        maxw = max(sp[4] for sp in specs)
        if mirrored:
            for r in range(0, len(rows) - 1, 2):
                lo = [(x + sn((maxw - specs[r][4]) / 2), n) for x, n in specs[r][8]]
                hi = [(x + sn((maxw - specs[r + 1][4]) / 2), n) for x, n in specs[r + 1][8]]
                order = self.channel_tracks(lo, hi, mg)
                n_ = len(order)
                chan[r] = {"g_rows": {n: i for i, (n, side) in enumerate(order) if side in ("L", "S")}, "ng": n_}
                chan[r + 1] = {"g_rows": {n: n_ - 1 - i for i, (n, side) in enumerate(order) if side in ("U", "S")}, "ng": n_}
        c = ag.Canvas()
        y = 0.0
        R = {"c": c, "raw": {}, "fingers": [], "dummies": [], "diff_boxes": [], "active_boxes": [], "rows": [], "extra": [], "cells": [],
             "body_boxes": [], "cell_files": [], "stubs": []}
        geo = []                                               # per row: kind, body, fingers, diffusion boxes, tracks (stage cells)
        ytop_prev = 0.0
        # Latch-up (LU.2 / LU.3): every diffusion within 15 um of a tap of its body. A tall array (seven or eleven rows of a pass
        # transistor) is further than that from its ring, so a tap bar is laid between row groups wherever the span from the last
        # tap would pass LU_SPAN; gen() draws the bars from ring side to ring side. Arrays up to LU_SPAN tall are unchanged.
        last_tap, grp_y0, R["tap_bars"] = -0.45, 0.0, []
        for r, (toks, devs, w, l, wr, model, rk, rb, _) in enumerate(specs):
            xoff = 0.0 if comp.get("cmos") else sn((maxw - wr) / 2)     # stage cell: rows start at the same x, so equal rows align finger by finger
            A = ag.MosArray(rk, [toks], devs, w, l, dummy_net=rb, groups=mg, lvt=model.endswith("_lvt"), hv="g5v0d10v5" in model, quiet=quiet, sym=sym, **kw(r))
            if flip[r] and r in chan:                                   # the upper row of a pair: its gate tracks ARE the lower row's
                y = sn(ytop_prev - (TW + (chan[r]["ng"] - 1) * ag.TP))
            tr = A.draw(c, xoff, y)
            ytop_prev = A.row_box[3]
            R["stubs"] += [dict(st_) for st_ in A.stubs]
            R.setdefault("spans", {}).update(A.spans)
            R.setdefault("tw", {}).update(A.tw)
            geo.append({"kind": rk, "body": rb, "w": w, "l": l, "fingers": [dict(f) for f in A.fingers], "diff": [tuple(b) for b in A.diff_boxes],
                        "tracks": tr, "devs": devs, "toks": toks})
            R.setdefault("strips", []).extend({**st, "row": r, "kind": rk, "w": w} for st in A.strips)
            for net, ts in tr.items():
                for k, _, yy, xx in ts:
                    R["raw"].setdefault((net, round(yy, 3)), {"kind": k, "row": r, "xs": []})["xs"].append(xx)
            ren = {}
            for dn, Dn, Gn, Sn in A.dummies:
                new = f"XD_{cname}_{len(R['dummies'])}"
                ren[dn] = new
                R["dummies"].append({"name": new, "type": "mos", "nets": [Dn, Gn, Sn, body], "model": model, "w": w, "l": l})
            for f in A.fingers:
                f = dict(f)
                f.update(row=r, dev=ren.get(f["dev"], f["dev"]), w=w, l=l, comp=cname)
                R["fingers"].append(f)
            R["diff_boxes"] += [tuple(b) for b in A.diff_boxes]
            R["rows"].append({"row": r, "w": w, "l": l, "pitch": A.pitch, "tokens": toks, "y0": round(y, 3), "y1": round(A.row_box[3], 3)})
            ax = [f["x"] for f in A.fingers if not f["dummy"]]
            db = A.diff_boxes[0]
            R["active_boxes"].append((min(ax) - A.pitch / 2, db[1], max(ax) + A.pitch / 2, db[3]))
            R["body_boxes"].append(tuple(A.row_box))             # a row without tracks still claims its own outline
            y = A.row_box[3] + 0.2
            pair_open = mirrored and r % 2 == 0 and r + 1 < len(specs)          # the next row is this row's partner across the gate channel
            if not pair_open:
                h_grp = A.row_box[3] - grp_y0                                   # the next group is taken to be as high as this one
                if (self.opt(comp, "gen") or 0) >= 4 and r < len(specs) - 1 and not comp.get("cmos") and comp.get("rings") \
                        and A.row_box[3] + 0.9 + h_grp - last_tap > LU_SPAN:        # generation 4 on: a stored older layout is rebuilt as it was
                    yb = sn(A.row_box[3] + 0.30 + 0.205)
                    R["tap_bars"].append(yb)
                    last_tap = yb
                    y = sn(yb + 0.205 + 0.30)
                grp_y0 = y
            R["rows"][-1]["y0"] = round(A.row_box[1], 3)
            R["rows"][-1]["flipped"] = bool(flip[r])
        if comp.get("cmos"):
            self._stage_cell(c, R, geo)
        return R

    @staticmethod
    def _stage_cell(c, R, geo):
        """What makes N rows and P rows one CMOS stage cell.
        1. Shared gates: where an N row lies directly below a P row and a finger of each stands at the same x on the same gate net,
           the poly of the N finger is drawn on up into the P finger. The gate track of the N row then serves both devices; the
           P row's own gate track stays as metal but is no terminal (nothing has to be routed to it).
        2. One n-well over the P rows, with an n+ tap strip at their right, tied to the first P row's track of the well net."""
        gy = lambda g, f: (f["y"] - g["w"] / 2, f["y"] + g["w"] / 2)             # diffusion bottom / top of a finger's row
        for a, b in zip(geo, geo[1:]):
            if not (a["kind"] == "nfet" and b["kind"] == "pfet" and abs(a["l"] - b["l"]) < 1e-6):
                continue
            for fa in a["fingers"]:
                ga = a["devs"][fa["dev"]]["G"] if fa["dev"] in a["devs"] else None
                for fb in b["fingers"]:
                    gb = b["devs"][fb["dev"]]["G"] if fb["dev"] in b["devs"] else None
                    if ga is None or ga != gb or abs(fa["x"] - fb["x"]) > 0.003:
                        continue
                    ypc = gy(a, fa)[1] + ag.PC_GAP
                    c.paint("poly", fa["x"] - a["l"] / 2, ypc + 0.17, fa["x"] + a["l"] / 2, gy(b, fb)[0] - ag.POLY_EXT + 0.01)
                    ya = next(t[2] for t in a["tracks"][ga] if t[0] == "g" and abs(t[3] - fa["x"]) < 0.003)
                    yb = next(t[2] for t in b["tracks"][gb] if t[0] == "g" and abs(t[3] - fb["x"]) < 0.003)
                    grp = f"poly_{ga}_{round(ya, 3)}"
                    R["raw"][(ga, round(ya, 3))]["group"] = grp
                    R["raw"][(gb, round(yb, 3))].update(group=grp, hidden=True)
        prow = [g for g in geo if g["kind"] == "pfet"]
        if not prow:
            return
        well = prow[0]["body"]
        db = [b_ for g in prow for b_ in g["diff"]]
        vt = next(((t[2], g) for g in prow for t in g["tracks"].get(well, []) if t[0] == "sd"), None)
        if vt is None:
            raise EngineError(f"a stage cell needs a P device with its source on the well net {well} (the well tap is tied to that track)")
        yv = vt[0]
        x0, x1 = min(b_[0] for b_ in db), max(b_[2] for b_ in db)
        tx0, wd = sn(x1 + 0.45), 0.41
        ya, yb = sn(min(yv - 0.35, min(b_[1] for b_ in db))), sn(max(b_[3] for b_ in db))
        d, dc = ag.TAP["n"]
        c.paint(d, tx0, ya, tx0 + wd, yb)
        cx = sn(tx0 + wd / 2)
        for layer, hw in ((dc, 0.085), ("locali", 0.165), ("viali", 0.085), ("metal1", 0.145)):
            c.paint(layer, cx - hw, ya + wd / 2 - hw, cx + hw, yb - wd / 2 + hw)
        ag.via1(c, cx, yv)
        R["raw"][(well, round(yv, 3))]["xs"].append(cx)
        c.paint("nwell", x0 - 0.2, ya - 0.2, tx0 + wd + 0.2, yb + 0.2)

    def res_cell(self, l, model="sky130_fd_pr__res_high_po_0p35"):
        """Magic's poly-resistor unit cell (res_high_po_0p35 or res_xhigh_po_0p35) of length l, generated once per run:
        (cell name, pad geometry, .mag path)."""
        m_ = re.search(r"res_(x?high)_po_(\dp\d\d)", model)            # the PDK's poly resistors: 0p35, 0p69, 1p41, 2p85, 5p73 wide
        gen = f"sky130_fd_pr__res_{m_.group(1)}_po_{m_.group(2)}" if m_ else ("sky130_fd_pr__res_xhigh_po_0p35" if "xhigh" in model else "sky130_fd_pr__res_high_po_0p35")
        key = (gen, round(float(l), 3))
        if key not in self._res_cells:
            wtag = "" if gen.endswith("0p35") else "_w" + gen[-4:]
            W = os.path.join(self.work, "_cells", f"{'xres' if 'xhigh' in gen else 'res'}{wtag}_{str(key[1]).replace('.', 'p')}")
            os.makedirs(W, exist_ok=True)
            tcl = ["cellname rename (UNNAMED) resgen", "load resgen", "box 0 0 0 0",
                   f"set n [magic::gencell sky130::{gen} runit l {key[1]} nx 1 guard 0]",
                   'puts "CELL [instance list celldef runit]"', "writeall force"]
            _, log = maglib.run_magic("\n".join(tcl), W, "resgen")
            cell = next((x.split()[1] for x in log.splitlines() if x.startswith("CELL")), None)
            path = os.path.join(W, f"{cell}.mag")
            if not cell or not os.path.exists(path):
                raise RuntimeError("resistor cell generation failed:\n" + log[-1500:])
            m1 = sorted(maglib.shapes(path, "metal1"), key=lambda r: r[1])
            self._res_cells[key] = (cell, {"bot": m1[0], "top": m1[-1]}, path)
        return self._res_cells[key]

    def res_rows(self, comp, rows):
        """Resolve chain tokens to unit device names (in chain order, by appearance) and choose each unit's
        orientation. Returns rows of (unit name or 'DUM'), and {unit: (top net, bottom net)}.

        Orientation: the two ends of a resistor are interchangeable, so the nets are 2-coloured (top / bottom side)
        along the chains. Units then alternate direction (a serpentine) and every internal node has both of its
        contacts on the same side: one met2 track joins them and no column is needed."""
        D = self.design
        nxt = {t: iter(D.units[t]["members"]) for t in comp["devices"]}
        explicit = {t for row in rows for t in row if t != "DUM" and t not in D.units}
        for t in comp["devices"]:
            nxt[t] = iter([m for m in D.units[t]["members"] if m not in explicit])
        out = []
        for row in rows:
            out.append([t if t == "DUM" else (next(nxt[t]) if t in D.units else t) for t in row])
        units = [u for row in out for u in row if u != "DUM"]
        side, adj = {}, {}
        for u in units:
            a, b = D.devices[u]["A"], D.devices[u]["B_"]
            adj.setdefault(a, []).append(b)
            adj.setdefault(b, []).append(a)
        for start in adj:
            if start in side:
                continue
            side[start] = 0
            stack = [start]
            while stack:
                n = stack.pop()
                for m in adj[n]:
                    if m not in side:
                        side[m] = 1 - side[n]
                        stack.append(m)
        umap = {}
        for u in units:
            a, b = D.devices[u]["A"], D.devices[u]["B_"]
            umap[u] = (a, b) if side[a] == 0 or side[a] == side[b] else (b, a)
        return out, umap

    def _gen_res(self, cname, comp, rows, kind, body):
        D = self.design
        urows, umap = self.res_rows(comp, rows)
        m_ = re.search(r"_po_(\d)p(\d\d)", D.devices[next(t for t in urows[0] if t != "DUM")]["model"])
        RW = float(f"{m_.group(1)}.{m_.group(2)}") if m_ else 0.35     # stripe width: 0.35 um unless the model says otherwise
        PITCH, HALF = round(RW + 0.48, 3), round(RW / 2 + 0.425, 3)    # 0.83 and 0.6 for the 0.35 um stripe
        c = ag.Canvas()
        R = {"c": c, "raw": {}, "fingers": [], "dummies": [], "diff_boxes": [], "active_boxes": [], "rows": [], "extra": [], "cells": [],
             "body_boxes": [], "cell_files": []}
        width = lambda n: 2 * HALF + (n - 1) * PITCH
        maxw = max(width(len(r)) for r in urows)
        y = 0.0
        for r, toks in enumerate(urows):
            act = [t for t in toks if t != "DUM"]
            l = D.devices[act[0]]["l"]
            cell, geo, path = self.res_cell(l, D.devices[act[0]]["model"])
            if path not in R["cell_files"]:
                R["cell_files"].append(path)
            xoff = sn((maxw - width(len(toks))) / 2)
            A = ag.ResArray(cell, geo, toks, umap, dummy_net=body, pitch=PITCH, half=HALF)
            n0 = len(c.cells)
            tr = A.draw(c, xoff, y)
            for net, ts in tr.items():
                for k, _, yy, xx in ts:
                    R["raw"].setdefault((net, round(yy, 3)), {"kind": k, "row": r, "xs": []})["xs"].append(xx)
            ren = {}
            for dn in A.dummies:
                new = f"XRD_{cname}_{len(R['dummies'])}"
                ren[dn] = new
                R["dummies"].append({"name": new, "type": "res", "nets": [body, body, body], "model": D.devices[act[0]]["model"], "l": l})
            for i in range(n0, len(c.cells)):
                cl, cx, cy, nm = c.cells[i]
                c.cells[i] = (cl, cx, cy, ren.get(nm, nm))
            ys = []
            for f in A.fingers:
                f = dict(f)
                unit = ren.get(f["dev"], f["dev"])
                f.update(row=r, unit=unit, dev=(unit if f["dummy"] else D.token_of(unit)), l=l, comp=cname)
                R["fingers"].append(f)
                ys.append(f["y"])
            ax = [f["x"] for f in A.fingers if not f["dummy"]]
            yc = ys[0]
            R["active_boxes"].append((min(ax) - PITCH / 2, yc + geo["bot"][1], max(ax) + PITCH / 2, yc + geo["top"][3]))
            R["body_boxes"].append(tuple(A.body))
            R["rows"].append({"row": r, "l": l, "pitch": PITCH, "tokens": toks, "y0": round(A.body[1], 3), "y1": round(A.body[3], 3)})
            y = A.body[3] + 0.4
        R["cells"] = list(c.cells)
        return R

    def _old_dummies(self, comp):
        """True for a capacitor component that was routed around the dummies of before 2026-11-26 (see _gen_cap)."""
        return bool(comp.get("dummy_metal")) or self.s.get("cap_dummies") != "shorted"

    def _gen_cap(self, cname, comp, rows, kind, body):
        """Grid of MIM units (same dimensions as the reference CapArray), drawn here so every met3 / met4 shape keeps
        its net: bottom plates (met3) are the unit terminals, the top plates are one met4 mesh.

        A dummy unit must not load the array. Its top plate is in the mesh like every other (the mesh, and the way the
        router reaches it, do not depend on where the dummies are), and its bottom plate is tied to its own top plate by
        a via3 on the plate tab, outside the capacitor: a shorted capacitor on the common net. What it adds to that net is
        the bottom plate's capacitance to the substrate (about 0.5 fF for a 1.4 um unit, 0.6 % of a large unit).
        Until 2026-11-26 the bottom plate of a dummy was on the ground net: a full unit of real capacitance from the
        common net to ground, which LVS accepted because the reference netlist lists the dummies.
        A layout routed before that date (its state has no "cap_dummies" key, or the component carries "dummy_metal":
        a block copied into a newer top level) is drawn with its old metal exactly, ground track and tab of each dummy
        included, but its dummies lose the capacitor layer: plates only, no device, about 0.4 fF from the mesh to the
        ground plate under it. That repairs an existing layout without moving a wire (scripts/pll_resignoff.py)."""
        D = self.design
        CA = ag.CapArray
        P_, CONT, GAPX, CM3 = CA.PLATE, CA.CONT, CA.GAPX, CA.CAPM_M3
        u0 = D.units[comp["devices"][0]]
        w, com, model = u0["size"][0], u0["top"], u0["model"]
        px = w + GAPX
        c = ag.Canvas()
        R = {"c": c, "raw": {}, "fingers": [], "dummies": [], "diff_boxes": [], "active_boxes": [], "rows": [], "extra": [], "cells": [],
             "body_boxes": [], "cell_files": []}
        nR, nC = len(rows), max(len(r) for r in rows)          # rows may differ in length (left-aligned): an L, T or staircase outline
        y, rows_y = 0.0, []
        for r, toks in enumerate(rows):
            old = self._old_dummies(comp)
            netof = [(body if old else com) if t == "DUM" else D.units[t]["bot"] for t in toks]
            nets = list(dict.fromkeys(n for n, t in zip(netof, toks) if t != "DUM" or old))
            ytr = {n: y + (len(nets) - 1 - i) * ag.TP + TW / 2 for i, n in enumerate(nets)}
            ycap = y + len(nets) * ag.TP + 0.2 + P_ + 0.2
            rows_y.append(ycap)
            for k, t in enumerate(toks):
                n = netof[k]
                xc = k * px
                cap = (xc, ycap, xc + w, ycap + w)
                plate = (cap[0] - P_, cap[1] - P_, cap[2] + P_, cap[3] + P_)
                c.paint("metal3", *plate)
                if t != "DUM" or not old:
                    c.paint("mimcap", *cap)
                    c.paint("mimcapcontact", cap[0] + CONT, cap[1] + CONT, cap[2] - CONT, cap[3] - CONT)
                top = (cap[0] + CONT - 0.005, cap[1] + CONT - 0.005, cap[2] - CONT + 0.005, cap[3] - CONT + 0.005)
                c.paint("metal4", *top)
                xt, pb = xc + w / 2, cap[1] - P_
                if t == "DUM" and not old:                     # bottom plate onto the top plate: via3 on a tab just below the plate
                    yv = pb - 0.19
                    tab = (xt - 0.19, yv - 0.19, xt + 0.19, pb)
                    link = (xt - 0.195, yv - 0.195, xt + 0.195, top[1] + 0.05)
                    c.paint("via3", xt - 0.16, yv - 0.16, xt + 0.16, yv + 0.16)
                    c.paint("metal3", *tab)
                    c.paint("metal4", *link)
                    R["extra"].append({"layer": "met4", "rect": link, "net": com, "kind": "plate", "group": "mesh"})
                    name = f"XCD_{cname}_{len(R['dummies'])}"
                    R["dummies"].append({"name": name, "type": "cap", "nets": [com, com], "model": model, "w": w, "l": w})
                else:                                          # bottom plate down to its net's track
                    yt = ytr[n]
                    tab = (xt - 0.19, yt - 0.19, xt + 0.19, pb)
                    c.paint("metal3", *tab)
                    ag.via2(c, xt, yt)
                    R["raw"].setdefault((n, round(yt, 3)), {"kind": "cap", "row": r, "xs": []})["xs"].append(xt)
                    name = t if t != "DUM" else f"XCD_{cname}_{k}_{r}"
                    if t != "DUM":
                        R["active_boxes"].append(cap)
                # Magic: MiM cap to unrelated metal3 >= 1.34 um, i.e. 1.14 um from the plate edge; keep 1.2
                R["extra"].append({"layer": "met3", "rect": plate, "net": n, "kind": "plate", "space": 1.2})
                R["extra"].append({"layer": "met3", "rect": tab, "net": n, "kind": "plate"})
                R["extra"].append({"layer": "met4", "rect": top, "net": com, "kind": "plate", "group": "mesh"})
                R["fingers"].append({"dev": name, "row": r, "k": k, "x": round(xc + w / 2, 3), "y": round(ycap + w / 2, 3),
                                     "dummy": t == "DUM", "comp": cname})
            R["rows"].append({"row": r, "w": w, "pitch": px, "tokens": toks, "y0": round(y, 3), "y1": round(ycap + w + P_, 3)})
            y = ycap + w + P_ + CM3 + 0.05
        sw = min(1.0, w - 2 * CONT)
        for r in range(nR):                                   # the mesh: one strap per row (these are the top-plate terminals) ...
            yc = rows_y[r] + w / 2
            strap = (CONT, yc - sw / 2, (len(rows[r]) - 1) * px + w - CONT, yc + sw / 2)
            c.paint("metal4", *strap)
            R["extra"].append({"layer": "met4", "rect": strap, "net": com, "kind": "term", "group": "mesh", "name": f"top{r}"})
        for k in range(nC):                                   # ... and one per column, over every run of rows that have this column
            xc = k * px + w / 2                               # (column 0 exists in every row, so the mesh is always one piece)
            r = 0
            while r < nR:
                if len(rows[r]) <= k:
                    r += 1
                    continue
                r1 = r
                while r1 + 1 < nR and len(rows[r1 + 1]) > k:
                    r1 += 1
                if r1 > r:
                    col = (xc - sw / 2, rows_y[r] + w / 2, xc + sw / 2, rows_y[r1] + w / 2)
                    c.paint("metal4", *col)
                    R["extra"].append({"layer": "met4", "rect": col, "net": com, "kind": "plate", "group": "mesh"})
                r = r1 + 1
        return R

    def _gen_pnp(self, cname, comp, rows, kind, body):
        D = self.design
        grid = [["DUM" if t == "DUM" else D.units[t]["emitter"] for t in row] for row in rows]
        c = ag.Canvas()
        A = ag.PnpArray(grid, bar_net=body)
        tr = A.draw(c, 0, 0)
        R = {"c": c, "raw": {}, "fingers": [], "dummies": [], "diff_boxes": [], "active_boxes": [], "rows": [], "extra": [], "cells": [],
             "body_boxes": [(0.0, 0.0, A.x1, A.top)], "cell_files": []}
        for net, ts in tr.items():
            for k, r, yy, xx in ts:
                R["raw"].setdefault((net, round(yy, 3)), {"kind": k, "row": r, "xs": []})["xs"].append(xx)
        S = ag.PNP_SIZE + A.GAP
        for f in A.fingers:
            f = dict(f)
            tok = rows[f["row"]][f["k"]]
            if f["dummy"]:
                name = f"XQD_{cname}_{len(R['dummies'])}"
                R["dummies"].append({"name": name, "type": "pnp", "nets": [body, body, body], "model": D.units[comp["devices"][0]]["model"]})
            else:
                name = tok
                R["active_boxes"].append((f["x"] - S / 2, f["y"] - S / 2, f["x"] - S / 2 + ag.PNP_SIZE, f["y"] - S / 2 + ag.PNP_SIZE))
            f.update(dev=name, comp=cname)
            R["fingers"].append(f)
        R["cells"] = [(cl, x, y, f"{cname}_{nm}") for cl, x, y, nm in c.cells]
        for r in range(len(rows)):
            R["rows"].append({"row": r, "pitch": S, "tokens": rows[r], "y0": round(r * S, 3), "y1": round(r * S + ag.PNP_SIZE, 3)})
        return R

    @staticmethod
    def _shift_geom(g, dx, dy):
        sh = lambda b: shift(b, dx, dy)
        return {**g, "bbox": sh(g["bbox"]), "array_bbox": sh(g["array_bbox"]),
                "shapes": [(layer, sh(b)) for layer, b in g["shapes"]],
                "bars": [{**b, "y": round(b["y"] + dy, 3), "x0": round(b["x0"] + dx, 3), "x1": round(b["x1"] + dx, 3),
                          "rect": sh(b["rect"])} for b in g["bars"]],
                "extra": [{**e, "rect": sh(e["rect"])} for e in g["extra"]],
                "cells": [(cl, round(x + dx, 3), round(y + dy, 3), nm) for cl, x, y, nm in g["cells"]],
                "fingers": [{**f, "x": round(f["x"] + dx, 3), "y": round(f["y"] + dy, 3)} for f in g["fingers"]],
                "diff_boxes": [sh(b) for b in g["diff_boxes"]], "active_boxes": [sh(b) for b in g["active_boxes"]],
                "rings": [{**rg, "box": list(sh(rg["box"])), "x": [round(v + dx, 3) for v in rg["x"]],
                           "y": [round(v + dy, 3) for v in rg["y"]]} for rg in g["rings"]],
                "rows": [{**ri, "y0": round(ri["y0"] + dy, 3), "y1": round(ri["y1"] + dy, 3)} for ri in g["rows"]]}

    def _gen_macro(self, cname, comp):
        """A component whose layout exists already as a Magic cell: a block of standard cells that was synthesized, placed and
        routed outside the engine (ola/digital.py, ola/apr.py). comp["macro"] = {"cell", "mag_dir", "size_um": [W, H],
        "pins": [{"net", "x", "y0", "y1", "width"}] (its full-height met3 pin columns), "obstructions": {layer: [rect]}}.
        The engine places the cell, knows its pin columns as terminals of their nets (met3) and keeps every other net off the
        metal the cell uses inside (obstructions on met2 / met3). The transistors inside are the devices of the component, so
        LVS sees them like any other device; what the cell looks like inside is not the engine's business."""
        m = comp["macro"]
        Wm, Hm = float(m["size_um"][0]), float(m["size_um"][1])
        extra = []
        for i, p in enumerate(m["pins"]):
            hw = float(p.get("width", 0.4)) / 2
            extra.append({"layer": "met3", "rect": (sn(p["x"] - hw), sn(p.get("y0", 0.0)), sn(p["x"] + hw), sn(p.get("y1", Hm))),
                          "net": p["net"], "kind": "term", "name": f"pin{i}", "id": f"{cname}.{p['net']}.pin{i}"})
        for L, rects in (m.get("obstructions") or {}).items():
            if L in ("met2", "met3"):
                for j, r in enumerate(rects):
                    extra.append({"layer": L, "rect": tuple(sn(v) for v in r), "net": f"#{cname}", "kind": "obs", "name": f"obs_{L}_{j}",
                                  "id": f"{cname}.#obs.{L}.{j}"})
        files = sorted(os.path.join(m["mag_dir"], f) for f in os.listdir(m["mag_dir"]) if f.endswith(".mag")) if os.path.isdir(m.get("mag_dir", "")) else []
        bb = (0.0, 0.0, sn(Wm), sn(Hm))
        ox, oy = (m.get("origin") or [0.0, 0.0])              # the cell stands inside the box by its keep-clear band
        return {"name": cname, "kind": "macro", "body": None, "hv": False, "bbox": bb, "array_bbox": bb, "shapes": [], "bars": [],
                "size": (sn(Wm), sn(Hm)), "extra": extra, "cells": [(m["cell"], sn(ox), sn(oy), cname)], "cell_files": files, "fingers": [], "dummies": [], "strips": [],
                "diff_boxes": [], "active_boxes": [], "rings": [], "rows": []}

    def _gen_grid(self, cname, comp, rows, kind, body):
        """A MOS component in the grid build (ola/grid/cell.py): the same record as `gen` returns, or None when the grid build
        cannot draw this component (the reason is kept in `self.grid_notes[cname]` and the array build is used)."""
        from .grid import cell as GC
        D = self.design
        notes = self.__dict__.setdefault("grid_notes", {})
        try:
            spec = []
            n_units = sum(len(toks) for toks in rows)
            if n_units > GRID_MAX_UNITS:                    # its router's time grows faster than the finger count (256 fingers: 22 s)
                raise GC.GridError(f"the grid build is for small components (pairs, mirrors): {n_units} fingers, at most {GRID_MAX_UNITS}")
            for toks in rows:
                act = [t for t in toks if t != "DUM"]
                dv = D.devices[act[0]]
                if not GC.supported(dv["model"]):
                    raise GC.GridError(f"no grid row for the model {dv['model']}")
                spec.append({"model": dv["model"], "w": dv["w"], "l": dv["l"], "tokens": list(toks),
                             "devs": {t: {k: D.devices[t][k] for k in "DGS"} for t in set(act)}})
            # the ring the component has (add_tap) is drawn: what the layout state says and what is drawn must be the same
            # (until 2026-11-29 only the tap strips were drawn, and rule PL-03 still read "ring" from the state)
            ring = {"type": comp["rings"][0]["type"], "net": comp["rings"][0]["net"]} if comp.get("rings") else None
            pairs = comp["net_pairs"] if comp.get("net_pairs") is not None else D.matched_net_pairs()
            r = GC.build(cname, spec, body, pairs=pairs, ring=ring, rings=comp["rings"][1:], alias=comp.get("net_alias"))
        except GC.GridError as e:
            notes[cname] = str(e)
            return None
        notes.pop(cname, None)
        bars = r["bars"]
        for b in bars:
            b["id"] = f"{cname}.{b['net']}.pin{b['row']}"
            b["rect"] = (b["x0"], round(b["y"] - b["w"] / 2, 3), b["x1"], round(b["y"] + b["w"] / 2, 3))
        for j, e in enumerate(r["extra"]):
            e["id"] = f"{cname}.{e['net']}.strap{j}"
        bb = r["bbox"]
        hv = any("g5v0d10v5" in sp["model"] for sp in spec)
        rings = [{"type": rg["type"], "net": rg["net"], "box": list(bb), "x": [bb[0], bb[2]], "y": [bb[1], bb[3]]} for rg in r["rings_drawn"]]
        g = {"name": cname, "kind": kind, "body": body, "hv": hv, "bbox": bb, "array_bbox": bb, "shapes": r["shapes"], "bars": bars,
             "extra": r["extra"], "cells": [], "cell_files": [], "fingers": r["fingers"], "dummies": r["dummies"], "strips": [],
             "diff_boxes": r["diff_boxes"], "active_boxes": r["active_boxes"], "rings": rings, "rows": r["rows"]}
        g = self._shift_geom(g, -sn(bb[0]), -sn(bb[1]))
        g["size"] = (round(g["bbox"][2] - g["bbox"][0], 3), round(g["bbox"][3] - g["bbox"][1], 3))
        g["build"], g["routed_on"], g["symmetry"], g["wired_symmetric"] = "grid", r["routed_on"], r["symmetry"], r["wired_symmetric"]
        return g

    def frozen(self):
        """Context for a search that asks for the size of and the clearance between the same components many thousand times
        while their content (devices, rows, rings, orientation) stays as it is: inside it gen() and min_gap() answer from a
        memo by component name instead of building the content key each time (the arrangement search of the floorplan spent 85 %
        of its time there). The caller must call .reset() whenever it changes the content of a component; boxes may change."""
        eng = self

        class _F:
            def __enter__(self_):
                self_.old, eng._frozen = eng._frozen, {"gen": {}, "gap": {}}
                return self_

            def reset(self_):
                eng._frozen = {"gen": {}, "gap": {}}

            def __exit__(self_, *a):
                eng._frozen = self_.old
        return _F()

    def gen(self, cname):
        """Geometry of one component with its bbox lower-left at (0, 0). Cached on the component's content."""
        fz = self._frozen
        if fz is not None:
            g = fz["gen"].get(cname)
            if g is None:
                self._frozen = None
                try:
                    g = fz["gen"][cname] = self.gen(cname)
                finally:
                    self._frozen = fz
            return g
        comp = self.s["components"][cname]
        cur = self.net_currents()
        key = cname + json.dumps([comp["devices"], comp["rows"], comp["rings"], comp.get("orient", "R0"), self._old_dummies(comp), self.opt(comp, "dummy_strips"), self.opt(comp, "gen"), comp.get("style"), self.opt(comp, "style"), comp.get("net_pairs"),
                                  sorted(n for n, v in cur.items() if v >= HALO_MIN_MA)])
        if comp.get("macro"):
            key += json.dumps(comp["macro"], sort_keys=True, default=str)
        if "block_pairing" in comp:
            key += json.dumps(comp["block_pairing"], sort_keys=True)
        if key in self._gen_cache:
            return self._gen_cache[key]
        kind, body = self.validate_component(cname, comp)
        if kind == "macro":
            g = self._gen_macro(cname, comp)
            self._gen_cache[key] = g
            return g
        rows = self.oriented(comp["rows"], comp.get("orient", "R0"))
        if kind in ("nfet", "pfet") and not comp.get("cmos") and self.style(comp).get("build") == "grid":
            car = self.current_carriers()
            if car and set(comp["devices"]) & set().union(*car.values()) and (self.opt(comp, "gen") or 0) >= 3:
                # a device that carries load current needs its rows of tracks, the trunk room and the wide straps of the array
                # build: the grid build has pin pads of 1.2 um (31.6 ohm from the supply pin to a 10 mA pass device, 2026-12-02)
                getattr(self, "grid_notes", {}).__setitem__(cname, "this component carries load current: drawn in the array build, with room for its current straps")
                g = None
            else:
                g = self._gen_grid(cname, comp, rows, kind, body)
            if g is not None:
                self._gen_cache[key] = g
                return g
        R = getattr(self, "_gen_" + ("mos" if kind in ("nfet", "pfet") else kind))(cname, comp, rows, kind, body)
        c = R["c"]
        bars = []
        for (net, yy), info in sorted(R["raw"].items(), key=lambda kv: kv[0][1]):
            sp = (R.get("spans") or {}).get((net, yy)) or (min(info["xs"]) - 0.2, max(info["xs"]) + 0.2)    # a track over the diffusion spans its row
            bars.append({"net": net, "kind": info["kind"], "row": info["row"], "y": yy,
                         "x0": round(min(min(info["xs"]) - 0.2, sp[0]), 3), "x1": round(max(max(info["xs"]) + 0.2, sp[1]), 3), "group": info.get("group"),
                         "n": len(info["xs"]), "hidden": bool(info.get("hidden")), "w": (R.get("tw") or {}).get((net, yy), TW)})
        arr = union_box([b for _, b in c.boxes] + [(b["x0"], b["y"] - b["w"] / 2, b["x1"], b["y"] + b["w"] / 2) for b in bars] + R["body_boxes"])
        outer = arr
        rings = []
        # 5 V devices (g5v0d10v5): their own tap layers, the n-well 0.33 um around its taps and p-diffusion, 0.37 um from an
        # n-diffusion to its p-tap ring, 0.76 um from anything in the well to a p-tap (Magic: diff/tap.15b, .17, .19, .20)
        hv = kind in ("nfet", "pfet") and any("g5v0d10v5" in self.design.devices[m]["model"] for u in comp["devices"] for m in self.design.units[u]["members"])
        NW_ENC = 0.33 if hv else globals()["NW_ENC"]
        for i, rg in enumerate(comp["rings"]):
            rk, net = rg["type"], rg["net"]
            if rk == "nw":                                   # outer n-well guard ring: n-well band + n+ tap
                inner = expand(outer, 0.85 if hv else 0.55)
                rbox, rx, ry = ag.ring(c, inner, "n", width=0.5, hv=hv)
                c.paint("nwell", rbox[0] - NW_ENC, rbox[1] - NW_ENC, rbox[2] + NW_ENC, inner[1] + NW_ENC)
                c.paint("nwell", rbox[0] - NW_ENC, inner[3] - NW_ENC, rbox[2] + NW_ENC, rbox[3] + NW_ENC)
                c.paint("nwell", rbox[0] - NW_ENC, rbox[1] - NW_ENC, inner[0] + NW_ENC, rbox[3] + NW_ENC)
                c.paint("nwell", inner[2] - NW_ENC, rbox[1] - NW_ENC, rbox[2] + NW_ENC, rbox[3] + NW_ENC)
                rbox = expand(rbox, NW_ENC)
            else:
                gap = (RING_GAP_TIGHT if self.style(comp)["ring_gap"] == "tight" else RING_GAP) if i == 0 else 0.5
                if hv:
                    gap = max(gap, 0.40) if i == 0 else 0.85
                inner = expand(outer, gap)
                rbox, rx, ry = ag.ring(c, inner, rk, hv=hv)
                if i == 0:                                    # risers without a track (the ring's own net): on into the ring's met1 frame
                    for st_ in R.get("stubs") or []:
                        if st_["net"] != net:
                            raise EngineError(f"internal: a riser of net {st_['net']} has no track and the ring is on {net}")
                        if st_.get("dir", "down" if st_["kind"] == "sd" else "up") == "down":
                            c.paint("metal1", st_["x"] - ag.M1W / 2, ry[0] - 0.145, st_["x"] + ag.M1W / 2, st_["y"])
                        else:
                            c.paint("metal1", st_["x"] - ag.M1W / 2, st_["y"], st_["x"] + ag.M1W / 2, ry[1] + 0.145)
                if i == 0 and R.get("tap_bars") and rk == ("n" if kind == "pfet" else "p"):
                    d_, dc_ = (ag.TAP_HV if hv else ag.TAP)[rk]      # tap bars between the row groups, ring side to ring side
                    for yb in R["tap_bars"]:
                        c.paint(d_, inner[0] - 0.01, yb - 0.205, inner[2] + 0.01, yb + 0.205)
                        for layer, hw in ((dc_, 0.085), ("locali", 0.165), ("viali", 0.085), ("metal1", 0.145)):
                            c.paint(layer, rx[0] - hw, yb - hw, rx[1] + hw, yb + hw)
                if rk == "n" and kind == "pfet" and i == 0:  # one n-well over the array and its tap ring
                    rbox = expand(rbox, NW_ENC)
                    c.paint("nwell", *rbox)
            rings.append({"type": rk, "net": net, "box": r3(rbox), "x": [round(v, 3) for v in rx], "y": [round(v, 3) for v in ry]})
            outer = rbox
        if kind == "pfet" and not rings:                     # no well tap yet: the p-diffusion still needs its n-well
            outer = expand(arr, 0.33 if hv else 0.2)
            c.paint("nwell", *outer)
        # ring ties: the innermost ring is tied to every track of its net (via1 on both ring sides); any ring
        # whose net has no track in this component gets a met2 tie bar along its bottom side
        for i, rg in enumerate(rings):
            own = [b for b in bars if b["net"] == rg["net"] and b["group"] is None] if i == 0 else []
            grp = f"ring{i}"
            if own:
                for b in own:
                    b["x0"], b["x1"], b["group"] = round(rg["x"][0] - 0.2, 3), round(rg["x"][1] + 0.2, 3), grp
                    ag.via1(c, rg["x"][0], b["y"])
                    ag.via1(c, rg["x"][1], b["y"])
            else:
                yb = rg["y"][0]
                bars.append({"net": rg["net"], "kind": "ring", "row": i, "y": round(yb, 3),
                             "x0": round(rg["x"][0] - 0.2, 3), "x1": round(rg["x"][1] + 0.2, 3), "group": grp, "n": 0})
                ag.via1(c, rg["x"][0], yb)
                ag.via1(c, rg["x"][1], yb)
        seen = {}
        for b in bars:
            base = f"{cname}.{b['net']}.{b['kind']}{b['row']}"
            seen[base] = seen.get(base, 0) + 1
            b["id"] = base if seen[base] == 1 else f"{base}_{seen[base]}"
            b["rect"] = (b["x0"], round(b["y"] - b.get("w", TW) / 2, 3), b["x1"], round(b["y"] + b.get("w", TW) / 2, 3))
        for j, e in enumerate(R["extra"]):
            e["id"] = f"{cname}.{e['net']}.{e.get('name') or (e['kind'] + str(j))}"
        shapes = [(layer, tuple(b)) for layer, b in c.boxes]
        bb = union_box([b for _, b in shapes] + [b["rect"] for b in bars] + [outer])
        g = {"name": cname, "kind": kind, "body": body, "hv": hv, "bbox": bb, "array_bbox": arr, "shapes": shapes, "bars": bars,
             "extra": R["extra"], "cells": R["cells"], "cell_files": R["cell_files"], "fingers": R["fingers"], "dummies": R["dummies"], "strips": R.get("strips", []),
             "diff_boxes": R["diff_boxes"], "active_boxes": R["active_boxes"], "rings": rings, "rows": R["rows"]}
        g = self._shift_geom(g, -sn(bb[0]), -sn(bb[1]))
        # a transistor array whose drains or sources carry load current keeps room above and below itself for the two trunks of
        # its current straps (strap_net): the room is part of the component's size, so every tool that arranges components
        # leaves it free without knowing why
        car = self.current_carriers() if kind in ("nfet", "pfet") else {}
        hot = sorted({b["net"] for b in bars if b["kind"] == "sd" and set(comp["devices"]) & car.get(b["net"], set())})
        if hot and (self.opt(comp, "gen") or 0) >= 3:
            g = self._shift_geom(g, 0.0, TRUNK_HALO)
            g["bbox"] = (0.0, 0.0, g["bbox"][2], round(g["bbox"][3] + TRUNK_HALO, 3))
            g["halo"] = {"bottom": TRUNK_HALO, "top": TRUNK_HALO, "for_the_current_nets": hot}
        g["size"] = (round(g["bbox"][2] - g["bbox"][0], 3), round(g["bbox"][3] - g["bbox"][1], 3))
        self._gen_cache[key] = g
        return g

    def current_path_estimate(self, cname):
        """What the current straps of a component can reach in the shape it has now (strap_net: stripes of 5 um on met3 + met4 over
        every second slot, a trunk of 8 um beside the rows with the pin in its middle), per load-current net:
          stripes_ohm   the stripes run along the HEIGHT of the rows and draw current all along: a third of their end-to-end value
          trunk_ohm     the trunk runs along the WIDTH and is fed in its middle: a twelfth of its end-to-end value
          contacts_ohm  the diffusion contacts of the devices themselves (585 ohm per p+ contact, 185 per n+): no wire changes it
        and `best_wire_ohm` / `best_rows`, the smallest stripes + trunk value among the row counts the component can take. A tall narrow array has
        long stripes, a wide flat one a long trunk: measured 2026-12-02 on a 4,800 um pass device drawn 31 x 147 um, 0.33 ohm
        from the pin to the devices, of which 0.09 in the contacts. None for a component without a load-current net."""
        g = self.gen(cname)
        hot = (g.get("halo") or {}).get("for_the_current_nets") or []
        if not hot:
            return None
        rs, W, gap, Wt = 0.047 / 2, 5.0, 1.0, 8.0
        cur, comp, D = self.net_currents(), self.s["components"][cname], self.design
        wire = lambda w_, h_: rs * h_ / W / 3 / max(1, int((w_ + gap) // (W + gap)) // 2) + rs * w_ / Wt / 12
        out = {}
        for net in hot:
            bn = [b for b in g["bars"] if b["net"] == net and b.get("kind") == "sd" and not b.get("hidden")]
            if not bn:
                continue
            longest = max(b["rect"][2] - b["rect"][0] for b in bn)
            long_ = [b for b in bn if (b["rect"][2] - b["rect"][0]) >= 0.5 * longest]
            x0, x1 = min(b["rect"][0] for b in long_), max(b["rect"][2] for b in long_)
            y0, y1 = min(b["rect"][1] for b in long_), max(b["rect"][3] for b in long_)
            w_, h_ = x1 - x0, max(y1 - y0, 1.0)
            n = max(1, int((w_ + gap) // (W + gap)) // 2)
            st_, tr_ = rs * h_ / W / 3 / n, rs * w_ / Wt / 12
            cuts, rc = 0.0, 185.0
            for dname in comp["devices"]:
                d = D.devices.get(dname) or {}
                if d.get("type") in ("nfet", "pfet") and net in (d.get("D"), d.get("S")):
                    fingers = float(d.get("m") or 1) * float(d.get("nf") or 1)
                    cuts += (fingers / 2 + 1) * max(1.0, float(d.get("w") or 0.5) / 0.34)
                    rc = 585.0 if d["type"] == "pfet" else 185.0
            # the row counts this component can take (they divide the finger count of each of its devices): the same fingers in
            # n rows are rows_now / n times as wide and n / rows_now times as high
            g_ = D.row_gcd(comp["devices"])
            total = sum(int((D.units.get(x) or {}).get("count") or 0) for x in comp["devices"])
            # the rows of the device that carries the current (a small second device of the component has rows of its own)
            mine = {x for x in comp["devices"] if net in ((D.devices.get(x) or {}).get("D"), (D.devices.get(x) or {}).get("S"))}
            big = max(mine, key=lambda x: int((D.units.get(x) or {}).get("count") or 0)) if mine else None
            r_now = max(1, sum(1 for r in comp["rows"] if big in r)) if big else max(1, len(comp["rows"]))
            valid = [k for k in range(1, max(1, g_) + 1) if g_ % k == 0 and k <= max(1, total // 2)] or [1]
            # the height of k rows: k times the pitch of a row (the tracks of ONE row span far less than the row is high)
            ys = sorted(b["rect"][1] for b in long_)
            arr = g.get("array_bbox")
            pitch = ((ys[-1] - ys[0]) / (r_now - 1) if r_now > 1 and ys[-1] > ys[0] else (arr[3] - arr[1]) if arr else h_) or h_
            best, best_rows = min((wire(w_ * r_now / k, max(h_ + (k - r_now) * pitch, 1.0)), k) for k in valid)
            rec = {"stripes": n, "stripe_length_um": round(h_, 1), "trunk_length_um": round(w_, 1), "stripes_ohm": round(st_, 4), "trunk_ohm": round(tr_, 4),
                   "wire_ohm": round(st_ + tr_, 4), "rows": r_now, "best_wire_ohm": round(min(best, st_ + tr_), 4),
                   "best_rows": best_rows if best < st_ + tr_ else r_now, "contacts_ohm": round(rc / cuts, 4) if cuts else None}
            if cur.get(net):
                rec["current_mA"] = round(cur[net], 3)
                rec["wire_drop_mV"] = round((st_ + tr_) * cur[net], 1)
                rec["best_wire_drop_mV"] = round(best * cur[net], 1)
            out[net] = rec
        return out or None

    def current_carriers(self):
        """{load-current net: the transistors its current flows through}: the devices with drain AND source on current nets (a pass
        device between supply and output); for a net without such a device, the widest transistor with a drain or source on it.
        A supply that carries 50 mA to the pass device also feeds every small bias device: those are not carriers. Before this
        distinction the trunk room and the straps went to the first component that touched the net, and the pass device was
        skipped because "the net has straps already" (215 ohm in its supply path; 2026-11-29)."""
        nc = self.net_currents()
        cur = {n for n, v in nc.items() if v >= HALO_MIN_MA}
        meas = self.measured_currents()
        key = (tuple(sorted(cur)), bool(meas))
        if getattr(self, "_carriers", (None, None))[0] == key:
            return self._carriers[1]
        mos = {k: d for k, d in self.design.devices.items() if d.get("type") in ("nfet", "pfet") and d.get("D") != d.get("S")}
        if meas and meas.get("devices"):                         # measured: the devices that carry a quarter of the net's current or more
            dv, out = meas["devices"], {}
            for n in cur:
                t_ = {k for k, d in mos.items() if n in (d.get("D"), d.get("S")) and dv.get(k, 0.0) >= max(1.0, 0.25 * nc[n])}
                if t_:
                    out[n] = t_
            if len(out) == len(cur):
                self._carriers = (key, out)
                return out
        width = lambda d: float(d.get("w") or 0) * float(d.get("m") or 1) * float(d.get("nf") or 1)
        through = {k for k, d in mos.items() if d.get("D") in cur and d.get("S") in cur}
        out = {}
        for n in cur:
            t_ = {k for k in through if n in (mos[k]["D"], mos[k]["S"])}
            if not t_:
                cand = [(width(d), k) for k, d in mos.items() if n in (d.get("D"), d.get("S"))]
                t_ = {max(cand)[1]} if cand else set()
            out[n] = t_
        self._carriers = (key, out)
        return out

    def measured_currents(self):
        """{"nets": {net: mA}, "devices": {device: mA}} of the state when the flow measured them (state key currents_mA), or None."""
        m = self.s.get("currents_mA")
        return m if isinstance(m, dict) and isinstance(m.get("nets"), dict) and m["nets"] else None

    def net_currents(self):
        """{net: mA} of the nets that carry load current: measured on the schematic when the flow could (measured_currents),
        else what the analysis declared; overridden by the design's notes."""
        out = {}
        meas = self.measured_currents()
        # measured (a simulation of the schematic: Toolbox.measure_currents) replaces what the analysis declared: a model states
        # 100 mA for the ground net or the gate of the pass device of an LDO, or nothing at all. The designer's notes stay on top
        first = {n: v for n, v in meas["nets"].items() if v >= 0.1} if meas else (self.s.get("analysis") or {}).get("net_currents_mA")
        for src in (first, self.design.notes.get("net_currents_mA")):
            for n, v in (src or {}).items() if isinstance(src, dict) else ():
                try:
                    if n in self.design.nets and float(v) > 0:
                        out[n] = float(v)
                except (TypeError, ValueError):
                    pass
        return out

    def size(self, cname):
        return self.gen(cname)["size"]

    def origin(self, cname):
        """Lower-left of the component content inside its box (centred unless place() set an offset)."""
        comp = self.s["components"][cname]
        w, h = self.size(cname)
        box = comp.get("box")
        if not box:
            return None
        off = comp.get("offset")
        if off is None:
            off = [sn((box["w"] - w) / 2), sn((box["h"] - h) / 2)]
        return sn(box["x"] + off[0]), sn(box["y"] + off[1])

    def placed(self, cname):
        g = self.gen(cname)
        o = self.origin(cname)
        if o is None:
            return None
        c = self._placed_cache.get(cname)                 # same generated geometry at the same place: the shifted copy is reused
        if c is not None and c[0] is g and c[1] == o:
            return c[2]
        out = self._shift_geom(g, o[0], o[1])
        self._placed_cache[cname] = (g, o, out)
        return out

    def placed_all(self):
        return {n: self.placed(n) for n, c in self.s["components"].items() if c.get("box")}

    def outline_rects(self, cname):
        """What a placed component really covers, as rectangles. Normally its box. A capacitor array with rows of unequal
        length covers only its rows and the frame of its tap ring: the corner the short rows leave is free."""
        g = self.placed(cname)
        if g is None:
            return []
        comp = self.s["components"][cname]
        if g["kind"] != "cap" or len({len(r) for r in comp["rows"]}) == 1:
            return [tuple(g["bbox"])]
        a = g["array_bbox"]
        out = [(a[0], a[1] + ri["y0"] - g["rows"][0]["y0"], a[0] + (len(ri["tokens"]) - 1) * ri["pitch"] + ri["w"] + 0.4, a[1] + ri["y1"] - g["rows"][0]["y0"] + 1.5)
               for ri in g["rows"]]
        b, t = g["bbox"], 1.3                                 # the ring: four strips along the box
        if comp["rings"]:
            out += [(b[0], b[1], b[2], b[1] + t), (b[0], b[3] - t, b[2], b[3]), (b[0], b[1], b[0] + t, b[3]), (b[2] - t, b[1], b[2], b[3])]
        return out

    def nwell_inset(self, cname):
        """Distance from the component's edge to its n-well (None: no n-well). PNP cells hold an n-well base: 0."""
        g = self.gen(cname)
        if g["kind"] == "pnp":
            return 0.0
        wells = [b for layer, b in g["shapes"] if layer == "nwell"]
        if not wells:
            return None
        w, bb = union_box(wells), g["bbox"]
        return round(max(0.0, min(w[0] - bb[0], w[1] - bb[1], bb[2] - w[2], bb[3] - w[3])), 3)

    def has_nwell_edge(self, cname):
        return self.nwell_inset(cname) is not None

    def min_gap(self, a, b):
        """Required clearance between two component boxes: n-well to n-well 1.27 um (nwell.2a) measured between the
        wells themselves, otherwise the tap-ring spacing."""
        fz = self._frozen
        if fz is not None:
            v = fz["gap"].get((a, b))
            if v is None:
                v = fz["gap"][(a, b)] = fz["gap"][(b, a)] = self._min_gap(a, b)
            return v
        return self._min_gap(a, b)

    def _min_gap(self, a, b):
        base = 0.60 if "pnp" in (self.gen(a)["kind"], self.gen(b)["kind"]) else 0.30
        ia, ib = self.nwell_inset(a), self.nwell_inset(b)
        hv = self.gen(a).get("hv") or self.gen(b).get("hv")
        if ia is None or ib is None:
            return max(base, 0.80) if hv else base           # a 5 V well next to a p-tap ring: 0.76 um (diff/tap.20)
        return round(max(base, (2.0 if hv else 1.27) - ia - ib), 2)   # two wells: 1.27 um, 2.0 um when one holds 5 V devices (nwell.8)

    def box_conflicts(self, cname, box):
        out = []
        for other, comp in self.s["components"].items():
            ob = comp.get("box")
            if other == cname or not ob:
                continue
            a = (box["x"], box["y"], box["x"] + box["w"], box["y"] + box["h"])
            b = (ob["x"], ob["y"], ob["x"] + ob["w"], ob["y"] + ob["h"])
            gap = rect_gap(a, b)
            need = self.min_gap(cname, other)
            if overlap(a, b):
                out.append(f"overlaps component {other} (box x {b[0]:g}..{b[2]:g}, y {b[1]:g}..{b[3]:g})")
            elif gap < need - EPS:
                out.append(f"only {gap:.3f} um from component {other}; need >= {need} um"
                           + (" (two n-wells: nwell.2a 1.27)" if need > 1 else " (tap ring spacing)"))
        return out

    # ======================================================================== tagged shapes (met2 and up)
    def tagged(self):
        ver = self.store.version
        if self._tag_cache[0] == ver:
            return self._tag_cache[1]
        back = getattr(self.store, "restored", None)          # a rollback: the layout is again what it was at an earlier version
        hist = self.__dict__.setdefault("_tag_hist", {})
        if back and back[0] == ver and back[1] in hist:
            out = hist[back[1]]
            self._tag_cache = (ver, out)
            self._remember(ver, out)
            idx, n = getattr(self, "_sidx", None), len(out)   # the index of a longer list that starts with this one: cut back
            if idx is not None and idx[0] is not out and n and len(idx[0]) >= n and idx[0][0] is out[0] and idx[0][n - 1] is out[n - 1]:
                for lst in idx[1].values():
                    while lst and lst[-1] >= n:
                        lst.pop()
                self._sidx = (out, idx[1], idx[2])
            return out
        out = []
        for cname, g in self.placed_all().items():
            for b in g["bars"]:
                out.append({"layer": "met2", "rect": b["rect"], "net": b["net"], "kind": "track" if b.get("hidden") else "term", "id": b["id"],
                            "comp": cname, "group": (f"{cname}:{b['group']}" if b["group"] else None)})
            for e in g["extra"]:                              # capacitor plates and top-plate mesh (met3 / met4)
                out.append({"layer": e["layer"], "rect": tuple(e["rect"]), "net": e["net"], "kind": e["kind"], "id": e["id"], "comp": cname,
                            "group": (f"{cname}:{e['group']}" if e.get("group") else None), "space": e.get("space", 0.0)})
        for w in self.s["wires"]:
            out.append({"layer": w["layer"], "rect": tuple(w["rect"]), "net": w["net"], "kind": "wire", "id": w["id"], "route": w["route"]})
        for v in self.s["vias"]:
            out.append({"layer": v["lo"], "rect": tuple(v["lo_pad"]), "net": v["net"], "kind": "viapad", "id": v["id"], "route": v["route"]})
            out.append({"layer": v["hi"], "rect": tuple(v["hi_pad"]), "net": v["net"], "kind": "viapad", "id": v["id"], "route": v["route"]})
        self._tag_cache = (self.store.version, out)
        self._remember(self.store.version, out)
        return out

    def _remember(self, version, shapes):
        """The shape lists of the last layout versions, for `tagged` after a rollback. A list is never changed once it is here."""
        hist = self.__dict__.setdefault("_tag_hist", {})
        hist[version] = shapes
        while len(hist) > 64:
            hist.pop(next(iter(hist)))

    def _bump(self, wires=(), vias=()):
        """The layout just changed by exactly these new wires / vias (already appended to the state): the version goes up, and
        the cached shape list and its index take the new shapes in instead of being built again from every component, wire and
        via. Building them again after every wire was 60 % of the trial route of a 137-block design (5,900 times, 2026-11-29).
        The cached list is replaced by a longer copy, never changed in place: a caller that still holds the old list keeps it."""
        v0 = self.store.version
        self.store.version += 1
        tc = self._tag_cache
        if tc[0] != v0 or tc[1] is None:
            return
        old = tc[1]
        add = [{"layer": w["layer"], "rect": tuple(w["rect"]), "net": w["net"], "kind": "wire", "id": w["id"], "route": w["route"]} for w in wires]
        for v in vias:
            add.append({"layer": v["lo"], "rect": tuple(v["lo_pad"]), "net": v["net"], "kind": "viapad", "id": v["id"], "route": v["route"]})
            add.append({"layer": v["hi"], "rect": tuple(v["hi_pad"]), "net": v["net"], "kind": "viapad", "id": v["id"], "route": v["route"]})
        out = old + add
        self._tag_cache = (self.store.version, out)
        self._remember(self.store.version, out)
        idx = getattr(self, "_sidx", None)
        if idx is not None and idx[0] is old:
            cells = idx[1]
            for k, sh in enumerate(add, len(old)):
                self._index(cells, k, sh)
            self._sidx = (out, cells, idx[2])

    def _index(self, cells, k, sh):
        r, C_ = sh["rect"], self.CELL
        x0, x1, y0, y1 = int(r[0] // C_), int(r[2] // C_), int(r[1] // C_), int(r[3] // C_)
        if (x1 - x0 + 1) * (y1 - y0 + 1) > self.BIG:         # a very large plate: one list per layer, always looked at
            cells.setdefault((sh["layer"], "big"), []).append(k)
            return
        for cx in range(x0, x1 + 1):
            for cy in range(y0, y1 + 1):
                cells.setdefault((sh["layer"], cx, cy), []).append(k)

    def terminals(self, net=None):
        return [t for t in self.tagged() if t["kind"] == "term" and (net is None or t["net"] == net)]

    def strapped_terminals(self, net):
        """The terminals of `net` that its current straps (strap_net) stand on: every track of the net in a component a strap
        crosses. A column for the rest of the net must not pick these up again (it would tap the current path somewhere)."""
        straps = [w for w in self.s["wires"] if w.get("strap") and w["net"] == net]
        if not straps:
            return set()
        ts = self.terminals(net)
        comp = lambda t: str(t["id"]).split(".")[0]
        comps = {comp(t) for t in ts if any(overlap(tuple(w["rect"]), tuple(t["rect"])) for w in straps)}
        return {t["id"] for t in ts if comp(t) in comps}

    @staticmethod
    def _need_space(layer, a, b):
        L = LAYERS[layer]
        wide = lambda r: min(r[2] - r[0], r[3] - r[1]) > 3.0
        return L["wide_space"] if (wide(a) or wide(b)) else L["space"]

    CELL = 40.0                                              # um, bucket size of the shape index
    BIG = 64                                                 # a shape over more buckets than this is in the "big" list (a trunk of
                                                             # 500 um covers 13: with a limit of 4, every trunk of a large top level
                                                             # was looked at in every spacing check, 575 shapes per check)

    def _near(self, shapes, layer, rect):
        """The shapes of `shapes` on `layer` that can lie within any spacing of rect, in list order. For the layout's own shape
        list (Engine.tagged) from buckets of 40 um that are built once per layout version: a top level with 67 blocks has 3400
        shapes and asked 58,000 times per arrangement, which was half of its 20 minutes (2026-11-29). Any other list: all of it."""
        tc = getattr(self, "_tag_cache", None)
        if tc is None or shapes is not tc[1] or len(shapes) < 150:
            return shapes
        idx = getattr(self, "_sidx", None)
        if idx is None or idx[0] is not shapes:
            cells, far = {}, 2.0
            for k, sh in enumerate(shapes):
                far = max(far, sh.get("space", 0.0) + 0.5)
                self._index(cells, k, sh)
            idx = self._sidx = (shapes, cells, far)
        _, cells, far = idx
        C_ = self.CELL
        ks = set(cells.get((layer, "big"), ()))
        for cx in range(int((rect[0] - far) // C_), int((rect[2] + far) // C_) + 1):
            for cy in range(int((rect[1] - far) // C_), int((rect[3] + far) // C_) + 1):
                c = cells.get((layer, cx, cy))
                if c:
                    ks.update(c)
        return [shapes[k] for k in sorted(ks)]

    def conflicts(self, layer, rect, net, shapes=None, skip_ids=()):
        out = []
        x0, y0, x1, y1 = rect
        lim = max(LAYERS[layer]["wide_space"], LAYERS[layer]["space"])
        for sh in self._near(shapes if shapes is not None else self.tagged(), layer, rect):
            if sh["layer"] != layer:
                continue
            # no rule below asks for more than the wide spacing or the shape's own clearance: a shape that far away along x
            # or along y cannot be in conflict (exact, and most of the shapes near a long column fail this test)
            r, m = sh["rect"], sh.get("space", 0.0)
            if m < lim:
                m = lim
            if r[0] - x1 >= m or x0 - r[2] >= m or r[1] - y1 >= m or y0 - r[3] >= m:
                continue
            if sh["id"] in skip_ids:
                continue
            gap = rect_gap(rect, sh["rect"])
            need = max(self._need_space(layer, rect, sh["rect"]), sh.get("space", 0.0))
            if sh["net"] != net:
                if gap < need - EPS:
                    out.append({"type": "short" if gap < EPS else "spacing", "net": sh["net"], "id": sh["id"], "kind": sh["kind"],
                                "gap": round(gap, 3), "need": need, "rect": r3(sh["rect"])})
            elif need - EPS <= gap < LAYERS[layer]["wide_space"] - EPS and not touches(rect, sh["rect"]):
                # met3.3c / met2.3c ...: two thin features that both hang on one LARGE piece of their net (wider than 3 um, e.g. a
                # capacitor plate with its tab, and a column that runs over that plate) need the wide spacing between them
                pool = self._near(shapes if shapes is not None else self.tagged(), layer, rect)
                if any(o["net"] == net and o["layer"] == layer and o is not sh and min(o["rect"][2] - o["rect"][0], o["rect"][3] - o["rect"][1]) > 3.0
                       and touches(rect, o["rect"]) and touches(o["rect"], sh["rect"]) for o in pool):
                    out.append({"type": "notch", "net": sh["net"], "id": sh["id"], "kind": sh["kind"], "gap": round(gap, 3),
                                "need": LAYERS[layer]["wide_space"], "rect": r3(sh["rect"])})
            elif EPS < gap < need - EPS and not touches(rect, sh["rect"]):
                # The wide clearance of a capacitor plate holds for metal of the same net too (Magic's capm.11), unless that metal
                # is one piece with the plate on this layer: e.g. the lengthening of a column that already runs over the plate.
                # Two features that hang on one LARGE piece of metal (a plate wider than 3 um) need the wide spacing between them
                # (met3.3c): a column over its own plate 0.31 um beside the plate's tab was accepted until 2026-11-29 and cost one
                # block four attempts.
                if sh.get("space"):
                    link = [o for o in (shapes if shapes is not None else self.tagged())
                            if o["net"] == net and o["layer"] == layer and o is not sh and touches(rect, o["rect"]) and touches(o["rect"], sh["rect"])]
                    big = any(min(o["rect"][2] - o["rect"][0], o["rect"][3] - o["rect"][1]) > 3.0 for o in link)
                    if link and gap >= (LAYERS[layer]["wide_space"] if big else self._need_space(layer, rect, sh["rect"])) - EPS:
                        continue
                out.append({"type": "notch", "net": sh["net"], "id": sh["id"], "kind": sh["kind"], "gap": round(gap, 3),
                            "need": need, "rect": r3(sh["rect"])})
        return out

    # ======================================================================== routing
    def _layer(self, layer):
        l = LAYER_ALIAS.get(str(layer).lower(), str(layer).lower())
        if l not in LAYERS:
            raise EngineError(f"layer '{layer}' is not a routing layer. Use met2, met3, met4 or met5 (li1/met1 are device-internal; "
                              "met5 is 1.6 um wide and is for wires that pass over blocks)")
        return l

    def _net(self, net):
        if net not in self.design.nets:
            raise EngineError(f"unknown net '{net}'. Nets: {sorted(self.design.nets)}")
        return net

    def _free_coord(self, layer, rect, net, axis, shapes):
        """Nearest shift of rect along axis (0 = x, 1 = y) that has no conflict; None if not within 8 um."""
        for k in range(1, 161):
            for sgn in (1, -1):
                d = sgn * k * 0.05
                r = (rect[0] + d, rect[1], rect[2] + d, rect[3]) if axis == 0 else (rect[0], rect[1] + d, rect[2], rect[3] + d)
                if not self.conflicts(layer, r, net, shapes):
                    return round(d, 3)
        return None

    def route(self, net, layer, path, width=None, extend=True):
        """extend=False: draw only the wire (and its vias); do not pull the net's met2 tracks out to a met3 column. The top level
        of a hierarchical design uses it for wires that run past blocks which are already routed inside."""
        net, layer = self._net(net), self._layer(layer)
        L = LAYERS[layer]
        if not self.terminals(net):
            raise EngineError(f"net {net} has no placed terminal yet (place its components first)")
        try:
            pts = [(sn(float(p[0])), sn(float(p[1]))) for p in path]
        except Exception:
            raise EngineError("path must be a list of [x, y] points in um, e.g. [[12.0, 1.5], [12.0, 9.0]]")
        pts = [p for i, p in enumerate(pts) if i == 0 or p != pts[i - 1]]
        if len(pts) < 2:
            raise EngineError(f"path needs at least two different points, the two ENDS of the wire; you gave the point {list(pts[0]) if pts else path} "
                              f"only. A column: route('{net}', '{layer}', [[x, y_low], [x, y_high]]). To connect two things at one spot use add_via, "
                              "not a wire of zero length. Sending the same call again gives the same answer.")
        W = check_width(width) if width else L["default_w"]
        W = round(round(W / 0.01) * 0.01, 2)
        if W < L["min_w"] - EPS:
            raise EngineError(f"width {W} is below the {layer} minimum width {L['min_w']}")
        segs = []
        for (x0, y0), (x1, y1) in zip(pts, pts[1:]):
            if abs(x0 - x1) > EPS and abs(y0 - y1) > EPS:
                raise EngineError(f"segment ({x0}, {y0}) -> ({x1}, {y1}) is diagonal. Wires are Manhattan: insert a corner point, "
                                  f"e.g. [{x0}, {y0}], [{x1}, {y0}], [{x1}, {y1}]")
            d = "V" if abs(x0 - x1) < EPS else "H"
            rect = (sn(min(x0, x1) - W / 2), sn(min(y0, y1) - W / 2), sn(max(x0, x1) + W / 2), sn(max(y0, y1) + W / 2))
            segs.append({"dir": d, "rect": rect, "x": x0 if d == "V" else None, "y": y0 if d == "H" else None,
                         "a": min(y0, y1) if d == "V" else min(x0, x1), "b": max(y0, y1) if d == "V" else max(x0, x1)})
        if len(segs) == 1:                                   # minimum area: lengthen a too-short single segment
            r = segs[0]["rect"]
            need_len = math.ceil((L["area"] / W + 0.01) / 0.01) * 0.01
            ln = (r[3] - r[1]) if segs[0]["dir"] == "V" else (r[2] - r[0])
            if ln < need_len:
                e = sn((need_len - ln) / 2 + G)
                segs[0]["rect"] = (r[0], r[1] - e, r[2], r[3] + e) if segs[0]["dir"] == "V" else (r[0] - e, r[1], r[2] + e, r[3])
        shapes = self.tagged()
        bad = []
        for sg in segs:
            for cf in self.conflicts(layer, sg["rect"], net, shapes):
                bad.append((sg, cf))
        if bad:
            sg, cf = bad[0]
            msg = [f"route rejected: {layer} wire of net {net} "
                   + ("would SHORT to" if cf["type"] == "short" else "is too close to" if cf["type"] == "spacing" else "leaves a notch next to")
                   + f" {cf['kind']} {cf['id']} of net {cf['net']} at x {cf['rect'][0]}..{cf['rect'][2]}, y {cf['rect'][1]}..{cf['rect'][3]}"
                   + f" (gap {cf['gap']} um, need >= {cf['need']} um)."]
            if len(bad) > 1:
                msg.append(f"{len(bad)} conflicts in total, with nets {sorted({c['net'] for _, c in bad})}.")
            d = self._free_coord(layer, sg["rect"], net, 0 if sg["dir"] == "V" else 1, shapes)
            if d is not None:
                msg.append(f"Nearest free position for this segment: " +
                           (f"x = {round(sg['x'] + d, 3)}" if sg["dir"] == "V" else f"y = {round(sg['y'] + d, 3)}") + ".")
            if cf["kind"] == "plate":                         # a MIM capacitor: bottom plate on met3, top plate and mesh on met4
                box = next((g["bbox"] for n_, g in self.placed_all().items() if n_ == str(cf["id"]).split(".")[0]), None)
                msg.append("That is a plate of a MIM capacitor: the capacitor fills met3 AND met4 over its whole box"
                           + (f" (x {round(box[0], 2)}..{round(box[2], 2)}, y {round(box[1], 2)}..{round(box[3], 2)})" if box else "")
                           + ", so no column can run over it. Put the column beside the capacitor, or cross it on met2.")
            else:
                msg.append("Or use another layer (met2 / met3 / met4 do not short to each other).")
            raise EngineError(" ".join(msg))
        rid = self.store.new_id("R")
        new, info = [], {"route": rid, "net": net, "layer": layer, "width": W, "extended_terminals": [], "vias": [], "blocked": [], "warnings": []}
        for i, sg in enumerate(segs):
            new.append({"id": f"{rid}.{i}", "route": rid, "net": net, "layer": layer, "rect": r3(sg["rect"]), "kind": "wire"})
        # same-net met2 tracks reached by a vertical met3 wire: extend the track to the wire
        if layer == "met3" and extend:
            n_ext = 0
            for sg in segs:
                if sg["dir"] != "V":
                    continue
                meshes = set()
                on_strap = self.strapped_terminals(net)
                for t in self.terminals(net):
                    ty = (t["rect"][1] + t["rect"][3]) / 2
                    if not (sg["a"] - EPS <= ty <= sg["b"] + EPS) or t["id"] in on_strap:
                        continue
                    x = sg["x"]
                    if t["layer"] == "met4":                  # capacitor top-plate mesh: a met4 strap out to the column
                        if t["group"] in meshes or t["rect"][0] <= x <= t["rect"][2]:
                            continue
                        ext = (t["rect"][2] - 0.01, sn(ty - 0.2), sn(x + 0.2), sn(ty + 0.2)) if x > t["rect"][2] else \
                              (sn(x - 0.2), sn(ty - 0.2), t["rect"][0] + 0.01, sn(ty + 0.2))
                        cf = self.conflicts("met4", ext, net, shapes)
                        if cf:
                            info["blocked"].append({"terminal": t["id"], "reason": f"met4 strap to x={x} blocked by {cf[0]['kind']} {cf[0]['id']} "
                                                    f"of net {cf[0]['net']} at x {cf[0]['rect'][0]}..{cf[0]['rect'][2]}"})
                            continue
                        new.append({"id": f"{rid}.e{n_ext}", "route": rid, "net": net, "layer": "met4", "rect": r3(ext), "kind": "ext"})
                        n_ext += 1
                        meshes.add(t["group"])
                        info["extended_terminals"].append(t["id"])
                        continue
                    if t["layer"] != "met2":
                        continue
                    if t["rect"][0] + 0.185 <= x <= t["rect"][2] - 0.185:
                        continue
                    if any(sh["net"] == net and sh["layer"] == "met2" and sh["kind"] == "wire" and overlap(sh["rect"], sg["rect"])
                           and abs((sh["rect"][1] + sh["rect"][3]) / 2 - ty) < 0.01 and touches(sh["rect"], t["rect"]) for sh in shapes):
                        continue                          # this track already reaches the column through an earlier extension
                    # the extension always covers the full width of the column (a column near the END of a track would otherwise
                    # overlap neither the track nor the extension by a whole via)
                    ext = (min(t["rect"][2] - 0.01, sn(x - 0.2)), t["rect"][1], sn(x + 0.2), t["rect"][3]) if x > t["rect"][2] - 0.185 else \
                          (sn(x - 0.2), t["rect"][1], max(t["rect"][0] + 0.01, sn(x + 0.2)), t["rect"][3])
                    # also against the extensions made earlier in this same call: two tracks of neighbouring components a few
                    # hundredths apart in height would otherwise leave a notch between their extensions
                    cf = self.conflicts("met2", ext, net, shapes + [{"layer": w_["layer"], "rect": tuple(w_["rect"]), "net": w_["net"], "kind": "wire",
                                                                    "id": w_["id"]} for w_ in new if w_["layer"] == "met2"])
                    if cf:
                        why = (f"met2 extension to x={x} blocked by {cf[0]['kind']} {cf[0]['id']} of net {cf[0]['net']} "
                               f"at x {cf[0]['rect'][0]}..{cf[0]['rect'][2]}")
                        br = self._bridge(net, t, x, ty, cf, shapes, new, rid, n_ext, sg["a"], sg["b"])
                        if br["wires"] is None:
                            info["blocked"].append({"terminal": t["id"], "reason": why + "; a met4 jumper over the obstacle is not possible either: "
                                                    + br["why"]})
                        else:
                            n_ext += len(br["wires"])
                            new += br["wires"]
                            info.setdefault("bridged_terminals", []).append(
                                {"terminal": t["id"], "how": f"{why}; joined instead by a met4 jumper at y={br['y']} from x={br['xs']} to the column"})
                        continue
                    new.append({"id": f"{rid}.e{n_ext}", "route": rid, "net": net, "layer": "met2", "rect": r3(ext), "kind": "ext"})
                    n_ext += 1
                    info["extended_terminals"].append(t["id"])
        if info["blocked"] and len(new) == len(segs) and layer == "met3" and len(segs) == 1 \
                and not any(overlap(segs[0]["rect"], sh["rect"]) for sh in shapes if sh["net"] == net and sh["layer"] in ("met2", "met4")):
            sg = segs[0]
            side = "left" if any(sg["x"] > t["rect"][2] for t in self.terminals(net)) else "right"
            self.s["next_id"] -= 1
            raise EngineError(f"route rejected: a met3 column of {net} at x={sg['x']} would connect to nothing. "
                              + " ".join(f"{b['terminal']}: {b['reason']}." for b in info["blocked"])
                              + f" Put the column on the {side} side of the component that holds the track (or in a gap next to it), "
                                "so that no other component lies between the track and the column.")
        self.s["wires"] += new
        self._bump(wires=new)
        # vias where the new shapes overlap same-net shapes on the adjacent layers
        for w in new:
            self._auto_vias(w, rid, info)
        info["wires"] = len(new)
        info["length_um"] = round(sum(sg["b"] - sg["a"] for sg in segs), 3)
        return info

    def _bridge(self, net, t, x, ty, cf, shapes, new, rid, n0, ya=None, yb=None):
        """A met2 track that cannot be extended to the met3 column at x (another net's met2 is in the way):
        go up from the track (via2, a met3 patch, via3) and cross over on met4 to the column.

        Tried in turn: stack positions from the far end of what the track can reach, stepping back along the track,
        and finally on the track itself; and for each, the jumper at the track's own height or one or two met4
        pitches above / below it (the met3 patch is then a short vertical stub), as long as the column covers that height.
        Returns {"wires": [...], "xs": stack x} or {"wires": None, "why": ...}."""
        r = t["rect"]
        right = x > r[2] - 0.185
        reach = (min(c["rect"][0] - c["need"] for c in cf) - G) if right else (max(c["rect"][2] + c["need"] for c in cf) + G)
        allsh = shapes + [{"layer": w["layer"], "rect": tuple(w["rect"]), "net": w["net"], "kind": "wire", "id": w["id"]} for w in new]
        why = "no stack position on the track"
        cands = []
        for k in range(6):
            xs = sn((min(reach - 0.25, x - 0.9) - 0.8 * k) if right else (max(reach + 0.25, x + 0.9) + 0.8 * k))
            if r[0] + 0.2 <= xs or right is False:
                if (right and xs >= r[0] + 0.2) or (not right and xs <= r[2] - 0.2):
                    cands.append(xs)
        mid = sn((r[0] + r[2]) / 2)
        if (r[2] - r[0]) >= 0.37 and mid not in cands:
            cands.append(mid)                                 # on the track itself (a short single-contact track)
        for xs in cands:
            if abs(xs - x) < 0.85:
                continue
            if right:
                ext = (r[2] - 0.01, r[1], sn(xs + 0.25), r[3]) if xs + 0.25 > r[2] else None
            else:
                ext = (sn(xs - 0.25), r[1], r[0] + 0.01, r[3]) if xs - 0.25 < r[0] else None
            if ext and self.conflicts("met2", ext, net, allsh):
                why = "the track cannot be extended towards the column"
                continue
            for dy in (0.0, 0.8, -0.8, 1.6, -1.6):
                yj = sn(ty + dy)
                if ya is not None and not (ya - 0.21 <= yj <= yb + 0.21):
                    continue
                patch = (sn(xs - 0.2), sn(min(ty, yj) - 0.35), sn(xs + 0.2), sn(max(ty, yj) + 0.35))
                jump = (sn(min(xs, x) - 0.2), sn(yj - 0.2), sn(max(xs, x) + 0.2), sn(yj + 0.2))
                if C.ROUTE_OVER_OWN and (self.over_keepout(jump, net) or self.over_keepout(patch, net)):
                    why = "the jumper would run over matched devices of a component the net does not belong to (RT-06)"
                    continue
                c3, c4 = self.conflicts("met3", patch, net, allsh), self.conflicts("met4", jump, net, allsh)
                if c3 or c4:
                    c = (c4 or c3)[0]
                    why = (f"no room for a {'met4 jumper' if c4 else 'met3 patch'} near y={round(ty, 3)}: {c['kind']} {c['id']} of net {c['net']} "
                           f"is {c['gap']} um away (need {c['need']})")
                    continue
                wires = []
                if ext:
                    wires.append({"id": f"{rid}.e{n0}", "route": rid, "net": net, "layer": "met2", "rect": r3(ext), "kind": "ext"})
                wires.append({"id": f"{rid}.e{n0 + len(wires)}", "route": rid, "net": net, "layer": "met3", "rect": r3(patch), "kind": "patch"})
                wires.append({"id": f"{rid}.e{n0 + len(wires)}", "route": rid, "net": net, "layer": "met4", "rect": r3(jump), "kind": "jumper"})
                return {"wires": wires, "xs": xs, "y": yj}
        return {"wires": None, "why": why}

    def _via_def(self, la, lb):
        lo, hi = sorted((la, lb), key=lambda l: LAYERS[l]["i"])
        if (lo, hi) not in VIAS:
            raise EngineError(f"no single via between {la} and {lb}; go through the layers in between (met2-via2-met3-via3-met4-via4-met5)")
        return lo, hi, VIAS[(lo, hi)]

    @staticmethod
    def via_cuts(vd, length, cap=4):
        """How many cuts of this via fit side by side in a contact box of the given length (1 = the plain via). cap: at most this
        many (4 for an ordinary wire; a wide wire, which is wide because it carries current, takes all that fit)."""
        if "cut" not in vd:
            return 1
        return max(1, min(cap, int((length - (vd["box"] - vd["cut"]) + vd["space"] + 1e-6) // (vd["cut"] + vd["space"]))))

    def _place_via(self, net, lo, hi, vd, x, y, rid, lo_dir="H", check=True, nx=1, ny=1):
        """nx, ny: cuts side by side in x / y. Magic fills the larger contact box with them (no single via where the two wires
        overlap far enough for more: a wide supply or current wire gets its array by itself)."""
        x, y = sn(x), sn(y)
        hx = sn((vd["box"] + (nx - 1) * (vd.get("cut", 0) + vd.get("space", 0))) / 2)
        hy = sn((vd["box"] + (ny - 1) * (vd.get("cut", 0) + vd.get("space", 0))) / 2)
        ex = (vd["lo_ext"], 0.0) if lo_dir == "H" else (0.0, vd["lo_ext"])
        # a via on a WIDE wire of its own net (a current strap), a few nm from the wire's edge: its pad stood 5 nm out of the
        # strap, and two such pads 0.32 um apart are "features attached to large metal" closer than 0.4 um (met3.3c / met3.3d,
        # two errors nothing in a run removed; 2026-12-02). The via moves in by that little, so that its pad ends at the edge
        for layer, px, py in ((hi, hx + vd["hi_all"], hy + vd["hi_all"]), (lo, hx + vd["lo_all"] + ex[0], hy + vd["lo_all"] + ex[1])):
            for w in self.s["wires"]:
                r = w["rect"]
                if w["net"] != net or w["layer"] != layer or min(r[2] - r[0], r[3] - r[1]) < WIDE_UM - EPS \
                        or not (r[0] <= x <= r[2] and r[1] <= y <= r[3]):
                    continue
                for lo_e, hi_e, c, half in ((r[0], r[2], "x", px), (r[1], r[3], "y", py)):
                    v_ = x if c == "x" else y
                    if hi_e - lo_e < 2 * half:
                        continue
                    out_lo, out_hi = lo_e - (v_ - half), (v_ + half) - hi_e
                    d_ = sn(out_lo) if 0 < out_lo <= 0.1 else -sn(out_hi) if 0 < out_hi <= 0.1 else 0.0
                    if d_:
                        x, y = (sn(x + d_), y) if c == "x" else (x, sn(y + d_))
        lo_pad = (x - hx - vd["lo_all"] - ex[0], y - hy - vd["lo_all"] - ex[1], x + hx + vd["lo_all"] + ex[0], y + hy + vd["lo_all"] + ex[1])
        hi_pad = expand((x - hx, y - hy, x + hx, y + hy), vd["hi_all"])
        # cut spacing (via2.2 / via3.2, measured between Magic's contact boxes): a via right beside another one is refused, also on
        # the same net. It happens when one column picks up tracks of two neighbouring components whose heights differ a little.
        need = {"via2": 0.12, "via3": 0.08, "via4": 0.42}.get(vd["name"], 0.1)
        box = (x - hx, y - hy, x + hx, y + hy)
        for v in self.s["vias"]:
            if v["type"] == vd["name"] and rect_gap(box, tuple(v["box"])) < need - EPS and (abs(v["x"] - x) > EPS or abs(v["y"] - y) > EPS):
                return None, f"{vd['name']} at ({x}, {y}) would be too close to via {v['id']} of net {v['net']} at ({v['x']}, {v['y']})"
        for layer, b in self.gen_vias():                  # the vias the generators drew themselves (capacitor tabs), same rule
            if layer == vd["magic"] and rect_gap(box, b) < need - EPS:
                return None, f"{vd['name']} at ({x}, {y}) would be too close to a {layer} of a component at x {b[0]}..{b[2]}, y {b[1]}..{b[3]}"
        if vd["name"] == "via2":                          # capm.8: no via2 under a MiM capacitor's top plate or within 0.1 um of it
            for b in self.gen_caps():                     # (a jumper of the plate's own net landed on the bottom plate there)
                if rect_gap(box, b) < 0.1 - EPS:
                    return None, f"via2 at ({x}, {y}) would be under or within 0.1 um of a MiM capacitor plate at x {b[0]}..{b[2]}, y {b[1]}..{b[3]} (capm.8)"
        if check:
            shapes = self.tagged()
            for layer, pad in ((lo, lo_pad), (hi, hi_pad)):
                cf = [c for c in self.conflicts(layer, pad, net, shapes) if c["type"] != "notch"]
                if cf:
                    return None, f"via pad on {layer} at ({x}, {y}) too close to {cf[0]['kind']} {cf[0]['id']} of net {cf[0]['net']}"
        v = {"id": self.store.new_id("V"), "route": rid, "net": net, "type": vd["name"], "lo": lo, "hi": hi, "x": x, "y": y,
             "box": r3(box), "lo_pad": r3(lo_pad), "hi_pad": r3(hi_pad)}
        if nx * ny > 1:
            v["cuts"] = [nx, ny]
        self.s["vias"].append(v)
        self._bump(vias=[v])
        self._fill_pad_notches(v)
        return v, None

    def gen_vias(self):
        """The via2 / via3 cuts the generators drew themselves (capacitor tabs): [(layer, box)]. Kept while the placed components
        are the same objects (`placed` reuses them until a component changes); it was collected again for every single via."""
        geoms = list(self.placed_all().values())
        c = getattr(self, "_gv", None)
        if c is not None and len(c) == 2 and isinstance(c[0], list) and len(c[0]) == len(geoms) and all(a is b for a, b in zip(c[0], geoms)):
            return c[1]
        out = [(layer, b) for g in geoms for layer, b in g["shapes"] if layer in ("via2", "via3")]
        self._gv = (geoms, out)
        return out

    def gen_caps(self):
        """The top plates (capm) of the placed MiM capacitors: [box]. Kept like gen_vias."""
        geoms = list(self.placed_all().values())
        c = getattr(self, "_gc", None)
        if c is not None and len(c[0]) == len(geoms) and all(a is b for a, b in zip(c[0], geoms)):
            return c[1]
        out = [b for g in geoms for layer, b in g["shapes"] if layer == "mimcap"]
        self._gc = (geoms, out)
        return out

    def _fill_pad_notches(self, v):
        """Two vias of one net on the same wire, closer than the metal spacing but not touching: their pads stand out a few
        hundredths past the wire on both sides and face each other across a gap that is too small (a notch: met2.2 / met3.2,
        seen where a top-level via lands 0.24 um beside a via of the block on the same pin column). The gap between the two
        pads is filled with a patch of the net, where no other net is in the way."""
        net, new = v["net"], []
        shapes = self.tagged()
        for layer, pad in ((v["lo"], tuple(v["lo_pad"])), (v["hi"], tuple(v["hi_pad"]))):
            if layer not in LAYERS:
                continue
            sp = LAYERS[layer]["space"]
            for sh in self._near(shapes, layer, pad):
                if sh["layer"] != layer or sh["net"] != net or sh["kind"] != "viapad" or sh["id"] == v["id"]:
                    continue
                r = sh["rect"]
                ox0, ox1, oy0, oy1 = max(pad[0], r[0]), min(pad[2], r[2]), max(pad[1], r[1]), min(pad[3], r[3])
                if ox1 - ox0 > EPS and EPS < oy0 - oy1 < sp - EPS:        # one above the other
                    fill = (ox0, oy1, ox1, oy0)
                elif oy1 - oy0 > EPS and EPS < ox0 - ox1 < sp - EPS:      # side by side
                    fill = (ox1, oy0, ox0, oy1)
                else:
                    continue
                if any(c["type"] != "notch" for c in self.conflicts(layer, fill, net, shapes)):
                    continue
                new.append({"id": f"{v['route']}.n{v['id']}_{len(new)}", "route": v["route"], "net": net, "layer": layer, "rect": r3(fill), "kind": "patch"})
        if new:
            self.s["wires"] += new
            self._bump(wires=new)

    def _auto_vias(self, w, rid, info):
        net, layer = w["net"], w["layer"]
        # a sense wire (Toolbox._sense_join) passes under or over the current straps of its own net and may join them at one
        # spot only: no via onto the shapes in no_via outside the rectangle via_allow
        no_via, allow = getattr(self, "_no_via", None) or (), getattr(self, "_via_allow", None)
        for sh in list(self.tagged()):
            if sh["net"] != net or sh["kind"] == "viapad" or sh["id"] == w["id"]:
                continue
            if sh["id"] in no_via and not (allow and overlap(tuple(w["rect"]), tuple(allow)) and overlap(sh["rect"], tuple(allow))
                                             and overlap(overlap(tuple(w["rect"]), sh["rect"]) or (0, 0, 0, 0), tuple(allow))):
                continue
            if sh["kind"] == "plate" and (sh.get("space") or sh["layer"] == "met4"):
                continue                                      # no via onto a capacitor plate (only onto its tab or the mesh straps)
            if abs(LAYERS[sh["layer"]]["i"] - LAYERS[layer]["i"]) != 1:
                continue
            lo, hi, vd = self._via_def(layer, sh["layer"])
            o = overlap(tuple(w["rect"]), sh["rect"])
            if not o or (o[2] - o[0]) < vd["box"] - 0.021 or (o[3] - o[1]) < vd["box"] - 0.021:
                continue
            if any(v["type"] == vd["name"] and v["net"] == net and o[0] - EPS <= v["x"] <= o[2] + EPS and o[1] - EPS <= v["y"] <= o[3] + EPS
                   for v in self.s["vias"]):
                continue
            lo_rect = tuple(w["rect"]) if layer == lo else sh["rect"]
            lo_dir = "H" if (lo_rect[2] - lo_rect[0]) >= (lo_rect[3] - lo_rect[1]) else "V"
            # as many cuts as the overlap holds with the pads still inside it (layouts of generation 3 on; earlier ones keep one cut)
            m = 2 * max(vd["lo_all"] + vd["lo_ext"], vd["hi_all"])
            # a wire of WIDE_UM or more is a current path: its via arrays fill the whole overlap (0.3 mA per cut is the budget)
            cap = 10 ** 6 if min(w["rect"][2] - w["rect"][0], w["rect"][3] - w["rect"][1]) >= WIDE_UM - EPS else 4
            nx, ny = (self.via_cuts(vd, o[2] - o[0] - m, cap), self.via_cuts(vd, o[3] - o[1] - m, cap)) if (self.s.get("gen") or 0) >= 3 else (1, 1)
            v, err = self._place_via(net, lo, hi, vd, (o[0] + o[2]) / 2, (o[1] + o[3]) / 2, rid, lo_dir, nx=nx, ny=ny)
            if not v and nx * ny > 1:
                v, err = self._place_via(net, lo, hi, vd, (o[0] + o[2]) / 2, (o[1] + o[3]) / 2, rid, lo_dir)
            if v:
                info["vias"].append({"id": v["id"], "type": v["type"], "at": [v["x"], v["y"]], "joins": sh["id"]})
            else:
                info["warnings"].append(err)

    def add_via(self, x, y, frm, to):
        la, lb = self._layer(frm), self._layer(to)
        lo, hi, vd = self._via_def(la, lb)
        x, y = sn(float(x)), sn(float(y))
        pt = (x - 0.01, y - 0.01, x + 0.01, y + 0.01)
        at = {l: [s for s in self.tagged() if s["layer"] == l and s["kind"] != "viapad" and overlap(s["rect"], pt)] for l in (lo, hi)}
        for l in (lo, hi):
            if not at[l]:
                raise EngineError(f"no {l} shape at ({x}, {y}): a via needs metal of the same net on both layers. Route the {l} wire first.")
        nets = {s["net"] for l in (lo, hi) for s in at[l]}
        if len(nets) > 1:
            raise EngineError(f"a via at ({x}, {y}) would short nets {sorted(nets)} ({lo}: {at[lo][0]['net']}, {hi}: {at[hi][0]['net']})")
        net = nets.pop()
        r = at[lo][0]["rect"]
        v, err = self._place_via(net, lo, hi, vd, x, y, self.store.new_id("R"), "H" if r[2] - r[0] >= r[3] - r[1] else "V")
        if not v:
            raise EngineError(err)
        return {"via": v["id"], "type": v["type"], "net": net, "at": [x, y]}

    def delete_route(self, rid):
        n0 = len(self.s["wires"]) + len(self.s["vias"])
        self.s["wires"] = [w for w in self.s["wires"] if w["route"] != rid]
        self.s["vias"] = [v for v in self.s["vias"] if v["route"] != rid]
        n = n0 - len(self.s["wires"]) - len(self.s["vias"])
        if n == 0:
            raise EngineError(f"no route '{rid}'. Routes: {sorted({w['route'] for w in self.s['wires']})}")
        self._drop_orphan_pins()
        self.store.version += 1
        return n

    def clear_routes(self, net=None, straps=False):
        """straps=False: the current straps of a net (strap_net: wide stripes, trunk, their vias) stay. They are the part of the
        routing that was designed, not searched; the routers that take a net out to route it again must not lose them."""
        n0 = len(self.s["wires"]) + len(self.s["vias"])
        keep = lambda x: (net and x["net"] != net) or (x.get("strap") and not straps)
        self.s["wires"] = [w for w in self.s["wires"] if keep(w)]
        self.s["vias"] = [v for v in self.s["vias"] if keep(v)]
        self.store.version += 1
        self._drop_orphan_pins()
        return n0 - len(self.s["wires"]) - len(self.s["vias"])

    def _drop_orphan_pins(self):
        self.store.version += 1
        keep = []
        for p in self.s["pins"]:
            pt = (p["x"] - 0.01, p["y"] - 0.01, p["x"] + 0.01, p["y"] + 0.01)
            if any(s["layer"] == p["layer"] and s["net"] == p["net"] and overlap(s["rect"], pt) for s in self.tagged()):
                keep.append(p)
        self.s["pins"] = keep
        self.store.version += 1

    def add_pin(self, net, layer, x, y):
        net, layer = self._net(net), self._layer(layer)
        if net not in self.design.pins:
            raise EngineError(f"{net} is an internal net, not a pin. Pins: {self.design.pins}")
        x, y = sn(float(x)), sn(float(y))
        pt = (x - 0.01, y - 0.01, x + 0.01, y + 0.01)
        mine = [s for s in self.tagged() if s["layer"] == layer and s["net"] == net]
        hit = [s for s in mine if overlap(s["rect"], pt)]
        if not hit:
            where = "; ".join(f"x {s['rect'][0]}..{s['rect'][2]}, y {s['rect'][1]}..{s['rect'][3]}" for s in mine[:6]) or f"none (route {net} on {layer} first)"
            col = next((s for s in mine if s["kind"] == "wire" and s["rect"][0] - 0.3 <= x <= s["rect"][2] + 0.3
                        and (s["rect"][3] - s["rect"][1]) >= (s["rect"][2] - s["rect"][0])), None)
            tip = ""
            if col:
                cx = round((col["rect"][0] + col["rect"][2]) / 2, 3)
                end = col["rect"][3] if y > col["rect"][3] else col["rect"][1]
                tip = (f" The column of {net} at x={cx} ends at y={end}. To have the pin at y={y}, first lengthen the column: "
                       f"route('{net}', '{layer}', [[{cx}, {round(end - 0.2 if y > end else end + 0.2, 3)}], [{cx}, {y}]]), then add_pin again. "
                       f"Or put the pin on the existing wire, e.g. at y={round(end - 0.2 if y > end else end + 0.2, 3)}.")
            raise EngineError(f"no {layer} shape of net {net} at ({x}, {y}). {layer} shapes of {net}: {where}.{tip}")
        r = hit[0]["rect"]
        hw = min(0.15, (r[2] - r[0]) / 2, (r[3] - r[1]) / 2)
        cx = min(max(x, r[0] + hw), r[2] - hw)
        cy = min(max(y, r[1] + hw), r[3] - hw)
        self.s["pins"] = [p for p in self.s["pins"] if p["net"] != net]
        self.s["pins"].append({"net": net, "layer": layer, "x": sn(cx), "y": sn(cy), "rect": r3((cx - hw, cy - hw, cx + hw, cy + hw))})
        self.store.version += 1
        return {"pin": net, "layer": layer, "at": [sn(cx), sn(cy)]}

    # ======================================================================== wires that run on past their last connection
    def loose_ends(self, nets=None, min_um=0.2):
        """Routed metal that connects nothing. Per net (only nets that are complete; an open net is still being worked on):
          - a wire or via that is attached at one place only leads nowhere: it can go, and so can what then hangs on it alone;
          - every other wire is needed between its two outermost connections (a via, a pin label, metal of the same net on its
            layer, a device track) and no further; what lies beyond is a dangling end.
        Kept as they are: the tuning stubs of match_length / match_capacitance (a deliberate dummy load on one net of a matched
        pair) as long as the wire end they stand on does not move, and in a PLL block the met3 pin columns, which run the full
        height so that the top level can reach them from either side (RT-17); the top level trims them once it is routed.
        Returns {"wires": [{id, route, net, layer, rect, dangling_um, keep (new rect) | None (remove)}], "vias": [ids to remove],
        "stubs": [{id, net, um, loose}], "dangling_um"}. Nothing is changed."""
        s = self.s
        tagged = self.tagged()
        con = self.connectivity()
        block = self.design.d.get("level") == "pll_block"
        cb = self.comp_bbox() if block else None
        out = {"wires": [], "vias": [], "stubs": [], "dangling_um": 0.0}
        for net in (nets or sorted({w["net"] for w in s["wires"]})):
            W = [w for w in s["wires"] if w["net"] == net]
            if not W or net not in con or not con[net]["connected"]:
                continue
            fixed = [t for t in tagged if t["net"] == net and t["kind"] not in ("wire", "viapad")]
            P = [p for p in s["pins"] if p["net"] == net]
            live = {w["id"]: w for w in W if not w.get("stub")}
            lv = {v["id"]: v for v in s["vias"] if v["net"] == net}
            if len(live) != len([w for w in W if not w.get("stub")]):          # ids are not unique: leave this net alone
                continue
            has_pin = lambda w: any(p["layer"] == w["layer"] and overlap(tuple(w["rect"]), tuple(p["rect"])) for p in P)
            whole = {w["id"] for w in live.values() if w.get("strap") or w.get("twin")}    # current straps (strap_net) and the twin
            #                                                                              columns of auto_route are kept as drawn
            if block and cb and net in self.design.pins:
                for w in live.values():
                    r = w["rect"]
                    if w["layer"] == "met3" and w["kind"] == "wire" and (r[3] - r[1]) > (r[2] - r[0]):
                        whole.add(w["id"])           # every column of a pin net: the worker may not have labelled or completed it yet

            def contacts(w):
                """[(what, lo, hi)]: everything this wire connects to, with the stretch along its length that the connection takes."""
                r = tuple(w["rect"])
                ax = 1 if (r[3] - r[1]) >= (r[2] - r[0]) else 0
                wd = min(r[2] - r[0], r[3] - r[1])
                c = []
                for o in fixed:
                    if o["layer"] == w["layer"] and touches(r, o["rect"]):
                        a, b = max(r[ax], o["rect"][ax]), min(r[ax + 2], o["rect"][ax + 2])
                        c.append((("f", o["id"]), min(a, b), max(a, b)))
                for o in live.values():
                    if o is not w and o["layer"] == w["layer"] and touches(r, tuple(o["rect"])):
                        a, b = max(r[ax], o["rect"][ax]), min(r[ax + 2], o["rect"][ax + 2])
                        c.append((("w", o["id"]), min(a, b), max(a, b)))
                for p in P:
                    if p["layer"] == w["layer"] and overlap(r, tuple(p["rect"])):
                        m, h = (p["x"], p["y"])[ax], max(wd / 2, (p["rect"][ax + 2] - p["rect"][ax]) / 2)
                        c.append((("p", net), m - h, m + h))
                for v in lv.values():
                    if w["layer"] in (v["lo"], v["hi"]) and overlap(r, tuple(v["box"])):
                        pad = v["lo_pad"] if w["layer"] == v["lo"] else v["hi_pad"]
                        m = (v["x"], v["y"])[ax]
                        c.append((("v", v["id"]), min(pad[ax], m - wd / 2), max(pad[ax + 2], m + wd / 2)))
                return c
            gone_w, gone_v = [], []
            while True:                                            # what is attached at one place only leads nowhere
                n0 = len(gone_w) + len(gone_v)
                for vid, v in list(lv.items()):
                    box = tuple(v["box"])
                    on = lambda layer: any(o["layer"] == layer and overlap(tuple(o["rect"]), box) for o in fixed) or \
                                       any(o["layer"] == layer and overlap(tuple(o["rect"]), box) for o in live.values())
                    if not (on(v["lo"]) and on(v["hi"])):
                        gone_v.append(lv.pop(vid))
                for wid, w in list(live.items()):
                    if wid in whole or has_pin(w):
                        continue
                    if len({k for k, _, _ in contacts(w)}) <= 1:
                        gone_w.append(live.pop(wid))
                if len(gone_w) + len(gone_v) == n0:
                    break
            new = {}
            for wid, w in live.items():
                r = tuple(w["rect"])
                ln, wd = max(r[2] - r[0], r[3] - r[1]), min(r[2] - r[0], r[3] - r[1])
                if wid in whole or w["kind"] != "wire" or ln <= wd + 0.01:
                    continue
                cs = contacts(w)
                if not cs:
                    continue
                ax = 1 if (r[3] - r[1]) >= (r[2] - r[0]) else 0
                lo, hi = max(r[ax], min(c[1] for c in cs)), min(r[ax + 2], max(c[2] for c in cs))
                # the piece that stays keeps the minimum area, and stays longer than wide (it is still a wire in its direction)
                need = max(math.ceil((LAYERS[w["layer"]]["area"] / wd + 0.01) / 0.01) * 0.01, wd + 0.02)
                if hi - lo < need:
                    grow = (need - (hi - lo)) / 2
                    lo, hi = lo - grow, hi + grow
                    if lo < r[ax]:
                        lo, hi = r[ax], r[ax] + need
                    if hi > r[ax + 2]:
                        lo, hi = r[ax + 2] - need, r[ax + 2]
                    lo, hi = max(lo, r[ax]), min(hi, r[ax + 2])
                lo, hi = sn(lo), sn(hi)
                d = round((lo - r[ax]) + (r[ax + 2] - hi), 3)
                if d > min_um:
                    k = list(r)
                    k[ax], k[ax + 2] = lo, hi
                    new[wid] = r3(k)
                    out["wires"].append({"id": wid, "route": w["route"], "net": net, "layer": w["layer"], "rect": list(r), "dangling_um": d, "keep": new[wid]})
            for w in gone_w:
                r = w["rect"]
                out["wires"].append({"id": w["id"], "route": w["route"], "net": net, "layer": w["layer"], "rect": list(r),
                                     "dangling_um": round(max(r[2] - r[0], r[3] - r[1]), 3), "keep": None})
            out["vias"] += [v["id"] for v in gone_v]
            stubs, held = [w for w in W if w.get("stub")], set()
            while True:                                            # a tuning stub stays while the wire end it stands on stays
                n0 = len(held)
                for st in stubs:
                    if st["id"] not in held and (st.get("stub") == "coupling"      # a coupling finger hangs on its column through a via
                                                 or any(o["layer"] == st["layer"] and touches(tuple(st["rect"]), tuple(new.get(i, o["rect"]))) for i, o in live.items())
                                                 or any(o["id"] in held and o["layer"] == st["layer"] and touches(tuple(st["rect"]), tuple(o["rect"])) for o in stubs)):
                        held.add(st["id"])
                if len(held) == n0:
                    break
            for st in stubs:
                r = st["rect"]
                out["stubs"].append({"id": st["id"], "route": st["route"], "net": net, "kind": st["stub"], "um": round(max(r[2] - r[0], r[3] - r[1]), 3),
                                     "loose": st["id"] not in held})
        out["dangling_um"] = round(sum(w["dangling_um"] for w in out["wires"]), 2)
        return out

    def trim_wires(self, nets=None, stubs=True):
        """Cut every wire of the complete nets back to its last connection and remove the wires and vias that lead nowhere
        (loose_ends), in passes until nothing is left: a wire that was cut back can free the end of a wire that crossed it.
        stubs=False removes the tuning stubs too. A net that would no longer be connected, or would lose its pin, is left as
        it was. Returns what was done."""
        s = self.s
        skip, done, loose_all, n_v = set(), {}, [], 0
        for _ in range(8):
            le = self.loose_ends(nets)
            todo = [w for w in le["wires"] if w["net"] not in skip]
            loose = [st for st in le["stubs"] if (st["loose"] or not stubs) and st["net"] not in skip]
            if not todo and not loose:
                break
            before = json.dumps([s["wires"], s["vias"], s["pins"]])
            con0 = self.connectivity()
            cut = {w["id"]: w for w in todo}
            drop_w = {i for i, w in cut.items() if w["keep"] is None} | {st["id"] for st in loose}
            drop_v = {v["id"] for v in s["vias"] if v["id"] in set(le["vias"]) and v["net"] not in skip}
            for w in s["wires"]:
                if w["id"] in cut and cut[w["id"]]["keep"] is not None:
                    w["rect"] = list(cut[w["id"]]["keep"])
            s["wires"] = [w for w in s["wires"] if w["id"] not in drop_w]
            s["vias"] = [v for v in s["vias"] if v["id"] not in drop_v]
            self.store.version += 1
            self._drop_orphan_pins()
            con1 = self.connectivity()
            bad = sorted(n for n in con0 if con0[n]["connected"] and not con1[n]["connected"]) + \
                  sorted({p["net"] for p in json.loads(before)[2]} - {p["net"] for p in s["pins"]})
            if bad:                                                # never trade a connection for a shorter wire
                s["wires"], s["vias"], s["pins"] = json.loads(before)
                self.store.version += 1
                skip |= set(bad)
                continue
            for w in todo:
                d = done.setdefault(w["id"], {"net": w["net"], "layer": w["layer"], "route": w["route"], "was": w["rect"], "dangling_um": 0.0})
                d["dangling_um"], d["now"] = round(d["dangling_um"] + w["dangling_um"], 3), w["keep"]
            loose_all += loose
            n_v += len(drop_v)
        by_net = {}
        for d in done.values():
            by_net[d["net"]] = round(by_net.get(d["net"], 0.0) + d["dangling_um"], 2)
        out = {"trimmed_um": round(sum(d["dangling_um"] for d in done.values()), 2),
               "wires_shortened": sum(1 for d in done.values() if d["now"] is not None),
               "wires_removed": sum(1 for d in done.values() if d["now"] is None), "vias_removed": n_v}
        if done:
            out["by_net_um"] = dict(sorted(by_net.items(), key=lambda kv: -kv[1])[:12])
            out["largest"] = sorted(done.values(), key=lambda d: -d["dangling_um"])[:6]
            out["cuts"] = [{"id": i, **d} for i, d in done.items()]
        if loose_all:
            out["tuning_stubs_removed"] = [{"net": st["net"], "kind": st["kind"], "um": st["um"]} for st in loose_all]
        if skip:
            out["left_alone"] = {"nets": sorted(skip), "why": "trimming would have opened the net or lost its pin"}
        return out

    # ======================================================================== connectivity
    def connectivity(self, only=None):
        """Per net: islands of electrically connected terminals (metal only; the substrate does not count)."""
        shapes = self.tagged()
        out = {}
        for net in ([only] if only else sorted(self.design.nets)):
            el = [s for s in shapes if s["net"] == net and s["kind"] != "viapad"]
            vias = [v for v in self.s["vias"] if v["net"] == net]
            n = len(el)
            par = list(range(n + len(vias)))

            def find(i):
                while par[i] != i:
                    par[i] = par[par[i]]
                    i = par[i]
                return i

            def uni(i, j):
                par[find(i)] = find(j)
            groups = {}
            for i, a in enumerate(el):
                if a.get("group"):
                    if a["group"] in groups:
                        uni(i, groups[a["group"]])
                    groups[a["group"]] = i
                for j in range(i):
                    b = el[j]
                    if a["layer"] == b["layer"] and touches(a["rect"], b["rect"]):
                        uni(i, j)
            for k, v in enumerate(vias):
                for i, a in enumerate(el):
                    if a["layer"] in (v["lo"], v["hi"]) and overlap(a["rect"], tuple(v["box"])):
                        uni(n + k, i)
            isl = {}
            for i, a in enumerate(el):
                isl.setdefault(find(i), []).append(a)
            term_islands = [sorted(a["id"] for a in v if a["kind"] == "term") for v in isl.values() if any(a["kind"] == "term" for a in v)]
            dangling = sorted({a["route"] for v in isl.values() if not any(a["kind"] == "term" for a in v) for a in v if a.get("route")})
            term_islands.sort(key=lambda x: (-len(x), x))
            pin = next((p for p in self.s["pins"] if p["net"] == net), None)
            pin_ok = None
            if pin:
                pt = (pin["x"] - 0.01, pin["y"] - 0.01, pin["x"] + 0.01, pin["y"] + 0.01)
                pin_ok = any(a["layer"] == pin["layer"] and overlap(a["rect"], pt) and any(b["kind"] == "term" for b in isl[find(i)])
                             for i, a in enumerate(el))
            if not any(a["kind"] == "term" for a in el) and pin and all(a.get("route", "").startswith("PAD_") for a in el):
                dangling, pin_ok = [], True                 # a pin no device uses (e.g. a spare supply): its labelled pad is the whole net
            out[net] = {"terminals": sum(len(t) for t in term_islands), "islands": term_islands,
                        "connected": len(term_islands) <= 1 and not dangling and pin_ok is not False,
                        "dangling_routes": dangling, "pin_on_floating_wire": pin_ok is False}
        return out[only] if only else out

    def shorts(self):
        """Different-net shapes on one layer closer than the spacing rule (should always be empty)."""
        sh = self.tagged()
        out = []
        for i, a in enumerate(sh):
            for b in sh[:i]:
                if a["layer"] == b["layer"] and a["net"] != b["net"]:
                    gap = rect_gap(a["rect"], b["rect"])
                    if a.get("comp") and a.get("comp") == b.get("comp"):
                        continue                              # shapes of one generated component are spaced by construction
                    if gap < max(self._need_space(a["layer"], a["rect"], b["rect"]), a.get("space", 0.0), b.get("space", 0.0)) - EPS:
                        out.append({"layer": a["layer"], "a": a["id"], "net_a": a["net"], "b": b["id"], "net_b": b["net"], "gap": round(gap, 3)})
        return out

    # ======================================================================== Magic build
    def top_name(self, scope):
        return self.design.name if scope == "all" else f"{self.design.name}_{scope}"

    def emit(self, scope="all"):
        cmds = []

        def paint(layer, b):
            b = [sn(v) for v in b]
            if b[2] - b[0] > 0 and b[3] - b[1] > 0:
                cmds.append(f"box {b[0]}um {b[1]}um {b[2]}um {b[3]}um\npaint {layer}")
        comps = self.placed_all()
        if scope != "all":
            if scope not in comps:
                raise EngineError(f"component '{scope}' has no box yet. Placed components: {sorted(comps)}")
            comps = {scope: comps[scope]}
        for g in comps.values():
            for cell, x, y, name in g["cells"]:               # resistor unit cells, PNP cells
                cmds.append(f"box {sn(x)}um {sn(y)}um {sn(x)}um {sn(y)}um\ngetcell {cell} child 0 0\nidentify {name}")
            for layer, b in g["shapes"]:
                paint(layer, b)
            for b in g["bars"]:
                paint("metal2", b["rect"])
        if scope == "all":
            for w in self.s["wires"]:
                paint(LAYERS[w["layer"]]["magic"], w["rect"])
            for v in self.s["vias"]:
                paint(LAYERS[v["lo"]]["magic"], v["lo_pad"])
                paint(LAYERS[v["hi"]]["magic"], v["hi_pad"])
                paint(v["type"], v["box"])
            for p in self.s["pins"]:
                b = p["rect"]
                cmds.append(f"box {b[0]}um {b[1]}um {b[2]}um {b[3]}um\nlabel {p['net']} c {LAYERS[p['layer']]['magic']}\nport make")
            # internal nets: ONE plain label each (never more: Magic merges equal names, which would hide opens)
            done = set(self.design.pins)
            for t in self.terminals():
                if t["net"] not in done:
                    done.add(t["net"])
                    r = t["rect"]
                    cmds.append(f"box {sn(r[0] + 0.05)}um {r[1]}um {sn(r[0] + 0.35)}um {r[3]}um\nlabel {t['net']} c {LAYERS[t['layer']]['magic']}")
        return cmds

    def build(self, scope="all", tag=None):
        """Write <work>/<tag>/<top>.mag. Returns (dir, top)."""
        top = self.top_name(scope)
        W = os.path.join(self.work, tag or ("top" if scope == "all" else f"comp_{scope}"))
        if os.path.isdir(W):
            shutil.rmtree(W)
        os.makedirs(W)
        cmds = self.emit(scope)
        if not cmds:
            raise EngineError("nothing to build: no component has a box yet")
        for n, c in self.s["components"].items():             # generated subcells must sit next to the top cell
            if c.get("box"):
                for f in self.gen(n)["cell_files"]:
                    shutil.copy(f, W)
        tcl = ["drc off", "snap internal", f"cellname rename (UNNAMED) {top}", f"load {top}"] + cmds + \
              ["select top cell", f"save {top}", 'puts "SAVED"']
        _, log = maglib.run_magic("\n".join(tcl), W, "build")
        if "SAVED" not in log:
            raise RuntimeError("Magic build failed:\n" + log[-2000:])
        return W, top

    # ------------------------------------------------------------------------ DRC
    def drc_magic(self, scope="all", limit=40):
        t0 = time.time()
        W, top = self.build(scope)
        _, log = maglib.run_magic(
            f"load {top}\nselect top cell\ndrc on\ndrc style drc(full)\ndrc check\ndrc catchup\n"
            'puts "DRCCOUNT [drc list count total]"\n'
            'puts "BBOX [box values]"\n'
            # `drc listall` only lists errors inside the box, and a width / spacing error at the layout edge lies just outside the
            # cell: grow the box first
            'box grow c 2um\n'
            'foreach {why boxes} [drc listall why] {foreach b $boxes {puts "DRCBOX|$why|$b"}}', W, "drc")
        m = re.search(r"DRCCOUNT (\d+)", log)
        if not m:
            raise RuntimeError("Magic DRC failed:\n" + log[-2000:])
        groups = {}
        for line in log.splitlines():
            if line.startswith("DRCBOX|"):
                _, why, box = line.split("|", 2)
                try:
                    b = [round(int(v) * G, 3) for v in box.split()]
                except ValueError:
                    continue
                groups.setdefault(why.strip(), []).append(b)
        viol = []
        for why, boxes in groups.items():
            ids = re.findall(r"\(([^()]+)\)\s*$", why)
            rid = ids[0].split("+")[0].strip() if ids else None
            rec = pdk.rule(rid) if rid else None
            viol.append({"rule_id": rid or "?", "rule_text": why, "layer": rec["layer"] if rec else (rid.split(".")[0] if rid else "?"),
                         "value_um": rec["value_um"] if rec else None, "count": len(boxes),
                         "locations_um": boxes[:6]})
        viol.sort(key=lambda v: -v["count"])
        viol, waived = self._waive_min_res(viol, groups)
        bb = re.search(r"BBOX ([-\d ]+)", log)
        res = {"tool": "magic", "scope": scope, "count": max(0, int(m.group(1)) - sum(w["count"] for w in waived)),
               "violation_boxes": sum(v["count"] for v in viol), "violations": viol[:limit], "runtime_s": round(time.time() - t0, 2)}
        if waived:
            res["waived"] = waived
        if bb:
            res["bbox_um"] = [round(int(v) * G, 3) for v in bb.group(1).split()]
        return res

    def _waive_min_res(self, viol, groups):
        """Magic's generator draws a poly resistor of the PDK's minimum length (l = 0.50 um) with a 0.34 um body, and Magic's own
        deck then reports that body as narrower than 0.35 um ("[xu]hrpoly resistor width < 0.35um"), a 0.01 um box on every such
        stripe; the KLayout sign-off deck accepts the cell. Nothing the layout can do removes it short of changing the resistor,
        so exactly these boxes (on a stripe of l < 0.505 um, 0.01 um thick) are listed under `waived` and not counted.
        OLA_WAIVE_MIN_RES=0 counts them again. -> (violations kept, waived)"""
        if not C.WAIVE_MIN_RES:
            return viol, []
        try:
            stripes = [(f["x"], f["y"]) for g in self.placed_all().values() if g["kind"] == "res" for f in g["fingers"] if float(f.get("l", 9)) < 0.505]
        except Exception:
            stripes = []
        if not stripes:
            return viol, []
        keep, waived = [], []
        for v in viol:
            boxes = groups.get(v["rule_text"], [])
            on_stripe = lambda b: min(b[2] - b[0], b[3] - b[1]) <= 0.011 and any(
                abs((b[0] + b[2]) / 2 - x) < 0.3 and abs((b[1] + b[3]) / 2 - y) < 0.3 for x, y in stripes)
            if re.search(r"hrpoly resistor width < 0\.35um", v["rule_text"]) and boxes and all(on_stripe(b) for b in boxes):
                waived.append({"rule_text": v["rule_text"], "count": v["count"], "locations_um": v["locations_um"],
                               "reason": "Magic's own resistor cell at the PDK minimum length l = 0.50 um (body drawn 0.34 um); KLayout accepts it"})
            else:
                keep.append(v)
        return keep, waived

    def write_gds(self, scope="all"):
        W, top = self.build(scope, tag="gds" if scope == "all" else f"gds_{scope}")
        _, log = maglib.run_magic(f"load {top}\ngds write {top}.gds\nputs GDSOK", W, "gds")
        gds = os.path.join(W, top + ".gds")
        if not os.path.exists(gds):
            raise RuntimeError("GDS write failed:\n" + log[-1500:])
        return gds, top, W

    def drc_klayout(self, limit=40):
        t0 = time.time()
        gds, top, W = self.write_gds("all")
        rep = os.path.join(W, "drc_kl.lyrdb")
        r = subprocess.run(["klayout", "-b", "-r", C.KL_DRC_DECK, "-rd", f"input={gds}", "-rd", f"top_cell={top}",
                            "-rd", f"report={rep}", "-rd", "feol=true", "-rd", "beol=true", "-rd", "offgrid=true",
                            "-rd", "floating_met=false", "-rd", "seal=false", "-rd", "thr=8"],
                           cwd=W, capture_output=True, text=True, stdin=subprocess.DEVNULL)
        open(os.path.join(W, "drc_kl.log"), "w").write(r.stdout + r.stderr)
        if not os.path.exists(rep):
            return {"tool": "klayout", "count": None, "error": "no report written: " + (r.stdout + r.stderr)[-400:]}
        root = ET.parse(rep).getroot()
        desc = {c.findtext("name"): (c.findtext("description") or "") for c in root.iter("category")}
        groups = {}
        for it in root.iter("item"):
            cat = it.findtext("category").strip("'")
            vals = [v.text for v in it.iter("value") if v.text]
            nums = re.findall(r"-?\d+\.?\d*", vals[0]) if vals else []
            loc = [round(float(nums[0]), 3), round(float(nums[1]), 3)] if len(nums) >= 2 else None
            groups.setdefault(cat, []).append(loc)
        viol = []
        for cat, locs in groups.items():
            rec = pdk.rule(cat)
            viol.append({"rule_id": cat, "rule_text": desc.get(cat) or (rec["description"] if rec else ""),
                         "layer": rec["layer"] if rec else cat.split(".")[0], "value_um": rec["value_um"] if rec else None,
                         "count": len(locs), "locations_um": [l for l in locs[:6] if l]})
        viol.sort(key=lambda v: -v["count"])
        return {"tool": "klayout", "deck": "sky130A_mr.drc", "count": sum(v["count"] for v in viol), "violations": viol[:limit],
                "runtime_s": round(time.time() - t0, 2)}

    # ------------------------------------------------------------------------ LVS
    def lvs_netlist(self):
        """Design netlist plus the dummy devices the layout adds (they are part of the layout, so of the reference)."""
        lines = [l for l in self.design.d["netlist"].splitlines() if l.strip() and not l.lower().startswith(".ends")]
        for cname in self.s["components"]:
            if not self.s["components"][cname].get("box"):
                continue
            for d in self.gen(cname)["dummies"]:
                if d["type"] == "mos":
                    Dn, Gn, Sn, B = d["nets"]
                    lines.append(f"{d['name']} {Dn} {Gn} {Sn} {B} {d['model']} W={d['w']:g} L={d['l']:g} m=1")
                elif d["type"] == "res":
                    lines.append(f"{d['name']} {' '.join(d['nets'])} {d['model']} L={d['l']:g} mult=1 m=1")
                elif d["type"] == "cap":
                    lines.append(f"{d['name']} {d['nets'][0]} {d['nets'][1]} {d['model']} W={d['w']:g} L={d['l']:g} m=1")
                elif d["type"] == "pnp":
                    lines.append(f"{d['name']} {' '.join(d['nets'])} {d['model']} m=1")
        return "\n".join(lines) + "\n.ends\n"

    def extract_run(self, rc=False, pex=False, tag="extract"):
        """Flatten, extract, and write the netlists. LVS netlist always; C (pex) and R+C (rc) on request.

        The parasitic netlists are written BEFORE `ext2spice lvs`: in Magic 8.3.681 the lvs preset followed by
        `cthresh 0` drops node-to-substrate capacitors (seen on cm_n_1to1: C(IN-VSS) 8.3 fF went missing)."""
        W, top = self.build("all", tag=tag)
        out, self.rc_error, ports = magic_extract(W, top, rc=rc, pex=pex)
        if ports is not None:
            self.rc_ports = ports
        return W, top, out

    def lvs(self):
        t0 = time.time()
        placed = self.placed_all()
        missing = [d for d in self.design.units if not any(d in self.s["components"][c]["devices"] for c in placed)]
        if missing:
            return {"match": False, "result": "not run", "error": f"devices not placed yet: {missing}"}
        # LVS works in its own folder: build() empties the folder it writes to, and the parasitic netlists of an earlier extraction
        # of the same layout version (in <work>/extract, still referenced by cached tool results) must survive an LVS run
        W, top, files = self.extract_run(rc=False, tag="lvs")
        sch = os.path.join(W, "schematic_lvs.spice")
        open(sch, "w").write(self.lvs_netlist())
        rpt = os.path.join(W, "lvs.txt")
        r = subprocess.run(["netgen", "-batch", "lvs", f"{files['lvs']} {top}", f"{sch} {top}", C.NETGEN_SETUP, rpt],
                           cwd=W, capture_output=True, text=True, stdin=subprocess.DEVNULL)
        txt = (open(rpt).read() if os.path.exists(rpt) else "") + r.stdout
        res = re.findall(r"(Circuits match uniquely\.|Netlists do not match\.|Netlists match[^\n]*|Top level cell failed pin matching\.)", txt)
        result = res[-1] if res else "LVS ERROR (no result from netgen)"
        if any("failed pin matching" in x for x in res):
            result = "Top level cell failed pin matching."
        elif any("do not match" in x for x in res):
            result = "Netlists do not match."
        match = result == "Circuits match uniquely."
        out = {"match": match, "result": result, "runtime_s": round(time.time() - t0, 2), "report": rpt}
        m = re.findall(r"Number of devices:\s*(\d+)[^|\n]*\|\s*Number of devices:\s*(\d+)", txt)
        n = re.findall(r"Number of nets:\s*(\d+)[^|\n]*\|\s*Number of nets:\s*(\d+)", txt)
        if m:
            out["devices_layout_vs_schematic"] = [int(m[-1][0]), int(m[-1][1])]
        if n:
            out["nets_layout_vs_schematic"] = [int(n[-1][0]), int(n[-1][1])]
        if not match:
            detail = [l.rstrip() for l in txt.splitlines() if re.search(r"Mismatch|no matching|not match|disconnected|failed|Unmatched|only in", l, re.I)]
            out["netgen_messages"] = detail[:14]
        con = self.connectivity()
        out["open_nets"] = {k: v["islands"] for k, v in con.items() if not v["connected"]}
        out["shorts"] = self.shorts()[:10]
        out["unlabelled_pins"] = [p for p in self.design.pins if p not in {x["net"] for x in self.s["pins"]}]
        return out

    # ------------------------------------------------------------------------ extraction
    def extract(self, rc=True):
        t0 = time.time()
        W, top, files = self.extract_run(rc=rc, pex=True)
        C_pex, pair = net_caps(files["pex"])
        out = {"files": files, "net_C_fF": {n: round(v, 3) for n, v in sorted(C_pex.items()) if n in self.design.nets},
               "runtime_s": round(time.time() - t0, 2)}
        coup = {}
        for (a, b), v in pair.items():
            if a in self.design.nets and b in self.design.nets:
                coup[f"{a}~{b}"] = round(v, 3)
        out["coupling_fF"] = dict(sorted(coup.items(), key=lambda kv: -kv[1])[:20])
        rows = []
        for a, b in self.design.matched_net_pairs():
            ca, cb = C_pex.get(a, 0.0), C_pex.get(b, 0.0)
            rows.append({"nets": [a, b], "C_fF": [round(ca, 3), round(cb, 3)],
                         "diff_pct": round(abs(ca - cb) / max(1e-9, (ca + cb) / 2) * 100, 2)})
        out["matched_nets"] = rows
        if rc and "rc" in files:
            out["rc_netlist_resistors"] = sum(1 for l in open(files["rc"]) if l.startswith("R"))
        elif rc:
            out["rc_extraction"] = self.rc_error or "not available"
        return out

    # ------------------------------------------------------------------------ render
    def render_gds(self, out_png, scope="all", maxpx=1400):
        gds, top, W = self.write_gds(scope)
        d = os.path.join(W, top)
        os.makedirs(d, exist_ok=True)
        shutil.copy(gds, os.path.join(d, top + ".gds"))
        r = subprocess.run(["klayout", "-b", "-r", os.path.join(os.path.dirname(os.path.abspath(ag.__file__)), "kl_render.py"),
                            "-rd", f"designs={top}", "-rd", f"root={W}", "-rd", f"maxpx={maxpx}", "-rd", f"out={out_png}"],
                           cwd=W, capture_output=True, text=True, stdin=subprocess.DEVNULL,
                           env={**os.environ, "QT_QPA_PLATFORM": "offscreen"})
        if not os.path.exists(out_png):
            raise RuntimeError("render failed: " + (r.stdout + r.stderr)[-600:])
        return out_png

    def normalise_origin(self):
        """Translate the whole layout so its lower-left corner is at (0, 0) (first quadrant, principle FP-07)."""
        bb = self.layout_bbox()
        if not bb:
            return None
        for v in self.s["vias"]:
            bb = union_box([bb, tuple(v["lo_pad"]), tuple(v["hi_pad"])])
        dx, dy = -sn(bb[0]), -sn(bb[1])
        if abs(dx) < EPS and abs(dy) < EPS:
            return None
        for c in self.s["components"].values():
            if c.get("box"):
                c["box"]["x"], c["box"]["y"] = sn(c["box"]["x"] + dx), sn(c["box"]["y"] + dy)
        for w in self.s["wires"]:
            w["rect"] = list(shift(w["rect"], dx, dy))
        for v in self.s["vias"]:
            v["x"], v["y"] = sn(v["x"] + dx), sn(v["y"] + dy)
            for k in ("box", "lo_pad", "hi_pad"):
                v[k] = list(shift(v[k], dx, dy))
        for p in self.s["pins"]:
            p["x"], p["y"] = sn(p["x"] + dx), sn(p["y"] + dy)
            p["rect"] = list(shift(p["rect"], dx, dy))
        self.store.version += 1
        return [dx, dy]

    def keepouts(self, margin=0.3, net=None):
        """Areas a wire may not cross: the active area of every component that holds matched devices (differential pairs, mirrors).
        Capacitors, resistors and unmatched devices may be crossed (on a layer that is free there).
        With `net`: the areas THIS net may not cross. A matched component's own nets (a net with a terminal on it) may run over
        it, because that is the shortest way to its own devices; RT-06 then asks that such metal covers the matched devices
        equally (cover_balance). A net that does not belong to the component never crosses it."""
        key = ("keepouts", self.store.version, margin)
        if getattr(self, "_ko", (None,))[0] != key:
            md = self.design.matched_devices()
            out = {}
            for cn, g in self.placed_all().items():
                c = self.s["components"][cn]
                if g["kind"] in ("nfet", "pfet") and any(d in md for d in c["devices"]):
                    out[cn] = [expand(tuple(b), margin) for b in g["active_boxes"]]
            self._ko = (key, out, [b for v in out.values() for b in v])
        if net is None or not C.ROUTE_OVER_OWN:
            return self._ko[2]
        own = self.net_comps(net)
        return [b for cn, v in self._ko[1].items() if cn not in own for b in v]

    def over_keepout(self, rect, net=None):
        return any(overlap(tuple(rect), k) for k in self.keepouts(net=net))

    # ---- the width a net was given ---------------------------------------------------------------------------------------
    def note_width(self, net, width):
        """Remember the width a net was routed with on purpose (route / auto_route / widen_net). Kept in the layout state, so it
        survives the removal of the wires; the engine's own routers (maze: complete_routing, pull_in_wires, shorten_nets; the
        pin columns) draw the net with it again. Widths of 2 um and more are current paths (strap_net) and are not a net width."""
        try:
            w = float(width)
        except (TypeError, ValueError):
            return
        if 0.3 <= w < WIDE_UM:
            self.s.setdefault("net_widths", {})[net] = round(w, 3)

    def net_width(self, net):
        """The width remembered for this net, or None (the layer defaults: 0.30 on met2, 0.40 on met3 / met4)."""
        return (self.s.get("net_widths") or {}).get(net)

    # ---- which nets belong to which component, and the class of a net (for what may cross what) -----------------------------
    def _net_comps(self):
        key = ("net_comps", self.store.version)
        if getattr(self, "_nc", (None,))[0] != key:
            by_net, by_comp = {}, {}
            for t in self.terminals():
                cn = t.get("comp") or str(t["id"]).split(".")[0]
                if cn in self.s["components"]:
                    by_net.setdefault(t["net"], set()).add(cn)
                    by_comp.setdefault(cn, set()).add(t["net"])
            self._nc = (key, by_net, by_comp)
        return self._nc

    def net_comps(self, net):
        """The components this net has a terminal on."""
        return self._net_comps()[1].get(net, set())

    def comp_nets(self, comp):
        """The nets with a terminal on this component (its own nets)."""
        return self._net_comps()[2].get(comp, set())

    def net_class(self, net):
        """'aggressor' (a clocked or noisy net: it switches rail to rail), 'sensitive' (a matched / differential net, a bias net,
        a net the design marks sensitive), or None (supplies and plain signals)."""
        D = self.design
        typ = D.net_type(net)
        if typ == "clock" or net in (D.notes.get("noisy_nets") or []):
            return "aggressor"
        if typ in ("differential_pair", "bias") or D.nets.get(net, {}).get("sensitive"):
            return "sensitive"
        return None

    def crossing_conflicts(self, net, rect, layer=None, min_run=1.0):
        """Where a wire of `net` at `rect` would lie over (or under) metal of the other class for more than `min_run` um: an
        aggressor (clocked / noisy) net along a track or wire of a sensitive net, or the other way round. Broadside on the next
        layer the two couple like neighbours do; a crossing at a right angle is short and is not counted. Supplies and plain
        signals are no class, and the two nets of a matched pair never conflict. -> [{net, layer, run_um}]"""
        cls = self.net_class(net)
        if cls is None:
            return []
        other = "sensitive" if cls == "aggressor" else "aggressor"
        bad = {}
        for sh in self.tagged():
            n2 = sh.get("net")
            if n2 == net or sh["layer"] == layer or sh["layer"] not in ("met2", "met3", "met4") or self.net_class(n2) != other:
                continue
            o = overlap(tuple(rect), tuple(sh["rect"]))
            if o and max(o[2] - o[0], o[3] - o[1]) > min_run:
                run = round(max(o[2] - o[0], o[3] - o[1]), 2)
                if run > bad.get((n2, sh["layer"]), 0.0):
                    bad[(n2, sh["layer"])] = run
        return [{"net": n2, "layer": L, "run_um": r_} for (n2, L), r_ in sorted(bad.items(), key=lambda kv: -kv[1])]

    def cover_balance(self, comps=None, tol_pct=10.0, floor_um2=0.02):
        """Metal of a matched component's OWN nets over its active area, per matched device: [{component, devices: [a, b],
        cover_um2_per_finger: [ca, cb], wires: [...]}] for every matched pair whose two devices are covered unequally (more than
        tol_pct of the larger, and more than floor_um2 per finger). Equal cover adds the same wire-to-device capacitance and the
        same metal over both devices, so the pair stays matched; unequal cover does not."""
        D = self.design
        pairs = D.matched_pairs()
        out = []
        for cn, g in self.placed_all().items():
            if comps is not None and cn not in comps:
                continue
            devs = set(self.s["components"][cn]["devices"])
            mine = [p for p in pairs if p[0] in devs and p[1] in devs]
            if not mine or g["kind"] not in ("nfet", "pfet"):
                continue
            ab = [tuple(b) for b in g["active_boxes"]]
            ws = [w for w in self.s["wires"] if w["layer"] in ("met3", "met4") and any(overlap(tuple(w["rect"]), b) for b in ab)]
            if not ws:
                continue
            pitch = {ri["row"]: ri.get("pitch") for ri in g.get("rows", [])}
            cover, count, by = {}, {}, {}
            for f in g["fingers"]:
                if f.get("dummy"):
                    continue
                rows_ = [b for b in ab if b[0] - 0.01 <= f["x"] <= b[2] + 0.01]
                if not rows_:
                    continue
                rb = min(rows_, key=lambda b: abs((b[1] + b[3]) / 2 - f.get("y", (b[1] + b[3]) / 2)))
                hp = (pitch.get(f.get("row")) or 0.5) / 2
                fb = (f["x"] - hp, rb[1], f["x"] + hp, rb[3])
                count[f["dev"]] = count.get(f["dev"], 0) + 1
                for w in ws:
                    o = overlap(tuple(w["rect"]), fb)
                    if o:
                        a_ = (o[2] - o[0]) * (o[3] - o[1])
                        cover[f["dev"]] = cover.get(f["dev"], 0.0) + a_
                        by.setdefault(f["dev"], set()).add((w["net"], w["route"]))
            for a, b in mine:
                ca, cb = cover.get(a, 0.0) / max(1, count.get(a, 1)), cover.get(b, 0.0) / max(1, count.get(b, 1))
                if abs(ca - cb) > max(floor_um2, tol_pct / 100.0 * max(ca, cb)):
                    out.append({"component": cn, "devices": [a, b], "cover_um2_per_finger": [round(ca, 3), round(cb, 3)],
                                "wires": sorted({f"{n}:{r}" for n, r in by.get(a, set()) | by.get(b, set())})[:6]})
        return out

    def comp_bbox(self):
        boxes = [g["bbox"] for g in self.placed_all().values()]
        return union_box(boxes) if boxes else None

    def pin_access(self, tol=0.25):
        """Per pin: its met3 column (the vertical met3 wire of the net that carries the pin label, else the tallest one) and
        whether it reaches the bottom and the top edge of the component area. The top level of a hierarchical design
        extends these columns into its routing channels.
        "ok": the top level can use the column: it runs the full height, or the pin may be short (checks.short_pin), is at
        least short_column_min_um high and the met3 track from its top end to the top edge is free ("escape_up"; "escape_down"
        says the same for the way down)."""
        bb = self.comp_bbox()
        out = {}
        if not bb:
            return out
        from . import checks as K_
        shapes = self.tagged()
        minh = float(K_.rules()["RT-17"].get("short_column_min_um", 4.0))
        for net in self.design.pins:
            cols = [w for w in self.s["wires"] if w["net"] == net and w["layer"] == "met3" and w["kind"] == "wire"
                    and (w["rect"][3] - w["rect"][1]) > (w["rect"][2] - w["rect"][0])]
            pin = next((p for p in self.s["pins"] if p["net"] == net), None)
            short = self.design.d.get("level") == "pll_block" and K_.short_pin(self.design, net, bb[3] - bb[1])
            best = None
            for w in cols:
                r = w["rect"]
                rec = {"x": round((r[0] + r[2]) / 2, 3), "width": round(r[2] - r[0], 3), "y0": r[1], "y1": r[3],
                       "reaches_bottom": r[1] <= bb[1] + tol, "reaches_top": r[3] >= bb[3] - tol,
                       "has_pin_label": bool(pin and pin["layer"] == "met3" and r[0] - 0.01 <= pin["x"] <= r[2] + 0.01 and r[1] - 0.01 <= pin["y"] <= r[3] + 0.01)}
                # a short column (RT-17, checks.short_pin): the top level lengthens it on met3 from its end to a channel, so the
                # track between that end and the block edge must be free of every other net
                rec["short_allowed"] = short
                free = lambda ya, yb: yb - ya < 0.05 or not self.conflicts("met3", (r[0], ya, r[2], yb), net, shapes)
                lap = min(0.4, (r[3] - r[1]) / 2)                 # the lengthening starts inside the column's end, as the top level draws it
                rec["escape_up"] = rec["reaches_top"] or (short and free(r[3] - lap, bb[3]))
                rec["escape_down"] = rec["reaches_bottom"] or (short and free(bb[1], r[1] + lap))
                rec["ok"] = (rec["reaches_bottom"] and rec["reaches_top"]) or (short and rec["escape_up"] and r[3] - r[1] >= minh - 0.01)
                key = (rec["ok"], rec["reaches_bottom"] and rec["reaches_top"], rec["has_pin_label"], r[3] - r[1])
                if best is None or key > best[0]:
                    best = (key, rec)
            out[net] = best[1] if best else None
        return out

    def pad_unused_pins(self):
        """A pin of the design that no device uses (a supply port kept for a ring or for later) has no metal to carry its label, and
        LVS then misses the pin. Each gets a small met3 pad below the layout with its label. Returns the pins padded."""
        done = []
        have = {p["net"] for p in self.s["pins"]}
        bb = self.layout_bbox()
        if not bb:
            return done
        for net in self.design.pins:
            if net in have or self.terminals(net) or any(w["net"] == net for w in self.s["wires"]):
                continue
            x0 = sn(bb[0] + 1.0 + 2.0 * len([w for w in self.s["wires"] if w["route"].startswith("PAD_")]))
            rect = [x0, sn(bb[1] - 2.0), sn(x0 + 0.8), sn(bb[1] - 1.2)]
            self.s["wires"].append({"id": f"PAD_{net}.0", "route": f"PAD_{net}", "net": net, "layer": "met3", "rect": rect, "kind": "wire"})
            self.store.version += 1
            self.add_pin(net, "met3", x0 + 0.4, rect[1] + 0.4)
            done.append(net)
        return done

    def layout_bbox(self):
        boxes = [g["bbox"] for g in self.placed_all().values()]
        boxes += [tuple(w["rect"]) for w in self.s["wires"]]
        return union_box(boxes) if boxes else None


# ============================================================================ helpers shared with metrics
def cap_fF(tok):
    """A capacitor value of an extracted netlist in fF ('12.3f', '0.154p', '3e-15')."""
    m = re.fullmatch(r"([-+0-9.eE]+)([afpnuAFPNU]?)[fF]?", tok)
    if not m:
        raise ValueError(tok)
    v = float(m.group(1))
    return v * {"a": 1e-3, "f": 1.0, "p": 1e3, "n": 1e6, "u": 1e9, "": 1e15}[m.group(2).lower()]


def net_caps(path):
    Ctot, pair = {}, {}
    for l in open(path):
        t = l.split()
        if len(t) >= 4 and t[0].startswith("C"):
            try:
                v = cap_fF(t[3])
            except ValueError:
                continue
            for n in t[1:3]:
                Ctot[n] = Ctot.get(n, 0.0) + v
            k = tuple(sorted(t[1:3]))
            pair[k] = pair.get(k, 0.0) + v
    return Ctot, pair


def magic_extract(W, top, rc=False, pex=False):
    """Extract the cell `top` whose .mag files lie in the folder W: LVS netlist always, C (pex) and R+C (rc) on request.
    -> ({"lvs" | "pex" | "rc": file}, the R+C error or None, what rc_ports changed or None). One recipe for every layout,
    whoever drew it: Engine.extract_run uses it on its own build, scripts/ldo_post_route.py on the .mag of another flow.

    The parasitic netlists are written BEFORE `ext2spice lvs`: in Magic 8.3.681 the lvs preset followed by
    `cthresh 0` drops node-to-substrate capacitors (seen on cm_n_1to1: C(IN-VSS) 8.3 fF went missing)."""
    head = [f"load {top}", f"flatten {top}_flat", f"load {top}_flat", f"cellname rename {top}_flat {top}x", "extract all"]
    cmds = list(head)
    # parasitic netlists: ngspice format with a .subckt wrapper, all capacitors (set option by option, not via `ext2spice lvs`)
    par = ["ext2spice format ngspice", "ext2spice subcircuit top on", "ext2spice scale off", "ext2spice cthresh 0"]
    if pex or rc:
        cmds += par + [f"ext2spice -o {top}_pex.spice"]
    cmds += ["ext2spice lvs", f"ext2spice -o {top}_lvs.spice", "puts EXTRACTED"]
    _, log = maglib.run_magic("\n".join(cmds), W, "extract")
    if "EXTRACTED" not in log:
        raise RuntimeError("Magic extraction failed:\n" + log[-2000:])
    rc_error = None
    if rc:
        # R+C in its own Magic run: `extresist` of Magic 8.3.681 crashes on some layouts (seen on the PNP arrays),
        # and that must not take the LVS and C netlists down with it
        # `simplify off`: Magic 8.3.681 otherwise drops every net whose wire resistance it judges negligible (on the
        # resistor divider only VSS was left, and the R+C view simulated exactly like the C view)
        cmds = head + ["select top cell", "ext2sim labels on", "ext2sim", "extresist simplify off", "extresist all",
                       "ext2spice extresist on"] + par + [f"ext2spice -o {top}_rc.spice", "puts RCDONE"]
        try:
            _, log = maglib.run_magic("\n".join(cmds), W, "extract_rc")
            if "RCDONE" not in log:
                rc_error = "Magic extresist did not finish (R+C netlist not written)"
        except Exception as e:
            rc_error = f"Magic extresist failed: {e!r}"
    out, ports = {}, None
    for kind in ("lvs", "pex", "rc"):
        p = os.path.join(W, f"{top}_{kind}.spice")
        if os.path.exists(p) and not (kind == "rc" and rc_error):
            q = os.path.join(W, f"extracted_{kind}.spice")
            open(q, "w").write(open(p).read().replace(f"{top}x", top))
            out[kind] = q
    if rc and "rc" in out:
        rcfix(out["rc"], os.path.join(W, f"{top}x.res.ext"))
        if "pex" in out:
            ports = rc_ports(out["rc"], out["pex"], top)
    return out, rc_error, ports


def rc_ports(rc, pex, top):
    """Give the R+C netlist the ports and net names of the C netlist of the same layout.

    Magic extresist names a net after ONE of its labels, and with a pre-built cell inside (a synthesized block) that can be a
    name from inside the cell: on pll_shi2007 the ground net came out as `DV_APR._05_.VNB`, the port VSS was missing from the
    .subckt line and a stray name stood in its place, so the bench left the circuit without ground ("does not oscillate",
    19 uA). The devices are the same and in the same order in both netlists, so each R+C net is identified by the C-netlist
    net its device terminals sit on. -> {"renamed": {...}, "ports_added": [...], "ports_dropped": [...]} or None."""
    import re as _re
    base = lambda n: _re.sub(r"\.[tn]\d+$", "", n)
    def read(path):
        lines, cur = [], None
        for l in open(path).read().splitlines():
            if l.startswith("+") and lines:
                lines[-1] += " " + l[1:].strip()
            else:
                lines.append(l)
        return lines
    L, P = read(rc), read(pex)
    def head(lines):
        for i, l in enumerate(lines):
            t = l.split()
            if len(t) >= 2 and t[0].lower() == ".subckt" and t[1] == top:
                return i, t[2:]
        return None, []
    ir, ports_rc = head(L)
    _, ports_pex = head(P)
    if ir is None or not ports_pex:
        return None
    def devs(lines):
        out = []
        for i, l in enumerate(lines):
            t = l.split()
            if t and t[0][0] in "XxMmQqDd":
                k = next((j for j in range(1, len(t)) if "=" in t[j]), len(t))
                out.append((i, t[1:k - 1], t[k - 1] if k > 1 else ""))      # nodes, model
        return out
    dr, dp = devs(L), devs(P)
    if len(dr) != len(dp) or any(a[2] != b[2] or len(a[1]) != len(b[1]) for a, b in zip(dr, dp)):
        return None                                               # not the same device list: leave the netlist alone
    vote = {}
    for a, b in zip(dr, dp):
        for nr, npx in zip(a[1], b[1]):
            vote.setdefault(base(nr), {}).setdefault(npx, 0)
            vote[base(nr)][npx] += 1
    ren = {b: max(v, key=v.get) for b, v in vote.items()}
    ren = {b: n for b, n in ren.items() if b != n and not n.startswith("a_") and (n in ports_pex or b in ports_rc or "." in b)}
    nodes = set()
    for l in L:
        t = l.split()
        if t and t[0][0] in "RrCcXxMmQqDd":
            nodes.update(x for x in t[1:] if "=" not in x)
    new, taken = {}, set()
    for n in sorted(nodes):
        b = base(n)
        if b in ren:
            sfx = n[len(b):] or ".n0"                             # keep the NET.n<k> form (ola/parasitics.py reads it); no clash with
            m, k = ren[b] + n[len(b):], 0                         # a sub-node the net already has under its right name
            while m in nodes or m in taken:
                k += 1
                m = f"{ren[b]}{sfx[:2]}{k * 1000000 + int(sfx[2:])}"
            new[n] = m
            taken.add(m)
    hub = {}
    if new or set(ports_pex) != set(ports_rc):
        def sub(l):
            t = l.split()
            if not t or t[0][0] not in "RrCcXxMmQqDd":
                return l
            return " ".join([t[0]] + [new.get(x, x) for x in t[1:]])
        L = [sub(l) if i != ir else l for i, l in enumerate(L)]
        nodes = (nodes - set(new)) | set(new.values())
        deg = {}
        for l in L:
            t = l.split()
            if t and t[0][0] in "Rr":
                for x in t[1:3]:
                    deg[x] = deg.get(x, 0) + 1
        add = []
        for pn in ports_pex:                                      # a port with no node of its own name: the best-connected node of the net
            if pn not in nodes:
                cand = [x for x in nodes if base(x) == pn]
                if not cand:
                    continue
                h = max(cand, key=lambda x: (deg.get(x, 0), x))
                hub[h] = pn
                add.append(pn)
        if hub:
            L = [" ".join([l.split()[0]] + [hub.get(x, x) for x in l.split()[1:]]) if i != ir and l.split() and l.split()[0][0] in "RrCcXxMmQqDd" else l
                 for i, l in enumerate(L)]
            nodes = (nodes - set(hub)) | set(hub.values())
        keep = [pn for pn in ports_pex if pn in nodes]
        L[ir] = f".subckt {top} " + " ".join(keep)
        open(rc, "w").write("\n".join(L) + "\n")
        return {"renamed": {b: n for b, n in ren.items()}, "ports_added": [x for x in keep if x not in ports_rc],
                "ports_dropped": [x for x in ports_rc if x not in keep], "ports_missing": [x for x in ports_pex if x not in keep]}
    return {"renamed": {}, "ports_added": [], "ports_dropped": [], "ports_missing": []}


def rcfix(rc, resext, subs=("VSUBS", "VSS", "0")):
    """Undo Magic extresist's double counting of node capacitance (as in the reference flow's build.py)."""
    if not os.path.exists(rc) or not os.path.exists(resext):
        return
    share = {}
    for l in open(resext):
        t = l.split()
        if t and t[0] == "rnode":
            share[t[1].strip('"')] = float(t[3]) * 1e-3
    lines = open(rc).read().splitlines(True)
    sub = {}
    for i, l in enumerate(lines):
        t = l.split()
        if len(t) >= 4 and t[0].startswith("C") and (t[1] in subs) != (t[2] in subs):
            node, s_ = (t[2], t[1]) if t[1] in subs else (t[1], t[2])
            if node in share:
                sub.setdefault(node, []).append((i, s_, cap_fF(t[3])))
    drop = set()
    import math
    for node, items in sub.items():
        # the same layout must give the same netlist: Magic writes the capacitors in another order from one extraction to the
        # next, and a plain sum in file order then differs in its last digits (1e-6 fF of dust came and went). So an exact sum,
        # five significant digits, and nothing below 1e-3 fF (an attofarad; the smallest node of a real layout has 1e4 times that)
        v = math.fsum(sorted(x[2] for x in items)) - share[node]
        for i, _, _ in items:
            drop.add(i)
        if v >= 1e-3:
            i0, s_, _ = items[0]
            lines[i0] = f"{lines[i0].split()[0]} {node} {s_} {float(f'{v:.5g}'):g}f\n"
            drop.discard(i0)
    open(rc, "w").write("".join(l for i, l in enumerate(lines) if i not in drop))
