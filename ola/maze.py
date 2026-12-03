"""Last-resort router: joins two pieces of one net by a shortest path on met2 / met3 / met4 around everything in the way.

The bus router (Toolbox.auto_route) gives every net one met3 column and pulls the net's met2 tracks out to it. A track that is
boxed in by the tracks of a neighbouring component, a capacitor unit whose stub cannot reach the column, a pin whose only
terminal lies behind another component: such a net stays open, and a model that is asked to close it by hand often cannot
either (seen 2026-11-29: 10 blocks of four DAC / ADC designs ended that way). This module closes them without a model:

    close_net(eng, net)      join the pieces of the net until one is left
    join(eng, net, src, dst) one path from the piece `src` to any shape of `dst`

Method: a grid of 0.1 um over the layout; per layer the nodes where a wire of the routing width keeps the spacing to every
shape of another net (and leaves no notch next to a shape of its own net); A* with a cost per step, per bend and per via.
The path is drawn with Engine.route(extend=False), which checks every wire again and places the vias; a path the engine
refuses is banned and the search repeated. Nothing here knows a circuit type."""
import heapq
import json
import time

import numpy as np

from .engine import LAYERS, VIAS, EngineError, overlap, touches, sn

P = 0.1                                                  # grid pitch, um
RL = ("met2", "met3", "met4")                            # routing layers, bottom to top
WIDTH = {"met2": 0.30, "met3": 0.40, "met4": 0.40}       # every wire overlaps a via box (0.28 / 0.32) completely
WHOLE_MAX_UM2 = 90000.0                                   # up to this area a search may take the whole layout as its last window
MAX_W = 2.0                                              # widest wire this router draws (wider paths are current straps: strap_net)
STEP, BEND, VIA = 1.0, 3.0, 25.0                         # cost of 0.1 um, of a corner, of a layer change
EPS = 1e-6
OWN_PAD = 0.05                                           # how far a via pad may stand out past the shape it lands on


def islands(eng, net):
    """The metal pieces of a net (same grouping as Engine.connectivity): [{"shapes": [...], "terms": [terminal ids]}],
    pieces with terminals first, the largest first."""
    el = [s for s in eng.tagged() if s["net"] == net and s["kind"] != "viapad"]
    vias = [v for v in eng.s["vias"] if v["net"] == net]
    n = len(el)
    par = list(range(n + len(vias)))

    def find(i):
        while par[i] != i:
            par[i] = par[par[i]]
            i = par[i]
        return i

    groups = {}
    for i, a in enumerate(el):
        if a.get("group"):
            if a["group"] in groups:
                par[find(i)] = find(groups[a["group"]])
            groups[a["group"]] = i
        for j in range(i):
            b = el[j]
            if a["layer"] == b["layer"] and touches(a["rect"], b["rect"]):
                par[find(i)] = find(j)
    for k, v in enumerate(vias):
        for i, a in enumerate(el):
            if a["layer"] in (v["lo"], v["hi"]) and overlap(a["rect"], tuple(v["box"])):
                par[find(n + k)] = find(i)
    isl = {}
    for i, a in enumerate(el):
        isl.setdefault(find(i), []).append(a)
    out = [{"shapes": v, "terms": sorted(a["id"] for a in v if a["kind"] == "term")} for v in isl.values()]
    out.sort(key=lambda p: (not p["terms"], -len(p["terms"]), -len(p["shapes"])))
    return out


