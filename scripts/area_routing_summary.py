#!/usr/bin/env python3
"""The summary page of the evaluation of the compaction step and the routing optimisation round (2026-11-30):
results/debug/Area_routing_opti/index.html, from the result files scripts/eval_area_routing_report.sh and
scripts/pull_in_eval.py wrote there. Pictures are embedded; needs PIL (the system python3)."""
import base64, html, io, json, os
from PIL import Image
Image.MAX_IMAGE_PIXELS = None
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
D = os.path.join(ROOT, "results", "debug", "Area_routing_opti")
E = html.escape
A = json.load(open(os.path.join(D, "eval_area_routing.json")))
S = json.load(open(os.path.join(D, "eval_same_floorplan.json")))
P = json.load(open(os.path.join(D, "pull_in_on_finished_layouts.json")))


def opt(name):
    p = os.path.join(D, name)
    return json.load(open(p)) if os.path.exists(p) else None


# section 5 (2026-12-01): the same steps on the local model; files of scripts/eval_qwen9b_newsystem_report.sh
Q, PS, QP = opt("eval_qwen9b_cells.json"), opt("pull_in_sides_on_finished_layouts.json"), opt("eval_qwen9b_pll.json")
# section 6 (2026-12-01): deepseek-flash with thinking on; files of scripts/eval_think_report.sh and scripts/pull_in_eval.py
T, TN = opt("eval_think.json"), opt("pull_in_sides_on_nothink_final.json")
# section 7 (2026-12-01): routing over a component's own devices; files of scripts/reroute_eval.py and scripts/eval_routeopt_report.sh
RO, RD, RQ = opt("reroute_old_vs_new.json"), opt("eval_routeopt_deepseek.json"), opt("eval_routeopt_qwen9b.json")


def img(path, cap, px=620):
    if not os.path.exists(path):
        return ""
    im = Image.open(path).convert("RGB")
    k = px / max(im.size)
    if k < 1:
        im = im.resize((round(im.size[0] * k), round(im.size[1] * k)), Image.LANCZOS)
    b = io.BytesIO()
    im.save(b, "PNG", optimize=True)
    return f'<figure><img src="data:image/png;base64,{base64.b64encode(b.getvalue()).decode()}" alt="{E(cap)}"><figcaption>{E(cap)}</figcaption></figure>'


def hms(s):
    s = int(round(s or 0))
    return f"{s // 3600}:{s % 3600 // 60:02d}:{s % 60:02d}"


def pct(a, b):
    return "-" if not a or not b else f"{100 * (b / a - 1):+.1f} %"


def num(v):
    if v is None:
        return "-"
    if isinstance(v, (int, float)):
        return f"{v:,.4g}" if abs(v) < 1000 else f"{v:,.0f}"
    return E(str(v))


def sim_table(sets, most=14):
    """sets: [(label, info)] -> one table: metric, schematic, then extracted R+C of every set."""
    rows = {}
    for lab, i in sets:
        has_rc = any(len(r) > 5 and r[4] is not None for r in i.get("sim") or [])      # a run with an R+C view: a metric it could not
        for r in i.get("sim") or []:                                                   # measure there is shown as "-", never as the C value
            rows.setdefault(r[0], {"sch": r[1]})[lab] = ((r[4], r[5]) if len(r) > 5 else (None, None)) if has_rc else (r[2], r[3])
    H = ['<table><tr><th>Metric</th><th>Schematic</th>' + "".join(f"<th>{E(l)}: extracted R+C (change)</th>" for l, _ in sets) + "</tr>"]
    for m, v in list(rows.items())[:most]:
        H.append(f"<tr><td><code>{E(m)}</code></td><td>{num(v['sch'])}</td>" + "".join(
            f"<td>{num(v[l][0])} ({v[l][1]:+.1f} %)</td>" if l in v and isinstance(v[l][1], (int, float)) else
            ("<td>not measurable</td>" if l in v and v[l][0] is None else "<td>-</td>") for l, _ in sets) + "</tr>")
    return "\n".join(H) + "</table>"


def record(run):
    p = os.path.join(ROOT, run, "run_record.json")
    return json.load(open(p)) if os.path.exists(p) else {}


