"""Per-run report (report.md + report.json) from run_record.json."""
import json, os


def _yn(v):
    return "yes" if v else "NO"


def write(run_dir):
    R = json.load(open(os.path.join(run_dir, "run_record.json")))
    so = R.get("signoff", {})
    st = R.get("stages", {})
    stats = R.get("stats", {})
    name = R["design"]
    L = [f"# OpenLayout-A run report: {name}", "", f"Run directory: `{run_dir}`  ", f"Model: `{R.get('model')}`  ",
         f"Wall-clock: {R.get('wall_clock_s', stats.get('wall_clock_s'))} s", ""]
    fin = so.get("metrics", {}).get("routing", {}).get("final", {})
    L += ["## Sign-off", "", "| Check | Result |", "|---|---|",
          f"| Magic DRC | {so.get('drc_magic', {}).get('count')} |",
          f"| KLayout DRC (sky130A_mr.drc) | {so.get('drc_klayout', {}).get('count')} |",
          f"| netgen LVS | {so.get('lvs', {}).get('result')} |",
          f"| Size | {fin.get('width_um')} x {fin.get('height_um')} um = {fin.get('area_um2')} um2, aspect {fin.get('aspect_ratio')}, utilization {fin.get('utilization')} |",
          ""]
    for tool in ("drc_magic", "drc_klayout"):
        for v in so.get(tool, {}).get("violations", [])[:8]:
            L.append(f"- {tool}: {v['rule_id']} x{v['count']}: {v['rule_text']} at {v['locations_um'][:2]}")
    if so.get("lvs") and not so["lvs"].get("match"):
        L += ["", "LVS details:", "```", json.dumps({k: so["lvs"].get(k) for k in ("netgen_messages", "open_nets", "shorts", "unlabelled_pins", "error")}, indent=1), "```"]
    L += ["", "## Stages", "", "| Stage | Passed review | Rounds | Remaining issues (rule IDs) |", "|---|---|---|---|"]
    a = st.get("analysis") or {}                             # None: a run that took the stage over from a layout without a record
    L.append(f"| analysis | submitted: {_yn(a.get('submitted'))} | {a.get('rejections', 0)} rejection(s) | {a.get('remaining_errors')} |")
    fp = st.get("floorplan") or {}
    if fp:
        L.append(f"| floorplan | {_yn(fp.get('passed'))} | {fp.get('n_rounds')} | {[r['id'] for r in fp.get('remaining_issues', [])]} |")
    for cn, r in (st.get("placement") or {}).get("components", {}).items():
        L.append(f"| placement {cn} | {_yn(r.get('passed'))} | {r.get('n_rounds')} | {[x['id'] for x in r.get('remaining_issues', [])]} |")
    rt = st.get("routing") or {}
    if rt:
        L.append(f"| routing | {_yn(rt.get('passed'))} | {rt.get('n_rounds')} | {[r['id'] for r in rt.get('remaining_issues', [])]} |")
    pl = (st.get("placement") or {})
    if pl.get("wall_clock_s") is not None:
        L += ["", f"Placement: {len(pl.get('components', {}))} components, {pl.get('parallel_workers', 1)} worker / reviewer pair(s) at a time; "
              f"{pl['wall_clock_s']} s wall-clock for {pl.get('sum_of_component_seconds')} s of agent work "
              f"(speed-up {pl.get('speedup_vs_one_at_a_time')}x over one at a time)."]
    L += ["", "## Review rounds", ""]

    def rounds(title, r):
        for x in r.get("rounds", []):
            rv = x["review"]
            L.append(f"- **{title} round {x['round']}**: worker {x['worker_steps']} steps ({x['worker_ended']}); gate {x['gate']['gate']} "
                     f"(hard fails {x['gate']['hard_failures']}, warnings {x['gate']['soft_warnings']}); reviewer {rv['verdict']}"
                     f" (first verdict {rv.get('first_verdict')}), {len(rv['issues'])} issue(s).")
            for it in rv["issues"]:
                L.append(f"    - [{it['rule_id']}] {it.get('severity')}: {it.get('object')}: {it.get('problem')} Measured: {it.get('measured')}. Fix: {it.get('fix')}")
    rounds("floorplan", fp)
    for cn, r in (st.get("placement") or {}).get("components", {}).items():
        rounds(f"placement {cn}", r)
    rounds("routing", rt)
    if R.get("fallbacks"):
        L += ["", "## Fallbacks used (deterministic completion, not the agent)", ""] + [f"- {f}" for f in R["fallbacks"]]
    L += ["", "## Layout", ""]
    for cn, m in so.get("metrics", {}).get("components", {}).items():
        L.append(f"- **{cn}** {m['devices']}: rows {m['rows_bottom_to_top']}, rings {m['rings_inner_to_outer']}, size {m['size_um']} um; "
                 f"matching {[{'pair': p['pair'], 'dx': p['centroid_dx_um'], 'dy': p['centroid_dy_um'], 'bowl': p['bowl_uV_per_mV_mm']} for p in m['matched_pairs']]}")
    rm = so.get("metrics", {}).get("routing", {})
    if rm:
        L += ["", "| Net | Type | Connected | Length (um) | Layers | Vias |", "|---|---|---|---|---|---|"]
        for n, v in rm.get("nets", {}).items():
            L.append(f"| {n} | {v['type']} | {_yn(v['connected'])} | {v['length_um']} | {v['length_by_layer_um']} | {v['vias']} |")
        L += ["", f"Matched net pairs (total wire length): {[{k: p.get(k) for k in ('nets', 'total_length_um', 'length_diff_pct')} for p in rm.get('matched_net_pairs', [])]}", "",
              f"Matched net pairs (extracted C): {so.get('extract', {}).get('matched_nets')}", "",
              f"Metal over matched devices: {rm.get('metal_over_matched_area_um2')} um2"]
    ps = so.get("postsim", {})
    if ps.get("views"):
        v = ps["views"]
        cols = [c for c in ("sch", "pex", "rc") if c in v and "error" not in v[c]]
        if cols:
            names = {"sch": "schematic", "pex": "post-layout C", "rc": "post-layout R+C"}
            L += ["", "## Post-layout simulation (ngspice)", "", "| Metric | " + " | ".join(names[c] for c in cols) + " |", "|---|" + "---|" * len(cols)]
            for k in list(v[cols[0]])[:14]:
                L.append(f"| {k} | " + " | ".join(f"{v[c].get(k):.4g}" if isinstance(v[c].get(k), (int, float)) else "-" for c in cols) + " |")
            for c in cols:
                tg = ps.get("targets", {}).get(c) or []
                if tg:
                    L.append("")
                    L.append(f"Targets met, {names[c]}: {sum(t['pass'] for t in tg)}/{len(tg)}"
                             + ("" if all(t["pass"] for t in tg) else " (fails: " + ", ".join(f"{t['metric']} {t['value']:.4g} vs {t['target']}" for t in tg if not t["pass"]) + ")"))
    L += ["", "## Rule status at sign-off", ""]
    for stage, res in so.get("rules", {}).items():
        if isinstance(res, list):
            L.append(f"- {stage}: FAIL {sorted({r['id'] for r in res if r['status'] == 'FAIL'})}, WARN {sorted({r['id'] for r in res if r['status'] == 'WARN'})}")
    L += ["", "## Cost", "", f"- LLM calls: {stats.get('llm_calls')}; tool calls: {stats.get('tool_calls')}; tokens: {stats.get('tokens_total')} "
          f"({json.dumps(stats.get('tokens', {}))})", f"- Tool calls by name: {json.dumps(stats.get('tool_calls_by_name', {}))}", "",
          "## Files", "", "- `signoff/`: GDS, .mag, PNG (layout and floorplan), LVS report, extracted netlists, `signoff.json`, `layout_state.json`",
          "- `transcript.md`, `events.jsonl`, `llm_calls.jsonl`, `tool_calls.jsonl`, `episodes/`, `snapshots/`, `images/`", ""]
    open(os.path.join(run_dir, "report.md"), "w").write("\n".join(L))
    return os.path.join(run_dir, "report.md")
