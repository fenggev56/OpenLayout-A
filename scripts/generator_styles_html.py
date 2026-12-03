#!/usr/bin/env python3
"""The styles of the device generators, side by side: the earlier geometry of a component, the default of generation 2, the
default of generation 3 (state "gen": 3: mirrored rows around one gate channel, two via cuts) and the other styles the model
can choose, drawn to the same scale with size, area and metal length per net.

  source env.sh; python3 scripts/generator_styles_html.py [--out results/debug/generator_styles.html] [<run folder>:<component> ...]

Without arguments: the first two-row transistor component of the latest finished run of four designs, and one single-row one.
The run folders are only read for which devices form a component and in which order; the geometry is generated here."""
import argparse, copy, glob, html, json, os, shutil, sys, tempfile
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
sys.path.insert(0, os.path.join(ROOT, "scripts"))
import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
from ola import design as D, state as S, engine as EN
import explain_component as X

E = html.escape
VARIANTS = [("earlier geometry", None, None),
            ("generation 2 default:\nrows stacked, one via cut", 2, {}),
            ("default: rows mirrored around one\ngate channel, two via cuts", 3, {}),
            ("rows = stacked", 3, {"rows": "stacked"}),
            ("vias = single", 3, {"vias": "single"}),
            ("tracks = one_per_net", 3, {"tracks": "one_per_net"}),
            ("supply = track", 3, {"supply": "track"})]


def default_items():
    out = []
    for dn in ("cm_n_1to4", "cm_p_1to2to4", "dp_n_cc2d", "comp_strongarm"):
        runs = sorted(r for r in glob.glob(os.path.join(ROOT, "runs", dn, "2*")) if os.path.exists(os.path.join(r, "signoff", "layout_state.json")))
        d = D.Design(dn)
        for run in reversed(runs):
            s0 = json.load(open(os.path.join(run, "signoff", "layout_state.json")))
            mos = [(cn, c) for cn, c in s0["components"].items() if not c.get("cmos") and d.units[c["devices"][0]]["type"] in ("nfet", "pfet")]
            two = [cn for cn, c in mos if len(c["rows"]) == 2]
            if two:
                out.append(f"{os.path.relpath(run, ROOT)}:{two[0]}")
                if dn == "comp_strongarm":
                    out += [f"{os.path.relpath(run, ROOT)}:{cn}" for cn, c in mos if len(c["rows"]) == 1][:1]
                break
    return out


def metal(g):
    """um of metal 1 + metal 2 per net inside the component: the tracks, and the risers that end on them."""
    out = {}
    for b in g["bars"]:
        out[b["net"]] = out.get(b["net"], 0.0) + (b["x1"] - b["x0"])
    return {n: round(v, 2) for n, v in sorted(out.items())}