def _windows(eng, src, dst):
    """Where to search for a path between the piece `src` and the shapes `dst`. A layout up to 150 um square: everywhere (None).
    A larger one (the top level of a hierarchical design): first the area around the two shapes that are nearest to each other,
    grown by 20 um, then by 60 um. A grid over a whole top level would be 20 million nodes per layer, built again for every
    attempt, and the search gave up at its node limit before it arrived (2026-11-29). A layout up to WHOLE_MAX_UM2 gets the
    whole layout as a last stage: the only way between two pieces can lead round a component that spans the layout (a
    capacitor as wide as the layout between an amplifier and the output pin, 217 x 122 um: the way round it lies 100 um
    outside the 60 um window, and the net stayed open after seven attempts of 15 minutes; 2026-12-02)."""
    bb = eng.layout_bbox()
    if (bb[2] - bb[0]) * (bb[3] - bb[1]) <= 150.0 * 150.0:
        return [None]
    ok = lambda sh: sh["kind"] not in ("plate", "viapad") and sh["layer"] in LAYERS
    a_, b_ = [sh for sh in src if ok(sh)] or list(src), [sh for sh in dst if ok(sh)] or list(dst)
    if len(a_) * len(b_) > 400000:                           # a supply with thousands of shapes: every k-th of the rest
        b_ = b_[::max(1, len(a_) * len(b_) // 400000)]
    best = None
    for p in a_:
        r = p["rect"]
        for q in b_:
            t = q["rect"]
            d = max(t[0] - r[2], r[0] - t[2], 0.0) + max(t[1] - r[3], r[1] - t[3], 0.0)
            if best is None or d < best[0]:
                best = (d, r, t)
    if best is None:
        return [None]
    _, r, t = best
    # of a long shape (a pin column over the whole block height, a trunk) only the part next to the other shape counts
    def near(u, v):
        return (max(u[0], min(u[2], v[0]) ), max(u[1], min(u[3], v[1])), min(u[2], max(u[0], v[2])), min(u[3], max(u[1], v[3])))
    r2, t2 = near(r, t), near(t, r)
    box = (min(r2[0], t2[0]), min(r2[1], t2[1]), max(r2[2], t2[2]), max(r2[3], t2[3]))
    wins = [(box[0] - g, box[1] - g, box[2] + g, box[3] + g) for g in (20.0, 60.0)]
    if (bb[2] - bb[0]) * (bb[3] - bb[1]) <= WHOLE_MAX_UM2:
        wins.append(None)
    return wins


class Grid:
    """Where a wire of net `net` may run, per routing layer, and where a via may sit."""

    def __init__(self, eng, net, margin=4.0, keepout=True, caps=True, window=None, avoid=(), allow=None):
        """window (x0, y0, x1, y1): only this part of the layout (a large top level: the area around the two pieces to join).
        The edge of a window is the edge of the world for the search; shapes outside it are not looked at."""
        self.eng, self.net = eng, net
        # the width of this net's wires: what the net was given when it was routed (Engine.net_width), so a net that is routed
        # again by the engine comes back as wide as it was; every clearance below is measured from that width
        nw = getattr(eng, "net_width", lambda n: None)(net)
        self.w = dict(WIDTH)
        if nw:
            self.w.update(met3=max(WIDTH["met3"], min(float(nw), MAX_W)), met4=max(WIDTH["met4"], min(float(nw), MAX_W)),
                          met2=max(WIDTH["met2"], min(float(nw), 0.6)))
        bb = eng.layout_bbox()
        lo, hi = [bb[0] - margin, bb[1] - margin], [bb[2] + margin, bb[3] + margin]
        if window is not None:
            lo, hi = [max(lo[0], window[0]), max(lo[1], window[1])], [min(hi[0], window[2]), min(hi[1], window[3])]
        self.x0, self.y0 = sn(round(lo[0] / P) * P), sn(round(lo[1] / P) * P)       # nodes on the same 0.1 um raster for every window
        self.nx, self.ny = int(round((hi[0] - self.x0) / P)) + 1, int(round((hi[1] - self.y0) / P)) + 1
        wx0, wy0, wx1, wy1 = self.x0 - 3.0, self.y0 - 3.0, self.x0 + self.nx * P + 3.0, self.y0 + self.ny * P + 3.0
        off = lambda r: r[2] < wx0 or r[0] > wx1 or r[3] < wy0 or r[1] > wy1          # too far outside to matter
        self.blk = {L: np.zeros((self.nx, self.ny), dtype=bool) for L in RL}
        self.vblk = {k: np.zeros((self.nx, self.ny), dtype=bool) for k in VIAS if k[0] in RL and k[1] in RL}
        shapes = [sh for sh in eng.tagged() if not off(sh["rect"])]
        for sh in shapes:
            L = sh["layer"]
            if L not in RL:
                continue
            r, hw = sh["rect"], self.w[L] / 2
            wide = min(r[2] - r[0], r[3] - r[1]) > 3.0
            need = max(LAYERS[L]["wide_space"] if wide else LAYERS[L]["space"], sh.get("space", 0.0))
            if sh["net"] != net or sh["id"] in avoid:        # avoid: metal of the own net that must not be touched on the way
                self._mark(self.blk[L], r, need + hw - 0.004)    # (a sense wire and the current strap it must reach only at the pin)
            else:                                            # own net: on it or clear of it, never a notch beside it
                # OWN_PAD: a via that lands near the end of the shape has a pad that stands out up to 0.04 um past the shape; the
                # wire that arrives beside it must keep the spacing to that pad too (met3.2 / met2.2 seen at a top level)
                i0, i1, j0, j1 = self._span(r, need + hw + OWN_PAD - 0.004)
                if i0 <= i1 and j0 <= j1:                    # the ring around the shape, as a small array of its own
                    ring = np.ones((i1 - i0 + 1, j1 - j0 + 1), dtype=bool)
                    a0, a1, b0, b1 = self._span(r, hw + 0.004)
                    if a0 <= a1 and b0 <= b1:
                        ring[a0 - i0:a1 - i0 + 1, b0 - j0:b1 - j0 + 1] = False
                    self.blk[L][i0:i1 + 1, j0:j1 + 1] |= ring
        if allow is not None:                                # the one place where the avoided metal may be joined
            aL, ar = allow
            if aL in self.blk:
                hw = self.w[aL] / 2
                if ar[2] - ar[0] > 2 * hw + 0.01 and ar[3] - ar[1] > 2 * hw + 0.01:
                    self._mark(self.blk[aL], (ar[0] + hw, ar[1] + hw, ar[2] - hw, ar[3] - hw), 0.0, value=False)
                for vb in self.vblk.values():                # ... and it is joined on its own layer, by touching, not by a via
                    self._mark(vb, ar, 1.0)
        if keepout:                                          # matched devices: no met3 / met4 over their active area;
            for k in (eng.keepouts(net=net) if keepout == "own" else eng.keepouts()):    # "own": the net's own components are free
                for L in ("met3", "met4"):
                    self._mark(self.blk[L], k, self.w[L] / 2)
        if caps:                                             # among the plates, tabs and vias of a capacitor array only met2 is free
            for g in eng.placed_all().values():
                if g["kind"] == "cap":
                    for L in ("met3", "met4"):
                        self._mark(self.blk[L], g["bbox"], 0.4 + self.w[L] / 2)
        gen = [(layer, b) for layer, b in eng.gen_vias() if not off(b)]
        for key, vd in VIAS.items():
            if key not in self.vblk:
                continue
            need = {"via2": 0.12, "via3": 0.08}.get(vd["name"], 0.1) + vd["box"] / 2 + 0.03
            for v in eng.s["vias"]:
                if v["type"] == vd["name"] and not off(v["box"]):
                    self._mark(self.vblk[key], v["box"], need)
            for layer, b in gen:
                if layer == vd["magic"]:
                    self._mark(self.vblk[key], b, need)
            # the pad on the lower layer is longer than the wire is wide along the lower wire (device tracks lie flat: along x) and
            # as wide as the via box across it; a pad the engine still refuses is banned and the search repeated
            px, py = vd["box"] / 2 + vd["lo_all"] + vd["lo_ext"], vd["box"] / 2 + vd["lo_all"]
            sp = LAYERS[key[0]]["space"] - 0.004
            for sh in shapes:
                if sh["layer"] == key[0] and sh["net"] != net:
                    r = sh["rect"]
                    self._mark(self.vblk[key], (r[0] - (px - py), r[1], r[2] + (px - py), r[3]), sp + py)

    def ij(self, x, y):
        return int(round((x - self.x0) / P)), int(round((y - self.y0) / P))

    def xy(self, i, j):
        return sn(self.x0 + i * P), sn(self.y0 + j * P)

    def _span(self, r, d):
        """Index ranges of the nodes inside rect r grown by d (d may be negative)."""
        i0 = int(np.ceil((r[0] - d - self.x0) / P - EPS))
        i1 = int(np.floor((r[2] + d - self.x0) / P + EPS))
        j0 = int(np.ceil((r[1] - d - self.y0) / P - EPS))
        j1 = int(np.floor((r[3] + d - self.y0) / P + EPS))
        return max(i0, 0), min(i1, self.nx - 1), max(j0, 0), min(j1, self.ny - 1)

    def _mark(self, arr, r, d, value=True):
        i0, i1, j0, j1 = self._span(r, d)
        if i0 <= i1 and j0 <= j1:
            arr[i0:i1 + 1, j0:j1 + 1] = value

    def ends(self, shapes, banned=()):
        """Nodes from which a wire is joined to one of `shapes`: {(layer index, i, j): entry cost}. On the shape's own layer the
        wire overlaps it; one layer above or below, a via joins them (the wire must cover a whole via box on the shape)."""
        out = {}
        for sh in shapes:
            if sh["kind"] in ("plate", "viapad") or sh["layer"] not in LAYERS:
                continue
            r = sh["rect"]
            for li, L in enumerate(RL):
                d = abs(LAYERS[L]["i"] - LAYERS[sh["layer"]]["i"])
                if d == 0:
                    # the wire lies on the shape: its centre inside it (shapes sit on the 5 nm grid, the nodes on 0.1 um, so on
                    # a thin track the wire may stand out a few hundredths: same net, one piece of metal)
                    hw = self.w[L] / 2
                    sx, sy = max(0.0, min(hw, (r[2] - r[0]) / 2 - 0.051)), max(0.0, min(hw, (r[3] - r[1]) / 2 - 0.051))
                    i0, i1, j0, j1 = self._span((r[0] + sx, r[1] + sy, r[2] - sx, r[3] - sy), 0.0)
                    cost, vb = 0.0, None
                elif d == 1:
                    key = (RL[min(li, RL.index(sh["layer"]))], RL[max(li, RL.index(sh["layer"]))]) if sh["layer"] in RL else None
                    if key is None or key not in self.vblk:
                        continue
                    box = VIAS[key]["box"]
                    if r[2] - r[0] < box - 0.021 or r[3] - r[1] < box - 0.021:
                        continue
                    # Engine._auto_vias puts the via in the middle of what wire and shape share, which must hold a via box
                    sh_ = max(0.0, box - 0.02 - self.w[L] / 2)
                    i0, i1, j0, j1 = self._span((r[0] + sh_, r[1] + sh_, r[2] - sh_, r[3] - sh_), 0.0)
                    cost, vb = VIA, self.vblk[key]
                else:
                    continue
                for i in range(i0, i1 + 1):
                    for j in range(j0, j1 + 1):
                        if self.blk[L][i, j] or (vb is not None and vb[i, j]) or (li, i, j) in banned:
                            continue
                        if cost < out.get((li, i, j), 1e18):
                            out[(li, i, j)] = cost
        return out


def search(grid, starts, goals, max_expand=900000, deadline=None):
    """A* from any start node to any goal node. -> list of (layer index, i, j) or None."""
    if not starts or not goals:
        return None
    nx, ny = grid.nx, grid.ny
    blk = [grid.blk[L] for L in RL]
    vb = [grid.vblk.get((RL[k], RL[k + 1])) for k in range(len(RL) - 1)]
    gi0, gi1 = min(g[1] for g in goals), max(g[1] for g in goals)
    gj0, gj1 = min(g[2] for g in goals), max(g[2] for g in goals)

    def h(i, j):
        return (max(gi0 - i, i - gi1, 0) + max(gj0 - j, j - gj1, 0)) * STEP

    best, came, heap = {}, {}, []
    for (l, i, j), c in starts.items():
        best[(l, i, j)] = c
        heapq.heappush(heap, (c + h(i, j), c, l, i, j, -1))
    n = 0
    while heap:
        f, c, l, i, j, dr = heapq.heappop(heap)
        node = (l, i, j)
        if c > best.get(node, 1e18) + EPS:
            continue
        if node in goals:
            path = [node]
            while path[-1] in came:
                path.append(came[path[-1]])
            return path[::-1]
        n += 1
        if n > max_expand or (deadline and n % 5000 == 0 and time.time() > deadline):
            return None
        b = blk[l]
        for k, (di, dj) in enumerate(((1, 0), (-1, 0), (0, 1), (0, -1))):
            a, e = i + di, j + dj
            if a < 0 or e < 0 or a >= nx or e >= ny or b[a, e]:
                continue
            c2 = c + STEP + (BEND if dr not in (-1, k) else 0.0)
            if c2 < best.get((l, a, e), 1e18) - EPS:
                best[(l, a, e)] = c2
                came[(l, a, e)] = node
                heapq.heappush(heap, (c2 + h(a, e), c2, l, a, e, k))
        for l2 in (l - 1, l + 1):
            if l2 < 0 or l2 >= len(RL) or blk[l2][i, j] or vb[min(l, l2)][i, j]:
                continue
            c2 = c + VIA + goals.get((l2, i, j), 0.0) * 0.0
            if c2 < best.get((l2, i, j), 1e18) - EPS:
                best[(l2, i, j)] = c2
                came[(l2, i, j)] = node
                heapq.heappush(heap, (c2 + h(i, j), c2, l2, i, j, -1))
    return None


def _runs(path):
    """Split a node path into runs on one layer: [(layer index, [(i, j), ...corner points])]."""
    runs = []
    for l, i, j in path:
        if runs and runs[-1][0] == l:
            runs[-1][1].append((i, j))
        else:
            runs.append((l, [(i, j)]))
    out = []
    for l, pts in runs:
        keep = [pts[0]]
        for a, b, c in zip(pts, pts[1:], pts[2:]):
            if (b[0] - a[0], b[1] - a[1]) != (c[0] - b[0], c[1] - b[1]):
                keep.append(b)
        if len(pts) > 1:
            keep.append(pts[-1])
        out.append((l, keep, pts))
    return out


def _state(eng):
    return json.loads(json.dumps({k: eng.s.get(k) for k in ("wires", "vias", "pins", "next_id")}))


def _restore(eng, st):
    for k, v in st.items():
        eng.s[k] = json.loads(json.dumps(v))
    eng.store.version += 1


def _piece_of(eng, net, ids):
    """The piece of the net that holds any of the shape ids."""
    for p in islands(eng, net):
        if any(s["id"] in ids for s in p["shapes"]):
            return p
    return None


def join(eng, net, src, dst, tries=10, seconds=40.0, keepout=True, avoid=(), allow=None, max_expand=None):
    """One path from the piece `src` ({"shapes": [...]}) to any shape of the list `dst`. -> {"ok", "routes", "length_um", "vias",
    "layers"} or {"ok": False, "why"}. The layout is unchanged when it fails."""
    t_end = time.time() + seconds
    banned, why = set(), "no free path on met2 / met3 / met4"
    src_ids, dst_ids = {s["id"] for s in src["shapes"]}, {s["id"] for s in dst}
    wins = _windows(eng, src["shapes"], dst)
    # keep-out of matched devices, strictest first: no matched device crossed at all; then only the matched components the net
    # belongs to (its own devices: RT-06 asks for equal cover there); last resort none. eng.route_over_own (set by the step that
    # shortens long nets) starts at the second level, so the shortest way over the net's own component is found first.
    levels = (("own", False) if getattr(eng, "route_over_own", False) else (True, "own", False)) if keepout else (False,)
    stages = [(w, k, True) for w in wins for k in levels]
    last = wins[0]
    for win, keep_out, caps in stages:
        if win is not last:
            banned, last = set(), win                        # node indices belong to one window
        for _ in range(tries):
            if time.time() > t_end:
                return {"ok": False, "why": why + " (time limit)"}
            grid = Grid(eng, net, keepout=keep_out, caps=caps, window=win, avoid=avoid, allow=allow)
            stage = (keep_out, caps)
            for l, i, j in banned:
                grid.blk[RL[l]][max(i - 1, 0):i + 2, max(j - 1, 0):j + 2] = True
            starts, goals = grid.ends(src["shapes"], banned), grid.ends(dst, banned)
            if not starts:
                why = "no place to leave the piece from: every spot on it is too close to another net"
                if win is None or win is wins[-1]:
                    return {"ok": False, "why": why}
                break
            if not goals:
                why = "no place to arrive at on the rest of the net: every spot is too close to another net"
                if win is None or win is wins[-1]:
                    return {"ok": False, "why": why}
                break
            path = search(grid, starts, goals, max_expand=max_expand or (900000 if win is None and len(wins) == 1 else 2000000), deadline=t_end)
            if path is None:
                break                                        # nothing more to find with this grid: next stage
            keep = _state(eng)
            rids, bad = [], None
            try:
                for l, corners, pts in _runs(path):
                    L = RL[l]
                    xy = [list(grid.xy(i, j)) for i, j in corners]
                    if len(xy) == 1:                         # a lone node between two vias: a short patch, upright or lying
                        x, y = xy[0]
                        info = None
                        for a, b in (([x, sn(y - 0.1)], [x, sn(y + 0.1)]), ([sn(x - 0.1), y], [sn(x + 0.1), y])):
                            try:
                                info = eng.route(net, L, [a, b], grid.w[L], extend=False)
                                break
                            except EngineError as e:
                                err = e
                        if info is None:
                            raise err
                    else:
                        info = eng.route(net, L, xy, grid.w[L], extend=False)
                    rids.append(info["route"])
            except EngineError as e:
                bad, why = [(l, i, j) for i, j in pts], str(e)[:200]
            if bad is None:
                p = _piece_of(eng, net, src_ids)
                if p and any(s["id"] in dst_ids for s in p["shapes"]):
                    ln = round(sum(abs(a[1] - b[1]) + abs(a[2] - b[2]) for a, b in zip(path, path[1:]) if a[0] == b[0]) * P, 2)
                    return {"ok": True, "routes": rids, "length_um": ln, "vias": sum(1 for a, b in zip(path, path[1:]) if a[0] != b[0]),
                            "layers": sorted({RL[n_[0]] for n_ in path}), "over_matched_devices": not stage[0]}
                # drawn, but a via was refused somewhere: ban the two ends and every layer change, then search again
                why = "a via of the path was refused (too close to another via or pad)"
                bad = [path[0], path[-1]] + [n_ for a, b in zip(path, path[1:]) if a[0] != b[0] for n_ in (a, b)]
            _restore(eng, keep)
            banned.update(bad)
    return {"ok": False, "why": why}


def close_net(eng, net, seconds=60.0):
    """Join the pieces of `net` until one is left. Wires that hang on no terminal are removed first (they connect nothing).
    -> {"net", "connected", "joined": [...], "removed_floating": [...], "why"}"""
    t_end = time.time() + seconds
    out = {"net": net, "joined": [], "removed_floating": []}
    con = eng.connectivity(net)
    for rid in con["dangling_routes"]:
        try:
            eng.delete_route(rid)
            out["removed_floating"].append(rid)
        except EngineError:
            pass
    failed = set()
    while time.time() < t_end:
        pieces = [p for p in islands(eng, net) if p["terms"]]
        if len(pieces) <= 1:
            break
        todo = [p for p in pieces if tuple(p["terms"]) not in failed]
        if not todo:
            break
        src = min(todo, key=lambda p: (len(p["shapes"]), p["terms"]))        # the small piece looks for the rest
        dst = [s for p in pieces if p is not src for s in p["shapes"]]
        r = join(eng, net, src, dst, seconds=max(5.0, min(40.0, t_end - time.time())))
        if r["ok"]:
            out["joined"].append({k: r[k] for k in ("routes", "length_um", "vias", "layers", "over_matched_devices")} | {"piece": src["terms"][:3]})
        else:
            failed.add(tuple(src["terms"]))
            out.setdefault("why", f"{src['terms'][0]}: {r['why']}")
    out["connected"] = eng.connectivity(net)["connected"]
    return out
