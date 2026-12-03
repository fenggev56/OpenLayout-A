#!/usr/bin/env python3
"""An animated picture of a demo video, for a README: GitHub plays an animated GIF or WebP inline, but not a video file
that lies in the repository.

  $OLA_PY scripts/demo_animation.py <video.mp4> <out.gif | out.webp> [--width 1280] [--fps 2] [--same 1.2] [--speed 1.0]

The video is sampled --fps times a second; a frame that differs from the last kept one by less than --same (mean absolute
difference of the grey values, 0..255) is not stored again, its time is added to the frame before it. So a slide that
stands for five seconds is one frame with a duration of five seconds.
"""
import argparse, os, sys
import cv2
import numpy as np
from PIL import Image

ap = argparse.ArgumentParser()
ap.add_argument("video"), ap.add_argument("out")
ap.add_argument("--width", type=int, default=1280)
ap.add_argument("--fps", type=float, default=2.0)
ap.add_argument("--same", type=float, default=1.2)
ap.add_argument("--speed", type=float, default=1.0)
ap.add_argument("--quality", type=int, default=70, help="WebP only")
ap.add_argument("--colors", type=int, default=128, help="GIF only")
a = ap.parse_args()
c = cv2.VideoCapture(a.video)
vf = c.get(cv2.CAP_PROP_FPS)
step = max(1, round(vf / a.fps))
frames, dur, last, i = [], [], None, 0
while True:
    ok, f = c.read()
    if not ok:
        break
    if i % step == 0:
        h = round(f.shape[0] * a.width / f.shape[1])
        small = cv2.resize(f, (a.width, h), interpolation=cv2.INTER_AREA)
        g = cv2.cvtColor(small, cv2.COLOR_BGR2GRAY).astype(np.int16)
        if last is not None and np.abs(g - last).mean() < a.same:
            dur[-1] += step / vf
        else:
            frames.append(Image.fromarray(cv2.cvtColor(small, cv2.COLOR_BGR2RGB)))
            dur.append(step / vf)
            last = g
    i += 1
ms = [max(40, int(d * 1000 / a.speed)) for d in dur]
if a.out.endswith(".gif"):
    pal = [f.quantize(colors=a.colors, method=Image.MEDIANCUT, dither=Image.NONE) for f in frames]
    pal[0].save(a.out, save_all=True, append_images=pal[1:], duration=ms, loop=0, optimize=True, disposal=1)
else:
    frames[0].save(a.out, save_all=True, append_images=frames[1:], duration=ms, loop=0, quality=a.quality, method=4)
print(f"{a.out}: {len(frames)} frames, {sum(ms) / 1000:.0f} s, {os.path.getsize(a.out) / 1e6:.1f} MB")
