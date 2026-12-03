"""Floorplan diagram (PIL): one labelled rectangle per component, with axes in um, so the reviewer can see it."""
from PIL import Image, ImageDraw, ImageFont


def _font(size):
    try:
        return ImageFont.load_default(size=size)
    except TypeError:
        return ImageFont.load_default()


def render_floorplan(eng, path, px=1000):
    comps = {n: c for n, c in eng.s["components"].items() if c.get("box")}
    W, H, M = px, px, 70
    img = Image.new("RGB", (W, H), "white")
    d = ImageDraw.Draw(img)
    f, fs = _font(18), _font(13)
    if not comps:
        d.text((40, 40), "no component has a box yet", fill="black", font=f)
        img.save(path)
        return path
    boxes = {n: (c["box"]["x"], c["box"]["y"], c["box"]["x"] + c["box"]["w"], c["box"]["y"] + c["box"]["h"]) for n, c in comps.items()}
    x0 = min(min(b[0] for b in boxes.values()), 0.0)
    y0 = min(min(b[1] for b in boxes.values()), 0.0)
    x1 = max(b[2] for b in boxes.values())
    y1 = max(b[3] for b in boxes.values())
    span = max(x1 - x0, y1 - y0, 1.0) * 1.08
    sc = (W - 2 * M) / span
    X = lambda x: M + (x - x0) * sc
    Y = lambda y: H - M - (y - y0) * sc
    step = next((s for s in (0.5, 1, 2, 5, 10, 20, 50, 100, 200, 500, 1000, 2000, 5000) if span / s <= 14), 10000)      # layouts of several mm too
    v = 0.0
    while v <= span:
        gx, gy = X(x0 + v), Y(y0 + v)
        d.line([(gx, Y(y0)), (gx, Y(y0 + span))], fill=(232, 232, 232))
        d.line([(X(x0), gy), (X(x0 + span), gy)], fill=(232, 232, 232))
        d.text((gx - 8, H - M + 6), f"{x0 + v:g}", fill="black", font=fs)
        d.text((8, gy - 7), f"{y0 + v:g}", fill="black", font=fs)
        v += step
    d.text((W / 2 - 20, H - 26), "x (um)", fill="black", font=fs)
    d.text((8, 12), "y (um)", fill="black", font=fs)
    bx0, by0 = min(b[0] for b in boxes.values()), min(b[1] for b in boxes.values())
    d.rectangle([X(bx0), Y(y1), X(x1), Y(by0)], outline=(200, 0, 0), width=2)
    d.text((X(bx0) + 4, Y(y1) - 20), f"layout bounding box {x1 - bx0:.2f} x {y1 - by0:.2f} um", fill=(200, 0, 0), font=fs)
    matched = eng.design.matched_devices()
    for n, b in boxes.items():
        g = eng.gen(n)
        fill = {"pfet": (205, 225, 250), "nfet": (212, 240, 212), "res": (250, 232, 200), "cap": (232, 215, 245), "pnp": (250, 215, 215)}[g["kind"]]
        d.rectangle([X(b[0]), Y(b[3]), X(b[2]), Y(b[1])], fill=fill, outline=(30, 30, 30), width=2)
        w, h = eng.size(n)
        o = eng.origin(n)
        if (w, h) != (round(b[2] - b[0], 3), round(b[3] - b[1], 3)):          # content smaller than its box
            d.rectangle([X(o[0]), Y(o[1] + h), X(o[0] + w), Y(o[1])], outline=(120, 120, 120))
        tag = {"pfet": "PMOS", "nfet": "NMOS", "res": "resistors", "cap": "MIM capacitors", "pnp": "PNP"}[g["kind"]]
        lines = [f"{n} ({tag}{', matched' if any(x in matched for x in comps[n]['devices']) else ''})",
                 " ".join(comps[n]["devices"]), f"{b[2] - b[0]:.2f} x {b[3] - b[1]:.2f} um",
                 f"at ({b[0]:g}, {b[1]:g})", f"{len(comps[n]['rows'])} row(s), rings: " + (",".join(r["type"] for r in comps[n]["rings"]) or "none")]
        ty = Y(b[3]) + 5
        for i, t in enumerate(lines):
            if ty + 16 > Y(b[1]):
                break
            d.text((X(b[0]) + 6, ty), t, fill="black", font=f if i == 0 else fs)
            ty += 22 if i == 0 else 16
        cx = (b[0] + b[2]) / 2
        d.line([(X(cx), Y(b[3])), (X(cx), Y(b[1]))], fill=(150, 150, 220))
    img.save(path)
    return path
