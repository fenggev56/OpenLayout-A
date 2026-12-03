#!/usr/bin/env python3
"""Hierarchical agent run for PLL designs (import them first with scripts/import_pll.py).

  run_pll.py pll_schober2016 [pll_shi2007 ...] [--servers 8111,8112,...] [--rounds 3] [--block-parallel 6] [--no-thinking]
  run_pll.py pll_schober2016 --provider openai --model gpt-6.2-sol [--effort medium] [--token-budget 20]     (hosted API, see README)
  run_pll.py pll_schober2016 --refine floorplan=1,routing=2,top_floorplan=1,top_routing=2     (refinement rounds per stage)

Each design runs in its own thread. The model servers are shared: block teams are spread over them round-robin.
"""
import argparse, json, os, sys, time, urllib.request
from concurrent.futures import ThreadPoolExecutor
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from ola.pllflow import PllRun
from ola import llm as LM, config as C, refine as RF


def _same_model(run_dir):
    try:
        return json.load(open(os.path.join(run_dir, "run_record.json"))).get("model") == C.model_label()
    except Exception:
        return False


def up(base, timeout=900):
    t0 = time.time()
    while time.time() - t0 < timeout:
        try:
            urllib.request.urlopen(base.rstrip("/") + "/models", timeout=5).read()
            return True
        except Exception:
            time.sleep(5)
    return False


