"""Top level of a hierarchical design: block instances placed in rows and stacks, their layouts copied into one flat layout
state, and the nets between blocks routed over the blocks and through channels.

Floorplan (decided by the floorplan agent, drawn by `arrange`):

      row 1   [ block ][ block ][ block ]
      channel P0  ============ met4 trunks ============
      row 0   | sub-row 2  [b][b]   |  [          ]
              | channel S0.0.1 ==== |  [   tall   ]        a row holds COLUMNS, left to right; a column is one block or a
              | sub-row 1  [b][b][b]|  [   block  ]        STACK of sub-rows, so small blocks fill the height of a tall one
              | channel S0.0.0 ==== |  [          ]
              | sub-row 0  [b][b]   |  [          ]

  written as rows = [["b b / b b b / b b", "tall block"], ["block", "block", "block"]]

  - A block's pins are met3 columns that run its full height, or, for a net such a column would load too much, a short column
    over the net's own terminals whose met3 track to the block edge is free (rule RT-17 of the block stage).
  - Pins that share a height range (a sub-row and the tall block beside it) are joined by ONE met5 wire across the blocks.
  - Other pins go up or down into the nearest channel (met4 trunk); two channels of a net are joined by a met3 riser at the
    nearest free place, or by a block that stands between them and touches both.
  - A block's outline is not its bounding box. The empty rectangles inside the box (beside a small capacitor that stands next
    to a large array, in the corner of an L-shaped block) are found from the block's real geometry, and small blocks can be
    NESTED there: rows = [["DIV1 DIV2 / PFD", "LF(CP DIV3)"]] puts CP and DIV3 into free areas inside the box of LF.
  - A channel is as high as the tracks in use: `fit` routes once with room for every net, then shrinks every channel to the
    nets that used it and routes again.
  - Every wire goes through the engine's conflict check, so a wrong plan is refused instead of drawn.
"""
import json, os, re, time

import numpy as np

from . import hier as H
from .engine import EngineError

GAP, MARGIN, SP, SPARE, RISER = 2.0, 1.2, 0.4, 0.8, 10.0
PATH_MAX_NETS, PATH_SECONDS, PATH_SECONDS_NET = 24, 480.0, 90.0   # the last-resort path router of the top level (Top._path_route)


def _count(items):
    out = {}
    for h in items:
        out[h[:60]] = out.get(h[:60], 0) + 1
    return out


def free_areas(eng, bb, clearance=2.0, res=0.5, min_side=6.0, min_area=60.0, most=8):
    """Empty rectangles inside the bounding box `bb` of a finished block: [[x, y, w, h], ...] relative to the lower-left corner of
    the box, largest first, each at least `clearance` away from every component, wire and via of the block on every layer.
    Also returns the area the block really occupies (its rectilinear outline, clearance included)."""
    W, Hh = int(np.ceil((bb[2] - bb[0]) / res)), int(np.ceil((bb[3] - bb[1]) / res))
    occ = np.zeros((Hh, W), bool)
    rects = ([r for n in eng.placed_all() for r in eng.outline_rects(n)] + [w["rect"] for w in eng.s["wires"]]
             + [v[k] for v in eng.s["vias"] for k in ("lo_pad", "hi_pad")])
    for r in rects:
        x0, x1 = max(0, int(np.floor((r[0] - clearance - bb[0]) / res))), min(W, int(np.ceil((r[2] + clearance - bb[0]) / res)))
        y0, y1 = max(0, int(np.floor((r[1] - clearance - bb[1]) / res))), min(Hh, int(np.ceil((r[3] + clearance - bb[1]) / res)))
        occ[y0:y1, x0:x1] = True
    outline_area = float(occ.sum()) * res * res
    out = []
    for _ in range(most):                                   # largest empty rectangle, then the largest in what is left, ...
        h, best = np.zeros(W, int), (0, None)
        for y in range(Hh):
            h = np.where(occ[y], 0, h + 1)
            st = []
            for x in range(W + 1):
                cur, start = (int(h[x]) if x < W else 0), x
                while st and st[-1][1] >= cur:
                    s0, hh = st.pop()
                    if hh * (x - s0) > best[0] and hh * res >= min_side and (x - s0) * res >= min_side:
                        best = (hh * (x - s0), (s0, y - hh + 1, x, y + 1))
                    start = s0
                st.append((start, cur))
        if not best[1] or best[0] * res * res < min_area:
            break
        x0, y0, x1, y1 = best[1]
        occ[y0:y1, x0:x1] = True
        out.append([round(x0 * res, 2), round(y0 * res, 2), round((x1 - x0) * res, 2), round((y1 - y0) * res, 2)])
    return out, round(min(outline_area, (bb[2] - bb[0]) * (bb[3] - bb[1])), 1)


class _Blocked(EngineError):
    """A planned connection could not be drawn; `key` names it so the next plan avoids it."""
    def __init__(self, key, msg):
        super().__init__(msg)
        self.key = key


