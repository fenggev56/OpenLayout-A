"""A MOS component drawn as grid-aligned rows and wired inside on metal 1 / metal 2 (style build = "grid").

The row generator (mos.py), the geometry core (geom.py) and the grid router (router.py) of this package come from the
scripted flow in claude_results/non-skills/flow (2026-11-29), where they gave smaller basic cells with less wire capacitance
and no systematic offset than the array generator of this engine (README: "Grid-built MOS components"). That flow placed
every cell from a hand-written plan per design; here the same parts are driven by what the agents decide for a component:
its rows of tokens. Nothing in this module knows a design or a circuit type.

    build(cname, rows, body, pairs, ring)  ->  everything Engine.gen needs (shapes, pin bars, fingers, dummies, ...)

How a component is drawn:
  * every token is one finger; neighbouring fingers share their diffusion wherever the two nets agree (a unit is turned
    round if that helps); DUM tokens at the ends of a row are dummy fingers on the net of the outer column, gate on the body;
  * fingers side by side on one gate net share one poly bar with one contact;
  * rows are stacked bottom to top; two rows share the tap strip between them; when the component has a tap ring, the
    strip below the bottom row and the one above the top row are closed at both sides to that ring;
  * every net of the component is routed inside on metal 1 and metal 2 (metal 3 only if that fails), so the rows above
    each other are joined over the devices and not through columns beside them;
  * every net gets one pin bar on metal 2 over a tap strip (no area of its own). The rest of the engine sees only these
    bars (as tracks) and the metal 2 / metal 3 of the inside wiring (as shapes of the net that are already connected).
"""
import math

from .geom import Cell, G, U
from .mos import FLAVORS, guard_ring, is_p, mos_row
from .router import LAYERS as RLAYERS, RouteError, Router

PIN_HH = 36          # half height of a pin bar: 0.36 um, a via2 pad of the engine lies inside it
PIN_HX = 37          # how far a bar reaches past its two end nodes
MAGIC2OLA = {"metal2": "met2", "metal3": "met3", "metal4": "met4"}


class GridError(Exception):
    pass


def supported(model):
    return model in FLAVORS


def _unit_cols(d, s, flip):
    return [d, s] if flip else [s, d]


def strips_from_tokens(tokens, devs, body):
    """Tokens of one row (device names, DUM at the ends) -> diffusion strips {cols, gates, devs}. A finger is turned so that
    it shares the column of its left neighbour; the first finger of a strip looks ahead to the next one. Fingers that cannot
    share start a new strip (a diffusion break)."""
    n_lead = next((i for i, t in enumerate(tokens) if t != "DUM"), len(tokens))
    n_tail = next((i for i, t in enumerate(tokens[::-1]) if t != "DUM"), len(tokens))
    act = [t for t in tokens if t != "DUM"]
    if not act:
        raise GridError("a row needs at least one device")
    opts = lambda t: [_unit_cols(devs[t]["D"], devs[t]["S"], False)] + ([_unit_cols(devs[t]["D"], devs[t]["S"], True)]
                                                                         if devs[t]["D"] != devs[t]["S"] else [])
    strips, cur = [], None
    for i, t in enumerate(act):
        o = opts(t)
        nxt = opts(act[i + 1]) if i + 1 < len(act) else []
        placed = False
        if cur is not None:
            for cols in o:
                if cols[0] == cur["cols"][-1]:
                    cur["cols"] += cols[1:]
                    cur["gates"].append(devs[t]["G"])
                    cur["devs"].append(t)
                    placed = True
                    break
        if not placed:
            cols = next((c for c in o if any(n[0] == c[-1] for n in nxt)), o[0])
            cur = {"cols": list(cols), "gates": [devs[t]["G"]], "devs": [t]}
            strips.append(cur)
    nd = max(n_lead, n_tail)
    for k, st in enumerate(strips):                          # dummy fingers at the two ends of the row (and of every strip
        a = nd if (k == 0 or nd) else 0                      # when the row has dummies at all: every strip end is an edge)
        if a:
            l, r = st["cols"][0], st["cols"][-1]
            st["cols"] = [l] * a + st["cols"] + [r] * a
            st["gates"] = [body] * a + st["gates"] + [body] * a
            st["devs"] = ["DUM"] * a + st["devs"] + ["DUM"] * a
    return strips


