"""The debugger: read-only triage of post-layout results into tickets, for the stage and block that own the cause.

A ticket says what is wrong, on what evidence, who owns it (a block and the stage to reopen, the top level, or the tools),
what to do, and what fixing it is worth. Nothing here changes a layout: the flow reopens the owner with the ticket as part
of its task (PllRun in ola/pllflow.py) and keeps the new layout only when the measured gap got smaller.

  measure_block(top, spec, design, state, wd, home)   extraction (C and R+C), the module-level simulation (this block extracted,
                                                      the rest of the design schematic), parasitics of the feedback-loop nets,
                                                      routed length against the box around each net's pins
  block_ticket(block, design, meas)                   the ticket of one block, or None when it is within the limit of RT-19
  top_tickets(name, meas, sim)                        tickets of a whole design: the blocks by what each costs alone, the top-level
                                                      wiring when the blocks do not explain the gap, and tool defects (PS-04)
  text(ticket)                                        the ticket as the agents read it
  lesson(...)                                         one line into skills/learned/lessons.jsonl: cause, fix tried, measured result
"""
import json, os, re, time

from . import config as C

KNOW = os.path.join(C.ROOT, "knowledge", "parasitics.json")
LESSONS = os.path.join(C.ROOT, "skills", "learned", "lessons.jsonl")


def learned(key, default):
    """A number distilled from finished designs (scripts/distill_parasitics.py), or the default."""
    try:
        return json.load(open(KNOW))["numbers"].get(key, default)
    except Exception:
        return default


def net_geometry(eng):
    """{net: routed length, the box around its terminals, routed length / half perimeter of that box}."""
    L, box = {}, {}
    for w in eng.s["wires"]:
        x0, y0, x1, y1 = w["rect"]
        L[w["net"]] = L.get(w["net"], 0.0) + max(x1 - x0, y1 - y0)
    for t in eng.terminals():
        r = t["rect"]
        cx, cy = (r[0] + r[2]) / 2, (r[1] + r[3]) / 2
        b = box.setdefault(t["net"], [cx, cy, cx, cy])
        b[0], b[1], b[2], b[3] = min(b[0], cx), min(b[1], cy), max(b[2], cx), max(b[3], cy)
    out = {}
    for n, b in box.items():
        hp = (b[2] - b[0]) + (b[3] - b[1])
        out[n] = {"routed_um": round(L.get(n, 0.0), 1), "pin_box_um": [round(b[2] - b[0], 1), round(b[3] - b[1], 1)], "half_perimeter_um": round(hp, 1),
                  "detour": round(L.get(n, 0.0) / hp, 2) if hp > 1.0 else None}
    return out


def _sha(*parts):
    import hashlib
    h = hashlib.sha1()
    for x in parts:
        h.update((x if isinstance(x, bytes) else str(x).encode()) + b"\x00")
    return h.hexdigest()


def _netlist_digest(path):
    """Digest of what a netlist IS, not of how it was written down. Magic writes the capacitors of the same layout in another
    order (and so with other numbers in their names) from one extraction to the next: measured on two extractions of one block
    layout, 2026-12-01. So: no comment lines, continuation lines joined, element names dropped, the two nodes of a capacitor or
    resistor in sorted order, and the lines sorted. Capacitor values count to three significant digits (the fifth digit of a
    node capacitance also moved between two extractions of one layout, 0.39418 against 0.39419 fF), and capacitors below
    1e-3 fF do not count. Two netlists with the same digest hold the same devices and resistors between the same nodes, and
    capacitors that agree within 0.5 %: the difference between two extractions of the same layout, not between two layouts."""
    if not path or not os.path.exists(path):
        return "none"
    lines = []
    for l in open(path, errors="replace"):
        l = l.rstrip()
        if not l.strip() or l.startswith("*"):
            continue
        if l.startswith("+") and lines:
            lines[-1] += " " + l[1:].strip()
        else:
            lines.append(l.strip())
    out = []
    for l in lines:
        t = l.split()
        c = t[0][0].upper()
        if c == "C" and len(t) >= 4:
            try:                                                  # capacitors: three significant digits, nothing below 1e-3 fF
                from .engine import cap_fF
                v = cap_fF(t[3])
                if v < 1e-3:
                    continue
                out.append(" ".join([c] + sorted(t[1:3]) + [f"{v:.3g}f"] + t[4:]))
            except Exception:
                out.append(" ".join([c] + sorted(t[1:3]) + t[3:]))
        elif c == "R" and len(t) >= 4:
            out.append(" ".join([c] + sorted(t[1:3]) + t[3:]))
        elif c in "XMDQLVI":
            out.append(" ".join([c] + t[1:]))
        else:
            out.append(" ".join(t))
    return _sha("\n".join(sorted(out)))


def bench_fingerprint(PS, top):
    """Everything outside the block layout that a module-level simulation of `top` reads: the bench record, the design folder
    (schematic, hierarchy), the bench scripts, the simulation code. A change in any of them makes a new cache key."""
    parts = [getattr(PS, "__name__", "?"), json.dumps(PS.testbench({"name": top}), sort_keys=True, default=str)]
    files = [getattr(PS, "__file__", None), os.path.join(os.path.dirname(os.path.abspath(__file__)), "postsim.py"),
             os.path.join(C.TEST_DATA, "adc_testbench", "bench.py") if getattr(PS, "__name__", "").endswith("adcsim") else None]
    dd = os.path.join(C.DESIGNS_DIR, top)
    if os.path.isdir(dd):
        files += [os.path.join(dd, f) for f in sorted(os.listdir(dd)) if f.endswith((".spice", ".json", ".sp", ".cir"))]
    for f in files:
        if f and os.path.isfile(f) and os.path.getsize(f) < 16e6:
            parts.append(os.path.basename(f) + ":" + _sha(open(f, "rb").read()))
    for d in (getattr(PS, "bench_dirs", lambda t: [])(top) or []):       # scripts of the bench: by name, size and time (they are many)
        for root, _, fs in sorted(os.walk(d)):
            if "__pycache__" in root:
                continue
            for f in sorted(fs):
                if f.endswith((".py", ".json", ".sp", ".spice", ".cir", ".inc")):
                    q = os.path.join(root, f)
                    parts.append(f"{os.path.relpath(q, d)}:{os.path.getsize(q)}:{int(os.path.getmtime(q))}")
    return _sha(*parts)


def cached_module_sim(PS, top, spec, pex, rc, cwd, sch, quick=True):
    """PS.module_sim, or its stored result when the SAME extracted netlists were simulated in the SAME bench before (in any run).
    The key is made of what the simulation reads, never of where the layout came from: so it holds for a resumed run, a block
    taken over unchanged, a debugger round that ends on a layout seen before, and for every circuit type and bench."""
    if not C.MEASURE_CACHE:
        return PS.module_sim(top, spec, pex, cwd, sch=sch, quick=quick, rc=rc)
    inst = [{"name": i.get("name"), "netmap": i.get("netmap"), "devmap": i.get("devmap")} for i in spec.get("instances", [])]
    schk = {k: v for k, v in (sch or {}).items() if k not in ("runtime_s", "tasks", "log", "cwd")} if isinstance(sch, dict) else sch
    key = _sha("v1", top, _netlist_digest(pex), _netlist_digest(rc), json.dumps(inst, sort_keys=True, default=str),
               json.dumps(schk, sort_keys=True, default=str), bool(quick), bench_fingerprint(PS, top))
    f = os.path.join(C.RUNS_DIR, "_cache", "module_sim", top, key + ".json")
    if os.path.exists(f):
        try:
            got = json.load(open(f))
            ms = got["module_sim"]
            ms["from_cache"] = {"key": key, "simulated_in": got.get("cwd"), "simulated_at": got.get("when"), "seconds_saved": got.get("seconds")}
            return ms
        except Exception:
            pass
    t0 = time.time()
    ms = PS.module_sim(top, spec, pex, cwd, sch=sch, quick=quick, rc=rc)
    txt = json.dumps(ms, default=str)
    # only a result the simulator arrived at is kept: not a missing bench, and not a run that was cut off from outside
    if isinstance(ms, dict) and ms.get("exercised") is not None and not any(w in txt.lower() for w in ("timeout", "timed out", "killed", "no space left", "memoryerror")):
        try:
            os.makedirs(os.path.dirname(f), exist_ok=True)
            tmp = f + f".{os.getpid()}.tmp"
            json.dump({"module_sim": ms, "cwd": os.path.abspath(cwd), "when": time.strftime("%Y-%m-%d %H:%M:%S"), "seconds": round(time.time() - t0, 1),
                       "block": spec.get("design_name"), "top": top}, open(tmp, "w"), indent=1, default=str)
            os.replace(tmp, f)
        except Exception:
            pass
    return ms


