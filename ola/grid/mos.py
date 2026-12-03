# Taken over on 2026-11-29 from claude_results/non-skills/flow (row generator); only the import of the sibling module was changed.
# See ola/grid/cell.py for how the engine uses it.
"""Grid-aligned MOS rows for SKY130 (Magic abstract layers).

A row is one or more diffusion strips side by side. A strip is a sequence of contact columns (S/D nets) with
a gate between each pair of columns. Every contact column sits on a routing-grid x, every gate contact on a
routing-grid node, so the router reaches S/D on met1 columns and gates on met1 pads without access stubs.

Vertical structure of a row (grid rows, pitch G):
    r_tap  : substrate / well tap strip (met1 strip = body pin)            (optional, bottom or top)
    r_gb   : bottom gate contact row
    ...    : diffusion with S/D met1 columns (pins on every grid row in between)
    r_gt   : top gate contact row
Consecutive fingers with the same gate net and the same side share one poly bar; runs alternate top / bottom.
"""
import math
from .geom import Cell, G, um

FLAVORS = {
    "sky130_fd_pr__nfet_01v8": dict(diff="ndiff", fet="nmos", dc="ndiffc", tap="psubdiff", tapc="psubdiffcont", well=None, mv=False),
    "sky130_fd_pr__nfet_01v8_lvt": dict(diff="ndiff", fet="nfetlvt", dc="ndiffc", tap="psubdiff", tapc="psubdiffcont", well=None, mv=False),
    "sky130_fd_pr__pfet_01v8": dict(diff="pdiff", fet="pmos", dc="pdiffc", tap="nsubdiff", tapc="nsubdiffcont", well="nwell", mv=False),
    "sky130_fd_pr__pfet_01v8_lvt": dict(diff="pdiff", fet="pfetlvt", dc="pdiffc", tap="nsubdiff", tapc="nsubdiffcont", well="nwell", mv=False),
    "sky130_fd_pr__pfet_01v8_hvt": dict(diff="pdiff", fet="pfethvt", dc="pdiffc", tap="nsubdiff", tapc="nsubdiffcont", well="nwell", mv=False),
    "sky130_fd_pr__nfet_g5v0d10v5": dict(diff="mvndiff", fet="mvnmos", dc="mvndiffc", tap="mvpsubdiff", tapc="mvpsubdiffcont", well=None, mv=True),
    "sky130_fd_pr__pfet_g5v0d10v5": dict(diff="mvpdiff", fet="mvpmos", dc="mvpdiffc", tap="mvnsubdiff", tapc="mvnsubdiffcont", well="nwell", mv=True),
}

CG = 12        # contact to gate (0.06)
CW = 34        # contact width (0.17)
DE = 12        # diffusion beyond contact (0.06)


def is_p(model):
    return FLAVORS[model]["well"] == "nwell"


def finger_pitch(L):
    return int(math.ceil((L + 2 * CG + CW) / G)) * G


def ceil_g(v):
    return int(math.ceil(v / G)) * G


def floor_g(v):
    return int(math.floor(v / G)) * G


def gate_stack(c, x, y, net):
    """Poly contact + li + mcon + met1 pad centred on grid node (x, y). Poly pad drawn by the caller (bar)."""
    c.add("polycont", x - 17, y - 17, x + 17, y + 17, net)
    c.add("locali", x - 33, y - 17, x + 33, y + 17, net)
    c.add("viali", x - 17, y - 17, x + 17, y + 17, net)
    c.add("metal1", x - 32, y - 26, x + 32, y + 26, net)


def tap_strip(c, fl, xa, xb, y, net):
    """Tap strip centred on grid row y from xa to xb (outer diffusion extent)."""
    c.add(fl["tap"], xa, y - 25, xb, y + 25, net)
    c.add(fl["tapc"], xa + 24, y - 17, xb - 24, y + 17, net)
    c.add("locali", xa + 8, y - 17, xb - 8, y + 17, net)
    c.add("viali", xa + 24, y - 17, xb - 24, y + 17, net)
    c.add("metal1", xa + 12, y - 23, xb - 12, y + 23, net)


