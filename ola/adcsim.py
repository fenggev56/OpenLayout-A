"""Post-route simulation of an ADC (ngspice): the schematic and the extracted netlists under the testbenches of the evaluation set.

The benches are the dataset's own (eval_set/tools/adc_testbench, one task table per design in
eval_set/adc/<name>/reference/testbench/tb.json): tasks of the whole converter ("level": "top": a few DC conversions with
the compare pulses, timing margin and energy; sine records, static ramp, power) and tasks of one cell alone ("level":
"block": the comparator's decision time and systematic offset, an op-amp's loop gain, a sampling switch's on-resistance).
This module gives them the interface the hierarchical flow already uses for PLLs (ola/pllsim.py), so that the sign-off, the
block check (RT-19), the debugger and the report need no second code path:

  testbench(design)                    the task table of a design, or None (the design has no ADC bench)
  schematic_result(top, cwd, shared)   the quick top tasks on the junction schematic (once per run)
  post_route(name, pex, cwd, rc=...)   schematic + extracted views of the whole converter, the comparison, the nets with most wire C
  add_view(sim, name, view, net, cwd)  one more extracted view into that result
  module_sim(top, spec, ext, cwd, rc)  ONE block extracted inside the schematic of the whole converter under the quick top tasks,
                                       plus the block's own bench when the block is a cell that has one (the comparator, an op-amp)
  rules(sim), table(sim)               PS-11 / PS-10 rows and the markdown table of a result

How a result is judged. Every metric of a task says in tb.json which direction is better and how much it may change (percent
of the schematic value, an absolute amount such as 3 dB or 0.5 LSB, a floor, or "must not change" for output codes). The
change of a metric divided by its allowed change is its `ratio` (1.0 = at the limit). One number stands for a whole view:

  performance_index = 100 - 10 x (the largest ratio of any metric)        100 = like the schematic, 90 = at the limit

Its change against the schematic (in points = percent of 100) is the "headline change" the flow compares with RT-19 (a block
alone) and PS-10 (the whole design): within 10 points means every metric is within its own limit. The rows behind it
(`worse`: metric, schematic and post-layout value, ratio) go to the debugger and into the tickets, so an agent reads real
numbers, not the index.

The quick tasks take minutes per netlist; the complete set (sine records, the static ramp) takes hours on an extracted
netlist and runs only when OLA_ADC_TASKS names tasks (e.g. OLA_ADC_TASKS=dc,sine_nyq) or OLA_ADC_FULL=1.
"""
import importlib.util, json, os, re, threading, time
from concurrent.futures import ThreadPoolExecutor

from . import config as C

KEY = "performance_index"
LABEL = "performance index (100 = the schematic; the metric that used most of its allowed change counts, 10 points per full limit)"
POINTS_PER_LIMIT = 10.0
RATIO_CAP = 10.0                 # a metric that is lost entirely (not measurable, a wrong code) counts as ten limits
_B, _LOCKS, _GUARD = None, {}, threading.Lock()


def bench():
    """The bench module of the evaluation set (tools/adc_testbench/bench.py)."""
    global _B
    if _B is None:
        from . import pllsim as PS
        spec = importlib.util.spec_from_file_location("adc_bench", os.path.join(C.TEST_DATA, "adc_testbench", "bench.py"))
        m = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(m)
        os.environ.setdefault("ADCB_NGSPICE", PS.NGSPICE)
        os.environ.setdefault("PDKPATH", C.PDKPATH)
        _B = m
    return _B


def testbench(design):
    f = os.path.join(C.EVAL_SET, "adc", design["name"], "reference", "testbench", "tb.json")
    if not os.path.exists(f) or not os.path.exists(os.path.join(C.TEST_DATA, "adc_testbench", "bench.py")):
        return None
    try:
        tb = json.load(open(f))
    except Exception:
        return None
    return tb if tb.get("tasks") and tb.get("quick") else None


def available():
    from . import pllsim as PS
    return PS.available()


def bench_dirs(top):
    """Folders whose scripts and decks a simulation of `top` runs (for the cache key of ola/debug.py cached_module_sim)."""
    out = [os.path.join(C.EVAL_SET, "adc", top, "reference", "testbench")]
    b = os.path.join(C.TEST_DATA, "adc_testbench")
    for sub in ("src", "bench"):
        if os.path.isdir(os.path.join(b, sub)):
            out.append(os.path.join(b, sub))
    return [d for d in out if os.path.isdir(d)]


