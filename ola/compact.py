"""Compaction: moving and reshaping SINGLE components once every component has its real layout.

The floorplan stage arranges all components at once (rows and stacks about one axis). What it leaves is fixed for the
placement stage, and until 2026-11-30 nothing could be moved afterwards: an empty band beside a large device stayed empty,
and a net that came out long in routing stayed long. This module is the search behind the two tools that change that:

  move_options(goal="area")            moves that make the outline smaller: a component that stands at the edge of the outline
                                       is put into free room inside it; a resistor or capacitor component (the flexible pieces:
                                       their shape does not decide matching of transistors) also in another shape
  move_options(goal="wire", nets=..)   moves that bring the components of long nets together, the outline no larger

A move is one component to one new place, in its shape or (resistors, capacitors) another one. Places tried: against every
side of every other component at the required clearance (with room for the columns of shared nets when side by side), and
aligned with its edges. Shapes tried for a flexible component: other row counts, and for one without matched devices also the
same array without its dummy units (an unmatched resistor or capacitor needs none, rule FP-12). For the wire goal a component
can also change its slot in the row it stands in (the row is packed again from its left end). An option is a chain of up to MAX_CHAIN moves found greedily; every step is measured with the floorplan
rules, and a step that makes a hard rule fail that passed before is not taken. Nothing here routes: in the routing stage the
tool that applies a move removes the wires of the nets it touches (Toolbox._ripup_after_move) and the worker routes them again.

The same search serves a cell, a block of a hierarchical design (blocks are laid out by the cell flow) and any device type.
"""
import math
import time

from . import checks as K
from . import metrics as M
from .design import terminals as terminals_of
from .engine import EPS, sn

FLEX = ("res", "cap")            # device types whose components may change shape after the placement stage
MIN_GAIN = 0.02                  # an area option must shrink the outline by 2 %
STEP_GAIN = 0.004                # a further move of a chain by 0.4 %
WIRE_GAIN = 0.10                 # a wire option must shorten the named nets (estimate) by 10 %
MAX_CHAIN = 6
SIDE_SHARE = 5.0     # per cent of the routed area: from here a band of wires BESIDE the components is taken inside too (below / above: always)
SHORTLIST = 8                    # candidate moves measured with the rules per step


def rect(b):
    return (b["x"], b["y"], b["x"] + b["w"], b["y"] + b["h"])


def kind_of(tb, n):
    return tb.D.units[tb.s["components"][n]["devices"][0]]["type"]


def strapped(tb):
    """Components under a current strap (strap_net): their place is part of a designed current path and stays."""
    st = [w["rect"] for w in tb.s.get("wires", []) if w.get("strap")]
    out = set()
    for n, c in tb.s["components"].items():
        if c.get("box") and st:
            r = rect(c["box"])
            if any(min(r[2], q[2]) - max(r[0], q[0]) > EPS and min(r[3], q[3]) - max(r[1], q[1]) > EPS for q in st):
                out.add(n)
    return out


def flexible(tb, n):
    """May this component take another shape after placement? Resistor and capacitor components; not a logic cell, not a block."""
    c = tb.s["components"][n]
    return kind_of(tb, n) in FLEX and not c.get("cmos") and not c.get("block")


def all_nets(tb, n):
    """Every net with a terminal or a ring on component n (supplies included)."""
    c, D = tb.s["components"][n], tb.D
    out = {r["net"] for r in c.get("rings", [])}
    for d in c["devices"]:
        for m_ in D.units[d]["members"]:
            out |= set(terminals_of(D.devices[m_]).values())
    return out


