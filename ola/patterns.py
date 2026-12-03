"""Finger-order patterns for matched MOS arrays.

A row is a list of tokens (one token = one finger = the name of its device, or "DUM" for a dummy finger).
`make_rows` turns a named matching style into rows; the worker may also pass rows explicitly.

  common_centroid / ABBA  every row is a palindrome, so all devices share the row centre
                          (2 equal devices: A B B A A B B A; otherwise a weighted interleave, mirrored)
  center_ref              palindrome with the reference (diode-connected, else the smallest) device in the middle
  interdigitated / ABAB   A B A B ...   (not a palindrome: centroids differ by one pitch)
  sequential / AABB       A A B B ...   (no matching; a deliberate baseline)
With n_rows > 1 every device is split evenly over the rows; for two devices the odd rows are swapped
(A B B A over B A A B), which is the 2-D common centroid.
"""

DUM = "DUM"
ALIASES = {"abba": "common_centroid", "common_centroid": "common_centroid", "cc": "common_centroid",
           "center_ref": "center_ref", "centre_ref": "center_ref",
           "abab": "interdigitated", "interdigitated": "interdigitated",
           "aabb": "sequential", "sequential": "sequential",
           "mirror": "mirror", "mirrored": "mirror", "mirror_image": "mirror"}


def _weighted_interleave(counts):
    """Round-robin by remaining share: [(name, n)] -> token list, e.g. A:2 B:1 -> A B A."""
    total = {n: c for n, c in counts}
    left = dict(total)
    order = [n for n, _ in counts]
    out = []
    while any(left.values()):
        n = max((n for n in order if left[n] > 0), key=lambda n: (left[n] / total[n], -order.index(n)))
        out.append(n)
        left[n] -= 1
    return out


def _half_abba(a, b, h):
    cyc = [a, b, b, a]
    out, ca, cb, i = [], 0, 0, 0
    while ca < h or cb < h:
        t = cyc[i % 4]
        i += 1
        if t == a and ca < h:
            out.append(a)
            ca += 1
        elif t == b and cb < h:
            out.append(b)
            cb += 1
    return out


