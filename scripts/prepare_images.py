#!/usr/bin/env python3
"""The pictures a layout engineer gets with a design, written into designs/<name>/images/ (an import script: it reads Test_data).

  python3 scripts/prepare_images.py [design ...]          default: every design in designs/

Cell designs (amplifier, comparator, mirror ...): `schematic_labelled.png`
    the device-level schematic of the benchmark (its xschem sheet, with every connection) and on it the layout labels of the
    design's own notes: a coloured box around every device of a matched group, thick coloured wires for the matched, sensitive
    and noisy nets, and a notes panel (groups, dummies, nets, targets).
Hierarchical designs (the PLLs):
    `top_block_diagram.png`   generated from designs/<name>/hier.json: one box per block (instance, cell, role, devices), an
                              arrow for every net between blocks in the direction the signal flows (a pin that only reaches
                              gates is an input, one that reaches a drain or source an output), the feedback path drawn
                              back under the forward path, external pins at the edges. Not a tool screenshot.
    `block_<cell>.png`        the labelled sheet of each cell as prepared in Test_data (.../paper_designs/<pll>/layout/png):
                              matched groups boxed, guard rings, critical nets thick, notes panel.
`images.json` lists them (file, kind, cell, title, how to read it). The agents get these pictures with their task
(ola/design.py Design.images, tool `view_schematic`). Needs PIL, matplotlib and rsvg-convert.
"""
import json, os, re, shutil, subprocess, sys, tempfile, textwrap
from PIL import Image, ImageDraw, ImageFont
Image.MAX_IMAGE_PIXELS = None
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
from ola import config as C

PLL_SRC = os.path.join(C.SOURCE_DATA, "pll_layout_opt", "dataset_building", "pll", "paper_designs")
MAXSIDE = 2400                                              # longer side of a stored picture
GROUP_COL = [(214, 39, 40), (31, 119, 180), (148, 42, 163), (20, 140, 60), (200, 110, 0), (0, 140, 150), (150, 80, 30), (90, 90, 200)]
NET_COL = {"matched": (200, 30, 150), "sensitive": (214, 39, 40), "noisy": (230, 130, 0)}
SUPPLY = re.compile(r"^(A|D)?(VDD|VSS|GND|VCC|VREG)\w*$", re.I)


def font(size, bold=False):
    from matplotlib import font_manager
    return ImageFont.truetype(font_manager.findfont(font_manager.FontProperties(family="DejaVu Sans", weight="bold" if bold else "normal")), size)


def dashed_rect(d, box, col, width=4, dash=14):
    x0, y0, x1, y1 = box
    for (ax, ay, bx, by) in ((x0, y0, x1, y0), (x1, y0, x1, y1), (x1, y1, x0, y1), (x0, y1, x0, y0)):
        n = max(1, int((abs(bx - ax) + abs(by - ay)) / dash))
        for i in range(0, n, 2):
            d.line((ax + (bx - ax) * i / n, ay + (by - ay) * i / n, ax + (bx - ax) * min(i + 1, n) / n, ay + (by - ay) * min(i + 1, n) / n), fill=col, width=width)


def panel(lines, width, title_size=34, size=22):
    """A notes panel: lines of (style, text); style: title | head | group<i> | net:<class> | text | dim."""
    f, fb, fh, ft = font(size), font(size, True), font(size + 4, True), font(title_size, True)
    wrapw = int(width / (size * 0.56))
    rows = []
    for style, text in lines:
        if style == "title":
            rows.append((ft, (200, 30, 30), text, 14))
        elif style == "head":
            rows.append((fh, (30, 30, 30), text, 16))
        else:
            col = (40, 40, 40)
            if style.startswith("group"):
                col = GROUP_COL[int(style[5:]) % len(GROUP_COL)]
            elif style.startswith("net:"):
                col = NET_COL.get(style[4:], (40, 40, 40))
            elif style == "dim":
                col = (110, 110, 110)
            for k, w in enumerate(textwrap.wrap(text, wrapw, subsequent_indent="    ") or [""]):
                rows.append((fb if (k == 0 and style != "text" and style != "dim") else f, col, w, 2))
    h = sum(r[0].size + 8 + r[3] for r in rows) + 40
    im = Image.new("RGB", (width, h), "white")
    d, y = ImageDraw.Draw(im), 20
    for fnt, col, text, gap in rows:
        y += gap
        d.text((24, y), text, font=fnt, fill=col)
        y += fnt.size + 8
    return im


