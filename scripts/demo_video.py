#!/usr/bin/env python3
"""A few-minute demo video of one hierarchical OpenLayout-A run: the stages in order, with the pictures, tool calls, rule
results and simulation numbers of the run itself. Nothing is staged: every picture is a file of the run (or a layout state
of it drawn again by scripts/demo_render_snapshots.py), every number is read from its records.

  $OLA_PY scripts/demo_video.py --run runs/pll_shi2007/20261201_140956 --detail CP_BI \
          --detail-pictures results/demo_video/src/CP_BI --out results/demo_video/pll_shi2007_demo.mp4

--run            the finished run (top level, sign-off, post-route simulation)
--detail         the block whose own run is shown step by step
--detail-pictures  pictures of that block run's snapshots (scripts/demo_render_snapshots.py)
--only           keep only these scenes, e.g. block_floorplan,block_placement,block_routing,synthesis,all_blocks,top_floorplan,top_routing,signoff
--lock           results/debug/pll_lock_range/<tag>  (optional: <tag>.json = control-voltage sweep, <tag>_closed_loop.json)
1920 x 1080, 24 frames per second, no sound; captions are on the picture.
"""
import argparse, glob, json, os, sys
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import cv2
import numpy as np
from PIL import Image, ImageDraw, ImageFont

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
ap = argparse.ArgumentParser()
ap.add_argument("--run", required=True)
ap.add_argument("--detail", default="")
ap.add_argument("--detail-pictures", default="")
ap.add_argument("--lock", default="")
ap.add_argument("--out", required=True)
ap.add_argument("--model", default="DeepSeek, thinking off")
ap.add_argument("--fps", type=int, default=24)
ap.add_argument("--webm", action="store_true", help="also write a VP8 .webm copy (plays in a browser)")
ap.add_argument("--only", default="", help="comma-separated scene names to keep (the names this script prints); default: all")
ap.add_argument("--stills", default="", help="folder: one PNG per scene is saved there (for checking)")
a = ap.parse_args()
RUN = os.path.abspath(a.run)
FPS = a.fps
W, H = 1920, 1080

# ------------------------------------------------------------------ look
BG, INK, MUTED, LINE, PANEL = "#F5F4EF", "#1B1C1E", "#6A6B70", "#D9D7CF", "#FFFFFF"
BLUE, GREEN, RED, AMBER, PURPLE = "#1F5FBF", "#1A7F37", "#C62828", "#A66300", "#6B3FA0"
FD = "/usr/share/fonts/dejavu-sans-fonts/"
FM = "/usr/share/fonts/dejavu-sans-mono-fonts/"
_fc = {}


def font(size, bold=False, mono=False):
    k = (size, bold, mono)
    if k not in _fc:
        p = (FM + ("DejaVuSansMono-Bold.ttf" if bold else "DejaVuSansMono.ttf")) if mono else (FD + ("DejaVuSans-Bold.ttf" if bold else "DejaVuSans.ttf"))
        _fc[k] = ImageFont.truetype(p, size)
    return _fc[k]


def wrap(text, f, width):
    out = []
    for para in str(text).split("\n"):
        line = ""
        for w_ in para.split(" "):
            t = (line + " " + w_).strip()
            if f.getlength(t) <= width or not line:
                line = t
            else:
                out.append(line)
                line = w_
        out.append(line)
    return out


def clip(text, f, width):
    text = str(text)
    if f.getlength(text) <= width:
        return text
    while text and f.getlength(text + "...") > width:
        text = text[:-1]
    return text + "..."


def trim(img, pad=14):
    """Without its white border (a floorplan diagram fills a fraction of its canvas)."""
    img = img.convert("RGB")
    a_ = np.asarray(img)
    m = (a_ < 245).any(axis=2)
    if not m.any():
        return img
    ys, xs = np.where(m.any(axis=1))[0], np.where(m.any(axis=0))[0]
    return img.crop((max(0, xs[0] - pad), max(0, ys[0] - pad), min(img.width, xs[-1] + pad), min(img.height, ys[-1] + pad)))


