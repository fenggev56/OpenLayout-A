# Render layouts (Magic GDS) with the SKY130 layer colours, 60 px/um (max 1600 px) unless maxscale / maxpx say otherwise:
#   klayout -b -r scripts/render.py -rd designs=a,b -rd root=<dir> [-rd maxpx=1600]  -> <root>/<d>/<d>.png
import os
import pya

lyp = os.path.join(os.environ["KLAYOUT_PATH"], "tech", "sky130A.lyp")
root = globals().get("root") or "."
maxpx = float(globals().get("maxpx") or 1600)
MAXS = float(globals().get("maxscale") or 60)  # px per um at most (raise it together with maxpx for high-resolution pictures)
BOX = globals().get("box")
OUT = globals().get("out")                    # single-design output path override
for d in globals()["designs"].split(","):
    g = os.path.join(root, d, d + ".gds")
    v = pya.LayoutView()
    v.load_layout(g, True)
    v.load_layer_props(lyp)
    v.max_hier()
    v.set_config("background-color", "#ffffff")
    v.set_config("grid-visible", "false")
    v.set_config("text-visible", "true")
    b = v.cellview(0).layout().top_cell().dbbox().enlarged(0.3, 0.3)
    s = min(MAXS, maxpx / max(b.width(), b.height()))
    out = OUT or os.path.join(root, d, d + ".png")
    if BOX:                                   # optional zoom window "x1,y1,x2,y2" (um)
        zb = pya.DBox(*[float(x) for x in BOX.split(",")])
        s = min(MAXS, maxpx / max(zb.width(), zb.height()))
        v.save_image_with_options(out, int(zb.width() * s), int(zb.height() * s), 0, 0, 0, zb, False)
    else:
        v.save_image_with_options(out, int(b.width() * s), int(b.height() * s), 0, 0, 0, pya.DBox(), False)
    print("RENDER", d, f"{b.width() - 0.6:.2f} x {b.height() - 0.6:.2f} um")