def mos_row(name, model, W, L, strips, body, tap="bottom", x_start=0, sides=None, min_rows=0, tap_extra=0,
            pad_every=0, pad_dir="r", alternate=True, bottom_gates=()):
    """Build one MOS row.

    strips : list of dicts {cols: [net]*(n+1), gates: [net]*n, devs: [devname]*n}
    W, L   : finger width / length in um
    tap    : 'bottom', 'top', 'both' or None
    Returns (cell, info). info: fingers (dev, d, g, s, x), height, pitch, column x list, gate rows.
    """
    fl = FLAVORS[model]
    Wu, Lu = um(W), max(um(L), 30)
    p = finger_pitch(Lu)
    c = Cell(name)
    y_t = 0
    y_gb = y_t + G if tap in ("bottom", "both") else 0
    yd0 = y_gb + 100
    yd1 = yd0 + Wu
    y_gt = ceil_g(yd1 + 100)
    if min_rows:
        y_gt = max(y_gt, y_gb + min_rows * G)
    y_tt = y_gt + G if tap in ("top", "both") else None
    fingers = []
    xcols = []
    x = x_start
    ext_l, ext_r = None, None
    # --- assign gate sides: runs of equal gate net within a strip alternate top / bottom
    for si, st in enumerate(strips):
        cols, gates, devs = st["cols"], st["gates"], st.get("devs", [None] * len(st["gates"]))
        n = len(gates)
        xs = [x + k * p for k in range(n + 1)]
        xcols.append(xs)
        dx0, dx1 = xs[0] - CW // 2 - DE, xs[-1] + CW // 2 + DE
        ext_l = dx0 if ext_l is None else min(ext_l, dx0)
        ext_r = dx1 if ext_r is None else max(ext_r, dx1)
        c.add(fl["diff"], dx0, yd0, dx1, yd1)
        # contacts, li, mcon, met1 columns
        for k, xc in enumerate(xs):
            net = cols[k]
            c.add(fl["dc"], xc - 17, yd0 + 12, xc + 17, yd1 - 12, net)
            c.add("locali", xc - 17, yd0 + 12 - 16, xc + 17, yd1 - 12 + 16, net)
            c.add("viali", xc - 17, yd0 + 12, xc + 17, yd1 - 12, net)
            c.add("metal1", xc - 23, min(yd0, y_gb + G - 26), xc + 23, max(yd1, y_gt - G + 26), net)
        # runs
        runs = []
        k = 0
        while k < n:
            j = k
            while j + 1 < n and gates[j + 1] == gates[k]:
                j += 1
            runs.append((k, j))
            k = j + 1
        side = "t" if (sides is None or si >= len(sides) or sides[si] is None) else sides[si]
        for ri, (a, b) in enumerate(runs):
            sd = side if (ri % 2 == 0 or not alternate) else ("b" if side == "t" else "t")
            if gates[a] in bottom_gates:
                sd = "b"
            gl = xs[a] + p // 2 - Lu // 2
            gr = xs[b] + p // 2 + Lu // 2
            centre = (xs[a] + xs[b + 1]) / 2.0
            if pad_dir == "l" or (pad_dir == "sym" and centre < 0):
                xc = int(math.floor(centre / G + 1e-9)) * G
            else:
                xc = int(math.ceil(centre / G - 1e-9)) * G
            yg = y_gt if sd == "t" else y_gb
            bx0, bx1 = min(gl, xc - 33), max(gr, xc + 33)
            c.add("poly", bx0, yg - 27, bx1, yg + 27, gates[a])
            gate_stack(c, xc, yg, gates[a])
            if pad_every and b - a + 1 > pad_every:
                # extra gate contacts along long bars (every pad_every fingers, on contact-column positions)
                for f0 in range(a, b + 1, pad_every):
                    xe = xs[f0 + 1] if f0 + 1 <= b else None
                    if xe is not None and abs(xe - xc) >= 2 * G:
                        gate_stack(c, xe, yg, gates[a])
            for f in range(a, b + 1):
                g0 = xs[f] + p // 2 - Lu // 2
                if sd == "t":
                    c.add("poly", g0, yd0 - 26, g0 + Lu, yg - 27, gates[f])
                else:
                    c.add("poly", g0, yg + 27, g0 + Lu, yd1 + 26, gates[f])
                c.add(fl["fet"], g0, yd0, g0 + Lu, yd1, gates[f])
                fingers.append(dict(dev=devs[f], d=cols[f + 1], g=gates[f], s=cols[f], x=xs[f] + p // 2, strip=si,
                                    side=sd))
        x = xs[-1] + max(2 * G, p)
    # taps
    tx0, tx1 = ext_l - 12, ext_r + 12
    if tap in ("bottom", "both"):
        tap_strip(c, fl, tx0 - 30 - tap_extra, tx1 + 30 + tap_extra, y_t, body)
    if tap in ("top", "both"):
        tap_strip(c, fl, tx0 - 30 - tap_extra, tx1 + 30 + tap_extra, y_tt, body)
    top = (y_tt if y_tt is not None else y_gt)
    if fl["well"]:
        enc = 66 if fl["mv"] else 36
        bb = c.bbox()
        c.add("nwell", bb[0] - enc, (y_t - 25 - enc) if tap in ("bottom", "both") else yd0 - enc - 100,
              bb[2] + enc, top + (25 + enc if y_tt is not None else 27 + 20), body)
    info = dict(fingers=fingers, pitch=p, xcols=xcols, y_gb=y_gb, y_gt=y_gt, yd=(yd0, yd1), top=top, model=model,
                W=W, L=L, Lu=Lu)
    return c, info