def tasks_for(tb, level="top", quick=True, cell=None):
    """The tasks to run: OLA_ADC_TASKS wins; else the quick list (the full list with OLA_ADC_FULL=1 and quick=False). For a block:
    the block tasks whose cells include `cell`."""
    if level == "block":
        return [t for t in tb.get("block_quick", []) if cell in (tb["tasks"][t].get("cells") or [])]
    env = [t for t in (os.environ.get("OLA_ADC_TASKS") or "").split(",") if t in tb["tasks"] and tb["tasks"][t]["level"] == "top"]
    if env:
        return env
    if not quick and os.environ.get("OLA_ADC_FULL") == "1":
        return [t for t in tb.get("full", tb["quick"]) if tb["tasks"][t]["level"] == "top"]
    return list(tb["quick"])


def bench_text(tb, tasks):
    return "ADC bench of the evaluation set, task" + ("s " if len(tasks) > 1 else " ") + ", ".join(tasks) + ": " + \
        "; ".join(tb["tasks"][t].get("what", t) for t in tasks)


def nodemap(name):
    """{schematic probe node: node of a flat netlist of OpenLayout-A}: a net `n` inside the instance path A/B is `xdut.xa.xb.n` in
    the bench's hierarchical deck and `A_B_n` in the flat schematic and in every netlist extracted from a layout."""
    f = os.path.join(C.DESIGNS_DIR, name, "hier.json")
    if not os.path.exists(f):
        return {}
    h = json.load(open(f))
    out = {}

    def walk(node):
        cell = h["cells"].get(node["cell"]) or {}
        ports = set(cell.get("ports") or [])
        nets = {n for i in cell.get("insts", []) for n in i.get("nodes", [])} - ports
        if node["path"]:
            for n in nets:
                out["xdut." + ".".join("x" + p.lower() for p in node["path"]) + "." + n.lower()] = "xdut." + "_".join(node["path"] + [n]).lower()
        for c in node.get("children", []):
            walk(c)
    walk(h["tree"])
    return out


def _view(name, tb, tasks, mode, folder, pex=None, nm=None):
    """The tasks one after the other on one netlist -> {metric: value, "runtime_s", "tasks": {task: seconds}} or {"error"}."""
    B = bench()
    out, secs, t0 = {}, {}, time.time()
    for t in tasks:
        try:
            r = B.run(name, t, mode, folder, pex=pex, nodemap=nm)
        except Exception as e:
            r = {"error": f"{type(e).__name__}: {str(e)[:300]}"}
        if "error" in r:
            return {"error": f"task {t}: {r['error']}", "runtime_s": round(time.time() - t0, 1), "log": os.path.join(folder, f"{mode}_{t}.log")}
        out.update(r["metrics"])
        secs[t] = r["seconds"]
    out["runtime_s"] = round(time.time() - t0, 1)
    out["tasks"] = secs
    return out


def simulate(design, views, cwd, quick=True, tasks=None):
    """views {"sch": anything, "pex": netlist, "rc": netlist} -> {view: metrics}. The schematic is the bench's own junction
    schematic (reference/variant_base/netlist.spice); an extracted view replaces the top cell by the netlist."""
    name = design["name"]
    tb = testbench(design)
    tasks = tasks or tasks_for(tb, "top", quick)
    nm = nodemap(name)

    def one(v):
        folder = os.path.join(os.path.abspath(cwd), v)
        if v == "sch":
            return v, _view(name, tb, tasks, "sch", folder)
        return v, _view(name, tb, tasks, "post", folder, pex={tb["top_cell"]: views[v]}, nm=nm)
    with ThreadPoolExecutor(max_workers=max(1, len(views))) as ex:
        return dict(ex.map(one, list(views)))


def _lock(key):
    with _GUARD:
        return _LOCKS.setdefault(os.path.abspath(key), threading.Lock())


def _cached(shared, fn):
    """Simulated once per file: the blocks of a run finish in parallel threads and share the schematic results."""
    with _lock(shared):
        if os.path.exists(shared):
            try:
                r = json.load(open(shared))
                if "error" not in r:
                    return r
            except Exception:
                pass
        r = fn()
        if "error" not in r:
            os.makedirs(os.path.dirname(shared), exist_ok=True)
            tmp = f"{shared}.{os.getpid()}.tmp"
            json.dump(r, open(tmp, "w"))
            os.replace(tmp, shared)
        return r


