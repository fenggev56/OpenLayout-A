#!/usr/bin/env python3
"""How one component of a finished run got its geometry: what the agents decided, and how the engine drew it, layer by layer.

  source env.sh; python3 scripts/explain_component.py <run folder> <component> [--out results/debug/how_placement_works.html]

The page shows the devices of the component in the netlist, the calls with which the agents defined it (which devices, which
finger order, which guard ring, where its box stands), then the engine's own steps as pictures built from the shapes it
generated: the diffusion row, the poly gates, the contacts and metal-1 risers, the metal-2 tracks, the guard ring and well.
Works for MOS components. Needs matplotlib and PIL."""
import argparse, base64, glob, html, io, json, os, sys
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
from matplotlib.patches import Rectangle
from ola import config as C, design as D, state as S, engine as EN
from ola.flow import arraygen as ag

E = html.escape
STYLE = {  # layer -> (face colour, edge colour, alpha, hatch, z)
    "nwell": ("#e9f5e1", "#3a8f3a", 0.55, "..", 0), "pdiff": ("#c98a4b", "#7a4a16", 0.9, None, 2), "ndiff": ("#7fbf6a", "#2f6b1f", 0.9, None, 2),
    "nsubdiff": ("#9fb7d9", "#3a567f", 0.85, "//", 1), "psubdiff": ("#d9c79f", "#7f6a3a", 0.85, "//", 1),
    "poly": ("#d62728", "#7f1010", 0.9, None, 4), "polycont": ("#111111", "#111111", 1.0, None, 7),
    "pdiffc": ("#111111", "#111111", 1.0, None, 7), "ndiffc": ("#111111", "#111111", 1.0, None, 7), "nsubdiffcont": ("#111111", "#111111", 1.0, None, 7),
    "psubdiffcont": ("#111111", "#111111", 1.0, None, 7),
    "locali": ("#b7a3e0", "#5b4a94", 0.75, None, 5), "viali": ("#333333", "#333333", 1.0, None, 8),
    "metal1": ("#5b8fd6", "#1f4f93", 0.6, None, 6), "via1": ("#ffffff", "#000000", 1.0, None, 10), "metal2": ("#e45bd0", "#8a1b78", 0.55, None, 9),
    "ring_locali": ("#b7a3e0", "#5b4a94", 0.6, None, 5), "ring_viali": ("#333333", "#333333", 1.0, None, 8), "ring_metal1": ("#5b8fd6", "#1f4f93", 0.5, None, 6),
}
STEPS = [
    ("1. The row: well and diffusion", ["nwell", "pdiff", "ndiff"],
     "One rectangle of diffusion for the whole row (W = finger width tall, one finger pitch per finger wide). A PMOS row sits in an n-well."),
    ("2. Poly gates", ["poly", "polycont"],
     "One vertical poly stripe per token of the row, L wide, crossing the diffusion and ending in a contact head above it. Each crossing is one transistor finger."),
    ("3. Source / drain contacts and risers", ["pdiffc", "ndiffc", "locali", "viali", "metal1"],
     "Every diffusion strip between two gates gets a contact, local interconnect and a metal-1 riser that runs to the track of its net."),
    ("4. Tracks", ["metal2", "via1"],
     "One horizontal metal-2 track per net: gate tracks above the row, source / drain tracks below. A via joins each riser to its track. These tracks are what routing connects to."),
    ("5. Guard ring", ["nsubdiff", "psubdiff", "nsubdiffcont", "psubdiffcont", "ring_locali", "ring_viali", "ring_metal1"],
     "A tap ring around the array with its own contacts and metal-1 frame, tied to the body net: n+ taps in the n-well for PMOS (to VDD), p+ taps to the substrate for NMOS (to VSS). The supply tracks reach across to it."),
]


def b64(fig, dpi=170):
    b = io.BytesIO()
    fig.savefig(b, format="png", dpi=dpi, bbox_inches="tight", facecolor="white")
    plt.close(fig)
    return base64.b64encode(b.getvalue()).decode()


