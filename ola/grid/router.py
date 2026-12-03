# Taken over on 2026-11-29 from claude_results/non-skills/flow (grid router); only the import of the sibling module was changed.
# See ola/grid/cell.py for how the engine uses it.
"""Grid maze router (met1..met4) with negotiated congestion (PathFinder).

Grid: met1 / met2 nodes every G (0.46 um), met3 / met4 nodes every 2G. Pad and wire sizes are chosen so that
two different nets on adjacent nodes are always DRC-legal; fixed geometry (devices, plates, keep-outs) is
turned into per-node and per-edge permissions:  -1 any net, -2 no net, k >= 0 only net k.
"""
import heapq, math, time
import numpy as np
from .geom import G, Rect

LAYERS = ["metal1", "metal2", "metal3", "metal4"]
SP = [28, 28, 60, 60]                       # min spacing per layer (units)
SP_WIDE = [56, 56, 80, 80]                  # spacing to wide (> 3 um) metal (met3.3d / met4.5b style)
FP = [(32, 26), (37, 32), (60, 40), (40, 60)]   # node footprint half sizes (x, y): largest pad on that layer
WW = [40, 40, 60, 60]                       # wire width
STEP = [1, 1, 2, 2]
PREF = ["h", "v", "h", "v"]
COST_PREF = [1.6, 1.0, 0.8, 0.8]
COST_NONPREF = [3.0, 2.2, 2.0, 2.0]
VIA_COST = [3.0, 3.0, 3.0]
# via geometry: (cut half, lower pad half (x, y), upper pad half (x, y))
VIA = [("via1", 26, (32, 26), (26, 32)),
       ("via2", 28, (37, 28), (60, 40)),
       ("via3", 32, (60, 40), (40, 60))]
ALL, NONE = -1, -2


class RouteError(Exception):
    pass