# ------------------------------------------------------------------------------------------------ cell designs
def cell_image(name, out_dir):
    D = json.load(open(os.path.join(ROOT, "designs", name, "design.json")))
    src = os.path.join(C.TEST_DATA, D["level"], D["category"], name)
    svg, sch = os.path.join(src, "schematic.svg"), os.path.join(src, name + ".sch")
    if not os.path.exists(svg):
        return None
    Z = 3.0
    tmp = tempfile.mkdtemp()
    png = os.path.join(tmp, "s.png")
    subprocess.run(["rsvg-convert", "-z", str(Z), "-b", "white", "-o", png, svg], check=True)
    im = Image.open(png).convert("RGB")
    shutil.rmtree(tmp, ignore_errors=True)
    notes = D.get("notes") or {}
    groups = [g for g in notes.get("matching") or [] if g.get("devices")]
    pairs = notes.get("matched_net_pairs") or []
    ncls = {}
    for n in notes.get("noisy_nets") or []:
        ncls[n] = "noisy"
    for n in notes.get("sensitive_nets") or []:
        ncls[n] = "sensitive"
    for a, b in pairs:
        ncls[a] = ncls[b] = "matched"
    drawn = False
    if os.path.exists(sch):                                 # the sheet's own coordinates -> pixels (wires are exported in file order)
        wires, comps = [], {}
        for l in open(sch):
            m = re.match(r"N (-?[\d.]+) (-?[\d.]+) (-?[\d.]+) (-?[\d.]+) \{(.*)\}", l)
            if m:
                lab = re.search(r"lab=(\S+?)[ }]", m.group(5) + " ")
                wires.append(([float(m.group(i)) for i in range(1, 5)], lab.group(1) if lab else None))
            m = re.match(r"C \{([^}]*)\} (-?[\d.]+) (-?[\d.]+) (\d) (\d) \{(.*)", l)
            if m and re.search(r"(fet|res|cap|pnp|npn)", m.group(1)):
                nm = re.search(r"name=(\S+)", m.group(6))
                if nm:
                    comps[nm.group(1)] = (float(m.group(2)), float(m.group(3)), m.group(1))
        paths = [[float(x) for x in re.findall(r"-?[\d.]+", p)] for p in re.findall(r'<path class="l1" d="(M[^"Zz]*L[^"Zz]*)"', open(svg).read())]
        paths = [p for p in paths if len(p) == 4]
        if wires and len(paths) >= len(wires):
            # the exported wires are the same set as the sheet's (not always in the same order): fit scale and offset on the
            # two bounding boxes, then check that every wire end of the sheet lands on a wire end of the picture
            wx = [w[k] for w, _ in wires for k in (0, 2)]
            wy = [w[k] for w, _ in wires for k in (1, 3)]
            px = [p[k] for p in paths for k in (0, 2)]
            py = [p[k] for p in paths for k in (1, 3)]
            sx = (max(px) - min(px)) / max(1e-9, max(wx) - min(wx))
            sy = (max(py) - min(py)) / max(1e-9, max(wy) - min(wy))
            ox, oy = min(px) - sx * min(wx), min(py) - sy * min(wy)
            ends = {(round(p[k], 1), round(p[k + 1], 1)) for p in paths for k in (0, 2)}
            near = lambda x, y: any((round(x + dx, 1), round(y + dy, 1)) in ends for dx in (-0.1, 0, 0.1) for dy in (-0.1, 0, 0.1))
            hit = sum(near(sx * w[k] + ox, sy * w[k + 1] + oy) for w, _ in wires for k in (0, 2))
            err = 0.0 if hit >= 0.95 * 2 * len(wires) else 9.0
            if err < 1.0 and abs(sx - sy) < 0.01:
                T = lambda x, y: ((sx * x + ox) * Z, (sy * y + oy) * Z)
                d = ImageDraw.Draw(im)
                for w, lab in wires:                        # the matched / sensitive / noisy nets as thick wires
                    if lab in ncls:
                        d.line(T(w[0], w[1]) + T(w[2], w[3]), fill=NET_COL[ncls[lab]], width=7)
                f = font(20, True)
                for gi, g in enumerate(groups):
                    col = GROUP_COL[gi % len(GROUP_COL)]
                    for dev in g["devices"]:
                        c = comps.get(dev) or comps.get(dev.lstrip("X")) or comps.get(re.sub(r"^X", "", dev))
                        if not c:
                            continue
                        x, y = T(c[0], c[1])
                        hw, hh = 34 * sx * Z, 40 * sy * Z
                        dashed_rect(d, (x - hw, y - hh, x + hw, y + hh), col)
                        d.text((x - hw + 4, y - hh - 24), f"G{gi + 1}", font=f, fill=col)
                drawn = True
    L = [("title", f"LAYOUT NOTES  {name}"), ("text", f"Role: {D.get('title', '')}. {D.get('description', '')}"), ("head", "Groups (devices that must match)")]
    for gi, g in enumerate(groups):
        L.append((f"group{gi}", f"[G{gi + 1}] matched: {', '.join(g['devices'])}"))
        L.append(("text", "    " + str(g.get("note", ""))))
    if not groups:
        L.append(("text", "none stated"))
    L.append(("head", "Dummies and protection"))
    L.append(("text", "Dummy fingers at both ends of every row of a matched group; a matched group shares one guard ring (p+ to VSS for NMOS, n-well to VDD for PMOS)."))
    L.append(("head", "Nets"))
    for a, b in pairs:
        L.append(("net:matched", f"{a} / {b} [MATCHED PAIR]"))
        L.append(("text", "    same wire length, layers, neighbours and load on both; the same dummies and coupling to clocked nets"))
    sens = [n for n in notes.get("sensitive_nets") or [] if ncls.get(n) == "sensitive"]
    if sens:
        L.append(("net:sensitive", f"{', '.join(sens)} [SENSITIVE]"))
        L.append(("text", "    short, away from clocked wires"))
    if notes.get("noisy_nets"):
        L.append(("net:noisy", f"{', '.join(notes['noisy_nets'])} [NOISY / CLOCKED]"))
        L.append(("text", "    keep away from the sensitive nets, or at the same distance from both nets of a matched pair"))
    L.append(("text", f"Supplies: {', '.join(notes.get('supply_nets') or [])}" + (f"; bias: {', '.join(notes['bias_nets'])}" if notes.get("bias_nets") else "")))
    req = D.get("requirement") or {}
    if req.get("text"):
        L += [("head", "Targets after layout"), ("text", req["text"])]
    L.append(("dim", "Legend: dashed boxes G1, G2 ... = matched groups (same colour = same group); thick magenta wires = matched net pairs, red = sensitive, orange = noisy / clocked."
              + ("" if drawn else " (The groups could not be drawn on this sheet; they are listed here.)")))
    P = panel(L, 1150)
    W, H = im.size[0] + P.size[0], max(im.size[1], P.size[1])
    out = Image.new("RGB", (W, H), "white")
    out.paste(im, (0, 0))
    out.paste(P, (im.size[0], 0))
    s = min(1.0, MAXSIDE / max(out.size))
    if s < 1:
        out = out.resize((int(W * s), int(H * s)), Image.LANCZOS)
    f = os.path.join(out_dir, "schematic_labelled.png")
    out.save(f, optimize=True)
    return [{"file": "schematic_labelled.png", "kind": "schematic", "cell": name, "title": f"{name}: device-level schematic with layout labels",
             "how_to_read": "Every device and connection of the cell. Dashed boxes G1, G2 ... mark the devices of a matched group (same colour = same group). "
                            "Thick magenta wires are matched net pairs, red wires sensitive nets, orange wires noisy or clocked nets. The panel on the "
                            "right lists the groups, the dummies, the nets and the targets.", "labels_drawn_on_sheet": drawn}]


