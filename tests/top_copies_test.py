#!/usr/bin/env python3
"""Blocks copied to the top level are drawn exactly as in their own layouts, and the cached shape list stays right when wires
are added one by one. Without a model.

  python tests/top_copies_test.py [run dir with built blocks]     default: tests/fixtures/top_copies/adc_prefasi2009

The fixture holds the 28 block layouts of the run adc_prefasi2009/20261129_032809 (DeepSeek, 2026-11-29). It has two blocks with a matched net pair that exists only inside the block (OA3_NA ~ OA3_XN): until 2026-11-29 the top
level drew their tracks in another order and four nets inside the blocks were open in every arrangement."""
import json, os, shutil, sys
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
from ola import design as D, state as S, engine as E, assemble as A, config as C

FIX = os.path.join(ROOT, "tests", "fixtures", "top_copies", "adc_prefasi2009")
run = os.path.abspath(sys.argv[1]) if len(sys.argv) > 1 else FIX
name = os.path.basename(run) if run == FIX else os.path.basename(os.path.dirname(run))
out = os.path.join(C.RUNS_DIR, "_scripted", "top_copies_" + name)
shutil.rmtree(out, ignore_errors=True)
fails = []


def check(what, cond, info=""):
    print(("ok   " if cond else "FAIL ") + what, info, flush=True)
    if not cond:
        fails.append(what)


specs = json.load(open(os.path.join(run, "blocks.json")))
src = os.path.join(out, "src")                               # designs are read from a run folder (the sandbox of the engine)
shutil.copytree(run, src, ignore=shutil.ignore_patterns("asm", "agent_*", "*.png", "episodes", "images", "trace", "top*", "signoff", "*.jsonl", "*.md"))
shutil.copy(os.path.join(run, "top_design.json"), os.path.join(src, "top_design.json"))
run = src
for k, sp in specs.items():
    sp["design"] = os.path.join(run, "blocks", k, "design.json")
d = D.Design(name, os.path.join(run, "top_design.json"))
T, be = A.Top(d, specs), {}
for k, sp in specs.items():
    st = S.StateStore(sp["design_name"], os.path.join(out, "blk", k))
    st.s = json.load(open(os.path.join(run, "blocks", k, "layout_state.json")))
    be[k] = E.Engine(D.Design(sp["design_name"], sp["design"]), st, os.path.join(out, "blk", k, "work"))
    T.load_block(k, st.s, be[k])


def copies(tag, with_pairs=True, options=None):
    keep = T.pairs
    if not with_pairs:
        T.pairs = {}
    T.arrange([[b] for b in T.default_block_order()], A.GAP, use="estimate")
    st = S.StateStore(name, os.path.join(out, tag))
    st.s.update(options or {})
    eng = E.Engine(d, st, os.path.join(out, tag, "work"))
    T.assemble(st)
    T.pairs = keep
    con, nb = eng.connectivity(), T.net_blocks()
    return T.verify(eng, be), sorted(n for n, v in con.items() if not v["connected"] and len(nb.get(n, [])) <= 1 and n not in d.pins), eng


diff, inner, eng = copies("with")
check("every copied component is drawn as in its block", not diff, diff[:3])
check("no net that lies inside one block is open at the top", not inner, inner[:6])
own = [c for c in eng.s["components"].values() if c.get("net_pairs")]
check("components carry the matched pairs of their block", bool(own) or not any(e.design.matched_net_pairs() for e in be.values()), len(own))
diff0, inner0, _ = copies("without", with_pairs=False)
if any(set(map(tuple, e.design.matched_net_pairs())) - set(map(tuple, d.matched_net_pairs())) for e in be.values()):
    print("     (without the block's pairs:", len(diff0), "components differ,", len(inner0), "nets open)")
blk = next(iter(be.values())).s
other = {"dummy_strips": "as_before" if blk.get("dummy_strips") == "quiet" else "quiet"}
diff, inner, eng = copies("options", options=other)
check("the top level takes the drawing options of its blocks", eng.s.get("dummy_strips") == blk.get("dummy_strips") and not diff and not inner,
      (eng.s.get("dummy_strips"), diff[:2]))

# blocks of two generations in one hierarchy: a resumed run reuses old blocks beside blocks its debugger drew again (2026-12-02:
# 25 blocks of generation 4 and 2 of generation 5; the top level drew all of them as 5 and the converter lost its top level)
g0 = {k: e.s.get("gen") for k, e in be.items()}
for i, (k, e) in enumerate(sorted(be.items())):
    if i % 2:
        e.s["gen"] = 4 if (g0[k] or 0) >= 5 else 5
        e.store.version += 1
if os.environ.get("TEST_NO_OPT"):                              # the test must fail without the per-component options
    E.Engine.opt = lambda self, comp, key: self.s.get(key)
