#!/usr/bin/env python3
"""Summary of the hierarchical PLL runs -> results/PLL.md, results/pll.json, and the layouts in results/layouts/.

  scripts/pll_summary.py [run_dir ...]      default: the latest finished run of every pll_* design made with the local model
  scripts/pll_summary.py --model gpt-6.2-sol   the latest finished runs made with that model
                                               -> results/PLL_gpt-6.2-sol.md, results/pll_gpt-6.2-sol.json, results/layouts/gpt-6.2-sol/
"""
import glob, json, os, shutil, sys
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


MODEL = None                     # None: runs of the local model (records without a provider, or provider "local")


def made_with(d):
    try:
        r = json.load(open(os.path.join(d, "run_record.json")))
    except Exception:
        return False
    return r.get("model") == MODEL if MODEL else r.get("provider") in (None, "local")


def latest(name):
    runs = [d for d in sorted(glob.glob(os.path.join(ROOT, "runs", name, "*")))
            if os.path.exists(os.path.join(d, "signoff", "signoff.json")) and made_with(d)]
    return runs[-1] if runs else None


def block_time(run_dir, rec):
    """Seconds of block work, counting the reused blocks with the time their original run took."""
    return sum((v.get("reused_seconds") or v.get("seconds") or 0) for v in rec.get("stages", {}).get("blocks", {}).get("blocks", {}).values())


def bsec(v):
    """Seconds of work in one block: its agent attempts (also when the layout was reused from an earlier run) or its own time."""
    return sum((a.get("seconds") or 0) for a in (v.get("attempts") or [])) or v.get("reused_seconds") or v.get("seconds") or 0


def wires(run_dir):
    """Wire length of a finished run from its sign-off layout state: between blocks, inside the blocks (every instance), and by layer."""
    f = os.path.join(run_dir, "signoff", "layout_state.json")
    if not os.path.exists(f):
        return None
    st = json.load(open(f))
    ln = lambda w: max(w["rect"][2] - w["rect"][0], w["rect"][3] - w["rect"][1])
    top = [w for w in st["wires"] if not w.get("block")]
    by = {}
    for w in top:
        by[w["layer"]] = round(by.get(w["layer"], 0.0) + ln(w), 1)
    per = {}
    for w in top:
        per[w["net"]] = round(per.get(w["net"], 0.0) + ln(w), 1)
    return {"between_blocks_um": round(sum(ln(w) for w in top)), "inside_blocks_um": round(sum(ln(w) for w in st["wires"] if w.get("block"))),
            "between_blocks_by_layer_um": by, "longest_nets_um": dict(sorted(per.items(), key=lambda kv: -kv[1])[:8])}