# ------------------------------------------------------------------------------------------------ hierarchical designs
def port_roles(cells, cell, memo):
    """{port: 'in' | 'out' | 'pas' | 'sup'} from what the port reaches inside the cell (gates only = input)."""
    if cell in memo:
        return memo[cell]
    memo[cell] = {}
    c = cells[cell]
    reach = {p: set() for p in c["ports"]}
    for i in c["insts"]:
        if i["ref"] in cells:
            sub = port_roles(cells, i["ref"], memo)
            for p, n in zip(cells[i["ref"]]["ports"], i["nodes"]):
                if n in reach:
                    reach[n].add({"in": "g", "out": "ds", "pas": "p", "sup": "b"}.get(sub.get(p), "p"))
        else:
            kinds = ["ds", "g", "ds", "b"] if "fet" in i["ref"] else (["p"] * len(i["nodes"]))
            for k, n in zip(kinds, i["nodes"]):
                if n in reach:
                    reach[n].add(k)
    out = {}
    for p, r in reach.items():
        out[p] = "sup" if SUPPLY.match(p) or r <= {"b"} else "out" if "ds" in r else "in" if "g" in r else "pas"
    memo[cell] = out
    return out


def n_devices(cells, cell):
    return sum(n_devices(cells, i["ref"]) if i["ref"] in cells else 1 for i in cells[cell]["insts"])