def qwen_section():
    """Section 5: opamp_miller, ldo_leung2004 and pll_shi2007 on Qwen3.5-9B (thinking off) with the new steps."""
    if not Q:
        return ""
    names = {("opamp_miller", "new"): "Qwen3.5-9B, new steps (12-01)", ("opamp_miller", "previous"): "Qwen3.5-9B, flow without the steps (11-30)",
             ("opamp_miller", "before"): "deepseek-flash, new steps (11-30)", ("ldo_leung2004", "new"): "Qwen3.5-9B, new steps (12-01)",
             ("ldo_leung2004", "previous"): "deepseek-flash, new steps (11-30)"}
    h = ["""<h2>5. The same steps on the local model: Qwen3.5-9B, thinking off (added 2026-12-01)</h2>
<p>The default backbone of this project on local GPUs (vLLM, one server per GPU), agents only. <code>opamp_miller</code> and <code>ldo_leung2004</code> had one GPU each,
<code>pll_shi2007</code> four and then six. Unlike the deepseek-flash runs above, these runs also had the target round and the area round after sign-off switched on.</p>
<h3>5.1 The two cells</h3>
<div class="wrap"><table><tr><th>Design</th><th>Run</th><th>Result</th><th>Outline of the components (occupied)</th><th>Routed outline</th><th>Wire</th><th>Run time</th><th>Tokens</th></tr>"""]
    for row in Q:
        for k in ("new", "previous", "before"):
            n = row.get(k)
            if not n:
                continue
            o = n.get("outline") or {}
            h.append(f"<tr><td><code>{E(row['design'])}</code></td><td>{E(names.get((row['design'], k), k))}<br><code>{E(n['run'])}</code></td>"
                     f"<td>{'clean' if n.get('clean') else 'NOT clean'}: DRC {E(str(n.get('drc')))}, LVS {E(str(n.get('lvs')))}</td>"
                     f"<td>{o.get('components_um2', 0):,.0f} um2 ({round(100 * (o.get('components_utilization') or 0))} %)</td><td>{o.get('routed_um2', 0):,.0f} um2</td>"
                     f"<td>{o.get('wire_um', 0):,.0f} um</td><td>{hms(n.get('wall_s'))}</td><td>{(n.get('tokens') or 0) / 1e6:.1f} M</td></tr>")
    h.append("</table></div>")
    om = (record("runs/opamp_miller/20261201_014554").get("stages", {}).get("routing", {}).get("placement_moves", {}).get("wires_pulled_in_by_the_engine") or {})
    ld = record("runs/ldo_leung2004/20261201_014554").get("stages", {})
    lc = ((ld.get("compaction") or {}).get("rounds") or [{}])[0]
    lm = (((ld.get("routing") or {}).get("placement_moves") or {}).get("rounds") or [{}])[0]
    lt = ((ld.get("target_debug") or {}).get("rounds") or [{}])[0]
    la = ((ld.get("area_debug") or {}).get("rounds") or [{}])[0]
    ot = (om.get("tries") or [{}])[-1]
    side = {(x["design"], x["base_run"]): x for x in (PS or []) if not x.get("error")}
    ls_, os_ = side.get(("ldo_leung2004", "runs/ldo_leung2004/20261201_014554")), side.get(("opamp_miller", "runs/opamp_miller/20261201_014554"))
    h.append(f"""<p>What each new step did in these two runs:</p>
<table><tr><th>Step</th><th><code>opamp_miller</code></th><th><code>ldo_leung2004</code></th></tr>
<tr><td>Compaction after the placement</td><td>No round: the floorplan was {round(100 * Q[0]['new']['outline']['components_utilization'])} % occupied and no single move gave 2 % area or
10 % wire. The search took {Q[0]['new']['compaction']['seconds']:.0f} s.</td>
<td>One worker round, <b>kept</b>: same outline ({lc.get('before', {}).get('area_um2', 0):,.0f} um2), estimated wire {lc.get('before', {}).get('wirelength_estimate_um', 0):.0f} &rarr;
{lc.get('after', {}).get('wirelength_estimate_um', 0):.0f} um ({pct(lc.get('before', {}).get('wirelength_estimate_um'), lc.get('after', {}).get('wirelength_estimate_um'))}),
{lc.get('worker_steps', 0)} calls, {lc.get('seconds', 0):.0f} s. The floorplan before it had not passed its review (FP-17, the pattern of the 1:4:16 mirror).</td></tr>
<tr><td>Wires pulled in by the engine</td><td><b>Kept</b>: {E(', '.join(x['net'] for x in ot.get('pulled_in', [])))} from the band below the components,
routed outline {om.get('before', {}).get('area_um2', 0):,.0f} &rarr; {ot.get('after', {}).get('area_um2', 0):,.0f} um2 ({pct(om.get('before', {}).get('area_um2'), ot.get('after', {}).get('area_um2'))}),
wire {om.get('before', {}).get('wire_um', 0):,.0f} &rarr; {ot.get('after', {}).get('wire_um', 0):,.0f} um, {om.get('seconds', 0):.0f} s.</td>
<td>Did not run: the wires outside the components stood <i>beside</i> them (a band of {lm.get('wires_outside_the_components', {}).get('sides', [{}])[0].get('beyond_um', 0)} um on the right of a tall
outline, {lm.get('wires_outside_the_components', {}).get('sides', [{}])[0].get('area_share_pct', 0)} % of the area), and the step only looked below and above. Extended afterwards, see 5.2.</td></tr>
<tr><td>Optimisation round (worker with the move tools)</td><td>No round: nothing left to gain by its tests.</td>
<td>One round, <b>put back</b>: {lm.get('worker_steps', 0)} calls in {lm.get('seconds', 0):.0f} s, wire {lm.get('before', {}).get('wire_um', 0):,.0f} &rarr; {lm.get('after', {}).get('wire_um', 0):,.0f} um,
outline unchanged. The worker did not remove the band on the right.</td></tr>
<tr><td>Target round and area round after sign-off (not new)</td><td>Not needed: 7 of 7 targets met after layout, outline filled well enough.</td>
<td>Both ran and both were rejected: the target round ({hms(lt.get('seconds'))}) left the performance miss at {lt.get('after', {}).get('miss', 0)} against {lt.get('before', {}).get('miss', 0)};
the area round ({hms(la.get('seconds'))}) reached {la.get('after', {}).get('area_um2', 0):,.0f} um2 but with a larger miss ({la.get('after', {}).get('performance_miss', 0)}).
Together they are a little more than half of the 4 hours of this run.</td></tr></table>
<ul>
<li><b><code>opamp_miller</code>:</b> the two Qwen runs start from the same floorplan (the outline of the components is identical). The new run is clean, meets 7 of 7 targets after
layout (extracted C and R+C) and took {hms(Q[0]['new']['wall_s'])} against {hms(Q[0]['previous']['wall_s'])}; its routed outline ({Q[0]['new']['outline']['routed_um2']:,.0f} um2) is
{pct(Q[0]['previous']['outline']['routed_um2'], Q[0]['new']['outline']['routed_um2'])} against the earlier run ({Q[0]['previous']['outline']['routed_um2']:,.0f} um2): the routing of the two
runs differs by more than the step gained.</li>
<li><b><code>ldo_leung2004</code>:</b> clean, in regulation at full load, but the extracted R+C view loses the supply rejection at full load (1 kHz: -1 dB against -49 dB in the schematic).
Every run of this design loses most of it (the deepseek-flash runs of 11-30 end at -8 to -20 dB); the Qwen layout is weaker than those. There is no earlier Qwen3.5-9B run of this design to
compare with.</li>
<li>The local model is the slower way: 1 to 4 hours per cell on one GPU against 13 to 15 minutes with the hosted model, for a similar number of tokens.</li>
</ul>""")
    for row in Q:
        sets = [(names.get((row["design"], k), k), row[k]) for k in ("new", "previous", "before") if row.get(k)]
        h.append(f"<h3>{E(row['design'])}: simulation</h3><div class='wrap'>" + sim_table(sets) + "</div>")
    if PS:
        old = {(x["design"], x["base_run"]): x for x in P if not x.get("error")}
        h.append("""<h3>5.2 What the LDO run showed: a band of wires beside the components (engine step extended, measured without a model)</h3>
<p>The flow routes with one column per net beside the components. Beside a tall outline that band is the expensive side, and the engine step of section 3 left it alone.
Since 2026-12-01 it also takes a band beside the components inside when the band costs 5 % of the routed area or more (<code>compact.SIDE_SHARE</code>), under the same test:
each net is put back unless it joins again, the outline gets smaller and DRC stays clean; the whole step is put back unless the layout measures no worse.
Applied to the finished layouts (same layout before and after, signed off again):</p>
<div class="wrap"><table><tr><th>Layout</th><th>Routed outline</th><th>Wire</th><th>Nets taken inside (side)</th><th>With the step of section 3 (below and above only)</th><th>After</th></tr>""")
        for x in PS:
            if x.get("error"):
                continue
            es = x.get("engine_step") or {}
            tries = es.get("tries") or []
            nets = ", ".join(f"{n['net']} ({n['side']})" for n in (tries[-1]["pulled_in"] if tries and es.get("kept") else []))
            b, a = x["before"], x["after"]
            o = old.get((x["design"], x["base_run"]))
            was = f"{o['after']['area_um2']:,.0f} um2 ({pct(o['before']['area_um2'], o['after']['area_um2'])})" if o else \
                  ("ran inside the run" if x["design"] == "opamp_miller" else "did not run (nothing below or above)")
            h.append(f"<tr><td><code>{E(x['base_run'])}</code>{' (Qwen3.5-9B)' if '20261201' in x['base_run'] else ''}</td>"
                     f"<td>{b['area_um2']:,.0f} &rarr; {a['area_um2']:,.0f} um2 (<b>{pct(b['area_um2'], a['area_um2'])}</b>)</td>"
                     f"<td>{b['wire_um']:,.0f} &rarr; {a['wire_um']:,.0f} um ({pct(b['wire_um'], a['wire_um'])})</td><td>{E(nets) or 'none outside'}</td><td>{was}</td>"
                     f"<td>DRC {a['drc'][0]} / {a['drc'][1]}, LVS {'match' if 'match' in str(a['lvs']) else E(str(a['lvs']))}, targets lost: {len(a['targets_lost'])}</td></tr>")
        h.append("</table></div>")
        if ls_:
            rb, ra = (ls_["before"].get("postsim") or {}).get("rc") or {}, (ls_["after"].get("postsim") or {}).get("rc") or {}
            ks = [k for k in ("line_reg_imax_mV_per_V", "load_reg_mV_per_mA", "psrr_1kHz_imax_dB", "dropout_imax_mV", "load_step_overshoot_mV") if k in rb and k in ra]
            h.append(f"""<p>The Qwen layout of <code>ldo_leung2004</code> goes from {ls_['before']['area_um2']:,.0f} to <b>{ls_['after']['area_um2']:,.0f} um2</b>
({pct(ls_['before']['area_um2'], ls_['after']['area_um2'])}) with {pct(ls_['before']['wire_um'], ls_['after']['wire_um'])} wire, which is more than the area round of the run reached with a
model in 66 minutes, in {ls_['seconds'] / 60:.0f} minutes including the new sign-off. Extracted R+C before &rarr; after: """
                     + ", ".join(f"<code>{k}</code> {num(rb[k])} &rarr; {num(ra[k])}" for k in ks) + """. No layout of the nine got larger or lost a target, and none is
worse than with the earlier version of the step; four are smaller than with it.</p>""")
            h.append('<div class="two">' + img(os.path.join(ROOT, ls_["base_run"], "signoff", "ldo_leung2004.png"), f"ldo_leung2004 on Qwen3.5-9B as signed off: {ls_['before']['area_um2']:,.0f} um2", 430)
                     + img(os.path.join(ROOT, ls_["run"], "signoff", "ldo_leung2004.png"), f"the band on the right taken inside: {ls_['after']['area_um2']:,.0f} um2", 430)
                     + (img(os.path.join(ROOT, os_["run"], "signoff", "opamp_miller.png"), f"opamp_miller on Qwen3.5-9B after the same step: {os_['after']['area_um2']:,.0f} um2", 430) if os_ else "") + "</div>")
    h.append(pll_qwen())
    h.append("""<p>Records: <a href="steps_qwen9b_opamp_miller.html">opamp_miller step by step</a>, <a href="steps_qwen9b_ldo_leung2004.html">ldo_leung2004 step by step</a>,
<a href="eval_qwen9b_cells.pdf">comparison of the cells</a> (<a href="eval_qwen9b_cells.html">HTML</a>), <a href="pull_in_sides_on_finished_layouts.json">pull_in_sides_on_finished_layouts.json</a>.</p>""")
    return "\n".join(h)