def build(cname, rows, body, pairs=(), ring=None, layers=(2, 3), log=None, mirror=False, rings=(), alias=None):
    """rows, bottom to top: [{"model", "w", "l", "tokens": [...], "devs": {dev: {"D", "G", "S"}}}], all of one polarity and body.
    pairs: matched net pairs [[a, b], ...]: their pin bars are set mirrored about the middle.
    alias: {net: the name the net has in the block this component was copied from}. Where several nets want the same pin bar slot
           their NAMES decide (a fixed order), so a copy of a block's component at the top level, where the nets have other names,
           must be told the block's names or it is drawn with two bars exchanged (2026-11-30: a PLL stopped at the copy check).
    ring: None, or {"type": "p" | "n", "net": net}: the tap ring of the component (its outer tap strips closed at both sides).
    rings: further rings around that, inner to outer (a p+ ring on ground around a PMOS component, an n-well ring around an NMOS one).
    -> dict with shapes, bars, extra, fingers, dummies, diff_boxes, active_boxes, rows, bbox (all in um), or GridError."""
    log = log or (lambda *a, **k: None)
    if len({is_p(r["model"]) for r in rows}) != 1:
        raise GridError("rows of both polarities in one component")
    cell = Cell(cname)
    placed, y, prev = [], 0, None
    for k, r in enumerate(rows):
        strips = strips_from_tokens(r["tokens"], r["devs"], body)
        same_next = k + 1 < len(rows)
        tap = "bottom" if same_next else "both"              # the tap strip above a row is the bottom strip of the next row
        c, info = mos_row(f"{cname}_r{k}", r["model"], r["w"], r["l"], strips, body, tap=tap)
        bb = c.bbox()
        x = int(round(-(bb[0] + (bb[2] - bb[0]) / 2) / G)) * G
        dy = 0 if prev is None else prev[1] + prev[0]["y_gt"] + G
        cell.merge(c, x, dy)
        if prev is not None and is_p(r["model"]):            # one n-well over the rows of a stack
            pb = prev[2]
            cell.add("nwell", max(pb[0], bb[0] + x), min(pb[3], bb[1] + dy) - 20, min(pb[2], bb[2] + x), max(pb[3], bb[1] + dy) + 20, body)
        placed.append({"row": r, "info": info, "x": x, "dy": dy, "tap": tap, "bbox": (bb[0] + x, bb[1] + dy, bb[2] + x, bb[3] + dy)})
        prev = (info, dy, placed[-1]["bbox"])
    ring_rows = []                                           # (y, x0, x1) of the horizontal sides of every ring: pin bars may stand there too
    if ring:
        # The component's own tap ring: the tap strip below the bottom row and the one above the top row ARE its two long
        # sides; two upright sides beside the rows close them to a ring. No height is added, about 1.2 um of width.
        bb = cell.bbox()
        gx0, gx1 = int(math.floor((bb[0] - 60) / G)) * G, int(math.ceil((bb[2] + 60) / G)) * G
        guard_ring(cell, gx0, placed[0]["dy"], gx1, placed[-1]["dy"] + placed[-1]["info"]["top"],
                   "n" if ring["type"] in ("n", "nw") else "p", ring["net"], mv=FLAVORS[rows[0]["model"]]["mv"])
        if ring["type"] in ("n", "nw"):                      # a PMOS component: one well over everything inside its ring
            e = 25 + (66 if FLAVORS[rows[0]["model"]]["mv"] else 42)
            cell.add("nwell", gx0 - e, placed[0]["dy"] - e, gx1 + e, placed[-1]["dy"] + placed[-1]["info"]["top"] + e, ring["net"])
    for rg in list(rings or ()):
        bb = cell.bbox()
        nring = rg["type"] in ("n", "nw")
        # the centre line of the ring: a p+ ring 0.3 um outside what is there; an n-well ring around NMOS rows further out, so
        # that its well keeps 0.34 um from their n+ diffusion and p+ taps (its well reaches 0.67 um inside the centre line)
        gap = 60 if (not nring or is_p(rows[0]["model"])) else 210
        gx0, gy0 = int(math.floor((bb[0] - gap) / G)) * G, int(math.floor((bb[1] - gap) / G)) * G
        gx1, gy1 = int(math.ceil((bb[2] + gap) / G)) * G, int(math.ceil((bb[3] + gap) / G)) * G
        guard_ring(cell, gx0, gy0, gx1, gy1, "n" if nring else "p", rg["net"], mv=FLAVORS[rows[0]["model"]]["mv"])
        ring_rows += [(gy0, gx0, gx1), (gy1, gx0, gx1)]

    # ---- is the component mirror-symmetric? About the middle of the bottom row, every net onto itself (a row like A A B B B B A A)
    #      or onto its partner in a matched pair (A B A B). Then the pin bars are set and the wires routed mirror-symmetric too.
    nets = []
    for r in cell.rects:
        if r.layer in RLAYERS and r.net and not r.net.startswith("!") and r.net not in nets:
            nets.append(r.net)
    partner = {}
    for a, b in pairs or ():
        if a in nets and b in nets and a not in partner and b not in partner:
            partner[a], partner[b] = b, a
    d0 = [r for r in cell.rects if r.layer == FLAVORS[rows[0]["model"]]["diff"]]
    axis2 = min(r.x0 for r in d0) + max(r.x1 for r in d0)          # twice the x of the axis
    sym = None                                               # mirror=False (default): one bar per net, shortest wires. Mirrored wiring
    if mirror and axis2 % (2 * G) == 0:                      # doubles the metal of every net (measured on a pair: more capacitance, no gain)
        fx = [(r.layer, r.x0, r.y0, r.x1, r.y1, r.net) for r in cell.rects if r.layer in ("metal1", "metal2", "poly") and r.net]
        have = set(fx)
        for name, m in (("self", {}), ("pairs", partner)):
            if name == "pairs" and not partner:
                continue
            if all((l, axis2 - x1, y0, axis2 - x0, y1, m.get(n, n)) in have for (l, x0, y0, x1, y1, n) in fx):
                sym = (name, {n: m.get(n, n) for n in nets})
                break
    A = axis2 // (2 * G)                                           # node index of the axis (only used when sym)

    # ---- pin bars on metal 2 over the tap strips (no area of their own)
    tap_rows = []                                            # (y, x0, x1) of every tap strip, bottom to top
    for p in placed:
        xa, xb = p["bbox"][0], p["bbox"][2]
        if p["tap"] in ("bottom", "both"):
            tap_rows.append((p["dy"], xa, xb))
        if p["tap"] in ("top", "both"):
            tap_rows.append((p["dy"] + p["info"]["top"], xa, xb))
    tap_rows += ring_rows
    cy = {}
    for r in cell.rects:
        if r.layer == "metal1" and r.net in nets:
            cy.setdefault(r.net, []).append((r.y0 + r.y1) / 2)
    cy = {n: sum(v) / len(v) for n, v in cy.items()}
    near = lambda n: sorted(range(len(tap_rows)), key=lambda i: abs(tap_rows[i][0] - cy.get(n, 0)))
    pin_rects = []                                           # (net, Rect)

    def bar(net, ty, n_lo, n_hi):
        pin_rects.append((net, cell.add("metal2", n_lo * G - PIN_HX, ty - PIN_HH, n_hi * G + PIN_HX, ty + PIN_HH, net)))
    own = lambda n: (alias or {}).get(n, n)                  # the name that decides: the one in the block the component comes from
    order = sorted(nets, key=lambda n: (n not in partner, n == body, own(n)))  # pairs first, the body net last
    if sym:
        centre = [True] * len(tap_rows)                      # the bar across the axis of each tap strip
        side = []                                            # per tap strip: how many mirrored slots are left, next index
        for ty, xa, xb in tap_rows:
            k = 0
            while (A + 4 + 3 * k) * G + PIN_HX + 30 <= xb and (A - 4 - 3 * k) * G - PIN_HX - 30 >= xa:
                k += 1
            side.append([k, 0])
        done = set()
        for n in order:
            if n in done:
                continue
            mate = sym[1].get(n, n)
            if mate == n:                                    # the net is its own mirror image: a bar across the axis, else two bars
                i = next((i for i in near(n) if centre[i]), None)
                if i is not None:
                    centre[i] = False
                    bar(n, tap_rows[i][0], A - 1, A + 1)
                else:
                    i = next((i for i in near(n) if side[i][0] > side[i][1]), None)
                    if i is None:
                        raise GridError("no room for the pin bars over the tap strips")
                    k = side[i][1]
                    side[i][1] += 1
                    bar(n, tap_rows[i][0], A - 4 - 3 * k, A - 3 - 3 * k)
                    bar(n, tap_rows[i][0], A + 3 + 3 * k, A + 4 + 3 * k)
                done.add(n)
            else:                                            # a pair: one bar each, mirror images of each other
                i = next((i for i in near(n) if side[i][0] > side[i][1]), None)
                if i is None:
                    raise GridError("no room for the pin bars over the tap strips")
                k = side[i][1]
                side[i][1] += 1
                left = n if cy.get(n, 0) <= cy.get(mate, 0) or True else mate
                xs = {}
                for r in cell.rects:
                    if r.layer == "metal1" and r.net in (n, mate):
                        xs.setdefault(r.net, []).append((r.x0 + r.x1) / 2)
                if sum(xs.get(mate, [0])) / max(len(xs.get(mate, [0])), 1) < sum(xs.get(n, [0])) / max(len(xs.get(n, [0])), 1):
                    left = mate
                right = mate if left == n else n
                bar(left, tap_rows[i][0], A - 4 - 3 * k, A - 3 - 3 * k)
                bar(right, tap_rows[i][0], A + 3 + 3 * k, A + 4 + 3 * k)
                done.update((n, mate))
    else:
        free = []
        for ty, xa, xb in tap_rows:
            n0, n1 = int(math.ceil((xa + PIN_HX + 30) / G)), int(math.floor((xb - PIN_HX - 30) / G)) - 1
            free.append([(ty, n) for n in range(n0, n1 + 1, 3)])
        if sum(len(f) for f in free) < len(nets):
            raise GridError(f"{len(nets)} nets but room for {sum(len(f) for f in free)} pin bars over the tap strips")
        done = set()
        for n in order:
            if n in done:
                continue
            if n in partner:
                i = next((i for i in near(n) if len(free[i]) >= 2), None)
                if i is None:
                    raise GridError("no tap strip with room for the two pin bars of a matched pair")
                (ty, a), (_, b) = free[i].pop(0), free[i].pop(-1)
                bar(n, ty, a, a + 1)
                bar(partner[n], ty, b, b + 1)
                done.update((n, partner[n]))
            else:
                i = next((i for i in near(n) if free[i]), None)
                if i is None:
                    raise GridError("no room for a pin bar")
                ty, a = free[i].pop(len(free[i]) // 2)       # single nets towards the middle
                bar(n, ty, a, a + 1)
                done.add(n)

    # ---- the wiring inside: every net between its device terminals and its pin bar. Metal 1 and metal 2, first inside the
    #      outline of the rows, then with one and two grid steps around it; metal 3 only if all of that fails.
    #      (Tried and dropped, 2026-11-29: mirror-symmetric wiring doubles the metal of every net; routing the devices first
    #      and the bars afterwards, or with four layers and a wide margin as the scripted flow did, changed the current
    #      mismatch from wire resistance by less than a tenth. That mismatch belongs to the row itself: in A A B B B B A A the
    #      source columns of A carry one and two fingers, those of B two and two.)
    geo, used_layers, err, routed_sym = None, None, None, False
    fixed = list(cell.rects)
    for nl, use_sym, mg in [(nl, u, m) for nl in layers for u in ((True, False) if sym else (False,)) for m in (0, 1, 2)]:
        try:
            R = Router(list(fixed), margin=mg, layers=nl)
            if use_sym:
                R.mirror = (A - R.ix0, {n: m for n, m in sym[1].items() if n in R.netid and m in R.netid})
            sol = R.route(nets, log=log, time_limit=120)
            geo, used_layers, routed_sym = R.geometry(sol), nl, use_sym
            break
        except RouteError as e:
            err = e
    if geo is None:
        raise GridError(f"the wiring inside could not be completed: {err}")
    cell.rects = fixed + geo

    # ---- what the engine needs
    um = lambda v: round(v * U, 3)
    box = lambda r: (um(r.x0), um(r.y0), um(r.x1), um(r.y1))
    from .geom import PAINT_ORDER
    rank = {l: i for i, l in enumerate(PAINT_ORDER)}
    rects = [r for r in cell.rects if not r.layer.startswith("novia") and not (r.net or "").startswith("!") and r.x1 > r.x0 and r.y1 > r.y0]
    rects.sort(key=lambda r: rank.get(r.layer, 999))
    pins = set(id(r) for _, r in pin_rects)
    shapes = [(r.layer, box(r)) for r in rects if id(r) not in pins]
    out_bars = []
    for k, (n, r) in enumerate(sorted(pin_rects, key=lambda t: (own(t[0]), t[1].x0))):
        b = box(r)
        out_bars.append({"net": n, "kind": "pin", "row": k, "y": round((b[1] + b[3]) / 2, 3), "x0": b[0], "x1": b[2], "group": f"n_{n}", "n": 1,
                         "hidden": False, "w": round(b[3] - b[1], 3)})
    extra = [{"layer": MAGIC2OLA[r.layer], "rect": box(r), "net": r.net, "kind": "strap", "group": f"n_{r.net}"}
             for r in geo if r.layer in MAGIC2OLA and r.net]
    fingers, dummies, diff, active, rinfo = [], [], [], [], []
    for k, p in enumerate(placed):
        r, info = p["row"], p["info"]
        yd0, yd1 = info["yd"]
        yc = um(p["dy"] + (yd0 + yd1) / 2)
        xs_real = []
        for j, f in enumerate(info["fingers"]):
            dum = f["dev"] == "DUM"
            name = f["dev"]
            if dum:
                name = f"XD_{cname}_{len(dummies)}"
                dummies.append({"name": name, "type": "mos", "nets": [f["d"], f["g"], f["s"], body], "model": r["model"], "w": r["w"], "l": r["l"]})
            else:
                xs_real.append(um(f["x"] + p["x"]))
            fingers.append({"dev": name, "row": k, "k": j, "x": um(f["x"] + p["x"]), "y": yc, "dummy": dum, "w": r["w"], "l": r["l"], "comp": cname})
        pitch = um(info["pitch"])
        for rc in cell.rects:
            if rc.layer == FLAVORS[r["model"]]["diff"] and p["dy"] + yd0 == rc.y0 and p["dy"] + yd1 == rc.y1:
                diff.append(box(rc))
        if xs_real:
            active.append((round(min(xs_real) - pitch / 2, 3), um(p["dy"] + yd0), round(max(xs_real) + pitch / 2, 3), um(p["dy"] + yd1)))
        rinfo.append({"row": k, "w": r["w"], "l": r["l"], "pitch": pitch, "tokens": list(r["tokens"]), "y0": um(p["bbox"][1]), "y1": um(p["bbox"][3]),
                      "flipped": False})
    bb = cell.bbox()
    return {"shapes": shapes, "bars": out_bars, "extra": extra, "fingers": fingers, "dummies": dummies, "diff_boxes": diff, "active_boxes": active,
            "rows": rinfo, "bbox": (um(bb[0]), um(bb[1]), um(bb[2]), um(bb[3])), "routed_on": [RLAYERS[i] for i in range(used_layers)],
            "ring": bool(ring), "rings_drawn": ([ring] if ring else []) + list(rings or ()), "symmetry": (sym[0] if sym else None), "wired_symmetric": routed_sym}
