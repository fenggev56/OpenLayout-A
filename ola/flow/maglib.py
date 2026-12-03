"""Helpers for driving Magic from Python: run a Tcl script headless and read .mag geometry.

Magic stores a cell as maximal horizontal tiles per layer; shapes() merges touching tiles of one
layer back into connected shapes and returns their bounding boxes in um.
"""
import os, re, subprocess, time

PDK = os.environ["PDKPATH"]
RC = os.path.join(PDK, "libs.tech/magic/sky130A.magicrc")


def run_magic(tcl, cwd, log):
    """Run a Tcl script in headless Magic (stdin closed so an error cannot hang it); return seconds."""
    cwd = os.path.abspath(cwd)
    path = os.path.join(cwd, log + ".tcl")
    open(path, "w").write(tcl + "\nquit -noprompt\n")
    t0 = time.time()
    r = subprocess.run(["magic", "-dnull", "-noconsole", "-rcfile", RC, path], cwd=cwd,
                       stdin=subprocess.DEVNULL, capture_output=True, text=True, timeout=1800)
    dt = time.time() - t0
    open(os.path.join(cwd, log + ".log"), "w").write(r.stdout + r.stderr)
    return dt, r.stdout + r.stderr


def read_mag(path):
    """{layer: [(x1, y1, x2, y2), ...]} in internal units, plus the scale (um per unit)."""
    rects, layer, scale = {}, None, 0.005
    for line in open(path):
        if line.startswith("magscale"):
            a, b = map(int, line.split()[1:3])
            scale = 0.01 * a / b
        elif line.startswith("<<"):
            layer = line.split()[1]
        elif line.startswith("rect") and layer:
            rects.setdefault(layer, []).append(tuple(map(int, line.split()[1:5])))
    return rects, scale


def shapes(path, layer):
    """Connected shapes of one layer as bounding boxes in um, sorted by x then y."""
    rects, s = read_mag(path)
    rs = rects.get(layer, [])
    parent = list(range(len(rs)))
    def find(i):
        while parent[i] != i:
            parent[i] = parent[parent[i]]
            i = parent[i]
        return i
    for i, a in enumerate(rs):
        for j in range(i):
            b = rs[j]
            if a[0] <= b[2] and b[0] <= a[2] and a[1] <= b[3] and b[1] <= a[3] and \
               (min(a[2], b[2]) > max(a[0], b[0]) or min(a[3], b[3]) > max(a[1], b[1])):
                parent[find(i)] = find(j)
    groups = {}
    for i, r in enumerate(rs):
        groups.setdefault(find(i), []).append(r)
    boxes = [(min(r[0] for r in g) * s, min(r[1] for r in g) * s,
              max(r[2] for r in g) * s, max(r[3] for r in g) * s) for g in groups.values()]
    return sorted((tuple(round(v, 3) for v in b) for b in boxes), key=lambda b: (b[0], b[1]))


def bbox(path):
    rects, s = read_mag(path)
    allr = [r for k, v in rects.items() if k not in ("checkpaint",) for r in v]
    return tuple(round(v * s, 3) for v in (min(r[0] for r in allr), min(r[1] for r in allr),
                                           max(r[2] for r in allr), max(r[3] for r in allr)))