def schematic_result(top, cwd, shared=None):
    d = {"name": top}
    fn = lambda: simulate(d, {"sch": None}, cwd).get("sch", {"error": "no result"})
    return _cached(shared, fn) if shared else fn()


def judge(defs, sch, post, default_pct=20.0):
    """One row per metric both views can be compared on, worst first: how far the post-layout value moved in the bad direction,
    as a share of what tb.json allows (`ratio`; 1.0 = at the limit)."""
    rows = []
    for m, d in defs.items():
        a, b = sch.get(m), post.get(m)
        if not isinstance(a, (int, float)):
            continue
        row = {"metric": m, "schematic": round(a, 6), "post_layout": None if b is None else round(b, 6), "better": d.get("better", "lower")}
        if d.get("what"):
            row["what"] = d["what"]
        if not isinstance(b, (int, float)):
            row.update(ratio=RATIO_CAP, allowed="must be measurable", worse_by="not measurable after layout")
            rows.append(row)
            continue
        better, lim = d.get("better", "lower"), d.get("limit") or {}
        if better == "same":
            row.update(ratio=0.0 if abs(a - b) < 1e-9 else RATIO_CAP, allowed="must not change", worse_by=round(b - a, 6))
            rows.append(row)
            continue
        worse = (a - b) if better == "higher" else (b - a) if better == "lower" else (abs(b) - abs(a))
        if "abs" in lim:
            allow, txt = float(lim["abs"]), f"{lim['abs']} (absolute)"
        elif "min" in lim:
            allow, txt = max(a - float(lim["min"]), 1e-30), f"not below {lim['min']}"
        else:
            p = float(lim.get("pct", default_pct))
            allow, txt = abs(a) * p / 100.0, f"{p:g} %"
        ratio = 0.0 if worse <= 0 else (RATIO_CAP if allow <= 1e-30 else min(RATIO_CAP, worse / allow))
        row.update(ratio=round(ratio, 3), allowed=txt, worse_by=round(worse, 6))
        if abs(a) > 1e-30:
            row["change_pct"] = round((b - a) / abs(a) * 100, 2)
        rows.append(row)
    rows.sort(key=lambda r: -r["ratio"])
    return rows


def _defs(tb, tasks):
    return {m: d for t in tasks for m, d in tb["tasks"][t]["metrics"].items()}


def index_of(rows):
    return round(100.0 - POINTS_PER_LIMIT * max([r["ratio"] for r in rows] or [0.0]), 2)


def compare(res, tb, tasks, base="sch"):
    """Per extracted view: the change of every metric (percent), the rows of judge(), the metrics over their limit and the
    performance index (also written into the view, 100 into the schematic view)."""
    from . import checks as K
    dflt = K.rules().get("PS-10", {}).get("max_drop_pct", 20.0)
    defs, b, out = _defs(tb, tasks), res.get(base) or {}, {}
    if "error" not in b:
        b[KEY] = 100.0
    for v, r in res.items():
        if v == base or not isinstance(r, dict):
            continue
        if "error" in r or "error" in b:
            out[v] = {"error": r.get("error") or ("schematic: " + str(b.get("error")))}
            continue
        rows = judge(defs, b, r, dflt)
        r[KEY] = index_of(rows)
        chg = {x["metric"]: x["change_pct"] for x in rows if "change_pct" in x}
        chg[KEY] = round(r[KEY] - 100.0, 2)
        out[v] = {"change_pct": chg, "worse": [x for x in rows if x["ratio"] > 0][:12],
                  "over_limit": {x["metric"]: {"schematic": x["schematic"], "post_layout": x["post_layout"], "allowed": x["allowed"], "ratio": x["ratio"]}
                                 for x in rows if x["ratio"] > 1.0}}
    return out


def best_view(res):
    return "rc" if isinstance(res.get("rc"), dict) and "error" not in res["rc"] and res["rc"].get(KEY) is not None else "pex"