def net_spreads(tb, bs=None):
    """Half perimeter of the centres of the components on every signal net: {net: (spread_um, [components])}."""
    D, comps = tb.D, tb.s["components"]
    bs = bs or {n: rect(c["box"]) for n, c in comps.items() if c.get("box")}
    home = {d: n for n, c in comps.items() for d in c["devices"]}
    out = {}
    for net, info in D.nets.items():
        if info["type"] == "supply":
            continue
        cs = sorted({home[t] for t in {D.token_of(c.split(".")[0]) for c in info["connections"]} if t in home and home[t] in bs})
        if len(cs) > 1:
            xs, ys = [(bs[c][0] + bs[c][2]) / 2 for c in cs], [(bs[c][1] + bs[c][3]) / 2 for c in cs]
            out[net] = (round(max(xs) - min(xs) + max(ys) - min(ys), 2), cs)
    return out


def tighten(tb):
    """Boxes larger than their content (an array that became smaller in the placement stage) shrink to it, about their centre.
    Returns [{component, box_before, box}]."""
    out = []
    for n, c in tb.s["components"].items():
        b = c.get("box")
        if not b:
            continue
        w, h = tb.eng.size(n)
        if b["w"] > w + 0.005 or b["h"] > h + 0.005:
            nb = {"x": sn(b["x"] + (b["w"] - w) / 2), "y": sn(b["y"] + (b["h"] - h) / 2), "w": w, "h": h}
            out.append({"component": n, "box_before": dict(b), "box": nb})
            c["box"], c["offset"] = nb, None
    if out:
        tb.store.version += 1
    return out


