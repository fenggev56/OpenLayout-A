"""A fixed, non-LLM layout policy through the same tools the agents use (no reference data): group by type / size,
common-centroid rows, one vertical stack, every net on its own met3 column in the right channel (`auto_route`).

It proves that the tools alone can produce a DRC / LVS clean layout, it is the baseline the agents are compared with, and the
hierarchical flow falls back to it for a block whose agent run does not end clean (the report says so).
"""
import json, os

from . import design as D, state as S, engine as E, tools as TL


def _grid_groups(d, order):
    """The grid build (Engine.style, build = "grid") wires a component inside, over its rows. So the MOS groups of one polarity
    and body become ONE component, a row per group: the rows that hang on the supply (tail and bias devices, mirrors) next to
    their rail, the others after them (NMOS: rail at the bottom; PMOS: at the top). A row is made of units of two fingers with
    the sources outside (S D S), in the group's common-centroid order: every drain lies between two gates of its own device
    and all diffusion is shared. Odd finger counts keep single fingers. -> (order, {key: rows})"""
    from . import patterns as PT
    mos, rest = {}, []
    for key, devs in order:
        if key[0] in ("nfet", "pfet") and all(d.units[x].get("model") and "g5v0d10v5" not in d.units[x]["model"] or True for x in devs):
            mos.setdefault((key[0], d.units[devs[0]]["body"]), []).append((key, devs))
        else:
            rest.append((key, devs))
    out, rows_of = [], {}
    for (kind, body), groups in mos.items():
        def on_rail(devs):
            return sum(d.devices[x]["S"] == body for x in devs) / len(devs)
        groups = sorted(groups, key=lambda g: -on_rail(g[1]))
        rows = []
        for _, devs in groups:
            by_size = {}
            for x in devs:
                by_size.setdefault(tuple(d.units[x]["size"]), []).append(x)
            for size, xs in by_size.items():
                cnt = [(x, d.units[x]["count"]) for x in xs]
                ref = next((x for x in xs if d.devices[x]["G"] == d.devices[x]["D"]), None)
                style = "center_ref" if ref else "common_centroid"
                if all(c % 2 == 0 for _, c in cnt) and sum((c // 2) % 2 for _, c in cnt) <= 1:      # at most one odd group: it takes the middle
                    seq = [t for t in PT.row_sequence([(x, c // 2) for x, c in cnt], style, ref=ref) for _ in (0, 1)]
                else:
                    seq = PT.row_sequence(cnt, style, ref=ref)
                rows.append(["DUM"] + seq + ["DUM"])
        if kind == "pfet":
            rows = rows[::-1]
        key = (kind, ("grid", body))
        out.append((key, [x for _, devs in groups for x in devs]))
        rows_of[key] = rows
    order2 = sorted(out + rest, key=lambda kv: ({"nfet": 0, "res": 1, "pnp": 2, "cap": 3, "pfet": 4}[kv[0][0]], -len(kv[1])))
    return order2, rows_of


def run(name, run_dir, verbose=True, design=None, uneven_caps=False):
    d = design or D.Design(name)
    st = S.StateStore(d.name, run_dir)
    eng = E.Engine(d, st, os.path.join(run_dir, "work"), fold=d.d.get("level") != "pll_block")
    tb = TL.Toolbox(d, st, eng, run_dir)
    tb.measure_currents()

    def call(_t, **a):
        r = tb.call("worker", _t, a)
        if verbose:
            print(f"  {_t}({json.dumps(a)[:120]}) -> {json.dumps(r)[:260]}")
        assert r["ok"], r
        return r
    tb.stage = "floorplan"
    # one component per matched set (devices linked by the matching notes), the rest by type and size
    key = lambda n: (d.units[n]["type"], tuple(d.units[n]["size"]), d.units[n]["body"], d.units[n].get("top"))
    root = {n: n for n in d.units}
    def find(n):
        while root[n] != n:
            n = root[n]
        return n
    for a_, b_ in d.matched_pairs():
        if a_ in root and b_ in root and key(a_)[0] == key(b_)[0] and key(a_)[2:] == key(b_)[2:]:
            root[find(a_)] = find(b_)
    matched = d.matched_devices()
    groups = {}
    for n in d.units:
        g = ("set", find(n)) if n in matched else ("rest",) + key(n)
        groups.setdefault((key(n)[0], g), []).append(n)
    names, sizes = [], []
    y = 0.0
    placed_, y_prev = [], 0.0
    rank_t = {"nfet": 0, "res": 1, "pnp": 2, "cap": 3, "pfet": 4}
    order = sorted(groups.items(), key=lambda kv: (rank_t[kv[0][0]], -len(kv[1])))
    grid_rows = {}
    if (st.s.get("style") or {}).get("build") == "grid":
        order, grid_rows = _grid_groups(d, order)
    lonely = [p_ for p_ in d.pins if not d.nets[p_]["connections"]]
    for i, (key, devs) in enumerate(order):
        cn = f"C{i}"
        names.append(cn)
        kind = key[0]
        call("create_component", name=cn, devices=devs)
        if key in grid_rows:                               # the grid build: all MOS rows of one polarity and body in one stack
            r = call("make_array", component=cn, rows=grid_rows[key])
            r = call("add_tap", component=cn)
            for p_ in list(lonely):                        # a supply pin no device uses: it exists only as a guard ring
                want = {"pfet": "p", "nfet": "nw"}.get(kind)
                if want and p_ not in [x.split(":")[1] for x in r["rings_inner_to_outer"]] and (want == "p") == (p_ == d.ground):
                    r = call("add_guard_ring", component=cn, type=want, net=p_)
                    lonely.remove(p_)
            if placed_:
                y = round(max(y, y_prev + max(1.3, tb.eng.min_gap(placed_[-1], cn))), 3)
            call("set_box", component=cn, x=0, y=y)
            placed_.append(cn)
            y_prev = round(y + r["size_um"][1], 3)
            y = round(y_prev + 1.3, 3)
            sizes.append(r["size_um"])
            continue
        diode = kind in ("nfet", "pfet") and any(d.devices[x]["G"] == d.devices[x]["D"] for x in devs)
        total = sum(d.units[x]["count"] for x in devs)
        nrows = max(1, round(total ** 0.5)) if kind in ("cap", "pnp") and total > 4 else 1
        if kind in ("nfet", "pfet") and total >= 4 and all(d.units[x]["count"] % 2 == 0 for x in devs):
            nrows = max(1, int(os.environ.get("OLA_SCRIPTED_MOS_ROWS", "1")))   # test option: transistor arrays in two rows (mirrored row pairs)
        lone = kind == "cap" and not any(x in matched for x in devs)       # FP-12: no dummies on an unmatched capacitor
        call("make_array", component=cn, pattern="center_ref" if diode else "common_centroid", n_rows=nrows, dummies=kind != "pnp" and not lone)
        if kind in ("nfet", "pfet") and nrows == 1 and total >= 64:
            # a large array (a pass device of hundreds or thousands of fingers) in one row is millimetres wide: as many rows as
            # make it about square
            # make it about square; a device that carries a load current takes the row count with the shortest current path
            # (Engine.current_path_estimate). The rows must divide the finger count of every device
            import math as _m
            w1, h1 = tb.eng.size(cn)
            g_ = d.row_gcd(devs)
            divs = [k for k in range(1, g_ + 1) if g_ % k == 0 and k <= total // 2] or [1]
            est = tb.eng.current_path_estimate(cn)
            n2 = (max(est.values(), key=lambda e: e["wire_ohm"])["best_rows"] if est
                  else min(divs, key=lambda k: abs(_m.log(k / max(1.0, (w1 / max(h1, 1.0)) ** 0.5)))))
            if n2 >= 2:
                call("make_array", component=cn, pattern="center_ref" if diode else "common_centroid", n_rows=n2, dummies=True)
        if uneven_caps and kind == "cap" and not any(x in matched for x in devs) and sum(d.units[x]["count"] for x in devs) % 3:
            call("make_array", component=cn, n_rows=3, uneven=True)        # test option: rows of unequal length (an L-shaped array)
        r = call("add_tap", component=cn) if kind != "pnp" else call("get_metrics", scope=cn)["metrics"]
        for p_ in list(lonely):                       # a supply pin no device uses: it exists only as a guard ring
            want = {"pfet": "p", "nfet": "nw"}.get(kind)
            if want and p_ not in [x.split(":")[1] for x in r["rings_inner_to_outer"]] and (want == "p") == (p_ == d.ground):
                r = call("add_guard_ring", component=cn, type=want, net=p_)
                lonely.remove(p_)
        if placed_:                                         # two wells of 5 V devices need 2.0 um, not the usual 1.27
            y = round(max(y, y_prev + max(1.3, tb.eng.min_gap(placed_[-1], cn))), 3)
        call("set_box", component=cn, x=0, y=y)
        placed_.append(cn)
        y_prev = round(y + r["size_um"][1], 3)
        y = round(y_prev + 1.3, 3)
        sizes.append(r["size_um"])
    # a block of passives only: side by side when that box is smaller than the stack (a capacitor beside its resistor)
    passive = all(k[0] in ("cap", "res") for k, _ in order)
    side = passive and len(names) > 1 and sum(w for w, _ in sizes) * max(h for _, h in sizes) < max(w for w, _ in sizes) * sum(h for _, h in sizes)
    if len(names) > 1:
        call("arrange", rows=[names] if side else [[n] for n in names], gap=1.0 if side else 0.3)
    fp = call("check_rules", stage="floorplan")
    tb.stage = "placement"
    for n in names:
        tb.current_component = n
        call("run_drc", scope=n)
    pl = call("check_rules", stage="placement")
    tb.stage = "routing"
    for step in (tb.keep_axis, tb.keep_sides):            # matched nets (generation 5): the axis exact, each net of a pair on one side
        try:
            step()
        except Exception:
            pass
    if not tb.routing_gaps()["open"] and grid_rows:        # every net is already joined inside the grid components: only the
        ar = {"failed": [], "still_open_nets": [], "pins_missing": list(d.pins)}       # pin labels are missing, no column is needed
    else:
        ar = call("auto_route")                           # one met3 column per net in the right channel, critical nets nearest
    if ar["failed"] or ar["still_open_nets"] or ar.get("pins_missing"):
        cr = call("complete_routing")                     # the last-resort router closes what the bus router could not reach
        ar = {**ar, "failed": cr["failed"], "still_open_nets": cr.get("still_open_nets", tb.routing_gaps()["open"]), "completed_by_engine": cr}
    assert not ar["failed"] and not ar["still_open_nets"], ar
    tr = call("trim_wires")                               # no wire past its last connection (RT-23)
    for a, b in d.matched_net_pairs():
        tb.call("worker", "match_length", {"net_a": a, "net_b": b})        # may refuse (difference too large); the rule check reports it
    try:
        tb.auto_mirror_routes()                           # single nets beside one half of a matched pair (does nothing when mirrored)
    except Exception:
        pass
    try:
        tb.auto_equalise()                                # a pair coupling unequally to a net nothing resets: made equal there
    except Exception:
        pass
    try:
        nulled = tb.auto_null_offset()                    # with OLA_BALANCE=1: the offset that is left, cancelled against the bench
    except Exception as e:
        nulled = {"skipped": repr(e)[:200]}
    drc = call("run_drc", scope="all", tool="both")
    lvs = call("run_lvs")
    ex = call("extract")
    rt = call("check_rules", stage="routing")
    tb.stage = "verification"
    png = call("render", scope="all")
    tb.stage = "floorplan"
    call("render", scope="floorplan")
    summary = {"design": name, "magic_drc": drc["magic"]["count"], "klayout_drc": drc["klayout"]["count"], "lvs": lvs["result"],
               "floorplan": fp["summary"], "placement": pl["summary"], "routing": rt["summary"], "image": png["image"],
               "final": tb.t_get_metrics("routing")["metrics"].get("final"), "matched_C": ex["matched_nets"],
               "trimmed_um": tr.get("trimmed_um"), "null_offset": nulled}
    return summary, tb