def measure_block(top, spec, design, state, wd, home, quick=True):
    """Everything the triage needs about one block layout (a layout state), written to <wd>/measure.json."""
    from . import hiersim as HS, parasitics as P, checks as K
    from .engine import Engine
    PS = HS.of(top)
    from .state import StateStore
    os.makedirs(wd, exist_ok=True)
    st = StateStore(design.name, wd)
    st.s = state
    eng = Engine(design, st, os.path.join(wd, "work"))
    t0 = time.time()
    ex = eng.extract(rc=True)
    pex, rc = ex["files"]["pex"], ex["files"].get("rc")
    out = {"block": spec.get("design_name"), "rc_extraction": "ok" if rc else (ex.get("rc_extraction") or "failed"),
           "files": {"pex": pex, "rc": rc}, "net_wire_C_fF": {n: round(float(v), 3) for n, v in (ex.get("net_C_fF") or {}).items()}}
    ms = None
    if os.environ.get("OLA_MODULE_SIM") != "0" and PS.testbench({"name": top}) is not None and PS.available():
        sch = PS.schematic_result(top, os.path.join(home, "sim", "sch"), os.path.join(home, "sim", "schematic_result.json"))
        ms = cached_module_sim(PS, top, spec, pex, rc, os.path.join(wd, "sim"), sch, quick=quick)
    out["module_sim"] = ms
    loop = sorted(K.all_loop_nets(design))
    rep = P.report(design, pex, rc, nets=loop or None, top=12)
    geo = net_geometry(eng)
    for r in rep["nets"]:
        r.update(geo.get(r["net"], {}))
    out["nets"] = rep["nets"]
    out["net_geometry"] = geo
    out["supply_paths"] = rep.get("supply_paths", {})
    rt18, tot = K.wire_load(eng, ex)
    out["RT-18"] = {"status": rt18["status"], "switching_wire_C_fF": tot, "feedback_loop_nets": rt18["measured"].get("feedback_loop_nets")}
    bb = eng.layout_bbox()
    out["size_um"] = [round(bb[2] - bb[0], 2), round(bb[3] - bb[1], 2)]
    out["seconds"] = round(time.time() - t0, 1)
    json.dump(out, open(os.path.join(wd, "measure.json"), "w"), indent=1, default=str)
    return out


def without_wire_c(src, out, nets=None):
    """A copy of an extracted netlist without its wire capacitors: all of them, or those with a terminal on one of `nets`
    (names as in the netlist, any case). Devices, and with them the junction and gate capacitance, stay. -> number removed."""
    want = None if nets is None else {n.lower() for n in nets}
    L, n = [], 0
    for l in re.sub(r"\n\+", " ", open(src).read()).splitlines():
        t = l.split()
        if t and t[0][0] in "Cc" and len(t) >= 4 and (want is None or t[1].lower() in want or t[2].lower() in want):
            n += 1
            continue
        L.append(l)
    os.makedirs(os.path.dirname(os.path.abspath(out)), exist_ok=True)
    open(out, "w").write("\n".join(L) + "\n")
    return n