class Top:
    def __init__(self, design, specs):
        self.D, self.specs = design, specs
        self.blocks = {}                                 # instance -> {template, w, h, bbox, pins, inst}
        self.states, self.rows, self.pos, self.channels, self.spine_x = {}, None, {}, [], None
        self.cols, self.lane_of, self.lanes, self.use, self.gap, self.used, self.trial = [], {}, {}, None, GAP, set(), None
        self.inside, self.free_left = {}, {}                 # host block -> blocks nested in its free areas; what is still free
        self._net_deadline = 1e18

    # ------------------------------------------------------------------ block layouts
    def load_block(self, template, state, eng):
        """`state`: finished layout state of the template; `eng`: an Engine on it (for the pin columns and the bbox)."""
        bb = eng.layout_bbox()
        acc = eng.pin_access()
        bad = [n for n, a in acc.items() if not a or not (a["reaches_top"] or a.get("escape_up"))]
        if bad:
            raise ValueError(f"block {template}: pins without a met3 column to the top edge (or a short column with a free track to it): {bad}")
        self.states[template] = state
        # What the block's own design says about its nets decides how its components are drawn (the tracks of two matched nets
        # mirror each other). The top-level design may see fewer pairs (a pair that only exists inside the block), so the
        # block's pairs travel with every copied component: see hier.instantiate and Engine._gen_mos.
        self.pairs = getattr(self, "pairs", {})
        D_, per = eng.design, {}
        allp = [list(p) for p in D_.matched_net_pairs()]
        for cn, c in state["components"].items():             # per component only the pairs between its own nets
            nets = set()
            for t in c.get("devices", []):
                dv = D_.d["devices"].get(t) or D_.d["devices"].get("X" + t) or {}
                nets |= {v for v in dv.values() if isinstance(v, str) and v in D_.nets}
            nets |= {r.get("net") for r in c.get("rings", [])}
            per[cn] = [p for p in allp if p[0] in nets and p[1] in nets]
        self.pairs[template] = per
        # ... and the mirror map each component was drawn with: the top draws the copy the same way (Engine.comp_pairing)
        self.block_pairing = getattr(self, "block_pairing", {})
        bp = {}
        for cn, c in state["components"].items():
            try:
                bp[cn] = eng.comp_pairing(c)
            except KeyError:                                  # not transistors (no D / S / G): never paired
                continue
        self.block_pairing[template] = bp
        pockets, outline_area = free_areas(eng, bb)
        for ins in self.specs[template]["instances"]:
            pins = {}
            for ln, a in acc.items():
                fn = ins["netmap"][ln]
                # a short column (RT-17 of the block stage) ends inside the block: the way from its end to the block edge is free
                # on met3 where "up_free" / "down_free" say so, and the channel router lengthens it along that way only
                pins.setdefault(fn, []).append({"x": round(a["x"] - bb[0], 3), "width": a["width"], "top": round(a["y1"] - bb[1], 3),
                                                "bot": round(a["y0"] - bb[1], 3), "local": ln,
                                                "up_free": bool(a["reaches_top"] or a.get("escape_up")),
                                                "down_free": bool(a["reaches_bottom"] or a.get("escape_down"))})
            self.blocks[ins["name"]] = {"template": template, "w": round(bb[2] - bb[0], 3), "h": round(bb[3] - bb[1], 3), "bbox": bb,
                                        "pins": pins, "inst": ins, "tag": self.specs[template].get("tag"),
                                        "pockets": [list(p) for p in pockets], "outline_area": outline_area}

    # ------------------------------------------------------------------ floorplan
    def net_width(self, net, widths=None):
        return float((widths or {}).get(net, 1.0 if self.D.net_type(net) == "supply" else 0.4))

    FORMAT = ('rows is a list of rows, bottom row first; a row is a list of items, left to right; an item is a block name, or a stack '
              'written as ONE string: the names of each sub-row separated by spaces, sub-rows separated by " / ", bottom sub-row first. '
              'Blocks nested in the free areas inside the box of a block follow it in brackets. '
              'Example: [["DIV1 DIV2 / PFD", "LF(CP DIV3)"], ["VCO", "BUF"]]')

    @staticmethod
    def _parse(rows):
        """rows -> ([[column, ...], ...], {host: [nested blocks]}); a column is a list of sub-rows (bottom to top), a sub-row a
        list of block names. An item of a row is a block name, or a stack: the string "A B / C D" (sub-rows bottom to top), or
        {"stack": [[names of the bottom sub-row], [next], ...]}, or that list of lists itself. "HOST(A B)" nests A and B in the
        free areas inside the box of HOST; {"block": "HOST", "inside": ["A", "B"]} is the same."""
        if isinstance(rows, str):                             # a model wrote the list as text
            try:
                rows = json.loads(rows)
            except ValueError as e:
                raise EngineError(f"rows was given as a text string that is not valid JSON ({e}). Pass a list. " + Top.FORMAT)
        if not isinstance(rows, list):
            raise EngineError(Top.FORMAT)
        inside = {}

        def text(t):
            """'A B(C D) / E' -> [['A', 'B'], ['E']], and B gets C and D nested."""
            subs, cur, host, depth = [], [], None, 0
            for tok in re.findall(r"[()/]|[^\s,()/]+", t):
                if tok == "(":
                    if depth or not cur:
                        raise EngineError("brackets follow the name of the block that takes the others in: \"LF(CP DIV3)\". " + Top.FORMAT)
                    host, depth = cur[-1], 1
                elif tok == ")":
                    if not depth:
                        raise EngineError("a ')' without '('. " + Top.FORMAT)
                    depth = 0
                elif tok == "/":
                    if depth:
                        raise EngineError("no '/' inside brackets: nested blocks are a plain list, \"LF(CP DIV3)\". " + Top.FORMAT)
                    subs.append(cur)
                    cur = []
                elif depth:
                    inside.setdefault(host, []).append(tok)
                else:
                    cur.append(tok)
            if depth:
                raise EngineError("a '(' is not closed. " + Top.FORMAT)
            subs.append(cur)
            return [sub for sub in subs if sub]
        out = []
        for row in rows:
            if isinstance(row, (str, dict)):
                row = [row]
            cols = []
            for it in row:
                if isinstance(it, dict) and "block" in it:
                    inside.setdefault(it["block"], []).extend(it.get("inside") or [])
                    it = it["block"]
                if isinstance(it, str):
                    col = text(it)
                else:
                    st = it.get("stack") if isinstance(it, dict) else it
                    if isinstance(st, str):
                        col = text(st)
                    elif isinstance(st, list):
                        col = []
                        for sub in st:
                            if any(not isinstance(b, str) for b in ([sub] if isinstance(sub, str) else sub)):
                                raise EngineError("stacks cannot be nested. " + Top.FORMAT)
                            got = text(sub if isinstance(sub, str) else " ".join(sub))
                            col += [[b for g in got for b in g]] if got else []
                    else:
                        raise EngineError(Top.FORMAT)
                if col:
                    cols.append(col)
            if cols:
                out.append(cols)
        return out, {h: list(dict.fromkeys(v)) for h, v in inside.items() if v}

    @staticmethod
    def _norm(rows):
        return Top._parse(rows)[0]

    @staticmethod
    def _spec(cols, inside=None):
        """The floorplan as it is written in tool calls and reports: a stack is one string, 'A B / C D'; nested blocks follow
        their host in brackets, 'LF(CP DIV3)'."""
        nm = lambda b: b + ("(" + " ".join(inside[b]) + ")" if (inside or {}).get(b) else "")
        return [[(nm(c[0][0]) if len(c) == 1 and len(c[0]) == 1 else " / ".join(" ".join(nm(b) for b in sub) for sub in c)) for c in row] for row in cols]

    def flat_rows(self):
        return [[x for c in row for sub in c for b in sub for x in [b] + self.inside.get(b, [])] for row in self.cols]

    def has_stacks(self):
        return bool(self.inside) or any(len(c) > 1 or len(c[0]) > 1 for row in self.cols for c in row)

    def _chan_nets(self, cid, below, above):
        """Nets with a track in a channel: the fitted list, a quick guess (nets with pins on both sides: "estimate"), or every net
        that has a pin in a lane next to the channel."""
        side = lambda Ls: {n for L in Ls for h in self.lanes[L]["blocks"] for b in [h] + self.inside.get(h, []) for n in self.blocks[b]["pins"]}
        if self.use == "estimate":
            return sorted(n for n in side(below) & side(above) if self.D.net_type(n) != "supply")
        if self.use is not None:
            return sorted(self.use.get(cid, []))
        return sorted(side(below) | side(above))

    def arrange(self, rows, gap=GAP, widths=None, use=None):
        """rows: bottom to top; each row lists its columns left to right (see `_norm`). `use`: {channel id: nets with a track
        there}; None = a track for every net that has a pin next to the channel. Returns the placement."""
        cols, inside = self._parse(rows)
        hosts = [b for row in cols for c in row for sub in c for b in sub]
        names = hosts + [b for v in inside.values() for b in v]
        if any(h not in hosts for h in inside) or any(b in inside for v in inside.values() for b in v):
            raise EngineError("a block that takes others in must stand in a row itself, and a nested block cannot take others in")
        miss = [b for b in self.blocks if b not in names]
        dup = sorted({b for b in names if names.count(b) > 1})
        unk = [b for b in names if b not in self.blocks]
        if miss or dup or unk:
            raise EngineError(f"arrange needs every block exactly once. missing: {miss}; twice: {dup}; unknown: {unk}. Blocks: {sorted(self.blocks)}")
        gap = max(float(gap if gap is not None else GAP), 1.5)
        self.inside = inside
        self.cols, self.rows, self.gap, self.use, self.widths0 = cols, self._spec(cols, inside), gap, (use if (use is None or use == "estimate") else {k: list(v) for k, v in use.items()}), widths
        self.pos, self.channels, self.lanes, self.lane_of, self.trial = {}, [], {}, {}, None
        B = self.blocks
        for r, row in enumerate(cols):                           # lanes first: the channels need to know who stands next to them
            for c, col in enumerate(row):
                for k, sub in enumerate(col):
                    self.lanes[(r, c, k)] = {"blocks": list(sub), "top": k == len(col) - 1}
                    for b in sub:
                        self.lane_of[b] = (r, c, k)
        hgt = lambda nets: (sum(self.net_width(n, widths) + SP for n in nets) + (SPARE if (self.use is not None and nets) else 0.0))
        y = 0.0
        for r, row in enumerate(cols):
            x, tops = 0.0, []
            for c, col in enumerate(row):
                cw = max(sum(B[b]["w"] for b in sub) + gap * (len(sub) - 1) for sub in col)
                yy = y
                for k, sub in enumerate(col):
                    xx = x
                    for b in sub:
                        self.pos[b] = (round(xx, 3), round(yy, 3))
                        xx += B[b]["w"] + gap
                    h = max(B[b]["h"] for b in sub)
                    self.lanes[(r, c, k)].update(y0=round(yy, 3), y1=round(yy + h, 3))
                    if k < len(col) - 1:
                        cid = f"S{r}.{c}.{k}"
                        nets = self._chan_nets(cid, [(r, c, k)], [(r, c, k + 1)])
                        hh = hgt(nets)
                        self.channels.append({"id": cid, "kind": "stack", "row": r, "col": c, "y0": round(yy + h + MARGIN, 3),
                                              "y1": round(yy + h + MARGIN + hh, 3), "nets": nets})
                        yy = round(yy + h + 2 * MARGIN + hh, 3)
                    else:
                        tops.append(yy + h)
                x += cw + gap
            top = max(tops)
            below = [(r, c, k) for c, col in enumerate(row) for k in range(len(col))]
            above = [(r + 1, c, k) for c, col in enumerate(cols[r + 1]) for k in range(len(col))] if r + 1 < len(cols) else []
            cid = f"P{r}"
            nets = self._chan_nets(cid, below, above)
            hh = hgt(nets)
            self.channels.append({"id": cid, "kind": "row", "row": r, "col": None, "y0": round(top + MARGIN, 3), "y1": round(top + MARGIN + hh, 3), "nets": nets})
            y = round(top + (2 * MARGIN if (hh or r + 1 < len(cols)) else MARGIN) + hh, 3)
        self.height = y
        self._shift(gap)
        self._extents()
        self._nest(gap)
        self.spine_x = round(max(self.pos[b][0] + B[b]["w"] for b in names) + 2.0, 3)
        return self.placement()

    @staticmethod
    def _take(free, w, h, gap):
        """Best-fitting free rectangle [x, y, w, h] for a w x h block: it goes into the lower-left corner; what is left of the
        rectangle (beside the block, and above it) stays free. -> (x, y) or None; `free` is changed."""
        fits = [f for f in free if f[2] >= w - 1e-6 and f[3] >= h - 1e-6]
        if not fits:
            return None
        f = min(fits, key=lambda f: f[2] * f[3])
        free.remove(f)
        if f[2] - w - gap >= 5.0:
            free.append([round(f[0] + w + gap, 3), f[1], round(f[2] - w - gap, 3), h])
        if f[3] - h - gap >= 5.0:
            free.append([f[0], round(f[1] + h + gap, 3), f[2], round(f[3] - h - gap, 3)])
        return f[0], f[1]

    def _nest(self, gap):
        """Blocks nested in the free areas inside the box of their host get their place; each is a lane of its own for the
        router (it reaches the channels of its host only where nothing of the host is in the way)."""
        B = self.blocks
        self.free_left = {}
        for host in [b for row in self.cols for c in row for sub in c for b in sub]:
            free = [list(p) for p in B[host]["pockets"]]
            hx, hy = self.pos[host]
            r, c, k = self.lane_of[host]
            for b in self.inside.get(host, []):
                at = self._take(free, B[b]["w"], B[b]["h"], gap)
                if at is None:
                    fit = sorted(x for x in B if x != host and not B[x]["pockets"] and any(f[2] >= B[x]["w"] and f[3] >= B[x]["h"] for f in free))
                    raise EngineError(f"{b} ({B[b]['w']} x {B[b]['h']} um) does not fit in a free area inside the box of {host}. Free areas there "
                                      f"(w x h, um): {[[f[2], f[3]] for f in free] or 'none'}. Blocks that would fit: {fit or 'none'}")
                self.pos[b] = (round(hx + at[0], 3), round(hy + at[1], 3))
                L = (r, c, k, b)
                self.lane_of[b] = L
                self.lanes[L] = {"blocks": [b], "top": False, "y0": self.pos[b][1], "y1": round(self.pos[b][1] + B[b]["h"], 3),
                                 "x0": self.pos[b][0], "x1": round(self.pos[b][0] + B[b]["w"], 3), "inside": host}
            self.free_left[host] = free

    def _extents(self):
        B = self.blocks
        for (r, c, k), L in [(key, v) for key, v in self.lanes.items() if len(key) == 3]:
            bs = [b for sub in self.cols[r][c] for b in sub]
            L["x0"], L["x1"] = min(self.pos[b][0] for b in bs), max(self.pos[b][0] + B[b]["w"] for b in bs)
        wtot = max(self.pos[b][0] + B[b]["w"] for b in self.pos)
        for ch in self.channels:
            if ch["kind"] == "stack":
                L = self.lanes[(ch["row"], ch["col"], 0)]
                ch["x0"], ch["x1"] = L["x0"], L["x1"]
            else:
                ch["x0"], ch["x1"] = 0.0, wtot

    def _shift(self, gap):
        """A row narrower than the widest one, and a sub-row narrower than its stack, is moved sideways so that its pins stand
        above / below the pins they connect to (median over the signal nets shared with blocks outside it). The order of the
        blocks is not changed."""
        B = self.blocks
        px = lambda b, p: self.pos[b][0] + p["x"]
        rowb = [[b for c in row for sub in c for b in sub] for row in self.cols]      # nested blocks follow their host later
        roww = [sum(max(sum(B[b]["w"] for b in sub) + gap * (len(sub) - 1) for sub in col) for col in row) + gap * (len(row) - 1) for row in self.cols]
        wmax = max(roww)
        groups = [(rowb[r], wmax - roww[r], 0.0) for r in range(len(self.cols))]
        for r, row in enumerate(self.cols):
            for col in row:
                cw = max(sum(B[b]["w"] for b in sub) + gap * (len(sub) - 1) for sub in col)
                for sub in col:
                    if len(col) > 1:
                        groups.append((list(sub), cw - (sum(B[b]["w"] for b in sub) + gap * (len(sub) - 1)), 0.0))
        off = [0.0] * len(groups)
        for _ in range(3):
            for g, (bs, room, _) in enumerate(groups):
                if room < 0.5:
                    continue
                inside = set(bs)
                ds = []
                for n in {n for b in bs for n in B[b]["pins"]}:
                    if self.D.net_type(n) == "supply":
                        continue
                    mine = [px(b, p) for b in bs for p in B[b]["pins"].get(n, [])]
                    oth = [px(b, p) for b in self.pos if b not in inside for p in B[b]["pins"].get(n, [])]
                    if mine and oth:
                        ds.append(sum(oth) / len(oth) - sum(mine) / len(mine))
                if not ds:
                    continue
                ds.sort()
                new = min(max(off[g] + ds[len(ds) // 2], 0.0), room)
                new = round(round(new / 0.1) * 0.1, 3)
                d = new - off[g]
                off[g] = new
                for b in bs:
                    self.pos[b] = (round(self.pos[b][0] + d, 3), self.pos[b][1])

    def placement(self):
        out = {}
        for b in self.pos:
            r, c, k = self.lane_of[b][:3]
            out[b] = {"x": self.pos[b][0], "y": self.pos[b][1], "w": self.blocks[b]["w"], "h": self.blocks[b]["h"], "row": r,
                      "column": c, "sub_row": k}
            if len(self.lane_of[b]) == 4:
                out[b]["inside_the_box_of"] = self.lanes[self.lane_of[b]]["inside"]
        return out

    def net_blocks(self):
        """{net: [block instances with a pin of it]}. Asked 200,000 times per trial route of a 137-block design; the blocks only
        change in load_block, so the answer is kept until then (the key: how many instances there are)."""
        c = getattr(self, "_nb_cache", None)
        if c is not None and c[0] == len(self.blocks):
            return c[1]
        out = self._net_blocks()
        self._nb_cache = (len(self.blocks), out)
        return out

    def _net_blocks(self):
        out = {}
        for b, info in self.blocks.items():
            for n in info["pins"]:
                out.setdefault(n, []).append(b)
        return out

    def neighbours(self, dist=5.0):
        """Pairs of blocks that stand closer than `dist` to each other."""
        B, out, names = self.blocks, [], sorted(self.pos)
        for i, a in enumerate(names):
            ax, ay = self.pos[a]
            for b in names[i + 1:]:
                bx, by = self.pos[b]
                dx = max(bx - (ax + B[a]["w"]), ax - (bx + B[b]["w"]), 0.0)
                dy = max(by - (ay + B[a]["h"]), ay - (by + B[b]["h"]), 0.0)
                if max(dx, dy) <= dist and min(dx, dy) == 0.0:
                    out.append((a, b))
        return out

    def fits_inside(self, host, free=None):
        """Blocks that would fit in a free area inside the box of `host` (blocks that have free areas themselves stay out)."""
        B = self.blocks
        free = B[host]["pockets"] if free is None else free
        return sorted(x for x in B if x != host and not B[x]["pockets"] and x not in self.inside.get(host, [])
                      and any(f[2] >= B[x]["w"] and f[3] >= B[x]["h"] for f in free))

    def outline(self):
        x1 = max(self.pos[b][0] + self.blocks[b]["w"] for b in self.pos)
        return round(x1, 2), round(self.height, 2)

    def waste(self, top=6):
        """Where the empty area is, largest first: [{where, area_um2, fix}]."""
        B, out = self.blocks, []
        W, Hh = self.outline()
        for r, row in enumerate(self.cols):
            ch = next(c for c in self.channels if c["id"] == f"P{r}")
            rtop = ch["y0"] - MARGIN
            rh = rtop - self.lanes[(r, 0, 0)]["y0"]
            rw = max(self.lanes[(r, c, 0)]["x1"] for c in range(len(row))) - min(self.lanes[(r, c, 0)]["x0"] for c in range(len(row)))
            if (W - rw) * rh > 1:
                out.append({"where": f"row {r} is {round(W - rw, 1)} um narrower than the outline", "area_um2": round((W - rw) * rh, 1),
                            "fix": "move blocks from a wider row into this row, or make this row a sub-row of a stack beside a tall block"})
            for c, col in enumerate(row):
                L0 = self.lanes[(r, c, 0)]
                cw = L0["x1"] - L0["x0"]
                ctop = self.lanes[(r, c, len(col) - 1)]["y1"]
                names = [b for sub in col for b in sub]
                label = names[0] if len(names) == 1 else f"the stack of {names[0]} .. {names[-1]}"
                if cw * (rtop - ctop) > 1:
                    out.append({"where": f"above {label} in row {r} ({round(rtop - ctop, 1)} um lower than the tallest column of the row)",
                                "area_um2": round(cw * (rtop - ctop), 1),
                                "fix": "stack more blocks on top of it (add a sub-row), or put it in a row with blocks of its own height"})
                for k, sub in enumerate(col):
                    L = self.lanes[(r, c, k)]
                    sw = sum(B[b]["w"] for b in sub) + self.gap * (len(sub) - 1)
                    a = (cw - sw) * (L["y1"] - L["y0"]) + sum(B[b]["w"] * (L["y1"] - L["y0"] - B[b]["h"]) for b in sub)
                    if a > 1 and len(names) > 1:
                        out.append({"where": f"in sub-row {k} of the stack in row {r} ({', '.join(sub)}): narrower than the stack or blocks of unequal height",
                                    "area_um2": round(a, 1), "fix": "move a block between sub-rows so that their widths are equal; blocks of similar height share a sub-row"})
        for host, free in self.free_left.items():             # the box of a block is not its outline: what is still free inside
            for f in free:
                fit = self.fits_inside(host, [f])
                if fit and f[2] * f[3] > 1:
                    out.append({"where": f"free area of {f[2]} x {f[3]} um inside the box of {host}", "area_um2": round(f[2] * f[3], 1),
                                "fix": f"nest small blocks there: write \"{host}({' '.join(fit[:2])})\" in the row. Blocks that fit: {fit[:8]}"})
        ca = sum((c["x1"] - c["x0"]) * (c["y1"] - c["y0"] + 2 * MARGIN) for c in self.channels)
        out.append({"where": f"{len(self.channels)} routing channels and the spacing around them", "area_um2": round(ca, 1),
                    "fix": "fewer rows and sub-rows; blocks that share nets side by side, so the net is one wire over the blocks and needs no track"})
        out.sort(key=lambda v: -v["area_um2"])
        return out[:top]

    def metrics(self):
        if not self.pos:
            return {"arranged": False}
        nb = self.net_blocks()
        W, Hh = self.outline()
        area_blocks = sum(v["w"] * v["h"] for v in self.blocks.values())
        est = {n: self.estimate(n) for n, bs in nb.items() if len(bs) > 1}
        typ = lambda n: ("sensitive" if self.D.nets[n].get("sensitive") else self.D.net_type(n))
        by = {}
        for n, v in est.items():
            by[typ(n)] = round(by.get(typ(n), 0.0) + v, 1)
        rowof = {b: self.lane_of[b][0] for b in self.pos}
        occupied = sum(v["outline_area"] for v in self.blocks.values())
        ca = sum((c["x1"] - c["x0"]) * (c["y1"] - c["y0"] + 2 * MARGIN) for c in self.channels if c["y1"] - c["y0"] > 1e-6)   # channels with tracks
        m = {"arranged": True, "rows_bottom_to_top": self.rows, "bbox_um": [round(W, 2), round(Hh, 2)], "area_um2": round(W * Hh, 1),
             "aspect_w_over_h": round(W / Hh, 3), "utilization": round(area_blocks / (W * Hh), 3), "block_area_um2": round(area_blocks, 1),
             "area_really_occupied_by_the_blocks_um2": round(occupied, 1), "occupied_share_of_outline": round(occupied / (W * Hh), 3),
             "blocks_nested_inside_others": {h: list(v) for h, v in self.inside.items()},
             "channels_fitted_to_the_tracks_in_use": isinstance(self.use, dict),
             "routing_channels_um2": round(ca, 1), "share_of_outline_used_by_blocks_and_channels": round((area_blocks + ca) / (W * Hh), 3),
             "nets_between_rows": sorted(n for n, bs in nb.items() if len({rowof[b] for b in bs}) > 1),
             "estimated_wire_um_total": round(sum(est.values()), 1), "estimated_wire_um_by_net_class": by,
             "longest_estimated_nets": dict(sorted(est.items(), key=lambda kv: -kv[1])[:10]),
             "sensitive_nets_estimated_um": {n: v for n, v in est.items() if self.D.nets[n].get("sensitive")},
             "largest_empty_areas": self.waste()}
        if self.trial:
            m["trial_route"] = self.trial
        return m

    def spec(self):
        """Everything `arrange` needs to draw this floorplan again."""
        return {"rows": json.loads(json.dumps(self.rows)), "gap": self.gap,
                "use": {k: list(v) for k, v in self.use.items()} if isinstance(self.use, dict) else self.use}

    # ------------------------------------------------------------------ fitting the channels with a trial route
    def fit(self, rows, gap, mk_engine, order=None, widths=None):
        """Arrange, route once with a track for every net in every channel next to it, then shrink each channel to the nets that
        really used it and route again. `mk_engine()` returns a fresh Engine on an empty layout state. The compact arrangement is
        kept when it routes as completely as the roomy one; the result of the trial is stored in `self.trial`."""
        def run(use):
            self.arrange(rows, gap, widths, use=use)
            eng = mk_engine()
            self.assemble(eng.store)
            self.used = set()
            rep = self.route(eng, order=order, widths=widths, path_router=True)
            return rep, len(rep["failed"]) + len(rep["still_open_nets"]), {cid: sorted(n for c, n in self.used if c == cid) for cid in {c for c, _ in self.used}}
        rep, bad, used1 = run(None)
        roomy = {ch["id"]: list(ch["nets"]) for ch in self.channels}
        a1 = self.metrics()["area_um2"]
        use, cand = None, used1
        for _ in range(3 if bad == 0 else 0):
            rep2, bad2, _u = run(cand)
            if bad2 == 0:
                rep, use = rep2, cand
                break
            nets = {f["net"] for f in rep2["failed"]} | set(rep2["still_open_nets"])          # a net without a track: give it all it had
            cand = {cid: sorted(set(cand.get(cid, [])) | (set(ns) & nets)) for cid, ns in roomy.items()}
        self.arrange(rows, gap, widths, use=use)
        self.trial = {"routed_nets": len(rep["routed"]), "failed": [f["net"] for f in rep["failed"]], "still_open_nets": rep["still_open_nets"],
                      "why_failed": {f["net"]: str(f.get("reason", ""))[:260] for f in rep["failed"][:8]},
                      "wire_um": rep.get("top_wire_um"), "area_um2_with_a_track_for_every_net": a1, "how": _count(r.get("how", "") for r in rep["routed"]),
                      "longest_nets_um": {r["net"]: {"um": r.get("length_um"), "blocks": r.get("blocks")}
                                          for r in sorted(rep["routed"], key=lambda r: -(r.get("length_um") or 0))[:6] if r.get("length_um")}}
        return rep

    # ------------------------------------------------------------------ packing proposals
    def default_block_order(self):
        """Blocks in a chain: each next one is the block that shares most nets (sensitive nets count three times) with the last two."""
        nb, wgt = self.net_blocks(), {}
        for n, bs in nb.items():
            if self.D.net_type(n) == "supply" or len(bs) < 2 or len(bs) > 6:
                continue
            w = (3.0 if self.D.nets[n].get("sensitive") else 1.0) / (len(bs) - 1)
            for a in bs:
                for b in bs:
                    if a != b:
                        wgt[(a, b)] = wgt.get((a, b), 0.0) + w
        tot = {b: sum(v for (a, _), v in wgt.items() if a == b) for b in self.blocks}
        left = sorted(self.blocks, key=lambda b: (-tot[b], b))
        order = [left.pop(0)]
        while left:
            sc = lambda b: wgt.get((order[-1], b), 0.0) + (0.5 * wgt.get((order[-2], b), 0.0) if len(order) > 1 else 0.0)
            nxt = max(left, key=lambda b: (sc(b), self.blocks[b]["tag"] == self.blocks[order[-1]]["tag"], -left.index(b)))
            left.remove(nxt)
            order.append(nxt)
        return order

    def _pack_one(self, order, Ht, Wm, gap, mode="order"):
        """Blocks in `order` folded into rows of columns: a block at least 0.6 x Ht high is a column of its own; a run of lower
        blocks becomes a stack, as narrow as possible while not higher than Ht. A row ends when it is wider than Wm.
        mode: how the sub-rows of a stack are filled.
          "order"   strictly in the given order, a new sub-row when the width is used up or the height changes a lot
          "plain"   strictly in the given order, a new sub-row only when the width is used up
          "height"  tallest first, each block into the first sub-row with room (blocks of similar height end up together);
                    inside a sub-row the given order is kept"""
        B, CH = self.blocks, 2 * MARGIN + 2.4
        rank = {b: i for i, b in enumerate(order)}

        def shelves(run, Wc):
            out = []
            if mode == "height":
                wd = []
                for b in sorted(run, key=lambda b: (-B[b]["h"], rank[b])):
                    for i, sh in enumerate(out):
                        if wd[i] + gap + B[b]["w"] <= Wc + 1e-6:
                            sh.append(b)
                            wd[i] += gap + B[b]["w"]
                            break
                    else:
                        out.append([b])
                        wd.append(B[b]["w"])
                out = [sorted(sh, key=lambda b: rank[b]) for sh in out]
            else:
                cur, x = [], 0.0
                for b in run:
                    w, h = B[b]["w"], B[b]["h"]
                    ok = mode == "plain" or not cur or (max(B[c]["h"] for c in cur) / 1.7 <= h <= min(B[c]["h"] for c in cur) * 1.7)
                    if cur and (x + w > Wc + 1e-6 or not ok):
                        out.append(cur)
                        cur, x = [], 0.0
                    cur.append(b)
                    x += w + gap
                out.append(cur)
            hh = sum(max(B[b]["h"] for b in sh) for sh in out) + CH * (len(out) - 1)
            ww = max(sum(B[b]["w"] for b in sh) + gap * (len(sh) - 1) for sh in out)
            return out, ww, hh

        rows, cur, x, i, n = [], [], 0.0, 0, len(order)
        while i < n:
            b = order[i]
            if B[b]["h"] >= 0.6 * Ht:
                col, cw, i = [[b]], B[b]["w"], i + 1
            else:
                j = i
                while j < n and B[order[j]]["h"] < 0.6 * Ht:
                    j += 1
                run = order[i:j]
                if Wm:                                    # a run wider than a row is cut where the row is full
                    room = max(Wm - x, max(B[c]["w"] for c in run)) if cur else Wm
                    cap, acc, m = room * Ht, 0.0, 0
                    for c in run:
                        if m and acc + B[c]["w"] * (B[c]["h"] + CH) > cap:
                            break
                        acc += B[c]["w"] * (B[c]["h"] + CH)
                        m += 1
                    run = run[:max(m, 1)]
                wmin = max(B[c]["w"] for c in run)
                wtot = sum(B[c]["w"] for c in run) + gap * (len(run) - 1)
                widths, acc = [wmin, wtot], 0.0
                for c in run:
                    acc += B[c]["w"] + gap
                    widths.append(acc - gap)
                widths += [wmin + (wtot - wmin) * k / 12 for k in range(1, 12)]
                best = None
                for Wc in sorted(w for w in set(widths) if w >= wmin - 1e-6):
                    sh, ww, hh = shelves(run, Wc)
                    if hh <= Ht * 1.03:
                        best = (sh, ww)
                        break
                if not best:
                    sh, ww, _ = shelves(run, wtot)
                    best = (sh, ww)
                col, cw, i = best[0], best[1], i + len(run)
            if cur and Wm and x + cw > Wm * 1.03:
                rows.append(cur)
                cur, x = [], 0.0
            cur.append(col)
            x += cw + gap
        rows.append(cur)
        return rows

    def nest_choice(self, gap=GAP, only_connected=False, most=None):
        """Which blocks to nest in the free areas inside the boxes of others: per host (largest free area first) the blocks that
        share most nets with it, as long as they fit. -> {host: [blocks]}"""
        B, nb = self.blocks, self.net_blocks()
        def aff(a, b):
            return sum((3 if self.D.nets[n].get("sensitive") else 1) for n, bs in nb.items()
                       if self.D.net_type(n) != "supply" and a in bs and b in bs)
        inside, taken = {}, set()
        for host in sorted((b for b in B if B[b]["pockets"]), key=lambda b: (-sum(f[2] * f[3] for f in B[b]["pockets"]), b)):
            free = [list(p) for p in B[host]["pockets"]]
            for b in sorted((b for b in B if b != host and b not in taken and not B[b]["pockets"]),
                            key=lambda b: (-aff(host, b), -B[b]["w"] * B[b]["h"], b)):
                if (only_connected and not aff(host, b)) or (most is not None and len(inside.get(host, [])) >= most):
                    continue
                if self._take(free, B[b]["w"], B[b]["h"], gap) is not None:
                    inside.setdefault(host, []).append(b)
                    taken.add(b)
        return inside

    def pack(self, order=None, gap=GAP, limit=4, aspect=(0.5, 2.0)):
        """Compact arrangements of the blocks: rows, and stacks of low blocks beside tall ones. Some keep `order` strictly
        (neighbours in the order stay neighbours); others sort the low blocks of a stack by height, which packs better, and keep
        the order only inside each sub-row. Ranked by estimated area and wire. The current arrangement is not changed.
        -> [{rows, ...numbers}]"""
        B = self.blocks
        order = [b for b in (order or []) if b in B]
        order = list(dict.fromkeys(order)) + [b for b in self.default_block_order() if b not in order]
        keep = self.spec() if self.pos else None
        area = None
        keep_trial = self.trial
        area = sum(v["w"] * v["h"] for v in B.values())
        hs = sorted({round(v["h"], 1) for v in B.values()}, reverse=True)
        Hts = hs[:5] + [round((area * 1.25 / a) ** 0.5, 1) for a in (0.6, 0.8, 1.0, 1.3, 1.7)] + [round(hs[0] * f, 1) for f in (0.5, 0.67, 1.2)]
        wmin = max(v["w"] for v in B.values())
        Wms = [None] + [round(max((area * 1.25 * a) ** 0.5, wmin), 1) for a in (0.6, 0.8, 1.0, 1.3, 1.7, 2.2)]
        seen, out = set(), []
        nests = [{}]
        for n in (self.nest_choice(gap, True, 2), self.nest_choice(gap, False, 2), self.nest_choice(gap, True), self.nest_choice(gap, False)):
            if n and n not in nests:
                nests.append(n)
        for inside in nests:
            gone = {b for v in inside.values() for b in v}
            od0 = [b for b in order if b not in gone]
            for Ht in Hts:
                low = [b for b in od0 if B[b]["h"] < 0.6 * Ht]
                tall = [b for b in od0 if B[b]["h"] >= 0.6 * Ht]
                half, acc = 0, 0.0
                for b in low:                             # the low blocks cut in two halves of equal area
                    if acc >= sum(B[c]["w"] * B[c]["h"] for c in low) / 2:
                        break
                    acc += B[b]["w"] * B[b]["h"]
                    half += 1
                variants = [(od0, "order"), (od0, "plain"), (od0, "height")]
                if low and tall:                          # all low blocks gathered in one stack, or one on each side of the tall ones
                    variants += [(low + tall, "height"), (tall + low, "height"), (low[:half] + tall + low[half:], "height")]
                for od, mode in variants:
                    for Wm in Wms:
                        cols = self._pack_one(od, Ht, Wm, gap, mode)
                        rows_ = self._spec(cols, inside)
                        key = json.dumps(rows_)
                        if key in seen:
                            continue
                        seen.add(key)
                        self.arrange(rows_, gap, use="estimate")
                        W, Hh = self.outline()
                        nb = self.net_blocks()
                        wire = sum(self.estimate(n) for n, bs in nb.items() if len(bs) > 1)
                        out.append({"rows": rows_, "estimated_area_um2": round(W * Hh, 1), "estimated_bbox_um": [W, Hh],
                                    "aspect_w_over_h": round(W / Hh, 3), "estimated_utilization": round(area / (W * Hh), 3),
                                    "estimated_wire_um": round(wire, 1), "stacks": sum(1 for row in cols for c in row if len(c) > 1 or len(c[0]) > 1),
                                    "order_kept": mode != "height", "nested": len(gone)})
        if keep:
            self.arrange(**keep)
            self.trial = keep_trial
        else:
            self.pos, self.channels, self.rows, self.cols, self.inside, self.free_left = {}, [], None, [], {}, {}
        ok = [c for c in out if aspect[0] <= c["aspect_w_over_h"] <= aspect[1]] or out
        wmin_ = min(c["estimated_wire_um"] for c in ok) or 1.0
        ok.sort(key=lambda c: c["estimated_area_um2"] * (1 + 0.15 * c["estimated_wire_um"] / wmin_))
        amin = min(c["estimated_area_um2"] for c in ok)
        short = min((c for c in ok if c["estimated_area_um2"] <= 1.15 * amin), key=lambda c: c["estimated_wire_um"])
        if short is not ok[0]:                            # second proposal: the shortest wires among the compact ones
            ok.remove(short)
            ok.insert(1, short)
        other = next((c for c in ok if bool(c["nested"]) != bool(ok[0]["nested"])), None)
        if other is not None and other not in ok[:2]:     # one with nested blocks and one without among the first two
            ok.remove(other)
            ok.insert(1, other)
        return ok[:limit]

    # ------------------------------------------------------------------ assembly
    def assemble(self, store):
        s = store.s
        s["components"], s["wires"], s["vias"], s["pins"] = {}, [], [], []
        for opt in ("gen", "dummy_strips", "cap_dummies"):       # the options that decide how a component is drawn come from the blocks:
            vals = {json.dumps(st.get(opt)) for st in self.states.values()}   # the copied wires only land on components drawn the same way
            if len(vals) == 1 and json.loads(next(iter(vals))) is not None:
                s[opt] = json.loads(next(iter(vals)))
        for b, info in self.blocks.items():
            bb = info["bbox"]
            H.instantiate(s, self.states[info["template"]], info["inst"], self.pos[b][0] - bb[0], self.pos[b][1] - bb[1],
                          pairs=getattr(self, "pairs", {}).get(info["template"]),
                          pairing=getattr(self, "block_pairing", {}).get(info["template"]))
        s["floorplan_approved"] = True
        s["placement_done"] = sorted(s["components"])
        s["top"] = {"rows": self.rows, "pos": self.pos, "channels": self.channels, "spine_x": self.spine_x, "use": self.use if isinstance(self.use, dict) else None}
        store.version += 1

    def verify(self, eng, block_engines):
        """The copied components must generate exactly the block geometry (same tracks at the same places), or the copied wires
        would not land on them. Returns a list of differences (empty = identical)."""
        bad = []
        for b, info in self.blocks.items():
            be, nm = block_engines[info["template"]], info["inst"]["netmap"]
            for cn in self.states[info["template"]]["components"]:
                if not self.states[info["template"]]["components"][cn].get("box"):
                    continue
                gb, gt = be.gen(cn), eng.gen(f"{b}_{cn}")
                a = sorted((nm.get(x["net"], x["net"]), tuple(x["rect"])) for x in gb["bars"])
                c = sorted((x["net"], tuple(x["rect"])) for x in gt["bars"])
                if gb["size"] != gt["size"] or a != c:
                    bad.append(f"{b}_{cn}: size {gb['size']} -> {gt['size']}, {sum(1 for x, y in zip(a, c) if x != y) + abs(len(a) - len(c))} track differences")
        return bad

    # ------------------------------------------------------------------ routing
    def default_order(self):
        rank = {"differential_pair": 1, "bias": 2, "signal": 3, "clock": 5, "supply": 4}
        nets = sorted(self.net_blocks(), key=lambda n: (0 if self.D.nets[n].get("sensitive") else rank.get(self.D.net_type(n), 3), n))
        for a, b in self.D.matched_net_pairs():               # the two nets of a matched pair are routed one right after the other,
            if a in nets and b in nets:                       # so both get the same kind of connection and neighbouring tracks
                i, j = sorted((nets.index(a), nets.index(b)))
                nets.insert(i + 1, nets.pop(j))
        return nets

    def tracks(self, order, widths=None):
        """{(channel id, net): y of the trunk centre} with the nets stacked in `order` (first = lowest track)."""
        out = {}
        for ch in self.channels:
            y = ch["y0"]
            for n in [n for n in order if n in ch["nets"]] + [n for n in ch["nets"] if n not in order]:
                w = self.net_width(n, widths)
                out[(ch["id"], n)] = round(y + w / 2, 3)
                y += w + SP
        return out

    def estimate(self, net):
        """Wire length `net` needs at least in this arrangement (um): the half perimeter of the box around its pin columns. Pins
        that share a height range cost only their distance in x (one wire across the blocks)."""
        pins = self.pins_abs(net)
        if len(pins) < 2:
            return 0.0
        dx = max(p["x"] for p in pins) - min(p["x"] for p in pins)
        dy = max(0.0, max(p["yb"] for p in pins) - min(p["yt"] for p in pins))
        return round(dx + dy, 1)

    def pins_abs(self, net):
        """Pin columns of `net` in layout coordinates: [{x, yb, yt, w, block, row, lane, up, down}]; `up` / `down` = the channel
        the column reaches when it is lengthened upwards / downwards (None: nothing below the bottom row)."""
        out = []
        for b in self.net_blocks().get(net, []):
            r, c, k = self.lane_of[b][:3]                     # a nested block: the channels of its host
            up = f"P{r}" if self.lanes[(r, c, k)]["top"] else f"S{r}.{c}.{k}"
            down = f"S{r}.{c}.{k - 1}" if k > 0 else (f"P{r - 1}" if r > 0 else None)
            for p in self.blocks[b]["pins"][net]:
                out.append({"x": round(self.pos[b][0] + p["x"], 3), "yb": round(self.pos[b][1] + p["bot"], 3), "yt": round(self.pos[b][1] + p["top"], 3),
                            "w": p["width"], "block": b, "row": r, "lane": self.lane_of[b], "up": up if p.get("up_free", True) else None,
                            "down": down if p.get("down_free", True) else None})
        return out

    def _sensitive_boxes(self, eng):
        """Components that carry a net the designer marked sensitive: clocks are not routed over them."""
        out = []
        for cn, g in eng.placed_all().items():
            if any(self.D.nets.get(x["net"], {}).get("sensitive") for x in g["bars"] + g["extra"]):
                out.append(tuple(g["bbox"]))
        return out

    def _over(self, eng, net, pins, sens):
        """All pins in one row: one met5 trunk OVER the blocks, at a height every pin column of the net covers. Each column gets a
        via stack up to it (met3 - via3 - met4 pad - via4 - met5). Not over matched devices; a clock not over sensitive components.
        Returns a report, or None when no height works (the channel is used then)."""
        from .engine import overlap
        ylo, yhi = max(p["yb"] for p in pins) + 1.0, min(p["yt"] for p in pins) - 1.0
        if yhi < ylo:
            return None
        xa, xb = min(p["x"] for p in pins), max(p["x"] for p in pins)
        if xb - xa < 1.0:
            return None
        noisy = self.D.net_type(net) == "clock"
        mid = (ylo + yhi) / 2
        cands = sorted([round(ylo + 0.4 * k, 3) for k in range(int((yhi - ylo) / 0.4) + 1)], key=lambda v: abs(v - mid))
        if self.D.net_type(net) != "supply":                # first a thin met4 wire, where met4 is free all the way: met5 has room
            tries = 0                                       # for one wire per 3.2 um only, and a small block is soon full
            for y in cands:
                trunk = (xa - 0.2, y - 0.2, xb + 0.2, y + 0.2)
                if eng.conflicts("met4", trunk, net) or eng.over_keepout(trunk) or (noisy and any(overlap(trunk, sb) for sb in sens)):
                    continue
                tries += 1
                if tries > 6:
                    break
                eng.store.checkpoint()
                try:
                    info = eng.route(net, "met4", [[xa - 0.2, y], [xb + 0.2, y]], 0.4, extend=False)
                    vx = [v["at"][0] for v in info["vias"] if v["type"] == "via3"]
                    if not all(any(abs(p["x"] - v) <= 0.45 for v in vx) for p in pins):
                        raise EngineError("a via3 is missing")
                    eng.store._undo.pop()
                    return {"how": "met4 wire over the blocks", "y": y, "length_um": round(xb - xa, 1), "label": ("met4", xa + 0.5, y)}
                except EngineError:
                    eng.store.rollback_last()
        tries = 0
        for y in cands:
            trunk = (xa - 1.0, y - 0.8, xb + 1.0, y + 0.8)
            if eng.conflicts("met5", trunk, net) or eng.over_keepout(trunk) or (noisy and any(overlap(trunk, sb) for sb in sens)):
                continue
            if any(eng.conflicts("met4", (p["x"] - 0.62, y - 0.6, p["x"] + 0.62, y + 0.6), net) for p in pins):
                continue
            tries += 1
            if tries > 8:
                break
            eng.store.checkpoint()
            try:
                for p in pins:
                    i3 = eng.route(net, "met4", [[p["x"] - 0.01, y], [p["x"] + 0.01, y]], 1.2, extend=False)
                    if not any(v["type"] == "via3" for v in i3["vias"]):
                        raise EngineError("no via3 onto the pin column")
                i5 = eng.route(net, "met5", [[xa - 0.2, y], [xb + 0.2, y]], 1.6, extend=False)
                if sum(1 for v in i5["vias"] if v["type"] == "via4") < len(pins):
                    raise EngineError("a via4 is missing")
                eng.store._undo.pop()
                return {"how": "met5 trunk over the blocks", "y": y, "length_um": round(xb - xa, 1), "label": ("met5", xa + 0.5, y)}
            except EngineError:
                eng.store.rollback_last()
        return None

    def _riser(self, eng, net, ta, tb, W):
        """Join two channel trunks of one net (ta, tb = {y, xa, xb}) with a vertical met3 wire at the nearest free place: over
        unmatched devices and empty area, not through capacitor plates or matched devices. A trunk is lengthened to reach it."""
        lo, hi = max(ta["xa"], tb["xa"]), min(ta["xb"], tb["xb"])
        x0 = (lo + hi) / 2 if lo <= hi else (min(ta["xb"], tb["xb"]) + max(ta["xa"], tb["xa"])) / 2
        ya, yb = sorted((ta["y"], tb["y"]))
        cands = sorted([round(x0 + s_ * 0.4 * k, 3) for k in range(int(self.spine_x / 0.4) + 40) for s_ in (1, -1)], key=lambda v: abs(v - x0))
        tries = 0
        for x in cands:
            if x < -5 or x > self.spine_x + 30:
                continue
            rect = (x - 0.2, ya - 0.2, x + 0.2, yb + 0.2)
            if eng.conflicts("met3", rect, net) or eng.over_keepout(rect):
                continue
            tries += 1
            if tries > 12:
                break
            eng.store.checkpoint()
            try:
                for t in (ta, tb):
                    if x < t["xa"] - 0.01:
                        eng.route(net, "met4", [[x - 0.2, t["y"]], [t["xa"], t["y"]]], W, extend=False)
                    elif x > t["xb"] + 0.01:
                        eng.route(net, "met4", [[t["xb"], t["y"]], [x + 0.2, t["y"]]], W, extend=False)
                info = eng.route(net, "met3", [[x, ya], [x, yb]], 0.4, extend=False)
                if sum(1 for v in info["vias"] if v["type"] == "via3") < 2:
                    raise EngineError("the riser does not land on both trunks")
                eng.store._undo.pop()
                return {"x": x, "length_um": round(yb - ya, 1)}
            except EngineError:
                eng.store.rollback_last()
        raise EngineError(f"no free place for a riser of {net}")

    def _extend(self, eng, net, p, y_from, y_to):
        """Lengthen a pin column from its end (y_from, just inside the block) to the trunk height y_to. If another block's column
        comes the other way at the same x, step aside first: a short met4 jog at the column's end, then met3 up. Returns the x at
        which the wire reaches the trunk."""
        try:
            if len(p["lane"]) == 4 and eng.over_keepout((p["x"] - p["w"] / 2, min(y_from, y_to), p["x"] + p["w"] / 2, max(y_from, y_to))):
                raise EngineError("the way out of the host block crosses matched devices")
            eng.route(net, "met3", [[p["x"], y_from], [p["x"], y_to]], p["w"], extend=False)
            return p["x"]
        except EngineError as e0:
            if len(p["lane"]) == 4:                             # nested: no stepping aside inside the host block
                raise e0
            for k in range(1, 21):
                for sg in (1, -1):
                    x2 = round(p["x"] + sg * 0.8 * k, 3)
                    eng.store.checkpoint()
                    try:
                        i4 = eng.route(net, "met4", [[min(p["x"], x2) - 0.2, y_from], [max(p["x"], x2) + 0.2, y_from]], 0.4, extend=False)
                        i3 = eng.route(net, "met3", [[x2, y_from], [x2, y_to]], 0.4, extend=False)
                        if not any(v["type"] == "via3" for v in i4["vias"]) or not any(v["type"] == "via3" for v in i3["vias"]):
                            raise EngineError("the jog is not connected")
                        eng.store._undo.pop()
                        return x2
                    except EngineError:
                        eng.store.rollback_last()
            raise e0

    def _plan(self, net, pins, pieces, ty, banned, only=None, partial=False):
        """Which channels join the pieces of a net (pieces: lists of pin indices that are one piece already). A pin reaches the
        channel above or below its lane; two channels are joined by a riser. Grown like a spanning tree: always the cheapest way
        (column length + distance along the trunk) from what is connected to a piece that is not. `only`: channel ids that may
        be used; `partial`: stop quietly when no further piece can be reached.
        -> ({channel: [(pin, direction)]}, [(channel, channel)], pieces reached)"""
        att = {}
        for q, idxs in enumerate(pieces):
            for i in idxs:
                p = pins[i]
                for d in ("up", "down"):
                    cid = p[d]
                    if cid and (cid, net) in ty and (i, cid) not in banned and (only is None or cid in only):
                        att.setdefault(q, []).append((abs(ty[(cid, net)] - (p["yt"] if d == "up" else p["yb"])), i, cid, d))
        avail = sorted({cid for (cid, n) in ty if n == net and (only is None or cid in only)})
        connected, used, risers = {0}, {}, []
        INF = 1e18
        while len(connected) < len(pieces):
            dist, via = {X: 0.0 for X in used}, {X: None for X in used}       # cheapest way from the connected part to each channel
            for q in connected:
                for c, i, cid, d in att.get(q, []):
                    if cid not in used and c < dist.get(cid, INF):
                        dist[cid], via[cid] = c, ("pin", i, d)
            for _ in range(len(avail)):                       # ... and on through risers, also by way of a channel in between
                for X in list(dist):
                    for Y in avail:
                        if Y != X and frozenset((X, Y)) not in banned:
                            c = dist[X] + abs(ty[(X, net)] - ty[(Y, net)]) + RISER
                            if c < dist.get(Y, INF) - 1e-9:
                                dist[Y], via[Y] = c, ("riser", X)
            best = None
            for t in range(len(pieces)):
                if t in connected:
                    continue
                for ct, it, Y, dt in att.get(t, []):
                    if Y not in dist:
                        continue
                    xt, v = pins[it]["x"], via[Y]
                    if v is None:                           # a trunk is there already: it is lengthened to the new column
                        xs = [pins[i]["x"] for i, _ in used[Y]] or [xt]
                        dx = 0.0 if min(xs) <= xt <= max(xs) else min(abs(xt - x) for x in xs)
                    else:
                        dx = abs(pins[v[1]]["x"] - xt) if v[0] == "pin" else 0.0
                    cost = dist[Y] + ct + dx
                    if best is None or cost < best[0]:
                        best = (cost, t, it, Y, dt)
            if best is None:
                if partial:
                    break
                raise EngineError(f"no channel with a track for {net} joins its blocks")
            _, t, it, Y, dt = best
            Z = Y
            while via.get(Z) is not None and via[Z][0] == "riser":
                risers.append((via[Z][1], Z))
                used.setdefault(Z, [])
                Z = via[Z][1]
            if via.get(Z) is not None:
                used.setdefault(Z, []).append((via[Z][1], via[Z][2]))
            used.setdefault(Y, []).append((it, dt))
            connected.add(t)
        return used, risers, connected

    def _link(self, eng, net, pins, pieces, trk, W, only=None, partial=False):
        """Join the pieces of a net through the channels: pin columns lengthened into a channel, a met4 trunk across them, risers
        between channels. A connection that cannot be drawn is left out of the next plan (up to 6 plans).
        -> report, or None when `partial` and nothing could be joined"""
        banned, err = set(), None
        for _ in range(6):
            used, risers, reached = self._plan(net, pins, pieces, trk, banned, only, partial)
            if not used:
                return None
            eng.store.checkpoint()
            try:
                trunks, length = {}, 0.0
                cx = sum(p["x"] for p in pins) / len(pins)
                for cid, atts in used.items():
                    y, xs, who = trk[(cid, net)], [], {}
                    if not atts:                               # only risers meet here: a short trunk for them to land on
                        eng.route(net, "met4", [[cx - 0.2, y], [cx + 1.2, y]], W, extend=False)
                        trunks[cid] = {"y": y, "xa": cx, "xb": cx + 1.0}
                        length += 1.0
                        continue
                    for i, d in dict.fromkeys(atts):       # the columns first (lengthened into the channel), then the trunk across them
                        p = pins[i]
                        a_ = p["yt"] - 0.3 if d == "up" else p["yb"] + 0.3
                        try:
                            xs.append(self._extend(eng, net, p, a_, y))
                        except EngineError as e:
                            raise _Blocked((i, cid), f"{p['block']} cannot reach channel {cid}: {e}")
                        who[xs[-1]] = i
                        length += abs(y - a_)
                    xa, xb = min(xs), max(xs)
                    if xb - xa < 1.0:
                        xb = xa + 1.0
                    info = eng.route(net, "met4", [[xa - 0.2, y], [xb + 0.2, y]], W, extend=False)
                    vx = [v["at"][0] for v in info["vias"] if v["type"] == "via3"]
                    lone = [x for x in set(xs) if not any(abs(x - v) <= 0.45 for v in vx)]     # two columns at one x share a via
                    if lone:                              # a via refused (too close to another one): use another pin of that piece
                        raise _Blocked((who[lone[0]], cid), f"the trunk of {net} in {cid} got no via on the pin column at x = {lone[0]}")
                    trunks[cid] = {"y": y, "xa": xa, "xb": xb}
                    length += xb - xa
                for X, Y in risers:
                    try:
                        r = self._riser(eng, net, trunks[X], trunks[Y], W)
                    except EngineError as e:
                        raise _Blocked(frozenset((X, Y)), str(e))
                    length += r["length_um"]
                eng.store._undo.pop()
                c0 = next(iter(trunks))
                return {"how": "channel trunk" + ("s" if len(trunks) > 1 else "") + (f" + {len(risers)} riser(s)" if risers else ""),
                        "channels": sorted(trunks), "length_um": round(length, 1), "label": ("met4", trunks[c0]["xa"] + 0.1, trunks[c0]["y"]),
                        "joined": [i for q in reached for i in pieces[q]], "n_trunks": len(trunks), "n_risers": len(risers)}
            except _Blocked as e:
                eng.store.rollback_last()
                banned.add(e.key)
                err = e
            except EngineError:
                eng.store.rollback_last()
                if partial:
                    return None
                raise
        if partial:
            return None
        raise EngineError(f"{net}: {err}")

    def _across(self, eng, net, p, x):
        """A met4 wire from the pin column `p` to a riser at `x`, at a free height of the column (met4 has five times the tracks
        of met5; it is free over transistors and resistors, not over capacitors). Not over matched devices. -> report or None"""
        xa, xb = min(p["x"], x), max(p["x"], x)
        mid = (p["yb"] + p["yt"]) / 2
        n = int((p["yt"] - p["yb"] - 1.0) / 0.4)
        for y in sorted((round(p["yb"] + 0.5 + 0.4 * k, 3) for k in range(max(n, 0) + 1)), key=lambda v: abs(v - mid)):
            rect = (xa - 0.2, y - 0.2, xb + 0.2, y + 0.2)
            if eng.conflicts("met4", rect, net) or eng.over_keepout(rect):
                continue
            eng.store.checkpoint()
            try:
                info = eng.route(net, "met4", [[xa - 0.2, y], [xb + 0.2, y]], 0.4, extend=False)
                vx = [v["at"][0] for v in info["vias"] if v["type"] == "via3"]
                if not all(any(abs(c - v) <= 0.45 for v in vx) for c in (xa, xb)):
                    raise EngineError("a via3 is missing")
                eng.store._undo.pop()
                return {"how": "met4 wire to a riser", "y": y, "length_um": round(xb - xa, 1), "label": ("met4", xa + 0.3, y)}
            except EngineError:
                eng.store.rollback_last()
        return None

    def _zlink(self, eng, net, p, q, sens):
        """Two pin columns that share no height (a nested block and a block above or beside it): a met3 riser at a free place
        near them that covers the height of both, and a short met4 (or met5) wire from each column to the riser."""
        ya, yb_ = min(p["yb"], q["yb"]) + 0.5, max(p["yt"], q["yt"]) - 0.5
        x0, tries = (p["x"] + q["x"]) / 2, 0
        for k in range(1, 300):
            if time.time() > self._net_deadline:           # nested blocks can cost many trials: one net gets 30 s, then it is reported
                raise EngineError(f"{net}: no connection for a nested block found in time")
            x = round(x0 + (k // 2) * 0.4 * (1 if k % 2 else -1), 3)
            if abs(x - p["x"]) < 1.6 or abs(x - q["x"]) < 1.6:
                continue
            rect = (x - 0.2, ya - 0.2, x + 0.2, yb_ + 0.2)
            if eng.conflicts("met3", rect, net) or eng.over_keepout(rect):
                continue
            tries += 1
            if tries > 8:
                break
            eng.store.checkpoint()
            try:
                eng.route(net, "met3", [[x, ya], [x, yb_]], 0.4, extend=False)
                col = {"x": x, "yb": ya, "yt": yb_, "w": 0.4}
                outs = [self._across(eng, net, e, x) or self._over(eng, net, [e, col], sens) for e in (p, q)]
                if not all(outs):
                    raise EngineError("no free height for a wire from a column to the riser")
                eng.store._undo.pop()
                return {"how": "riser between two blocks", "channels": [], "label": outs[0]["label"],
                        "length_um": round(yb_ - ya + abs(x - p["x"]) + abs(x - q["x"]), 1)}
            except EngineError:
                eng.store.rollback_last()
        return None

    def _escape(self, eng, net, pins, piece, targets, rest, trk, W, sens):
        """A nested block that cannot reach a channel through its host. First a riser link to a near pin column of another piece
        of the net (`targets`). Else a met3 riser at the nearest free place comes from a channel trunk of the net (an existing
        one, or a short new one at a pin of `rest`, the pieces that are not nested) to the height of the block, and a met4 or
        met5 wire joins the riser and the block's pin column. -> report with `joined_to` (a pin index)"""
        err = EngineError(f"{net}: no way out of the host block")
        gap = lambda p, q: abs(p["x"] - q["x"]) + max(0.0, q["yb"] - p["yt"], p["yb"] - q["yt"])
        for i in sorted(piece, key=lambda i: min(gap(pins[i], pins[j]) for j in targets))[:2]:
            p = pins[i]
            for j in sorted(targets, key=lambda j: gap(p, pins[j]))[:3]:
                if gap(p, pins[j]) > 120:
                    break
                z = self._zlink(eng, net, p, pins[j], sens)
                if z:
                    return {**z, "joined_to": j}
        for i in (sorted(piece, key=lambda i: pins[i]["x"])[:2] if rest else []):
            p = pins[i]
            band = lambda y: any(c["y0"] - 0.6 <= y <= c["y1"] + 0.6 for c in self.channels if c["y1"] > c["y0"])
            trunks = [(round((w["rect"][1] + w["rect"][3]) / 2, 3), w["rect"][0], w["rect"][2], None) for w in eng.s["wires"]
                      if w["net"] == net and not w.get("block") and w["layer"] == "met4" and w["rect"][2] - w["rect"][0] > w["rect"][3] - w["rect"][1] + 0.3
                      and band((w["rect"][1] + w["rect"][3]) / 2)]
            if not trunks:                                  # none yet: a short trunk at the nearest pin of the rest that has a track
                cand = []
                for j in rest:
                    q = pins[j]
                    for d in ("up", "down"):
                        if q[d] and (q[d], net) in trk:
                            y = trk[(q[d], net)]
                            cand.append((abs(q["x"] - p["x"]) + abs(y - (q["yt"] if d == "up" else q["yb"])), j, d, y))
                trunks = [(y, None, None, (j, d)) for _, j, d, y in sorted(cand)[:2]]
            for yt_, xa, xb, stub in sorted(trunks, key=lambda t: abs(t[0] - (p["yb"] + p["yt"]) / 2))[:3]:
                eng.store.checkpoint()
                try:
                    used = []
                    if stub:
                        q, d = pins[stub[0]], stub[1]
                        xq = self._extend(eng, net, q, q["yt"] - 0.3 if d == "up" else q["yb"] + 0.3, yt_)
                        eng.route(net, "met4", [[xq - 0.2, yt_], [xq + 1.2, yt_]], W, extend=False)
                        xa, xb = xq, xq + 1.0
                        used.append(q[d])
                    ya, yb_ = (p["yb"] + 0.5, yt_) if yt_ > p["yt"] else (yt_, p["yt"] - 0.5)      # the riser covers the height of the block
                    x0 = min(max(p["x"], xa), xb)
                    done, why = None, "every place within 80 um is taken on met3"
                    tries = 0
                    for k in range(1, 400):
                        if time.time() > self._net_deadline:
                            raise EngineError(f"{net}: no way out of the host block found in time")
                        x = round(x0 + (k // 2) * 0.4 * (1 if k % 2 else -1), 3)
                        if abs(x - p["x"]) < 1.6:
                            continue
                        rect = (x - 0.2, ya - 0.2, x + 0.2, yb_ + 0.2)
                        if eng.conflicts("met3", rect, net) or eng.over_keepout(rect):
                            continue
                        tries += 1
                        if tries > 10:
                            break
                        eng.store.checkpoint()
                        try:
                            if x < xa - 0.01:                     # lengthen the trunk; the new piece laps well over the old end
                                eng.route(net, "met4", [[x - 0.2, yt_], [min(xa + 1.0, xb), yt_]], W, extend=False)
                            elif x > xb + 0.01:
                                eng.route(net, "met4", [[max(xb - 1.0, xa), yt_], [x + 0.2, yt_]], W, extend=False)
                            info = eng.route(net, "met3", [[x, ya], [x, yb_]], 0.4, extend=False)
                            if not any(v["type"] == "via3" for v in info["vias"]):
                                raise EngineError("the riser does not land on the trunk")
                            o = self._across(eng, net, p, x) or self._over(eng, net, [p, {"x": x, "yb": ya, "yt": yb_, "w": 0.4}], sens)
                            if not o:
                                raise EngineError("no free height for a met4 or met5 wire from the block to the riser")
                            eng.store._undo.pop()
                            done = (x, o)
                            break
                        except EngineError as e:
                            eng.store.rollback_last()
                            why = str(e)[:160]
                    if not done:
                        raise EngineError(f"{net}: no way out of the host block for {p['block']} ({why})")
                    eng.store._undo.pop()
                    return {"how": "riser + wire out of the host block", "channels": used, "label": done[1]["label"], "joined_to": rest[0],
                            "length_um": round(abs(yb_ - ya) + abs(done[0] - p["x"]) + (abs(yt_ - (pins[stub[0]]["yt"])) if stub else 0.0), 1)}
                except EngineError as e:
                    eng.store.rollback_last()
                    err = e
        raise err

    NEAR = 25.0

    def _route_net(self, eng, net, pins, trk, W, sens, over):
        """One net between blocks, the short connections first:
          1. met5 trunks over the blocks, near: the pins of one sub-row (or of the plain blocks of a row) that share a height
             range, and pins of neighbouring columns not further than NEAR;
          2. sub-rows of one stack joined through the channels between them;
          3. met5 trunks over the blocks, far: what is still in pieces within a row (a stack and the tall block beside it);
          4. everything left: channels between rows, risers."""
        par = list(range(len(pins)))

        def find(i):
            while par[i] != i:
                par[i] = par[par[i]]
                i = par[i]
            return i

        def pieces_of(idx):
            g = {}
            for i in idx:
                g.setdefault(find(i), []).append(i)
            return list(g.values())
        overs, links = [], []

        def over_pass(limit):
            for r in sorted({p["row"] for p in pins}):
                idx = [i for i, p in enumerate(pins) if p["row"] == r]
                plain = [i for i in idx if len(pins[i]["lane"]) == 3 and len(self.cols[r][pins[i]["lane"][1]]) == 1]
                seeds = [[i for i in idx if pins[i]["lane"] == L] for L in sorted({pins[i]["lane"] for i in idx if i not in plain},
                                                                                   key=lambda L: (self.lanes[L]["y1"] - self.lanes[L]["y0"], L))]
                for seed in seeds + ([plain] if plain else []):   # low sub-rows first: a tall block beside them joins several of them
                    xa, xb = min(pins[i]["x"] for i in seed), max(pins[i]["x"] for i in seed)
                    dist = lambda i: max(xa - pins[i]["x"], pins[i]["x"] - xb, 0.0)
                    S, sets, lo, hi = [], set(), -1e9, 1e9
                    for i in seed + sorted((i for i in idx if i not in seed and (limit is None or dist(i) <= limit)), key=dist):
                        l2, h2 = max(lo, pins[i]["yb"] + 1.0), min(hi, pins[i]["yt"] - 1.0)
                        if find(i) in sets or h2 < l2:
                            continue
                        S.append(i)
                        sets.add(find(i))
                        lo, hi = l2, h2
                    if len(S) < 2:
                        continue
                    o = self._over(eng, net, [pins[i] for i in S], sens)
                    if o:
                        overs.append(o)
                        for i in S[1:]:
                            par[find(i)] = find(S[0])

        def link_pass(idx, only, partial):
            pc = pieces_of(idx)
            if len(pc) < 2:
                return
            h = self._link(eng, net, pins, pc, trk, W, only, partial)
            if h:
                links.append(h)
                for i in h["joined"][1:]:
                    par[find(i)] = find(h["joined"][0])
        if over:
            over_pass(self.NEAR)
        for r, c in sorted({p["lane"][:2] for p in pins if len(self.cols[p["row"]][p["lane"][1]]) > 1}):
            link_pass([i for i, p in enumerate(pins) if p["lane"][:2] == (r, c)], {f"S{r}.{c}.{k}" for k in range(len(self.cols[r][c]) - 1)}, True)
        if over:
            over_pass(None)
        escapes = []
        nested = [pc for pc in pieces_of(range(len(pins))) if all(len(pins[i]["lane"]) == 4 for i in pc)]
        if nested and len(pieces_of(range(len(pins)))) > 1:
            eng.store.checkpoint()
            n_links, keep_par = len(links), list(par)
            try:                                              # first as for any block: up or down through the host, if the way is free
                link_pass(range(len(pins)), None, False)
                eng.store._undo.pop()
            except EngineError:                               # no: the other pieces first, then a way out for each nested one
                eng.store.rollback_last()
                del links[n_links:]
                par[:] = keep_par
                rest = [i for i in range(len(pins)) if len(pins[i]["lane"]) == 3]
                if rest:
                    link_pass(rest, None, False)
                while len(pieces_of(range(len(pins)))) > 1:
                    comps, last, joined = pieces_of(range(len(pins))), None, False
                    main = find(rest[0]) if rest else find(max(comps, key=len)[0])
                    for pc in comps:
                        if find(pc[0]) == main:
                            continue
                        targets = [i for i in range(len(pins)) if find(i) != find(pc[0])]
                        try:
                            e = self._escape(eng, net, pins, pc, targets, rest, trk, W, sens)
                        except EngineError as e_:
                            last = e_
                            continue
                        escapes.append(e)
                        par[find(pc[0])] = find(e["joined_to"])
                        joined = True
                    if not joined:
                        raise last
        else:
            link_pass(range(len(pins)), None, False)
        nt, nr = sum(h["n_trunks"] for h in links), sum(h["n_risers"] for h in links)
        n4 = sum(1 for o in overs if o["how"].startswith("met4"))
        how = " + ".join(x for x in [(f"{len(overs)} wire(s) over the blocks ({n4} on met4, {len(overs) - n4} on met5)" if len(overs) > 1 else overs[0]["how"]) if overs else "",
                                     ("channel trunks" if nt > 1 else "channel trunk") if nt else "", f"{nr} riser(s)" if nr else "",
                                     f"{len(escapes)} riser link(s) for nested blocks" if escapes else ""] if x)
        every = overs + links + escapes
        return {"how": how, "length_um": round(sum(o["length_um"] for o in every), 1),
                "label": every[0]["label"], "channels": sorted({c for h in links + escapes for c in h["channels"]})}

    def route(self, eng, nets=None, order=None, widths=None, over_blocks=True, path_router=False):
        """Route nets between blocks (all nets when `nets` is None). Per net, in this order of preference:
          1. met5 trunks over the blocks for pins that share a height range, the rest through the channels;
          2. the channels only;
          3. (plain rows with roomy channels only) the old scheme: a trunk above every row and the spine at the right side.
        Every wire goes through the engine's checks; a net that cannot be routed is reported, not drawn."""
        if any(not isinstance(n, str) for n in (order or [])):
            raise EngineError("order must be a list of net names")
        order = list(order or []) + [n for n in self.default_order() if n not in (order or [])]
        trk = self.tracks(order, widths)
        nb = self.net_blocks()
        sens = self._sensitive_boxes(eng)
        rep = {"routed": [], "failed": [], "skipped": []}
        store = eng.store
        chan = {c["id"]: c for c in self.channels}

        def spare(net, pins):
            """Fitted channels keep one spare track: a net that finds no track of its own in a channel next to its pins may take
            a spare that is still free. -> {(channel, net): y}"""
            out = {}
            for cid in sorted({p[d] for p in pins for d in ("up", "down") if p[d]}):
                ch = chan[cid]
                if (cid, net) in trk or ch["y1"] - ch["y0"] < SPARE - 1e-6:
                    continue
                y = round(ch["y1"] - SPARE / 2, 3)
                taken = any(w["layer"] == "met4" and not w.get("block") and w["net"] != net and w["rect"][1] < y + 0.6 and w["rect"][3] > y - 0.6
                            and w["rect"][0] < ch["x1"] + 2 and w["rect"][2] > ch["x0"] - 2 for w in eng.s["wires"])
                if not taken:
                    out[(cid, net)] = y
            return out
        for net in (nets or self.default_order()):                # the sequence of the trial route; `order` only sets the tracks
            if net not in nb:
                raise EngineError(f"{net} is not a net between blocks. Nets between blocks: {sorted(nb)}")
            if eng.connectivity(net)["connected"] and (net not in self.D.pins or any(p["net"] == net for p in eng.s["pins"])):
                rep["skipped"].append(net)
                continue
            W = self.net_width(net, widths)
            pins = self.pins_abs(net)
            self._net_deadline = time.time() + 30.0
            store.checkpoint()
            try:
                if len(pins) == 1:
                    if net in self.D.pins:
                        eng.add_pin(net, "met3", pins[0]["x"], pins[0]["yt"] - 0.3)
                    rep["routed"].append({"net": net, "how": "one block only: pin label on its column"})
                    store._undo.pop()
                    continue
                how, err = None, None
                tries = [(trk, o, "") for o in ((True, False) if over_blocks else (False,))]
                if isinstance(self.use, dict) and W <= 0.4 + 1e-6:
                    tries.append((None, over_blocks, " (on a spare track)"))
                for tk, over, note in tries:
                    if tk is None:
                        sp = spare(net, pins)
                        if not sp:
                            continue
                        tk = {**trk, **sp}
                    store.checkpoint()
                    try:
                        how = self._route_net(eng, net, pins, tk, W, sens, over)
                        con = eng.connectivity(net)
                        if not con["connected"]:
                            raise EngineError(f"after routing, {net} still has {len(con['islands'])} islands")
                        store._undo.pop()
                        how["how"] += note
                        break
                    except EngineError as e:
                        store.rollback_last()
                        how, err = None, err or e
                if how is None:
                    raise err
                if net in self.D.pins:
                    eng.add_pin(net, *how["label"])
                how.pop("label", None)
                self.used |= {(cid, net) for cid in how.get("channels", [])}
                store._undo.pop()
                rep["routed"].append({"net": net, "blocks": nb[net], "width": W, **how})
            except EngineError as e:
                store.rollback_last()
                r = {"routed": [], "failed": []}
                if not self.has_stacks() and self.use is None:          # last resort: the trunk-and-spine scheme
                    r = self._spine_route(eng, [net], order, widths)
                if r["routed"]:
                    self.used |= {(f"P{x}", net) for x in r["routed"][0].get("rows", [])}
                    rep["routed"].append({**r["routed"][0], "how": "trunks and the spine at the side (the shorter schemes failed: " + str(e)[:120] + ")"})
                else:
                    rep["failed"].append({"net": net, "reason": str(e)[:300] + (" | spine: " + r["failed"][0]["reason"][:200] if r["failed"] else "")})
        if path_router:                                       # trial routes; the real routing completes with the DRC-checked
            self._path_route(eng, rep, nb)                    # Toolbox.complete_routing instead (PllRun.t_route_top)
        rep["unused_pins_padded"] = eng.pad_unused_pins()
        con = eng.connectivity()
        rep["still_open_nets"] = sorted(n for n, v in con.items() if not v["connected"])
        rep["pins_missing"] = [p for p in self.D.pins if p not in {q["net"] for q in eng.s["pins"]}]
        rep["top_wire_um"] = round(sum(max(w["rect"][2] - w["rect"][0], w["rect"][3] - w["rect"][1]) for w in eng.s["wires"] if not w.get("block")), 1)
        return rep

    def _path_route(self, eng, rep, nb):
        """Last resort for the nets that no track scheme could route (a pin column walled in by its neighbours, a nested block,
        a channel without a free track): a shortest path on met2 / met3 / met4 around everything that is there (ola/maze.py),
        after all other nets are in place. Only for a few nets (an arrangement that leaves many nets open is a bad arrangement,
        not a routing problem) and within a time limit. Changes `rep` in place. Not checked by Magic: used for trial routes,
        which only ask whether an arrangement can be wired and how large it gets."""
        if not rep["failed"] or len(rep["failed"]) > PATH_MAX_NETS or os.environ.get("OLA_TOP_PATH_ROUTER", "1") == "0":
            return
        from . import maze
        store, t_end, still = eng.store, time.time() + PATH_SECONDS, []
        for f in rep["failed"]:
            net, left = f["net"], t_end - time.time()
            if left < 5.0:
                f["reason"] += " | path router: no time left for this net"
                still.append(f)
                continue
            store.checkpoint()
            ok, r = False, {}
            try:
                n0 = len(eng.s["wires"])
                r = maze.close_net(eng, net, seconds=min(PATH_SECONDS_NET, left))
                ok = bool(r.get("connected"))
                if ok and net in self.D.pins and not any(p["net"] == net for p in eng.s["pins"]):
                    pin = self.pins_abs(net)[0]
                    eng.add_pin(net, "met3", pin["x"], pin["yt"] - 0.3)
            except EngineError as e:
                ok, r = False, {"why": str(e)}
            if ok:
                store._undo.pop()
                rep["routed"].append({"net": net, "blocks": nb.get(net), "how": "path router on met2-met4 (last resort: no track scheme found a way)",
                                      "length_um": round(sum(j.get("length_um") or 0.0 for j in r.get("joined", [])), 1),
                                      "vias": sum(j.get("vias") or 0 for j in r.get("joined", []))})
            else:
                store.rollback_last()
                f["reason"] += " | path router: " + str(r.get("why", "no path"))[:160]
                still.append(f)
        rep["failed"] = still

    def _spine_route(self, eng, nets=None, order=None, widths=None):
        """Route nets between blocks (all nets when `nets` is None). Returns a report; refused wires are listed, not drawn."""
        if any(not isinstance(n, str) for n in (order or [])):
            raise EngineError("order must be a list of net names")
        order = list(order or []) + [n for n in self.default_order() if n not in (order or [])]
        trk = self.tracks(order, widths)
        nb = self.net_blocks()
        rowof = {b: self.lane_of[b][0] for b in self.pos}
        trk = {(int(cid[1:]), n): y for (cid, n), y in trk.items() if cid.startswith("P")}
        spine_nets = [n for n in order if n in nb and len({rowof[b] for b in nb[n]}) > 1]
        sx = {}
        x = self.spine_x
        for n in spine_nets:
            w = self.net_width(n, widths)
            sx[n] = round(x + w / 2, 3)
            x += w + 0.6
        rep = {"routed": [], "failed": [], "skipped": []}
        for net in (nets or order):
            if net not in nb:
                raise EngineError(f"{net} is not a net between blocks. Nets between blocks: {sorted(nb)}")
            if eng.connectivity(net)["connected"] and (net not in self.D.pins or any(p["net"] == net for p in eng.s["pins"])):
                rep["skipped"].append(net)
                continue
            W = self.net_width(net, widths)
            cols = {}
            for b in nb[net]:
                for p in self.blocks[b]["pins"][net]:
                    cols.setdefault(rowof[b], []).append((round(self.pos[b][0] + p["x"], 3), round(self.pos[b][1] + p["top"], 3), p["width"], b))
            n_cols = sum(len(v) for v in cols.values())
            store = eng.store
            store.checkpoint()
            try:
                if any((r_, net) not in trk for r_ in cols):
                    raise EngineError(f"no track for {net} above one of its rows")
                if n_cols == 1 and net not in sx:
                    (xc, yt, wc, b) = next(iter(cols.values()))[0]
                    if net in self.D.pins:
                        eng.add_pin(net, "met3", xc, yt - 0.3)
                    rep["routed"].append({"net": net, "note": "one block only: pin label on its column"})
                    store._undo.pop()
                    continue
                length = 0.0
                for r, cl in sorted(cols.items()):
                    y = trk[(r, net)]
                    xs = [c[0] for c in cl] + ([sx[net]] if net in sx else [])
                    xa, xb = min(xs), max(xs)
                    if xb - xa < 1.0:
                        xb = xa + 1.0
                    eng.route(net, "met4", [[xa - 0.2, y], [xb + 0.2, y]], W, extend=False)
                    length += xb - xa
                    for xc, yt, wc, b in cl:
                        eng.route(net, "met3", [[xc, yt - 0.3], [xc, y]], wc, extend=False)
                        length += y - yt
                if net in sx:
                    ys = [trk[(r, net)] for r in cols]
                    eng.route(net, "met3", [[sx[net], min(ys)], [sx[net], max(ys)]], max(W, 0.4), extend=False)
                    length += max(ys) - min(ys)
                if net in self.D.pins:
                    r0 = min(cols)
                    eng.add_pin(net, "met4", min(c[0] for c in cols[r0]) + 0.1, trk[(r0, net)])
                con = eng.connectivity(net)
                if not con["connected"]:
                    raise EngineError(f"after routing, {net} still has {len(con['islands'])} islands")
                store._undo.pop()
                rep["routed"].append({"net": net, "rows": sorted(cols), "blocks": nb[net], "width": W, "length_um": round(length, 1),
                                      "via_spine": net in sx})
            except EngineError as e:
                store.rollback_last()
                rep["failed"].append({"net": net, "reason": str(e)[:400]})
        con = eng.connectivity()
        rep["still_open_nets"] = sorted(n for n, v in con.items() if not v["connected"])
        rep["pins_missing"] = [p for p in self.D.pins if p not in {q["net"] for q in eng.s["pins"]}]
        return rep
