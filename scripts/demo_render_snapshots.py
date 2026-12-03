#!/usr/bin/env python3
"""Pictures of a block run's saved layout states, for a demo video (scripts/demo_video.py).

  $OLA_PY scripts/demo_render_snapshots.py <block run dir> <design.json of the block> <out dir> [--every N] [--only substr,substr]

For every chosen snapshot (snapshots/NNN_<stage>_..json): the floorplan diagram (stage floorplan) or the real layout drawn by
KLayout (later stages). Nothing of the run is changed: every state is loaded into a scratch folder under runs/_scripted/.
"""
import argparse, json, os, shutil, sys
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from ola import config as C, design as D, state as S, engine as E
from ola.render import render_floorplan

ap = argparse.ArgumentParser()
ap.add_argument("run"), ap.add_argument("design"), ap.add_argument("out")
ap.add_argument("--only", default="")
ap.add_argument("--px", type=int, default=1400)
a = ap.parse_args()
dj = json.load(open(a.design))
d = D.Design(dj["name"], a.design)
a.out = os.path.abspath(a.out)
os.makedirs(a.out, exist_ok=True)
snaps = sorted(os.listdir(os.path.join(a.run, "snapshots")))
if a.only:
    snaps = [s for s in snaps if any(x in s for x in a.only.split(","))]
wd = os.path.join(C.RUNS_DIR, "_scripted", "demo_render", dj["name"])
shutil.rmtree(wd, ignore_errors=True)
os.makedirs(wd)
st = S.StateStore(d.name, wd)
eng = E.Engine(d, st, os.path.join(wd, "work"))
for sn in snaps:
    state = json.load(open(os.path.join(a.run, "snapshots", sn)))
    st.s.clear()
    st.s.update(state)
    st.version += 1
    if hasattr(eng, "_gen_cache"):
        eng._gen_cache.clear()
    base = sn[:-5]
    try:
        if "_floorplan_" in sn and "done" not in sn:
            render_floorplan(eng, os.path.join(a.out, base + "_fp.png"))
        else:
            if "floorplan_done" in sn:
                render_floorplan(eng, os.path.join(a.out, base + "_fp.png"))
            eng.render_gds(os.path.join(a.out, base + ".png"), "all", a.px)
        print("ok", sn, flush=True)
    except Exception as e:
        print("FAILED", sn, repr(e)[:200], flush=True)