def post_route(name, pex, cwd, D=None, home=None, rc=None, sch=None, net_C=None, quick=False):
    """The post-route stage of one ADC layout (same shape as pllsim.post_route). None when the design has no bench."""
    d = {"name": name}
    tb = testbench(d)
    if tb is None or not available():
        return None
    t0 = time.time()
    tasks = tasks_for(tb, "top", quick)
    views = {"pex": pex, **({"rc": rc} if rc else {})}
    if sch is None or any(m not in sch for m in _defs(tb, tasks) if tb["tasks"]):
        got = simulate(d, {"sch": None, **views}, cwd, quick, tasks)
        if sch is not None and "error" in got.get("sch", {}):
            got["sch"] = sch
        res = got
    else:
        res = {"sch": dict(sch), **simulate(d, views, cwd, quick, tasks)}
    cmp_ = compare(res, tb, tasks)
    if net_C is None:
        from .engine import net_caps
        net_C = net_caps(pex)[0]
    big = []
    if D is not None:
        keep = lambda n: n in D.nets and D.net_type(n) not in ("supply", "bias")
        big = [{"net": n, "C_fF": round(c, 2), "class": D.net_type(n), "blocks": (home or {}).get(n, [])}
               for n, c in sorted(((n, c) for n, c in net_C.items() if keep(n)), key=lambda x: -x[1])[:12]]
    return {"bench": bench_text(tb, tasks), "views": res, "compare": cmp_, "most_wire_capacitance_fF": big, "headline": KEY, "headline_label": LABEL,
            "tasks": tasks, "kind": "adc", "design": name, "metric_defs": _defs(tb, tasks), "seconds": round(time.time() - t0, 1),
            "schematic": "the junction schematic of the evaluation set (reference/variant_base/netlist.spice: every transistor with drain / source areas)"}


def add_view(sim, name, view, net, cwd, quick=True):
    d = {"name": name}
    tb = testbench(d)
    tasks = sim.get("tasks") or tasks_for(tb, "top", quick)
    out = dict(sim, views=dict(sim["views"]))
    t0 = time.time()
    out["views"].update(simulate(d, {view: net}, cwd, quick, tasks))
    out["compare"] = compare(out["views"], tb, tasks)
    out["seconds"] = round(sim.get("seconds", 0) + time.time() - t0, 1)
    return out


def rules(sim):
    """PS-11 (the converter still converts) and PS-10 (no metric over its limit) from a post_route() result."""
    from . import checks as K
    if sim is None:
        return []
    view = best_view(sim["views"])
    post, sch, cp = sim["views"].get(view) or {}, sim["views"].get("sch") or {}, sim["compare"].get(view, {})
    if "error" in post or "error" in sch or "error" in cp:
        err = post.get("error") or sch.get("error") or cp.get("error")
        return [K._r("PS-11", False, {"simulation": str(err)[:300], "view": view}, "the bench runs on the extracted netlist")]
    lost = [w for w in cp.get("worse", []) if w["allowed"] in ("must not change", "must be measurable")]
    over = cp.get("over_limit") or {}
    big = sim.get("most_wire_capacitance_fF") or []
    return [K._r("PS-11", not lost, {"view": view, "changed": [{k: w[k] for k in ("metric", "schematic", "post_layout", "what") if k in w} for w in lost]},
                 "output codes and the number of compare pulses as in the schematic",
                 fix="a decision is made too late or on a wrong value: look at the timing rows of the same result (slowest decision, compare "
                     "slack, end of conversion) and at the nets of the comparator outputs, the clock of the comparator and the DAC top plates"),
            K._r("PS-10", not over, {"view": view, KEY: post.get(KEY), "metrics_over_their_limit": over,
                                     "worst_metrics": [{k: w[k] for k in ("metric", "schematic", "post_layout", "allowed", "ratio") if k in w} for w in cp.get("worse", [])[:6]],
                                     "nets_with_most_wire_capacitance": big[:8]},
                 "every metric within the change tb.json allows (percent, absolute amount or floor)",
                 fix="the rows say which metric moved; timing and energy follow the wire capacitance of the switching nets between blocks "
                     "(keep the blocks that share them side by side), offset and residue follow asymmetry between the two halves of a "
                     "differential path")]


def _fmt(x):
    if x is None:
        return "-"
    if isinstance(x, float) and abs(x - round(x)) < 1e-9 and abs(x) < 1e6:
        return str(int(round(x)))
    return f"{x:.4g}" if isinstance(x, float) else str(x)