def regularize(rects, layers=4):
    """Extend pin shapes whose edge lies in the danger zone of a grid line (a pad there would be closer than the
    spacing rule without a wire overlapping the shape): the edge is moved out to cover that line's wire box,
    if that keeps the spacing to every other-net shape on the layer."""
    by = {}
    for r in rects:
        if r.layer in LAYERS[:layers]:
            by.setdefault(r.layer, []).append(r)
    nfix = 0
    for lay, rs in by.items():
        L = LAYERS.index(lay)
        st = STEP[L] * G
        w = WW[L] // 2
        hx, hy = FP[L]
        s = SP[L]
        # coarse bins for neighbour search
        B = 2000
        bins = {}
        for i, r in enumerate(rs):
            for bx in range(r.x0 // B, r.x1 // B + 1):
                for by_ in range(r.y0 // B, r.y1 // B + 1):
                    bins.setdefault((bx, by_), []).append(i)

        def conflict(r, x0, y0, x1, y1):
            ss = set()
            for bx in range((x0 - 200) // B, (x1 + 200) // B + 1):
                for by_ in range((y0 - 200) // B, (y1 + 200) // B + 1):
                    ss.update(bins.get((bx, by_), []))
            for i in ss:
                o = rs[i]
                if o is r or (o.net == r.net and o.net is not None):
                    continue
                sp = SP_WIDE[L] if ((o.x1 - o.x0) > 600 and (o.y1 - o.y0) > 600) else s
                if x0 - sp < o.x1 and o.x0 < x1 + sp and y0 - sp < o.y1 and o.y0 < y1 + sp:
                    return True
            return False
        for r in rs:
            if r.net is None or r.net.startswith("!"):
                continue
            for side in ("x0", "x1", "y0", "y1"):
                e = getattr(r, side)
                hp = hx if side[0] == "x" else hy
                sp = SP_WIDE[L] if ((r.x1 - r.x0) > 600 and (r.y1 - r.y0) > 600) else s
                if side.endswith("0"):
                    line = int(math.floor((e - 1) / st)) * st      # nearest grid line below / left of the edge
                    gap = e - (line + hp)                        # pad edge to shape edge
                    if 0 <= e - (line + w) and gap < sp:         # wire does not reach, pad too close
                        ne = line - w
                    else:
                        continue
                else:
                    line = int(math.ceil((e + 1) / st)) * st
                    gap = (line - hp) - e
                    if 0 <= (line - w) - e and gap < sp:
                        ne = line + w
                    else:
                        continue
                box = [r.x0, r.y0, r.x1, r.y1]
                box[("x0", "y0", "x1", "y1").index(side)] = ne
                if not conflict(r, *box):
                    setattr(r, side, ne)
                    nfix += 1
    return nfix


class Router:
    def __init__(self, rects, margin=4, layers=4, bbox=None):
        self.NL = layers
        self.nreg = regularize(rects, layers)
        rr = [r for r in rects if r.layer in LAYERS[:layers] or r.layer.startswith("novia") or r.layer in ("via1", "via2", "via3")]
        if bbox is None:
            xs0 = min(r.x0 for r in rr); ys0 = min(r.y0 for r in rr)
            xs1 = max(r.x1 for r in rr); ys1 = max(r.y1 for r in rr)
        else:
            xs0, ys0, xs1, ys1 = bbox
        self.ix0 = int(math.floor(xs0 / (2 * G))) * 2 - margin * 2
        self.iy0 = int(math.floor(ys0 / (2 * G))) * 2 - margin * 2
        self.ix1 = int(math.ceil(xs1 / (2 * G))) * 2 + margin * 2
        self.iy1 = int(math.ceil(ys1 / (2 * G))) * 2 + margin * 2
        self.NX = self.ix1 - self.ix0 + 1
        self.NY = self.iy1 - self.iy0 + 1
        NX, NY = self.NX, self.NY
        self.nodes = [np.full((NY, NX), ALL, dtype=np.int32) for _ in range(layers)]
        self.eh = [np.full((NY, NX), ALL, dtype=np.int32) for _ in range(layers)]   # edge (ix,iy)->(ix+step,iy)
        self.ev = [np.full((NY, NX), ALL, dtype=np.int32) for _ in range(layers)]
        self.vias = [np.full((NY, NX), ALL, dtype=np.int32) for _ in range(layers - 1)]
        for L in (2, 3):
            if L < layers:
                m = np.ones((NY, NX), bool)
                m[(np.arange(NY) + self.iy0) % 2 == 0, :] = False
                m2 = np.ones((NY, NX), bool)
                m2[:, (np.arange(NX) + self.ix0) % 2 == 0] = False
                bad = m | m2
                self.nodes[L][bad] = NONE
                self.eh[L][bad] = NONE
                self.ev[L][bad] = NONE
        for L in (1, 2):                      # via2 / via3 only on the coarse grid
            if L < layers - 1:
                bad = (self.nodes[2] == NONE)
                self.vias[L][bad] = NONE
        # the grid edge: block the outermost ring so wires stay inside the bbox
        self.netid = {}
        self.netname = []
        self.term_rects = {}
        self.via_rects = {}
        for r in rr:
            self._mark(r)

    # ------------------------------------------------------------------ permissions
    def nid(self, net):
        if net not in self.netid:
            self.netid[net] = len(self.netname)
            self.netname.append(net)
        return self.netid[net]

    def _rng(self, lo, hi, step, base):
        """index range i (multiples of step relative to grid origin) with lo < i*G < hi."""
        a = int(math.floor(lo / G)) + 1
        b = int(math.ceil(hi / G)) - 1
        return a, b

    @staticmethod
    def _combine(arr, sl, val):
        """arr[sl] &= val with semantics ALL & k = k, k & k = k, k & j = NONE, NONE & x = NONE."""
        sub = arr[sl]
        if val == NONE:
            sub[:] = NONE
            return
        m_all = sub == ALL
        m_other = (sub != val) & (sub != ALL)
        sub[m_all] = val
        sub[m_other] = NONE

    def _box_nodes(self, x0, y0, x1, y1, hx, hy):
        """slices of nodes whose footprint (half hx, hy) intersects (strictly) box."""
        a = int(math.floor((x0 - hx) / G)) + 1
        b = int(math.ceil((x1 + hx) / G)) - 1
        c = int(math.floor((y0 - hy) / G)) + 1
        d = int(math.ceil((y1 + hy) / G)) - 1
        a = max(a, self.ix0); b = min(b, self.ix1)
        c = max(c, self.iy0); d = min(d, self.iy1)
        if a > b or c > d:
            return None
        return (slice(c - self.iy0, d - self.iy0 + 1), slice(a - self.ix0, b - self.ix0 + 1))

    def _mark(self, r):
        if r.layer in ("via1", "via2", "via3"):
            if r.net is not None and not r.net.startswith("!"):
                self.via_rects.setdefault(r.net, []).append(r)
            L = int(r.layer[-1]) - 1
            if L >= self.NL - 1:
                return
            sp = {0: 12, 1: 24, 2: 16}[L] + 2
            hx = VIA[L][1]
            sl = self._box_nodes(r.x0 - sp, r.y0 - sp, r.x1 + sp, r.y1 + sp, hx, hx)
            if sl:
                self.vias[L][sl] = NONE
            return
        if r.layer.startswith("novia"):
            L = int(r.layer[-1]) - 1          # novia2 -> via between met2/met3 (index 1)
            if L >= self.NL - 1:
                return
            hx = VIA[L][1]
            sl = self._box_nodes(r.x0, r.y0, r.x1, r.y1, hx, hx)
            if sl:
                self.vias[L][sl] = NONE
            return
        L = LAYERS.index(r.layer)
        wide = (r.x1 - r.x0) > 600 and (r.y1 - r.y0) > 600
        s = SP_WIDE[L] if wide else SP[L]
        keep = r.net is not None and r.net.startswith("!")
        k = NONE if r.net is None else self.nid(r.net[1:] if keep else r.net)
        if not keep and r.net is not None:
            self.term_rects.setdefault(r.net, []).append(r)
        hx, hy = FP[L]
        w = WW[L] // 2
        # nodes: pad footprint near the shape -> NONE (any net); wire box overlapping cleanly -> own net
        near = self._box_nodes(r.x0 - s, r.y0 - s, r.x1 + s, r.y1 + s, hx, hy)
        over = self._box_nodes(r.x0, r.y0, r.x1, r.y1, w, w)
        if near:
            if keep:
                self._combine(self.nodes[L], near, k)
            else:
                sub = self.nodes[L][near].copy()
                self._combine(self.nodes[L], near, NONE)
                if over and k != NONE:
                    o = (slice(over[0].start - near[0].start, over[0].stop - near[0].start),
                         slice(over[1].start - near[1].start, over[1].stop - near[1].start))
                    sv = sub[o]
                    res = np.where(sv == ALL, k, np.where(sv == k, k, NONE))
                    clean = self._clean(r, over, w, w, w, w, 0, 0) & self._clean(r, over, hx, hy, hx, hy, 0, 0)
                    res = np.where(clean, res, NONE)
                    self.nodes[L][over] = res
        # edges: horizontal wire box from node centre to centre+step*G, half width w
        st = STEP[L] * G
        for arr, ex, ey in ((self.eh[L], st, 0), (self.ev[L], 0, st)):
            # an edge starting at node n covers [x-w, x+ex+w] x [y-w, y+ey+w]
            # near: intersects r inflated by s ; over: intersects r
            nr = self._edge_nodes(r.x0 - s, r.y0 - s, r.x1 + s, r.y1 + s, w, ex, ey)
            ov = self._edge_nodes(r.x0, r.y0, r.x1, r.y1, w, ex, ey)
            if nr:
                if keep:
                    self._combine(arr, nr, NONE)          # no wires inside keep-outs (vias only)
                else:
                    sub = arr[nr].copy()
                    self._combine(arr, nr, NONE)
                    if ov and k != NONE:
                        o = (slice(ov[0].start - nr[0].start, ov[0].stop - nr[0].start),
                             slice(ov[1].start - nr[1].start, ov[1].stop - nr[1].start))
                        sv = sub[o]
                        res = np.where(sv == ALL, k, np.where(sv == k, k, NONE))
                        clean = self._clean(r, ov, w, w, w + ex, w + ey, ex, ey)
                        arr[ov] = np.where(clean, res, NONE)

    def _clean(self, r, sl, lx, ly, hx, hy, ex, ey):
        """bool array over the node slice: the box [x-lx, x+hx] x [y-ly, y+hy] overlaps rect r 'cleanly' (not both
        axes partial). Partial overlap on both axes (corner overlap) leaves slivers / notches."""
        iys = np.arange(sl[0].start, sl[0].stop) + self.iy0
        ixs = np.arange(sl[1].start, sl[1].stop) + self.ix0
        X = ixs * G
        Y = iys * G
        bx0, bx1 = X - lx, X + hx
        by0, by1 = Y - ly, Y + hy
        px = ~(((bx0 >= r.x0) & (bx1 <= r.x1)) | ((bx0 <= r.x0) & (bx1 >= r.x1)))     # partial in x
        py = ~(((by0 >= r.y0) & (by1 <= r.y1)) | ((by0 <= r.y0) & (by1 >= r.y1)))
        return ~(py[:, None] & px[None, :])

    def _edge_nodes(self, x0, y0, x1, y1, w, ex, ey):
        # edge start node (x, y): box [x-w, x+ex+w] x [y-w, y+ey+w] intersects (x0..x1, y0..y1) strictly
        a = int(math.floor((x0 - ex - w) / G)) + 1
        b = int(math.ceil((x1 + w) / G)) - 1
        c = int(math.floor((y0 - ey - w) / G)) + 1
        d = int(math.ceil((y1 + w) / G)) - 1
        a = max(a, self.ix0); b = min(b, self.ix1)
        c = max(c, self.iy0); d = min(d, self.iy1)
        if a > b or c > d:
            return None
        return (slice(c - self.iy0, d - self.iy0 + 1), slice(a - self.ix0, b - self.ix0 + 1))

    # ------------------------------------------------------------------ terminals
    def terminals(self, net):
        """Connected components of the net's fixed shapes (same-layer touching, or joined by a via of the net),
        each -> list of pin nodes."""
        rs = list(self.term_rects.get(net, [])) + list(self.via_rects.get(net, []))
        n = len(rs)
        par = list(range(n))

        def f(i):
            while par[i] != i:
                par[i] = par[par[i]]
                i = par[i]
            return i
        lid = {"metal1": 1, "metal2": 2, "metal3": 3, "metal4": 4, "via1": 1.5, "via2": 2.5, "via3": 3.5}
        B = 1500
        bins = {}
        for i, r in enumerate(rs):
            for bx in range(r.x0 // B, r.x1 // B + 1):
                for by in range(r.y0 // B, r.y1 // B + 1):
                    bins.setdefault((bx, by), []).append(i)
        for cellb in bins.values():
            for ii in range(len(cellb)):
                a_ = rs[cellb[ii]]
                la = lid[a_.layer]
                for jj in range(ii):
                    b_ = rs[cellb[jj]]
                    lb = lid[b_.layer]
                    if not (la == lb or abs(la - lb) == 0.5):
                        continue
                    if a_.x0 <= b_.x1 and b_.x0 <= a_.x1 and a_.y0 <= b_.y1 and b_.y0 <= a_.y1:
                        if la != lb and (a_.x0 == b_.x1 or b_.x0 == a_.x1 or a_.y0 == b_.y1 or b_.y0 == a_.y1):
                            continue            # via must overlap, not just touch
                        par[f(cellb[ii])] = f(cellb[jj])
        groups = {}
        for i in range(n):
            groups.setdefault(f(i), []).append(rs[i])
        k = self.netid[net]
        terms = []
        for g in groups.values():
            pins = set()
            for r in g:
                if r.layer.startswith("via"):
                    continue
                L = LAYERS.index(r.layer)
                w = WW[L] // 2
                sl = self._box_nodes(r.x0, r.y0, r.x1, r.y1, w, w)
                if not sl:
                    continue
                sub = self.nodes[L][sl]
                ys, xs = np.nonzero(sub == k)
                for y, x in zip(ys, xs):
                    pins.add((L, y + sl[0].start, x + sl[1].start))
            if any(not r.layer.startswith("via") for r in g):
                terms.append(dict(rects=g, pins=pins))
        return terms

    # ------------------------------------------------------------------ search
    def route(self, nets, max_iter=30, log=print, time_limit=1800, order=None):
        """nets: list of net names to route (their fixed shapes define terminals).
        Returns {net: {"edges": set((L, iy, ix, iy2, ix2)), "vias": set((L, iy, ix))}} (array indices)."""
        t0 = time.time()
        NX, NY, NL = self.NX, self.NY, self.NL
        self.occ = np.zeros((NL, NY, NX), dtype=np.int16)
        self.hist = np.zeros((NL, NY, NX), dtype=np.float32)
        info = {}
        for n in nets:
            if n not in self.netid:
                continue
            terms = self.terminals(n)
            empty = [t for t in terms if not t["pins"]]
            if empty:
                bb = [(r.layer, r.x0 * 0.005, r.y0 * 0.005, r.x1 * 0.005, r.y1 * 0.005) for r in empty[0]["rects"]]
                raise RouteError(f"net {n}: terminal without reachable grid node: {bb[:3]}")
            if len(terms) < 2:
                continue
            info[n] = terms
        sol = {}
        pf = 0.5
        mir = getattr(self, "mirror", None)          # (axis index, {net: partner})
        partner_of = {}
        if mir:
            ax, mp = mir
            mp = dict(mp)
            for a, b in list(mp.items()):
                if a == b or a not in mp:
                    continue
                xs_a = [p[2] for t in info.get(a, []) for p in t["pins"]]
                xs_b = [p[2] for t in info.get(b, []) for p in t["pins"]]
                one_side = (xs_a and (max(xs_a) < ax or min(xs_a) > ax)) and (xs_b and (max(xs_b) < ax or min(xs_b) > ax))
                if not one_side:            # cross-coupled pair (terminals on both sides): route without mirroring
                    mp.pop(a, None)
                    mp.pop(b, None)
            self.mirror = (ax, mp)
            mir = self.mirror
            for a, b in mp.items():
                if a in info and b in info and a != b:
                    xa = np.mean([p[2] for t in info[a] for p in t["pins"]])
                    if xa < ax:
                        partner_of[b] = a        # b is generated from a
            for b in partner_of:
                info.pop(b, None)
        self.partner_of = partner_of
        names = sorted(info, key=lambda n: self._bbox_size(info[n])) if order is None else [n for n in order if n in info]
        for it in range(max_iter):
            for n in names:
                if n in sol:
                    self._occupy(sol[n], -1)
                r = self._route_net(n, info[n], pf)
                if r is None:
                    raise RouteError(f"net {n}: no path (iteration {it})")
                if mir and n in self.mirror[1]:
                    r = self._with_mirror(n, r)
                sol[n] = r
                self._occupy(r, +1)
                if time.time() - t0 > time_limit:
                    raise RouteError("router time limit")
            over = int((self.occ > 1).sum())
            log(f"  route iter {it}: overused nodes {over}  ({time.time() - t0:.1f}s)")
            if over == 0:
                if mir:
                    return self._split_mirror(sol)
                return sol
            self.hist[self.occ > 1] += 1.0
            pf *= 1.8
            # re-route every net whose routed bounding box comes near an overused node (standard negotiation:
            # nets that do not touch the conflict may still hold the only escape of a pin)
            bad = np.argwhere(self.occ > 1)
            pad = 6
            allnames = sorted(info, key=lambda n: self._bbox_size(info[n])) if order is None else [n for n in order if n in info]
            sel = []
            for n in allnames:
                ys = [q[1] for q in sol[n]["nodes"]]
                xs = [q[2] for q in sol[n]["nodes"]]
                y0, y1, x0, x1 = min(ys) - pad, max(ys) + pad, min(xs) - pad, max(xs) + pad
                if any(y0 <= b[1] <= y1 and x0 <= b[2] <= x1 for b in bad):
                    sel.append(n)
            # conflicting nets first, in a rotating order so that no net always wins
            conf = [n for n in sel if any(self.occ[L, iy, ix] > 1 for (L, iy, ix) in sol[n]["nodes"])]
            rest = [n for n in sel if n not in conf]
            k = it % max(1, len(conf))
            names = conf[k:] + conf[:k] + rest
        bad = np.argwhere(self.occ > 1)
        who = {}
        for (L, iy, ix) in bad[:5]:
            who[(int(L), int(iy), int(ix))] = [n for n in sol if (L, iy, ix) in sol[n]["nodes"]]
        self.last_sol = sol
        raise RouteError(f"congestion not resolved after {max_iter} iterations: {who}")

    def _mq(self, q):
        ax = self.mirror[0]
        return (q[0], q[1], 2 * ax - q[2])

    def _with_mirror(self, n, r):
        """Add the mirror image of net n's route: for a pair net it is the partner's route (kept under the same
        key with a tag, split at the end), for a self-symmetric net it is added to the net itself."""
        ax, mp = self.mirror
        part = mp.get(n, n)
        me = set()
        for (L, y0, x0, y1, x1) in r["edges"]:
            a, b = 2 * ax - x0, 2 * ax - x1
            me.add((L, y0, min(a, b), y1, max(a, b)))
        mv = {(L, iy, 2 * ax - ix) for (L, iy, ix) in r["vias"]}
        mn = {self._mq(q) for q in r["nodes"]}
        if part == n:
            return dict(edges=r["edges"] | me, vias=r["vias"] | mv, nodes=r["nodes"] | mn)
        return dict(edges=r["edges"], vias=r["vias"], nodes=r["nodes"] | mn, mirror=(part, me, mv, mn),
                    own_nodes=r["nodes"])

    def _split_mirror(self, sol):
        out = {}
        for n, r in sol.items():
            if "mirror" in r:
                part, me, mv, mn = r["mirror"]
                out[n] = dict(edges=r["edges"], vias=r["vias"], nodes=r["own_nodes"])
                out[part] = dict(edges=me, vias=mv, nodes=mn)
            else:
                out[n] = r
        return out

    def _bbox_size(self, terms):
        xs = [p[2] for t in terms for p in t["pins"]]
        ys = [p[1] for t in terms for p in t["pins"]]
        return (max(xs) - min(xs)) + (max(ys) - min(ys))

    def _occupy(self, r, d):
        for (L, iy, ix) in r["nodes"]:
            self.occ[L, iy, ix] += d

    def _route_net(self, net, terms, pf, margin=12):
        k = self.netid[net]
        # bounding window
        xs = [p[2] for t in terms for p in t["pins"]]
        ys = [p[1] for t in terms for p in t["pins"]]
        for m in (margin, margin * 3, 10 ** 6):
            win = (max(0, min(ys) - m), min(self.NY - 1, max(ys) + m), max(0, min(xs) - m), min(self.NX - 1, max(xs) + m))
            r = self._route_in(net, k, terms, pf, win)
            if r is not None:
                return r
        return None

    def _route_in(self, net, k, terms, pf, win):
        y0w, y1w, x0w, x1w = win
        mir = getattr(self, "mirror", None)
        if mir:
            ax, mp = mir
            part = mp.get(net)
            if part is not None:
                k2 = self.netid.get(part, k)
                if part != net:
                    x1w = min(x1w, ax - 1)
                return self._route_in_mirror(net, k, k2, terms, pf, (y0w, y1w, x0w, x1w), ax, part == net)
        # start from the terminal with most pins (usually the big one)
        order = sorted(range(len(terms)), key=lambda i: -len(terms[i]["pins"]))
        tree = set(terms[order[0]]["pins"])
        remaining = [terms[i] for i in order[1:]]
        edges, vias = set(), set()
        nodes_used = set(tree)
        occ, hist = self.occ, self.hist
        nodesA, ehA, evA, viaA = self.nodes, self.eh, self.ev, self.vias
        NL = self.NL
        while remaining:
            targets = {}
            for ti, t in enumerate(remaining):
                for p in t["pins"]:
                    targets[p] = ti
            tx = [p[2] for p in targets]
            ty = [p[1] for p in targets]
            bx0, bx1, by0, by1 = min(tx), max(tx), min(ty), max(ty)

            def h(iy, ix):
                dx = bx0 - ix if ix < bx0 else (ix - bx1 if ix > bx1 else 0)
                dy = by0 - iy if iy < by0 else (iy - by1 if iy > by1 else 0)
                return 0.8 * (dx + dy)
            dist = {}
            prev = {}
            pq = []
            for p in tree:
                dist[p] = 0.0
                heapq.heappush(pq, (h(p[1], p[2]), 0.0, p))
            found = None
            while pq:
                f, g, p = heapq.heappop(pq)
                if g > dist.get(p, 1e18):
                    continue
                if p in targets and p not in tree:
                    found = p
                    break
                L, iy, ix = p
                st = STEP[L]
                nb = []
                # planar moves
                if ix + st <= x1w:
                    e = ehA[L][iy, ix]
                    if e == ALL or e == k:
                        nb.append(((L, iy, ix + st), (COST_PREF if PREF[L] == "h" else COST_NONPREF)[L] * st))
                if ix - st >= x0w:
                    e = ehA[L][iy, ix - st]
                    if e == ALL or e == k:
                        nb.append(((L, iy, ix - st), (COST_PREF if PREF[L] == "h" else COST_NONPREF)[L] * st))
                if iy + st <= y1w:
                    e = evA[L][iy, ix]
                    if e == ALL or e == k:
                        nb.append(((L, iy + st, ix), (COST_PREF if PREF[L] == "v" else COST_NONPREF)[L] * st))
                if iy - st >= y0w:
                    e = evA[L][iy - st, ix]
                    if e == ALL or e == k:
                        nb.append(((L, iy - st, ix), (COST_PREF if PREF[L] == "v" else COST_NONPREF)[L] * st))
                # vias
                if L + 1 < NL:
                    v = viaA[L][iy, ix]
                    if v != NONE:
                        nb.append(((L + 1, iy, ix), VIA_COST[L]))
                if L > 0:
                    v = viaA[L - 1][iy, ix]
                    if v != NONE:
                        nb.append(((L - 1, iy, ix), VIA_COST[L - 1]))
                for q, c in nb:
                    Lq, qy, qx = q
                    a = nodesA[Lq][qy, qx]
                    if not (a == ALL or a == k):
                        continue
                    o = occ[Lq, qy, qx]
                    cost = (c + hist[Lq, qy, qx]) * (1.0 + pf * o) if o > 0 else c + hist[Lq, qy, qx]
                    g2 = g + cost
                    if g2 < dist.get(q, 1e18):
                        dist[q] = g2
                        prev[q] = p
                        heapq.heappush(pq, (g2 + h(qy, qx), g2, q))
            if found is None:
                return None
            # back-trace
            ti = targets[found]
            p = found
            path = [p]
            while p in prev and p not in tree:
                p = prev[p]
                path.append(p)
            for a, b in zip(path[:-1], path[1:]):
                if a[0] != b[0]:
                    vias.add((min(a[0], b[0]), a[1], a[2]))
                else:
                    edges.add((a[0],) + (min(a[1], b[1]), min(a[2], b[2])) + (max(a[1], b[1]), max(a[2], b[2])))
            for q in path:
                nodes_used.add(q)
                tree.add(q)
            t = remaining.pop(ti)
            for q in t["pins"]:
                tree.add(q)
            # terminals touched by the path (same net shapes) are connected too
        return dict(edges=edges, vias=vias, nodes=nodes_used)

    def _route_in_mirror(self, net, k, k2, terms, pf, win, ax, selfsym):
        y0w, y1w, x0w, x1w = win
        order = sorted(range(len(terms)), key=lambda i: -len(terms[i]["pins"]))
        tree = set(p for p in terms[order[0]]["pins"] if x0w <= p[2] <= x1w)
        remaining = [dict(pins={p for p in terms[i]["pins"] if x0w <= p[2] <= x1w}) for i in order[1:]]
        remaining = [t for t in remaining if t["pins"]]
        if not tree:
            return None
        edges, vias = set(), set()
        nodes_used = set(tree)
        occ, hist = self.occ, self.hist
        nodesA, ehA, evA, viaA = self.nodes, self.eh, self.ev, self.vias
        NL = self.NL

        def okn(Lq, qy, qx):
            a = nodesA[Lq][qy, qx]
            if not (a == ALL or a == k):
                return False
            mx = 2 * ax - qx
            if mx < 0 or mx >= self.NX:
                return False
            b = nodesA[Lq][qy, mx]
            return b == ALL or b == k2

        def oke(arr, iy, ix_lo, mx_lo):
            e = arr[iy, ix_lo]
            if not (e == ALL or e == k):
                return False
            if mx_lo < 0 or mx_lo >= self.NX:
                return False
            e2 = arr[iy, mx_lo]
            return e2 == ALL or e2 == k2
        while remaining:
            targets = {}
            for ti, t in enumerate(remaining):
                for p in t["pins"]:
                    targets[p] = ti
            tx = [p[2] for p in targets]
            ty = [p[1] for p in targets]
            bx0, bx1, by0, by1 = min(tx), max(tx), min(ty), max(ty)

            def h(iy, ix):
                dx = bx0 - ix if ix < bx0 else (ix - bx1 if ix > bx1 else 0)
                dy = by0 - iy if iy < by0 else (iy - by1 if iy > by1 else 0)
                return 0.8 * (dx + dy)
            dist, prev, pq = {}, {}, []
            for p in tree:
                dist[p] = 0.0
                heapq.heappush(pq, (h(p[1], p[2]), 0.0, p))
            found = None
            while pq:
                f, g, p = heapq.heappop(pq)
                if g > dist.get(p, 1e18):
                    continue
                if p in targets and p not in tree:
                    found = p
                    break
                L, iy, ix = p
                st = STEP[L]
                nb = []
                if ix + st <= x1w and oke(ehA[L], iy, ix, 2 * ax - ix - st):
                    nb.append(((L, iy, ix + st), (COST_PREF if PREF[L] == "h" else COST_NONPREF)[L] * st))
                if ix - st >= x0w and oke(ehA[L], iy, ix - st, 2 * ax - ix):
                    nb.append(((L, iy, ix - st), (COST_PREF if PREF[L] == "h" else COST_NONPREF)[L] * st))
                if iy + st <= y1w and oke(evA[L], iy, ix, 2 * ax - ix):
                    nb.append(((L, iy + st, ix), (COST_PREF if PREF[L] == "v" else COST_NONPREF)[L] * st))
                if iy - st >= y0w and oke(evA[L], iy - st, ix, 2 * ax - ix):
                    nb.append(((L, iy - st, ix), (COST_PREF if PREF[L] == "v" else COST_NONPREF)[L] * st))
                if L + 1 < NL and viaA[L][iy, ix] != NONE and viaA[L][iy, 2 * ax - ix] != NONE:
                    nb.append(((L + 1, iy, ix), VIA_COST[L]))
                if L > 0 and viaA[L - 1][iy, ix] != NONE and viaA[L - 1][iy, 2 * ax - ix] != NONE:
                    nb.append(((L - 1, iy, ix), VIA_COST[L - 1]))
                for q, c in nb:
                    Lq, qy, qx = q
                    if not okn(Lq, qy, qx):
                        continue
                    mx = 2 * ax - qx
                    o = occ[Lq, qy, qx] + (occ[Lq, qy, mx] if mx != qx else 0)
                    hh = hist[Lq, qy, qx] + hist[Lq, qy, mx]
                    cost = (c + hh) * (1.0 + pf * o) if o > 0 else c + hh
                    g2 = g + cost
                    if g2 < dist.get(q, 1e18):
                        dist[q] = g2
                        prev[q] = p
                        heapq.heappush(pq, (g2 + h(qy, qx), g2, q))
            if found is None:
                return None
            ti = targets[found]
            p = found
            path = [p]
            while p in prev and p not in tree:
                p = prev[p]
                path.append(p)
            for a, b in zip(path[:-1], path[1:]):
                if a[0] != b[0]:
                    vias.add((min(a[0], b[0]), a[1], a[2]))
                else:
                    edges.add((a[0],) + (min(a[1], b[1]), min(a[2], b[2])) + (max(a[1], b[1]), max(a[2], b[2])))
            for q in path:
                nodes_used.add(q)
                tree.add(q)
            t = remaining.pop(ti)
            tree |= t["pins"]
        return dict(edges=edges, vias=vias, nodes=nodes_used)

    # ------------------------------------------------------------------ geometry
    def geometry(self, sol):
        out = []
        for net, r in sol.items():
            # fill unit-cell loops (a hole of 0.26 x 0.26 um is below the min. enclosed area, met*.7)
            es = r["edges"]
            for (L, y0, x0, y1, x1) in es:
                st = STEP[L]
                if y0 == y1 and (L, y0 + st, x0, y0 + st, x1) in es and (L, y0, x0, y0 + st, x0) in es \
                        and (L, y0, x1, y0 + st, x1) in es:
                    X0 = (x0 + self.ix0) * G; Y0 = (y0 + self.iy0) * G
                    out.append(Rect(LAYERS[L], X0, Y0, X0 + st * G, Y0 + st * G, net))
            for (L, y0, x0, y1, x1) in r["edges"]:
                w = WW[L] // 2
                X0 = (x0 + self.ix0) * G; Y0 = (y0 + self.iy0) * G
                X1 = (x1 + self.ix0) * G; Y1 = (y1 + self.iy0) * G
                out.append(Rect(LAYERS[L], X0 - w, Y0 - w, X1 + w, Y1 + w, net))
            for (L, iy, ix) in r["vias"]:
                X = (ix + self.ix0) * G; Y = (iy + self.iy0) * G
                name, ch, lo, hi = VIA[L]
                out.append(Rect(LAYERS[L], X - lo[0], Y - lo[1], X + lo[0], Y + lo[1], net))
                out.append(Rect(LAYERS[L + 1], X - hi[0], Y - hi[1], X + hi[0], Y + hi[1], net))
                out.append(Rect(name, X - ch, Y - ch, X + ch, Y + ch, net))
        return out


SUPPLY_RE = r"^(VDD|VSS|VCC|GND|VREG|AVDD|DVDD|AVSS|DVSS|VPWR|VGND)"


def fatten(all_rects, geo, nets):
    """Widen the routed wires of the given (supply) nets on met2..met4 where the spacing to every other-net shape
    allows it: met2 0.32 um, met3 / met4 0.6 um (the routing grid keeps such wires legal next to other routes;
    fixed geometry is checked explicitly). Lowers the supply-wire resistance."""
    target = {"metal2": 64, "metal3": 120, "metal4": 120}
    thin = {"metal2": WW[1], "metal3": WW[2], "metal4": WW[3]}
    B = 1000
    bins = {}
    rs = [r for r in all_rects if r.layer in target]
    for r in rs:
        for bx in range(r.x0 // B, r.x1 // B + 1):
            for by in range(r.y0 // B, r.y1 // B + 1):
                bins.setdefault((r.layer, bx, by), []).append(r)
    n = 0
    for r in geo:
        if r.layer not in target or r.net not in nets:
            continue
        w, h = r.x1 - r.x0, r.y1 - r.y0
        t = thin[r.layer]
        tw = target[r.layer]
        L = LAYERS.index(r.layer)
        if w == t and h > t:            # vertical wire
            f = (r.x0 - (tw - t) // 2, r.y0, r.x1 + (tw - t) // 2, r.y1)
        elif h == t and w > t:
            f = (r.x0, r.y0 - (tw - t) // 2, r.x1, r.y1 + (tw - t) // 2)
        else:
            continue
        ok = True
        for bx in range((f[0] - 200) // B, (f[2] + 200) // B + 1):
            for by in range((f[1] - 200) // B, (f[3] + 200) // B + 1):
                for o in bins.get((r.layer, bx, by), []):
                    if o is r:
                        continue
                    if o.net == r.net and f[0] <= o.x1 and o.x0 <= f[2] and f[1] <= o.y1 and o.y0 <= f[3]:
                        continue            # touching / overlapping the same net: merges
                    wide = (o.x1 - o.x0) > 600 and (o.y1 - o.y0) > 600
                    sp = SP_WIDE[L] if wide else SP[L]
                    if f[0] - sp < o.x1 and o.x0 < f[2] + sp and f[1] - sp < o.y1 and o.y0 < f[3] + sp:
                        ok = False
                        break
                if not ok:
                    break
            if not ok:
                break
        if ok:
            r.x0, r.y0, r.x1, r.y1 = f
            n += 1
    return n