class Search:
    def __init__(self, tb, locked=()):
        self.tb, self.s, self.eng = tb, tb.s, tb.eng
        self.names = [n for n, c in self.s["components"].items() if c.get("box")]
        self.locked = set(locked) | strapped(tb)
        self.wired = bool(self.s.get("wires"))
        self.keepout = [(w["rect"][0] - 0.3, w["rect"][1] - 0.3, w["rect"][2] + 0.3, w["rect"][3] + 0.3) for w in self.s.get("wires", []) if w.get("strap")]
        self._gap, self._shapes = {}, {}

    # ---------------------------------------------------------------- state
    def save(self):
        return {n: ([list(r) for r in c["rows"]], dict(c["box"]) if c.get("box") else None, c.get("offset")) for n, c in self.s["components"].items()}

    def put(self, st):
        for n, (rows, box, off) in st.items():
            c = self.s["components"][n]
            c["rows"], c["box"], c["offset"] = [list(r) for r in rows], (dict(box) if box else None), off
        self.tb.store.version += 1

    def boxes(self):
        return {n: rect(self.s["components"][n]["box"]) for n in self.names}

    def do(self, mv):
        """Put one move in place. Without wires the layout is then moved back to the origin (with wires the sign-off does that)."""
        c = self.s["components"][mv["component"]]
        if mv.get("rows"):
            c["rows"] = [list(r) for r in mv["rows"]]
        c["box"], c["offset"] = dict(mv["box"]), None
        for o, bx in (mv.get("boxes") or {}).items():           # a row packed again: every component of it gets its new box
            self.s["components"][o]["box"], self.s["components"][o]["offset"] = dict(bx), None
        if not self.wired:
            x0 = min(self.s["components"][n]["box"]["x"] for n in self.names)
            y0 = min(self.s["components"][n]["box"]["y"] for n in self.names)
            if abs(x0) > EPS or abs(y0) > EPS:
                for n in self.names:
                    b = self.s["components"][n]["box"]
                    b["x"], b["y"] = sn(b["x"] - x0), sn(b["y"] - y0)
        self.tb.store.version += 1

    def measure(self, nets=None):
        m, res = M.floorplan(self.eng), K.floorplan(self.eng)
        sp = net_spreads(self.tb)
        return {"width_um": m["width_um"], "height_um": m["height_um"], "area_um2": m["area_um2"], "utilization": m["utilization"],
                "wirelength_estimate_um": m["wirelength_estimate_um"],
                "fail": sorted({r["id"] for r in res if r["status"] == "FAIL"} - ({"FP-07"} if self.wired else set())),
                "warn": sorted({r["id"] for r in res if r["status"] == "WARN"}),
                "named_nets_um": round(sum(sp[n][0] for n in (nets or ()) if n in sp), 2)}

    # ---------------------------------------------------------------- geometry
    def gaps(self, a, b):
        """(beside each other, above each other, corner to corner): beside each other two components that share nets keep room
        for the columns of those nets, as `arrange` gives them."""
        k = (a, b)
        if k not in self._gap:
            mg = self.eng.min_gap(a, b)
            sh = len(self.tb._comp_nets(a) & self.tb._comp_nets(b))
            self._gap[k] = self._gap[(b, a)] = (max(0.3, mg, min(0.8 * sh + 0.6, 2.2) if sh else 0.0), max(0.3, mg), mg)
        return self._gap[k]

    def fits(self, n, r, others):
        for q in self.keepout:                                # never under a current strap
            if min(r[2], q[2]) - max(r[0], q[0]) > EPS and min(r[3], q[3]) - max(r[1], q[1]) > EPS:
                return False
        for o, b in others.items():
            dx, dy = max(b[0] - r[2], r[0] - b[2]), max(b[1] - r[3], r[1] - b[3])
            hg, vg, mg = self.gaps(n, o)
            if dy < -EPS:
                if dx < hg - EPS:
                    return False
            elif dx < -EPS:
                if dy < vg - EPS:
                    return False
            elif math.hypot(max(dx, 0.0), max(dy, 0.0)) < mg - EPS:
                return False
        return True

    def shapes(self, n):
        """[(rows or None for the shape in place, (w, h), make_array call)]: the shape in place first; other shapes only for a
        flexible component."""
        if n not in self._shapes:
            comp = self.s["components"][n]
            out = [(None, self.eng.size(n), None)]
            if flexible(self.tb, n) and n not in self.locked:
                fx, cur = comp.get("fixed"), comp["rows"]
                comp["fixed"] = False
                try:
                    out += [(rows, sz, call) for rows, sz, call in self.tb._shape_choices(n, limit=6)[1:]]
                    matched = any(d in self.tb.D.matched_devices() for d in comp["devices"])
                    if not matched and any(t == "DUM" for r in cur for t in r):      # an unmatched passive needs no dummy units
                        bare = [r for r in ([t for t in r if t != "DUM"] for r in cur) if r]
                        comp["rows"] = bare
                        try:
                            out.append((bare, self.eng.size(n), f"make_array('{n}', dummies=false)"))
                            out += [(rows, sz, call) for rows, sz, call in self.tb._shape_choices(n, limit=6)[1:]]
                        finally:
                            comp["rows"] = cur
                except Exception:
                    pass
                finally:
                    comp["fixed"], comp["rows"] = fx, cur
                seen, uniq = set(), []
                for rows, sz, call in out:
                    if sz not in seen:
                        seen.add(sz)
                        uniq.append((rows, sz, call))
                out = uniq
            self._shapes[n] = out
        return self._shapes[n]

    def target(self, n, bs, nets=None):
        """Where the partners of n are: the centre of the components it shares nets with, weighted by the number of shared nets
        (the named nets count five times)."""
        mine, sx, sy, sw = self.tb._comp_nets(n), 0.0, 0.0, 0.0
        for o, b in bs.items():
            if o != n:
                sh = mine & self.tb._comp_nets(o)
                w = len(sh) + (4 * len(sh & set(nets)) if nets else 0)
                sx, sy, sw = sx + w * (b[0] + b[2]) / 2, sy + w * (b[1] + b[3]) / 2, sw + w
        return (sx / sw, sy / sw) if sw else None

    def moves(self, n, bs, objective, nets=None, ignore=(), per_shape=2):
        """Places for component n, best first per shape. `ignore`: components left out of the outline that is to shrink (a
        look-ahead: two components at one edge must both move before the outline gives way)."""
        others = {o: b for o, b in bs.items() if o != n}
        if not others:
            return []
        seen = [b for o, b in others.items() if o not in ignore] or list(others.values())
        ob = (min(b[0] for b in seen), min(b[1] for b in seen), max(b[2] for b in seen), max(b[3] for b in seen))
        full = [b for o, b in bs.items() if o not in ignore] or list(bs.values())
        cur_area = (max(b[2] for b in full) - min(b[0] for b in full)) * (max(b[3] for b in full) - min(b[1] for b in full))
        tgt, here, out = self.target(n, bs, nets), bs[n], []
        for rows, (w, h), call in self.shapes(n):
            xs, ys = {ob[0], ob[2] - w}, {ob[1], ob[3] - h}
            for o, b in others.items():
                hg, vg, _ = self.gaps(n, o)
                xs |= {b[0], b[2] - w, b[2] + hg, b[0] - hg - w}
                ys |= {b[1], b[3] - h, b[3] + vg, b[1] - vg - h}
            cand = []
            for x in sorted({sn(v) for v in xs}):
                for y in sorted({sn(v) for v in ys}):
                    a = (max(ob[2], x + w) - min(ob[0], x)) * (max(ob[3], y + h) - min(ob[1], y))
                    if a > cur_area * ((1 - STEP_GAIN) if objective == "area" else 1.01):
                        continue
                    d = abs(x + w / 2 - tgt[0]) + abs(y + h / 2 - tgt[1]) if tgt else 0.0
                    cand.append((a, d, x, y))
            cand.sort(key=(lambda c: (round(c[0] / (0.01 * cur_area)), c[1])) if objective == "area" else (lambda c: (c[1], c[0])))
            k = 0
            for a, d, x, y in cand:
                r = (x, y, x + w, y + h)
                if rows is None and abs(x - here[0]) < 0.01 and abs(y - here[1]) < 0.01:
                    continue
                if self.fits(n, r, others):
                    out.append({"component": n, "rows": rows, "call": call, "box": {"x": x, "y": y, "w": w, "h": h}, "quick_area": a, "dist": d,
                                "ignore": list(ignore)})
                    k += 1
                    if k >= per_shape:
                        break
        return out

    def row_moves(self, n, bs):
        """Component n to another slot of the row it stands in: the components beside it at its height, packed again from the
        row's left end with the gaps side-by-side neighbours need. [] when n stands in no row of three or more."""
        b = bs[n]
        same = lambda o: min(bs[o][3], b[3]) - max(bs[o][1], b[1]) >= 0.5 * min(b[3] - b[1], bs[o][3] - bs[o][1])
        row = sorted((o for o in self.names if same(o)), key=lambda o: bs[o][0])
        i = row.index(n)
        lo = hi = i
        while lo > 0 and bs[row[lo]][0] - bs[row[lo - 1]][2] <= 3.0:
            lo -= 1
        while hi < len(row) - 1 and bs[row[hi + 1]][0] - bs[row[hi]][2] <= 3.0:
            hi += 1
        row = row[lo:hi + 1]
        if len(row) < 3 or any(o in self.locked for o in row) or any(bs[row[j + 1]][0] < bs[row[j]][2] - EPS for j in range(len(row) - 1)):
            return []
        rest, others, out = [o for o in row if o != n], {o: r for o, r in bs.items() if o not in row}, []
        for k in range(len(row)):
            order = rest[:k] + [n] + rest[k:]
            if order == row:
                continue
            x, boxes = bs[row[0]][0], {}
            for j, o in enumerate(order):
                if j:
                    x += self.gaps(order[j - 1], o)[0]
                boxes[o] = {"x": sn(x), "y": bs[o][1], "w": round(bs[o][2] - bs[o][0], 3), "h": round(bs[o][3] - bs[o][1], 3)}
                x += bs[o][2] - bs[o][0]
            if not all(self.fits(o, rect(boxes[o]), others) for o in order):
                continue
            b2 = {**bs, **{o: rect(bx) for o, bx in boxes.items()}}
            a = (max(r[2] for r in b2.values()) - min(r[0] for r in b2.values())) * (max(r[3] for r in b2.values()) - min(r[1] for r in b2.values()))
            out.append({"component": n, "rows": None, "call": None, "box": boxes[n], "boxes": boxes, "row_order": order, "quick_area": a, "dist": 0.0, "ignore": []})
        return out

    def pool(self, bs, objective, nets=None):
        if objective == "wire":
            sp = net_spreads(self.tb, bs)
            on = {c for n in (nets or ()) for c in sp.get(n, (0, []))[1]}
            tot = sum((b[2] - b[0]) * (b[3] - b[1]) for b in bs.values())
            return [n for n in self.names if n in on and n not in self.locked and (bs[n][2] - bs[n][0]) * (bs[n][3] - bs[n][1]) < 0.3 * tot]
        bb = (min(b[0] for b in bs.values()), min(b[1] for b in bs.values()), max(b[2] for b in bs.values()), max(b[3] for b in bs.values()))
        return [n for n in self.names if n not in self.locked and (abs(bs[n][0] - bb[0]) < 0.01 or abs(bs[n][1] - bb[1]) < 0.01
                                                                    or abs(bs[n][2] - bb[2]) < 0.01 or abs(bs[n][3] - bb[3]) < 0.01)]

    def step(self, base_fail, objective, nets=None, lookahead=False, placement_fail=None):
        """The single moves from the state as it is, measured, best first: [(move, measurement)]. A move that makes a hard
        floorplan rule fail that did not fail at the start (or, for a reshaped component, a hard placement rule) is left out."""
        bs = self.boxes()
        pool = self.pool(bs, objective, nets)
        cands = []
        for n in pool:
            if lookahead:
                bb = (min(b[0] for b in bs.values()), min(b[1] for b in bs.values()), max(b[2] for b in bs.values()), max(b[3] for b in bs.values()))
                for o in pool:
                    if o != n and any(abs(bs[n][i] - bb[i]) < 0.01 and abs(bs[o][i] - bb[i]) < 0.01 for i in range(4)):
                        cands += self.moves(n, bs, objective, nets, ignore=(o,), per_shape=1)
            else:
                cands += self.moves(n, bs, objective, nets)
                if objective == "wire":
                    cands += self.row_moves(n, bs)
        if objective == "wire":                                # ranked by what the move does to the named nets (centre to centre)
            area0 = (max(r[2] for r in bs.values()) - min(r[0] for r in bs.values())) * (max(r[3] for r in bs.values()) - min(r[1] for r in bs.values()))
            keep = []
            for m in cands:
                b2 = {**bs, **{o: rect(bx) for o, bx in (m.get("boxes") or {m["component"]: m["box"]}).items()}}
                if m["quick_area"] > area0 * 1.01:
                    continue
                sp = net_spreads(self.tb, b2)
                m["dist"] = sum(sp[x][0] for x in (nets or ()) if x in sp)
                keep.append(m)
            cands = keep
        cands.sort(key=(lambda m: (m["quick_area"], m["dist"])) if objective == "area" else (lambda m: (m["dist"], m["quick_area"])))
        out, st = [], self.save()
        for mv in cands[:SHORTLIST]:
            try:
                self.do(mv)
                r = self.measure(nets)
                if mv.get("rows") and placement_fail is not None:
                    pf = {x["id"] for x in self.tb.rule_results("placement", mv["component"]) if x["status"] == "FAIL"}
                    if pf - placement_fail.get(mv["component"], set()):
                        continue
            except Exception:
                continue
            finally:
                self.put(st)
            if set(r["fail"]) - set(base_fail):
                continue
            out.append((mv, r))
        if objective == "area":
            out.sort(key=lambda x: ((x[0]["quick_area"] if lookahead else x[1]["area_um2"]), x[1]["wirelength_estimate_um"]))
        else:
            out.sort(key=lambda x: (x[1]["named_nets_um"], x[1]["area_um2"]))
        return out

    def options(self, objective="area", nets=None, max_options=4, seconds=40.0):
        """Chains of moves, best first: [{moves: [...], after: measurement, before: measurement}]. Nothing is changed."""
        t0, st0 = time.time(), self.save()
        base = self.measure(nets)
        pfail = {n: {x["id"] for x in self.tb.rule_results("placement", n) if x["status"] == "FAIL"} for n in self.names if flexible(self.tb, n)}
        gain = (lambda r, last: r["area_um2"] <= last["area_um2"] * (1 - STEP_GAIN)) if objective == "area" else \
               (lambda r, last: r["named_nets_um"] <= last["named_nets_um"] * 0.97 and r["area_um2"] <= base["area_um2"] * 1.01)
        found = []
        try:
            firsts = [x for x in self.step(base["fail"], objective, nets, placement_fail=pfail) if gain(x[1], base)][:3]
            look = False
            if not firsts and objective == "area":
                firsts, look = self.step(base["fail"], objective, nets, lookahead=True, placement_fail=pfail)[:2], True
            for mv, r in firsts:
                self.do(mv)
                chain, last = [self._describe(mv, st0)], r
                if not look:
                    found.append((list(chain), r))                 # the single move is an option of its own
                while len(chain) < MAX_CHAIN and time.time() - t0 < seconds:
                    nx = [x for x in self.step(base["fail"], objective, nets, placement_fail=pfail) if gain(x[1], last)]
                    if not nx:
                        break
                    before = self.save()
                    self.do(nx[0][0])
                    chain.append(self._describe(nx[0][0], before))
                    last = nx[0][1]
                found.append((list(chain), last))
                self.put(st0)
        finally:
            self.put(st0)
        out, sig = [], set()
        for chain, r in found:
            ok = (r["area_um2"] <= base["area_um2"] * (1 - MIN_GAIN)) if objective == "area" else \
                 (base["named_nets_um"] > 0 and r["named_nets_um"] <= base["named_nets_um"] * (1 - WIRE_GAIN))
            k = (r["area_um2"], r["width_um"], r["wirelength_estimate_um"], len(chain))
            if ok and k not in sig:
                sig.add(k)
                out.append({"moves": chain, "after": r, "before": base})
        if objective == "area":
            a0 = min((o["after"]["area_um2"] for o in out), default=1.0)
            out.sort(key=lambda o: (int(o["after"]["area_um2"] / (0.03 * a0)), o["after"]["wirelength_estimate_um"], len(o["moves"])))
        else:
            out.sort(key=lambda o: (o["after"]["named_nets_um"], o["after"]["area_um2"]))
        return out[:max(1, int(max_options))], base

    def _describe(self, mv, st):
        """A move as it is stored in an option and shown to the agent: what moves from where to where, in which shape. The place
        is the one asked for; without wires the whole layout is moved back to the origin after every move."""
        n = mv["component"]
        old = st[n][1]
        return {"component": n, "from": {"x": old["x"], "y": old["y"], "w": old["w"], "h": old["h"]}, "to": dict(mv["box"]),
                "new_shape": mv.get("call"), "_rows": mv.get("rows"), "row_order": mv.get("row_order"), "_boxes": mv.get("boxes")}

    def apply(self, option):
        """Put the moves of an option in place, in order. Returns {component: (rect before, rect after)} of what moved."""
        before = self.boxes()
        for m in option["moves"]:
            self.do({"component": m["component"], "rows": m.get("_rows"), "box": m["to"], "boxes": m.get("_boxes")})
        after = self.boxes()
        return {n: (before[n], after[n]) for n in self.names if any(abs(a - b) > 0.005 for a, b in zip(before[n], after[n]))}


