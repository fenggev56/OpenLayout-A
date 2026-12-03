#!/usr/bin/env python3
"""Run OpenLayout-A on one or more designs.

  source env.sh
  python run.py cm_n_1to1 [dp_n_abba ota_5t ...] [--no-thinking] [--rounds 5] [--stages analysis,floorplan]
  python run.py opamp_miller --refine floorplan=2,placement=1,routing=2      (refinement rounds after each stage passes)
Several designs run in parallel threads against the same vLLM server.
"""
import argparse, json, os, sys, traceback
from concurrent.futures import ThreadPoolExecutor

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from ola.workflow import Run


def one(name, args):
    from ola import refine as RF
    cfg = {"thinking": not args.no_thinking, "max_rounds": args.rounds, "parallel_placement": args.parallel,
           "refine": RF.parse_budget(args.refine), "refine_steps": args.refine_steps or None, "refine_patience": args.refine_patience}
    try:
        cfg = {**cfg, "model_free_fallback": bool(getattr(args, "model_free", False)), "target_rounds": int(getattr(args, "target_rounds", 1)),
               "area_rounds": int(getattr(args, "area_rounds", 1))}
        if getattr(args, "debugger_thinking", None) in ("on", "off"):
            cfg["debugger_thinking"] = args.debugger_thinking == "on"
        r = Run(name, cfg=cfg)
        if getattr(args, "debug_from", None):                # only the debugger's rounds, on the layout of a finished run
            print(f"[{name}] run dir {r.run_dir} (debugger rounds on {args.debug_from})", flush=True)
            rec = r.run_debug_only(args.debug_from)
            so = rec.get("signoff", {})
            pf = (rec.get("stages") or {}).get("performance") or {}
            print(f"[{name}] done: Magic DRC {so.get('drc_magic', {}).get('count')}, KLayout DRC {so.get('drc_klayout', {}).get('count')}, "
                  f"LVS {so.get('lvs', {}).get('result')}, degraded metrics {pf.get('degraded')}, {rec.get('wall_clock_s')} s -> {r.run_dir}/report.md", flush=True)
            return rec["run_dir"]
        if args.resume_floorplan:
            r.resume_after_floorplan(args.resume_floorplan)
        if getattr(args, "resume_routing", None):
            r.resume_in_routing(args.resume_routing)
        print(f"[{name}] run dir {r.run_dir}", flush=True)
        rec = r.run()
        so = rec.get("signoff", {})
        print(f"[{name}] done: Magic DRC {so.get('drc_magic', {}).get('count')}, KLayout DRC {so.get('drc_klayout', {}).get('count')}, "
              f"LVS {so.get('lvs', {}).get('result')}, targets lost after layout {[t['metric'] for t in (so.get('targets') or {}).get('lost_after_layout') or []]}, "
              f"{rec.get('wall_clock_s')} s -> {r.run_dir}/report.md", flush=True)
        return rec["run_dir"]
    except Exception:
        traceback.print_exc()
        return None


def wait_for_server(timeout=900):
    """Block until the model server answers (it needs about 3 minutes to load). Returns False if it never does."""
    import time, urllib.request
    from ola import config as C
    url, t0, told = C.API_BASE.rstrip("/") + "/models", time.time(), False
    while time.time() - t0 < timeout:
        try:
            urllib.request.urlopen(url, timeout=5).read()
            return True
        except Exception:
            if not told:
                print(f"waiting for the model server at {C.API_BASE} (start it with: serve/start_vllm.sh 0 8111 &) ...", flush=True)
                told = True
            time.sleep(5)
    return False


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("designs", nargs="+")
    ap.add_argument("--no-thinking", action="store_true", default=os.environ.get("OLA_NO_THINKING") == "1",
                    help="agents answer without a thinking phase (also: OLA_NO_THINKING=1)")
    ap.add_argument("--balance", action="store_true",
                    help="balance of matched nets: dummies against supply diffusion, rules PL-11 / RT-21, lost targets fail RT-16, and a target "
                         "round after sign-off (same as OLA_BALANCE=1)")
    ap.add_argument("--resume-routing", metavar="RUN_DIR", help="go on with the routing of this run from the wires it had drawn (one design only)")
    ap.add_argument("--trace", action="store_true", help="save a picture after every call that changes the layout (<run>/trace/); "
                                                         "scripts/trace_html.py then writes the whole run as one HTML page")
    ap.add_argument("--area-rounds", type=int, default=1, help="with --balance: rounds in which a clean cell whose routed outline is less than "
                                                              "60 %% occupied is laid out again (kept only if smaller and no worse)")
    ap.add_argument("--target-rounds", type=int, default=1, help="with --balance: rounds in which a clean cell that loses targets is laid out again")
    ap.add_argument("--debugger-thinking", choices=["on", "off"], default=None,
                    help="the debugger agent (performance after layout) thinks before it answers, whatever the other agents do "
                         "(default: as the other agents; also OLA_DEBUGGER_THINKING=1 / 0)")
    ap.add_argument("--debug-from", metavar="RUN_DIR",
                    help="with --balance: take the finished layout of this run and do only the debugger's rounds on it (one design only); "
                         "the result is a run folder of its own, the earlier run is not changed")
    ap.add_argument("--model-free", action="store_true", help="allow the rule-based completion of a floorplan the agents left incomplete (default: off)")
    ap.add_argument("--rounds", type=int, default=5)
    ap.add_argument("--parallel", type=int, default=4,
                    help="components placed at the same time after the floorplan is approved (1 = one at a time)")
    ap.add_argument("--resume-floorplan", metavar="RUN_DIR", help="take analysis and floorplan from this finished or stopped run (one design only)")
    from ola import llm as LM, config as C
    LM.add_cli(ap)
    from ola import refine as RF
    RF.add_cli(ap)
    a = ap.parse_args()
    if getattr(a, "balance", False):                      # before any design or state is created
        C.BALANCE = True
    if getattr(a, "trace", False):
        C.TRACE = True
    if LM.apply_cli(a):                                   # hosted API: prove key and model before anything runs
        err = LM.check()
        if err:
            sys.exit(f"the API does not accept the key or the model '{C.MODEL_NAME}': {err}")
    elif not wait_for_server():
        sys.exit("the model server did not come up; nothing was run")
    with ThreadPoolExecutor(len(a.designs)) as ex:
        dirs = list(ex.map(lambda n: one(n, a), a.designs))
    print(json.dumps(dirs))
    if C.PROVIDER != "local":
        print(json.dumps(LM.status()))