def table(sim):
    v = sim["views"]
    sch = v.get("sch", {})
    ext = [(k, t) for k, t in (("pex", "Extracted C"), ("rc", "Extracted R+C")) if k in v]
    if "error" in sch or not ext:
        return [f"Post-route simulation failed: {sch.get('error') or 'no extracted view'}"]
    L = [f"Bench: {sim['bench']}. Schematic: {sim.get('schematic', '')}.", "",
         "| Metric | Better | Allowed change | Schematic | " + " | ".join(f"{t} | Change | Share of the allowed change" for _, t in ext) + " |",
         "|---|---|---|---|" + "---|---|---|" * len(ext)]
    rows = {e: {w["metric"]: w for w in judge(sim.get("metric_defs") or {}, sch, v[e])} if "error" not in v[e] else {} for e, _ in ext}
    names = [k for k in sch if k not in ("runtime_s", "tasks")]
    for k in names:
        w0 = next((rows[e][k] for e, _ in ext if k in rows[e]), {})
        row = f"| {k} | {w0.get('better', '-')} | {w0.get('allowed', '-')} | {_fmt(sch.get(k))} |"
        for e, _ in ext:
            if "error" in v[e]:
                row += f" failed: {str(v[e]['error'])[:60]} | - | - |"
                continue
            chg = sim["compare"].get(e, {}).get("change_pct", {})
            w = rows[e].get(k, {})
            row += f" {_fmt(v[e].get(k))} | {str(chg.get(k)) + ' %' if k in chg else '-'} | {w.get('ratio', '-')} |"
        L.append(row)
    L += ["", f"`{KEY}`: {LABEL}."]
    big = sim.get("most_wire_capacitance_fF") or []
    if big:
        L += ["", "Signal nets with the most wire capacitance (fF; the blocks whose devices the net touches): "
              + ", ".join(f"{b['net']} {b['C_fF']} ({'/'.join(b['blocks']) or '-'})" for b in big[:8]) + "."]
    return L


def _cell_netlist(ext, cell, out):
    """The extracted netlist of a block that is one cell, as the bench wants it: one subckt named after the cell (the substrate node
    Magic adds is tied to VSS)."""
    txt = re.sub(r"\n\+", " ", open(ext).read())
    L = []
    for l in txt.splitlines():
        t = l.split()
        if t and t[0].lower() == ".subckt":
            ports = [p for p in t[2:] if "=" not in p and p.upper() != "VSUBS"]
            L.append(f".subckt {cell} " + " ".join(ports))
        else:
            L.append(re.sub(r"\bVSUBS\b", "VSS", l))
    open(out, "w").write("\n".join(L) + "\n")
    return out


def block_bench(top, spec, ext, cwd, rc=None, shared_dir=None):
    """The block's own bench (a block task of tb.json) when the block is the layout of a cell that has one. Returns
    {"tasks", "schematic": {metric: v}, "module": {view: {metric: v}}} or None."""
    d = {"name": top}
    tb = testbench(d)
    cell = spec.get("cell") if spec.get("kind") == "cell" else None
    tasks = tasks_for(tb, "block", cell=cell) if cell else []
    if not tasks:
        return None
    cwd = os.path.abspath(cwd)
    os.makedirs(cwd, exist_ok=True)
    fn = lambda: _view(top, tb, tasks, "sch", os.path.join(shared_dir or cwd, "block_sch_" + cell))
    sch = _cached(os.path.join(shared_dir, f"block_schematic_{cell}.json"), fn) if shared_dir else fn()
    views = {"pex": ext, **({"rc": rc} if rc and os.path.exists(rc) else {})}

    def one(v):
        net = _cell_netlist(views[v], cell, os.path.join(cwd, f"cell_{v}.spice"))
        return v, _view(top, tb, tasks, "post", os.path.join(cwd, "block_" + v), pex={cell: net})
    with ThreadPoolExecutor(max_workers=len(views)) as ex:
        mod = dict(ex.map(one, list(views)))
    return {"tasks": tasks, "cell": cell, "what": "; ".join(tb["tasks"][t].get("what", t) for t in tasks), "schematic": sch, "module": mod}


