#!/usr/bin/env python3
"""The six PLL layouts (3 designs x 2 models) in one PDF figure -> results/pll_layouts.pdf

  python3 scripts/pll_figure.py [out.pdf]

Reads the pictures in results/layouts/ (Qwen3.5-9B) and results/layouts/gpt-6.2-sol/, and the sizes in
results/pll.json and results/pll_gpt-6.2-sol.json (both written by scripts/pll_summary.py).
Needs matplotlib (the system python3 has it; the vLLM environment does not).
"""
import json, os, sys
import matplotlib
matplotlib.use("Agg")
matplotlib.rcParams.update({"pdf.fonttype": 42, "font.family": "DejaVu Sans"})
import matplotlib.pyplot as plt
from matplotlib.gridspec import GridSpec
from PIL import Image, ImageChops

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
R = os.path.join(ROOT, "results")
DESIGNS = ["pll_schober2016", "pll_shi2007", "pll_williams2004"]
MODELS = [("Qwen3.5-9B", os.path.join(R, "layouts"), os.path.join(R, "pll.json")),
          ("gpt-6.2-sol", os.path.join(R, "layouts", "gpt-6.2-sol"), os.path.join(R, "pll_gpt-6.2-sol.json"))]


def trimmed(path, pad=12):
    """The picture without its white border (a few pixels are kept)."""
    im = Image.open(path).convert("RGB")
    box = ImageChops.difference(im, Image.new("RGB", im.size, (255, 255, 255))).getbbox()
    if box:
        im = im.crop((max(box[0] - pad, 0), max(box[1] - pad, 0), min(box[2] + pad, im.width), min(box[3] + pad, im.height)))
    return im


def main(out):
    fig = plt.figure(figsize=(10.5, 7.2))
    gs = GridSpec(2, 3, figure=fig, left=0.04, right=0.995, top=0.955, bottom=0.04, wspace=0.05, hspace=0.12)
    FW, FH = fig.get_size_inches()
    for r, (model, pics, summary) in enumerate(MODELS):
        S = json.load(open(summary))
        for c, d in enumerate(DESIGNS):
            # a cell of fixed size, so titles, row labels and captions line up whatever the shape of the layout
            ax = fig.add_subplot(gs[r, c])
            p = ax.get_position()
            cw, ch = p.width * FW, p.height * FH             # cell in inches
            ax.set_xlim(0, cw); ax.set_ylim(0, ch); ax.axis("off")
            im = trimmed(os.path.join(pics, d + ".png"))
            k = min(cw / im.width, ch / im.height)
            w, h = im.width * k, im.height * k
            x0, y0 = (cw - w) / 2, (ch - h) / 2
            ax.imshow(im, extent=(x0, x0 + w, y0, y0 + h), interpolation="none", aspect="auto")   # pixels go into the PDF as they are
            ax.set_xlim(0, cw); ax.set_ylim(0, ch)
            sz = S[d]["signoff"]["size"]
            ax.text(0.5, -0.035, f"{sz['w_um']:.1f} × {sz['h_um']:.1f} µm,  {sz['area_um2']:,.0f} µm²",
                    transform=ax.transAxes, ha="center", va="top", fontsize=9)
            if r == 0:
                ax.text(0.5, 1.03, d, transform=ax.transAxes, ha="center", va="bottom", fontsize=11, fontweight="bold")
            if c == 0:
                ax.text(-0.07, 0.5, model, transform=ax.transAxes, rotation=90, ha="center", va="center",
                        fontsize=11, fontweight="bold")
    fig.savefig(out, dpi=300)
    print("wrote", out, f"{os.path.getsize(out) / 1e6:.1f} MB")


if __name__ == "__main__":
    main(sys.argv[1] if len(sys.argv) > 1 else os.path.join(R, "pll_layouts.pdf"))