def ablation_groups(design, wire_c, most=8, loops=3):
    """Which groups of nets to leave out, for any circuit: everything; each feedback loop of the block itself (a latch, a
    cross-coupled pair, a ring: the `loops` with the most wire); all its loop nets, those of the parent's loop included; the
    signal nets with the most wire; and what is left when the largest named group is taken away."""
    from . import checks as K
    sig = [n for n in wire_c if n in design.nets and design.net_type(n) not in ("supply", "bias")]
    G, seen = [("all", "all wire capacitance", None)], set()

    def add(key, what, nets):
        nets = sorted(n for n in nets if n in sig)
        if nets and len(nets) < len(sig) and tuple(nets) not in seen:
            seen.add(tuple(nets))
            G.append((key, what, nets))
    own = sorted(K.loop_nets(design, groups=True), key=lambda g: -sum(wire_c.get(n, 0.0) for n in g))
    for i, g in enumerate(own[:loops]):
        add(f"own_loop_{i + 1}", "one feedback loop inside this block (a latch, a cross-coupled pair or a ring)", g)
    if len(own) > 1:
        add("own_loops", "the feedback loops inside this block", [n for g in own for n in g])
    add("loop", "the nets of the feedback loops, the loop of the whole design through this block included", K.all_loop_nets(design))
    add("heaviest", "the signal nets with the most wire", sorted(sig, key=lambda n: -wire_c[n])[:max(4, min(most, len(sig) // 3))])
    if len(G) > 1:
        big = max(G[1:], key=lambda g: len(g[2]))
        add("others", f"every signal net except {big[1]}", set(sig) - set(big[2]))
    return G


def wire_c_ablation(top, spec, design, meas, wd, home, quick=True):
    """The measured cause of a block that is over its limit: its module-level simulation again (C-only view), each time with the
    wire capacitance of one group of nets left out (ablation_groups; the runs are independent and go in parallel, and the
    simulation cache keeps them). Works for every bench the flow has, because it only edits the extracted netlist.

    -> {"before_pct", "limit_pct", "groups": [{"group", "what", "nets", "capacitors_removed", "gap_pct", "within_limit", "error"}],
        "verdict": "wire_capacitance" | "not_wire_capacitance" | "spread", "nets": [...the smallest group that restores the block...],
        "what": one sentence}  or None (nothing to measure)."""
    from concurrent.futures import ThreadPoolExecutor
    from . import hiersim as HS, checks as K
    ms = (meas or {}).get("module_sim") or {}
    pex = ((meas or {}).get("files") or {}).get("pex")
    g0 = gap(meas)
    lim = K.rules().get("RT-19", {}).get("max_change_pct", 10.0)
    if g0 is None or abs(g0) <= lim or not pex or not os.path.exists(pex):
        return None
    PS = HS.of(top)
    sch = PS.schematic_result(top, os.path.join(home, "sim", "sch"), os.path.join(home, "sim", "schematic_result.json"))
    wire_c = (meas.get("net_wire_C_fF") or {}) or {n["net"]: n["wire_C_fF"] for n in meas.get("nets", [])}
    G = ablation_groups(design, wire_c)
    t0 = time.time()

    def one(g):
        key, what, nets = g
        d = os.path.join(wd, key)
        f = os.path.join(d, "extracted_without.spice")
        row = {"group": key, "what": what, "nets": nets, "wire_C_fF_left_out": round(sum(wire_c.get(n, 0.0) for n in (nets or wire_c)), 1)}
        try:
            row["capacitors_removed"] = without_wire_c(pex, f, nets)
            r = cached_module_sim(PS, top, spec, f, None, os.path.join(d, "sim"), sch, quick=quick)
            row["gap_pct"] = r.get("f_out_change_pct") if r and r.get("exercised") else None
            if r and r.get("error"):
                row["error"] = str(r["error"])[:200]
        except Exception as e:
            row["gap_pct"], row["error"] = None, repr(e)[:200]
        row["within_limit"] = row["gap_pct"] is not None and abs(row["gap_pct"]) <= lim
        return row
    with ThreadPoolExecutor(max_workers=len(G)) as ex:
        rows = list(ex.map(one, G))
    out = {"before_pct": g0, "limit_pct": lim, "view": "C only", "groups": rows, "seconds": round(time.time() - t0, 1)}
    allr = rows[0]
    good = sorted((r for r in rows[1:] if r["within_limit"]), key=lambda r: len(r["nets"]))
    if not allr["within_limit"]:
        left = allr["gap_pct"]
        out.update(verdict="not_wire_capacitance", nets=[], what=(
            f"with ALL wire capacitance left out the block still costs {left} (limit {lim}): the wires' capacitance is not the cause. "
            "What is left in that netlist: the devices as drawn (fingers, dummies, junction areas) and the connections" if left is not None else
            "with ALL wire capacitance left out the bench still does not run: the wires' capacitance is not the cause. What is left in "
            "that netlist: the devices as drawn (fingers, dummies, junction areas) and the connections"))
    elif good:
        b = good[0]
        out.update(verdict="wire_capacitance", nets=b["nets"], group=b["group"], what=(
            f"measured: with the wire capacitance of {len(b['nets'])} nets left out ({b['what']}: {', '.join(b['nets'][:12])}) the block costs "
            f"{b['gap_pct']} instead of {g0} (limit {lim}); they carry {b['wire_C_fF_left_out']} fF of wire"))
    else:
        out.update(verdict="spread", nets=[], what=(
            f"measured: with all wire capacitance left out the block costs {allr['gap_pct']} instead of {g0}, but no single group of nets "
            "restores it alone (" + "; ".join(f"{r['what']}: {r['gap_pct']}" for r in rows[1:]) + "): the wire is too much everywhere"))
    geo = meas.get("net_geometry") or {}
    out["net_rows"] = [{"net": n, "wire_C_fF": wire_c.get(n), **{k: geo.get(n, {}).get(k) for k in ("routed_um", "pin_box_um", "half_perimeter_um", "detour")}}
                       for n in sorted(out["nets"], key=lambda n: -(wire_c.get(n) or 0))]
    try:
        json.dump(out, open(os.path.join(wd, "ablation.json"), "w"), indent=1, default=str)
    except Exception:
        pass
    return out


def with_extra_c(src, out, a, b, fF):
    """A copy of an extracted netlist with one more capacitor of `fF` between the nets a and b (names as in the netlist, any
    case), inside its last subcircuit: what a little more coupling between the two would do, before anything is drawn."""
    lines = open(src).read().splitlines()
    ends = [i for i, ln in enumerate(lines) if ln.strip().lower().startswith(".ends")]
    if not ends:
        raise RuntimeError(f"{os.path.basename(src)}: no .ends")
    names = {}
    for ln in lines:
        for t in ln.split()[1:]:
            names.setdefault(t.lower(), t)
    na, nb = names.get(a.lower()), names.get(b.lower())
    if na is None or nb is None:
        raise RuntimeError(f"the netlist has no node {a if na is None else b}")
    lines.insert(ends[-1], f"Cscan_extra {na} {nb} {fF}f")
    open(out, "w").write("\n".join(lines) + "\n")
    return out


def equalised_wire_c(src, out, pairs):
    """A copy of an extracted netlist in which the lighter net of every matched pair gets a capacitor to ground that brings its
    total wire capacitance up to its partner's: the amount stays, the difference between the halves goes. -> {net: fF added}"""
    lines = re.sub(r"\n\+", " ", open(src).read()).splitlines()
    tot, gnd = {}, None
    for l in lines:
        t = l.split()
        if t and t[0].lower() == ".subckt":
            gnd = next((x for x in t[2:] if x.lower() in ("vss", "gnd", "vssa", "0")), None)
        if t and t[0][0] in "Cc" and len(t) >= 4:
            m = re.match(r"([0-9.eE+-]+)\s*([a-zA-Z]*)", t[3])
            v = float(m.group(1)) * {"f": 1.0, "ff": 1.0, "p": 1e3, "pf": 1e3, "a": 1e-3, "af": 1e-3, "": 1e15}.get(m.group(2).lower(), 1.0)
            for n in t[1:3]:
                tot[n.lower()] = tot.get(n.lower(), 0.0) + v
    add = {}
    for a_, b_ in pairs:
        ca, cb = tot.get(a_.lower(), 0.0), tot.get(b_.lower(), 0.0)
        if abs(ca - cb) > 1e-3:
            add[a_ if ca < cb else b_] = round(abs(ca - cb), 4)
    if not add or gnd is None:
        return {}
    L, k = [], 0
    for l in lines:
        if l.split() and l.split()[0].lower() == ".ends" and add:
            for n, v in add.items():
                L.append(f"CEQ{k} {n} {gnd} {v}f")
                k += 1
            add_done, add = add, {}
        L.append(l)
    os.makedirs(os.path.dirname(os.path.abspath(out)), exist_ok=True)
    open(out, "w").write("\n".join(L) + "\n")
    return add_done


def symmetrised_wire_c(src, out, pairs):
    """A copy of an extracted netlist whose wire capacitors are made a mirror image of themselves under the matched net pairs:
    every capacitor between u and v becomes the mean of it and of the capacitor between the partners of u and v. The amount of
    wire capacitance stays, every difference between the two halves goes (to ground AND to each aggressor, e.g. the clock).
    -> the largest capacitor change in fF (0.0: the netlist was symmetric already)."""
    lines = re.sub(r"\n\+", " ", open(src).read()).splitlines()
    low = {}
    for a_, b_ in pairs:
        low[a_.lower()], low[b_.lower()] = b_.lower(), a_.lower()
    sg = lambda n: low.get(n.lower(), n.lower())
    caps, name, rest, k0 = {}, {}, [], None
    for i, l in enumerate(lines):
        t = l.split()
        if t and t[0][0] in "Cc" and len(t) >= 4:
            m = re.match(r"([0-9.eE+-]+)\s*([a-zA-Z]*)", t[3])
            v = float(m.group(1)) * {"f": 1.0, "ff": 1.0, "p": 1e3, "pf": 1e3, "a": 1e-3, "af": 1e-3, "": 1e15}.get(m.group(2).lower(), 1.0)
            key = tuple(sorted((t[1].lower(), t[2].lower())))
            caps[key] = caps.get(key, 0.0) + v
            for n in t[1:3]:
                name.setdefault(n.lower(), n)
            if k0 is None:
                k0 = len(rest)
            continue
        rest.append(l)
    if not caps:
        return 0.0
    new, worst = {}, 0.0
    for key in set(caps) | {tuple(sorted((sg(a_), sg(b_)))) for a_, b_ in caps}:
        mk = tuple(sorted((sg(key[0]), sg(key[1]))))
        v = 0.5 * (caps.get(key, 0.0) + caps.get(mk, 0.0))
        new[key] = v
        worst = max(worst, abs(v - caps.get(key, 0.0)))
    body = [f"CSYM{i} {name.get(a_, a_)} {name.get(b_, b_)} {v:.6g}f" for i, ((a_, b_), v) in enumerate(sorted(new.items())) if v >= 1e-4 and a_ != b_]
    k0 = len(rest) if k0 is None else k0
    os.makedirs(os.path.dirname(os.path.abspath(out)), exist_ok=True)
    open(out, "w").write("\n".join(rest[:k0] + body + rest[k0:]) + "\n")
    return round(worst, 4)


def cell_wire_c_ablation(design, so, cwd):
    """The measured cause for a CELL that loses performance after layout (the cell-level twin of wire_c_ablation): its own bench
    again on the C-only netlist with the wire capacitance of one group of nets left out (ablation_groups), and once with the
    matched net pairs made equal (equalised_wire_c). Each run is judged like the layout itself (degraded / perf_miss against the
    schematic result of the sign-off).

    -> {"miss_before", "groups": [{"group", "what", "nets", "miss", "still_degraded", "error"}], "verdict", "nets", "what"} or None.
       verdict: "unequal_wire_capacitance" (equal halves restore it), "wire_capacitance" (leaving a group out restores it; the
       smallest such group is named), "partly_wire_capacitance" (the best group removes at least half of the loss),
       "not_wire_capacitance" (all wire capacitance out, still lost)."""
    from concurrent.futures import ThreadPoolExecutor
    from . import postsim as PSIM, parasitics as P
    files = ((so or {}).get("extract") or {}).get("files") or {}
    pex = files.get("pex")
    ps = (so or {}).get("postsim") or {}
    sch = (ps.get("views") or {}).get("sch")
    deg0 = degraded(so)
    if not deg0 or not pex or not os.path.exists(pex) or not isinstance(sch, dict) or "error" in sch:
        return None
    d = design.d if hasattr(design, "d") else design
    miss0 = perf_miss(deg0)
    wire_c = {n: v["total_fF"] for n, v in P.cap_table(pex, design).items() if n in design.nets}
    G = [(k, w, n, None) for k, w, n in ablation_groups(design, wire_c)]
    pairs = [p for p in design.matched_net_pairs() if all(x in design.nets for x in p)]
    if pairs:
        G.append(("equal_halves", "the wire capacitors made a mirror image under the matched net pairs (the amount stays, every difference between "
                  "the two halves goes: to ground and to each aggressor)", sorted({x for p in pairs for x in p}), pairs))
    t0 = time.time()

    def one(g):
        key, what, nets, eq = g
        wd = os.path.join(cwd, key)
        f = os.path.join(wd, "extracted_variant.spice")
        row = {"group": key, "what": what, "nets": nets, "wire_C_fF": round(sum(wire_c.get(n, 0.0) for n in (nets or wire_c)), 1)}
        try:
            if eq:
                row["largest_capacitor_change_fF"] = symmetrised_wire_c(pex, f, eq)
                if not row["largest_capacitor_change_fF"]:
                    row["skipped"] = "the two halves are equal already"
                    return row
            else:
                row["capacitors_removed"] = without_wire_c(pex, f, nets)
            r = PSIM.simulate(d, {"pex": f}, os.path.join(wd, "sim")).get("pex") or {}
            if "error" in r:
                row["error"], row["miss"] = str(r["error"])[:200], None
                return row
            sv = {"postsim": {"views": {"sch": sch, "pex": r}, "targets": {"sch": (ps.get("targets") or {}).get("sch") or PSIM.targets(d, sch), "pex": PSIM.targets(d, r)}}}
            dg = degraded(sv)
            row["miss"] = perf_miss(dg)
            row["targets_lost"] = [x["metric"] for x in lost_targets(sv)]
            row["still_degraded"] = [{k_: x.get(k_) for k_ in ("metric", "schematic", "extracted_C")} for x in dg[:6]]
            row["values"] = {k_: v for k_, v in r.items() if isinstance(v, (int, float))}
        except Exception as e:
            row["error"], row["miss"] = repr(e)[:200], None
        return row
    with ThreadPoolExecutor(max_workers=len(G)) as ex:
        rows = list(ex.map(one, G))
    out = {"miss_before": miss0, "degraded_before": [x["metric"] for x in deg0], "groups": rows, "seconds": round(time.time() - t0, 1)}
    ok_ = lambda r: r.get("miss") is not None and r["miss"] <= 1e-9
    allr = rows[0]
    eq = next((r for r in rows if r["group"] == "equal_halves" and not r.get("skipped")), None)
    good = sorted((r for r in rows[1:] if r["group"] != "equal_halves" and ok_(r)), key=lambda r: len(r["nets"]))
    part = sorted((r for r in rows[1:] if r.get("miss") is not None and r["miss"] <= 0.5 * miss0), key=lambda r: (r["miss"], len(r["nets"])))
    fmt = lambda r: ", ".join((r.get("nets") or [])[:12])
    lost0 = [x["metric"] for x in lost_targets(so)]
    out["targets_lost_before"] = lost0
    if eq and not ok_(eq) and lost0 and eq.get("miss") is not None and not eq.get("targets_lost"):
        # equal halves bring every TARGET back, a loss of speed or power stays: two causes, both named
        amount = good[0] if good else (allr if ok_(allr) else (part[0] if part else None))
        left = "; ".join(f"{x['metric']} {x.get('schematic')} -> {x.get('extracted_C')}" for x in (eq.get("still_degraded") or [])[:4])
        out.update(verdict="unequal_wire_capacitance", nets=eq["nets"], group="equal_halves",
                   nets_with_too_much_wire=(amount or {}).get("nets") or [], what=(
            f"measured: with the same amount of wire capacitance made equal on the two halves (largest capacitor change "
            f"{eq.get('largest_capacitor_change_fF')} fF) every target is met again ({', '.join(lost0)} were lost): the wrong results come from the "
            f"DIFFERENCE between the halves. What stays lost with equal halves is the price of the AMOUNT of wire: {left}"
            + (f"; it comes back when the wire of {amount['what']} is left out ({fmt(amount) or 'all nets'}; {amount['wire_C_fF']} fF)" if amount else "")))
    elif eq and ok_(eq):
        out.update(verdict="unequal_wire_capacitance", nets=eq["nets"], group="equal_halves", what=(
            "measured: with the same amount of wire capacitance made equal on the two halves (every capacitor averaged with its mirror image "
            f"under the matched net pairs; the largest change was {eq.get('largest_capacitor_change_fF')} fF) the bench gives everything back: "
            "the DIFFERENCE between the two halves is the cause, not the amount of wire"))
    elif good:
        b = good[0]
        out.update(verdict="wire_capacitance", nets=b["nets"], group=b["group"], what=(
            f"measured: with the wire capacitance of {len(b['nets'])} nets left out ({b['what']}: {fmt(b)}; {b['wire_C_fF']} fF) the bench gives everything back"))
    elif ok_(allr):
        out.update(verdict="wire_capacitance", nets=[], group="all", what=(
            "measured: with all wire capacitance left out the bench gives everything back, no single group of nets does: the wire is too much everywhere ("
            + "; ".join(f"{r['what']}: loss {r.get('miss')}" for r in rows[1:]) + ")"))
    elif part:
        b = part[0]
        out.update(verdict="partly_wire_capacitance", nets=b["nets"], group=b["group"], what=(
            f"measured: {b['what']} ({fmt(b)}) takes the loss from {miss0} to {b['miss']}; with ALL wire capacitance out it is {allr.get('miss')}. "
            "What is left is not wire capacitance: devices as drawn (dummies, junction areas), or wire resistance"))
    else:
        out.update(verdict="not_wire_capacitance", nets=[], what=(
            f"measured: with ALL wire capacitance left out the loss is still {allr.get('miss')} of {miss0}: the wires' capacitance is not the cause. "
            "Left in that netlist: the devices as drawn (fingers, dummies, junction areas of shared or unshared diffusion) and the connections"))
    try:
        os.makedirs(cwd, exist_ok=True)
        json.dump(out, open(os.path.join(cwd, "ablation.json"), "w"), indent=1, default=str)
    except Exception:
        pass
    return out


def gap(meas):
    """Change of the headline metric by this block alone (percent, the R+C view when there is one), or None. The headline is the
    output frequency for a PLL and the performance index for an ADC (ola/hiersim.py); the key keeps its first name."""
    ms = (meas or {}).get("module_sim") or {}
    return ms.get("f_out_change_pct") if ms.get("exercised") else None


def brief(meas):
    ms = (meas or {}).get("module_sim") or {}
    hk = ms.get("headline") or "f_out_Hz"
    return {"exercised": ms.get("exercised"), "f_out_change_pct": gap(meas), "headline": hk, "change_pct_by_view": {k: v.get(hk) for k, v in (ms.get("change_pct") or {}).items()},
            "note": ms.get("note"), "switching_wire_C_fF": (meas or {}).get("RT-18", {}).get("switching_wire_C_fF"),
            "supply_paths_ohm": {n: v["max"] for n, v in ((meas or {}).get("supply_paths") or {}).items()}, "size_um": (meas or {}).get("size_um")}


def block_ticket(block, design, meas, R=None):
    """The ticket of one block from its measurement, or None (within the limit, or the bench does not exercise it)."""
    from . import checks as K
    R = R or K.rules()
    g = gap(meas)
    lim = R.get("RT-19", {}).get("max_change_pct", 10.0)
    if g is None or abs(g) <= lim:
        return None
    ms = meas["module_sim"]
    hk, hl = ms.get("headline") or "f_out_Hz", ms.get("headline_label") or "output frequency"
    by = {k: v.get(hk) for k, v in ms["change_pct"].items()}
    worse = (ms.get("worse") or {}).get(ms.get("view")) or []          # ADC benches: the metrics behind the index, with their values
    c_um = learned("wire_fF_per_um_dense", 0.15)
    # the wire budget of a loop net for THIS block's limit: loss = k r / (1 + k r), k learned from finished designs
    k_ = learned("loop_k", 1.0)
    ratio = round(min(R["RT-18"].get("max_wire_over_device_loop", 0.25), (lim / 100) / ((1 - lim / 100) * k_)), 3)
    over = [n for n in meas["nets"] if n.get("on_feedback_loop") and n["wire_C_fF"] > ratio * n["device_C_fF"] and n["wire_C_fF"] >= R["RT-18"]["min_wire_fF"]]
    far = [n for n in over if n.get("half_perimeter_um") and n["half_perimeter_um"] * c_um > ratio * n["device_C_fF"]]
    detour = [n for n in over if (n.get("detour") or 0) > 1.5]
    coup = [n for n in over if n["coupling_fF"] > 0.5 * n["wire_C_fF"]]
    causes, todo = [], []
    row = lambda n: {k: n.get(k) for k in ("net", "wire_C_fF", "to_ground_fF", "coupling_fF", "device_C_fF", "routed_um", "pin_box_um", "detour")}
    if far:
        causes.append({"cause": "placement", "what": f"{len(far)} of {len(over)} feedback-loop nets over their wire budget have pins so far apart that "
                       f"even a straight route is too much wire (box half perimeter x {c_um} fF/um > {ratio} x device capacitance)",
                       "nets": [row(n) for n in far[:6]]})
        todo.append("Floorplan: bring the devices of each of these nets together with make_stages: one stage of the loop (its N and P devices) "
                    "is one column, N below P; put the columns into arrange as vertical stacks in loop order, 0.4 um apart, the two rings "
                    "of a coupled oscillator in two rows; capacitors of a node beside that node, without dummies. In the routing stage call "
                    "route_stages FIRST (it wires every stage and the links between stages with the shortest straps), then auto_route for "
                    "supplies and pins. Target for the box around "
                    f"the pins of a loop net: half perimeter under {round(sorted(ratio * n['device_C_fF'] for n in far)[len(far) // 2] / c_um)} um.")
    if detour:
        causes.append({"cause": "detour", "what": f"{len(detour)} feedback-loop nets are routed more than 1.5 times as long as the box around their pins",
                       "nets": [row(n) for n in sorted(detour, key=lambda n: -(n.get("detour") or 0))[:6]]})
        todo.append("Routing: route these nets first, on the tracks nearest to their pins, one trunk with short branches, minimum width; "
                    "clear_routes(net) and route again when a route is longer than 1.5 times its pin box.")
    if coup:
        partners = sorted({p[0] for n in coup for p in n.get("largest_coupling", [])[:2]})
        causes.append({"cause": "coupling", "what": f"on {len(coup)} feedback-loop nets more than half of the wire capacitance is coupling to other signals "
                       "(it counts about double between nets of the loop)", "nets": [row(n) for n in coup[:6]], "partners": partners[:10]})
        todo.append("Routing: no parallel run of a loop net beside another loop net or under a wire of one for its whole length; one free track "
                    "between them, or cross at right angles.")
    rcg, cg = by.get("rc"), by.get("pex")
    sup = {n: v for n, v in (meas.get("supply_paths") or {}).items() if v["max"] > R.get("RT-20", {}).get("max_ohm", 25.0)}
    if rcg is not None and cg is not None and rcg - cg < -3.0 and sup:
        causes.append({"cause": "supply_resistance", "what": f"with wire resistance the block loses a further {round(cg - rcg, 1)} points; the supply paths "
                       "from pin to devices are resistive", "pin_to_devices_ohm": sup})
        todo.append("Routing: widen the supply wires of this block (1 um or more), bring the supply pin column next to the devices that draw the "
                    f"current, several vias at each layer change; target under {R.get('RT-20', {}).get('max_ohm', 25.0)} Ohm from pin to device.")
    ab = meas.get("wire_c_ablation") or {}
    measured_far = []
    if ab.get("verdict") == "wire_capacitance":
        rows_ = ab.get("net_rows") or []
        # pins so far apart that a straight wire is already most of what the net carries now: a placement matter
        measured_far = [r for r in rows_ if r.get("half_perimeter_um") and r.get("wire_C_fF") and r["half_perimeter_um"] * c_um > 0.5 * r["wire_C_fF"]]
        causes.insert(0, {"cause": "wire_capacitance_measured", "what": ab["what"], "nets": rows_[:8]})
        todo.insert(0, "These nets decide the result (measured, not estimated). Floorplan: every device on one of them goes into the SAME "
                    "component or into components that touch, with no other component between them (a latch, a cross-coupled pair and "
                    "its reset and tail devices are one group); get_net shows the devices of a net. Routing: connect these nets FIRST, "
                    "with direct straps between neighbouring devices (route, route_stages), not with a column beside the block; no two "
                    "of them side by side for their whole length. Then check_rules: RT-19 measures the block again."
                    + (f" Now: {', '.join(str(r['net']) + ' ' + str(r.get('routed_um')) + ' um' for r in rows_[:6])}." if rows_ else ""))
    elif ab.get("verdict") == "not_wire_capacitance":
        causes.insert(0, {"cause": "not_wire_capacitance", "what": ab["what"]})
        todo.insert(0, "Shorter wires will not repair this block. Compare the devices of the layout with the schematic: every dummy must have "
                    "its gate at the supply that turns it off and must not join two signal nets; fewer or other dummies on the nodes "
                    "that switch; then the R+C view (wire resistance) with simulate.")
    elif ab.get("verdict") == "spread":
        causes.insert(0, {"cause": "wire_capacitance_everywhere", "what": ab["what"]})
        todo.insert(0, "The whole block is wired too loosely: a compact floorplan first (components that share nets touch; arrange_options, "
                    "move_options with goal 'wire'), then routing with the shortest straps.")
    if not causes and worse:
        # no loop nets (not an oscillator): the nets with most wire against their devices, and what the bench says moved
        heavy = sorted((n for n in meas["nets"] if n.get("device_C_fF") and n["wire_C_fF"] >= R["RT-18"]["min_wire_fF"]),
                       key=lambda n: -n["wire_C_fF"] / max(n["device_C_fF"], 1e-3))[:6]
        causes.append({"cause": "wire_load", "what": "the bench metrics that moved: " + "; ".join(
            f"{w['metric']} {w['schematic']} -> {w['post_layout']} ({w['ratio']} x its allowed change)" for w in worse[:4])
            + ". The nets of this block with the most wire capacitance against their devices are listed", "nets": [row(n) for n in heavy]})
        todo.append("Routing: route the listed nets first and shortest (one trunk, short branches, minimum width); a differential pair of "
                    "nets gets the same length and the same neighbours on both sides. Then check_rules: RT-19 shows the metrics again.")
    if not causes:
        causes.append({"cause": "unexplained", "what": "no feedback-loop net is over its wire budget; look at get_parasitics and the inner nodes of the stages",
                       "nets": [row(n) for n in meas["nets"][:6]]})
        todo.append("Use simulate and get_parasitics: find the net whose capacitance or resistance is large against its devices.")
    stage = "floorplan" if (far and len(far) * 3 >= len(over)) or (measured_far and len(measured_far) * 3 >= len(ab.get("net_rows") or [1])) \
        or ab.get("verdict") == "spread" else "routing"
    return {"id": f"{block}-{int(time.time())}", "owner": {"level": "block", "block": block, "stage": stage}, "causes": causes, "instruction": todo,
            "evidence": {"f_out_change_pct_this_block_alone": g, "headline": hl, "by_view": by, "limit_pct": lim, "feedback_loop_nets_over_budget": len(over),
                         **({"metrics_that_moved": worse[:8]} if worse else {}),
                         **({"wire_capacitance_left_out": [{k: r.get(k) for k in ("what", "gap_pct", "wire_C_fF_left_out", "error")} for r in ab["groups"]]}
                            if ab.get("groups") else {}),
                         "switching_wire_C_fF": meas.get("RT-18", {}).get("switching_wire_C_fF"), "size_um": meas.get("size_um")},
            "expected_gain": f"up to {abs(round(g, 1))} points of {hl.split(' (')[0]} (what this block costs alone)", "target": f"RT-19: within {lim} %"}


def top_tickets(name, meas, sim, R=None, designs=None):
    """Tickets of a whole design. meas: {block: measurement}, sim: the post-route result of the sign-off (ola/pllsim.post_route)."""
    from . import checks as K
    R = R or K.rules()
    out = []
    live = ((sim or {}).get("breakdown") or {}).get("added_devices_that_load_a_net") or []
    if live:
        out.append({"id": f"tool-{int(time.time())}", "owner": {"level": "tool", "block": None, "stage": None},
                    "causes": [{"cause": "tool_defect", "what": f"{len(live)} dummy device(s) are a real load on a net; the layout tools drew them and LVS "
                                "cannot see them", "devices": live[:8]}],
                    "instruction": ["No layout action fixes this. Stop and report: the device generator that draws these dummies must be corrected."],
                    "evidence": {"devices": len(live)}, "expected_gain": "unknown until repaired", "target": "PS-04"})
    hk = (sim or {}).get("headline") or "f_out_Hz"
    view = "rc" if "rc" in ((sim or {}).get("compare") or {}) and "error" not in sim["views"].get("rc", {"error": 1}) and sim["views"]["rc"].get(hk) else "pex"
    full = ((sim or {}).get("compare") or {}).get(view, {}).get("change_pct", {}).get(hk)
    tk = []
    for b, m in (meas or {}).items():
        t = block_ticket(b, (designs or {}).get(b), m, R)
        if t:
            tk.append(t)
    tk.sort(key=lambda t: -abs(t["evidence"]["f_out_change_pct_this_block_alone"]))
    out += tk
    blocks_sum = sum(g for g in (gap(m) for m in (meas or {}).values()) if g is not None)
    if full is not None and full - blocks_sum < -5.0:
        nets = [x for x in (sim.get("most_wire_capacitance_fF") or []) if len(x.get("blocks") or []) >= 2][:8]
        out.append({"id": f"top-{int(time.time())}", "owner": {"level": "top", "block": None, "stage": "top_routing"},
                    "causes": [{"cause": "wires_between_blocks", "what": f"the whole design loses {full} %, the blocks alone explain {round(blocks_sum, 1)} %: "
                                "the rest is on the nets between blocks", "nets": nets}],
                    "instruction": ["Top level: the blocks that share these nets side by side with their pins facing; route these nets first, over the "
                                    "blocks where the pin columns face each other."],
                    "evidence": {"f_out_change_pct_whole_design": full, "headline": (sim or {}).get("headline_label") or "output frequency",
                                 "sum_of_blocks_alone_pct": round(blocks_sum, 1), "view": view,
                                 **({"metrics_that_moved": sim["compare"][view].get("worse", [])[:8]} if (sim.get("compare") or {}).get(view, {}).get("worse") else {})},
                    "expected_gain": f"up to {abs(round(full - blocks_sum, 1))} points", "target": f"PS-01: within {R['PS-01']['max_change_pct']} %"})
    return out


def area_ticket(record, min_share=0.85):
    """A ticket for the top-level floorplan when too much of the outline is empty (from the floorplan metrics of a run record)."""
    m = ((record.get("stages") or {}).get("top_floorplan") or {}).get("metrics") or {}
    share = m.get("occupied_share_of_outline") or m.get("utilization")
    final = ((record.get("signoff") or {}).get("size") or {}).get("area_um2")
    if final and m.get("block_area_um2"):                    # the outline after routing counts, not the one the floorplan promised
        share = round(m["block_area_um2"] / final, 3)
        m = {**m, "area_um2": final}
    if share is None or share >= min_share:
        return None
    empty = m.get("largest_empty_areas") or []
    rows = ((record.get("stages") or {}).get("top_floorplan") or {}).get("rows")
    return {"id": f"area-{int(time.time())}", "owner": {"level": "top", "block": None, "stage": "top_floorplan"},
            "causes": [{"cause": "area", "what": f"only {round(100 * share)} % of the outline is occupied by blocks ({m.get('area_um2')} um2 outline, "
                        f"{m.get('block_area_um2')} um2 of blocks); the rest is empty", "areas": empty[:5]}],
            "instruction": ["Move the blocks closer together. Start from the arrangement below and change it where the listed empty areas are: put a low "
                            "block into the space above or beside a taller one (a stack, or nested in a free area), make the sub-rows of a stack "
                            "equally wide, and put blocks that share nets side by side so the channel between them needs no track.",
                            "Try several arrangements (arrange_blocks, pack_blocks); each is trial-routed and reports its outline. Keep the smallest "
                            "outline whose wires are not much longer (TF-07)."],
            "evidence": {"occupied_share_of_outline": share, "outline_um": m.get("bbox_um"), "area_um2": m.get("area_um2"), "arrangement_now": rows},
            "expected_gain": f"up to {round((1 - share / min_share) * 100)} % of the area", "target": f"at least {round(100 * min_share)} % of the outline occupied"}


def text(t):
    """The ticket as an agent reads it at the top of its task."""
    top = t["owner"].get("level") == "top"
    L = ["## Debugger ticket: why " + ("the floorplan is done again" if top else "this block is laid out again"), "",
         ("The previous layout was DRC- and LVS-clean but wasted area. Measured on it:" if top else
          "The previous layout of this block was DRC- and LVS-clean but changed the circuit too much. Measured on that layout:"),
         "- " + json.dumps(t["evidence"])]
    for c in t["causes"]:
        L.append(f"- cause **{c['cause']}**: {c['what']}")
        for n in (c.get("nets") or [])[:4]:
            L.append("  - " + json.dumps(n))
        for a_ in (c.get("areas") or [])[:5]:
            L.append("  - empty: " + json.dumps(a_))
        if c.get("pin_to_devices_ohm"):
            L.append("  - " + json.dumps(c["pin_to_devices_ohm"]))
        if c.get("partners"):
            L.append("  - largest coupling partners: " + ", ".join(c["partners"]))
    L += ["", "What to do differently this time:"] + [f"{i + 1}. {x}" for i, x in enumerate(t["instruction"])]
    if top:
        L += ["", f"Target: {t['target']} (get_metrics and check_rules measure it). Everything else (routability, matched nets, noise rules) still holds.", ""]
        return "\n".join(L)
    L += ["", f"Target: {t['target']} (check_rules('routing') measures it once the block is LVS-clean; `simulate` and `get_parasitics` give the "
              "details). Everything else (DRC, LVS, matching, pin access) still holds.", ""]
    return "\n".join(L)


def lost_targets(so):
    """Targets the schematic meets and the extracted layout (C or R+C view) does not: [{metric, target, schematic, C, RC}]."""
    ps = (so or {}).get("postsim") or {}
    T = ps.get("targets") or {}
    val = lambda v, m: next((round(t["value"], 4) for t in T.get(v, []) if t["metric"] == m and isinstance(t.get("value"), (int, float))), None)
    ok = lambda v, m: next((t["pass"] for t in T.get(v, []) if t["metric"] == m), None)
    out = []
    for t in T.get("sch", []):
        m = t["metric"]
        if t["pass"] and (ok("pex", m) is False or ok("rc", m) is False):
            out.append({"metric": m, "target": t["target"], "schematic": val("sch", m), "extracted_C": val("pex", m), "extracted_RC": val("rc", m)})
    return out


def target_miss(lost):
    """How far the lost targets are missed, summed (each relative to its limit, capped at 10): to compare two layouts."""
    import re
    tot = 0.0
    for t in lost:
        m = re.search(r"(<=|>=)\s*(-?[\d.]+(?:[eE][-+]?\d+)?)", str(t.get("target")))
        v = t.get("extracted_C") if t.get("extracted_C") is not None else t.get("extracted_RC")
        if not m or v is None:
            tot += 1.0
            continue
        lim = float(m.group(2))
        tot += min(10.0, abs(v - lim) / max(abs(lim), 1e-12))
    return round(tot, 3)


def unequal_capacitors(design, pex, top=8, min_fF=0.1):
    """The capacitors that differ most between the two halves of the design: every capacitor against its mirror image (the net
    names swapped within each matched pair). [{capacitor, fF, mirror, mirror_fF, difference_fF}]."""
    from .engine import net_caps
    pairs = design.matched_net_pairs()
    if not pairs or not pex or not os.path.exists(pex):
        return []
    mir = {a: b for a, b in pairs} | {b: a for a, b in pairs}
    _, pair = net_caps(pex)
    val = {}
    for (x, y), v in pair.items():
        k = frozenset((x, y))
        val[k] = val.get(k, 0.0) + v
    rows = []
    for k, v in val.items():
        if len(k) != 2:
            continue
        x, y = tuple(k)
        km = frozenset((mir.get(x, x), mir.get(y, y)))
        d = v - val.get(km, 0.0)
        if km != k and d >= min_fF:
            rows.append({"capacitor": "~".join(sorted(k)), "fF": round(v, 3), "mirror": "~".join(sorted(km)), "mirror_fF": round(val.get(km, 0.0), 3),
                         "difference_fF": round(d, 3)})
    return sorted(rows, key=lambda r: -r["difference_fF"])[:top]


def cell_ticket(design, so):
    """Ticket for a cell that is DRC- and LVS-clean but whose layout loses targets the schematic meets. None when it loses none.
    Owner: the placement when a component loads the two nets of a matched pair unequally (PL-11), else the routing."""
    lost = lost_targets(so)
    if not lost:
        return None
    rules = (so.get("rules") or {})
    fails = lambda stage, rid: [r for r in rules.get(stage, []) if isinstance(r, dict) and r.get("id") == rid and r.get("status") in ("FAIL", "WARN")]
    causes, instr = [], []
    pl11 = fails("placement", "PL-11")
    if pl11:
        causes.append({"cause": "unequal_dummies_or_diffusion", "what": "in these components one net of a matched pair carries dummy gates or diffusion "
                       "strips the other net has not", "nets": [{"component": r.get("object"), "pairs": r.get("measured")} for r in pl11]})
        instr.append("Placement: give these components rows in which both devices meet the same neighbours: a dummy in the middle "
                     "(DUM A B DUM B A DUM), two rows A B / B A, or A A B B: make_array(component, rows=[[...], ...]) takes explicit rows. "
                     "check_rules('placement', component) shows PL-11.")
    rt21 = fails("routing", "RT-21")
    if rt21:
        causes.append({"cause": "unequal_coupling_to_a_clocked_net", "what": "a clocked or noisy wire couples more into one net of a matched pair than into the other",
                       "nets": rt21[0].get("measured")})
        instr.append("Routing: route each matched pair mirror-symmetric about the clocked wires, or keep the clocked column away from both nets; "
                     "check_rules('routing') shows RT-21.")
    rt07 = [x for r in fails("routing", "RT-07") for x in (r.get("measured") or []) if isinstance(x, dict)]
    uneq = unequal_capacitors(design, ((so.get("extract") or {}).get("files") or {}).get("pex"))
    if uneq:
        causes.append({"cause": "unequal_capacitors", "what": "capacitors that differ most between the two halves (each against its mirror image)", "nets": uneq})
        instr.append("Routing: give the two nets of each pair the same wires (length, layer, neighbours, what they cross). The totals may agree while "
                     "the parts differ: one net has more capacitance to VSS, the other to VDD or to the other pair.")
    if not causes:
        causes.append({"cause": "unexplained", "what": "no imbalance was measured by the rules; compare the extracted netlist with the schematic", "nets": rt07})
        instr.append("Call simulate and get_parasitics, find what differs between the two halves of the circuit, and remove it.")
    stage = "placement" if pl11 else "routing"
    return {"id": f"targets-{int(time.time())}", "owner": {"level": "cell", "block": None, "stage": stage}, "causes": causes, "instruction": instr,
            "evidence": {"targets_lost_after_layout": lost}, "expected_gain": "the lost targets are met again",
            "target": "every target the schematic meets is also met by the extracted layout"}


def cell_area_ticket(design, so, min_util=0.6, moves=None):
    """Ticket for a cell that is clean but leaves much of its routed outline empty. None when the outline is filled well enough.
    `moves`: the options of move_options(goal='area') on the finished placement (ola/compact.py). When a move of a single
    component makes the outline smaller, the ticket goes to the compaction step: the placement is kept, the worker moves and
    reshapes single components, and only the routing is done again. Else the owner is the floorplan when the component boxes
    themselves are loose, else the routing."""
    m = (so or {}).get("metrics") or {}
    fp, fin = m.get("floorplan") or {}, ((m.get("routing") or {}).get("final") or {})
    if not fin.get("area_um2") or not fp.get("area_um2") or fin.get("utilization") is None or (fin["utilization"] >= min_util and not moves):
        return None
    grow_w = round(fin["width_um"] - fp["width_um"], 2)
    grow_h = round(fin["height_um"] - fp["height_um"], 2)
    loose_fp = (fp.get("utilization") or 1.0) < min_util
    causes, instr = [], []
    if moves:
        best = moves[0]
        causes.append({"cause": "room_inside_the_outline", "what": f"moving single components makes the outline of the components "
                       f"{round(100 * (1 - best['after']['area_um2'] / best['before']['area_um2']))} % smaller ({best['before']['area_um2']} -> "
                       f"{best['after']['area_um2']} um2): {[m_['component'] for m_ in best['moves']]}", "nets": []})
        instr.append("Compaction: move_options() lists the measured moves; apply the best one that keeps matched and sensitive components away from "
                     "noisy ones, then call it again. Resistor and capacitor components may also change shape (shape_options, make_array).")
    if loose_fp and not moves:
        causes.append({"cause": "loose_floorplan", "what": f"the component boxes fill only {round(100 * fp['utilization'])} % of the floorplan outline "
                       f"({fp['width_um']} x {fp['height_um']} um)", "nets": []})
        instr.append("Floorplan: arrange_options searches shapes and arrangements together; arrange_options(apply=1) puts the most compact floorplan "
                     "that passes the hard rules in place.")
    if grow_w > 1.0 or grow_h > 1.0:
        causes.append({"cause": "routing_outside_the_floorplan", "what": f"the routed outline is {grow_w} um wider and {grow_h} um taller than the floorplan: "
                       "columns or pins were put outside the components", "nets": []})
        instr.append("Routing: use the channels between the components for the columns before opening a channel at the side; put pins on the "
                     "columns that are already there; one column can serve several terminals of a net.")
    if not causes:
        causes.append({"cause": "empty_outline", "what": "the outline is not filled although floorplan and routing agree in size", "nets": []})
        instr.append("Floorplan: call arrange_options and compare its options with the floorplan in place.")
    return {"id": f"area-{int(time.time())}", "owner": {"level": "cell", "block": None, "stage": "compaction" if moves else ("floorplan" if loose_fp else "routing")},
            "causes": causes, "instruction": instr,
            "evidence": {"routed_outline_um": [fin["width_um"], fin["height_um"]], "routed_area_um2": fin["area_um2"],
                         "share_of_the_routed_outline_occupied": fin["utilization"], "floorplan_outline_um": [fp["width_um"], fp["height_um"]],
                         "floorplan_area_um2": fp["area_um2"]},
            "expected_gain": f"up to {round((1 - fin['utilization'] / min_util) * 100)} % of the area",
            "target": f"at least {round(100 * min_util)} % of the routed outline occupied by components, with DRC, LVS and the targets as good as before"}


def cell_text(t):
    """The cell ticket as an agent reads it at the top of its task."""
    if "degraded" in t["evidence"]:                                            # a performance ticket (debugger agent or its fallback)
        return perf_text(t)
    if "targets_lost_after_layout" not in t["evidence"]:                      # an area ticket
        L = ["## Debugger ticket: why this cell is laid out again", "",
             "The previous layout was DRC- and LVS-clean but wasted area. Measured on it:", "- " + json.dumps(t["evidence"])]
        for c in t["causes"]:
            L.append(f"- cause **{c['cause']}**: {c['what']}")
        L += ["", "What to do:"] + [f"- {i}" for i in t["instruction"]]
        L += ["", f"Target: {t['target']} (get_metrics and check_rules measure it). Everything else (DRC, LVS, matching, pin access) still holds.", ""]
        return "\n".join(L)
    L = ["## Debugger ticket: why this cell is laid out again", "",
         "The previous layout was DRC- and LVS-clean, but its post-layout simulation lost targets that the schematic meets:"]
    L += [f"- {x['metric']} (target {x['target']}): schematic {x['schematic']}, extracted C {x['extracted_C']}, extracted R+C {x['extracted_RC']}"
          for x in t["evidence"]["targets_lost_after_layout"]]
    L += ["", "The circuit is symmetric; the layout was not. Measured on the previous layout:"]
    for c in t["causes"]:
        L.append(f"- cause **{c['cause']}**: {c['what']}")
        for n in (c.get("nets") or [])[:8]:
            L.append("  - " + json.dumps(n, default=str)[:420])
    L += ["", "What to do:"] + [f"- {i}" for i in t["instruction"]]
    L += ["", f"Target: {t['target']} (`simulate` measures it once the layout is LVS-clean; rule RT-16). Everything else (DRC, LVS, matching, "
              "pin access) still holds.", ""]
    return "\n".join(L)


def lesson(design, ticket, before, after, accepted, note=None):
    """One line into the lessons log: what was wrong, what was tried, what it measured."""
    os.makedirs(os.path.dirname(LESSONS), exist_ok=True)
    rec = {"time": time.strftime("%Y-%m-%d %H:%M"), "design": design, "owner": ticket["owner"], "causes": [c["cause"] for c in ticket["causes"]],
           "instruction": ticket["instruction"], "before": before, "after": after, "accepted": bool(accepted),
           "model": "none (strategy)" if str(note or "").startswith("strategy") else C.MODEL_NAME, "note": note}
    with open(LESSONS, "a") as f:
        f.write(json.dumps(rec, default=str) + "\n")
    return rec


# ------------------------------------------------------------------------------------------- performance after layout
# Which way a simulated metric is better, by the words of its name. +1: larger is better, -1: smaller is better, 0: a value that
# should stay where it is (a change either way counts). The first pattern that fits decides.
SENSE = (
    (-1, ("psrr", "offset", "vos", "delay", "noise", "power", "iq_", "undershoot", "overshoot", "settle", "rout", "dropout", "vin_min",
          "load_reg", "line_reg", "tc_", "_err", "error", "ripple", "jitter", "kickback", "hysteresis", "glitch", "inl", "dnl", "runtime",
          "energy", "e_fj", "e_pj", "tau_")),
    (+1, ("gain", "ugf", "gbw", "pm_", "phase_margin", "gm_", "sr_", "slew", "cmrr", "swing", "bandwidth", "bw_", "in_regulation", "functional",
          "decisions", "correct", "enob", "sndr", "sfdr", "speed", "fmax")),
)


def sense_of(metric):
    m = metric.lower()
    for sg, words in SENSE:
        if any(w in m for w in words):
            return sg
    return 0


def _worse_pct(metric, sch, post):
    """By how many percent `post` is worse than `sch` (negative: better). dB values are compared as ratios."""
    sg = sense_of(metric)
    if metric.lower().endswith("_db") or "_db_" in metric.lower():
        r = 10 ** ((post - sch) / 20.0)                          # psrr -53 -> -48 dB: the ripple that comes through is 1.7 times larger
        return (r - 1) * 100 if sg <= 0 else (1 - r) * 100
    if any(w in metric.lower() for w in ("offset", "vos", "_err", "error", "inl", "dnl")):
        sch, post = abs(sch), abs(post)                          # an offset or an error counts by its size, whatever its sign
    if abs(sch) < 1e-9:
        return None                                              # nothing to relate a change to; a target decides, if there is one
    ch = (post - sch) / abs(sch) * 100
    return ch if sg < 0 else -ch if sg > 0 else abs(ch)


def degraded(so, max_drop_pct=None):
    """What the layout costs in performance: every simulated metric that is more than max_drop_pct worse after layout than on the
    schematic (extracted C or R+C view, whichever is worse), every metric the schematic gives and a view does not (the circuit
    does not work there), and every target lost. [{metric, schematic, extracted_C, extracted_RC, worse_pct_C, worse_pct_RC,
    why, score}], worst first. Empty when there is no simulation."""
    if max_drop_pct is None:
        max_drop_pct = float(_rules().get("PS-10", {}).get("max_drop_pct", 20.0))
    ps = (so or {}).get("postsim") or {}
    V = ps.get("views") or {}
    sch = V.get("sch") or {}
    if not isinstance(sch, dict) or "error" in sch:
        return []
    lost = {x["metric"]: x for x in lost_targets(so)}
    out = []
    for m, a in sch.items():
        if not isinstance(a, (int, float)) or m == "runtime_s":
            continue
        row = {"metric": m, "schematic": round(a, 6)}
        why, score = [], 0.0
        for v, lab in (("pex", "C"), ("rc", "RC")):
            view = V.get(v)
            if not isinstance(view, dict) or "error" in view:
                continue
            b = view.get(m)
            if b is None and m in view:
                why.append(f"cannot be measured on the extracted {lab} netlist: the circuit does not work there")
                row[f"extracted_{lab}"] = None
                score = max(score, 10.0)
                continue
            if not isinstance(b, (int, float)):
                continue
            row[f"extracted_{lab}"] = round(b, 6)
            w = _worse_pct(m, a, b)
            if w is None:
                continue
            row[f"worse_pct_{lab}"] = round(w, 1)
            if w > max_drop_pct:
                why.append(f"{round(w, 1)} % worse with extracted {lab}")
                score = max(score, min(10.0, w / max_drop_pct))
        if m in lost or next((k for k in lost if k.split("_")[0] == m.split("_")[0] and k in m), None):
            t = lost.get(m) or next(v for k, v in lost.items() if k.split("_")[0] == m.split("_")[0])
            why.append(f"target {t['target']} met by the schematic, lost after layout")
            score = max(score, 2.0)
        if why:
            out.append({**row, "why": "; ".join(why), "score": round(score, 2)})
    for m, t in lost.items():                                    # a target keyed by a name the views do not carry
        if not any(r["metric"] == m or (m.split("_")[0] == r["metric"].split("_")[0] and "target" in r["why"]) for r in out):
            out.append({"metric": m, "schematic": t.get("schematic"), "extracted_C": t.get("extracted_C"), "extracted_RC": t.get("extracted_RC"),
                        "why": f"target {t['target']} met by the schematic, lost after layout", "score": 2.0})
    return sorted(out, key=lambda r: -r["score"])


def perf_miss(deg):
    """One number for how much performance a layout loses (sum of the scores of `degraded`): to compare two layouts."""
    return round(sum(r["score"] for r in deg), 3)


def _rules():
    try:
        return json.load(open(os.path.join(C.ROOT, "principles", "rules.json")))
    except Exception:
        return {}


def evidence(design, so, eng=None, currents=None):
    """The measured facts a diagnosis starts from: the degraded metrics, which view loses them (extracted C alone: capacitance or
    coupling; only R+C: wire resistance), the parasitics of the critical nets and of the load-current paths, the matched pairs,
    and the rules still failing on the layout."""
    from . import parasitics as P
    deg = degraded(so)
    ex = (so or {}).get("extract") or {}
    files = ex.get("files") or {}
    ev = {"degraded_metrics": deg}
    only_rc = [r["metric"] for r in deg if r.get("worse_pct_RC", 0) > 20 and r.get("worse_pct_C", 0) <= 20 or (r.get("extracted_RC", 0) is None and r.get("extracted_C") is not None)]
    with_c = [r["metric"] for r in deg if r.get("worse_pct_C", 0) > 20 or r.get("extracted_C", 0) is None]
    ev["what_kind_of_parasitic"] = {
        "already_worse_with_capacitors_only": with_c,
        "worse_only_when_wire_resistance_is_included": only_rc,
        "reading": "a metric lost with capacitors only is a capacitance problem (wire capacitance on a loop net, unequal capacitance or coupling "
                   "on a matched pair); a metric lost only with R+C is a resistance problem (a thin or long wire in a current path, "
                   "too few vias, a sense point along a current path)"}
    try:
        if files.get("pex") and os.path.exists(files["pex"]):
            rep = P.report(design, files["pex"], files.get("rc") if files.get("rc") and os.path.exists(files["rc"]) else None, top=8)
            ev["critical_nets"] = rep.get("nets")
            if rep.get("supply_paths"):
                ev["supply_paths_pin_to_device_ohm"] = rep["supply_paths"]
    except Exception as e:
        ev["critical_nets_error"] = repr(e)[:160]
    try:
        if currents and files.get("rc") and os.path.exists(files["rc"]):
            ev["load_current_paths"] = P.load_paths(files["rc"], currents)
    except Exception as e:
        ev["load_current_paths_error"] = repr(e)[:160]
    if ex.get("matched_nets"):
        ev["matched_net_pairs_extracted"] = ex["matched_nets"]
    try:
        uneq = unequal_capacitors(design, files.get("pex"))
        if uneq:
            ev["capacitors_that_differ_between_the_two_halves"] = uneq[:6]
    except Exception:
        pass
    if C.ABLATION and deg and isinstance(so, dict):
        # the measured cause: the bench again with the wire capacitance of groups of nets left out, and with the matched pairs made
        # equal (once per sign-off: the result is kept with it)
        try:
            if "wire_c_ablation" not in so and files.get("pex") and os.path.exists(files["pex"]):
                so["wire_c_ablation"] = cell_wire_c_ablation(design, so, os.path.join(os.path.dirname(files["pex"]), "ablation")) or {}
            ab = so.get("wire_c_ablation") or {}
            if ab.get("verdict"):
                ev["measured_cause"] = {"verdict": ab["verdict"], "what": ab["what"], "nets": ab.get("nets"),
                                        "runs": [{k: r.get(k) for k in ("what", "wire_C_fF", "miss", "still_degraded", "error", "skipped") if r.get(k) is not None}
                                                 for r in ab.get("groups", [])],
                                        "reading": "loss 0 = the bench gives everything back in that run. Act on the measured cause before anything else."}
        except Exception as e:
            ev["measured_cause_error"] = repr(e)[:160]
    rules = (so or {}).get("rules") or {}
    ev["rules_not_passing_on_this_layout"] = {st: [{"id": r.get("id"), "object": r.get("object"), "status": r.get("status"), "measured": json.dumps(r.get("measured"), default=str)[:260]}
                                                    for r in rules.get(st, []) if isinstance(r, dict) and r.get("status") in ("FAIL", "WARN")][:10]
                                              for st in ("floorplan", "placement", "routing")}
    fin = (((so or {}).get("metrics") or {}).get("routing") or {}).get("final") or {}
    if fin:
        ev["layout"] = {k: fin.get(k) for k in ("width_um", "height_um", "area_um2", "utilization")}
    return ev


def perf_ticket_fallback(design, so, currents=None):
    """The ticket when the debugger agent gave no diagnosis: the same triage by rule. Resistance on a load-current path first
    (routing), then what cell_ticket knows about matched pairs, else the routing with the measured facts."""
    deg = degraded(so)
    if not deg:
        return None
    ev = evidence(design, so, currents=currents)
    lp = {n: v for n, v in (ev.get("load_current_paths") or {}).items() if isinstance(v, dict) and (v.get("drop_mV") or 0) > 50
          or ((v.get("sense_terminals") or {}).get("error_mV") or 0) > 10}
    if lp:
        return {"id": f"perf-{int(time.time())}", "owner": {"level": "cell", "block": None, "stage": "routing"}, "by": "rules (no diagnosis from the debugger agent)",
                "causes": [{"cause": "resistance_in_a_load_current_path", "what": "the load current drops this much on the wires between the pin and the "
                            "devices, or a sense terminal taps the path away from the pin", "nets": [{"net": n, **v} for n, v in lp.items()]}],
                "instruction": ["Routing: strap_net(net, component) for each of these nets before anything else (output net first), then auto_route; "
                                "sense_wire(net, component) for a divider or capacitor that hangs on the strap away from the pin. check_rules('routing') "
                                "measures RT-24."],
                "evidence": {"degraded": deg}, "expected_gain": "the regulator works over its full load range",
                "target": "every simulated metric within 20 % of the schematic, every target met"}
    mc = ev.get("measured_cause") or {}
    if mc.get("verdict"):
        v = mc["verdict"]
        nets = mc.get("nets") or []
        if v == "unequal_wire_capacitance":
            stage, todo = "routing", ("Routing: clear_routes, then the two nets of every matched pair as mirror images (same layer, same length, the same neighbours and "
                                      "crossings on both sides, the clock at the same distance from both): one auto_route() over all nets "
                                      "draws mirrored columns and lists what it could not mirror. Then null_offset() cancels the few mV that "
                                      "are left against the bench (match_coupling(net_a, net_b) for a pair that is not on the latch). "
                                      "check_rules('routing'): RT-07 and RT-21 measure the pairs.")
        elif v == "not_wire_capacitance":
            stage, todo = "placement", ("Placement: the two devices of every matched pair need the same neighbours: make_array(component, "
                                        "pattern='mirror') (A A B B drawn as a mirror image; with n_rows=2 also one common centroid), the same "
                                        "dummies at both ends. check_rules('placement'): PL-11 lists what still differs. Routing cannot repair this.")
        else:
            stage, todo = "floorplan", ("Floorplan: every device on one of these nets into ONE component or into components that touch, no other "
                                        "component between them, the group as wide as it is tall (arrange_options); a latch, its reset switches and "
                                        "its clocked devices are one group. Routing: connect these nets FIRST with direct straps between neighbours "
                                        "(route, route_stages), not with a column the height of the cell; no two of them side by side for their whole "
                                        "length; the two nets of a pair as mirror images. simulate measures the result.")
        return {"id": f"perf-{int(time.time())}", "owner": {"level": "cell", "block": None, "stage": stage}, "by": "rules, from the measured cause (no diagnosis from the debugger agent)",
                "causes": [{"cause": v + "_measured", "what": mc["what"], "nets": [{"net": n} for n in nets[:12]]}],
                "instruction": [todo], "evidence": {"degraded": deg, "measured_cause_runs": mc.get("runs")},
                "expected_gain": "the lost performance comes back", "target": "every simulated metric within 20 % of the schematic, every target met"}
    t = cell_ticket(design, so)
    if t:
        t["evidence"]["degraded"] = deg
        t["by"] = "rules (no diagnosis from the debugger agent)"
        return t
    return {"id": f"perf-{int(time.time())}", "owner": {"level": "cell", "block": None, "stage": "routing"}, "by": "rules (no diagnosis from the debugger agent)",
            "causes": [{"cause": "parasitics_of_the_critical_nets", "what": "the nets with the most wire capacitance against their devices, and their resistance",
                        "nets": (ev.get("critical_nets") or [])[:5]}],
            "instruction": ["Routing: shorten the wires of these nets (the column next to their terminals, one column instead of several), keep clocked "
                            "wires away from them, and widen a wire that carries current. get_parasitics(net) and simulate measure the result."],
            "evidence": {"degraded": deg}, "expected_gain": "the lost performance comes back",
            "target": "every simulated metric within 20 % of the schematic, every target met"}


def perf_text(t):
    """A performance ticket as an agent reads it at the top of its task."""
    L = ["## Debugger ticket: why this cell is laid out again", "",
         "The previous layout was DRC- and LVS-clean, but its post-layout simulation lost performance against the schematic "
         "(more than 20 % on a metric, a target, or a metric that could no longer be measured):"]
    for x in t["evidence"].get("degraded", [])[:10]:
        L.append(f"- {x['metric']}: schematic {x.get('schematic')}, extracted C {x.get('extracted_C', '-')}, extracted R+C {x.get('extracted_RC', '-')} ({x['why']})")
    L += ["", f"Diagnosis ({t.get('by', 'debugger')}):"]
    if t.get("summary"):
        L.append(t["summary"])
    for c in t["causes"]:
        L.append(f"- cause **{c.get('cause')}**: {c.get('what') or c.get('evidence') or ''}")
        if c.get("evidence") and c.get("what"):
            L.append(f"  - measured: {c['evidence']}")
        for k in ("nets", "components"):
            if c.get(k):
                L.append(f"  - {k}: " + json.dumps(c[k], default=str)[:500])
    L += ["", "What to do:"] + [f"- {i}" for i in t["instruction"]]
    L += ["", f"Target: {t['target']} (`simulate` measures it once the layout is LVS-clean; `get_parasitics` shows the parasitics). "
              "Everything else (DRC, LVS, matching, pin access) still holds. Keep what was good in the previous layout.", ""]
    return "\n".join(L)