def step_cells(run):
    """What compaction, the engine pull-in and the optimisation round did in one cell run: three short HTML texts."""
    st = record(run).get("stages", {})
    c = st.get("compaction") or {}
    cr = c.get("rounds") or []
    if cr:
        ct = "; ".join(f"round {x.get('round')}: outline {x.get('before', {}).get('area_um2', 0):,.0f} &rarr; {x.get('after', {}).get('area_um2', 0):,.0f} um2, estimated wire "
                       f"{x.get('before', {}).get('wirelength_estimate_um', 0):.0f} &rarr; {x.get('after', {}).get('wirelength_estimate_um', 0):.0f} um, "
                       f"<b>{'kept' if x.get('kept') else ('nothing changed' if x.get('nothing_changed') else 'put back')}</b>"
                       + (f", reshaped {E(', '.join(x['reshaped']))}" if x.get("reshaped") else "") + f" ({x.get('worker_steps', 0)} calls, {x.get('seconds', 0):.0f} s)" for x in cr)
    else:
        ct = "no round: " + E(str(c.get("ended") or "off")) if c else "off"
    pm = (st.get("routing") or {}).get("placement_moves") or {}
    e = pm.get("wires_pulled_in_by_the_engine") or {}
    tr = (e.get("tries") or [{}])[-1]
    if e and tr.get("pulled_in"):
        et = (f"{E(', '.join(x['net'] + ' (' + x['side'] + ')' for x in tr['pulled_in']))}: routed outline {e['before']['area_um2']:,.0f} &rarr; {tr.get('after', e['before'])['area_um2']:,.0f} um2, "
              f"wire {e['before']['wire_um']:,.0f} &rarr; {tr.get('after', e['before'])['wire_um']:,.0f} um, <b>{'kept' if e.get('kept') else 'put back'}</b>"
              + (f" (new hard rule {E(', '.join(tr.get('new_hard_failures') or []))})" if tr.get("new_hard_failures") else "")
              + (" (second try, matched pairs left alone)" if len(e.get("tries") or []) > 1 and e.get("kept") else ""))
    elif e:
        et = "tried, no net could be taken inside with a gain"
    else:
        et = "did not run: no band of wires below, above or (costly) beside the components"
    mr = pm.get("rounds") or []
    if mr:
        mt = "; ".join(f"round {x.get('round')}: outline {x.get('before', {}).get('area_um2', 0):,.0f} &rarr; {x.get('after', {}).get('area_um2', 0):,.0f} um2, wire "
                       f"{x.get('before', {}).get('wire_um', 0):,.0f} &rarr; {x.get('after', {}).get('wire_um', 0):,.0f} um, "
                       f"<b>{'kept' if x.get('kept') else ('nothing changed' if x.get('nothing_changed') else 'put back')}</b>"
                       + (f", moved {E(', '.join(str(m) for m in x['moved']))}" if x.get("moved") else "") + f" ({x.get('worker_steps', 0)} calls, {x.get('seconds', 0):.0f} s)" for x in mr)
    else:
        mt = "no round: " + E(str(pm.get("ended") or "off")) if pm else "off"
    return ct, et, mt


def think_section():
    """Section 6: the two cells on deepseek-flash with thinking on, against the thinking-off pair."""
    if not T:
        return ""
    lab = {"new": "thinking on (12-01 06:52)", "previous": "thinking off (11-30 23:06)", "before": "earlier thinking-on run, older flow"}
    ref = {x["design"]: x for x in (TN or []) if not x.get("error")}
    h = ["""<h2>6. deepseek-flash with thinking on (added 2026-12-01)</h2>
<p>The same two designs with the same switches as the thinking-off pair of section 2 (compaction, wires pulled in by the engine, one optimisation round, one area round,
no target round); the agents now think before they answer. One difference in the engine: these runs have the side band of section 5.2 in the wire pull-in. To keep that apart
from the effect of thinking, the column "thinking off, today's engine step" applies the same step without a model to the thinking-off layouts.</p>
<div class="wrap"><table><tr><th>Design</th><th>Run</th><th>Result</th><th>Stages passed</th><th>Outline of the components (occupied)</th><th>Routed outline</th><th>Wire</th><th>Run time</th><th>Tokens</th></tr>"""]
    for row in T:
        for k in ("new", "previous", "before"):
            n = row.get(k)
            if not n:
                continue
            o = n.get("outline") or {}
            ps = n.get("passed") or {}
            h.append(f"<tr><td><code>{E(row['design'])}</code></td><td>{E(lab[k])}<br><code>{E(n['run'])}</code></td>"
                     f"<td>{'clean' if n.get('clean') else 'NOT clean'}: DRC {E(str(n.get('drc')))}, LVS {E(str(n.get('lvs')))}</td>"
                     f"<td>{E(', '.join(f'{s_} ' + ('yes' if ps.get(s_) else 'no') for s_ in ('floorplan', 'placement', 'routing')))}</td>"
                     f"<td>{o.get('components_um2', 0):,.0f} um2 ({round(100 * (o.get('components_utilization') or 0))} %)</td><td><b>{o.get('routed_um2', 0):,.0f} um2</b></td>"
                     f"<td>{o.get('wire_um', 0):,.0f} um</td><td>{hms(n.get('wall_s'))}</td><td>{(n.get('tokens') or 0) / 1e6:.1f} M</td></tr>")
            if k == "previous" and row["design"] in ref:
                x = ref[row["design"]]
                h.append(f"<tr><td></td><td>thinking off, today's engine step (no model)<br><code>{E(x['run'])}</code></td><td>{'clean' if x['after']['clean'] else 'NOT clean'}: "
                         f"DRC {x['after']['drc'][0]} / {x['after']['drc'][1]}, LVS {'match' if 'match' in str(x['after']['lvs']) else E(str(x['after']['lvs']))}</td><td>-</td><td>same</td>"
                         f"<td><b>{x['after']['area_um2']:,.0f} um2</b></td><td>{x['after']['wire_um']:,.0f} um</td><td>-</td><td>-</td></tr>")
    h.append("</table></div>")
    h.append("<p>What the steps did:</p><table><tr><th>Run</th><th>Compaction after the placement</th><th>Wires pulled in by the engine</th><th>Optimisation round</th></tr>")
    for row in T:
        for k in ("new", "previous"):
            if row.get(k):
                ct, et, mt = step_cells(row[k]["run"])
                h.append(f"<tr><td><code>{E(row['design'])}</code>, {E(lab[k])}</td><td>{ct}</td><td>{et}</td><td>{mt}</td></tr>")
    h.append("</table>")
    h.append(THINK_NOTES)
    for row in T:
        sets = [(lab[k], row[k]) for k in ("new", "previous", "before") if row.get(k)]
        h.append(f"<h3>{E(row['design'])}: simulation</h3><div class='wrap'>" + sim_table(sets) + "</div>")
        h.append('<div class="two">' + img(os.path.join(D, "eval_think", "png", f"{row['design']}_new.png"), f"{row['design']}: thinking on", 520)
                 + img(os.path.join(D, "eval_think", "png", f"{row['design']}_previous.png"), f"{row['design']}: thinking off", 520) + "</div>")
    h.append("""<p>Records: <a href="steps_think_ldo_leung2004.html">ldo_leung2004 step by step</a>, <a href="steps_think_opamp_miller.html">opamp_miller step by step</a>,
<a href="eval_think.pdf">comparison</a> (<a href="eval_think.html">HTML</a>, <a href="eval_think.md">table</a>),
<a href="pull_in_sides_on_nothink_final.json">pull_in_sides_on_nothink_final.json</a>.</p>""")
    return "\n".join(h)