def long_nets(tb, most=4):
    """The routed nets that are long because their components stand apart (not because the wire takes a detour): what a
    placement move can shorten. [{net, class, routed_um, between, spread_um}], longest first. Supplies and nets with current
    straps are left out. A net counts when its wire is longer than a quarter of the half perimeter of the outline and at least
    40 % of it is the distance between its components."""
    m = M.routing(tb.eng)
    fp = M.floorplan(tb.eng)
    sp = net_spreads(tb)
    strapnets = {w["net"] for w in tb.s.get("wires", []) if w.get("strap")}
    lim = max(15.0, 0.25 * (fp.get("width_um", 0) + fp.get("height_um", 0)))
    out = []
    for n, v in (m.get("nets") or {}).items():
        if n in strapnets or n not in sp or tb.D.nets[n]["type"] == "supply":
            continue
        L = v.get("total_length_um") or 0.0
        if L >= lim and sp[n][0] >= 0.4 * L:
            out.append({"net": n, "class": tb.D.nets[n]["type"], "routed_um": round(L, 1), "between": sp[n][1], "spread_um": sp[n][0]})
    out.sort(key=lambda r: -r["routed_um"])
    return out[:most]


def outside_wires(tb, min_share=0.03, most=6):
    """Where routing made the outline larger than the outline of the components: per side whose band of wires costs at least
    `min_share` of the routed area, how far the wires reach and which nets' wires lie outermost there (a detour around the
    components, a column outside the channel). {"routed_um2", "components_um2", "growth_pct", "sides": [{side, beyond_um,
    area_share_pct, nets: [{net, class, route, layer, beyond_um, length_um}]}]}; "sides" is empty when routing kept the outline."""
    comps = [rect(c["box"]) for c in tb.s["components"].values() if c.get("box")]
    wires = [w for w in tb.s.get("wires", [])]
    if not comps or not wires:
        return {"sides": []}
    bb = (min(b[0] for b in comps), min(b[1] for b in comps), max(b[2] for b in comps), max(b[3] for b in comps))
    rs = [w["rect"] for w in wires]
    rb = (min(bb[0], min(r[0] for r in rs)), min(bb[1], min(r[1] for r in rs)), max(bb[2], max(r[2] for r in rs)), max(bb[3], max(r[3] for r in rs)))
    W, H = rb[2] - rb[0], rb[3] - rb[1]
    ca, ra = (bb[2] - bb[0]) * (bb[3] - bb[1]), W * H
    out = {"routed_um2": round(ra, 1), "components_um2": round(ca, 1), "growth_pct": round(100 * (ra / ca - 1), 1), "sides": []}
    for side, g, other in (("left", bb[0] - rb[0], H), ("bottom", bb[1] - rb[1], W), ("right", rb[2] - bb[2], H), ("top", rb[3] - bb[3], W)):
        if g * other < min_share * ra or g < 1.0:
            continue
        nets = {}
        for w in wires:
            r = w["rect"]
            beyond = {"left": bb[0] - r[0], "bottom": bb[1] - r[1], "right": r[2] - bb[2], "top": r[3] - bb[3]}[side]
            if beyond > 0.5 * g:                                   # the outer half of the band: the wires that set the outline
                k = (w["net"], w.get("route"))
                L = max(r[2] - r[0], r[3] - r[1])
                if k not in nets or beyond > nets[k]["beyond_um"]:
                    nets[k] = {"net": w["net"], "class": tb.D.nets[w["net"]]["type"] if w["net"] in tb.D.nets else "?", "route": w.get("route"),
                               "layer": w["layer"], "beyond_um": round(beyond, 2), "length_um": round(L, 1), "strap": bool(w.get("strap"))}
        out["sides"].append({"side": side, "beyond_um": round(g, 2), "area_share_pct": round(100 * g * other / ra, 1),
                             "nets": sorted(nets.values(), key=lambda v: -v["beyond_um"])[:most]})
    return out