def fit(img, w, h, bg="white", crop=True):
    img = trim(img) if (crop and not img.info.get("drawn")) else img.convert("RGB")
    s = min(w / img.width, h / img.height)
    im = img.resize((max(1, int(img.width * s)), max(1, int(img.height * s))), Image.LANCZOS)
    out = Image.new("RGB", (w, h), bg)
    out.paste(im, ((w - im.width) // 2, (h - im.height) // 2))
    return out


STAGES = ["Input", "Architecture", "Blocks", "Top floorplan", "Top routing", "Sign-off", "Post-route simulation"]
PX, PY, PW, PH = 40, 140, 1250, 800          # picture panel
RX, RW = 1310, 570                            # text panel


def base(stage, design, sub=""):
    im = Image.new("RGB", (W, H), BG)
    d = ImageDraw.Draw(im)
    d.text((40, 20), "OpenLayout-A", font=font(30, True), fill=INK)
    d.text((290, 27), f"{design}  ·  SKY130A  ·  {a.model}", font=font(22), fill=MUTED)
    if sub:
        d.text((W - 40 - font(20).getlength(sub), 28), sub, font=font(20), fill=MUTED)
    x = 40
    for i, s in enumerate(STAGES):
        f = font(20, i == stage)
        w_ = int(f.getlength(s)) + 46
        on, done = i == stage, stage is not None and i < stage
        d.rounded_rectangle((x, 76, x + w_, 116), 20, fill=BLUE if on else PANEL, outline=BLUE if on else LINE, width=2)
        d.text((x + 34, 84), s, font=f, fill="white" if on else (INK if done else MUTED))
        d.ellipse((x + 12, 88, x + 28, 104), fill="white" if on else (GREEN if done else LINE))
        if i < len(STAGES) - 1:
            d.line((x + w_ + 4, 96, x + w_ + 14, 96), fill=LINE, width=2)
        x += w_ + 18
    d.rounded_rectangle((PX, PY, PX + PW, PY + PH), 10, fill=PANEL, outline=LINE, width=2)
    d.rounded_rectangle((RX, PY, RX + RW, PY + PH), 10, fill=PANEL, outline=LINE, width=2)
    return im


def caption(im, text):
    d = ImageDraw.Draw(im)
    f = font(29)
    lines = wrap(text, f, W - 100)[:3]
    y = 962 + (3 - len(lines)) * 18
    for ln in lines:
        d.text((50, y), ln, font=f, fill=INK)
        y += 38


def picture(im, pic, label=""):
    if pic is not None:
        im.paste(fit(pic, PW - 20, PH - 20), (PX + 10, PY + 10))
    if label:
        d = ImageDraw.Draw(im)
        f = font(20, True)
        w_ = int(f.getlength(label)) + 24
        d.rounded_rectangle((PX + 18, PY + 18, PX + 18 + w_, PY + 54), 8, fill="#FFFFFFEE", outline=LINE)
        d.text((PX + 30, PY + 24), label, font=f, fill=INK)


ROLE = {"worker": BLUE, "reviewer": PURPLE, "gate": GREEN, "gate!": RED, "engine": MUTED, "": INK, "h": INK, "ok": GREEN, "bad": RED, "warn": AMBER}


def panel(im, title, rows, n=None):
    """rows: (kind, text) with kind in ROLE; 'h' = a heading line, '' = plain text. n: only the first n rows (a log that grows)."""
    d = ImageDraw.Draw(im)
    d.text((RX + 22, PY + 18), title, font=font(24, True), fill=INK)
    d.line((RX + 22, PY + 56, RX + RW - 22, PY + 56), fill=LINE, width=2)
    rows = rows if n is None else rows[:n]
    # the newest rows must be visible: lay out from the top, drop the oldest when the panel is full
    laid = []
    for kind, text in rows:
        if kind == "h":
            laid.append((kind, [text], 34))
        elif kind in ("worker", "reviewer", "gate", "gate!", "engine"):
            lines = wrap(text, font(17, mono=True), RW - 44 - 96)[:3]
            laid.append((kind, lines, 23 * len(lines) + 9))
        else:
            lines = wrap(text, font(20), RW - 44)
            laid.append((kind, lines, 27 * len(lines) + 8))
    while sum(x[2] for x in laid) > PH - 84 and len(laid) > 1:
        laid.pop(0)
    y = PY + 70
    for kind, lines, hgt in laid:
        if kind == "h":
            d.text((RX + 22, y + 4), lines[0], font=font(20, True), fill=INK)
        elif kind in ("worker", "reviewer", "gate", "gate!", "engine"):
            tag = kind.rstrip("!")
            d.rounded_rectangle((RX + 22, y, RX + 22 + 86, y + 22), 6, fill=ROLE[kind])
            d.text((RX + 22 + (86 - font(15, True).getlength(tag)) / 2, y + 2), tag, font=font(15, True), fill="white")
            for i, ln in enumerate(lines):
                d.text((RX + 22 + 96, y + 1 + 23 * i), ln, font=font(17, mono=True), fill=INK)
        else:
            for i, ln in enumerate(lines):
                d.text((RX + 22, y + 27 * i), ln, font=font(20), fill=ROLE.get(kind, INK))
        y += hgt


# ------------------------------------------------------------------ the video file
class Video:
    def __init__(self, path):
        self.path = path
        self.w = cv2.VideoWriter(path, cv2.VideoWriter_fourcc(*"mp4v"), FPS, (W, H))
        assert self.w.isOpened(), "cannot open the video file for writing"
        self.w2 = cv2.VideoWriter(os.path.splitext(path)[0] + ".webm", cv2.VideoWriter_fourcc(*"VP80"), FPS, (W, H)) if a.webm else None
        self.last, self.n, self.marks = None, 0, []
        self.only, self.on = [x for x in a.only.split(",") if x], True

    def _put(self, arr):
        if not self.on:
            return
        self.w.write(arr)
        if self.w2 is not None:
            self.w2.write(arr)
        self.n += 1

    def show(self, im, seconds, fade=0.3):
        arr = cv2.cvtColor(np.asarray(im.convert("RGB")), cv2.COLOR_RGB2BGR)
        k = int(fade * FPS) if (self.last is not None and fade) else 0
        for i in range(k):
            self._put(cv2.addWeighted(self.last, 1 - (i + 1) / (k + 1), arr, (i + 1) / (k + 1), 0))
        for _ in range(max(1, int(seconds * FPS) - k)):
            self._put(arr)
        self.last = arr

    def mark(self, name):
        was = self.on
        self.on = not self.only or name in self.only
        if self.on and not was:
            self.last = None                    # no fade in from a scene that was left out
        if self.on:
            self.marks.append((name, round(self.n / FPS, 1)))

    def close(self):
        self.w.release()
        if self.w2 is not None:
            self.w2.release()


# ------------------------------------------------------------------ data of the run
rec = json.load(open(os.path.join(RUN, "run_record.json")))
DESIGN = rec["design"] if isinstance(rec["design"], str) else rec["design"].get("name")
ST = rec["stages"]
tcs = [json.loads(l) for l in open(os.path.join(RUN, "tool_calls.jsonl"))]
evs = [json.loads(l) for l in open(os.path.join(RUN, "events.jsonl"))]
blocks = ST["blocks"]["blocks"]
ddir = os.path.join(ROOT, "designs", DESIGN)


def block_dir(k):
    rd = ((blocks[k].get("attempts") or [{}])[-1].get("run_dir")) or ""
    return rd if os.path.isabs(rd) else os.path.join(RUN, rd)


def block_png(k):
    p = [x for x in glob.glob(os.path.join(block_dir(k), "signoff", "*.png")) if "floorplan" not in x]
    return p[0] if p else None


def mmss(s):
    s = int(round(s))
    return f"{s // 3600} h {s % 3600 // 60:02d} min" if s >= 3600 else f"{s // 60} min {s % 60:02d} s"


def short(v, n=70):
    s = json.dumps(v) if not isinstance(v, str) else v
    return s if len(s) <= n else s[:n - 3] + "..."


vid = Video(a.out)
stills = []


def still(name, im):
    if a.stills and vid.on:
        os.makedirs(a.stills, exist_ok=True)
        im.save(os.path.join(a.stills, f"{len(stills):02d}_{name}.png"))
    stills.append(name)


def scene(name, stage, cap, pics, title, rows, seconds, sub="", grow=True, hold=2.0):
    """pics: [(PIL image, label)] shown one after the other; rows: the text panel, growing with the pictures when grow."""
    vid.mark(name)
    n = max(len(pics), len(rows) if grow else 1, 1)
    per = max(0.25, (seconds - hold) / n)
    im = None
    for i in range(n):
        im = base(stage, DESIGN, sub)
        pic, lab = pics[min(len(pics) - 1, int(i * len(pics) / n))] if pics else (None, "")
        picture(im, pic, lab)
        panel(im, title, rows, None if not grow else max(1, round((i + 1) * len(rows) / n)))
        caption(im, cap)
        vid.show(im, per + (hold if i == n - 1 else 0), fade=0.3 if i == 0 else 0.12)
    still(name, im)


def draw_panel(fn):
    im = Image.new("RGB", (PW - 20, PH - 20), "white")
    fn(ImageDraw.Draw(im), im)
    im.info["drawn"] = True                     # composed for this panel: shown as it is, not trimmed
    return im


# ------------------------------------------------------------------ 0 title
so = rec.get("signoff") or {}
bb = (so.get("drc_magic") or {}).get("bbox_um") or [0, 0, 0, 0]
final_png = os.path.join(RUN, "signoff", DESIGN + ".png")
vid.mark("title")
im = Image.new("RGB", (W, H), BG)
d = ImageDraw.Draw(im)
d.text((90, 150), "OpenLayout-A", font=font(92, True), fill=INK)
d.text((94, 270), "A team of LLM agents draws an analog layout", font=font(40), fill=INK)
tb = json.load(open(os.path.join(ddir, "testbench.json"))) if os.path.exists(os.path.join(ddir, "testbench.json")) else {}
y = 400
for t in [f"Design: {DESIGN}" + (f", a {tb['out']['f_Hz'] / 1e6:g} MHz PLL" if tb.get("out") else ""), "Process: SKY130A (open source)",
          f"Model: {a.model}", "Tools: Magic, netgen, KLayout, ngspice", "", "Every picture and number in this video is from the run itself."]:
    d.text((96, y), t, font=font(30), fill=MUTED if t.startswith("Every") else INK)
    y += 50
if os.path.exists(final_png):
    t = fit(Image.open(final_png), 860, 640)
    im.paste(t, (980, 220))
    d.rounded_rectangle((978, 218, 1842, 862), 6, outline=LINE, width=2)
    d.text((980, 872), f"the finished layout, {bb[2]:.0f} x {bb[3]:.0f} um", font=font(22), fill=MUTED)
vid.show(im, 5.5)
still("title", im)

# ------------------------------------------------------------------ 1 input
hier = json.load(open(os.path.join(ddir, "hier.json"))) if os.path.exists(os.path.join(ddir, "hier.json")) else {}
top_d = json.load(open(os.path.join(ddir, "design.json")))
arch = os.path.join(ddir, "images", "top_block_diagram.png")
pins = top_d.get("pins") if isinstance(top_d.get("pins"), list) else list(top_d.get("pins", {}))
n_sheets = len(glob.glob(os.path.join(ddir, "images", "block_*.png")))
rows = [("h", "What the agents get"), ("", "The SPICE netlist of the whole PLL"), ("", f"{len(pins)} pins: {', '.join(pins)}"),
        ("", f"A block diagram and {n_sheets} cell sheets (pictures)"), ("", "The designer's notes: matched pairs, sensitive and noisy nets"),
        ("", "The rules of every stage, with their limits"), ("h", "What they do not get"), ("", "No reference layout, no layout of any kind"),
        ("", "No simulation result of a finished layout")]
scene("input", 0, "Input: the netlist, a block diagram and the designer's notes. The agents never see a reference layout.",
      [(Image.open(arch), "block diagram given to the agents")] if os.path.exists(arch) else [], "Input", rows, 12, grow=False, hold=0)

# ------------------------------------------------------------------ 2 the flow
def flow(d, im):
    f, fb = font(22), font(24, True)
    d.text((40, 30), "The flow of a large design", font=font(30, True), fill=INK)
    names = [("Architecture", "cut the netlist\ninto blocks"), ("Blocks", "one agent team\nper block"), ("Top floorplan", "arrange the\nfinished blocks"),
             ("Top routing", "connect them,\nDRC and LVS"), ("Sign-off", "DRC, LVS,\nextraction"), ("Post-route sim", "schematic vs\nextracted")]
    x, y, bw, bh = 40, 100, 166, 130
    for i, (n_, t_) in enumerate(names):
        d.rounded_rectangle((x, y, x + bw, y + bh), 12, fill="#EEF3FB", outline=BLUE, width=3)
        d.text((x + (bw - font(20, True).getlength(n_)) / 2, y + 14), n_, font=font(20, True), fill=INK)
        for j, ln in enumerate(t_.split("\n")):
            d.text((x + (bw - font(17).getlength(ln)) / 2, y + 56 + 24 * j), ln, font=font(17), fill=MUTED)
        if i < len(names) - 1:
            d.line((x + bw + 2, y + bh / 2, x + bw + 22, y + bh / 2), fill=INK, width=3)
            d.polygon([(x + bw + 21, y + bh / 2 - 7), (x + bw + 21, y + bh / 2 + 7), (x + bw + 30, y + bh / 2)], fill=INK)
        x += bw + 31
    d.text((40, 300), "Every stage is the same loop", font=font(30, True), fill=INK)
    bx = [(70, "Worker", "an LLM with layout tools:\nplace, route, measure", BLUE), (460, "Rule gate", "rules measured on the\nlayout, no model", GREEN),
          (850, "Reviewer", "a second LLM reads the\nlayout and the numbers", PURPLE)]
    for x, n_, t_, c in bx:
        d.rounded_rectangle((x, 380, x + 310, 540), 14, fill="white", outline=c, width=4)
        d.text((x + 24, 396), n_, font=font(28, True), fill=c)
        for j, ln in enumerate(t_.split("\n")):
            d.text((x + 24, 446 + 30 * j), ln, font=f, fill=INK)
    for x in (380, 770):
        d.line((x, 460, x + 70, 460), fill=INK, width=4)
        d.polygon([(x + 70, 450), (x + 70, 470), (x + 82, 460)], fill=INK)
    d.line((1005, 540, 1005, 610), fill=INK, width=4)
    d.line((225, 610, 1005, 610), fill=INK, width=4)
    d.line((225, 610, 225, 548), fill=INK, width=4)
    d.polygon([(215, 552), (235, 552), (225, 540)], fill=INK)
    d.text((440, 620), "fail: the issues go back to the worker", font=f, fill=RED)
    d.text((40, 690), "pass: next stage.   At most 3 rounds; the best round is kept and what is left is logged.", font=fb, fill=INK)


rows = [("h", "Why a loop"), ("", "A small model makes mistakes. The gate measures every rule on the real layout, so a mistake is caught by a tool, not by an opinion."),
        ("h", "Why blocks"), ("", "A design of hundreds of transistors does not fit one context. Each block is a small layout task with its own team."),
        ("h", "Tools behind the agents"), ("", "Magic and KLayout (DRC), netgen (LVS), Magic extraction (C and R+C), ngspice")]
scene("flow", None, "The flow: the netlist is cut into blocks, agent teams draw the blocks in parallel, then the top level is arranged, routed and checked.",
      [(draw_panel(flow), "")], "How it works", rows, 13, grow=False, hold=0)

# ------------------------------------------------------------------ 3 architecture
def how(k):
    b = str(blocks[k].get("built_by") or "")
    return "synthesis, place + route" if b.startswith("synthesis") else ("agents" if b.startswith("agents") else b[:28])


def partition(d, im):
    d.text((40, 30), f"The partition: {ST['blocks']['n_layouts']} block layouts for {ST['blocks']['n_instances']} instances", font=font(30, True), fill=INK)
    cols = [(40, "block"), (290, "devices"), (420, "used"), (530, "instances"), (900, "drawn by")]
    y = 100
    for x, t in cols:
        d.text((x, y), t, font=font(21, True), fill=MUTED)
    y += 38
    d.line((40, y - 6, PW - 60, y - 6), fill=LINE, width=2)
    for k in sorted(blocks, key=lambda k: -blocks[k].get("devices", 0)):
        v = blocks[k]
        syn = how(k).startswith("synth")
        if syn:
            d.rounded_rectangle((30, y - 4, PW - 50, y + 36), 6, fill="#FFF4DC")
        d.text((40, y), k, font=font(23, True), fill=INK)
        d.text((290, y), str(v.get("devices")), font=font(23), fill=INK)
        d.text((420, y), f"x {len(v.get('instances', []))}", font=font(23), fill=INK)
        d.text((530, y), clip(", ".join(v.get("instances", [])), font(19), 350), font=font(19), fill=MUTED)
        d.text((900, y), how(k), font=font(21), fill=AMBER if syn else INK)
        y += 46
    d.text((40, y + 20), "A block used several times is drawn once and placed several times.", font=font(22), fill=MUTED)


arch_calls = [t for t in tcs if t["stage"] == "architecture"]
rows, seen = [], set()
for t in arch_calls:
    key_ = (t["role"], t["tool"])
    if t["tool"] in ("get_hierarchy", "digital_candidates", "view_schematic", "get_designer_notes") and key_ not in seen:
        rows.append((t["role"], f"{t['tool']}({short(t['args'], 40) if t['args'] else ''})"))
        seen.add(key_)
    elif t["tool"] == "synthesize_block" and key_ not in seen and t["result"].get("ok"):
        r = t["result"]
        rows.append((t["role"], f"synthesize_block({t['args'].get('instance')}, template={t['args'].get('template')}, {short(t['args'].get('params'), 40)})"))
        rows.append(("engine", f"{r.get('cells')} standard cells, {r['size_um'][0]} x {r['size_um'][1]} um, DRC {r.get('drc')}, LVS {'match' if r.get('lvs_match') else 'no match'}, {r.get('seconds')} s"))
        seen.add(key_)
    elif t["tool"] == "submit_partition" and t["result"].get("accepted"):
        rows.append((t["role"], "submit_partition: " + short(t["args"].get("summary", ""), 150)))
    elif t["tool"] == "check_rules" and key_ not in seen:
        sm = t["result"].get("summary") or {}
        rows.append(("gate" if sm.get("gate") == "PASS" else "gate!", f"rules HA-xx: {len(sm.get('passed', []))} pass, {len(sm.get('hard_failures', []))} hard fail -> {sm.get('gate')}"))
        seen.add(key_)
for e in evs:
    if e.get("event") == "round" and e.get("stage") == "architecture":
        rows.append(("reviewer", f"round {e['round']}: gate {e['gate']}, reviewer {e['verdict']}"))
ar = ST["architecture"]
cap = ("Architecture: an agent pair cuts the netlist into blocks. The divider is plain logic, so the agent sends it to synthesis instead of drawing it by hand."
       if ST["blocks"].get("by_synthesis") else "Architecture: an agent pair cuts the netlist into blocks small enough for one team each.")
if not ar.get("passed"):
    cap += f" The rule gate passed; the reviewer did not approve in {ar.get('n_rounds')} rounds, so the best round was kept."
scene("architecture", 1, cap, [(draw_panel(partition), "")], "Architecture: what the agents did", rows, 16)

# ------------------------------------------------------------------ 4 blocks in parallel (the run that drew them)
src_runs = {}
for k in blocks:
    p = block_dir(k)
    if "/blocks/" in p:
        src_runs.setdefault(os.path.dirname(os.path.dirname(os.path.dirname(p)) if os.path.basename(os.path.dirname(p)) != "blocks" else os.path.dirname(p)), []).append(k)
first = max(src_runs, key=lambda r: len(src_runs[r])) if src_runs else RUN
frec = json.load(open(os.path.join(first, "run_record.json")))
fblocks = frec["stages"]["blocks"]["blocks"]
fev = [json.loads(l) for l in open(os.path.join(first, "events.jsonl"))]
t0b = next(e["t"] for e in fev if e.get("event") == "stage" and e.get("stage") == "blocks")
done = {e["block"]: e["t"] for e in fev if e.get("event") == "block_done"}
t_end = max(done.values())


def gantt(d, im):
    d.text((40, 30), "The block teams at work, side by side", font=font(30, True), fill=INK)
    d.text((40, 76), f"run {os.path.basename(first)}: {len(fblocks)} blocks, wall clock {mmss(frec['stages']['blocks']['wall_clock_s'])}, "
           f"sum of the block runs {mmss(frec['stages']['blocks']['sum_of_block_seconds'])}", font=font(21), fill=MUTED)
    x0, x1, y = 250, PW - 80, 140
    sc = (x1 - x0) / (t_end - t0b)
    for m in range(0, int((t_end - t0b) / 60) + 1, 5):
        x = x0 + m * 60 * sc
        d.line((x, y - 8, x, y + 52 * len(fblocks)), fill=LINE, width=1)
        d.text((x - 14, y + 52 * len(fblocks) + 6), f"{m} min", font=font(17), fill=MUTED)
    for k in sorted(fblocks, key=lambda k: done.get(k, 0) - fblocks[k].get("seconds", 0)):
        v = fblocks[k]
        e_ = done.get(k, t_end) - t0b
        s_ = max(0.0, e_ - v.get("seconds", 0))
        d.text((40, y + 8), k, font=font(22, True), fill=INK)
        d.rounded_rectangle((x0 + s_ * sc, y + 4, x0 + e_ * sc, y + 40), 8, fill=BLUE if k != a.detail else AMBER)
        at = (v.get("attempts") or [{}])[-1]
        rr = at.get("review_rounds") or {}
        lab = f"{v.get('devices')} dev, {mmss(v.get('seconds', 0))}"
        tx = x0 + s_ * sc + 10
        if font(17).getlength(lab) + 20 < (e_ - s_) * sc:
            d.text((tx, y + 11), lab, font=font(17), fill="white")
        else:
            d.text((x0 + e_ * sc + 8, y + 11), lab, font=font(17), fill=INK)
        y += 52


tok = sum(((v.get("attempts") or [{}])[-1].get("tokens") or 0) for v in fblocks.values())
rows = [("h", "One team per block"), ("", "Each block runs the whole cell flow by itself: analysis, floorplan, placement, routing, sign-off."),
        ("", f"{rec['config'].get('block_parallel', 6) if isinstance(rec.get('config'), dict) else 6} blocks at a time; inside a block, components are placed by several agent pairs at once."),
        ("h", "This run"), ("", f"{len(fblocks)} blocks finished in {mmss(frec['stages']['blocks']['wall_clock_s'])}"),
        ("", f"Every block clean at its own sign-off: {sum(1 for v in fblocks.values() if (v.get('attempts') or [{}])[-1].get('clean'))} of {len(fblocks)}"),
        ("", f"Tokens of the block teams: {tok / 1e6:.0f} M"), ("", "A block that is already drawn is reused by later runs of the same design.")]
gone = sorted(set(fblocks) - set(blocks))
if gone and first != RUN:
    rows.append(("", f"This chart is the run that drew the blocks. The run shown in the rest of the video reuses them; {', '.join(gone)} was replaced there by the synthesized block."))
scene("blocks_parallel", 2, "Blocks: every block gets its own agent team, and the teams work at the same time.", [(draw_panel(gantt), "")],
      "Blocks in parallel", rows, 11, grow=False, hold=0)

# ------------------------------------------------------------------ 5 one block step by step
if a.detail and a.detail_pictures and os.path.isdir(a.detail_pictures):
    bdir = block_dir(a.detail)
    brec = json.load(open(os.path.join(bdir, "run_record.json")))
    btc = [json.loads(l) for l in open(os.path.join(bdir, "tool_calls.jsonl"))]
    bev = [json.loads(l) for l in open(os.path.join(bdir, "events.jsonl"))]
    pics = sorted(glob.glob(os.path.join(a.detail_pictures, "*.png")))
    ncomp = len(json.load(open(os.path.join(bdir, "signoff", "layout_state.json")))["components"])
    sub = f"block {a.detail}: {blocks[a.detail].get('devices')} devices"

    def lab(p):
        n_ = os.path.basename(p)[4:-4]
        parts = n_.split("_")
        if n_.endswith("_fp"):
            return "floorplan: " + ("approved" if "done" in n_ else f"round {parts[2][1:]}")
        if parts[0] == "floorplan":
            return "floorplan approved: the components as real layout"
        if parts[0] == "placement":
            return f"placement: component {'_'.join(parts[1:-1])} done"
        if parts[0] == "routing":
            return "routing: " + ("done" if "done" in n_ else f"round {parts[2][1:]}")
        return "sign-off"

    def log(stage, tools, most):
        out, last = [], None
        for t in btc:
            if t["stage"] != stage or t["tool"] not in tools or not (t["result"] or {}).get("ok", True):
                continue
            s_ = f"{t['tool']}({short(t['args'], 62) if t['args'] else ''})"
            if s_ != last:
                out.append((t["role"], s_))
                last = s_
        step = max(1, len(out) // most)
        return out[::step][:most]

    def rounds(stage):
        out = []
        for e in bev:
            if e.get("event") == "round" and e.get("stage") == stage and not e.get("scope"):
                out.append(("gate" if e["gate"] == "PASS" else "gate!", f"round {e['round']}: gate {e['gate']}, reviewer {e['verdict']}"))
        return out

    fp = [(Image.open(p), lab(p)) for p in pics if p.endswith("_fp.png")]
    pl = [(Image.open(p), lab(p)) for p in pics if "_placement_" in p or "floorplan_done.png" in p]
    rt = [(Image.open(p), lab(p)) for p in pics if "_routing_" in p or "_signoff" in p]
    rows = [("h", "Floorplan")] + log("floorplan", ("create_components", "create_component", "setup_components", "make_array", "arrange", "set_box", "shape_options", "check_rules", "finish_stage"), 9) + rounds("floorplan")
    scene("block_floorplan", 2, f"Inside one block, the charge pump with its bias ({blocks[a.detail].get('devices')} devices). Floorplan: the worker groups the devices "
          "into components (mirrors, pairs, capacitor arrays), gives each a shape and arranges them.", fp, f"{a.detail}: floorplan", rows, 10, sub)
    n_pl = sum(1 for e in bev if e.get("event") == "round" and e.get("stage") == "placement")
    rows = [("h", f"Placement: {ncomp} components")] + log("placement", ("make_array", "add_dummy", "add_tap", "add_guard_ring", "set_style", "check_rules", "finish_stage", "render"), 12)
    rows += [("", f"{n_pl} worker / reviewer rounds over {ncomp} components, several at a time")]
    scene("block_placement", 2, "Placement: every component is built as real layout by its own worker and reviewer pair: matching pattern, dummies, tap ring. "
          "Several components are worked on at the same time.", pl, f"{a.detail}: placement", rows, 11, sub)
    sob = brec.get("signoff") or {}
    rows = [("h", "Routing")] + log("routing", ("auto_route", "route", "route_net", "delete_route", "match_length", "trim_wires", "check_rules", "run_drc", "run_lvs", "finish_stage"), 9) + rounds("routing")
    rows += [("h", "Sign-off of the block"), ("ok" if (sob.get("drc_magic") or {}).get("count") == 0 else "bad", f"Magic DRC {(sob.get('drc_magic') or {}).get('count')}, KLayout DRC {(sob.get('drc_klayout') or {}).get('count')}"),
             ("ok" if (sob.get("lvs") or {}).get("match") else "bad", f"LVS: {(sob.get('lvs') or {}).get('result')}"),
             ("", f"{mmss(brec.get('wall_clock_s', 0))}, {(brec.get('stats') or {}).get('tokens_total', 0) / 1e6:.1f} M tokens")]
    rst = brec["stages"].get("routing") or {}
    cap_r = ("Routing: the nets are wired on metal 2 to 4 and every pin is brought out on a column, so the top level can reach it. "
             + (f"The routing review did not pass in {rst.get('n_rounds')} rounds, so the best round was kept; the block is DRC and LVS clean."
                if not rst.get("passed") else "The block is then checked by itself: DRC and LVS."))
    scene("block_routing", 2, cap_r, rt, f"{a.detail}: routing and sign-off", rows, 12, sub)

# ------------------------------------------------------------------ 6 the synthesized block
syn = ST["blocks"].get("by_synthesis") or []
if syn:
    k = syn[0]
    call = next((t for t in tcs if t["tool"] == "synthesize_block" and t["result"].get("ok")), None)
    mp = glob.glob(os.path.join(ROOT, "results", "add_digital_flow", f"macro_{DESIGN}_*_{k}.png")) or glob.glob(os.path.join(RUN, "apr", k, "**", "*.png"), recursive=True)
    r = call["result"] if call else {}
    tr = r.get("transistors") or {}
    rows = [("h", "A digital block is not drawn by hand"), ("", f"The agent picks a template ({r.get('template')}) and its parameters {short(call['args'].get('params'), 60) if call else ''}."),
            ("", "Yosys synthesizes it to SKY130 standard cells; OpenROAD places and routes it."),
            ("h", "Result"), ("", f"{r.get('cells')} standard cells, {r.get('size_um', ['?', '?'])[0]} x {r.get('size_um', ['?', '?'])[1]} um"),
            ("ok", f"DRC {r.get('drc')}, LVS {'match' if r.get('lvs_match') else 'no match'}"), ("", f"{tr.get('before_hand_drawn')} hand-sized transistors before, {tr.get('now_in_standard_cells')} in standard cells now"),
            ("", f"Built in {r.get('seconds')} s"), ("warn", "Not shown by this run: that the new divider behaves like the old one. LVS only checks the layout against the new netlist.")]
    scene("synthesis", 2, f"The divider ({k}) is logic. The agent chooses a template and the engine synthesizes it into standard cells and places and routes it: a finished block in seconds.",
          [(Image.open(mp[0]), f"block {k}: synthesized, placed and routed")] if mp else [], f"Block {k}: synthesis", rows, 10, grow=False, hold=0)

# ------------------------------------------------------------------ 7 all blocks
def montage(d, im):
    ks = sorted(blocks, key=lambda k: -blocks[k].get("devices", 0))
    cols = 5
    cw, ch = (PW - 20 - 40) // cols, (PH - 20 - 90) // 2
    d.text((30, 20), "The finished block layouts (each drawn to fill its tile, not to scale)", font=font(26, True), fill=INK)
    for i, k in enumerate(ks[:10]):
        x, y = 20 + (i % cols) * cw, 74 + (i // cols) * ch
        p = block_png(k) or (glob.glob(os.path.join(ROOT, "results", "add_digital_flow", f"macro_{DESIGN}_*_{k}.png")) or [None])[0]
        if p:
            im.paste(fit(Image.open(p), cw - 16, ch - 50), (x + 8, y + 4))
        d.rectangle((x + 6, y + 2, x + cw - 6, y + ch - 44), outline=LINE, width=2)
        d.text((x + 10, y + ch - 40), f"{k}  ({blocks[k].get('devices')} dev" + (f", x{len(blocks[k]['instances'])}" if len(blocks[k].get("instances", [])) > 1 else "") + ")", font=font(18, True), fill=INK)


n_ag = len(ST["blocks"].get("by_agents") or [])
rows = [("h", "Ready for the top level"), ("", f"{n_ag} blocks drawn by agent teams" + (f", {len(syn)} synthesized" if syn else "")),
        ("", "Each one DRC and LVS clean by itself"), ("", "Each one has its pins on columns the top-level router can reach"),
        ("h", "Checked alone, too"), ("", "A block is extracted and simulated inside the schematic of the whole design, so a block that slows the circuit down is found before the top level is built.")]
scene("all_blocks", 2, "All block layouts are finished. Each is clean by itself and has its pins where the top level can reach them.",
      [(draw_panel(montage), "")], "Blocks: result", rows, 9, grow=False, hold=0)

# ------------------------------------------------------------------ 8 top floorplan (the first top_floorplan stage of the run)
stage_t = [(e["t"], e["stage"]) for e in evs if e.get("event") == "stage"]


def window(stage, which=0):
    st_ = [i for i, (t, s) in enumerate(stage_t) if s == stage]
    i = st_[which]
    return stage_t[i][0], (stage_t[i + 1][0] if i + 1 < len(stage_t) else 1e18)


def renders(stage, lo, hi):
    out = []
    for t in tcs:
        if t["stage"] == stage and t["tool"] == "render" and lo <= t["t"] < hi and (t["result"] or {}).get("image") and os.path.exists(t["result"]["image"]):
            out.append(t["result"]["image"])
    return out


lo, hi = window("top_floorplan")
imgs_dir = sorted(glob.glob(os.path.join(RUN, "images", "*_top_floorplan.png")))
n_first = sum(1 for t in tcs if t["stage"] == "top_floorplan" and lo <= t["t"] < hi and t["tool"] in ("arrange_blocks", "pack_blocks", "render", "reshape_block"))
fpp = imgs_dir[:max(1, min(len(imgs_dir), 13))]
tf = ST["top_floorplan"]
rows = [("h", "The worker tries arrangements")]
for t in tcs:
    if t["stage"] == "top_floorplan" and lo <= t["t"] < hi:
        if t["tool"] == "pack_blocks" and t["result"].get("ok"):
            p0 = (t["result"].get("proposals_tried") or [{}])[0]
            rows.append((t["role"], f"pack_blocks -> {len(t['result'].get('proposals_tried') or [])} proposals, best {p0.get('area_um2', 0):.0f} um2, utilization {p0.get('utilization')}"))
        elif t["tool"] == "arrange_blocks" and t["result"].get("ok"):
            rr = t["args"].get("rows") or []
            pl_ = t["result"].get("placement") or {}
            bw_, bh_ = max((v["x"] + v["w"] for v in pl_.values()), default=0), max((v["y"] + v["h"] for v in pl_.values()), default=0)
            rows.append((t["role"], f"arrange_blocks: {len(rr)} rows, " + " / ".join(str(len(' '.join(r_).replace('/', ' ').split())) for r_ in rr) + f" blocks -> {bw_:.0f} x {bh_:.0f} um"))
        elif t["tool"] == "check_rules":
            sm = t["result"].get("summary") or {}
            rows.append(("gate" if sm.get("gate") == "PASS" else "gate!", f"rules TF-xx: {len(sm.get('passed', []))} pass, {len(sm.get('hard_failures', []))} hard fail, {len(sm.get('soft_warnings', []))} warnings -> {sm.get('gate')}"))
        elif t["tool"] == "finish_stage":
            rows.append((t["role"], "finish_stage()"))
rows = rows[:1] + rows[1:][:11]
for e in evs:
    if e.get("event") == "round" and e.get("stage") == "top_floorplan" and lo <= e["t"] < hi:
        rows.append(("reviewer", f"round {e['round']}: gate {e['gate']}, reviewer {e['verdict']}"))
met = None
for t in tcs:
    if t["stage"] == "top_floorplan" and lo <= t["t"] < hi and t["tool"] == "get_metrics" and (t["result"] or {}).get("metrics"):
        met = t["result"]["metrics"]
if isinstance(met, dict) and met.get("bbox_um"):
    rows.append(("", f"Outline {met['bbox_um'][0]:.0f} x {met['bbox_um'][1]:.0f} um, {met.get('utilization', 0) * 100:.0f} % of it is blocks"))
fin_fp = os.path.join(RUN, "signoff", DESIGN + "_floorplan.png")
pics = [(Image.open(p), f"arrangement {i + 1}") for i, p in enumerate(fpp)] + ([(Image.open(fin_fp), "the floorplan that went to routing")] if os.path.exists(fin_fp) else [])
scene("top_floorplan", 3, "Top floorplan: an agent pair arranges the finished blocks in rows with routing channels between them: blocks that share nets side by side, "
      "noisy blocks away from sensitive ones.", pics, "Top floorplan: what the agents did", rows, 16)

# ------------------------------------------------------------------ 9 top routing
lo, hi = window("top_routing")
rimgs = sorted(glob.glob(os.path.join(RUN, "images", "*_top_routing.png")))
rimgs = [p for p in rimgs if int(os.path.basename(p)[:3]) < int(os.path.basename(imgs_dir[13])[:3])] if len(imgs_dir) > 13 else rimgs
trr = ST["top_routing"]
rows = [("h", "The worker routes the nets between blocks")]
nrt = 0
for t in tcs:
    if t["stage"] == "top_routing" and lo <= t["t"] < hi:
        if t["tool"] == "route_top" and t["result"].get("ok"):
            rt_ = t["result"].get("routed") or []
            if nrt == 0:
                for x in rt_[:4]:
                    rows.append(("engine", f"{x['net']}: {x['how']}, {x['length_um']} um"))
                rows.append((t["role"], f"route_top() -> {len(rt_)} nets, {t['result'].get('top_wire_um')} um of wire, open: {len(t['result'].get('still_open_nets') or [])}"))
            elif nrt < 4:
                rows.append((t["role"], f"route_top({short(t['args'], 40) if t['args'] else ''}) -> {len(rt_)} net(s)"))
            nrt += 1
        elif t["tool"] == "clear_top_routes" and nrt < 4:
            rows.append((t["role"], f"clear_top_routes({short(t['args'], 40) if t['args'] else ''})"))
        elif t["tool"] == "check_rules" and sum(1 for r_ in rows if "rules TR" in r_[1]) < 2:
            sm = t["result"].get("summary") or {}
            rows.append(("gate" if sm.get("gate") == "PASS" else "gate!", f"rules TR-xx: {len(sm.get('passed', []))} pass, hard fail {sm.get('hard_failures')} -> {sm.get('gate')}"))
for e in evs:
    if e.get("event") == "round" and e.get("stage") == "top_routing" and lo <= e["t"] < hi:
        rows.append(("reviewer", f"round {e['round']}: gate {e['gate']}, reviewer {e['verdict']}"))
bylayer = trr.get("top_wire_by_layer_um") or {}
rows.append(("", f"Top-level wire: {trr.get('top_wire_um')} um (" + ", ".join(f"{k} {v:.0f}" for k, v in bylayer.items()) + ")"))
hf = (trr.get("final_rules") or {}).get("hard_failures") or []
cap = "Top routing: the nets between the blocks go on channel tracks and over the blocks; then DRC and LVS of the whole design."
if hf:
    rule = next((r_ for t in tcs if t["stage"] == "top_routing" and t["tool"] == "check_rules" for r_ in t["result"].get("results", []) if r_["id"] == hf[0]), None)
    cap += f" One of the flow's own rules stayed failed after {trr.get('n_rounds')} rounds ({hf[0]}: {rule['rule'].split(';')[0] if rule else ''}); DRC and LVS are clean."
pics = [(Image.open(p), f"top routing, picture {i + 1} of {len(rimgs)}") for i, p in enumerate(rimgs)]
scene("top_routing", 4, cap, pics, "Top routing: what the agents did", rows, 17)

# ------------------------------------------------------------------ 10 sign-off (slow zoom on the finished layout)
vid.mark("signoff")
lvs = so.get("lvs") or {}
dv = lvs.get("devices_layout_vs_schematic") or ["?", "?"]
rows = [("h", "Checks on the whole design"), ("ok" if (so.get("drc_magic") or {}).get("count") == 0 else "bad", f"Magic DRC: {(so.get('drc_magic') or {}).get('count')} errors"),
        ("ok" if (so.get("drc_klayout") or {}).get("count") == 0 else "bad", f"KLayout DRC: {(so.get('drc_klayout') or {}).get('count')} errors"),
        ("ok" if lvs.get("match") else "bad", f"netgen LVS: {lvs.get('result')}"), ("", f"{dv[0]} devices in the layout, {dv[1]} in the netlist; {(lvs.get('nets_layout_vs_schematic') or ['?'])[0]} nets"),
        ("h", "The layout"), ("", f"{bb[2]:.1f} x {bb[3]:.1f} um = {bb[2] * bb[3]:.0f} um2"), ("", "Written out as GDS; extracted twice: capacitance only (C) and resistance + capacitance (R+C)")]
big = Image.open(final_png).convert("RGB")
nfr = int(12 * FPS)
for i in range(nfr):
    u = i / nfr
    g = (u / 0.4) if u < 0.4 else (1.0 if u < 0.62 else max(0.0, 1 - (u - 0.62) / 0.3))     # in, hold, out, then the whole layout
    g = g * g * (3 - 2 * g)
    z = 1.0 + 1.5 * g
    cw, ch = big.width / z, big.height / z
    cx, cy = big.width * (0.5 + 0.12 * g), big.height * (0.5 - 0.16 * g)
    box = (int(max(0, min(big.width - cw, cx - cw / 2))), int(max(0, min(big.height - ch, cy - ch / 2))))
    if True:
        im = base(5, DESIGN)
        im.paste(fit(big.crop((box[0], box[1], int(box[0] + cw), int(box[1] + ch))), PW - 20, PH - 20, crop=False), (PX + 10, PY + 10))
        picture(im, None, "the finished layout")
        panel(im, "Sign-off", rows)
        caption(im, "Sign-off: the whole PLL is DRC clean in Magic and KLayout and matches its netlist in LVS.")
        arr = cv2.cvtColor(np.asarray(im), cv2.COLOR_RGB2BGR)
    if i == 0:
        vid.show(im, 2 / FPS, fade=0.3)
    else:
        vid._put(arr)
vid.last = arr
still("signoff", im)

# ------------------------------------------------------------------ 11 post-route simulation
pr = ST.get("post_route") or {}
views = dict(pr.get("views") or {})
fixed = os.path.join(RUN, "signoff", "postsim_rc_ports_fixed.json")
rc_note = ""
if os.path.exists(fixed) and not (views.get("rc") or {}).get("f_out_Hz"):
    views["rc"] = json.load(open(fixed)).get("rc_view") or views.get("rc")
    rc_note = "R+C simulated again after the run (its first R+C netlist had lost the ground port)"
sweep = json.load(open(a.lock + ".json")) if a.lock and os.path.exists(a.lock + ".json") else None
closed = json.load(open(a.lock + "_closed_loop.json")) if a.lock and os.path.exists(a.lock + "_closed_loop.json") else None
NM = {"sch": "schematic", "pex": "extracted C", "rc": "extracted R+C"}
COL = {"sch": "#55565A", "pex": BLUE, "rc": AMBER}
fs = {k: (views.get(k) or {}).get("f_out_Hz") for k in ("sch", "pex", "rc")}
lim = 20.0
for r_ in pr.get("rules") or []:
    if r_.get("id") == "PS-01" and "within" in str(r_.get("threshold")):
        lim = float(str(r_["threshold"]).split("within")[1].split("%")[0])


def bars(d, im):
    d.text((40, 26), "Output frequency with the control voltage held at the schematic's lock value", font=font(26, True), fill=INK)
    x0, y0, hmax = 120, 330, 230
    top = max(v for v in fs.values() if v) / 1e6
    for i, k in enumerate(("sch", "pex", "rc")):
        v = fs.get(k)
        x = x0 + i * 190
        if v:
            hh = hmax * (v / 1e6) / top
            d.rectangle((x, y0 - hh, x + 120, y0), fill=COL[k])
            d.text((x + 10, y0 - 64), f"{v / 1e6:.1f}", font=font(24, True), fill="white")
            d.text((x + 10, y0 - 34), "MHz", font=font(18), fill="white")
            if k != "sch" and fs.get("sch"):
                ch_ = (v / fs["sch"] - 1) * 100
                d.text((x + 10, y0 - 100), f"{ch_:+.1f} %", font=font(22, True), fill="white")
        else:
            d.text((x, y0 - 40), "no result", font=font(20), fill=RED)
        d.text((x, y0 + 8), NM[k], font=font(20), fill=INK)
    if fs.get("sch"):
        yl = y0 - hmax * (1 - lim / 100) * (fs["sch"] / 1e6) / top
        for xx in range(x0 + 150, x0 + 560, 16):
            d.line((xx, yl, xx + 9, yl), fill=RED, width=3)
        d.text((x0 + 570, yl - 13), f"limit: {lim:g} % below the schematic", font=font(19), fill=RED)
        d.text((x0 + 570, yl + 14), "both extracted netlists are under it", font=font(19), fill=RED)
    # the sweep
    if sweep:
        d.text((40, 400), "Stepping the control voltage: can the loop still reach the design frequency?", font=font(26, True), fill=INK)
        gx0, gy0, gw, gh = 110, 736, 920, 262
        pts = sweep["points"]
        vs = sorted({p["V"] for p in pts})
        fmax = max(p["f_out_MHz"] or 0 for p in pts)
        X = lambda v: gx0 + (v - vs[0]) / (vs[-1] - vs[0]) * gw
        Y = lambda f: gy0 - f / (fmax * 1.05) * gh
        d.line((gx0, gy0, gx0 + gw, gy0), fill=INK, width=2)
        d.line((gx0, gy0, gx0, gy0 - gh), fill=INK, width=2)
        for v in vs[::2]:
            d.text((X(v) - 18, gy0 + 6), f"{v:.2f}", font=font(17), fill=MUTED)
        d.text((gx0 + gw + 14, gy0 - 12), "V (control)", font=font(17), fill=MUTED)
        for f_ in range(100, int(fmax) + 1, 100):
            d.line((gx0, Y(f_), gx0 + gw, Y(f_)), fill="#ECEBE6", width=1)
            d.text((gx0 - 56, Y(f_) - 10), f"{f_}", font=font(17), fill=MUTED)
        d.text((gx0 - 56, gy0 - gh - 22), "MHz", font=font(17), fill=MUTED)
        ft = sweep["design_f_MHz"]
        d.line((gx0, Y(ft), gx0 + gw, Y(ft)), fill=GREEN, width=3)
        d.text((gx0 + gw - 330, Y(ft) + 10), f"design frequency {ft:g} MHz", font=font(19, True), fill=GREEN)
        for k in ("sch", "pex", "rc"):
            p_ = sorted((p["V"], p["f_out_MHz"]) for p in pts if p["view"] == k and p["f_out_MHz"])
            if len(p_) > 1:
                d.line([(X(v), Y(f_)) for v, f_ in p_], fill=COL[k], width=4)
                d.text((X(p_[-1][0]) + 12, Y(p_[-1][1]) - 12), NM[k], font=font(18, True), fill=COL[k])
            hit = (sweep["reaches"].get(k) or {}).get("control_V_for_design_frequency")
            if hit:
                d.ellipse((X(hit) - 8, Y(ft) - 8, X(hit) + 8, Y(ft) + 8), fill=COL[k], outline="white", width=2)
                d.text((max(gx0 + 8, X(hit) - 22), Y(ft) + (12 if k != "sch" else -34)), f"{hit:.2f} V", font=font(18, True), fill=COL[k])


rows = [("h", "Schematic against the extracted layout"), ("", "The same bench runs on three netlists: the schematic, the layout with its wire capacitance (C), and with wire resistance too (R+C).")]
for k in ("pex", "rc"):
    if fs.get(k) and fs.get("sch"):
        ch_ = (fs[k] / fs["sch"] - 1) * 100
        rows.append(("bad" if abs(ch_) > lim else "ok", f"{NM[k]}: {fs[k] / 1e6:.1f} MHz, {ch_:+.1f} % (limit {lim:g} %)"))
if rc_note:
    rows.append(("", rc_note))
rows.append(("", "The wire capacitance on the ring oscillator slows it down: this layout misses the flow's limit."))
if sweep:
    rr = sweep["reaches"]
    rows += [("h", "Is the target still in reach?"), ("ok" if all((rr.get(k) or {}).get("control_V_for_design_frequency") for k in ("pex", "rc") if k in rr) else "bad",
             "Yes: " + ", ".join(f"{NM[k]} at {rr[k]['control_V_for_design_frequency']:.2f} V" for k in ("sch", "pex", "rc") if (rr.get(k) or {}).get("control_V_for_design_frequency")))]
scene("post_route", 6, "Post-route simulation: the extracted oscillator is slower than the schematic and misses the flow's 20 % limit; its tuning range still covers the design frequency.",
      [(draw_panel(bars), "")], "Post-route simulation", rows, 14, grow=False, hold=0)

# ------------------------------------------------------------------ 12 closed loop, when it was simulated
if closed and any("windows" in v for v in closed["views"].values()):
    def loop(d, im):
        d.text((40, 26), "The loop closed: reference clock on, control voltage left to the loop", font=font(26, True), fill=INK)
        gx0, gy0, gw, gh = 120, 620, 1040, 480
        tr = {k: v for k, v in (closed.get("control_trace_us_V") or {}).items() if v}
        tmax = max(p[0] for v in tr.values() for p in v)
        vmin = min(p[1] for v in tr.values() for p in v) - 0.03
        vmax = max(p[1] for v in tr.values() for p in v) + 0.03
        X = lambda t: gx0 + t / tmax * gw
        Y = lambda v: gy0 - (v - vmin) / (vmax - vmin) * gh
        d.line((gx0, gy0, gx0 + gw, gy0), fill=INK, width=2)
        d.line((gx0, gy0, gx0, gy0 - gh), fill=INK, width=2)
        for t in range(0, int(tmax) + 1):
            d.text((X(t) - 6, gy0 + 8), f"{t}", font=font(18), fill=MUTED)
        d.text((gx0 + gw - 90, gy0 + 34), "time (us)", font=font(18), fill=MUTED)
        v_ = round(vmin + 0.05, 1)
        while v_ < vmax:
            d.line((gx0, Y(v_), gx0 + gw, Y(v_)), fill="#ECEBE6", width=1)
            d.text((gx0 - 56, Y(v_) - 10), f"{v_:.1f}", font=font(18), fill=MUTED)
            v_ = round(v_ + 0.1, 1)
        d.text((gx0 - 90, gy0 - gh - 30), "control voltage (V)", font=font(18), fill=MUTED)
        for k, v in tr.items():
            d.line([(X(p[0]), Y(p[1])) for p in v], fill=COL.get(k, INK), width=4)
            d.text((X(v[-1][0]) - 330, Y(v[-1][1]) - 30), f"{NM.get(k, k)}: {closed['views'][k].get('f_out_end_MHz')} MHz at the end", font=font(19, True), fill=COL.get(k, INK))
        d.text((40, 700), closed["bench"], font=font(19), fill=MUTED)

    rows = [("h", "Does it lock?")]
    for k in ("sch", "pex", "rc"):
        v = closed["views"].get(k)
        if not v:
            continue
        if v.get("error"):
            rows.append(("bad", f"{NM[k]}: {v['error'][:80]}"))
            continue
        rows.append(("ok" if v.get("locked") else "bad", f"{NM[k]}: {'locked' if v.get('locked') else 'not locked'} at {v.get('f_out_end_MHz')} MHz = {v.get('ratio_to_reference')} x the reference"))
        rows.append(("", f"   control voltage {v.get('control_end_V'):.3f} V, settled after {v.get('control_within_5mV_after_ns', 0) / 1000:.2f} us"))
    rows += [("h", "What this run exercises"), ("", "The phase detector, the charge pump, the loop filter and the divider all work together here, including the synthesized divider."),
             ("", closed.get("locked_means", ""))]
    ok = [k for k in ("pex", "rc") if (closed["views"].get(k) or {}).get("locked")]
    bad = [k for k in ("pex", "rc") if k in closed["views"] and not (closed["views"][k] or {}).get("locked")]
    cap = ("Closed loop: " + ("the extracted layout locks at the design frequency (" + ", ".join(NM[k] for k in ok) + "); the loop simply settles at a higher control voltage than the schematic." if ok and not bad
           else "the extracted layout does not lock on " + ", ".join(NM[k] for k in bad) + (" (it does on " + ", ".join(NM[k] for k in ok) + ")." if ok else ".")))
    scene("closed_loop", 6, cap, [(draw_panel(loop), "")], "Closed-loop simulation", rows, 13, grow=False, hold=0)

# ------------------------------------------------------------------ 13 the numbers
vid.mark("summary")
im = Image.new("RGB", (W, H), BG)
d = ImageDraw.Draw(im)
d.text((90, 90), "The run in numbers", font=font(60, True), fill=INK)
stt = rec.get("stats") or {}
lines = [("Layout", f"{bb[2]:.0f} x {bb[3]:.0f} um, {dv[0]} devices, DRC 0, LVS match"),
         ("Blocks", f"{ST['blocks']['n_layouts']} layouts for {ST['blocks']['n_instances']} instances: {n_ag} by agent teams" + (f", {len(syn)} synthesized" if syn else "")),
         ("Block teams", f"{mmss(frec['stages']['blocks']['wall_clock_s'])} wall clock for all blocks in parallel, {tok / 1e6:.0f} M tokens (run {os.path.basename(first)})"),
         ("This run", f"{mmss(rec.get('wall_clock_s', 0))}, {stt.get('llm_calls')} model calls, {stt.get('tool_calls')} tool calls, {stt.get('tokens_total', 0) / 1e6:.1f} M tokens" + (" (it reused the block layouts)" if first != RUN else ""))]
if fs.get("sch") and fs.get("pex"):
    lines.append(("After extraction", "oscillator " + ", ".join(f"{(fs[k] / fs['sch'] - 1) * 100:+.0f} % ({NM[k]})" for k in ("pex", "rc") if fs.get(k)) + f" against the schematic; limit {lim:g} %"))
if closed:
    lk = [NM[k] for k in ("sch", "pex", "rc") if (closed["views"].get(k) or {}).get("locked")]
    nl = [NM[k] for k in ("sch", "pex", "rc") if k in closed["views"] and not (closed["views"][k] or {}).get("locked")]
    lines.append(("Closed loop", ("locks on " + ", ".join(lk) if lk else "") + ("; does not lock on " + ", ".join(nl) if nl else "")))
y = 220
for h_, t_ in lines:
    d.text((96, y), h_, font=font(30, True), fill=BLUE)
    for j, ln in enumerate(wrap(t_, font(30), 1340)):
        d.text((420, y + 44 * j), ln, font=font(30), fill=INK)
    y += 44 * max(1, len(wrap(t_, font(30), 1340))) + 38
d.text((96, H - 130), "Model: " + a.model + ".  Open tools only: Magic, netgen, KLayout, ngspice, Yosys, OpenROAD.  Process: SKY130A.", font=font(24), fill=MUTED)
d.text((96, H - 90), "Still open: the oscillator's wire capacitance (the layout misses the 20 % limit), and one top-routing rule that stayed failed.", font=font(24), fill=MUTED)
vid.show(im, 11)
still("summary", im)
vid.show(im, 0.5, fade=0)
vid.close()
json.dump({"video": os.path.relpath(a.out, ROOT), "seconds": round(vid.n / FPS, 1), "fps": FPS, "size": [W, H], "scenes_start_s": vid.marks, "run": os.path.relpath(RUN, ROOT),
           "blocks_drawn_in": os.path.relpath(first, ROOT), "codec": "MPEG-4 Part 2 (mp4v)"}, open(os.path.splitext(a.out)[0] + ".json", "w"), indent=1)
print(f"{a.out}: {vid.n / FPS:.1f} s, {os.path.getsize(a.out) / 1e6:.1f} MB")
for n_, t_ in vid.marks:
    print(f"  {t_:6.1f} s  {n_}")