def row_sequence(counts, style, ref=None):
    """counts: [(device, fingers in this row)] -> tokens (no dummies)."""
    counts = [(n, c) for n, c in counts if c > 0]
    if style == "sequential":
        return [n for n, c in counts for _ in range(c)]
    if style == "interdigitated":
        return _weighted_interleave(counts)
    half = [(n, c // 2) for n, c in counts]
    odd = [n for n, c in counts if c % 2]
    if style == "center_ref":
        # outermost: largest devices; innermost: the reference
        key = lambda x: (x[0] == ref, -x[1])
        left = [n for n, h in sorted(half, key=key) for _ in range(h)]
    elif len(counts) == 2 and counts[0][1] == counts[1][1]:
        left = _half_abba(counts[0][0], counts[1][0], half[0][1])
    else:
        left = _weighted_interleave([x for x in half if x[1] > 0])
    return left + odd + left[::-1]


def mirror_sequence(counts, mates):
    """A row that is its own mirror image when every device is swapped for its partner: the first device of every pair on the
    left (the pairs from the outside in), the partners mirrored on the right: A A C | D B B. Each device of a pair then has
    exactly the surroundings of its partner, mirrored. counts: [(device, fingers in this row)]."""
    left, done = [], set()
    for n, c in counts:
        if n in done:
            continue
        m = mates.get(n)
        if m is None or dict(counts).get(m) != c:
            raise ValueError(f"pattern 'mirror' needs matched pairs of equal finger count; {n} has no such partner in this component")
        done |= {n, m}
        left += [n] * c
    return left + [mates[t] for t in left[::-1]]


def make_rows(devices, style="common_centroid", n_rows=1, dummies=True, ref=None, mates=None):
    """devices: [(name, m, (w, l))] in netlist order. Returns (rows bottom->top, warnings).

    Devices of different W/L never share a row: each size group gets its own n_rows rows.
    mates {device: partner}: needed by the pattern 'mirror' (mirror_sequence; with two rows the upper one is the lower one
    reversed, so the pair also has one common centroid)."""
    style = ALIASES.get(str(style).lower())
    if style is None:
        raise ValueError("pattern must be one of: common_centroid (ABBA), center_ref, interdigitated (ABAB), sequential (AABB), "
                         "mirror (A A B B as a mirror image: the two nets of a matched pair get identical strips and dummies), "
                         "or pass explicit rows")
    warns = []
    groups = {}
    for n, m, wl in devices:
        groups.setdefault(wl, []).append((n, m))
    rows = []
    biggest = max(sum(m for _, m in devs) for devs in groups.values())
    n_all = n_rows
    for wl, devs in groups.items():
        n_rows = n_all
        for n, m in devs:
            if m % n_rows:
                # a SMALL size group beside a large one (a one-finger replica or sense device in the component of a pass device
                # of hundreds of fingers) keeps as many rows as its fingers allow: it must not hold the large device in one row
                # (a pass device of 2,000 fingers was a strip of 1,060 um because of a one-finger replica, 2026-12-02)
                if len(groups) > 1 and sum(mm for _, mm in devs) * 8 <= biggest:
                    n_rows = max(k for k in range(1, n_all + 1) if all(mm % k == 0 for _, mm in devs))
                    warns.append(f"size group W/L={wl} ({', '.join(x for x, _ in devs)}) has too few fingers for {n_all} rows: drawn in {n_rows}")
                    break
                raise ValueError(f"{n} has m={m} fingers, which does not split evenly over n_rows={n_rows}. "
                                 f"Valid n_rows for this component: {[k for k in range(1, 9) if all(mm % k == 0 for _, mm in devs)]}")
        per = [(n, m // n_rows) for n, m in devs]
        if style in ("common_centroid", "center_ref") and sum(1 for _, c in per if c % 2) > 1:
            warns.append(f"size group W/L={wl}: more than one device has an odd finger count per row, "
                         "so the row cannot be a perfect palindrome (check the centroid offset in get_metrics)")
        base = mirror_sequence(per, mates or {}) if style == "mirror" else row_sequence(per, style, ref=ref)
        for r in range(n_rows):
            seq = list(base)
            if r % 2 and style == "mirror":
                seq = seq[::-1]
            elif r % 2 and len(per) == 2 and per[0][1] == per[1][1] and style == "common_centroid":
                a, b = per[0][0], per[1][0]
                seq = [b if t == a else a for t in seq]           # A B B A over B A A B
            elif r % 2 and style in ("interdigitated", "sequential"):
                seq = seq[::-1]
            rows.append(([DUM] if dummies else []) + seq + ([DUM] if dummies else []))
    return rows, warns


def make_grid(devices, n_rows, dummies=True, style="common_centroid"):
    """2-D array of unit cells (MIM capacitors, PNPs): devices [(name, count)] -> rows (bottom -> top), warnings.

    common_centroid: cells are paired point-symmetrically about the array centre and each pair goes to one device, so
    every device's centroid is the centre. A device with an odd count takes the centre cell (possible for one device,
    on a grid with odd rows and columns). Pairs are handed out from the centre outwards in a weighted interleave, so
    the units of each device are spread over the array. Unused cells become dummies; dummies=True adds a dummy ring.
    sequential: row-major fill (a baseline without matching)."""
    warns = []
    total = sum(c for _, c in devices)
    R = max(1, int(n_rows))
    C = -(-total // R)
    if style == "sequential":
        flat = [n for n, c in devices for _ in range(c)] + [DUM] * (R * C - total)
        grid = [flat[r * C:(r + 1) * C] for r in range(R)]
    else:
        odd = [n for n, c in devices if c % 2]
        if odd:                                              # an odd-count device needs a true centre cell: odd rows and odd columns
            need = total + (len(odd) - 1) % 2                # an unpaired second leftover wastes the cell opposite to it
            if R % 2 == 0:
                R += 1
            C = -(-need // R)
            if C % 2 == 0:
                C += 1
        cy, cx = (R - 1) / 2, (C - 1) / 2
        cells = sorted(((r, k) for r in range(R) for k in range(C)), key=lambda p: ((p[0] - cy) ** 2 + (p[1] - cx) ** 2, p))
        grid = [[None] * C for _ in range(R)]
        centre = (int(cy), int(cx)) if R % 2 and C % 2 else None
        left = dict(devices)
        if centre and odd:
            grid[centre[0]][centre[1]] = odd[0]
            left[odd[0]] -= 1
            odd = odd[1:]
        pairs = []
        for r, k in cells:
            m = (R - 1 - r, C - 1 - k)
            if (r, k) < m and grid[r][k] is None:
                pairs.append(((r, k), m))
        if odd:                                              # further odd devices: the innermost pair(s), one unit on each side of the centre
            warns.append(f"{odd} also have an odd unit count: only {devices and [n for n, c in devices if c % 2][0]} can take the centre, "
                         f"so the centroid of {odd} is off by about one unit pitch")
            spots = [c for pr in pairs[:(len(odd) + 1) // 2] for c in pr]
            pairs = pairs[(len(odd) + 1) // 2:]
            for n, (r, k) in zip(odd, spots):
                grid[r][k] = n
                left[n] -= 1
        seq = _weighted_interleave([(n, c // 2) for n, c in left.items() if c // 2 > 0])
        for (a, b), n in zip(pairs, seq):
            grid[a[0]][a[1]] = grid[b[0]][b[1]] = n
            left[n] -= 2
        grid = [[t or DUM for t in row] for row in grid]
    if dummies:
        if R == 1:
            grid = [[DUM] + grid[0] + [DUM]]
        else:
            grid = [[DUM] * (C + 2)] + [[DUM] + row + [DUM] for row in grid] + [[DUM] * (C + 2)]
    return grid, warns


def describe(rows):
    return " / ".join(" ".join(r) for r in rows)