def module_sim(top, spec, ext, cwd, sch=None, quick=True, rc=None):
    """ONE block extracted, everything else schematic, under the quick top tasks (the flat schematic of the design with the block's
    instances replaced: pllsim.module_netlist), plus the block's own bench when it has one. Same keys as pllsim.module_sim;
    "f_out_change_pct" is the headline change (the name is the PLL flow's): the change of the performance index in points."""
    from . import checks as K, pllsim as PS
    d = {"name": top}
    tb = testbench(d)
    if tb is None or not available():
        return None
    cwd = os.path.abspath(cwd)
    os.makedirs(cwd, exist_ok=True)
    t0 = time.time()
    tasks = tasks_for(tb, "top", True)
    if sch is None:
        sch = schematic_result(top, os.path.join(cwd, "sch"))
    if "error" in sch:
        return {"exercised": True, "error": f"the schematic did not simulate: {sch['error']}", "module": {}, "change_pct": {}, "view": "pex",
                "schematic": {}, "f_out_change_pct": None, "headline": KEY, "headline_label": LABEL}
    views = {"pex": PS.module_netlist(top, spec, ext, os.path.join(cwd, "module_pex.spice"), "VSS")}
    if rc and os.path.exists(rc):
        views["rc"] = PS.module_netlist(top, spec, rc, os.path.join(cwd, "module_rc.spice"), "VSS")
    shared = os.path.dirname(os.path.dirname(cwd)) if os.path.basename(os.path.dirname(cwd)).startswith("measure") else None
    with ThreadPoolExecutor(max_workers=2) as ex:
        f_top = ex.submit(simulate, d, views, cwd, True, tasks)
        f_blk = ex.submit(block_bench, top, spec, ext, cwd, rc, None)
        res, own = f_top.result(), f_blk.result()
    res = {"sch": dict(sch), **res}
    used = list(tasks)
    if own and "error" not in own["schematic"]:
        used += own["tasks"]
        res["sch"].update({k: v for k, v in own["schematic"].items() if k not in ("runtime_s", "tasks")})
        for v in list(res):
            if v == "sch" or "error" in res[v]:
                continue
            m = own["module"].get(v)
            if m is None:
                continue
            if "error" in m:
                res[v] = {"error": "the block's own bench: " + str(m["error"])}
            else:
                res[v].update({k: x for k, x in m.items() if k not in ("runtime_s", "tasks")})
    cmp_ = compare(res, tb, used)
    v = best_view(res)
    lim = K.rules().get("RT-19", {}).get("max_change_pct", 10.0)
    keep = lambda r: {k: x for k, x in r.items() if k not in ("tasks",)}
    out = {"exercised": True, "bench": bench_text(tb, used) + " (this block extracted, the other blocks schematic"
           + ("; and this block alone under its own bench)" if own else ")"), "view": v, "headline": KEY, "headline_label": LABEL,
           "schematic": keep(res["sch"]), "module": {vv: keep(r) for vv, r in res.items() if vv != "sch"},
           "change_pct": {vv: c.get("change_pct", {}) for vv, c in cmp_.items()}, "limit_pct": lim,
           "worse": {vv: c.get("worse", []) for vv, c in cmp_.items()}, "tasks": used, "seconds": round(time.time() - t0, 1)}
    if "error" in res.get(v, {}):
        out["error"] = res[v]["error"]
    out["f_out_change_pct"] = out["change_pct"].get(v, {}).get(KEY)
    return failed_as_lost(out)


def failed_as_lost(ms):
    """A bench that runs on the schematic and does not run with this block extracted (no decision edges to measure, no
    convergence) is the worst result, not a missing one: without this the block got no ticket. The error text is the evidence."""
    if not ms or not ms.get("exercised") or ms.get("f_out_change_pct") is not None or not ms.get("schematic") or not ms.get("error"):
        return ms
    v = ms.get("view") or "pex"
    row = {"metric": "the bench itself", "schematic": "runs", "post_layout": "does not run", "better": "same", "ratio": RATIO_CAP, "allowed": "must be measurable",
           "worse_by": "not measurable after layout", "what": str(ms["error"])[:240]}
    ms = dict(ms, f_out_change_pct=-POINTS_PER_LIMIT * RATIO_CAP, bench_failed=True)
    ms["change_pct"] = dict(ms.get("change_pct") or {}, **{v: {KEY: ms["f_out_change_pct"]}})
    ms["worse"] = dict(ms.get("worse") or {}, **{v: [row]})
    return ms