def draw(ax, shapes, layers, size, dim=()):
    for layer, bx in shapes:
        if layer not in layers and layer not in dim:
            continue
        fc, ec, al, hatch, z = STYLE.get(layer, ("#cccccc", "#666666", 0.5, None, 3))
        faded = layer in dim and layer not in layers
        ax.add_patch(Rectangle((bx[0], bx[1]), bx[2] - bx[0], bx[3] - bx[1], facecolor=fc, edgecolor=ec, lw=0.5,
                               alpha=al * (0.28 if faded else 1.0), hatch=None if faded else hatch, zorder=z))
    ax.set_xlim(-0.2, size[0] + 0.2)
    ax.set_ylim(-0.2, size[1] + 0.2)
    ax.set_aspect("equal")
    ax.tick_params(labelsize=6)
    ax.set_xlabel("um", fontsize=6)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("run")
    ap.add_argument("component")
    ap.add_argument("--out", default=os.path.join(ROOT, "results", "debug", "how_placement_works.html"))
    a = ap.parse_args()
    run, cn = os.path.abspath(a.run), a.component
    rec = json.load(open(os.path.join(run, "run_record.json")))
    name = rec["design"]
    d = D.Design(name)
    tmp = os.path.join(C.RUNS_DIR, "_scripted", "explain_component")
    os.makedirs(tmp, exist_ok=True)
    st = S.StateStore(d.name, tmp)
    st.s = json.load(open(os.path.join(run, "signoff", "layout_state.json")))
    eng = EN.Engine(d, st, os.path.join(tmp, "work"))
    comp = st.s["components"][cn]
    g = eng.gen(cn)
    ab = g.get("array_bbox") or (0, 0, *g["size"])
    inside = lambda b: b[0] >= ab[0] - 0.01 and b[1] >= ab[1] - 0.01 and b[2] <= ab[2] + 0.01 and b[3] <= ab[3] + 0.01
    # the contacts and metal of the tap ring are on the same layers as the risers of the array: told apart by where they lie
    shapes = [((l if inside(tuple(b)) or l not in ("locali", "viali", "metal1") else "ring_" + l), tuple(b)) for l, b in g["shapes"]]
    size = g["size"]
    row = g["rows"][0]

    # ---- the five steps, cumulative
    fig, axs = plt.subplots(1, 5, figsize=(17, 17 * size[1] / (5 * size[0]) + 0.6))
    seen = []
    for ax, (title, layers, _) in zip(axs, STEPS):
        draw(ax, shapes, layers, size, dim=seen)
        if layers[0] == "metal2":                          # the tracks themselves are drawn from the component's track list
            for b_ in g["bars"]:
                ax.add_patch(Rectangle((b_["x0"], b_["y"] - ag.TW / 2), b_["x1"] - b_["x0"], ag.TW, facecolor="#e45bd0", edgecolor="#8a1b78", lw=0.6, alpha=0.6, zorder=9))
                ax.text(b_["x1"] + 0.05, b_["y"], b_["net"], fontsize=6.5, va="center", color="#8a1b78", weight="bold")
        if layers[0] == "poly":
            for f in g["fingers"]:
                ax.text(f["x"], f["y"] + row["w"] / 2 + 0.75, "DUM" if f["dummy"] else f["dev"].lstrip("X"), fontsize=6.5, ha="center", rotation=90, color="#7f1010", weight="bold")
        if layers[0] in ("pdiffc", "ndiffc"):
            xs = sorted({round((bx[0] + bx[2]) / 2, 3) for l, bx in shapes if l in ("pdiffc", "ndiffc")})
            for x, s_ in zip(xs, [s_ for s_ in g["strips"] if s_["row"] == 0]):
                ax.text(x, g["fingers"][0]["y"] - row["w"] / 2 - 0.22, s_["net"], fontsize=6, ha="center", va="top", rotation=90, color="#1f4f93", weight="bold")
        seen += layers
        ax.set_title(title, fontsize=9, weight="bold")
    steps_png = b64(fig)

    # ---- everything together, with labels
    fig, ax = plt.subplots(figsize=(5.2, 5.2 * size[1] / size[0]))
    draw(ax, shapes, [l for l in STYLE], size)
    for b_ in g["bars"]:
        ax.add_patch(Rectangle((b_["x0"], b_["y"] - ag.TW / 2), b_["x1"] - b_["x0"], ag.TW, facecolor="#e45bd0", edgecolor="#8a1b78", lw=0.6, alpha=0.6, zorder=9))
        ax.text(b_["x0"] - 0.05, b_["y"], f"{b_['net']} ({'gate' if b_['kind'] == 'g' else 'S/D'} track)", fontsize=6, va="center", ha="right", color="#8a1b78")
    ax.set_xlim(-1.9, size[0] + 0.2)
    final_png = b64(fig)

    # ---- what the agents did
    calls = []
    for l in open(os.path.join(run, "tool_calls.jsonl")):
        t = json.loads(l)
        if t.get("role") != "worker" or t["tool"] not in ("create_component", "create_components", "setup_components", "make_array", "add_guard_ring", "add_dummy", "add_tap",
                                                         "arrange", "arrange_options", "set_box", "place", "remove_guard_ring"):
            continue
        txt = json.dumps(t["args"])
        if cn in txt or (t["tool"] in ("arrange_options", "setup_components") and t["result"].get("ok")):
            calls.append(t)
    dev_lines = [l for l in d.d["netlist"].splitlines() if l.split() and l.split()[0] in comp["devices"]]
    strips = [s_ for s_ in g["strips"] if s_["row"] == 0]
    render = sorted(glob.glob(os.path.join(run, "images", f"{cn}_*_placement_{cn}.png")))
    rules = [r for r in ((rec.get("signoff") or {}).get("rules") or {}).get("placement", []) if isinstance(r, dict) and r.get("object") == cn]

    def pic(path):
        return "data:image/png;base64," + base64.b64encode(open(path, "rb").read()).decode()
    P = []
    P.append(f"""<h1>How the placement of <code>{E(cn)}</code> was made</h1>
<p class="dim">Design <code>{E(name)}</code>, run <code>{E(os.path.relpath(run, ROOT))}</code>, model {E(str(rec.get('model')))}.</p>
<h2>Who does what</h2>
<p>There are two parties. The <b>agent</b> (the language model) never draws a rectangle. It makes four decisions about a component and passes
them as tool calls. The <b>engine</b> (<code>ola/engine.py</code> with the generators in <code>ola/flow/arraygen.py</code>) is ordinary Python code,
no model: it turns those decisions into every polygon, always the same way, following the design rules of the SKY130 process.</p>
<table><tr><th>The agent decides</th><th>With this call</th><th>For this component</th></tr>
<tr><td>which devices form one component</td><td><code>create_components</code></td><td><code>{E(', '.join(comp['devices']))}</code></td></tr>
<tr><td>the order of the fingers, row by row (this is the matching pattern and where the dummies go)</td><td><code>make_array</code> / <code>setup_components</code></td>
    <td><code>{E(json.dumps(comp['rows']))}</code></td></tr>
<tr><td>the guard ring: type and net</td><td><code>add_guard_ring</code> / <code>setup_components</code></td><td><code>{E(json.dumps(comp['rings']))}</code></td></tr>
<tr><td>where the component stands</td><td><code>arrange</code> / <code>arrange_options</code> / <code>set_box</code></td>
    <td>box at x {comp['box']['x']}, y {comp['box']['y']}, size {comp['box']['w']} x {comp['box']['h']} um, orientation {E(comp.get('orient', 'R0'))}</td></tr></table>
<p>Everything else on the picture follows from these four lines and from the netlist.</p>""")
    P.append("<h2>1. The input: the devices in the netlist</h2><pre>" + E("\n".join(dev_lines)) + "</pre>"
             f"<p>Each device has <code>m</code> fingers of W x L. Here: {', '.join(E(n) + ' = ' + str(d.units[n]['count']) + ' finger(s) of ' + str(d.devices[n]['w']) + ' x ' + str(d.devices[n]['l']) + ' um' for n in comp['devices'])}. "
             f"They are {E(g['kind'])} devices with body net {E(str(g['body']))}, and the design notes say they must match.</p>")
    P.append("<h2>2. What the agents called</h2><p>These are the calls of this run that defined the component (floorplan stage) and checked it (placement stage). "
             "In the placement stage the worker only measured and checked: the shape had been fixed when the floorplan was approved.</p><table><tr><th>Stage</th><th>Call</th><th>Arguments</th><th>Result</th></tr>")
    for t in calls[:10]:
        P.append(f"<tr><td>{E(t['stage'])}</td><td><code>{E(t['tool'])}</code></td><td><code>{E(json.dumps(t['args'])[:520])}</code></td>"
                 f"<td><code>{E(json.dumps(t['result'])[:260])}</code></td></tr>")
    P.append("</table>")
    P.append(f"""<h2>3. From the row of tokens to nets on every strip</h2>
<p>The row is <code>{E(' '.join(row['tokens']))}</code>: one token per poly finger, left to right. <code>DUM</code> is a dummy finger: a gate that is tied off,
so that the outer real fingers see the same neighbourhood as the inner ones. Before drawing, the engine decides which way round every finger sits
(source left or right), so that neighbours share one diffusion strip (<code>arraygen.orient_row</code>): it minimises the number of diffusion breaks and,
with the balance switch, puts a supply strip next to a dummy where it can.</p>
<p>For this row the strips, left to right, carry: <b>{E(' | '.join(s_['net'] for s_ in strips))}</b>. Between them stand the gates
<b>{E(' | '.join(row['tokens']))}</b>. So {E(comp['devices'][0])} lies between the strips {E(strips[1]['net'])} and {E(strips[2]['net'])}, and
{E(comp['devices'][-1])} between {E(strips[2]['net'])} and {E(strips[3]['net'])}: the two devices share their source strip in the middle. Each dummy
shares one strip with its neighbour and has its other strip and its gate on {E(str(g['body']))}.</p>""")
    P.append("<h2>4. How the engine draws it, layer by layer</h2><p>The five panels are built from the shapes the engine generated for this very component "
             f"({len(shapes)} rectangles); each panel adds one group of layers to the faded ones before it.</p>"
             f'<img src="data:image/png;base64,{steps_png}" style="max-width:100%"><ol>'
             + "".join(f"<li><b>{E(t.split('. ', 1)[1])}.</b> {E(x)}</li>" for t, _, x in STEPS) + "</ol>")
    P.append(f"""<p>The numbers come from the process rules, not from the model: finger pitch {row['pitch']} um, poly extension past the diffusion
{ag.POLY_EXT} um, track width {ag.TW} um, track pitch {ag.TP} um, tap ring width 0.41 um. That is why a component is DRC-clean by construction, and why
its size ({size[0]} x {size[1]} um) is known as soon as the row is chosen: <code>shape_options</code> lists the sizes of the alternatives without drawing them.</p>""")
    P.append('<h2>5. The result</h2><div style="display:flex;gap:24px;flex-wrap:wrap;align-items:flex-start">'
             f'<figure><img src="data:image/png;base64,{final_png}" style="max-width:520px"><figcaption>all generated shapes, with the tracks named</figcaption></figure>'
             + (f'<figure><img src="{pic(render[0])}" style="max-width:420px"><figcaption>the picture the reviewer looked at in this run ({E(os.path.basename(render[0]))}), '
                'rendered from the real layout by KLayout</figcaption></figure>' if render else "") + "</div>")
    P.append("<h2>6. What is checked on it</h2><p>After the worker's episode the rule gate measures the component (it does not ask the model): "
             "the centroids of matched devices, the dummies, the ring, the load each matched net carries, and Magic DRC on the component alone.</p>"
             "<table><tr><th>Rule</th><th>Status</th><th>What it checks</th><th>Measured</th></tr>"
             + "".join(f"<tr><td>{E(str(r.get('id')))}</td><td><b>{E(str(r.get('status')))}</b></td><td>{E(str(r.get('rule')))}</td><td><code>{E(json.dumps(r.get('measured'))[:300])}</code></td></tr>" for r in rules)
             + "</table>")
    P.append(f"""<h2>7. What routing sees of it</h2>
<p>Routing does not look at the polygons. It sees the component as a box with <b>tracks</b>: {E(', '.join(b_['net'] + (' (gates)' if b_['kind'] == 'g' else '') for b_ in g['bars']))}.
A <code>route</code> call from the agent says "net XN, metal 3, from here to there"; the engine drops a via onto the track of that net where the wire crosses it,
checks spacing against everything already drawn, and refuses the wire with the reason if it would short or come too close.</p>
<h2>Where this is in the code</h2>
<ul><li><code>ola/flow/arraygen.py</code>: <code>orient_row</code> (which way round each finger sits), <code>MosArray.draw</code> (diffusion, poly, contacts, risers, tracks),
<code>ring</code> (the tap ring). Resistor, capacitor and PNP arrays have generators of their own in the same file.</li>
<li><code>ola/engine.py</code>: <code>Engine.gen</code> builds a component from its record (devices, rows, rings, orientation) and caches it; <code>build</code> writes the Magic cell;
<code>drc_magic</code>, <code>lvs</code>, <code>extract</code> run the tools on it.</li>
<li><code>ola/tools.py</code>: the tools the agent calls (<code>make_array</code>, <code>add_guard_ring</code>, <code>arrange_options</code>, <code>route</code> ...) change the record and ask the engine for the result.</li>
<li><code>ola/checks.py</code>, <code>principles/rules.json</code>: the rules of the gate.</li></ul>""")
    css = """body{font:15px/1.5 system-ui,sans-serif;max-width:1250px;margin:0 auto;padding:16px 16px 80px;color:#1c1d1f;background:#fbfbf9}
h1{font-size:25px}h2{font-size:19px;margin-top:34px;border-top:2px solid #d9dbdf;padding-top:10px}.dim{color:#666b73}
pre{background:#eef4fb;border:1px solid #9bbbe0;border-radius:6px;padding:8px 10px;overflow:auto;font:12.5px ui-monospace,Menlo,Consolas,monospace}
code{font:12.5px ui-monospace,Menlo,Consolas,monospace}table{border-collapse:collapse;font-size:13px;margin:8px 0 14px;display:block;overflow:auto}
th,td{border:1px solid #d9dbdf;padding:4px 8px;text-align:left;vertical-align:top}th{background:#fff}figure{margin:6px 0}figcaption{font-size:12px;color:#666b73}
img{border:1px solid #d9dbdf;border-radius:4px;background:#fff}"""
    os.makedirs(os.path.dirname(a.out), exist_ok=True)
    open(a.out, "w").write(f'<!doctype html><html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">'
                           f"<title>How a placement is made: {E(cn)}</title><style>{css}</style></head><body>{''.join(P)}</body></html>")
    print(f"{a.out} ({os.path.getsize(a.out) / 1e6:.1f} MB)")


if __name__ == "__main__":
    main()
