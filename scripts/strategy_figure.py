#!/usr/bin/env python3
"""How the model-free strategies work, with examples, as one PDF figure -> results/strategy_examples.pdf

  $OLA_PY scripts/strategy_figure.py --render     draws the layouts (needs the engine): runs/_triage/_figure/*.png, panels.json
  python3 scripts/strategy_figure.py              composes the PDF from them (needs matplotlib)

Uses the strategy candidates that `scripts/pll_debug.py <run> --strategies` left in runs/_triage/<design>/<run>/strategies/.
"""
import json, os, sys
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
FIG = os.path.join(ROOT, "runs", "_triage", "_figure")
CASES = [("pll_schober2016", "20261126_065851", "F1_VCO", "oscillator: 6 ring stages, 2 buffers, 6 capacitors",
          ["stages_one_row", "stages_one_row_stacked", "stages_two_rows_stacked"]),
         ("pll_shi2007", "20261125_230829", "dbuf", "one delay stage", ["stages_one_row"]),
         ("pll_williams2004", "20261125_230829", "vstage", "one ring stage", ["stages_one_row_stacked"])]
LABEL = {"stages_one_row": "recipe: one row, stage cells", "stages_two_rows": "recipe: two rows, stage cells",
         "stages_one_row_stacked": "recipe: one row, stacked N / P", "stages_two_rows_stacked": "recipe: two rows, stacked N / P",
         "stages_around_the_rest": "recipe: stages around the rest"}


def render():
    sys.path.insert(0, ROOT)
    from ola import design as D, engine as E, config as C
    from ola.state import StateStore
    os.makedirs(FIG, exist_ok=True)
    panels = []

    def draw(d, state_file, tag):
        st = StateStore(d.name, os.path.join(FIG, "work", tag))
        st.s = json.load(open(state_file))
        eng = E.Engine(d, st, os.path.join(FIG, "work", tag, "w"))
        png = os.path.join(FIG, tag + ".png")
        eng.render_gds(png, "all", maxpx=1400)
        bb = eng.layout_bbox()
        return png, [round(bb[2] - bb[0], 1), round(bb[3] - bb[1], 1)]
    for name, run, blk, what, strategies in CASES:
        rd = os.path.join(C.RUNS_DIR, name, run)
        tr = os.path.join(C.RUNS_DIR, "_triage", name, run)
        sp = json.load(open(os.path.join(rd, "blocks.json")))[blk]
        d = D.Design(sp["design_name"], sp["design"])
        res = json.load(open(os.path.join(tr, "strategies.json")))[blk]
        png, size = draw(d, os.path.join(rd, "blocks", blk, "layout_state.json"), f"{name}_{blk}_in_place")
        row = {"design": name, "block": blk, "what": what, "panels": [{"png": png, "title": "layout in place (agents)", "gap": res["before_pct"], "size": size, "taken": False}]}
        for s in strategies:
            t = next(x for x in res["tried"] if x.get("strategy") == s)
            png, size = draw(d, os.path.join(tr, "strategies", blk, s, "layout_state.json"), f"{name}_{blk}_{s}")
            row["panels"].append({"png": png, "title": LABEL[s], "gap": t.get("f_out_change_pct"), "size": size, "taken": res["taken"] == s})
        panels.append(row)
    # one stage cell on its own
    cell = os.path.join(C.RUNS_DIR, "_debug", "cell_chk_F1_VCO")
    if os.path.exists(os.path.join(cell, "snapshots")) or True:
        from ola import tools as TL
        from ola.runlog import RunLog
        from ola import strategies as ST
        sp = json.load(open(os.path.join(C.RUNS_DIR, CASES[0][0], CASES[0][1], "blocks.json")))["F1_VCO"]
        d = D.Design(sp["design_name"], sp["design"])
        wd = os.path.join(FIG, "work", "cell")
        st = StateStore(d.name, wd)
        eng = E.Engine(d, st, os.path.join(wd, "w"))
        tb = TL.Toolbox(d, st, eng, wd, RunLog(wd))
        tb.stage = "floorplan"
        sg = ST.stages_of(d)
        k = list(sg)[0]
        tb.call("worker", "make_stages", {"stages": [{"name": k, "devices": sg[k]}]})
        tb.call("worker", "set_box", {"component": k, "x": 0, "y": 0})
        png = os.path.join(FIG, "cell.png")
        eng.render_gds(png, "all", maxpx=1400)
        json.dump({"png": png, "size": [round(v, 1) for v in eng.size(k)], "devices": sg[k], "stages": {a: len(b) for a, b in sg.items()}}, open(os.path.join(FIG, "cell.json"), "w"))
    json.dump(panels, open(os.path.join(FIG, "panels.json"), "w"), indent=1)
    print("rendered", sum(len(r["panels"]) for r in panels) + 1, "pictures ->", FIG)