def rt_cell(run):
    """Routing facts of one cell run from its record: RT-06, metal over matched devices, the engine's shorten step."""
    rec = record(run)
    so = rec.get("signoff") or {}
    m = (so.get("metrics") or {}).get("routing") or {}
    rules = {x["id"]: x["status"] for x in ((so.get("rules") or {}).get("routing") or []) if isinstance(x, dict)}
    pm = ((rec.get("stages") or {}).get("routing") or {}).get("placement_moves") or {}
    sh = pm.get("nets_shortened_by_the_engine") or {}
    last = (sh.get("tries") or [{}])[-1]
    kept = last.get("shortened") if sh.get("kept") else []
    return {"rt06": rules.get("RT-06"), "hard": sorted(k for k, v in rules.items() if v == "FAIL"), "own": m.get("own_metal_over_matched_area_um2"),
            "other": m.get("metal_over_matched_area_um2"), "shortened": kept or [], "long": sh.get("long_nets") or [],
            "left": last.get("left_as_it_was") or [], "tried": bool(sh)}


def route_rows(data, model):
    h = []
    for row in data or []:
        for k, lab in (("new", "new routing"), ("previous", "before the change")):
            n = row.get(k)
            if not n:
                continue
            if n.get("kind") == "hier":
                fo = next((r for r in n.get("sim") or [] if r[0] == "f_out_Hz"), [None] * 6)
                bl = n.get("blocks") or {}
                extra = (f"output frequency {round(fo[3] - 1e-9, 1):+.1f} % (C), {round(fo[5] - 1e-9, 1):+.1f} % (R+C)" if fo[3] is not None and fo[5] is not None else "no post-route result")
                extra += f"; blocks by agents {bl.get('by_agents')}/{bl.get('layouts')}" + (f", finished by the engine: {', '.join(bl.get('finished_by_the_engine') or [])}" if bl.get("finished_by_the_engine") else "")
                h.append(f"<tr><td><code>{E(row['design'])}</code></td><td>{model}, {lab}<br><code>{E(n['run'])}</code></td><td>{E(n.get('state') or '-')}: DRC {E(str(n.get('drc')))}, LVS {E(str(n.get('lvs')))}</td>"
                         f"<td>{E(str(n.get('size')))}<br><b>{(n.get('area') or 0):,.0f} um2</b></td><td>-</td><td>-</td><td>{extra}</td><td>{hms(n.get('job_s') or n.get('wall_s'))}</td><td>{(n.get('tokens') or 0) / 1e6:.1f} M</td></tr>")
                continue
            o = n.get("outline") or {}
            f = rt_cell(n["run"])
            if f["rt06"] is None:
                r6 = "-"
            elif "own" in f and f["own"] is not None:
                r6 = f"<span class='{'ok' if f['rt06'] != 'FAIL' else 'bad'}'>{E(f['rt06'])}</span>: other nets {f['other']} um2, own nets {f['own']} um2"
            else:                                               # a run before the change: the rule counted every wire
                r6 = f"<span class='{'ok' if f['rt06'] != 'FAIL' else 'bad'}'>{E(f['rt06'])}</span> (old form): {f['other']} um2 of metal over matched devices"
            st = "; ".join(f"{x['net']} {x['length_um'][0]} &rarr; {x['length_um'][1]} um" for x in f["shortened"]) or \
                 ("tried, none kept" if f["tried"] else ("no long net" if k == "new" else "-"))
            h.append(f"<tr><td><code>{E(row['design'])}</code></td><td>{model}, {lab}<br><code>{E(n['run'])}</code></td><td>{'clean' if n.get('clean') else 'NOT clean'}: DRC {E(str(n.get('drc')))}, LVS {E(str(n.get('lvs')))}</td>"
                     f"<td>{o.get('routed_um2', 0):,.0f} um2</td><td>{o.get('wire_um', 0):,.0f} um</td><td>{r6}</td><td>{st}</td><td>{hms(n.get('wall_s'))}</td><td>{(n.get('tokens') or 0) / 1e6:.1f} M</td></tr>")
    return h


def route_section():
    """Section 7: what a wire may run over, long nets routed again; the router alone on the same placements, then the model runs."""
    if not RO and not RD and not RQ:
        return ""
    h = ["""<h2>7. Routing over a component's own devices, and long nets routed again (added 2026-12-01)</h2>
<p>Before, no wire ran over a matched component, also not the component's own nets, so the nets of a differential pair or a latch left it for a column in a channel and came back.
Now:</p>
<ul>
<li><b>Own nets over their own matched component.</b> A net with a track on a matched component may run over it when it covers the two devices of every matched pair equally
(cover per finger within 10 %). The two nets of a matched pair go over as a pair of columns: when one column alone is unequal, the automatic router tries the other net's column at
the mirror place and at the nearest fingers and keeps the pair when the cover is equal. A net of another component never crosses matched devices; the met4 jumpers the engine
makes obey this too (they did not before). This is rule RT-06 in its new form.</li>
<li><b>Resistors, capacitors, unmatched devices.</b> They could be crossed before (capacitors on met2, under the plates) and still can; the agents' texts now say that this is
the short way.</li>
<li><b>Clocked / noisy nets against sensitive nets</b> (matched pairs, bias, nets marked sensitive): an aggressor column takes a place at least 1 um from sensitive columns and not
along a sensitive track on the next layer when there is one; RT-10 now also counts a clocked wire lying along a sensitive net on another layer; the <code>route</code> tool warns at once.</li>
<li><b>Long nets routed again.</b> After the routing loop (and as the tool <code>shorten_nets</code>) a net whose wire is 1.3 times the span of its terminals is taken out and joined
again by the shortest free path, kept only if it is a tenth shorter and everything measures no worse.</li>
</ul>"""]
    if RO:
        h.append("""<h3>7.1 The router alone: the same placement routed with the change off and on (no model)</h3>
<p>The placement of a finished run is kept, every wire removed, and the engine's routing sequence runs twice (<code>auto_route</code>, <code>complete_routing</code>,
<code>match_length</code>, <code>trim_wires</code>, the engine steps of the optimisation round), then each result is signed off. Same placement, so the difference is the router.</p>
<div class="wrap"><table><tr><th>Placement of</th><th>Wire</th><th>Routed outline</th><th>Hard routing rules failing</th><th>Metal of other nets over matched devices</th>
<th>Own nets over their matched component</th><th>Long nets routed again</th><th>Result</th></tr>""")
        for x in RO:
            o, n = x.get("old") or {}, x.get("new") or {}
            if o.get("error") or n.get("error") or not o or not n:
                h.append(f"<tr><td><code>{E(x['base_run'])}</code></td><td colspan='7'>not measured: {E(str(o.get('error') or n.get('error') or 'missing'))}</td></tr>")
                continue
            sh = "; ".join(f"{y['net']} {y['length_um'][0]} &rarr; {y['length_um'][1]} um" for y in (n.get("log") or {}).get("shortened") or []) or "none"
            pr = (n.get("log") or {}).get("auto_route", {}).get("mirrored_pairs_over_their_component") or []
            h.append(f"<tr><td><code>{E(x['base_run'])}</code></td><td>{o['wire_um']:,.0f} &rarr; {n['wire_um']:,.0f} um (<b>{pct(o['wire_um'], n['wire_um'])}</b>)</td>"
                     f"<td>{o['area_um2']:,.0f} &rarr; {n['area_um2']:,.0f} um2 ({pct(o['area_um2'], n['area_um2'])})</td>"
                     f"<td>{E(', '.join(o['hard_rules_failing']) or 'none')} &rarr; {E(', '.join(n['hard_rules_failing']) or 'none')}</td>"
                     f"<td>{o.get('other_metal_over_matched_um2')} &rarr; {n.get('other_metal_over_matched_um2')} um2</td>"
                     f"<td>{o.get('own_metal_over_matched_um2')} &rarr; {n.get('own_metal_over_matched_um2')} um2" + (f" ({len(pr)} pair(s) of columns)" if pr else "") + "</td>"
                     f"<td>{sh}</td><td>DRC {n['drc'][0]} / {n['drc'][1]}, LVS {'match' if 'match' in str(n['lvs']) else E(str(n['lvs']))}, targets lost {len(o['targets_lost'])} &rarr; {len(n['targets_lost'])}</td></tr>")
        h.append("</table></div>")
        h.append(ROUTE_AB_NOTES)
    if RD or RQ:
        h.append("""<h3>7.2 Runs with the agents: deepseek-flash and Qwen3.5-9B, thinking off</h3>
<p>Each new run against the last run of the same model on the same design before the change. Floorplans differ from run to run, so areas are comparable only roughly; 7.1 is the
measurement of the router itself.</p>
<div class="wrap"><table><tr><th>Design</th><th>Run</th><th>Result</th><th>Routed outline</th><th>Wire</th><th>RT-06</th><th>Long nets routed again by the engine</th><th>Run time</th><th>Tokens</th></tr>""")
        h += route_rows(RD, "deepseek-flash") + route_rows(RQ, "Qwen3.5-9B")
        h.append("</table></div>")
        h.append(ROUTE_RUN_NOTES)
        for data, model in ((RD, "deepseek-flash"), (RQ, "Qwen3.5-9B")):
            for row in data or []:
                if not row.get("new") or not (row["new"].get("sim") or []):
                    continue
                sets = [(f"{model}, {lab}", row[k]) for k, lab in (("new", "new routing"), ("previous", "before the change")) if row.get(k)]
                h.append(f"<h3>{E(row['design'])}, {model}: simulation</h3><div class='wrap'>" + sim_table(sets) + "</div>")
                tag = "deepseek" if model.startswith("deep") else "qwen9b"
                h.append('<div class="two">' + img(os.path.join(D, f"eval_routeopt_{tag}", "png", f"{row['design']}_new.png"), f"{row['design']}, {model}: new routing", 520)
                         + img(os.path.join(D, f"eval_routeopt_{tag}", "png", f"{row['design']}_previous.png"), f"{row['design']}, {model}: before the change", 520) + "</div>")
    h.append("""<p>Files: <a href="reroute_old_vs_new.json">reroute_old_vs_new.json</a>, <a href="eval_routeopt_deepseek.pdf">eval_routeopt_deepseek.pdf</a>,
<a href="eval_routeopt_qwen9b.pdf">eval_routeopt_qwen9b.pdf</a>, step-by-step records <code>steps_routeopt_&lt;model&gt;_&lt;design&gt;.html</code>, layout pictures
<code>layout_&lt;design&gt;_&lt;model&gt;_routeopt.png</code>. Code: <code>ola/engine.py</code> (<code>keepouts</code>, <code>cover_balance</code>, <code>net_class</code>,
<code>crossing_conflicts</code>), <code>ola/tools.py</code> (<code>auto_route</code>, <code>shorten_nets</code>), <code>ola/maze.py</code>, <code>ola/workflow.py</code>
(<code>Run.routing_moves</code>), test <code>tests/route_over_own_test.py</code>.</p>""")
    return "\n".join(h)


