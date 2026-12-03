#!/usr/bin/env python3
"""Lay out ONE block of an existing PLL run again, with today's code, skills and rules (the PLL run itself is not touched).

  scripts/run_block.py <pll run dir> <block layout name> [--provider openai --model ...] [--refine floorplan=1,routing=2] [--rounds 3]

Prints size, DRC / LVS and the wire capacitance on the switching nets (RT-18) of the old block layout and of the new one.
The new run folder is runs/_blocks/<design>__<block>/<time>/; `run_pll.py --resume` does not look there.
"""
import argparse, json, os, sys, time
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from ola import config as C, design as D, state as S, engine as E, checks as K, llm as LM, refine as RF
from ola.workflow import Run


def measure(d, state, wd):
    st = S.StateStore(d.name, wd)
    st.s = state
    eng = E.Engine(d, st, os.path.join(wd, "work"))
    bb = eng.layout_bbox()
    r, tot = K.wire_load(eng, eng.extract(rc=False))
    return {"size_um": [round(bb[2] - bb[0], 2), round(bb[3] - bb[1], 2)], "area_um2": round((bb[2] - bb[0]) * (bb[3] - bb[1]), 1),
            "switching_wire_C_fF": tot, "nets_over_RT18": [(x["net"], x["wire_C_fF"]) for x in r["measured"]["nets_over_the_limit"]],
            "largest": [(x["net"], x["wire_C_fF"]) for x in r["measured"]["largest"]]}


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("run")
    ap.add_argument("block")
    ap.add_argument("--rounds", type=int, default=3)
    LM.add_cli(ap)
    RF.add_cli(ap)
    a = ap.parse_args()
    run = os.path.abspath(a.run)
    sp = json.load(open(os.path.join(run, "blocks.json")))[a.block]
    d = D.Design(sp["design_name"], sp["design"])
    out = os.path.join(C.RUNS_DIR, "_blocks", sp["design_name"], time.strftime("%Y%m%d_%H%M%S"))
    old = measure(d, json.load(open(os.path.join(run, "blocks", a.block, "layout_state.json"))), os.path.join(out, "old"))
    print(f"old layout of {a.block}: {json.dumps(old)}", flush=True)
    if LM.apply_cli(a):
        err = LM.check()
        if err:
            sys.exit(f"the API does not accept the key or the model: {err}")
    cfg = {"max_rounds": a.rounds, "parallel_placement": 3, "refine": {k: v for k, v in RF.parse_budget(a.refine).items() if k in ("floorplan", "placement", "routing")},
           "refine_steps": a.refine_steps or None, "refine_patience": a.refine_patience,
           "steps": {"analysis": 30, "floorplan": 60, "placement": 26, "routing": 60, "review": 16}}
    r = Run(sp["design_name"], os.path.join(out, "agent"), cfg, design=d)
    rec = r.run()
    so = rec.get("signoff", {})
    print(f"new layout: Magic DRC {so.get('drc_magic', {}).get('count')}, KLayout DRC {so.get('drc_klayout', {}).get('count')}, LVS {so.get('lvs', {}).get('result')}, "
          f"{rec.get('wall_clock_s')} s, model usage {LM.status()}", flush=True)
    if so.get("clean"):
        new = measure(d, r.store.s, os.path.join(out, "new"))
        print(f"new layout of {a.block}: {json.dumps(new)}")
        json.dump({"old": old, "new": new, "run": os.path.relpath(out, C.ROOT)}, open(os.path.join(out, "compare.json"), "w"), indent=1)
    print(f"-> {out}")