def guard_ring(c, x0, y0, x1, y1, kind, net, mv=False):
    """Rectangular tap ring whose centre line runs on grid lines x0, x1, y0, y1 (multiples of G).
    kind 'p': p+ substrate ring; 'n': n+ ring with its own n-well (enclosure 0.18 um, well >= 0.84 um wide)."""
    tap, tapc = ("psubdiff", "psubdiffcont") if kind == "p" else ("nsubdiff", "nsubdiffcont")
    if mv:
        tap, tapc = "mv" + tap, "mv" + tapc
    h = 25                     # half width of the diffusion ring (0.25 um)
    sides = [(x0 - h, y0 - h, x1 + h, y0 + h), (x0 - h, y1 - h, x1 + h, y1 + h),
             (x0 - h, y0 - h, x0 + h, y1 + h), (x1 - h, y0 - h, x1 + h, y1 + h)]
    for k, (a, b, cc, d) in enumerate(sides):
        c.add(tap, a, b, cc, d, net)
    # contacts / li / mcon / met1 along each side (horizontal sides full length, vertical sides between)
    for k, (a, b, cc, d) in enumerate(sides):
        if k < 2:
            ca, cb, cc2, cd = a + 24, b + 8, cc - 24, d - 8
        else:
            ca, cb, cc2, cd = a + 8, b + 82, cc - 8, d - 82
        c.add(tapc, ca, cb, cc2, cd, net)
        c.add("viali", ca, cb, cc2, cd, net)
    for (a, b, cc, d) in sides:
        c.add("locali", a + 8, b + 8, cc - 8, d - 8, net)
        c.add("metal1", a + 2, b + 2, cc - 2, d - 2, net)
    if kind == "n":
        e = 66 if mv else 42
        # n-well ring (>= 0.84 wide): outer edge e beyond the diffusion, inner edge e inside
        w0 = max(e, 84 + 2 - (h + e))
        c.add("nwell", x0 - h - e, y0 - h - e, x1 + h + e, y0 + h + e + 70, net)
        c.add("nwell", x0 - h - e, y1 - h - e - 70, x1 + h + e, y1 + h + e, net)
        c.add("nwell", x0 - h - e, y0 - h - e, x0 + h + e + 70, y1 + h + e, net)
        c.add("nwell", x1 - h - e - 70, y0 - h - e, x1 + h + e, y1 + h + e, net)
