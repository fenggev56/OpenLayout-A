"""Finger-level array generator for matched SKY130 structures (Magic 8.3 Tcl output, units um).

One generator draws all eight benchmark structures as regular arrays:
  mos   rows of MOS fingers on shared diffusion; every finger is a token naming its device, so
        interdigitation (ABAB), common centroid (ABBA / BAAB rows), series stacks (cascodes) and dummy
        fingers are all just a token order. Finger orientation is solved so neighbours share their
        source/drain strip; a diffusion break is inserted only where no orientation shares a net.
  res   stripes of res_high_po (Magic gencell unit cells) in a row, ends routed to met2 tracks.
  cap   a grid of MIM units (capm over a met3 bottom plate per unit, met4 top plates joined into one net).
  pnp   a grid of the fixed PDK pnp_05v5 W3p40L3p40 cells.
Routing scheme (all structures): every net gets one horizontal met2 track per row band (S/D tracks
below a MOS row, gate tracks above), terminals reach their track with a met1 stub and via1, and each
net's tracks are joined by its own vertical met3 column to the right of the array (via2), which carries
the pin label. A guard ring (tap diffusion + li + met1) can surround the array; its net joins its column.

The generator returns geometry as Magic paint commands plus a placement record (center of every
finger / unit, by device) that the metric scripts use for centroid and gradient analysis.
"""
import math

G = 0.005                                   # Magic internal grid (magscale 1 2)


def sn(v):
    return round(round(v / G) * G, 3)


class Canvas:
    """Collects Magic paint/label commands (boxes in um, snapped to the 5 nm grid)."""

    def __init__(self):
        self.cmds, self.boxes, self.cells = [], [], []

    def paint(self, layer, x0, y0, x1, y1):
        b = tuple(sn(v) for v in (min(x0, x1), min(y0, y1), max(x0, x1), max(y0, y1)))
        self.boxes.append((layer, b))
        self.cmds.append(f"box {b[0]}um {b[1]}um {b[2]}um {b[3]}um\npaint {layer}")

    def label(self, net, layer, x0, y0, x1, y1, port=True):
        b = tuple(sn(v) for v in (x0, y0, x1, y1))
        self.cmds.append(f"box {b[0]}um {b[1]}um {b[2]}um {b[3]}um\nlabel {net} c {layer}" + ("\nport make" if port else ""))

    def getcell(self, cell, x, y, name):
        """Place cell so its origin (0,0) lands at (x, y)."""
        self.cmds.append(f"box {sn(x)}um {sn(y)}um {sn(x)}um {sn(y)}um\ngetcell {cell} child 0 0\nidentify {name}")
        self.cells.append((cell, sn(x), sn(y), name))

    def bbox_since(self, n0):
        bs = [b for _, b in self.boxes[n0:]]
        return (min(b[0] for b in bs), min(b[1] for b in bs), max(b[2] for b in bs), max(b[3] for b in bs))

    def bbox(self):
        bs = [b for _, b in self.boxes]
        return (min(b[0] for b in bs), min(b[1] for b in bs), max(b[2] for b in bs), max(b[3] for b in bs))


# ------------------------------------------------------------------------------------------ rules
TW, TP = 0.30, 0.50          # met2 track width / pitch
V1, V2 = 0.15, 0.20          # via1 / via2 cut sizes
M1W = 0.26                   # met1 width under a via1 (0.15 + 2 x 0.055)
COLW, COLP = 0.40, 0.80      # met3 pin column width / pitch
POLY_EXT = 0.13              # poly endcap past diffusion
PC_GAP = 0.30                # diffusion top -> gate contact (licon on poly) bottom
OUTER = 0.29                 # outer source/drain strip (contact 0.17 + 0.055 to poly + 0.065 enclosure)
DIFF_SP = 0.27               # diffusion-to-diffusion spacing at a break
OTW2, OTP2 = 0.60, 0.80      # a track over the diffusion that takes two via1 cuts per strip: width / pitch
FILL_TRACKS = 2              # tracks over the diffusion per load-current net and row (MosArray fill)


def group_order(nets, groups):
    """Keep the members of each matched group next to each other (first-appearance order otherwise).
    (Tried: mirror-nested band and column orders; on comp_strongarm they changed the extracted offset from
    -11.6 mV to -17.9 mV, because the track-to-column router cannot make both lengths and neighbours equal.)"""
    out = []
    for n in nets:
        if n in out:
            continue
        out.append(n)
        for g in groups or ():
            if n in g:
                out += [m for m in g if m != n and m in nets and m not in out]
    return out


def via1(c, x, y, ext1="y", ext2="x"):
    """via1 cut at (x, y) with met1 / met2 landing pads (0.055 surround, 0.085 on the ext axis)."""
    x, y = sn(x), sn(y)
    h = V1 / 2 + 0.055                     # Magic: the via1 box carries the 0.055 surround
    e1 = (0.03, 0.0) if ext1 == "x" else (0.0, 0.03)
    e2 = (0.03, 0.0) if ext2 == "x" else (0.0, 0.03)
    c.paint("metal1", x - h - e1[0], y - h - e1[1], x + h + e1[0], y + h + e1[1])
    c.paint("metal2", x - h - e2[0], y - h - e2[1], x + h + e2[0], y + h + e2[1])
    c.paint("via1", x - h, y - h, x + h, y + h)


def via1x2(c, x, y):
    """Two via1 cuts one above the other at (x, y), for a vertical met1 strip under a 0.6 um met2 track. Magic fills the
    0.26 x 0.58 contact box with the two cuts (0.15 + 0.17 + 0.15 and the 0.055 surround)."""
    x, y = sn(x), sn(y)
    hx, hy = V1 / 2 + 0.055, V1 + 0.17 / 2 + 0.055
    c.paint("metal1", x - hx, y - hy - 0.03, x + hx, y + hy + 0.03)
    c.paint("metal2", x - hx - 0.03, y - hy, x + hx + 0.03, y + hy)
    c.paint("via1", x - hx, y - hy, x + hx, y + hy)