def block_diagram(name, out_dir, roles):
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    from matplotlib.patches import FancyBboxPatch, FancyArrowPatch
    H = json.load(open(os.path.join(ROOT, "designs", name, "hier.json")))
    D = json.load(open(os.path.join(ROOT, "designs", name, "design.json")))
    cells, top = H["cells"], H["cells"][H["top"]]
    memo = {}
    insts = [i for i in top["insts"] if i["ref"] in cells]
    ntype = lambda n: (D.get("nets", {}).get(n) or {}).get("type", "signal")
    is_sup = lambda n: bool(SUPPLY.match(n)) or ntype(n) == "supply"
    conn = {}                                               # net -> [(inst, port, role)]
    for i in insts:
        pr = port_roles(cells, i["ref"], memo)
        for p, n in zip(cells[i["ref"]]["ports"], i["nodes"]):
            if not is_sup(n) and pr.get(p) != "sup":
                conn.setdefault(n, []).append((i["name"], p, pr.get(p, "pas")))
    edges = []                                              # (from, to, net, directed)
    ext_in, ext_out = {}, {}
    for n, cs in conn.items():
        drv = [c for c in cs if c[2] == "out"]
        rcv = [c for c in cs if c[2] == "in"]
        pas = [c for c in cs if c[2] == "pas"]
        srcs = drv or pas[:1]
        for s in srcs:
            for r in rcv + [p for p in pas if p is not s and drv]:
                if r[0] != s[0]:
                    edges.append((s[0], r[0], n, True))
        if not drv and len(pas) > 1:
            for a, b in zip(pas, pas[1:]):
                edges.append((a[0], b[0], n, False))
        if n in top["ports"]:
            (ext_out if drv else ext_in).setdefault(n, [c[0] for c in (drv or cs)])
            if not drv:
                ext_in[n] = [c[0] for c in cs]
    names = [i["name"] for i in insts]
    succ = {a: [] for a in names}
    for a, b, n, d_ in edges:
        if d_:
            succ[a].append(b)
    # the forward path starts where the reference (or input clock) enters; bias and control pins do not start a path
    start = [x for n, xs in ext_in.items() if re.match(r"^(F?REF|CLK|CK|CKIN|IN|VIN|INP)\w*$", n, re.I) for x in xs] \
        or [x for n, xs in ext_in.items() if ntype(n) == "clock" for x in xs] or names[:1]
    rank, order, seen = {}, [], set()
    stack = list(dict.fromkeys(start))
    for s in stack:
        rank[s] = 0
    # ranks along the forward path: breadth first from the blocks the reference enters; an edge back to a block already ranked is feedback
    queue = list(stack)
    while queue:
        a = queue.pop(0)
        for b in succ[a]:
            if b not in rank:
                rank[b] = rank[a] + 1
                queue.append(b)
    for a in names:                                         # blocks the reference never reaches (bias): beside their first reader
        if a not in rank:
            reads = [rank[b] for b in succ[a] if b in rank]
            rank[a] = max(0, min(reads) - 1) if reads else 0
    cols = {}
    for a in names:
        cols.setdefault(rank[a], []).append(a)
    ncol, nrow = max(cols) + 1, max(len(v) for v in cols.values())
    BW, BH, GX, GY = 2.9, 1.6, 1.25, 1.0
    pos = {}
    for r, v in cols.items():
        for k, a in enumerate(v):
            pos[a] = (1.6 + r * (BW + GX), -(k * (BH + GY)) - (nrow - len(v)) * (BH + GY) / 2)
    fw, fh = 1.6 + ncol * (BW + GX) + 1.2, nrow * (BH + GY) + 3.4
    fig, ax = plt.subplots(figsize=(fw * 0.8, fh * 0.8), dpi=150)
    ymin = -(nrow - 1) * (BH + GY) - BH
    ax.set_xlim(-0.4, fw)
    ax.set_ylim(ymin - 2.4, BH + 1.5)
    ax.axis("off")
    COL = {"clock": "#e08200", "bias": "#1f77b4", "differential_pair": "#c81e96", "signal": "#333333"}
    ncol_of = lambda n: "#d62728" if (D.get("nets", {}).get(n) or {}).get("sensitive") and ntype(n) != "clock" else COL.get(ntype(n), "#333333")
    by_ref = {i["name"]: i["ref"] for i in insts}
    for a, (x, y) in pos.items():
        ax.add_patch(FancyBboxPatch((x, y - BH), BW, BH, boxstyle="round,pad=0.02,rounding_size=0.08", fc="#f4f7fb", ec="#2c5d93", lw=1.8))
        ax.text(x + BW / 2, y - 0.22, a, ha="center", va="top", fontsize=12, weight="bold")
        ax.text(x + BW / 2, y - 0.52, f"cell {by_ref[a]}  ({n_devices(cells, by_ref[a])} devices)", ha="center", va="top", fontsize=8.5, color="#444")
        role = roles.get(by_ref[a], "")
        ax.text(x + BW / 2, y - 0.78, "\n".join(textwrap.wrap(role, 41)[:4]) + (" ..." if len(textwrap.wrap(role, 41)) > 4 else ""), ha="center", va="top", fontsize=5.8, color="#333", linespacing=1.15)
    fb_k, lab_seen = 0, {}
    for a, b, n, d_ in edges:
        (xa, ya), (xb, yb) = pos[a], pos[b]
        c = ncol_of(n)
        forward = rank[b] > rank[a] or (rank[a] == rank[b] and not d_)
        if forward or rank[a] == rank[b]:
            p0, p1 = ((xa + BW, ya - BH / 2), (xb, yb - BH / 2)) if rank[b] > rank[a] else ((xa + BW / 2, ya - BH), (xb + BW / 2, yb))
            ax.add_patch(FancyArrowPatch(p0, p1, arrowstyle="-|>" if d_ else "-", mutation_scale=13, lw=1.6, color=c,
                                         connectionstyle="arc3,rad=0.0" if abs(p0[1] - p1[1]) < 0.05 or rank[a] == rank[b] else "arc3,rad=0.12"))
            k = lab_seen.setdefault((a, b), 0)
            lab_seen[(a, b)] += 1
            ax.text((p0[0] + p1[0]) / 2, (p0[1] + p1[1]) / 2 + 0.13 + 0.2 * k, n, ha="center", va="bottom", fontsize=8, color=c,
                    bbox=dict(fc="white", ec="none", pad=0.6, alpha=0.85))
        else:                                               # feedback: down, back under the diagram, up into the earlier block
            fb_k += 1
            yb_ = ymin - 0.45 - 0.42 * fb_k
            xs, xe = xa + BW * (0.35 + 0.1 * (fb_k % 4)), xb + BW * (0.3 + 0.1 * (fb_k % 4))
            ax.plot([xs, xs, xe, xe], [ya - BH, yb_, yb_, yb - BH - 0.02], color=c, lw=1.6, ls=(0, (5, 2)))
            ax.add_patch(FancyArrowPatch((xe, yb_ + 0.3), (xe, yb - BH), arrowstyle="-|>", mutation_scale=13, lw=1.6, color=c))
            ax.text((xs + xe) / 2, yb_ + 0.05, f"{n}  (feedback)", ha="center", va="bottom", fontsize=8, color=c, bbox=dict(fc="white", ec="none", pad=0.6, alpha=0.85))
    npin = {}
    for n in top["ports"]:                                  # external pins: a tag above the block, inputs at its left, outputs at its right
        if is_sup(n):
            continue
        cs = conn.get(n, [])
        drv = [c for c in cs if c[2] == "out"]
        tgt = (drv or cs)
        if not tgt:
            continue
        blk = tgt[0][0]
        x, y = pos[blk]
        c = ncol_of(n)
        k = npin.setdefault((blk, bool(drv)), 0)
        npin[(blk, bool(drv))] += 1
        if drv:
            px = x + BW - 0.35 - 0.75 * k
            ax.annotate(f"pin {n}", xy=(px, y), xytext=(px, y + 0.5), ha="center", va="bottom", fontsize=8.5, weight="bold", color=c,
                        arrowprops=dict(arrowstyle="<|-", color=c, lw=1.5))
        elif rank[blk] == 0:
            py = y - BH * (0.3 + 0.4 * (k % 2))
            ax.annotate(f"pin {n}", xy=(x, py), xytext=(x - 1.25, py + 0.3 * (k // 2)), ha="center", va="center", fontsize=8.5, weight="bold", color=c,
                        arrowprops=dict(arrowstyle="-|>", color=c, lw=1.5))
        else:
            px = x + 0.35 + 0.75 * k
            ax.annotate(f"pin {n}", xy=(px, y), xytext=(px, y + 0.5), ha="center", va="bottom", fontsize=8.5, weight="bold", color=c,
                        arrowprops=dict(arrowstyle="-|>", color=c, lw=1.5))
    flow = " -> ".join("/".join(cols[r]) for r in sorted(cols))
    ax.text(0.0, BH + 1.25, f"{name}: top-level block diagram", fontsize=16, weight="bold", va="top")
    ax.text(0.0, BH + 0.75, f"Signal flow (left to right): {flow}", fontsize=9, va="top", color="#333", wrap=True)
    sup = [n for n in top["ports"] if is_sup(n)]
    ax.text(0.0, ymin - 0.5 - 0.42 * (fb_k + 1.2), "Arrows: one per net between two blocks, pointing from the block that drives it to the block that reads it; dashed = feedback path. "
            "Colours: orange = clock, red = sensitive, blue = bias, magenta = matched / differential, black = other signal.\n"
            f"Supplies (not drawn, every block has them): {', '.join(sup)}. Every cell's own sheet (view_schematic(cell)) shows its devices.",
            fontsize=8, va="top", color="#444")
    f = os.path.join(out_dir, "top_block_diagram.png")
    fig.savefig(f, dpi=150, bbox_inches="tight", facecolor="white")
    plt.close(fig)
    return {"file": "top_block_diagram.png", "kind": "block_diagram", "cell": H["top"], "title": f"{name}: top-level block diagram (blocks, connections, signal flow)",
            "how_to_read": "One box per block instance (name, cell, number of devices, role). An arrow is a net between two blocks and points from the "
                           "driver to the reader; dashed arrows under the diagram are the feedback path. Orange = clock, red = sensitive, blue = bias, "
                           "magenta = matched pair. Blocks are in columns in the order the signal passes them, left to right.",
            "signal_flow": flow, "blocks": {a: by_ref[a] for a in names}}


def pll_images(name, out_dir):
    H = json.load(open(os.path.join(ROOT, "designs", name, "hier.json")))
    topo = (H.get("source") or {}).get("topology")
    src = os.path.join(PLL_SRC, topo, "layout")
    roles = {}
    try:
        ann = json.load(open(os.path.join(src, "annotations.json")))
        for k, v in (ann.get("cells") or {}).items():
            if isinstance(v, dict) and v.get("role"):
                roles[re.sub(rf"^{topo}_", "", k)] = v["role"]
    except Exception:
        pass
    out = [block_diagram(name, out_dir, roles)]
    for cell in H["cells"]:
        if cell == H["top"]:
            continue
        f = next((p for p in (os.path.join(src, "png", f"{cell}.png"), os.path.join(src, "png", f"{topo}_{cell}.png")) if os.path.exists(p)), None)
        if not f:
            continue
        im = Image.open(f).convert("RGB")
        s = min(1.0, MAXSIDE / max(im.size))
        if s < 1:
            im = im.resize((int(im.size[0] * s), int(im.size[1] * s)), Image.LANCZOS)
        im.save(os.path.join(out_dir, f"block_{cell}.png"), optimize=True)
        out.append({"file": f"block_{cell}.png", "kind": "schematic", "cell": cell, "title": f"{name} / cell {cell}: device-level schematic with layout labels",
                    "how_to_read": "The cell's devices and connections. Dashed boxes with a tag = matched groups (red = pairs, switches, ring stages; blue = "
                                   "mirrors and bias; purple = R and C); green double frame = guard ring or own well; thick coloured wires = critical nets. "
                                   "The LAYOUT NOTES panel gives the role of the cell, each group's pattern and dummies, the rings, and a rule per net."})
    return out


def main():
    names = sys.argv[1:] or sorted(n for n in os.listdir(os.path.join(ROOT, "designs")) if os.path.exists(os.path.join(ROOT, "designs", n, "design.json")))
    for name in names:
        out_dir = os.path.join(ROOT, "designs", name, "images")
        os.makedirs(out_dir, exist_ok=True)
        try:
            imgs = pll_images(name, out_dir) if os.path.exists(os.path.join(ROOT, "designs", name, "hier.json")) else cell_image(name, out_dir)
        except Exception as e:
            print(f"{name}: FAILED {e!r}")
            continue
        if not imgs:
            print(f"{name}: no schematic sheet in the test data")
            continue
        for i in imgs:
            i["size_px"] = list(Image.open(os.path.join(out_dir, i["file"])).size)
        json.dump({"design": name, "images": imgs}, open(os.path.join(out_dir, "images.json"), "w"), indent=1)
        print(f"{name}: {len(imgs)} picture(s): " + ", ".join(f"{i['file']} {i['size_px'][0]}x{i['size_px'][1]}" for i in imgs[:4]) + (" ..." if len(imgs) > 4 else ""))


if __name__ == "__main__":
    main()