def one(i, name, bases, a):
    k = i % len(bases)
    cfg = {"refine": RF.parse_budget(a.refine), "refine_steps": a.refine_steps or None, "refine_patience": a.refine_patience,
           "api_bases": bases[k:] + bases[:k], "max_rounds": a.rounds, "block_parallel": a.block_parallel, "thinking": not a.no_thinking,
           "block_attempts": a.block_attempts, "block_time_limit_s": a.block_minutes * 60 if a.block_minutes else None,
           "postsim": not a.no_postsim, "postsim_in_rules": not a.no_postsim_in_rules, "postsim_rc": a.postsim_rc,
           "block_debug_rounds": a.block_debug_rounds, "debug_rounds": a.debug_rounds,
           "strategies": a.model_free, "model_free_fallback": a.model_free, "area_rounds": a.area_rounds, "area_without_performance": a.area_blind,
           "debugger_thinking": {"on": True, "off": False}.get(getattr(a, "debugger_thinking", None)),
           "digital_round": bool(getattr(a, "digital", False))}
    r = PllRun(name, cfg=cfg)
    if a.resume:                                          # the latest earlier run of this design (or the given folder)
        import glob
        from ola import config as C
        olds = [a.resume] if os.path.isdir(os.path.join(a.resume, "blocks")) else \
            [d for d in sorted(glob.glob(os.path.join(C.RUNS_DIR, name, "*"))) if d != r.run_dir and os.path.exists(os.path.join(d, "partition.json"))
             and _same_model(d)]                          # "latest" never takes over another model's blocks
        if olds:
            r.resume(olds[-1], repartition=a.repartition)
            print(f"[{name}] resuming from {olds[-1]}", flush=True)
    print(f"[{name}] run dir {r.run_dir}", flush=True)
    rec = r.run()
    so = rec.get("signoff", {})
    b = rec.get("stages", {}).get("blocks", {})
    print(f"[{name}] done: Magic DRC {so.get('drc_magic', {}).get('count')}, KLayout DRC {so.get('drc_klayout', {}).get('count')}, "
          f"LVS {so.get('lvs', {}).get('result')}, blocks by agents {len(b.get('by_agents', []))}/{b.get('n_layouts')}, "
          f"agents' placement + default routing {b.get('by_agents_placement_default_routing')}, "
          f"scripted fallback {b.get('by_scripted_fallback')}, {rec.get('wall_clock_s')} s -> {r.run_dir}/report.md", flush=True)
    u = rec.get("llm", {})
    if u.get("provider") != "local":
        print(f"[{name}] {u.get('model')}: {u.get('calls')} calls, {u.get('input')} input tokens ({u.get('cached')} cached), {u.get('output')} output tokens"
              + ("; TOKEN BUDGET USED UP" if u.get("budget_used_up") else "") + (f"; API ERROR {u.get('fatal_error')}" if u.get("fatal_error") else ""), flush=True)
    return rec


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("designs", nargs="+")
    ap.add_argument("--servers", default="8111")
    ap.add_argument("--rounds", type=int, default=3)
    ap.add_argument("--block-parallel", type=int, default=6)
    ap.add_argument("--no-thinking", action="store_true", default=os.environ.get("OLA_NO_THINKING") == "1",
                    help="agents answer without a thinking phase (also: OLA_NO_THINKING=1)")
    ap.add_argument("--debugger-thinking", choices=["on", "off"], default=None,
                    help="the debugger agent (diagnosis of a block that costs performance) thinks before it answers, whatever the other "
                         "agents do (default: as the other agents; also OLA_DEBUGGER_THINKING=1 / 0)")
    ap.add_argument("--block-attempts", type=int, default=2, help="agent runs per block before the scripted fallback")
    ap.add_argument("--block-minutes", type=float, default=0, help="time budget of one block run; 0 = none. When it is used up the block goes to "
                                                                    "sign-off as it is (and to the next attempt or the fallback if it is not clean)")
    ap.add_argument("--resume", nargs="?", const="latest", default=None,
                    help="take the partition and the finished clean blocks from the latest earlier run of each design (or from the given run folder)")
    ap.add_argument("--digital", action="store_true",
                    help="with --resume (without --repartition): keep the partition and the block layouts of the earlier run, and let the agents "
                         "decide which sub-circuits are built as synthesized standard-cell blocks (yosys + OpenROAD); only what changes is laid out again")
    ap.add_argument("--repartition", action="store_true",
                    help="with --resume: run the architecture stage again (today's default partition as the start); blocks that stay the same are reused")
    ap.add_argument("--no-postsim", action="store_true", help="skip the post-route stage (parasitic extraction + simulation against the schematic)")
    ap.add_argument("--no-postsim-in-rules", action="store_true",
                    help="post-route simulation only once at the end, not inside the top-routing rule check (saves one to three minutes per check)")
    ap.add_argument("--postsim-rc", choices=("off", "quick", "full"), default="quick",
                    help="post-route stage, R+C netlist at sign-off: quick = lock point only (default), full = the whole bench, off")
    ap.add_argument("--block-debug-rounds", type=int, default=1,
                    help="times a block is laid out again with a debugger ticket when its module-level simulation (the block extracted, the rest "
                         "schematic) misses RT-19; 0 = measure only")
    ap.add_argument("--debug-rounds", type=int, default=1,
                    help="debugger rounds after sign-off: when the whole design misses PS-01 the block that costs most is reopened and the top "
                         "level runs again; 0 = none")
    ap.add_argument("--area-rounds", type=int, default=1,
                    help="after sign-off, when less than 85 %% of the outline is occupied by blocks, the top-level floorplan gets an area ticket "
                         "and is done again (kept only if clean, smaller and not slower); 0 = none")
    ap.add_argument("--area-blind", action="store_true",
                    help="do the area round also when the post-layout simulation gives no number on the layout (the circuit does not "
                         "work after layout, or the bench fails on it). By default that round is then skipped: a smaller layout could be "
                         "compared with nothing. With this flag its result is recorded with performance_checked = false")
    ap.add_argument("--balance", action="store_true",
                    help="balance of matched nets in the blocks: dummies against supply diffusion, rules PL-11 / RT-21 (same as OLA_BALANCE=1)")
    ap.add_argument("--model-free", action="store_true",
                    help="allow the parts that work without a model: the layout strategies of the debugger and the fallbacks for a block the "
                         "agents do not finish (default router on their placement, scripted policy). Default: off, every layout is the agents'")
    LM.add_cli(ap)
    RF.add_cli(ap)
    a = ap.parse_args()
    if getattr(a, "balance", False):                      # before any design or state is created
        C.BALANCE = True
    if LM.apply_cli(a):                                   # hosted API: one endpoint, no server to wait for; prove key and model first
        bases = [C.API_BASE]
        err = LM.check()
        if err:
            sys.exit(f"the API does not accept the key or the model '{C.MODEL_NAME}': {err}")
    else:
        bases = [f"http://127.0.0.1:{p}/v1" for p in a.servers.split(",")]
        for b in bases:
            if not up(b):
                sys.exit(f"model server {b} did not come up")
    with ThreadPoolExecutor(len(a.designs)) as ex:
        list(ex.map(lambda t: one(t[0], t[1], bases, a), enumerate(a.designs)))