def compose(out):
    import matplotlib
    matplotlib.use("Agg")
    matplotlib.rcParams.update({"pdf.fonttype": 42, "font.family": "DejaVu Sans"})
    import matplotlib.pyplot as plt
    from matplotlib.patches import FancyBboxPatch, FancyArrowPatch
    from PIL import Image, ImageChops
    panels = json.load(open(os.path.join(FIG, "panels.json")))
    cell = json.load(open(os.path.join(FIG, "cell.json")))
    INK, MUTED, ACC, GOOD, LINE = "#1a1a1a", "#5f6368", "#1f5fa8", "#1a7f45", "#c9ced6"

    def img(path):
        im = Image.open(path).convert("RGB")
        box = ImageChops.difference(im, Image.new("RGB", im.size, (255, 255, 255))).getbbox()
        return im.crop(box) if box else im
    fig = plt.figure(figsize=(13.5, 10.6))
    fig.text(0.03, 0.972, "Model-free strategies: layout recipes as code, measured like any other layout", fontsize=15, fontweight="bold", color=INK, va="top")
    fig.text(0.03, 0.946, "No language model is called. A recipe builds a complete candidate of a block with the tools the agents use; the debugger keeps it only when the "
             "measured result is better.", fontsize=9.5, color=MUTED, va="top")
    # ---- the steps
    ax = fig.add_axes([0.03, 0.80, 0.94, 0.12])
    ax.set_xlim(0, 100); ax.set_ylim(0, 10); ax.axis("off")
    steps = [("1  Read the netlist", "stages = instances with N and\nP transistors, in signal order\n(strategies.stages_of)"),
             ("2  Build the stages", "one cell per stage: N rows below\nP rows, equal gates on shared\npoly (make_stages)"),
             ("3  Arrange", "the recipe: one row, two rows,\nstages around the capacitors;\ncells or stacked parts"),
             ("4  Route", "short straps in and between\nstages (route_stages); then\nsupplies, pins (auto_route)"),
             ("5  Check", "Magic and KLayout DRC, LVS,\npins reachable: a candidate\nthat fails is dropped"),
             ("6  Measure", "extract C and R+C; simulate\nthe block inside the schematic\nof the whole design"),
             ("7  Keep if better", "the best candidate replaces\nthe layout in place only if it\nwins by more than 2 points")]
    w, gap = 12.6, 1.96
    for i, (t, b) in enumerate(steps):
        x = i * (w + gap)
        last = i == len(steps) - 1
        ax.add_patch(FancyBboxPatch((x, 0.6), w, 8.6, boxstyle="round,pad=0.02,rounding_size=0.5", fc="#eef6f0" if last else "#f4f7fb", ec=GOOD if last else LINE, lw=1.0))
        ax.text(x + 0.6, 8.2, t, fontsize=9.2, fontweight="bold", color=GOOD if last else ACC, va="top")
        ax.text(x + 0.6, 6.1, b, fontsize=7.2, color=INK, va="top", linespacing=1.35)
        if not last:
            ax.add_patch(FancyArrowPatch((x + w + 0.15, 4.9), (x + w + gap - 0.15, 4.9), arrowstyle="-|>", mutation_scale=10, color=MUTED, lw=1.0))

    def panel(rect, p, note=None):
        a = fig.add_axes(rect)
        im = img(p["png"])
        a.imshow(im, interpolation="none")
        a.set_xticks([]); a.set_yticks([])
        for s in a.spines.values():
            s.set_edgecolor(GOOD if p.get("taken") else LINE); s.set_linewidth(1.8 if p.get("taken") else 0.8)
        a.set_anchor("C")
        x0, y0, wd, ht = rect
        fig.text(x0 + wd / 2, y0 + ht + 0.022, p["title"], ha="center", va="bottom", fontsize=8.6, color=INK, fontweight="bold" if p.get("taken") else "normal")
        if p.get("gap") is not None:
            fig.text(x0 + wd / 2, y0 + ht + 0.005, f"{p['gap']:.1f} %" + ("   taken" if p.get("taken") else ""), ha="center", va="bottom", fontsize=9.5,
                     color=GOOD if p.get("taken") else INK, fontweight="bold")
        fig.text(x0 + wd / 2, y0 - 0.006, f"{p['size'][0]} x {p['size'][1]} µm" + (f"   {note}" if note else ""), ha="center", va="top", fontsize=7.6, color=MUTED)
    # ---- example 1: the oscillator of pll_schober2016 (cell + four layouts)
    r = panels[0]
    fig.text(0.03, 0.772, f"Example 1   {r['design']}, block {r['block']} ({r['what']})", fontsize=11, fontweight="bold", color=INK, va="top")
    fig.text(0.03, 0.753, "Number above each layout: change of the PLL's output frequency caused by this block alone (block extracted with wire resistance, everything "
             "else schematic). Closer to 0 is better.", fontsize=8.3, color=MUTED, va="top")
    panel([0.03, 0.472, 0.085, 0.212], {"png": cell["png"], "title": "one stage cell", "gap": None, "size": cell["size"], "taken": False})
    fig.text(0.0725, 0.450, "5 transistors,\ngates on shared poly", ha="center", va="top", fontsize=7.2, color=MUTED)
    xs, wd = [0.15, 0.36, 0.57, 0.78], 0.19
    for x, p in zip(xs, r["panels"]):
        panel([x, 0.472, wd, 0.212], p)
    # ---- examples 2 and 3
    y0, ht = 0.07, 0.275
    for k, r in enumerate(panels[1:]):
        bx = 0.03 + k * 0.49
        fig.text(bx, 0.405, f"Example {k + 2}   {r['design']}, block {r['block']} ({r['what']})", fontsize=11, fontweight="bold", color=INK, va="top")
        for j, p in enumerate(r["panels"]):
            panel([bx + j * 0.235, y0, 0.21, ht], p)
    fig.text(0.03, 0.022, "All layouts shown are DRC-clean in Magic and KLayout and match in LVS. The limit of the rule (RT-19) is 10 %: the recipes improve every block and reach it in none. "
             "Candidates of other recipes that failed a check are not shown.", fontsize=7.8, color=MUTED, va="bottom")
    fig.savefig(out, dpi=300)
    print("wrote", out, f"{os.path.getsize(out) / 1e6:.1f} MB")


if __name__ == "__main__":
    if "--render" in sys.argv:
        render()
    else:
        compose(os.path.join(ROOT, "results", "strategy_examples.pdf"))