ROUTE_AB_NOTES = ""
ROUTE_RUN_NOTES = ""
THINK_NOTES = """<ul>
<li><b><code>opamp_miller</code>: thinking on gives the smallest layout of this cell so far, and none of the new steps had to act.</b> Floorplan (83 % occupied) and routing
passed their reviews in the first round; no component could move with a gain and no wire lay outside the components. Routed outline 1,644 um2 against 1,915 um2 with
thinking off (1,796 um2 when today's engine step is applied to that layout), wire 644 against 876 um, 7 of 7 targets met after layout in both.</li>
<li><b><code>ldo_leung2004</code>: smaller, but the extracted R+C view does not regulate.</b> The floorplan passed in round 1 (thinking off: not in two rounds) and the first
compaction round was kept (6,947 &rarr; 6,738 um2, -3.0 %, moves only). The routed outline is 7,366 um2 against 7,589 um2 (-2.9 %), with 10 % more wire. With extracted C the
layout behaves like the schematic (line regulation 1.74 mV/V, PSRR at 1 kHz -48.7 dB). With extracted R+C the output stands at 2.21 V instead of 1.60 V at minimum load, it is in
regulation only up to 35 mA of the 100 mA, and the full-load measurements could not be taken. <b>The thinking-off layout stays in regulation in that view</b> (with worse PSRR and
line regulation than the schematic). The cause was not diagnosed: the estimated wire resistance of <code>VSS</code> is 133 ohm here against 38 ohm in the thinking-off layout,
which is a lead, not a finding. This design has no targets in its bench, so the run reports "no targets lost"; the target round, which would look at this, was off as in the
runs it is compared with.</li>
<li><b>Tokens and time.</b> Almost all tokens are prompt tokens (every call sends the conversation again), so the count follows the number of calls.
<code>opamp_miller</code>: 220 calls and 7.7 M tokens with thinking on against 444 calls and 11.1 M with it off, because the first floorplan and the first routing passed and
few calls were refused by the engine (2 of 59 routing calls against 79 of 194). <code>ldo_leung2004</code> is the opposite case: 677 calls and 42.5 M tokens against 599 calls and
18.6 M. Its routing ran all five rounds (62 to 80 calls each, 15 to 22 minutes each) on one hard rule it never met, RT-21 (the matched pair <code>VEA</code> / <code>N4</code>
couples 0.22 fF unequally to <code>VG</code>, limit 0.15 fF); the thinking-off run failed the same rule and two more and stopped after two rounds. Run time: 29:30 and 2:06:52
with thinking on, 12:48 and 14:30 with it off.</li>
<li>One run per design and mode: the direction is clear for the floorplan (passes sooner with thinking), the size of the differences is not established.</li>
</ul>"""


def pll_qwen():
    """5.3: pll_shi2007 on Qwen3.5-9B, the top level with the block reshape."""
    if not QP:
        return ""
    n, d = QP[0]["new"], QP[0].get("previous") or {}
    rec = record(n["run"])
    blocks = rec.get("stages", {}).get("blocks", {}).get("blocks", {})
    ar = ((rec.get("stages", {}).get("debug", {}).get("area") or {}).get("rounds") or [{}])[0]
    fo = lambda i: next((r for r in i.get("sim") or [] if r[0] == "f_out_Hz"), [None] * 6)
    rs = [(k, x) for k, v in blocks.items() for x in (v.get("reshapes") or [])]
    row = lambda lab, i: (f"<tr><td>{lab}<br><code>{E(i['run'])}</code></td><td>{E(i['size'])}</td><td>{i['area']:,.0f} um2</td><td>{round(fo(i)[3] - 1e-9, 1):+.1f} %</td><td>{round(fo(i)[5] - 1e-9, 1):+.1f} %</td>"
                          f"<td>{E(i['state'])}: DRC {E(i['drc'])}, LVS {E(i['lvs'])}</td></tr>")
    h = [f"""<h3>5.3 pll_shi2007: the top level with the block reshape</h3>
<table><tr><th></th><th>Outline</th><th>Area</th><th>Output frequency, extracted C</th><th>Extracted R+C</th><th>Result</th></tr>
{row('Qwen3.5-9B, resumed run of 05:49', n)}
{row('deepseek-flash with the block reshape (section 4)', d) if d else ''}</table>
<ul>
<li><b>Blocks.</b> The first run (01:45, four GPUs, 3 h 05 min) finished 8 of the 10 block layouts and stopped: <code>CP</code> and <code>F1_VCO_VI</code> were not clean after two
90-minute attempts each. Earlier agents-only runs of this PLL on Qwen models also left blocks unfinished, so this is the model, not the new steps. The resumed run (six GPUs,
{hms(n['job_s'])}) reuses the eight and lets the engine finish the two others without a model: <code>CP</code> on the placement of Qwen's own second attempt,
<code>F1_VCO_VI</code> on the placement of the deepseek-flash run of 11-30 14:09 (neither Qwen attempt could be completed). So one block of ten is not Qwen's placement.</li>
<li><b>Top floorplan, passed in round 1.</b> The worker asked <code>block_shapes</code> for both passive blocks and had <code>LF_S</code> laid out again:
{' x '.join(str(v) for v in rs[-1][1]['size_before_um']) if rs else '-'} &rarr; <b>{' x '.join(str(v) for v in rs[-1][1]['size_after_um']) if rs else '-'} um</b>, clean, by its own Qwen team in
{rs[-1][1]['seconds'] / 60 if rs else 0:.0f} minutes ({(rs[-1][1]['tokens'] if rs else 0) / 1e6:.1f} M tokens). Top routing passed in round 2.</li>
<li><b>Area round after sign-off, adopted.</b> First sign-off {ar.get('area_before_um2', 0):,.0f} um2 ({round(100 * ar.get('occupied_before', 0))} % occupied). The round reshaped
<code>LF_C2</code> ({' x '.join(str(v) for v in ar.get('blocks_reshaped', [{}])[0].get('size_before_um', []))} &rarr; {' x '.join(str(v) for v in ar.get('blocks_reshaped', [{}])[0].get('size_after_um', []))} um,
{ar.get('blocks_reshaped', [{}])[0].get('seconds', 0):.0f} s) and arranged again: <b>{ar.get('area_after_um2', 0):,.0f} um2</b> ({pct(ar.get('area_before_um2'), ar.get('area_after_um2'))},
{round(100 * ar.get('occupied_after', 0))} % occupied), clean, output frequency {ar.get('f_out_change_pct_before', 0):+.1f} &rarr; {ar.get('f_out_change_pct_after', 0):+.1f} % (extracted R+C).
With deepseek-flash the same round was rejected because it cost frequency; here it is smaller and not slower, so it was kept.</li>
<li>The result is {pct(d.get('area'), n['area']) if d else '-'} in area against the deepseek-flash layout; the largest block of this run is <code>CP</code> (87.1 x 192.5 um). Tokens over both parts: {n['tokens'] / 1e6:.0f} M, nearly all in the block layouts of the first run.</li>
</ul>
<div class="two">""" + img(os.path.join(D, "eval_qwen9b_pll", "png", "pll_shi2007_new.png"), f"pll_shi2007 on Qwen3.5-9B: {n['size']}", 430)
         + img(os.path.join(D, "eval_qwen9b_pll", "png", "pll_shi2007_previous.png"), f"deepseek-flash (section 4): {d.get('size', '')}", 620) + """</div>
<p>Record: <a href="steps_qwen9b_pll_shi2007.html">step by step</a>, <a href="eval_qwen9b_pll.pdf">comparison</a> (<a href="eval_qwen9b_pll.html">HTML</a>).</p>"""]
    return "\n".join(h)


