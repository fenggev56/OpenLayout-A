# Taken over on 2026-11-29 from claude_results/non-skills/flow (geometry core); only the import of the sibling module was changed.
# See ola/grid/cell.py for how the engine uses it.
"""Geometry core: integer units (1 u = 0.005 um, Magic 'magscale 1 2'), cells, .mag writer.

A Cell holds rectangles per Magic layer (optionally tagged with a net), labels (ports), and child uses.
Rects of different types may overlap: the writer emits layers in PAINT_ORDER so that later (contact /
transistor) types win, which is how Magic resolves paint on the same plane.
"""
import os

U = 0.005            # um per unit
G = 92               # routing grid pitch (0.46 um)


def um(v):
    return int(round(v / U))


def snap(v, g=1):
    return int(round(v / g)) * g


# emission order: base layers first, contact / device types last
PAINT_ORDER = [
    "nwell", "pwell", "dnwell",
    "ndiff", "pdiff", "mvndiff", "mvpdiff",
    "psubdiff", "nsubdiff", "mvpsubdiff", "mvnsubdiff",
    "poly",
    "nmos", "pmos", "nfetlvt", "pfetlvt", "pfethvt", "mvnmos", "mvpmos",
    "ndiffc", "pdiffc", "mvndiffc", "mvpdiffc", "psubdiffcont", "nsubdiffcont", "mvpsubdiffcont", "mvnsubdiffcont",
    "polycont",
    "locali", "viali",
    "metal1", "metal2", "metal3", "metal4", "metal5",
    "via1", "via2", "via3", "via4",
]


class Rect:
    __slots__ = ("layer", "x0", "y0", "x1", "y1", "net")

    def __init__(self, layer, x0, y0, x1, y1, net=None):
        if x0 > x1:
            x0, x1 = x1, x0
        if y0 > y1:
            y0, y1 = y1, y0
        self.layer, self.x0, self.y0, self.x1, self.y1, self.net = layer, int(x0), int(y0), int(x1), int(y1), net

    def moved(self, dx, dy):
        return Rect(self.layer, self.x0 + dx, self.y0 + dy, self.x1 + dx, self.y1 + dy, self.net)

    def box(self):
        return (self.x0, self.y0, self.x1, self.y1)

    def __repr__(self):
        return f"Rect({self.layer},{self.x0},{self.y0},{self.x1},{self.y1},{self.net})"


class Label:
    __slots__ = ("layer", "x", "y", "text", "port")

    def __init__(self, layer, x, y, text, port=True):
        self.layer, self.x, self.y, self.text, self.port = layer, int(x), int(y), text, port


class Use:
    """Placed instance of a child cell (by name, .mag on the search path); transform: translate + optional mirror."""
    __slots__ = ("cell", "name", "dx", "dy", "mx", "my", "bbox")

    def __init__(self, cell, name, dx, dy, bbox, mx=False, my=False):
        self.cell, self.name, self.dx, self.dy, self.mx, self.my, self.bbox = cell, name, int(dx), int(dy), mx, my, bbox


class Cell:
    def __init__(self, name):
        self.name = name
        self.rects = []
        self.labels = []
        self.uses = []
        self.props = {}

    def add(self, layer, x0, y0, x1, y1, net=None):
        r = Rect(layer, x0, y0, x1, y1, net)
        self.rects.append(r)
        return r

    def label(self, layer, x, y, text, port=True):
        self.labels.append(Label(layer, x, y, text, port))

    def merge(self, other, dx=0, dy=0, netmap=None):
        """Copy another cell's rects (translated) into this one; netmap renames nets."""
        for r in other.rects:
            n = r.net
            if netmap is not None and n is not None:
                n = netmap.get(n, n)
            self.rects.append(Rect(r.layer, r.x0 + dx, r.y0 + dy, r.x1 + dx, r.y1 + dy, n))

    def bbox(self, layers=None):
        rs = [r for r in self.rects if layers is None or r.layer in layers]
        bxs = [r.box() for r in rs] + [u.bbox for u in self.uses]
        if not bxs:
            return (0, 0, 0, 0)
        return (min(b[0] for b in bxs), min(b[1] for b in bxs), max(b[2] for b in bxs), max(b[3] for b in bxs))

    def write_mag(self, path):
        by = {}
        for r in self.rects:
            if r.layer.startswith("novia") or (r.net is not None and r.net.startswith("!")):
                continue                        # router-only keep-outs
            by.setdefault(r.layer, []).append(r)
        out = ["magic", "tech sky130A", "magscale 1 2", "timestamp 0"]
        order = PAINT_ORDER + sorted(k for k in by if k not in PAINT_ORDER)
        for lay in order:
            if lay not in by:
                continue
            out.append(f"<< {lay} >>")
            for r in by[lay]:
                if r.x1 > r.x0 and r.y1 > r.y0:
                    out.append(f"rect {r.x0} {r.y0} {r.x1} {r.y1}")
        for u in self.uses:
            out.append(f"use {u.cell} {u.name}")
            a = -1 if u.mx else 1
            e = -1 if u.my else 1
            out.append(f"timestamp 0")
            out.append(f"transform {a} 0 {u.dx} 0 {e} {u.dy}")
            b = u.bbox
            out.append(f"box {b[0]} {b[1]} {b[2]} {b[3]}")
        if self.labels:
            out.append("<< labels >>")
            k = 1
            for lb in self.labels:
                out.append(f"flabel {lb.layer} s {lb.x} {lb.y} {lb.x} {lb.y} 0 FreeSans 80 0 0 0 {lb.text}")
                if lb.port:
                    out.append(f"port {k} nsew")
                    k += 1
        out.append("<< end >>")
        open(path, "w").write("\n".join(out) + "\n")