def riser(g):
    """Total metal-1 area of the array (risers), um2: what the strips and gates carry besides their track."""
    a = g["array_bbox"]
    return round(sum((b[2] - b[0]) * (b[3] - b[1]) for l, b in g["shapes"] if l == "metal1" and b[0] >= a[0] - 0.01 and b[2] <= a[2] + 0.01), 2)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("items", nargs="*")
    ap.add_argument("--out", default=os.path.join(ROOT, "results", "debug", "generator_styles.html"))
    a = ap.parse_args()
    items = a.items or default_items()
    tmp = tempfile.mkdtemp(prefix="ola_styles_")
    parts, rows = [], []
    for it in items:
        run, cn = it.rsplit(":", 1)
        s0 = json.load(open(os.path.join(ROOT, run, "signoff", "layout_state.json")))
        d = D.Design(s0["design"])
        gens = []
        for title, gen, sty in VARIANTS:
            s = copy.deepcopy(s0)
            s["wires"], s["vias"], s["pins"] = [], [], []
            s.pop("gen", None)
            s["components"][cn].pop("style", None)
            if gen is not None:
                s["gen"] = gen
                s["components"][cn]["style"] = dict(sty)
            st = S.StateStore(d.name, tmp)
            st.s = s
            g = EN.Engine(d, st, os.path.join(tmp, "work")).gen(cn)
            gens.append((title, sty, g))
        comp = s0["components"][cn]
        W = max(g["size"][0] for _, _, g in gens)
        H = max(g["size"][1] for _, _, g in gens)
        fig, axes = plt.subplots(1, len(gens), figsize=(3.0 * len(gens), 3.0 * H / max(W, 1.0) + 0.9), squeeze=False)
        a0 = gens[0][2]["size"][0] * gens[0][2]["size"][1]
        seen = set()
        for ax, (title, sty, g) in zip(axes[0], gens):
            w, h = g["size"]
            same = (w, h, tuple(sorted((b["net"], b["y"]) for b in g["bars"]))) in seen
            seen.add((w, h, tuple(sorted((b["net"], b["y"]) for b in g["bars"]))))
            X.draw(ax, [(l, b) for l, b in g["shapes"]], list(X.STYLE), (W, H))
            for b in g["bars"]:                          # the tracks themselves (the generator's shapes hold only their vias)
                bw = b.get("w") or 0.3
                ax.add_patch(X.Rectangle((b["x0"], b["y"] - bw / 2), b["x1"] - b["x0"], bw, facecolor="#e45bd0", edgecolor="#8a1b78", lw=0.5, alpha=0.45, zorder=9))
                ax.text(b["x1"] + 0.05, b["y"], b["net"], fontsize=5, va="center", color="#8a1b78")
            ax.set_title(f"{title}\n{w} x {h} um = {w * h:.1f} um2 ({100 * (w * h / a0 - 1):+.0f} %)" + ("\n(same as another style here)" if same else ""), fontsize=6.5)
            rows.append((s0["design"], cn, title, w, h, round(w * h, 1), round(100 * (w * h / a0 - 1)), len([b for b in g["bars"] if b["kind"] != "ring"]), riser(g), metal(g)))
        parts.append(f"<h2>{E(s0['design'])} / {E(cn)}</h2><p>rows {E(json.dumps(comp['rows']))}, rings {E(json.dumps(comp['rings']))}</p>"
                     f"<img src='data:image/png;base64,{X.b64(fig, dpi=200)}'>")
    shutil.rmtree(tmp, ignore_errors=True)
    tab = "<table><tr><th>Design</th><th>Component</th><th>Style</th><th>Width (um)</th><th>Height (um)</th><th>Area (um2)</th><th>Against earlier</th>" \
          "<th>Tracks</th><th>Riser metal 1 (um2)</th><th>Track length per net (um)</th></tr>" + \
          "".join("<tr>" + "".join(f"<td>{E(str(v))}</td>" for v in (r[0], r[1], r[2].replace(chr(10), ' '), r[3], r[4], r[5], f"{r[6]:+d} %", r[7], r[8], ", ".join(f"{k} {v}" for k, v in r[9].items()))) + "</tr>" for r in rows) + "</table>"
    page = f"""<!doctype html><html><head><meta charset='utf-8'><title>Generator styles</title><style>
body{{font-family:system-ui,sans-serif;max-width:1500px;margin:24px auto;padding:0 16px;color:#222}} img{{max-width:100%;border:1px solid #ddd}}
table{{border-collapse:collapse;font-size:13px}} td,th{{border:1px solid #ccc;padding:3px 7px;text-align:left}} th{{background:#f1f1f1}} code{{background:#f4f4f4;padding:1px 4px}}
</style></head><body><h1>Device generator styles</h1>
<p>Every picture row shows one component drawn seven ways, to the same scale: the earlier geometry, the default of generation 2,
the default now (generation 3), and choices the model has through
<code>set_style(component, supply=, tracks=, ring_gap=, rows=, vias=)</code>. <code>shape_options</code> lists the
size of every style of a component before anything is changed. Colours: brown / green diffusion, red poly, blue metal 1, pink metal 2
tracks (net name at the right end), hatched tap ring.</p>
<ul><li><b>rows = mirrored</b> (default; components of two or more rows): rows in pairs, the upper one upside down, so the gates of both rows face one channel between them and both source / drain sides face the tap ring. A gate net shared by the fingers above each other is ONE track for both rows; a matched pair in ABBA over BAAB keeps a track per row, each net once near and once far; both rows send the ring's net straight into the ring. <b>rows = stacked</b>: every row upright with its own gate tracks.</li>
<li><b>vias = double</b> (default): a track over the diffusion is 0.6 um wide and joined to every strip with two via cuts, where the finger width holds the tracks at that size (0.64 um for one net, 1.44 um for two). <b>vias = single</b>: 0.3 um, one cut.</li>
<li><b>tracks = over</b> (default): the source / drain tracks lie on metal 2 over the diffusion, each along the whole row, so every finger has the same metal above it. No risers, no track rows below the row. As many nets as the finger width holds (1 from 0.32 um, 2 from 0.82 um, 3 from 1.32 um); the others get a row below.</li>
<li><b>tracks = one_per_net</b>: every net in its own track row below (source / drain) or above (gate) the diffusion; no metal 2 over the devices.</li>
<li><b>tracks = packed</b>: as one_per_net, but two nets whose strips stand apart share a row. It changes something only where the nets are not interleaved.</li>
<li><b>supply = ring</b> (default): source / drain strips and dummy gates on the ring's net run in metal 1 straight into the tap ring. The supply track and the dummy-gate track are gone.</li>
<li><b>supply = track</b>: the supply keeps a metal-2 track, tied to the ring at both ends (for a device with a large supply current).</li>
<li><b>ring_gap = tight</b> (default): 0.30 um between the array and its tap ring; <b>wide</b>: 0.45 um.</li></ul>
{tab}{''.join(parts)}</body></html>"""
    os.makedirs(os.path.dirname(a.out), exist_ok=True)
    open(a.out, "w").write(page)
    print(a.out, f"{os.path.getsize(a.out) / 1e6:.1f} MB")
    for r in rows:
        print(f"{r[1]:<9}{r[2].replace(chr(10), ' ')[:44]:<46}{r[3]:>6} x {r[4]:>6} = {r[5]:>6} um2 {r[6]:+4d} %  tracks {r[7]}  riser m1 {r[8]}")


if __name__ == "__main__":
    main()