new_s, old_s = S[0]["new"], S[0]["previous"]
c = new_s["compaction"]
H = [f"""<!doctype html><html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>Compaction and routing optimisation</title><style>
:root{{--bg:#fff;--fg:#1b1b1b;--dim:#666;--line:#d6d6d6;--head:#f1f1f1;--ok:#1d6b2f;--bad:#9c2a1e;--code:#f0f0f0}}
@media (prefers-color-scheme: dark){{:root{{--bg:#16181b;--fg:#e4e4e4;--dim:#9a9a9a;--line:#3a3d42;--head:#24272b;--ok:#6fcf8a;--bad:#ef8a7c;--code:#262a2f}}}}
body{{font:15px/1.55 system-ui,sans-serif;max-width:1120px;margin:28px auto;padding:0 16px;color:var(--fg);background:var(--bg)}}
h1{{font-size:24px}}h2{{font-size:19px;margin-top:34px;border-bottom:1px solid var(--line);padding-bottom:4px}}h3{{font-size:16px;margin-top:22px}}
table{{border-collapse:collapse;width:100%;margin:10px 0;font-size:14px}}th,td{{border:1px solid var(--line);padding:5px 8px;text-align:left;vertical-align:top}}
th{{background:var(--head)}}code{{background:var(--code);padding:1px 4px;border-radius:3px;font-size:13px}}.dim{{color:var(--dim)}}
.ok{{color:var(--ok);font-weight:600}}.bad{{color:var(--bad);font-weight:600}}figure{{margin:10px 0;display:inline-block;vertical-align:top;max-width:100%}}
figure img{{max-width:100%;height:auto;border:1px solid var(--line);background:#fff}}figcaption{{font-size:13px;color:var(--dim)}}.two{{display:flex;gap:14px;flex-wrap:wrap}}
.wrap{{overflow-x:auto}}</style></head><body>
<h1>Compaction after placement and an optimisation round after routing</h1>
<p class="dim">OpenLayout-A, 2026-11-30 and 12-01. Sections 1 to 4: deepseek-flash, thinking off, agents only; section 5: Qwen3.5-9B, thinking off; section 6: deepseek-flash, thinking on.
Designs: <code>ldo_leung2004</code>, <code>opamp_miller</code>, <code>pll_shi2007</code>.
Every layout in this page is DRC-clean (Magic and KLayout) and LVS-clean.</p>

<h2>Result in short</h2>
<ul>
<li><b>From a loose floorplan the compaction step takes a quarter of the area.</b> <code>ldo_leung2004</code>, laid out again from the floorplan of the 12:21 run
({round(100 * old_s['outline']['components_utilization'])} % occupied): the worker's compaction round took the outline of the components from {c['start']['area_um2']:,.0f} to {c['end']['area_um2']:,.0f} um2
in {c['rounds'][0]['seconds']:.0f} s; the routed cell is {new_s['outline']['routed_um2']:,.0f} um2 instead of {old_s['outline']['routed_um2']:,.0f} um2
(<b>{pct(old_s['outline']['routed_um2'], new_s['outline']['routed_um2'])}</b>), with {pct(old_s['outline']['wire_um'], new_s['outline']['wire_um'])} wire.</li>
<li><b>On a floorplan that is already compact the gain is small.</b> In the fresh runs the floorplans came out {round(100 * A[0]['new']['compaction']['start']['utilization'])} % and
{round(100 * A[1]['new']['compaction']['start']['utilization'])} % occupied. The routed areas ({A[0]['new']['outline']['routed_um2']:,.0f} and {A[1]['new']['outline']['routed_um2']:,.0f} um2) are within the
spread of earlier runs; what improved is wire: estimated wire of the LDO {A[0]['new']['compaction']['start']['wirelength_estimate_um']:.0f} &rarr; {A[0]['new']['compaction']['end']['wirelength_estimate_um']:.0f} um
in compaction, routed wire of the amplifier {A[1]['new']['moves']['rounds'][0]['wire'][0]:.0f} &rarr; {A[1]['new']['moves']['rounds'][0]['wire'][1]:.0f} um in the optimisation round.</li>
<li><b>Taking wires that lie outside the components back inside is the most reliable step.</b> Applied without a model to seven finished layouts of today it made six smaller
(1 to 12 % area, up to 14 % wire), all still clean, in about 3 minutes each including the rule checks and the new sign-off.</li>
<li><b>What did not pay:</b> the worker's own placement moves in a routed layout. Of three such rounds one was kept (shorter wire, same area), one changed nothing, one left a net open and was put back.</li>
<li><b>Local model (Qwen3.5-9B, thinking off, section 5):</b> both cells clean. The steps did little inside the cell runs (one compaction round kept for wire, one pull-in kept), but the LDO run showed a
gap: a band of wires <i>beside</i> the components. With the engine step extended to that band its layout goes from 7,872 to 7,272 um2 without a model. On <code>pll_shi2007</code> the block reshape
worked on the local model twice (<code>LF_S</code> to a fifth of its area, <code>LF_C2</code> in the area round: 66,372 &rarr; 57,890 um2, kept), after two of ten blocks had to be finished by the engine.</li>
<li><b>deepseek-flash with thinking on (section 6):</b> <code>opamp_miller</code> 1,644 um2, the smallest so far, with no step needed; <code>ldo_leung2004</code> 7,366 um2 (-2.9 %) and clean, but
its extracted R+C view does not regulate, which the thinking-off layout does. Thinking on took 2 to 9 times longer.</li>
</ul>

<h2>What was built</h2>
<table><tr><th>Step</th><th>When</th><th>What the agent can do</th><th>Kept only if</th></tr>
<tr><td><b>Compaction</b> (new stage)</td><td>Between placement and routing, while the engine finds a measured move</td>
<td><code>move_options</code>: measured moves of single components into free room, resistor and capacitor components also in another shape (other row count, or without
dummy units when unmatched), a component to another slot of its row. <code>move_component</code>, <code>make_array</code> (resistors and capacitors only),
<code>shape_options</code>, <code>arrange</code>. Transistor components keep what their placement decided.</td>
<td>Outline at least 1 % smaller, or no larger with 5 % less estimated wire; no hard floorplan rule fails that passed before; no new hard placement rule on a reshaped component.</td></tr>
<tr><td><b>Wires pulled in</b> (engine, like <code>trim_wires</code>)</td><td>After the routing loop, when wires lie below or above the components</td>
<td><code>pull_in_wires</code> (also a tool for the worker): removes the routes with the outside pieces net by net and joins the net again by the shortest free path;
a net that does not join again is put back.</td><td>DRC, LVS, connectivity and pins as clean as before, no more hard rules failing, outline not larger. A second try leaves matched pairs alone.</td></tr>
<tr><td><b>Optimisation round</b></td><td>After the routing loop, when a net is long because its components stand apart, a move makes the outline smaller, or wires add a tenth to the outline</td>
<td>The routing tools plus <code>move_options(goal='wire' | 'area')</code> and <code>move_component</code>: a move removes the wires of the nets it touches, and they are routed again.
Components under current straps never move.</td><td>As above, and the routed outline 2 % smaller, or the long nets 10 % shorter, or all wire 3 % shorter.</td></tr>
<tr><td><b>Area round after sign-off</b></td><td>As before, and now also when single moves still make the outline 5 % smaller</td>
<td>The ticket goes to the compaction step: the placement is kept, only compaction and routing are done again (before: the whole floorplan or the whole routing).</td><td>Clean, 3 % smaller, no more targets lost.</td></tr></table>
<p>The same code serves every cell and every block of a hierarchical design (blocks are laid out by the cell flow). At the top level of a hierarchical design the
same idea is the block reshape of section 4 (added 2026-12-01).</p>

<h2>1. Same floorplan, with and without compaction (ldo_leung2004)</h2>
<p>The 12:21 run ended with the capacitor and the divider beside the pass device and an empty band below it. The new run takes that floorplan
(<code>--resume-floorplan</code>), places the components again, compacts and routes.</p>
<table><tr><th></th><th>Outline of the components (occupied)</th><th>Routed outline (occupied)</th><th>Wire</th><th>Result</th></tr>
<tr><td>12:21 run, no compaction <code>{E(old_s['run'])}</code></td><td>{old_s['outline']['components_um2']:,.0f} um2 ({round(100 * old_s['outline']['components_utilization'])} %)</td>
<td>{old_s['outline']['routed_um2']:,.0f} um2 ({round(100 * old_s['outline']['routed_utilization'])} %)</td><td>{old_s['outline']['wire_um']:,.0f} um</td><td>clean</td></tr>
<tr><td>Same floorplan, with the two steps <code>{E(new_s['run'])}</code></td><td>{new_s['outline']['components_um2']:,.0f} um2 ({round(100 * new_s['outline']['components_utilization'])} %)</td>
<td><b>{new_s['outline']['routed_um2']:,.0f} um2</b> ({round(100 * new_s['outline']['routed_utilization'])} %), {pct(old_s['outline']['routed_um2'], new_s['outline']['routed_um2'])}</td>
<td>{new_s['outline']['wire_um']:,.0f} um, {pct(old_s['outline']['wire_um'], new_s['outline']['wire_um'])}</td><td>clean</td></tr></table>
<p>The compaction round: the engine offered {c['rounds'][0]['options']} measured options; the worker looked at the floorplan, the rules and the shapes, applied the option that moves
<code>ST2</code>, <code>DIV</code> and <code>CF2</code> ({c['rounds'][0]['area_change_pct']} %, estimated wire {c['rounds'][0]['wire'][0]:.0f} &rarr; {c['rounds'][0]['wire'][1]:.0f} um), and then spent its remaining calls on one
refused <code>move_component</code> repeated seven times. The tool now answers a refused move with the nearest free place and ends an episode that repeats it.
The optimisation round after routing found three wire options for <code>VFB</code>; the worker changed nothing in 40 calls.</p>
<div class="two">{img(os.path.join(D, 'eval_same_floorplan', 'png', 'ldo_leung2004_previous.png'), 'without compaction: 123.7 x 72.4 um')}
{img(os.path.join(D, 'eval_same_floorplan', 'png', 'ldo_leung2004_new.png'), 'same floorplan, compacted: 97.1 x 70.6 um')}</div>
<h3>Post-layout simulation</h3>
<p>Mixed. Line regulation and supply rejection at full load are better in the compacted layout; load regulation and output resistance are worse. The divider and the
capacitor changed place, so the point where the output is sensed moved; the cause was not analysed further. No target is lost in either layout.</p>
<div class="wrap">{sim_table([('compacted', new_s), ('12:21 run', old_s)])}</div>
"""]
H.append("""<h2>2. Fresh runs: final version of the steps against runs without them</h2>
<div class="wrap"><table><tr><th>Design</th><th>Run</th><th>Outline of the components (occupied)</th><th>Routed outline (occupied)</th><th>Wire</th><th>Run time</th><th>Tokens</th><th>What the steps did</th></tr>""")
LAB = {"new": "final version (23:06)", "previous": "without the two steps", "before": "earlier version (22:45)"}
for row in A:
    for k in ("new", "previous", "before"):
        i = row.get(k)
        if not i:
            continue
        o, cp, mv = i["outline"], i.get("compaction"), i.get("moves")
        did = []
        if cp:
            did += [f"compaction round {r['round']}: {r['area_change_pct']} % area, estimated wire {r['wire'][0]:.0f} &rarr; {r['wire'][1]:.0f} um, "
                    + ('<span class="ok">kept</span>' if r["kept"] else '<span class="bad">put back</span>') + (f", reshaped {E(', '.join(r['reshaped']))}" if r.get("reshaped") else "")
                    for r in cp["rounds"]] or ["compaction: no move with a measured gain"]
        if mv and mv.get("budget"):
            did += [f"optimisation round: wire {r['wire'][0]:.0f} &rarr; {r['wire'][1]:.0f} um, outline {r['area'][0]:,.0f} &rarr; {r['area'][1]:,.0f} um2, "
                    + ('<span class="ok">kept</span>' if r["kept"] else '<span class="bad">put back</span>' + (f" (new failures {E(', '.join(r['new_hard_failures']))})" if r.get("new_hard_failures") else ""))
                    for r in mv["rounds"]] or ["optimisation round: not opened"]
        H.append(f"<tr><td>{E(row['design']) if k == 'new' else ''}</td><td>{LAB[k]}<br><code>{E(i['run'])}</code></td>"
                 f"<td>{o['components_um2']:,.0f} um2 ({round(100 * o['components_utilization'])} %)</td><td>{o['routed_um2']:,.0f} um2 ({round(100 * o['routed_utilization'])} %)</td>"
                 f"<td>{o['wire_um']:,.0f} um</td><td>{hms(i['wall_s'])}</td><td>{i['tokens'] / 1e6:.1f} M</td><td>{'<br>'.join(did) or '-'}</td></tr>")
