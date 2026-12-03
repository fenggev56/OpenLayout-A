#!/usr/bin/env python3
"""The router of 2026-12-01 against the router before it, on the SAME placements and without a model: for every finished run
given, the placement of its signed-off layout is kept, every wire is removed, and the engine's own routing sequence runs twice
(auto_route for every net, complete_routing, match_length for the matched pairs, trim_wires, then the engine steps of the
optimisation round): once with the switches OLA_ROUTE_OVER_OWN / OLA_SHORTEN_NETS off (a net never over matched devices, no
shortening) and once with them on. Each result is signed off (DRC, LVS, extraction, post-layout simulation).

  source env.sh; $OLA_PY scripts/reroute_eval.py --out <file.json> <design>=<run dir> ...

It measures the router alone: what the agents do with the new freedom is a different question (the model runs)."""
import argparse, json, os, shutil, sys, time
os.environ["OLA_BALANCE"] = "1"
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
from ola import config as C, workflow as W, metrics as M, tools as TL


def brief(r, so):
    fin = ((so.get("metrics") or {}).get("routing") or {}).get("final") or {}
    m = (so.get("metrics") or {}).get("routing") or {}
    nets = m.get("nets") or {}
    rules = {x["id"]: x["status"] for x in ((so.get("rules") or {}).get("routing") or []) if isinstance(x, dict)}
    return {"clean": so.get("clean"), "drc": [(so.get("drc_magic") or {}).get("count"), (so.get("drc_klayout") or {}).get("count")],
            "lvs": (so.get("lvs") or {}).get("result"), "area_um2": fin.get("area_um2"), "outline_um": [fin.get("width_um"), fin.get("height_um")],
            "wire_um": round(sum(v.get("total_length_um") or 0 for v in nets.values()), 1),
            "net_um": {n: round(v.get("total_length_um") or 0, 1) for n, v in nets.items() if (v.get("total_length_um") or 0) > 0},
            "own_metal_over_matched_um2": m.get("own_metal_over_matched_area_um2"), "other_metal_over_matched_um2": m.get("metal_over_matched_area_um2"),
            "unequal_cover": m.get("unequal_cover_of_matched_devices"), "hard_rules_failing": sorted(k for k, v in rules.items() if v == "FAIL"),
            "soft_warnings": sorted(k for k, v in rules.items() if v == "WARN"),
            "targets_lost": [t["metric"] for t in ((so.get("targets") or {}).get("lost_after_layout") or [])], "postsim": (so.get("postsim") or {}).get("views")}


def one(design, base, new):
    C.ROUTE_OVER_OWN = C.SHORTEN_NETS = bool(new)
    base = base if os.path.isabs(base) else os.path.join(ROOT, base)
    out = os.path.join(C.RUNS_DIR, "_scripted", "reroute_eval", f"{design}_{os.path.basename(base)}_{'new' if new else 'old'}")
    shutil.rmtree(out, ignore_errors=True)
    W.run_episode = lambda *a, **k: ({"steps": 0, "ended": "no worker in this evaluation", "final": None}, None)
    r = W.Run(design, run_dir=out, cfg={"routing_move_rounds": 1, "compaction_rounds": 0, "target_rounds": 0, "area_rounds": 0})
    r.resume_from_signoff(base)
    r.set_stage("routing")
    tb = r.tb
    t0 = time.time()
    log = {}
    with tb.lock:
        tb.call(TL.WORKER, "clear_routes", {"straps": True})
        a = tb.call(TL.WORKER, "auto_route", {})
        log["auto_route"] = {k: a.get(k) for k in ("mirrored_pairs_over_their_component", "still_open_nets", "failed")}
        c = tb.call(TL.WORKER, "complete_routing", {})
        log["complete_routing_failed"] = c.get("failed")
        for x, y in r.design.matched_net_pairs():
            tb.call(TL.WORKER, "match_length", {"net_a": x, "net_b": y})
        tb.call(TL.WORKER, "trim_wires", {})
    mv = r.routing_moves()
    log["pull_in"] = (mv.get("wires_pulled_in_by_the_engine") or {}).get("kept")
    sh = mv.get("nets_shortened_by_the_engine") or {}
    log["shortened"] = [x for t in (sh.get("tries") or [])[-1:] if t.get("kept") for x in t.get("shortened", [])]
    r.record["stages"]["routing"] = {"placement_moves": mv}
    so = r.signoff()
    return {"run": os.path.relpath(out, ROOT), **brief(r, so), "log": log, "seconds": round(time.time() - t0, 1)}


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("runs", nargs="+", help="design=run_dir")
    ap.add_argument("--out", required=True)
    a = ap.parse_args()
    res = []
    for x in a.runs:
        d, rd = x.split("=", 1)
        row = {"design": d, "base_run": rd}
        for new in (False, True):
            try:
                row["new" if new else "old"] = one(d, rd, new)
            except Exception as e:
                row["new" if new else "old"] = {"error": repr(e)[:400]}
            v = row["new" if new else "old"]
            print(f"{d} {os.path.basename(rd)} {'NEW' if new else 'OLD'}: area {v.get('area_um2')} um2, wire {v.get('wire_um')} um, clean {v.get('clean')}, "
                  f"hard {v.get('hard_rules_failing')}, over own {v.get('own_metal_over_matched_um2')}, {v.get('error', '')}", flush=True)
        res.append(row)
        os.makedirs(os.path.dirname(os.path.abspath(a.out)), exist_ok=True)
        json.dump(res, open(a.out, "w"), indent=1, default=str)