def via2(c, x, y):
    x, y = sn(x), sn(y)
    h = V2 / 2 + 0.04                      # Magic: the via2 box carries the 0.04 surround
    c.paint("metal2", x - h - 0.045, y - h, x + h + 0.045, y + h)
    c.paint("metal3", x - h - 0.025, y - h - 0.025, x + h + 0.025, y + h + 0.025)
    c.paint("via2", x - h, y - h, x + h, y + h)


# ------------------------------------------------------------------------------------------ MOS rows
def _mirror_orient(tokens, devs, dummy, sym, pen):
    """Orientations in which the row is its own mirror image under the pairing `sym` ({"mate": {device: partner}, "net": {net:
    partner net}}): finger k and finger n-1-k are partners and the strips around them carry partner nets. Then both nets of a
    matched pair carry the same strips, the same end strips and the same dummy gates BY CONSTRUCTION (rule PL-11), whatever it
    costs in diffusion breaks. Among those orientations the one with the fewest breaks, then the least exposed drains, is
    taken. -> [(left net, right net) per finger] or None (the row is not such a mirror image, or it is too long to search)."""
    n = len(tokens)
    mate, sig = sym.get("mate") or {}, sym.get("net") or {}
    s_ = lambda x: sig.get(x, x)
    act = [k for k in range(n) if tokens[k] != dummy]
    if not act or n % 2 and tokens[n // 2] != dummy:
        return None
    for k in range(n):
        j = n - 1 - k
        if (tokens[k] == dummy) != (tokens[j] == dummy) or (tokens[k] != dummy and mate.get(tokens[k]) != tokens[j]):
            return None
    left = [k for k in act if k < n / 2]
    if len(left) > 14:
        return None
    opts = {k: [(devs[tokens[k]]["S"], devs[tokens[k]]["D"]), (devs[tokens[k]]["D"], devs[tokens[k]]["S"])] for k in left}
    best = None
    for code in range(1 << len(left)):
        nets = [None] * n
        ok = True
        for i, k in enumerate(left):
            l, r = opts[k][(code >> i) & 1]
            j = n - 1 - k
            lj, rj = s_(r), s_(l)
            if {lj, rj} != {devs[tokens[j]]["S"], devs[tokens[j]]["D"]}:
                ok = False
                break
            nets[k], nets[j] = (l, r), (lj, rj)
        if not ok:
            continue
        brk = exp = 0
        for k in act:
            l, r = nets[k]
            if k == 0 or tokens[k - 1] == dummy:
                exp += pen(k, l)
            elif nets[k - 1][1] != l:
                brk += 1
                exp += pen(k - 1, nets[k - 1][1]) + pen(k, l)
            if k == n - 1 or tokens[k + 1] == dummy:
                exp += pen(k, r)
        if best is None or (brk, exp, code) < best[0]:
            best = ((brk, exp, code), nets)
    return best[1] if best else None


def orient_row(tokens, devs, dummy, quiet=None, sym=None):
    """Choose each active finger's orientation so neighbours share a strip.

    tokens: device name per finger (dummy fingers use the name `dummy`). devs[name] = {"D","S"} nets.
    Returns per finger (left net, right net) and the list of diffusion breaks (finger index k: break
    between k-1 and k). Dummy fingers take their neighbours' nets (shared diffusion) or the dummy net.
    DP over active fingers: cost = number of adjacent active pairs whose shared strip disagrees.

    quiet: the nets a dummy may load freely (the supplies). When given, ties in the number of breaks are decided by what
    the exposed strips carry: a strip beside a dummy gate, at a row end or at a diffusion break costs 0 on a quiet net,
    1 on the device's source, 2 on its drain. So dummies end up against supply diffusion wherever the circuit allows it,
    and otherwise against a source rather than a drain (the drain is usually the high-impedance node). Without `quiet`
    the orientation is the one layouts made before 2026-11-27 have (their routing depends on it).

    sym: the pairing of a matched pair (see _mirror_orient). A row that is its own mirror image under it is oriented as one."""
    n = len(tokens)
    act = [k for k in range(n) if tokens[k] != dummy]
    opts = {k: [(devs[tokens[k]]["S"], devs[tokens[k]]["D"]), (devs[tokens[k]]["D"], devs[tokens[k]]["S"])] for k in act}
    for k in act:                                  # a finger with S == D has one orientation
        if opts[k][0] == opts[k][1]:
            opts[k] = opts[k][:1]

    def pen(k, net):                               # cost of leaving this strip of finger k exposed
        if quiet is None or net in quiet:
            return 0
        return 1 if net == devs[tokens[k]]["S"] else 2

    def own(k, l, r):                              # exposure that does not depend on the neighbour's orientation
        c = 0
        if k == 0 or tokens[k - 1] == dummy:
            c += pen(k, l)
        if k == n - 1 or tokens[k + 1] == dummy:
            c += pen(k, r)
        return c
    mir = _mirror_orient(tokens, devs, dummy, sym, pen) if sym else None
    best = {}                                      # (index in act, orientation) -> ((breaks, exposure), prev orientation)
    for i, k in enumerate(act):
        for o, (l, r) in enumerate(opts[k]):
            if i == 0:
                best[(i, o)] = ((0, own(k, l, r)), None)
                continue
            kp = act[i - 1]
            cands = []
            for op, (lp, rp) in enumerate(opts[kp]):
                if (i - 1, op) not in best:
                    continue
                adj = kp == k - 1
                brk = adj and rp != l              # a diffusion break: both strips at it are end strips
                pb, pe = best[(i - 1, op)][0]
                cands.append(((pb + (1 if brk else 0), pe + own(k, l, r) + ((pen(kp, rp) + pen(k, l)) if brk else 0)), op))
            best[(i, o)] = min(cands)
    nets = [None] * n
    if mir:
        nets = list(mir)
    elif act:
        i = len(act) - 1
        o = min((o for o in range(len(opts[act[i]]))), key=lambda o: best[(i, o)][0])
        while i >= 0:
            nets[act[i]] = opts[act[i]][o]
            o = best[(i, o)][1]
            i -= 1
    breaks = []
    for k in range(1, n):
        if nets[k] and nets[k - 1] and nets[k - 1][1] != nets[k][0]:
            breaks.append(k)
    # dummy fingers: shared strips with neighbours, outer strips on the dummy net
    for k in range(n):
        if nets[k] is None:
            l = nets[k - 1][1] if k > 0 and nets[k - 1] else None
            r = None
            if k + 1 < n and tokens[k + 1] != dummy:
                r = nets[k + 1][0]
            nets[k] = (l, r)                       # None = dummy net (filled by caller)
    return nets, breaks


class MosArray:
    """rows: list of token lists (bottom to top). devs: {name: {"D","G","S","B", "w", "l"}} for the
    active devices; all fingers of the array share W/L (per-row override: row_wl).
    kind: nfet | pfet. dummy_net: net of dummy gates and outer dummy strips."""

    def __init__(self, kind, rows, devs, w, l, dummy="DUM", dummy_net="VSS", model=None, row_gap=0.0, groups=None, lvt=False, quiet=None,
                 pack=False, direct=None, over=False, flip=False, g_rows=None, ng=None, wide=False, hv=False, fill=None, sym=None):
        """pack: two nets whose risers lie apart in x share one track row (one row less, shorter risers) instead of one row per net.
        direct: {"sd": nets, "g": nets} that get NO track in this row: their met1 riser ends at the row's bottom (sd) or top (g)
        edge and is listed in self.stubs; the caller runs it on into the tap ring of that net (a supply strip or a dummy gate
        needs no track of its own when the ring around the row is on the same net)."""
        self.kind, self.rows, self.devs, self.w, self.l = kind, rows, devs, w, l
        self.hv = bool(hv)                         # 5 V devices (g5v0d10v5): Magic's mv diffusion and contacts, 0.30 um between diffusions
        self.pack = bool(pack)
        # flip: the row is drawn upside down in its own outline: gate contacts and gate tracks at the bottom, source / drain side at
        # the top. Two rows, the upper one flipped, face each other across ONE gate channel (the classic drawing of a pair or a mirror).
        # g_rows {net: track index, 0 = next to the gate contacts} with ng tracks in all pins the gate tracks, so that the two rows
        # of such a pair put their risers on the same tracks.
        self.flip, self.g_rows, self.ng = bool(flip), (dict(g_rows) if g_rows is not None else None), ng
        # wide: a track over the diffusion is 0.6 um wide and every strip joins it with TWO via1 cuts (no single via in a current
        # path), where the finger width holds the tracks at that size; self.tw {(net, y): width} lists the tracks that are
        self.wide = bool(wide)
        self.tw = {}
        # over: source / drain tracks lie on metal 2 OVER the diffusion, as many as its height holds (the others below as usual).
        # A riser then is only the metal 1 on its strip. Such a track runs the whole length of the row, so every finger of
        # the row has the same metal above it (self.spans: {(net, y): (x0, x1)})
        self.over = bool(over)
        self.spans = {}
        # fill: nets that carry a load current through this row (the supply and the output of a pass device). With `over` each
        # takes FILL_TRACKS tracks over the diffusion where the finger width holds them (VDD VOUT VDD VOUT), instead of one:
        # twice the metal 2 and twice the via cuts under every current stripe (one track per net gave 254 via2 cuts for 100 mA,
        # 334 are needed at 0.3 mA per cut). Every track the width holds (four per net on a 6.7 um finger) was measured too:
        # 10 % less resistance than one track, because most of what is left is the contact of the diffusion itself (585 ohm per
        # cut on p+, 31 ohm per strip), but an R+C netlist of 7,200 resistors instead of 3,200 and a sign-off simulation three
        # times as long (ldo_leung2004, 2026-11-30)
        self.fill = set(fill or ())
        self.ytr_all = {}                          # row -> {net: [y of every track of the net over the diffusion]}
        self.direct = {"sd": set((direct or {}).get("sd") or ()), "g": set((direct or {}).get("g") or ())}
        self.stubs = []                            # {"net", "kind": "sd" | "g", "x", "y"}: where a riser without a track ends
        self.quiet = None if quiet is None else set(quiet) | {dummy_net}     # nets a dummy may load (see orient_row)
        self.sym = sym                             # the pairing of a matched pair: mirror-image rows are oriented as mirror images
        self.strips = []
        self.lvt = lvt                             # low-Vt flavour: the channels are painted as nfetlvt / pfetlvt
        self.groups = groups or []
        self.dummy, self.dummy_net, self.row_gap = dummy, dummy_net, row_gap
        self.model = model or f"sky130_fd_pr__{kind}_01v8"
        self.pitch = sn(max(l + 0.28, max(l, 0.27) + 0.22))
        self.fingers = []                          # placement record
        self.dummies = []                          # (name, D, G, S) of generated dummy fingers

    def draw(self, c, x0=0.0, y0=0.0):
        """Draw all rows; returns {net: [[kind, row, y of its track, x of the terminal]]}."""
        if not self.flip:
            return self._draw(c, x0, y0)
        t = Canvas()                               # drawn upright at y 0, then mirrored into its own outline [y0, y0 + height]
        tr = self._draw(t, x0, 0.0)
        H = self.row_box[3]

        def f(v):
            return sn(y0 + H - v)
        for layer, b in t.boxes:
            c.paint(layer, b[0], f(b[3]), b[2], f(b[1]))
        for ts in tr.values():
            for e in ts:
                e[2] = f(e[2])
        self.spans = {(n, round(f(yy), 3)): v for (n, yy), v in self.spans.items()}
        self.tw = {(n, round(f(yy), 3)): v for (n, yy), v in self.tw.items()}
        for st in self.stubs:
            st["y"] = round(f(st["y"]), 3)
            st["dir"] = "up" if st["dir"] == "down" else "down"
        for fg in self.fingers:
            fg["y"] = round(f(fg["y"]), 3)
        self.diff_boxes = [(a, f(d), b, f(e)) for a, e, b, d in self.diff_boxes]
        self.row_box = (self.row_box[0], sn(y0), self.row_box[2], sn(y0 + H))
        return tr

    def _draw(self, c, x0=0.0, y0=0.0):
        w, l, P = self.w, self.l, self.pitch
        diff = ("mvndiff" if self.kind == "nfet" else "mvpdiff") if self.hv else ("ndiff" if self.kind == "nfet" else "pdiff")
        dcon = ("mvndc" if self.kind == "nfet" else "mvpdc") if self.hv else ("ndiffc" if self.kind == "nfet" else "pdiffc")
        tracks = {}
        y = y0
        nd = 0
        self.diff_boxes = []
        for ri, toks in enumerate(self.rows):
            nets, breaks = orient_row(toks, {k: v for k, v in self.devs.items()}, self.dummy, self.quiet, self.sym)
            nets = [(a or self.dummy_net, b or self.dummy_net) for a, b in nets]
            # every diffusion strip of the row with the fingers beside it (None = nothing: a row end or a diffusion break)
            for k in range(len(toks)):
                if k == 0 or k in breaks:
                    self.strips.append({"row": ri, "net": nets[k][0], "left": None, "right": toks[k]})
                self.strips.append({"row": ri, "net": nets[k][1], "left": toks[k],
                                    "right": toks[k + 1] if k + 1 < len(toks) and (k + 1) not in breaks else None})
            # strip list: (x_left, x_right, net) ; finger k sits between strip k and strip k+1 (+breaks)
            sd_nets = []
            for k in range(len(toks)):
                if k == 0 or k in breaks:
                    sd_nets.append(nets[k][0])
                sd_nets.append(nets[k][1])
            g_nets = []
            for k, t in enumerate(toks):
                g = self.dummy_net if t == self.dummy else self.devs[t]["G"]
                if g not in g_nets:
                    g_nets.append(g)
            g_nets = group_order(g_nets, self.groups)
            sdu = group_order(sd_nets, self.groups)
            # x layout
            x = x0
            strips, fing = [], []
            segs = []
            seg_start = x
            for k, t in enumerate(toks):
                if k == 0 or k in breaks:
                    if k in breaks:
                        segs.append((seg_start, x))
                        x += 0.30 if self.hv else DIFF_SP
                        seg_start = x
                    strips.append((x, x + OUTER))            # outer left strip
                    x += OUTER
                fing.append((x, x + l))
                x += l
                last = (k == len(toks) - 1) or (k + 1 in breaks)
                sw = OUTER if last else P - l
                strips.append((x, x + sw))
                x += sw
            segs.append((seg_start, x))

            # track rows. One row per net, or (pack) a row shared by nets whose bars lie at least a bar spacing apart in x;
            # row 0 is the one next to the diffusion, and the nets are taken in matching order, so a matched pair lands on the
            # same row with equal risers when its two nets stand apart
            part = (self.sym or {}).get("net") or {}     # partner nets of a matched pair (mirror rows, generation 5)

            def rows_of(nets_, xs_of, partners=True):
                out, occ = {}, []
                for n in nets_:
                    lo, hi = min(xs_of[n]) - 0.2, max(xs_of[n]) + 0.2
                    # at most two nets on a row: the left one stays free towards the left, the right one towards the right.
                    # The two nets of a matched pair share a row whenever they stand apart (a mirror row: one left, one right),
                    # packed or not: both then lie at the same height, the same distance from every other track of the row
                    r_ = next((i for i, iv in enumerate(occ) if (self.pack or (partners and part.get(n, n) != n and iv[0][2] == part.get(n)))
                               and len(iv) < 2 and all(hi + 0.3 <= a or lo - 0.3 >= b for a, b, _ in iv)), None)
                    if r_ is None:
                        occ.append([])
                        r_ = len(occ) - 1
                    occ[r_].append((lo, hi, n))
                    out[n] = r_
                return out, len(occ)
            xsd, xg = {}, {}
            for (a, b), n in zip(strips, sd_nets):
                xsd.setdefault(n, []).append(sn((a + b) / 2))
            for (a, b), t in zip(fing, toks):
                xg.setdefault(self.dummy_net if t == self.dummy else self.devs[t]["G"], []).append(sn((a + b) / 2))
            dsd = {n for n in sdu if n in self.direct["sd"]}
            dg = {n for n in g_nets if n in self.direct["g"]}
            want = [n for n in sdu if n not in dsd]
            # partner nets that stand apart take ONE place over the diffusion, each over its own half
            share = {}
            if part and not (set(want) & self.fill):
                for n in want:
                    q = part.get(n, n)
                    if q != n and q in want and n not in share and q not in share and (max(xsd[n]) + 0.7 <= min(xsd[q]) or max(xsd[q]) + 0.7 <= min(xsd[n])):
                        share[n], share[q] = q, n
            slots = []
            for n in want:
                if n in share and any(share[n] in sl for sl in slots):
                    next(sl for sl in slots if share[n] in sl).append(n)
                else:
                    slots.append([n])
            if share:
                k_over = min(len(slots), int((w - 0.32 + 1e-9) // TP) + 1) if (self.over and w >= 0.32) else 0
                want = [n for sl in slots[:k_over] for n in sl] + [n for sl in slots[k_over:] for n in sl]
                n_over = sum(len(sl) for sl in slots[:k_over])
            else:
                n_over = min(len(want), int((w - 0.32 + 1e-9) // TP) + 1) if (self.over and w >= 0.32) else 0
            # two via1 cuts per strip need a 0.6 um track (pitch 0.8): taken when the nets that fit over the diffusion still all fit
            n_slots = len([sl for sl in slots if sl[0] in want[:n_over]]) if share else n_over
            wide = bool(self.wide and n_over and w >= 0.64 and n_slots <= int((w - 0.64 + 1e-9) // OTP2) + 1)
            otw, otp = (OTW2, OTP2) if wide else (TW, TP)
            on_top, below = want[:n_over], want[n_over:]
            row_sd, nsd = rows_of(below, xsd)
            if self.g_rows is not None:
                row_g, ng = {n: self.g_rows[n] for n in g_nets if n not in dg}, int(self.ng)
            else:
                # gate nets: partners share a row unless the pair is cross-coupled (a gate net that is also a strip net of this
                # row): its two gate tracks must pass each other on the way to their columns
                row_g, ng = rows_of([n for n in g_nets if n not in dg], xg, partners=not (set(g_nets) & set(sd_nets) & set(part)))
            ytr_sd = {n: y + (nsd - 1 - r_) * TP + TW / 2 for n, r_ in row_sd.items()}
            yd0 = y + nsd * TP + (0.55 if nsd else 0.3)   # diffusion bottom (room for the poly endcap; without a track only the endcap)
            yd1 = yd0 + w
            seq = list(on_top)                             # the nets of the tracks over the diffusion, bottom to top
            rep_ = [n for n in on_top if n in self.fill]
            if rep_:
                cap_ = min(int((w - (0.64 if wide else 0.32) + 1e-9) // otp) + 1, len(on_top) + (FILL_TRACKS - 1) * len(rep_))
                while len(seq) < cap_:
                    seq.append(rep_[(len(seq) - len(on_top)) % len(rep_)])
            all_y = {}
            if share and not rep_:                         # places, not nets: partners share one
                sl_top = [sl for sl in slots if sl[0] in on_top]
                seq_i = [(i, n, len(sl) > 1) for i, sl in enumerate(sl_top) for n in sl]
                n_pl = len(sl_top)
            else:
                seq_i = [(i, n, False) for i, n in enumerate(seq)]
                n_pl = len(seq)
            for i, n, shared in seq_i:                     # centred on the diffusion, one track pitch apart
                yy = sn((yd0 + yd1) / 2 + (i - (n_pl - 1) / 2) * otp)
                all_y.setdefault(n, []).append(yy)
                ytr_sd.setdefault(n, yy)
                self.spans[(n, round(yy, 3))] = ((round(min(xsd[n]) - 0.2, 3), round(max(xsd[n]) + 0.2, 3)) if shared
                                                 else (round(strips[0][0], 3), round(strips[-1][1], 3)))
                if wide:
                    self.tw[(n, round(yy, 3))] = otw
            self.ytr_all[ri] = all_y
            ypc = yd1 + PC_GAP                    # gate contact bottom
            ytop_gate = ypc + 0.17 + 0.06
            ytr_g = {n: ytop_gate + 0.45 + r_ * TP for n, r_ in row_g.items()}
            if self.g_rows is not None and ng:
                ytop = ytop_gate + 0.45 + (ng - 1) * TP + TW / 2      # the whole channel, also where this row uses only some of its tracks
            else:
                ytop = (max(ytr_g.values()) + TW / 2) if ytr_g else ytop_gate + 0.2
            # diffusion
            for a, b in segs:
                c.paint(diff, a, yd0, b, yd1)
                self.diff_boxes.append((a, yd0, b, yd1))
            # source/drain strips: contact, li, mcon, met1 stub to its track
            for (a, b), n in zip(strips, sd_nets):
                xc = sn((a + b) / 2)                       # on the grid (a strip of an odd number of grid steps: see xsd above)
                c.paint(dcon, xc - 0.085, yd0 + 0.06, xc + 0.085, yd1 - 0.06)
                c.paint("locali", xc - 0.085, yd0 - 0.02, xc + 0.085, yd1 + 0.02)
                c.paint("viali", xc - 0.085, yd0 + 0.06, xc + 0.085, yd1 - 0.06)
                if n in dsd:                               # no track: the riser ends at the row's bottom edge, the caller takes it on
                    c.paint("metal1", xc - M1W / 2, y, xc + M1W / 2, yd1)
                    self.stubs.append({"net": n, "kind": "sd", "row": ri, "x": round(xc, 3), "y": round(y, 3), "dir": "down"})
                    continue
                yt = ytr_sd[n]
                c.paint("metal1", xc - M1W / 2, min(yt - 0.16, yd0), xc + M1W / 2, yd1)
                for yt in all_y.get(n) or [yt]:            # every track of the net over this strip
                    if (n, round(yt, 3)) in self.tw:
                        via1x2(c, xc, yt)
                    else:
                        via1(c, xc, yt)
                    tracks.setdefault(n, []).append(["sd", ri, yt, xc])
            # gates
            for k, ((a, b), t) in enumerate(zip(fing, toks)):
                xc = sn((a + b) / 2)                       # on the grid: L = 0.155 would put it 2.5 nm off, and the contact with it
                g = self.dummy_net if t == self.dummy else self.devs[t]["G"]
                c.paint("poly", a, yd0 - POLY_EXT, b, ypc)
                if self.lvt:
                    c.paint("nfetlvt" if self.kind == "nfet" else "pfetlvt", a, yd0, b, yd1)
                hw = sn(max(l, 0.27) / 2 + 0.0024)          # half width of the contact pad, rounded UP to the grid
                c.paint("poly", xc - hw, ypc - 0.08, xc + hw, ypc + 0.17 + 0.08)
                c.paint("polycont", xc - 0.085, ypc, xc + 0.085, ypc + 0.17)
                c.paint("locali", xc - 0.085, ypc - 0.08, xc + 0.085, ypc + 0.17 + 0.08)
                c.paint("viali", xc - 0.085, ypc, xc + 0.085, ypc + 0.17)
                if g in dg:
                    c.paint("metal1", xc - M1W / 2, ypc - 0.06, xc + M1W / 2, ytop)
                    self.stubs.append({"net": g, "kind": "g", "row": ri, "x": round(xc, 3), "y": round(ytop, 3), "dir": "up"})
                else:
                    yt = ytr_g[g]
                    c.paint("metal1", xc - M1W / 2, ypc - 0.06, xc + M1W / 2, yt + 0.16)
                    via1(c, xc, yt)
                    tracks.setdefault(g, []).append(["g", ri, yt, xc])
                if t == self.dummy:
                    nd += 1
                    dn = f"XDUM{len(self.dummies)}"
                    self.dummies.append((dn, nets[k][1], g, nets[k][0]))
                    name = dn
                else:
                    name = t
                self.fingers.append({"dev": name, "row": ri, "k": k, "x": round(xc, 3), "y": round((yd0 + yd1) / 2, 3),
                                     "dummy": t == self.dummy})
            self.row_box = (x0, y, x, ytop)
            y = ytop + 0.2 + self.row_gap
        self.x1 = x
        return tracks


def emit_tracks(c, tracks, cols, x_left, ring_net=None, ring_x=None, ends=None):
    """Draw each net's met2 tracks from the leftmost terminal (or the ring) to its met3 column.

    tracks: {net: [[kind, row, y, x_terminal], ...]}; cols: {net: x_column or None}. None = an internal
    net on a single track: the track only spans its terminals. ends: {net: x} extends a track past its
    own column (matched nets end at the same x, so their tracks have equal length)."""
    by_y = {}
    for n, ts in tracks.items():
        for t in ts:
            by_y.setdefault((n, round(t[2], 3)), []).append(t[3])
    ys = {}
    for (n, y), xs in by_y.items():
        xa = min(xs) - 0.2
        if ring_net == n and ring_x is not None:
            xa = ring_x[0]
            via1(c, ring_x[0], y)                 # onto the ring's left met1 side
            via1(c, ring_x[1], y)
        if cols.get(n) is None:
            c.paint("metal2", xa, y - TW / 2, max(xs) + 0.2, y + TW / 2)
            c.label(n, "metal2", xa, y - TW / 2, xa + 0.3, y + TW / 2, port=False)   # name the internal net
            continue
        xb = cols[n] + V2 / 2 + 0.04 + 0.045
        if ends and n in ends:
            xb = max(xb, ends[n] + V2 / 2 + 0.04 + 0.045)
        c.paint("metal2", xa, y - TW / 2, xb, y + TW / 2)
        via2(c, cols[n], y)
        ys.setdefault(n, []).append(y)
    return ys


def emit_columns(c, ys, cols, top=None, bottom=None, pins=None):
    """met3 column per net spanning its tracks (extended to the common top for the pin label)."""
    for n, x in cols.items():
        yy = ys.get(n, [])
        if not yy or x is None:
            continue
        y0, y1 = min(yy) - 0.2, max(yy) + 0.2
        if top is not None and (pins is None or n in pins):
            y1 = max(y1, top)                    # pins: up to the common label height; local columns stay short
        c.paint("metal3", x - COLW / 2, y0, x + COLW / 2, y1)
        c.label(n, "metal3", x - COLW / 2, y1 - 0.4, x + COLW / 2, y1, port=pins is None or n in pins)


# ------------------------------------------------------------------------------------------ rings
TAP = {"p": ("psubdiff", "psubdiffcont"), "n": ("nsubdiff", "nsubdiffcont")}
TAP_HV = {"p": ("mvpsd", "mvpsc"), "n": ("mvnsd", "mvnsc")}             # taps of the 5 V devices


def ring(c, box, typ, width=0.41, hv=False):
    """Tap ring (p: p+ substrate tap, n: n+ well tap) of the given width around box (inner edge = box).
    Contact stripe (0.17) centred, li over it, mcon, met1 (0.23 wide). Returns the outer box and the
    met1 centre-line x of the left and right sides."""
    d, dc = (TAP_HV if hv else TAP)[typ]
    x0, y0, x1, y1 = box
    X0, Y0, X1, Y1 = x0 - width, y0 - width, x1 + width, y1 + width
    for b in ((X0, Y0, X1, y0), (X0, y1, X1, Y1), (X0, y0, x0, y1), (x1, y0, X1, y1)):
        c.paint(d, *b)
    m = width / 2
    cx0, cy0, cx1, cy1 = X0 + m, Y0 + m, X1 - m, Y1 - m
    for layer, hw in ((dc, 0.085), ("locali", 0.165), ("viali", 0.085), ("metal1", 0.145)):
        c.paint(layer, cx0 - hw, cy0 - hw, cx1 + hw, cy0 + hw)
        c.paint(layer, cx0 - hw, cy1 - hw, cx1 + hw, cy1 + hw)
        c.paint(layer, cx0 - hw, cy0 - hw, cx0 + hw, cy1 + hw)
        c.paint(layer, cx1 - hw, cy0 - hw, cx1 + hw, cy1 + hw)
    return (X0, Y0, X1, Y1), (cx0, cx1), (cy0, cy1)


# ------------------------------------------------------------------------------------------ resistors
class ResArray:
    """One row of res_high_po stripes (Magic gencell unit cell, l = segment length, guard 0).

    tokens: unit name per stripe (dummy stripes = `dummy`). units[name] = (top net, bottom net) or
    the flipped pair; orientation is fixed by the caller (the tokens give the order, units the ends).
    The unit cell is centred on its origin: body from -L/2 to L/2, met1 pads at the ends."""

    def __init__(self, cell, geom, tokens, units, dummy="DUM", dummy_net="VSS", pitch=0.83, half=0.6):
        self.cell, self.g, self.tokens, self.units = cell, geom, tokens, units
        self.half = half                            # half the width of one unit cell (0.6 for the 0.35 um stripe)
        self.dummy, self.dummy_net, self.pitch = dummy, dummy_net, pitch
        self.fingers, self.dummies = [], []

    def draw(self, c, x0=0.0, y0=0.0):
        g = self.g                                  # {"top": pad box, "bot": pad box} in cell coords
        top_nets, bot_nets = [], []
        for t in self.tokens:
            a, b = (self.dummy_net, self.dummy_net) if t == self.dummy else self.units[t]
            if a not in top_nets:
                top_nets.append(a)
            if b not in bot_nets:
                bot_nets.append(b)
        nb, nt = len(bot_nets), len(top_nets)
        ytr_b = {n: y0 + (nb - 1 - i) * TP + TW / 2 for i, n in enumerate(bot_nets)}
        yc = y0 + nb * TP + 0.4 - g["bot"][1]       # cell origin y: bottom pad 0.4 above the band
        ytop = yc + g["top"][3]
        ytr_t = {n: ytop + 0.4 + i * TP for i, n in enumerate(top_nets)}
        tracks = {}
        for k, t in enumerate(self.tokens):
            xc = x0 + self.half + k * self.pitch
            name = t
            if t == self.dummy:
                name = f"XRDUM{len(self.dummies)}"
                self.dummies.append(name)
                a = b = self.dummy_net
            else:
                a, b = self.units[t]
            c.getcell(self.cell, xc, yc, name)
            pt = [v + o for v, o in zip(g["top"], (xc, yc, xc, yc))]
            pb = [v + o for v, o in zip(g["bot"], (xc, yc, xc, yc))]
            yt, yb = ytr_t[a], ytr_b[b]
            c.paint("metal1", xc - M1W / 2, pt[1], xc + M1W / 2, yt + 0.16)
            via1(c, xc, yt)
            c.paint("metal1", xc - M1W / 2, yb - 0.16, xc + M1W / 2, pb[3])
            via1(c, xc, yb)
            tracks.setdefault(a, []).append(["rt", 0, yt, xc])
            tracks.setdefault(b, []).append(["rb", 0, yb, xc])
            self.fingers.append({"dev": name, "row": 0, "k": k, "x": round(xc, 3), "y": round(yc, 3), "dummy": t == self.dummy})
        self.x1 = x0 + self.half + (len(self.tokens) - 1) * self.pitch + self.half
        self.body = (x0, min(ytr_b.values()) - 0.2, self.x1, max(ytr_t.values()) + 0.2)
        return tracks


# ------------------------------------------------------------------------------------------ MIM caps
class CapArray:
    """Grid of MIM units (sky130_fd_pr__cap_mim_m3_1, w x w). grid[r][c] = unit net (bottom plate,
    met3) or `dummy`; the top plates (met4 over mimcapcontact) are joined into `com` by a met4 mesh.
    Each bottom plate has a met3 tab down into the row gap, via2 onto its net's met2 track."""

    PLATE = 0.2      # met3 bottom plate enclosure of capm (gencell value)
    CONT = 0.2       # capm enclosure of mimcapcontact
    GAPX = 1.6       # capm to capm in x (plate 0.2 + capm-to-unrelated-met3 1.34)
    CAPM_M3 = 1.40

    def __init__(self, grid, w, com="COM", dummy="DUM", dummy_net="VSS"):
        self.grid, self.w, self.com, self.dummy, self.dummy_net = grid, w, com, dummy, dummy_net
        self.fingers, self.dummies = [], []

    def draw(self, c, x0=0.0, y0=0.0):
        w, P = self.w, self.PLATE
        R, C = len(self.grid), len(self.grid[0])
        px = w + self.GAPX
        tracks = {}
        y = y0
        rows_y = []
        for r in range(R):
            nets = []
            for t in self.grid[r]:
                n = self.dummy_net if t == self.dummy else t
                if n not in nets:
                    nets.append(n)
            ytr = {n: y + (len(nets) - 1 - i) * TP + TW / 2 for i, n in enumerate(nets)}
            ycap = y + len(nets) * TP + 0.2 + P + 0.2       # capm bottom (tab region above the band)
            rows_y.append(ycap)
            for cc, t in enumerate(self.grid[r]):
                n = self.dummy_net if t == self.dummy else t
                xc = x0 + cc * px
                cap = (xc, ycap, xc + w, ycap + w)
                c.paint("metal3", cap[0] - P, cap[1] - P, cap[2] + P, cap[3] + P)
                c.paint("mimcap", *cap)
                c.paint("mimcapcontact", cap[0] + self.CONT, cap[1] + self.CONT, cap[2] - self.CONT, cap[3] - self.CONT)
                c.paint("metal4", cap[0] + self.CONT - 0.005, cap[1] + self.CONT - 0.005, cap[2] - self.CONT + 0.005, cap[3] - self.CONT + 0.005)
                # bottom-plate tab (met3) down to the net's track, via2 on it
                xt = xc + w / 2
                yt = ytr[n]
                c.paint("metal3", xt - 0.19, yt - 0.19, xt + 0.19, cap[1] - P)
                via2(c, xt, yt)
                tracks.setdefault(n, []).append(["cap", r, yt, xt])
                name = t if t != self.dummy else f"CDUM{len(self.dummies)}"
                if t == self.dummy:
                    self.dummies.append(name)
                self.fingers.append({"dev": name, "row": r, "k": cc, "x": round(xc + w / 2, 3), "y": round(ycap + w / 2, 3),
                                     "dummy": t == self.dummy})
            y = ycap + w + P + self.CAPM_M3 + 0.05
        # met4 mesh of top plates: horizontal straps between neighbours, vertical straps between rows
        sw = min(1.0, w - 2 * self.CONT)
        for r in range(R):
            yc = rows_y[r] + w / 2
            c.paint("metal4", x0 + self.CONT, yc - sw / 2, x0 + (C - 1) * px + w - self.CONT, yc + sw / 2)
        for cc in range(C):
            xc = x0 + cc * px + w / 2
            c.paint("metal4", xc - sw / 2, rows_y[0] + w / 2, xc + sw / 2, rows_y[-1] + w / 2)
        self.x1 = x0 + (C - 1) * px + w
        self.top = rows_y[-1] + w
        c.label(self.com, "metal4", x0 + w / 2 - 0.3, rows_y[-1] + w / 2 - 0.3, x0 + w / 2 + 0.3, rows_y[-1] + w / 2 + 0.3,
                port=getattr(self, "com_port", True))
        self.rows_y = rows_y
        return tracks


# ------------------------------------------------------------------------------------------ PNPs
PNP_CELL = "sky130_fd_pr__rf_pnp_05v5_W3p40L3p40"
PNP_SIZE = 6.7
PNP_EM = (1.825, 1.825, 4.875, 4.875)             # emitter met1 (cell coords)
PNP_ROWS = ((0.375, 0.80, 5.90), (1.125, 1.45, 5.25))   # mcon rows on collector / base ring bottom edges
PNP_BAR = (0.75, 0.205, 5.95, 1.295)              # met1 bar joining both rings (base = collector)


class PnpArray:
    """Grid of abutted PNP cells. grid[r][c] = emitter net or `dummy` (emitter tied to the bar net).
    Collector and base of every cell go to `bar_net` (diode-connected PNPs, as in a bandgap core)."""

    GAP = 0.4        # cells 0.4 um apart (abutted cells are merged into one device by KLayout's LVS deck)

    def __init__(self, grid, dummy="DUM", bar_net="VSS"):
        self.grid, self.dummy, self.bar_net = grid, dummy, bar_net
        self.fingers, self.dummies = [], []

    def draw(self, c, x0=0.0, y0=0.0):
        R, C = len(self.grid), len(self.grid[0])
        S = PNP_SIZE + self.GAP
        tracks = {}
        for r in range(R):
            yb = y0 + r * S
            nets = []
            for t in self.grid[r]:
                if t != self.dummy and t not in nets:
                    nets.append(t)
            # emitter tracks inside the emitter band, spread evenly
            band = (PNP_EM[1] + 0.35, PNP_EM[3] - 0.35)
            k = len(nets)
            ytr = {n: sn(yb + (band[0] + (band[1] - band[0]) * (i + 0.5) / k)) for i, n in enumerate(nets)}
            ybar = yb + (PNP_BAR[1] + PNP_BAR[3]) / 2
            for cc, t in enumerate(self.grid[r]):
                xb = x0 + cc * S
                c.getcell(PNP_CELL, xb, yb, f"XQ{r}_{cc}")
                c.paint("metal1", xb + PNP_EM[0], yb + PNP_EM[1], xb + PNP_EM[2], yb + PNP_EM[3])
                for yy, xa, xz in PNP_ROWS:
                    xx = xa
                    while xx + 0.17 <= xz + 1e-6:
                        c.paint("viali", xb + xx, yb + yy - 0.085, xb + xx + 0.17, yb + yy + 0.085)
                        xx += 0.36
                c.paint("metal1", xb + PNP_BAR[0], yb + PNP_BAR[1], xb + PNP_BAR[2], yb + PNP_BAR[3])
                if cc + 1 < C:                                  # bar continues into the next cell
                    c.paint("metal1", xb + PNP_BAR[2] - 0.1, yb + PNP_BAR[1], xb + S + PNP_BAR[0] + 0.1, yb + PNP_BAR[3])
                xe = xb + (PNP_EM[0] + PNP_EM[2]) / 2
                if t == self.dummy:
                    name = f"XQDUM{len(self.dummies)}"
                    self.dummies.append(name)
                    c.paint("metal1", xe - 0.4, yb + PNP_BAR[3] - 0.1, xe + 0.4, yb + PNP_EM[1] + 0.1)   # emitter -> bar
                else:
                    name = f"XQ{r}_{cc}"
                    via1(c, xe, ytr[t])
                    tracks.setdefault(t, []).append(["e", r, ytr[t], xe])
                self.fingers.append({"dev": name, "net": t, "row": r, "k": cc, "x": round(xb + S / 2, 3),
                                     "y": round(yb + S / 2, 3), "dummy": t == self.dummy})
            via1(c, x0 + C * S - self.GAP - 1.0, ybar)
            tracks.setdefault(self.bar_net, []).append(["bar", r, ybar, x0 + C * S - self.GAP - 1.0])
        # collector rings stop 0.13 um inside each cell, so with the 0.4 um gap neighbouring rings are 0.66 um
        # apart (>= 0.27 diffusion spacing) and stay separate shapes, one per device, each tied by its own bar
        self.x1 = x0 + C * S - self.GAP
        self.top = y0 + R * S - self.GAP
        return tracks