H.append("</table></div>")
H.append("""<p>Reading the table: the runs differ first of all in the floorplan the agents happened to make (earlier runs of <code>ldo_leung2004</code> today: 7,226 to 8,936 um2).
On these compact floorplans the steps cost one to three minutes and changed the area by about 1 %. In the final LDO run the compaction removed the dummy units of the
unmatched divider and capacitor and moved the mirror next to the input pair in its row; the share occupied falls because the components themselves became smaller.
In the final amplifier run the worker reshaped the capacitor array into a larger outline (+23 %): put back.</p>""")
for row in A:
    H.append(f"<h3>{E(row['design'])}: post-layout simulation</h3><div class='wrap'>" + sim_table([(LAB[k], row[k]) for k in ("new", "previous") if row.get(k)]) + "</div>")
    H.append('<div class="two">' + img(os.path.join(D, "eval_area_routing", "png", f"{row['design']}_previous.png"), f"{row['design']}: without the two steps", 520)
             + img(os.path.join(D, "eval_area_routing", "png", f"{row['design']}_new.png"), f"{row['design']}: final version", 520) + "</div>")
H.append("""<h2>3. Wires pulled in, on the same finished layouts (no model)</h2>
<p>The signed-off layout of a run is taken as it is, the engine step runs under its keep test, and the result is signed off again. Same layout before and after, so the
difference is the step alone.</p>
<table><tr><th>Layout</th><th>Routed outline</th><th>Wire</th><th>Nets taken inside</th><th>After</th></tr>""")
for x in P:
    if x.get("error"):
        continue
    es = x.get("engine_step") or {}
    tries = es.get("tries") or []
    nets = ", ".join(n["net"] for n in (tries[-1]["pulled_in"] if tries and es.get("kept") else []))
    note = " (first try with the matched pair put back)" if len(tries) > 1 and es.get("kept") else ""
    b, a = x["before"], x["after"]
    H.append(f"<tr><td><code>{E(x['base_run'])}</code></td><td>{b['area_um2']:,.0f} &rarr; {a['area_um2']:,.0f} um2 ({pct(b['area_um2'], a['area_um2'])})</td>"
             f"<td>{b['wire_um']:,.0f} &rarr; {a['wire_um']:,.0f} um ({pct(b['wire_um'], a['wire_um'])})</td><td>{E(nets) or 'none outside'}{note}</td>"
             f"<td>DRC {a['drc'][0]} / {a['drc'][1]}, LVS {'match' if 'match' in str(a['lvs']) else E(str(a['lvs']))}, targets lost: {len(a['targets_lost'])}</td></tr>")
