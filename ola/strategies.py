"""Layout strategies: recipes that need no model, tried by the debugger on a block that has a ticket.

A strategy builds a complete candidate layout of a block from its netlist alone (which devices form a stage is read from the
hierarchy and from who drives whom), with the same tools the agents use. The debugger measures every clean candidate the same
way as any other layout (module-level simulation, debug.measure_block) and keeps the best one only if it beats the layout in
place. So a strategy is expertise in executable form: it can be wrong for a design and costs nothing then; where it works it
is found without a single model call, on every design, and the lesson log says which strategy won where.

  stages_of(design)                     {stage name: [devices]} in signal order: the leaf instances that hold N and P transistors
  STRATEGIES                            name -> how the stage cells and the other components are arranged
  build(design, name, wd)               one candidate: (layout state, info) or (None, why)
  improve(top, spec, design, meas0, wd, home)   all strategies; the best clean candidate that beats meas0 by more than 2 points
To add one: a function rows(cells, extras) -> arrange rows, registered in STRATEGIES.
"""
import json, os, re, shutil
from concurrent.futures import ThreadPoolExecutor


def stages_of(D):
    """Stages of a block: transistors grouped by the instance they come from; a group with N and P devices is a stage. A block
    that is itself one such instance is one stage. Ordered along the signal: a stage follows the one whose output drives it."""
    groups = {}
    for n, d in D.devices.items():
        if d["type"] in ("nfet", "pfet") and n in D.units:
            groups.setdefault(tuple((d.get("path") or [n])[:-1]), []).append(n)
    both = lambda ds: {D.devices[x]["type"] for x in ds} == {"nfet", "pfet"}
    st = {k: v for k, v in groups.items() if both(v)}
    if not st:
        allm = [x for v in groups.values() for x in v]
        st = {("S",): allm} if allm and both(allm) else {}
    names, used = {}, set()
    for k in st:
        nm = re.sub(r"[^A-Za-z0-9]", "", "".join(k[-2:]) if k else "S")[-10:] or "S"
        while nm in used or nm in D.devices:
            nm += "x"
        used.add(nm)
        names[k] = nm
    quiet = lambda n: D.net_type(n) in ("supply", "bias")
    out_nets = {k: {D.devices[x][t] for x in v for t in "DS" if not quiet(D.devices[x][t])} for k, v in st.items()}
    in_nets = {k: {D.devices[x]["G"] for x in v if not quiet(D.devices[x]["G"])} for k, v in st.items()}
    order, left = [], list(st)
    while left:
        cur = left.pop(0)
        order.append(cur)
        while True:
            nxt = next((k for k in left if (out_nets[cur] - in_nets[cur]) & in_nets[k]), None)
            if nxt is None:
                break
            left.remove(nxt)
            order.append(nxt)
            cur = nxt
    return {names[k]: st[k] for k in order}


def _halves(cells):
    h = (len(cells) + 1) // 2
    return cells[:h], cells[h:][::-1]


STRATEGIES = {
    # stage cells in signal order in one row, everything else in a column at the end
    "stages_one_row": lambda cells, extras: [cells + ([extras] if extras else [])],
    # the chain folded into two rows (a ring closes at the fold), the rest beside the first row
    "stages_two_rows": lambda cells, extras: [r for r in (_halves(cells)[0] + ([extras] if extras else []), _halves(cells)[1]) if r],
    # two rows with the other components (coupling or load capacitors) in a row between them
    "stages_around_the_rest": lambda cells, extras: [r for r in (_halves(cells)[0], extras, _halves(cells)[1]) if r],
}
# the same arrangements with every stage as two stacked components (N below P) instead of one cell with shared poly
STRATEGIES.update({k + "_stacked": v for k, v in list(STRATEGIES.items())[:2]})