def main():
    global MODEL
    if "--model" in sys.argv:
        i = sys.argv.index("--model")
        MODEL = sys.argv[i + 1]
        del sys.argv[i:i + 2]
    tag = f"_{MODEL}" if MODEL else ""
    runs = sys.argv[1:] or [r for r in (latest(os.path.basename(d)) for d in sorted(glob.glob(os.path.join(ROOT, "designs", "pll_*")))) if r]
    out, L = {}, ["# PLL layouts by the hierarchical agent flow" + (f" ({MODEL})" if MODEL else ""), "",
                  "One run per design. `Blocks by agents` counts block layouts whose agent run ended DRC / LVS clean with all pins reachable; the others",
                  "were built by the scripted fallback. Block work is summed over all block attempts, including those of earlier runs whose finished",
                  "blocks the final run reused (`--resume`); blocks ran several at a time, so the wall-clock was shorter than the sum.", "",
                  "| Design | Devices | Magic / KLayout DRC | LVS (flat, whole PLL) | Area (um2) | Block area / outline | W x H (um) | Device area (um2) | Block layouts (instances) | Blocks by agents | Agents' placement + default routing | Scripted fallback | Stage reviews passed (arch / floorplan / routing) | Minutes: block work summed / wall-clock of the final run |",
                  "|---|---|---|---|---|---|---|---|---|---|---|---|---|---|"]
    for rd in runs:
        rec = json.load(open(os.path.join(rd, "run_record.json")))
        so, st = rec.get("signoff", {}), rec.get("stages", {})
        b = st.get("blocks", {})
        name = rec["design"]
        sz = so.get("size", {})
        reused = rec.get("resumed_from", {}).get("blocks_reused", [])
        mins = f"{round(sum(bsec(v) for v in b.get('blocks', {}).values()) / 60)} / {round((rec.get('wall_clock_s') or 0) / 60)}"
        passed = "/".join("yes" if st.get(s, {}).get("passed") else "NO" for s in ("architecture", "top_floorplan", "top_routing"))
        lv = so.get("lvs", {})
        L.append(f"| `{name}` | {so.get('counts', {}).get('devices')} | {so.get('drc_magic', {}).get('count')} / {so.get('drc_klayout', {}).get('count')} | "
                 f"{'match ' + str(lv.get('devices_layout_vs_schematic')) if lv.get('match') else lv.get('result')} | {sz.get('area_um2')} | "
                 f"{(st.get('top_floorplan', {}).get('metrics') or {}).get('utilization')} | "
                 f"{sz.get('w_um')} x {sz.get('h_um')} | {sz.get('device_area_um2')} | {b.get('n_layouts')} ({b.get('n_instances')}) | "
                 f"{len(b.get('by_agents', []))} | {', '.join(b.get('by_agents_placement_default_routing', [])) or 'none'} | "
                 f"{', '.join(b.get('by_scripted_fallback', [])) or 'none'} | {passed} | {mins} |")
        wl = wires(rd)
        prev = rec.get("resumed_from", {}).get("run_dir")
        wl_prev = wires(prev) if prev else None
        out[name] = {"wires": wl, "wires_previous_run": wl_prev, "previous_run": os.path.relpath(prev, ROOT) if prev else None,
                     "rerouted_blocks": {k: v.get("rerouted") for k, v in b.get("blocks", {}).items() if v.get("rerouted")},
                     "run": os.path.relpath(rd, ROOT), "signoff": {k: so.get(k) for k in ("clean", "size", "counts", "extract", "error")},
                     "drc": [so.get("drc_magic", {}).get("count"), so.get("drc_klayout", {}).get("count")], "lvs": lv.get("result"),
                     "blocks": {k: {x: v.get(x) for x in ("devices", "instances", "built_by", "seconds", "reused_seconds")} | {"attempts": v.get("attempts")}
                                for k, v in b.get("blocks", {}).items()},
                     "stages": {s: {x: st.get(s, {}).get(x) for x in ("passed", "n_rounds", "remaining_issues", "fallback", "seconds")}
                                for s in ("architecture", "top_floorplan", "top_routing")},
                     "rows": st.get("top_floorplan", {}).get("rows"), "tracks": st.get("top_routing", {}).get("tracks"),
                     "resumed_from": rec.get("resumed_from"), "wall_clock_s": rec.get("wall_clock_s"), "block_work_s": round(sum(bsec(v) for v in b.get("blocks", {}).values())),
                     "tokens_top": rec.get("stats", {}).get("tokens_total"),
                     "tokens_blocks": sum((a.get("tokens") or 0) for v in b.get("blocks", {}).values() for a in v.get("attempts", []))}
        out[name]["llm"] = rec.get("llm")
        out[name]["floorplan"] = {k: (st.get("top_floorplan", {}).get("metrics") or {}).get(k) for k in ("utilization", "block_area_um2", "largest_empty_areas", "trial_route")}
        out[name]["floorplans_tried"] = st.get("top_floorplan", {}).get("tried")
        out[name]["model"] = rec.get("model")
        out[name]["postsim"] = so.get("postsim")
        fix = os.path.join(ROOT, "runs", "_resignoff", name, os.path.basename(rd.rstrip("/")), "signoff", "signoff.json")
        if os.path.exists(fix):                                # the same layout with its capacitor dummies repaired (scripts/pll_resignoff.py)
            fx = json.load(open(fix))
            out[name]["postsim_as_made"] = so.get("postsim")
            out[name]["postsim"] = fx["postsim"]
            out[name]["repaired"] = {"folder": os.path.relpath(os.path.dirname(os.path.dirname(fix)), ROOT), "magic_drc": fx["drc_magic"]["count"],
                                     "klayout_drc": fx["drc_klayout"]["count"], "lvs": fx["lvs"].get("result")}
        out[name]["occupied_share_of_outline"] = (st.get("top_floorplan", {}).get("metrics") or {}).get("occupied_share_of_outline")
        dst = os.path.join(ROOT, "results", "layouts", MODEL) if MODEL else os.path.join(ROOT, "results", "layouts")
        os.makedirs(dst, exist_ok=True)
        for f in (f"{name}.png", f"{name}.gds", f"{name}_floorplan.png"):
            if os.path.exists(os.path.join(rd, "signoff", f)):
                shutil.copy(os.path.join(rd, "signoff", f), dst)
            rf = os.path.join(os.path.dirname(fix), f)             # the repaired layout, when there is one, is the one to hand out
            if os.path.exists(fix) and os.path.exists(rf):
                shutil.copy(rf, dst)
    for name, o in out.items():
        ex = o["signoff"].get("extract") or {}
        L += ["", f"## {name}", "", f"Run: `{o['run']}`" + ((f" (resumed from `{os.path.basename(o['resumed_from']['run_dir'])}`: partition and {len(o['resumed_from']['blocks_reused'])} finished blocks)"
                                           if "architecture" in o['resumed_from'].get('taken_over', ['architecture']) else
                                           f" ({len(o['resumed_from']['blocks_reused'])} finished blocks reused from `{os.path.basename(o['resumed_from']['run_dir'])}`; the architecture stage ran again)")
                                          if o.get("resumed_from") else "") + ".",
              f"Tokens: {o['tokens_top']} at the top level, {o['tokens_blocks']} in the block runs."
              + (f" Whole run on {o['llm']['model']}: {o['llm']['calls']} calls, {o['llm']['input']} input tokens ({o['llm']['cached']} of them cached), "
                 f"{o['llm']['output']} output tokens." + (" The token budget was used up." if o['llm'].get('budget_used_up') else "")
                 if (o.get('llm') or {}).get('provider') not in (None, 'local') else ""), "",
              f"Rows, bottom to top: {o['rows']}", "", f"Channel tracks, bottom to top: {o['tracks']}", "",
              "| Stage | Passed | Rounds | Remaining rule issues | Fallback |", "|---|---|---|---|---|"]
        for s, v in o["stages"].items():
            L.append(f"| {s} | {'yes' if v['passed'] else 'NO'} | {v['n_rounds']} | {[i['id'] for i in (v['remaining_issues'] or [])]} | {json.dumps(v['fallback']) if v.get('fallback') else ''} |")
        L += ["", "| Block layout | Devices | Instances | Built by | Attempts: clean, DRC Magic/KLayout, LVS, review passed (floorplan/placement/routing) | Minutes |", "|---|---|---|---|---|---|"]
        for k, v in o["blocks"].items():
            at = "; ".join((f"{'clean' if a.get('clean') else 'NOT clean'}{'' if a.get('pins_reachable', True) else ', pins not reachable'}, {a.get('magic_drc')}/{a.get('klayout_drc')}, "
                            f"{'match' if 'uniquely' in str(a.get('lvs')) else a.get('lvs')}, {'/'.join('yes' if (a.get('passed') or {}).get(s) else 'no' for s in ('floorplan', 'placement', 'routing'))}")
                           if "error" not in a else "error: " + a["error"][:60] for a in (v["attempts"] or []))
            L.append(f"| `{k}` | {v['devices']} | {len(v['instances'])} | {v['built_by']} | {at} | {round(bsec(v) / 60, 1)} |")
        w, wp = o.get("wires"), o.get("wires_previous_run")
        if w:
            L += ["", f"Wire length: {w['between_blocks_um']} um between blocks ({w['between_blocks_by_layer_um']}), {w['inside_blocks_um']} um inside the blocks."
                  + (f" Previous run `{o['previous_run']}`: {wp['between_blocks_um']} um between blocks, {wp['inside_blocks_um']} um inside." if wp else ""),
                  "", f"Longest nets between blocks (um): {w['longest_nets_um']}"]
        rr = o.get("rerouted_blocks") or {}
        if rr:
            L += ["", "Blocks re-routed by the harness with the agents' net order (`scripts/reroute_blocks.py`): " +
                  ", ".join(f"`{k}` {v['old_wire_um']} -> {v['new_wire_um']} um" for k, v in rr.items() if v.get("adopted")) +
                  ". Kept as they were: " + (", ".join(f"`{k}`" for k, v in rr.items() if not v.get("adopted")) or "none") + "."]
        if ex:
            L += ["", f"Extracted capacitance of the sensitive nets (fF, including the devices on them): {ex.get('sensitive_net_C_fF')}", "",
                  "| Matched net pair | C (fF) | Difference |", "|---|---|---|"]
            L += [f"| {p['nets'][0]} / {p['nets'][1]} | {p['C_fF'][0]} / {p['C_fF'][1]} | {p['diff_pct']} % |" for p in ex.get("matched_net_pairs", [])]
        if o.get("postsim"):
            sys.path.insert(0, ROOT)
            from ola import pllsim as PS
            L += ["", "Post-route simulation:", ""] + PS.table(o["postsim"])
    # one table for all designs: what the layout does to the circuit
    P = ["", "## Post-route simulation (extracted layout against the schematic, same bench)", "",
         "Open loop: control pins held at their lock voltage, reference input low. `scripts/pll_postsim.py <run>` adds it to a finished run. "
         "The schematic has drain / source areas. Where a design has a repaired layout (the same placement and wires with the capacitor "
         "dummies no longer a load, `scripts/pll_resignoff.py`, folder `runs/_resignoff/`), the numbers are the repaired layout's; "
         "what the loss consists of, and the layouts as the runs made them: `results/PLL_postroute_debug.md`.", "",
         "| Design | Output frequency: schematic | Post-layout (extracted C) | Change | With R+C | Change | Tuning slope change | Power change | Divide ratio after layout | Share of the outline really occupied |",
         "|---|---|---|---|---|---|---|---|---|---|"]
    for name, o in out.items():
        sim = o.get("postsim")
        if not sim or "error" in sim["views"].get("pex", {"error": 1}) or "error" in sim["views"].get("sch", {"error": 1}):
            P.append(f"| `{name}` | not simulated | | | | | | | | {o.get('occupied_share_of_outline')} |")
            continue
        sch, post, cp = sim["views"]["sch"], sim["views"]["pex"], sim["compare"]["pex"]
        ch = cp.get("change_pct", {})
        kv = ", ".join(f"{k.split('_')[1]} {v} %" for k, v in ch.items() if k.startswith("kvco"))
        dr = cp.get("divide_ratio")
        rcv = sim["views"].get("rc") or {}
        rcc = sim["compare"].get("rc", {}).get("change_pct", {})
        rct = (f"{rcv['f_out_Hz'] / 1e6:.1f} MHz | {rcc.get('f_out_Hz')} %" if rcv.get("f_out_Hz") else ("failed | -" if rcv else "not run | -"))
        P.append(f"| `{name}` | {sch['f_out_Hz'] / 1e6:.1f} MHz | {(post.get('f_out_Hz') or 0) / 1e6:.1f} MHz | {ch.get('f_out_Hz')} % | {rct} | {kv} | {ch.get('power_W')} % | "
                 f"{(str(dr['post_layout']) + (' (same)' if dr['same'] else ' (DIFFERENT)')) if dr else 'not a pin'} | {o.get('occupied_share_of_outline')} |")
    k = next(i for i, l in enumerate(L) if l.startswith("## "))
    L[k:k] = P[1:] + [""]
    os.makedirs(os.path.join(ROOT, "results"), exist_ok=True)
    open(os.path.join(ROOT, "results", f"PLL{tag}.md"), "w").write("\n".join(L) + "\n")
    json.dump(out, open(os.path.join(ROOT, "results", f"pll{tag}.json"), "w"), indent=1, default=str)
    print("\n".join(L[:9 + len(runs)] + P))


if __name__ == "__main__":
    main()