H.append("""</table>
<p>The detours are loops around the cell (a piece down, 40 to 60 um along the edge, a piece up) that reach a column on the far side.
The shortest-path router joins the same pieces with about 10 um. On <code>ldo_leung2004</code> pulling in the matched pair <code>N4</code> / <code>VEA</code> would give
4.7 % but makes a hard rule fail, so only the unmatched nets are kept.</p>

<h2>4. Top level: a passive block reshaped for the floorplan (pll_shi2007, added 2026-12-01)</h2>
<p>At the top level a block was a finished layout of fixed size. Two new tools for the top floorplan worker: <code>block_shapes</code> lists the other shapes of a block made of
resistors and capacitors only (other row counts, an unmatched array without dummy units, its components beside or above each other; never larger than now), and
<code>reshape_block</code> has the block laid out again in that shape by its own team, which routes and signs it off. A clean result replaces the block; otherwise it stays.
Blocks with transistors keep their layout.</p>
<table><tr><th></th><th>Outline</th><th>Area</th><th>Output frequency, extracted C</th><th>Extracted R+C</th><th>Result</th></tr>
<tr><td>Run of 2026-11-30 14:09 <code>runs/pll_shi2007/20261130_140954</code></td><td>198.5 x 312.1 um</td><td>61,940 um2</td><td>-24.9 %</td><td>-29.7 %</td><td>clean</td></tr>
<tr><td>Resumed with the block reshape <code>runs/pll_shi2007/20261201_005035</code></td><td>290.3 x 183.2 um</td><td><b>53,195 um2</b> (-14.1 %)</td><td>-21.5 %</td><td>-25.5 %</td><td>clean</td></tr></table>
<ul>
<li>The worker reshaped <code>LF_S</code> (a capacitor of 3 units that stood inside 12 dummy units, and its resistor) from 85 x 137 um first to 33 x 83 um and then to 85 x 28 um; both layouts
were clean. Block layouts are reused from the earlier run, so the test cost 12.5 M tokens and 43 minutes; the four block re-layouts took 38 to 139 s and 2.0 M tokens together.</li>
<li>It also turned <code>LF_C2</code> to its only other shape (94 x 160 um) and back: two block runs without a gain.</li>
<li>The floorplan review did not pass in three rounds (the rule gate passed in the third); the flow went on with the arrangement in place.</li>
<li>The area round after sign-off reached 48,765 um2 but lost 2.6 points of output frequency (-28.0 %), so the earlier sign-off was restored, as its rule says.</li>
<li>Without a model (<code>tests/reshape_block_test.py</code>) the packed outline goes from 61,046 to 49,407 um2 with <code>LF_S</code> at 58 x 55 um.</li>
<li>Two earlier attempts of this test were stopped: in the first a crash in the report writer threw every reshaped layout away although it was clean (fixed); in the second the tool
sorted shapes by fit to a target and the worker made a block larger (the tool now lists no shape that is larger, smallest first).</li>
</ul>
<div class="two">""" + img(os.path.join(D, 'eval_block_reshape', 'png', 'pll_shi2007_previous.png'), 'pll_shi2007 before: 198.5 x 312.1 um', 430)
         + img(os.path.join(D, 'eval_block_reshape', 'png', 'pll_shi2007_new.png'), 'with LF_S reshaped: 290.3 x 183.2 um', 620) + """</div>
<p>For the two cells (<code>opamp_miller</code>, <code>ldo_leung2004</code>) the same thing is the compaction step of sections 1 and 2: there the resistor and capacitor components are the flexible
pieces. Record: <a href="steps_pll_shi2007_block_reshape.html">step by step</a>, <a href="eval_block_reshape.pdf">comparison</a>. The same three designs on Qwen3.5-9B are in section 5.</p>
""")
H.append(qwen_section())
H.append(think_section())
H.append(route_section())
H.append("""
<h2>Limits and open points</h2>
<ul>
<li>Single moves cannot re-plan a floorplan: when no one component can move with a gain, nothing happens. <code>opamp_miller</code> is such a case.</li>
<li>The divider of <code>ldo_leung2004</code> has two stripe lengths; the generator keeps one length per row, so it has no other shape than the one in place. A shape with the
two groups side by side is not supported.</li>
<li>The search ranks by outline and estimated wire, not by performance: in the compacted LDO the load regulation got worse. The debugger's target round is the place that would catch
this; it was off in these runs, as in the runs they are compared with.</li>
<li>deepseek-flash without thinking often wanders in read-only calls in the optimisation round. The round is limited to 26 calls and what it leaves worse is put back.</li>
<li>Not rerun: the 41-design fixed-policy regression, and a hierarchical design from scratch with DeepSeek (the PLL test reuses the block layouts of an earlier run). The new steps are on by default (<code>OLA_COMPACTION_ROUNDS=0</code>,
<code>OLA_ROUTING_MOVE_ROUNDS=0</code> switch them off).</li>
</ul>

<h2>Files</h2>
<ul>
<li>Step-by-step records (every model call, tool result and picture): <a href="steps_areaopt3_ldo_leung2004.html">ldo_leung2004, final version</a>,
<a href="steps_areaopt3_opamp_miller.html">opamp_miller, final version</a>, <a href="steps_areaopt_resume_ldo_leung2004.html">ldo_leung2004 from the 12:21 floorplan</a>,
<a href="steps_areaopt_base_opamp_miller.html">opamp_miller without the two steps</a>. The new stage is the section "Stage: compaction"; the optimisation round is at the end of "Stage: routing".</li>
<li>Comparison with layout pictures and full simulation tables: <a href="eval_area_routing.pdf">eval_area_routing.pdf</a> (<a href="eval_area_routing.html">HTML</a>,
<a href="eval_area_routing.md">table</a>), <a href="eval_same_floorplan.pdf">eval_same_floorplan.pdf</a> (<a href="eval_same_floorplan.html">HTML</a>).</li>
<li>Numbers: <a href="eval_area_routing.json">eval_area_routing.json</a>, <a href="eval_same_floorplan.json">eval_same_floorplan.json</a>,
<a href="pull_in_on_finished_layouts.json">pull_in_on_finished_layouts.json</a>.</li>
<li>Code: <code>ola/compact.py</code> (search), <code>ola/tools.py</code> (<code>move_options</code>, <code>move_component</code>, <code>pull_in_wires</code>), <code>ola/workflow.py</code>
(<code>Run.compaction</code>, <code>Run.routing_moves</code>), tests <code>tests/compaction_test.py</code>, <code>tests/compaction_flow_test.py</code>.</li>
</ul>
<p class="dim">Hosted-model use for this evaluation: eight runs, 132.7 M tokens in all (three pairs while the steps were being completed, one run without the steps, one from the 12:21 floorplan).</p>
</body></html>""")
open(os.path.join(D, "index.html"), "w").write("\n".join(H))
print("wrote", os.path.join(D, "index.html"), os.path.getsize(os.path.join(D, "index.html")) // 1024, "kB")