diff, _, eng = copies("mixed")
kinds = {json.dumps(c.get("drawn", {}).get("gen")) for c in eng.s["components"].values()}
check("blocks of different generations: every copied component is still drawn as its block draws it", not diff and len(kinds) > 1, (diff[:3], sorted(kinds)))
for k, e in be.items():
    e.s["gen"] = g0[k]
    e.store.version += 1
diff, inner, eng = copies("again")
check("and with the generations put back the copies are right as before", not diff and not inner, (diff[:2], inner[:4]))

# the shape list after single wires and vias == the list built from scratch
nets = [n for n, bs in T.net_blocks().items() if len(bs) > 1][:6]
bb = eng.layout_bbox()
eng.tagged()
n0 = len(eng.s["wires"])
for i, n in enumerate(nets):
    try:
        eng.route(n, "met5", [[bb[0] + 5.0, bb[3] + 6.0 + 4.0 * i], [bb[2] - 5.0, bb[3] + 6.0 + 4.0 * i]], extend=False)
    except Exception as e:
        print("     route skipped:", str(e)[:100])
inc = eng.tagged()
key = lambda sh: (sh["id"], sh["layer"], tuple(sh["rect"]), sh["net"], sh["kind"])
near_inc = sorted(key(s_) for s_ in eng._near(inc, "met5", (bb[0], bb[3] + 5.0, bb[2], bb[3] + 40.0)))
eng._tag_cache = (None, None)
eng._sidx = None
full = eng.tagged()
near_full = sorted(key(s_) for s_ in eng._near(full, "met5", (bb[0], bb[3] + 5.0, bb[2], bb[3] + 40.0)))
check("wires were added", len(eng.s["wires"]) > n0, len(eng.s["wires"]) - n0)
check("the shape list kept up to date wire by wire holds the same shapes as one built from scratch",
      sorted(map(key, inc)) == sorted(map(key, full)), (len(inc), len(full)))
check("the index kept up to date finds the same shapes near a box", near_inc == near_full and len(near_full) > 0, (len(near_inc), len(near_full)))

# after a rollback the cached list of the earlier version is taken again: it must equal a list built from scratch
box = (bb[0], bb[3] + 5.0, bb[2], bb[3] + 80.0)
eng.tagged()
eng._near(eng.tagged(), "met5", box)
eng.store.checkpoint()
n1 = len(eng.s["wires"])
for i, n in enumerate(nets[:3]):
    try:
        eng.route(n, "met5", [[bb[0] + 5.0, bb[3] + 40.0 + 4.0 * i], [bb[2] - 5.0, bb[3] + 40.0 + 4.0 * i]], extend=False)
    except Exception as e:
        print("     route skipped:", str(e)[:100])
mid = len(eng.tagged())
eng._near(eng.tagged(), "met5", box)
eng.store.rollback_last()
back = eng.tagged()
near_back = sorted(key(s_) for s_ in eng._near(back, "met5", box))
reused = eng._tag_hist.get(eng.store.restored[1]) is back if eng.store.restored else False
eng._tag_cache, eng._sidx, eng._tag_hist = (None, None), None, {}
full = eng.tagged()
near_full = sorted(key(s_) for s_ in eng._near(full, "met5", box))
check("the rollback removed the wires", len(eng.s["wires"]) == n1 and mid > len(back), (n1, len(eng.s["wires"]), mid, len(back)))
check("after a rollback the earlier shape list is taken again", reused)
check("and it holds the same shapes as one built from scratch", sorted(map(key, back)) == sorted(map(key, full)), (len(back), len(full)))
check("and its index finds the same shapes near a box", near_back == near_full and len(near_full) > 0, (len(near_back), len(near_full)))

# the early reject in the spacing check changes no answer: every conflict of a brute-force check is found
import random
random.seed(1)
shapes = eng.tagged()
m5 = [s_ for s_ in shapes if s_["layer"] in ("met3", "met4")]
bad = 0
for _ in range(300):
    s_ = random.choice(m5)
    r = s_["rect"]
    dx, dy = random.uniform(-1.5, 1.5), random.uniform(-1.5, 1.5)
    rect = (round(r[0] + dx, 3), round(r[1] + dy, 3), round(r[0] + dx + random.choice((0.4, 1.0, 4.0)), 3), round(r[1] + dy + random.choice((0.4, 6.0, 60.0)), 3))
    net = random.choice(nets)
    a_ = sorted((c["id"], c["type"]) for c in eng.conflicts(s_["layer"], rect, net, shapes))
    b_ = sorted((c["id"], c["type"]) for c in eng.conflicts(s_["layer"], rect, net, list(shapes)))     # a copy: no index, every shape looked at
    bad += a_ != b_
check("the spacing check with the index gives the answers of the check over every shape (300 random boxes)", bad == 0, bad)
print(f"{len(fails)} failure(s)")
sys.exit(1 if fails else 0)
