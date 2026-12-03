#!/usr/bin/env python3
"""The debugger on a finished PLL run: measure every block, write the tickets, and (on request) lay out the ticketed block again.

  $OLA_PY scripts/pll_debug.py <run folder>                       triage only, no model: results in runs/_triage/<design>/<run>/
  $OLA_PY scripts/pll_debug.py <run folder> --reopen [--top]      a new run that takes over every block of <run>, reopens the block(s)
          [--servers 8111 | --provider openai --model ...]        over the limit with their ticket (agents), and with --top goes on to the
          [--block-minutes 45] [--block-debug-rounds 1]           top-level floorplan, routing and sign-off

Triage: each block is extracted (C and R+C) and simulated inside the schematic of the whole design (RT-19); the parasitics of its
feedback-loop nets (capacitance to ground, coupling, resistance) and the routed length against the box around the pins decide the
cause and the stage that owns it. The whole design's sign-off result (the repaired one in runs/_resignoff/ when there is one)
adds the top-level and the tool tickets.
"""
import argparse, json, os, sys, time
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
from concurrent.futures import ThreadPoolExecutor
from ola import config as C, design as D, debug as DBG, llm as LM, refine as RF


def triage(run, out):
    rec = json.load(open(os.path.join(run, "run_record.json")))
    name = rec["design"]
    B = json.load(open(os.path.join(run, "blocks.json")))
    os.makedirs(out, exist_ok=True)
    dz = {k: D.Design(sp["design_name"], sp["design"]) for k, sp in B.items()}

    def one(k):
        try:
            return k, DBG.measure_block(name, B[k], dz[k], json.load(open(os.path.join(run, "blocks", k, "layout_state.json"))), os.path.join(out, "blocks", k), out)
        except Exception as e:
            return k, {"error": repr(e)[:300]}
    with ThreadPoolExecutor(6) as ex:
        meas = dict(ex.map(one, B))
    fix = os.path.join(C.RUNS_DIR, "_resignoff", name, os.path.basename(run), "signoff", "signoff.json")
    sim = (json.load(open(fix)) if os.path.exists(fix) else rec.get("signoff", {})).get("postsim")
    tickets = DBG.top_tickets(name, {k: m for k, m in meas.items() if "error" not in m}, sim, designs=dz)
    json.dump(tickets, open(os.path.join(out, "tickets.json"), "w"), indent=1, default=str)
    view = "rc" if sim and sim["views"].get("rc", {}).get("f_out_Hz") else "pex"
    full = ((sim or {}).get("compare") or {}).get(view, {}).get("change_pct", {}).get("f_out_Hz")
    L = [f"# Debugger triage of `{os.path.relpath(run, ROOT)}` ({name}, model {rec.get('model')})", "",
         f"The whole design: output frequency {full} % against the schematic ({'extracted R+C' if view == 'rc' else 'extracted C'}"
         + (", repaired dummies" if os.path.exists(fix) else "") + ").", "",
         "| Block | This block alone (R+C when available) | by view | Feedback-loop nets: wire / device C | Supply path (Ohm, max) | Ticket |", "|---|---|---|---|---|---|"]
    tk = {t["owner"]["block"]: t for t in tickets if t["owner"]["level"] == "block"}
    for k, m in sorted(meas.items(), key=lambda kv: -abs(DBG.gap(kv[1]) or 0)):
        if "error" in m:
            L.append(f"| `{k}` | failed: {m['error'][:80]} | | | | |")
            continue
        b = DBG.brief(m)
        lp = (m.get("RT-18") or {}).get("feedback_loop_nets") or {}
        t = tk.get(k)
        L.append(f"| `{k}` | {'not exercised by the bench' if b['exercised'] is False else str(b['f_out_change_pct']) + ' %'} | {b['change_pct_by_view'] or '-'} | "
                 f"{(str(round(lp['wire_C_fF'] / lp['device_C_fF'], 2)) + ' (' + str(lp['count']) + ' nets)') if lp.get('device_C_fF') else '-'} | "
                 f"{b['supply_paths_ohm'] or '-'} | {('reopen at the ' + t['owner']['stage'] + ': ' + ', '.join(c['cause'] for c in t['causes'])) if t else '-'} |")
    for t in tickets:
        L += ["", f"## Ticket {t['id']}: {t['owner']['level']} {t['owner']['block'] or ''}".rstrip(), "", f"Evidence: {json.dumps(t['evidence'])}. Expected gain: {t['expected_gain']}.", ""]
        L += [f"- **{c['cause']}**: {c['what']}" for c in t["causes"]]
        L += ["", "Instruction:"] + [f"{i + 1}. {x}" for i, x in enumerate(t["instruction"])]
    open(os.path.join(out, "triage.md"), "w").write("\n".join(L) + "\n")
    print("\n".join(L[:9 + len(meas)]))
    print(f"\n{len(tickets)} ticket(s) -> {os.path.join(out, 'triage.md')}")
    return tickets


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("run")
    ap.add_argument("--reopen", action="store_true")
    ap.add_argument("--strategies", action="store_true", help="no model: build and measure the model-free recipes (ola/strategies.py) for every ticketed block")
    ap.add_argument("--top", action="store_true")
    ap.add_argument("--servers", default="8111")
    ap.add_argument("--block-minutes", type=float, default=0)
    ap.add_argument("--block-debug-rounds", type=int, default=1)
    ap.add_argument("--rounds", type=int, default=3)
    LM.add_cli(ap)
    RF.add_cli(ap)
    a = ap.parse_args()
    run = os.path.abspath(a.run.rstrip("/"))
    name = json.load(open(os.path.join(run, "run_record.json")))["design"]
    if not a.reopen:
        out = os.path.join(C.RUNS_DIR, "_triage", name, os.path.basename(run))
        tickets = triage(run, out)
        if a.strategies:
            from ola import strategies as ST
            B = json.load(open(os.path.join(run, "blocks.json")))
            res = {}
            for t in tickets:
                k = t["owner"]["block"]
                if t["owner"]["level"] != "block":
                    continue
                d = D.Design(B[k]["design_name"], B[k]["design"])
                m0 = json.load(open(os.path.join(out, "blocks", k, "measure.json")))
                sr = ST.improve(name, B[k], d, m0, os.path.join(out, "strategies", k), out)
                res[k] = {"before_pct": sr["before_pct"], "taken": sr["best"], "after_pct": DBG.gap(sr["meas"]) if sr["best"] else None, "tried": sr["tried"]}
                print(f"\nblock {k}: alone {sr['before_pct']} % before")
                for x in sr["tried"]:
                    print("   ", {q: x.get(q) for q in ("strategy", "cells", "magic_drc", "klayout_drc", "lvs", "pins_reachable", "f_out_change_pct", "size_um", "skipped", "error") if x.get(q) is not None})
                print(f"    taken: {sr['best']}" + (f" ({DBG.gap(sr['meas'])} %)" if sr["best"] else " (none beats the layout in place by more than 2 points)"))
            json.dump(res, open(os.path.join(out, "strategies.json"), "w"), indent=1, default=str)
        return
    from ola.pllflow import PllRun, write_report
    bases = [C.API_BASE] if LM.apply_cli(a) else [f"http://127.0.0.1:{p}/v1" for p in a.servers.split(",")]
    r = PllRun(name, cfg={"api_bases": bases, "max_rounds": a.rounds, "block_debug_rounds": a.block_debug_rounds, "debug_rounds": 0,
                          "refine": RF.parse_budget(a.refine), "refine_steps": a.refine_steps or None, "refine_patience": a.refine_patience,
                          "block_time_limit_s": a.block_minutes * 60 if a.block_minutes else None})
    r.resume(run)
    print(f"[{name}] run dir {r.run_dir} (blocks taken over from {run})", flush=True)
    t0 = time.time()
    try:
        rec = r.blocks()
        for k, v in rec["blocks"].items():
            for d in v.get("debug") or []:
                print(f"[{name}] block {k}: reopened at the {d.get('reopened_at')} ({', '.join(d.get('causes') or [])}): alone {d.get('gap_before_pct')} % -> "
                      f"{d.get('gap_after_pct')} %, clean {d.get('clean')}, {'KEPT' if d.get('accepted') else 'not kept'}, {d.get('seconds')} s, "
                      f"{d.get('tokens')} tokens" + (f", error {d['error']}" if d.get("error") else ""), flush=True)
        kept = [k for k, v in rec["blocks"].items() if any(d.get("accepted") for d in v.get("debug") or [])]
        if a.top and not kept:
            print(f"[{name}] no reopened block was kept: the top level of {run} stays as it is", flush=True)
        if a.top and kept:
            r.top_floorplan()
            r.top_routing()
            r.signoff()
    finally:
        r.record["llm"] = LM.status()
        r.record["wall_clock_s"] = round(time.time() - t0, 1)
        r.save_record()
        try:
            write_report(r.run_dir)
        except Exception as e:
            print("report:", e)
    print(f"[{name}] done in {r.record['wall_clock_s']} s -> {r.run_dir}", flush=True)


if __name__ == "__main__":
    main()