def build(D, name, wd, gap=0.4):
    from . import engine as E, tools as TL
    from .state import StateStore
    from .runlog import RunLog
    if any(u["type"] not in ("nfet", "pfet", "cap") for u in D.units.values()):
        return None, "the block holds resistors or bipolars: no stage strategy"
    stg = stages_of(D)
    if not stg:
        return None, "no stage (an instance with N and P transistors) in this block"
    shutil.rmtree(wd, ignore_errors=True)
    os.makedirs(wd)
    st = StateStore(D.name, wd)
    eng = E.Engine(D, st, os.path.join(wd, "work"))
    tb = TL.Toolbox(D, st, eng, wd, RunLog(wd))
    call = lambda t, **a: tb.call("worker", t, a)
    tb.stage = "floorplan"
    r = call("make_stages", stages=[{"name": k, "devices": v} for k, v in stg.items()], cell=not name.endswith("_stacked"))
    if r.get("errors"):
        return None, f"make_stages: {r['errors']}"
    cells = [v.get("cell") or v["stack"] for v in r["stages"].values()]
    extras, staged = [], {x for v in stg.values() for x in v}
    groups = {}
    for u, x in D.units.items():
        if u in staged:
            continue
        key = ("cap", x.get("top"), tuple(x.get("size", ()))) if x["type"] == "cap" else (x["type"], x.get("body"), tuple(x.get("size", ())))
        groups.setdefault(key, []).append(u)
    for i, (key, us) in enumerate(sorted(groups.items(), key=lambda kv: str(kv[0]))):
        cn = f"X{key[0][:3].upper()}{i}"
        e = call("create_component", name=cn, devices=us)
        if e.get("error"):
            return None, f"create_component {cn}: {e['error'][:120]}"
        call("make_array", component=cn, pattern="sequential", n_rows=1, dummies=False)
        call("add_tap", component=cn)
        extras.append(cn)
    a = call("arrange", rows=STRATEGIES[name](cells, extras), gap=gap)
    if a.get("error"):
        return None, f"arrange: {a['error'][:160]}"
    tb.stage = "placement"
    tb.stage = "routing"
    rs = call("route_stages")
    ar = call("auto_route")
    if ar.get("error"):
        return None, f"auto_route: {ar['error'][:160]}"
    drc, lvs = call("run_drc", scope="all", tool="both"), call("run_lvs")
    acc = eng.pin_access() if D.d.get("level") == "pll_block" else {}
    info = {"strategy": name, "stages": len(stg), "cells": sum(1 for v in r["stages"].values() if v.get("cell")),
            "route_stages": {"routed": len(rs.get("routed", [])), "partly": [x["net"] for x in rs.get("partly", [])]},
            "magic_drc": drc.get("magic", {}).get("count"), "klayout_drc": drc.get("klayout", {}).get("count"), "lvs": lvs.get("result"),
            "open_nets": ar.get("still_open_nets"), "pins_reachable": all(v and v["ok"] for v in acc.values())}
    ok = info["magic_drc"] == 0 and info["klayout_drc"] == 0 and lvs.get("match") and info["pins_reachable"]
    json.dump(st.s, open(os.path.join(wd, "layout_state.json"), "w"))
    return (st.s if ok else None), info


def improve(top, spec, D, meas0, wd, home, margin=2.0):
    """Every strategy on one block. -> {"tried": [...], "best": name or None, "state", "meas"}: the best clean candidate, when its
    measured gap is smaller than that of meas0 by more than `margin` points."""
    from . import debug as DBG
    g0 = DBG.gap(meas0)

    def one(name):
        try:
            state, info = build(D, name, os.path.join(wd, name))
            if state is None:
                return name, None, None, info if isinstance(info, dict) else {"strategy": name, "skipped": info}
            m = DBG.measure_block(top, spec, D, state, os.path.join(wd, name, "measure"), home)
            info.update(f_out_change_pct=DBG.gap(m), size_um=m.get("size_um"), switching_wire_C_fF=m.get("RT-18", {}).get("switching_wire_C_fF"))
            return name, state, m, info
        except Exception as e:
            return name, None, None, {"strategy": name, "error": repr(e)[:200]}
    with ThreadPoolExecutor(len(STRATEGIES)) as ex:
        res = list(ex.map(one, STRATEGIES))
    out = {"before_pct": g0, "tried": [r[3] for r in res], "best": None, "state": None, "meas": None}
    good = [r for r in res if r[1] is not None and DBG.gap(r[2]) is not None]
    if good and g0 is not None:
        b = min(good, key=lambda r: abs(DBG.gap(r[2])))
        if abs(DBG.gap(b[2])) < abs(g0) - margin:
            out.update(best=b[0], state=b[1], meas=b[2])
    return out
