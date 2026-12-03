#!/usr/bin/env python3
"""The estimated effect of another block shape on the WHOLE layout (PllRun._pack_estimate / _layout_gain / _reshape_worth).

block_shapes says for every option what the layout is estimated to gain (all blocks packed again, no routing). In a round whose
goal is a smaller layout, reshape_block refuses an option whose estimate is below half of what the round needs; force overrides;
outside such a round nothing is refused. Checked on four reshapes that agents really did on 2026-12-01 (the runs must be on
disk), against what the signed-off outline then did:

  pll_shi2007, Qwen run with the divider synthesized   LF_C2  94 x 160 -> 156 x 96   real -30.1 %   must be allowed
  pll_shi2007, Qwen run before                         LF_C2 125 x 128 ->  94 x 160  real -12.8 %   must be allowed
  pll_shi2007, DeepSeek run with the divider           LF_C2 156 x 96  ->  94 x 160  real +23.5 %   must be refused
  adc_prefasi2009, DeepSeek run with the deserializer  res_3  13.9 x 35.8 -> 10.6 x 34.8  real -0.9 % (83 min, not kept)  must be refused
"""
import json, os, shutil, sys, tempfile
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from ola import config as C, pllflow as PF
from ola.design import Design
from ola.engine import EngineError

fails = 0


def ok(c, text):
    global fails
    fails += not c
    print(("ok  " if c else "FAIL"), text)


def load(name, run, out):
    r = PF.PllRun(name, run_dir=out, cfg={"block_attempts": 0, "model_free_fallback": True, "block_debug_rounds": 0, "debug_rounds": 0})
    r.resume(run)
    for f in ("blocks.json", "top_design.json"):
        shutil.copy(os.path.join(run, f), os.path.join(out, f))
    shutil.copytree(os.path.join(run, "blocks"), os.path.join(out, "blocks"), dirs_exist_ok=True,
                    ignore=shutil.ignore_patterns("agent_*", "measure_*", "reshape_*", "asm", "sim", "strategies", "reuse_check", "completed_*", "apr*"))
    r.specs = json.load(open(os.path.join(out, "blocks.json")))
    r.design = Design(name, os.path.join(out, "top_design.json"))
    r._load_top()
    r.stage = "top_floorplan"
    return r


CASES = [("pll_shi2007", "20261201_143012", "LF_C2", [94.15, 159.91], None, -30.1, True),
         ("pll_shi2007", "20261201_054937", "LF_C2", [124.86, 128.05], None, -12.8, True),
         ("pll_shi2007", "20261201_140956", "LF_C2", None, [94.15, 159.91], +23.5, False),
         ("adc_prefasi2009", "20261201_140956", "res_3", None, [10.6, 34.81], -0.9, False)]
base = os.path.join(C.RUNS_DIR, "_scripted", "area_estimate_test")
shutil.rmtree(base, ignore_errors=True)
done = 0
for name, run_id, k, before, after, real, allowed in CASES:
    run = os.path.join(C.RUNS_DIR, name, run_id)
    if not os.path.exists(os.path.join(run, "blocks.json")):
        print(f"skip {name} {run_id}: not on disk")
        continue
    done += 1
    r = load(name, run, os.path.join(base, f"{name}_{run_id}"))
    v = next(v for v in r.T.blocks.values() if v["template"] == k)
    now = [v["w"], v["h"]]
    # the layout on disk is the one AFTER the reshape in the first two cases, BEFORE it in the last two
    a, b = (before, now) if before else (now, after)
    ea, eb = r._pack_estimate({k: a}), r._pack_estimate({k: b})
    est = 100.0 * (eb / ea - 1.0)
    ok((est < 0) == (real < 0) or abs(real) < 2.0, f"{name} {run_id} {k} {a} -> {b}: estimate {est:+.1f} %, real {real:+.1f} %")
    ok((-est >= 0.5 * 100 * C.AREA_MIN_GAIN) == allowed, f"   an area round would {'allow' if allowed else 'refuse'} it (needs an estimate of at least {50 * C.AREA_MIN_GAIN:.0f} %)")
    if not before:                                               # the tool itself, on the layout that is on disk
        r._area_goal = {"area_um2": 1.0, "min_gain_pct": round(100 * C.AREA_MIN_GAIN, 1)}
        try:
            r._reshape_worth(k, after, False)
            ok(False, "   reshape_block refuses it in an area round")
        except EngineError as e:
            ok("not worth it" in str(e) and "force=true" in str(e), f"   reshape_block refuses it in an area round: {str(e)[:110]}...")
        ok(r._reshape_worth(k, after, True) is None, "   force=true: not refused")
        r._area_goal = None
        ok(r._reshape_worth(k, after, False) is None, "   outside an area round: not refused")
        rows = r.t_block_shapes(k)
        ok(all("layout_area_change_pct_estimate" in o for o in rows["options"][:3]) and "effect_on_the_whole_layout" in rows,
           f"   block_shapes lists the effect on the whole layout: {[(o['estimated_size_um'], o['layout_area_change_pct_estimate']) for o in rows['options'][:3]]}")
        ok(next(x for x in r.T.blocks.values() if x['template'] == k)['w'] == now[0], "   the estimate changed nothing")
shutil.rmtree(base, ignore_errors=True)
print(f"\n{fails} failure(s), {done} of {len(CASES)} cases on disk")
sys.exit(1 if fails else 0)
