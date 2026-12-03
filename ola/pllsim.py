"""Post-route simulation of a PLL top cell (ngspice): the schematic netlist and the extracted netlists under one bench.

The bench comes from `designs/<pll>/testbench.json` (written by scripts/import_pll_tb.py: supplies, bias sources, the lock
voltage of each control pin, the output pin). It says how the circuit is operated and measured, nothing about a layout.

Bench "vco" (open loop, a few tens of ns per point): every supply and bias pin is driven as the testbench says, the
reference input is held low, and each control pin is held by an ideal source: at its lock voltage, and at lock -/+ a step
for the tuning slope. Everything is measured on pins of the top cell, so the same deck runs on the schematic and on the
extracted netlists:
  f_out_Hz             output frequency with the control pins at lock (the wire capacitance on the ring and the buffers
                       lowers it: this is the number a PLL layout changes most)
  kvco_<pin>_Hz_per_V  tuning slope of each control pin
  f_div_Hz, divide_ratio   divider output, when it is a pin: the dividers still divide at the post-layout frequency
  i_<supply>_A, power_W    supply currents

  simulate(design, views, cwd)      views = {"sch": netlist, "pex": netlist, "rc": netlist} -> {view: {metric: value}}
  compare(result, limits)           change of each metric against the schematic, and which changes are over the limit
  post_route(name, pex, cwd, ...)   the post-route stage: schematic + extracted views, the comparison, the nets with most wire capacitance
  rules(sim)                        PS-01 .. PS-03 from that result
"""
import json, os, re, subprocess, time
from concurrent.futures import ThreadPoolExecutor

import numpy as np

from . import config as C

NGSPICE = os.environ.get("OLA_NGSPICE") or "/home/USER/miniforge3/envs/ngspice/bin/ngspice"
LIB = os.path.join(C.PDKPATH, "libs.tech/ngspice/sky130.lib.spice")
PAR = int(os.environ.get("OLA_SIM_PAR", "6"))               # ngspice runs at a time


def available():
    return os.path.exists(NGSPICE) and os.path.exists(LIB)


def testbench(design):
    """The testbench record of a design, or None (only PLL top cells have one)."""
    p = os.path.join(design.get("_dir") or os.path.join(C.DESIGNS_DIR, design["name"]), "testbench.json")
    return json.load(open(p)) if os.path.exists(p) else None


def _subckt(net, name):
    txt = open(net).read()
    m = re.search(rf"^\.subckt\s+{re.escape(name)}\s+([^\n]*(?:\n\+[^\n]*)*)", txt, re.M | re.I)
    if not m:
        raise RuntimeError(f"no .subckt {name} in {net}")
    return re.sub(r"\n\+", " ", m.group(1)).split(), txt


RAMP = 5e-9      # supply ramp of a run that starts from zero


def deck(design, tb, net, control, tstop, ramp=False):
    """One open-loop run: `control` = {pin: volts}. ramp: no DC operating point; every voltage source rises from 0 in RAMP
    seconds and the transient starts from zero (`uic`). For a circuit whose DC solution is a state it never reaches when
    it is switched on (a bias loop latched at a rail: seen on an R+C netlist, 13 mA instead of 0.7 mA and no oscillation)."""
    name = design["name"]
    pins, txt = _subckt(net, name)
    vdd = tb["vdd"]
    known = set(re.findall(r"[A-Za-z0-9_.#/\[\]]+", txt))
    L = [f"* {name}: open-loop bench", f'.lib "{LIB}" {tb.get("corner", "tt")}', ".temp 27",
         ".option reltol=1e-4 abstol=1e-12 vntol=1e-6 method=gear", f'.include "{net}"',
         "XDUT " + " ".join("0" if p in tb["ground"] else p for p in pins) + f" {name}"]
    for s in tb["sources"]:
        p = s["pin"]
        if p not in pins:
            continue
        if s["kind"] == "v":
            L.append(f"V{p} {p} 0 " + (f"pwl(0 0 {RAMP:g} {s['value']})" if ramp else f"{s['value']}"))
        elif s["kind"] == "i":                              # current from a supply into the pin
            L.append(f"I{p} {s['from']} {p} {s['value']}")
        elif s["kind"] == "pwl":
            L.append(f"V{p} {p} 0 pwl({' '.join(str(x) for x in s['points'])})" + (f" td={RAMP:g}" if ramp else ""))
    L.append(f"V{tb['ref']['pin']} {tb['ref']['pin']} 0 0")
    for p, v in control.items():
        if p in pins:
            L.append(f"V{p} {p} 0 " + (f"pwl(0 0 {RAMP:g} {v})" if ramp else f"{v}"))
    for p in pins:                                         # outputs and anything else: left open (a 1 fF tie keeps the node defined)
        if p not in tb["ground"] and not any(l.split()[0] in (f"V{p}", f"I{p}") for l in L[6:]):
            L.append(f"C{p}_open {p} 0 1f")
    ic = []
    for hi, lo in tb.get("kick", []):                       # two opposite phases of the ring: start it at once
        if hi in known and lo in known:
            ic += [f"v(xdut.{hi})={vdd}", f"v(xdut.{lo})=0"]
    if ic and not ramp:
        L.append(".ic " + " ".join(ic))
    sup = [s["pin"] for s in tb["sources"] if s["kind"] == "v" and s.get("supply") and s["pin"] in pins]
    probes = [f"v({tb['out']['pin']})"] + ([f"v({tb['div']['pin']})"] if tb.get("div") and tb["div"]["pin"] in pins else []) + [f"i(V{p})" for p in sup]
    step = tb.get("max_step_s") or 1.0 / tb["out"]["f_Hz"] / 150
    L += [".control", f"tran {step / 2:.4g} {tstop:.6g} 0 {step:.4g}" + (" uic" if ramp else ""), "set wr_singlescale", "set wr_vecnames",
          f"wrdata out.txt {' '.join(probes)}", ".endc", ".end", ""]
    return "\n".join(L), probes, sup


def _freq(t, v, level, t0):
    k = np.where((v[:-1] < level) & (v[1:] >= level) & (t[1:] > t0))[0]
    if len(k) < 3:
        return None, 0
    tc = t[k] + (level - v[k]) / (v[k + 1] - v[k]) * (t[k + 1] - t[k])
    return float((len(tc) - 1) / (tc[-1] - tc[0])), len(tc)


def _tstop(tb, f, div=True):
    """Run length for an output at frequency f: 40 output periods, or 4.5 periods of the divider output when it is measured."""
    n = tb["div"]["N"] if (tb.get("div") and div) else 0
    return max(40.0, 4.5 * n) / f + tb.get("settle_s", 0.0)


def _one(design, tb, net, control, cwd, tag, tstop=None, ramp=False):
    os.makedirs(cwd, exist_ok=True)
    tstop = (tstop or _tstop(tb, tb["out"]["f_Hz"])) + (2 * RAMP if ramp else 0.0)
    txt, probes, sup = deck(design, tb, net, control, tstop, ramp)
    d = os.path.join(cwd, tag)
    os.makedirs(d, exist_ok=True)
    open(os.path.join(d, "deck.spice"), "w").write(txt)
    t0 = time.time()
    r = subprocess.run([NGSPICE, "-b", "deck.spice"], cwd=d, capture_output=True, text=True, stdin=subprocess.DEVNULL,
                       timeout=float(os.environ.get("OLA_SIM_TIMEOUT", "3600")))
    open(os.path.join(d, "ngspice.log"), "w").write(r.stdout + r.stderr)
    f = os.path.join(d, "out.txt")
    if not os.path.exists(f):
        raise RuntimeError("ngspice wrote no data: " + (r.stdout + r.stderr)[-400:])
    a = np.loadtxt(f, skiprows=1)
    os.remove(f)                                           # the waveforms are large; the numbers below are what is kept
    t, vdd = a[:, 0], tb["vdd"]
    start = tb.get("settle_s", 0.0) + 0.3 * (tstop - tb.get("settle_s", 0.0))
    out = {"control": control, "tstop_s": tstop, "runtime_s": round(time.time() - t0, 1), **({"start": "supply ramp"} if ramp else {})}
    out["f_out_Hz"], out["cycles"] = _freq(t, a[:, 1], vdd / 2, start)
    k = t > start
    out["swing_V"] = round(float(a[k, 1].max() - a[k, 1].min()), 3)
    col = 2
    if tb.get("div") and f"v({tb['div']['pin']})" in probes:
        out["f_div_Hz"], _ = _freq(t, a[:, 2], vdd / 2, tb.get("settle_s", 0.0) + 0.05 * tstop)
        col = 3
    for i, p in enumerate(sup):
        out[f"i_{p}_A"] = float(-np.trapz(a[k, col + i], t[k]) / (t[k][-1] - t[k][0]))
    return out


def _view(design, tb, net, cwd, v, quick=False):
    ctl = tb["control"]
    lock = {c["pin"]: c["lock_V"] for c in ctl}
    runs = [("lock", lock)]
    for c in ctl:
        for sgn, nm in ((-1, "lo"), (1, "hi")):
            runs.append((f"{c['pin']}_{nm}", dict(lock, **{c["pin"]: round(c["lock_V"] + sgn * c["step_V"], 4)})))
    fn = tb["out"]["f_Hz"]
    wd = os.path.join(cwd, v)
    L = _safe(design, tb, net, lock, wd, "lock")
    if "error" in L:
        return {"error": L["error"]}
    need_div = bool(tb.get("div")) and not L.get("f_div_Hz") and not quick
    if L.get("f_out_Hz") and (L["cycles"] < 15 or need_div) and L["f_out_Hz"] < fn:      # slower than the design frequency: a longer run
        L2 = _safe(design, tb, net, lock, wd, "lock_long", min(_tstop(tb, L["f_out_Hz"]), 25 * _tstop(tb, fn)))
        if "error" not in L2 and L2.get("f_out_Hz"):
            L2["runtime_s"] += L["runtime_s"]
            L = L2
    elif not L.get("f_out_Hz"):                            # nothing seen: a start from zero with a supply ramp, then a run three times as long
        L2 = _safe(design, tb, net, lock, wd, "lock_ramp", _tstop(tb, 0.5 * fn), True)
        if "error" in L2 or not L2.get("f_out_Hz"):
            L2 = _safe(design, tb, net, lock, wd, "lock_long", 3 * _tstop(tb, fn))
        if "error" not in L2 and L2.get("f_out_Hz"):
            L2["runtime_s"] += L["runtime_s"]
            L = L2
    ramp = L.get("start") == "supply ramp"
    ts = _tstop(tb, L["f_out_Hz"] or fn, div=False)
    if quick:                                              # the lock point only: output frequency and power
        runs = runs[:1]
    with ThreadPoolExecutor(max_workers=PAR) as ex:
        res = dict(zip([r[0] for r in runs[1:]], ex.map(lambda r: _safe(design, tb, net, r[1], wd, r[0], ts, ramp), runs[1:])))
    res["lock"] = L
    out = {"f_out_Hz": L["f_out_Hz"], "swing_V": L["swing_V"]}
    if ramp:
        out["note"] = "started from zero with a supply ramp: from the DC operating point the simulator found, the output did not oscillate"
    if L["f_out_Hz"] is None:
        out["error"] = "the output does not oscillate with the control pins at lock"
    for c in ctl:
        lo, hi = res.get(f"{c['pin']}_lo", {}), res.get(f"{c['pin']}_hi", {})
        if lo.get("f_out_Hz") and hi.get("f_out_Hz"):
            out[f"kvco_{c['pin']}_Hz_per_V"] = (hi["f_out_Hz"] - lo["f_out_Hz"]) / (2 * c["step_V"])
            out[f"f_out_{c['pin']}_lo_Hz"], out[f"f_out_{c['pin']}_hi_Hz"] = lo["f_out_Hz"], hi["f_out_Hz"]
    if L.get("f_div_Hz") and L.get("f_out_Hz"):
        out["f_div_Hz"] = L["f_div_Hz"]
        out["divide_ratio"] = round(L["f_out_Hz"] / L["f_div_Hz"], 3)
    p = 0.0
    for s in tb["sources"]:
        if s["kind"] == "v" and s.get("supply") and f"i_{s['pin']}_A" in L:
            out[f"i_{s['pin']}_A"] = L[f"i_{s['pin']}_A"]
            p += L[f"i_{s['pin']}_A"] * s["value"]
    out["power_W"] = p
    out["runtime_s"] = round(sum(r.get("runtime_s", 0) for r in res.values()), 1)
    return out


def _safe(*a):
    try:
        return _one(*a)
    except Exception as e:
        return {"error": f"{type(e).__name__}: {str(e)[:300]}"}


def simulate(design, views, cwd, quick=False):
    """{view: metrics}; a view whose netlist is missing is left out. quick: the lock point only (no tuning slope, no divider)."""
    tb = testbench(design)
    if tb is None:
        return {"error": "no testbench.json for this design"}
    if not available():
        return {"error": "ngspice or the SKY130 model library was not found (OLA_NGSPICE, PDKPATH)"}
    cwd = os.path.abspath(cwd)
    out = {}
    for v, net in views.items():
        if net and os.path.exists(net):
            try:
                out[v] = _view(design, tb, os.path.abspath(net), cwd, v, quick and v != "sch")
            except Exception as e:
                out[v] = {"error": f"{type(e).__name__}: {str(e)[:300]}"}
    return out


KEYS = ("f_out_Hz", "power_W")


# ---------------------------------------------------------------------------- the netlists that are compared
LD = 0.29        # um of diffusion on each side of a gate: the drain / source areas of a single-finger device


def schematic_view(name, cwd, ld=LD):
    """The schematic the layout is compared with: designs/<name>/schematic.spice, with drain / source areas added to every
    transistor that has none. A netlist with W, L and m only has no junction capacitance at all, and no layout can match
    that (pll_schober2016: 1442 MHz without areas, 1349 MHz with them; the design value is 1350 MHz)."""
    os.makedirs(cwd, exist_ok=True)
    out, L = os.path.join(cwd, "schematic_areas.spice"), []
    for l in open(os.path.join(C.DESIGNS_DIR, name, "schematic.spice")):
        m = re.search(r"sky130_fd_pr__[np]fet\S*\s.*?\bW=([\d.eE+-]+)", l, re.I)
        if m and not re.search(r"\bad=", l, re.I):
            w = float(m.group(1))
            l = l.rstrip("\n") + f" ad={ld * w:.4g} as={ld * w:.4g} pd={2 * (w + ld):.4g} ps={2 * (w + ld):.4g}\n"
        L.append(l)
    open(out, "w").write("".join(L))
    return out


def _dev(t):
    """((model, nets), (w, l), multiplier, nets) of a device line: the same key for a schematic line and an extracted line."""
    i = next((k for k, x in enumerate(t) if x.lower().startswith("sky130_fd_pr__")), None)
    if i is None or not t[0].upper().startswith("X"):
        return None, None, 0, []
    par = {a.split("=")[0].lower(): a.split("=")[1] for a in t[i + 1:] if "=" in a}
    nets = t[1:i]
    f = lambda k: float(par[k]) if k in par else None
    key = (nets[1], frozenset((nets[0], nets[2])), nets[3]) if "fet" in t[i] and len(nets) == 4 else frozenset(nets)
    return (t[i].lower(), key), (f("w"), f("l")), int(float(par.get("m", par.get("mult", 1)))), nets


def added_devices(sch, pex, held=()):
    """Devices of the extracted netlist that the schematic does not have (dummies), as {"line", "loads": [nets]}.
    `loads` is not empty when the device is a real load on a net the bench does not hold: a capacitor or resistor between two
    different nets, or a transistor whose gate is on such a net and not tied to its own body (a dummy gate on the body net of
    its well is off, whatever that net is). A dummy must not do that; LVS cannot see it, because the reference netlist lists
    the dummies the layout draws. Sizes are compared with the tolerance of the drawing grid (W=6.667 is drawn 6.665)."""
    near = lambda a, b: (a is None and b is None) or (a is not None and b is not None and abs(a - b) <= max(0.011, 0.01 * abs(a)))
    have, out = {}, []
    for l in open(sch):
        k, sz, m, _ = _dev(l.split())
        if k:
            have.setdefault(k, []).append([sz, m])
    for l in open(pex):
        t = l.split()
        k, sz, _, nets = _dev(t)
        if not k:
            continue
        hit = next((e for e in have.get(k, []) if e[1] > 0 and near(e[0][0], sz[0]) and near(e[0][1], sz[1])), None)
        if hit:
            hit[1] -= 1
            continue
        if "fet" in k[0] and len(nets) == 4:
            loads = [nets[1]] if nets[1] not in held and nets[1] != nets[3] else []
        else:
            loads = sorted(set(nets) - set(held)) if len(set(nets)) > 1 else []
        out.append({"line": l.strip(), "model": k[0], "nets": nets, "loads": loads})
    return out


def strip_netlist(pex, out, caps=True, drop=()):
    """A copy of an extracted netlist without its capacitors (caps=False) and / or without the device lines in `drop`."""
    drop = set(drop)
    L = [l for l in open(pex) if l.strip() not in drop and (caps or not (l[:1] in "Cc" and len(l.split()) >= 4))]
    open(out, "w").write("".join(L))
    return out


def breakdown(name, pex, cwd, sch, held=()):
    """Where the change of the output frequency comes from: lock-point runs of the extracted netlist without its wire
    capacitors (the devices as drawn), and without the devices the layout added. sch: the schematic view's result."""
    tb = testbench({"name": name})
    cwd = os.path.abspath(cwd)
    os.makedirs(cwd, exist_ok=True)
    add = added_devices(os.path.join(C.DESIGNS_DIR, name, "schematic.spice"), pex, held)
    live = [a for a in add if a["loads"]]
    views = {"devices_only": strip_netlist(pex, os.path.join(cwd, "devices_only.spice"), caps=False)}
    if live:
        d = [a["line"] for a in live]
        views["devices_only_without_them"] = strip_netlist(pex, os.path.join(cwd, "devices_only_without_them.spice"), caps=False, drop=d)
        views["wires_without_them"] = strip_netlist(pex, os.path.join(cwd, "wires_without_them.spice"), drop=d)
    lock = {c["pin"]: c["lock_V"] for c in tb["control"]}
    ts = _tstop(tb, 0.3 * tb["out"]["f_Hz"], div=False)
    with ThreadPoolExecutor(max_workers=PAR) as ex:
        res = dict(zip(views, ex.map(lambda k: _safe({"name": name}, tb, views[k], lock, cwd, k, ts), views)))
    f0 = sch.get("f_out_Hz")
    pct = lambda f: None if not (f and f0) else round((f / f0 - 1) * 100, 1)
    out = {"devices_added_by_the_layout": len(add),
           "added_devices_that_load_a_net": [{"device": a["line"][:90], "loads": a["loads"]} for a in live],
           "f_out_Hz": {k: r.get("f_out_Hz") for k, r in res.items()},
           "change_pct_vs_schematic": {k: pct(r.get("f_out_Hz")) for k, r in res.items()}}
    load = {}
    for a in live:
        for n in a["loads"]:
            load[n] = load.get(n, 0) + 1
    out["nets_loaded_by_added_devices"] = load
    return out


# ---------------------------------------------------------------------------- one module extracted, the rest schematic
def bench_nets(tb):
    """Nets the bench starts or measures: a block that touches none of them is not exercised by the open-loop bench."""
    n = {x for pair in tb.get("kick", []) for x in pair} | {tb["out"]["pin"]}
    if tb.get("div"):
        n.add(tb["div"]["pin"])
    return n


def module_netlist(top, spec, ext, out, ground=None):
    """The schematic of the whole design (with drain / source areas) in which every instance of ONE block is replaced by that
    block's extracted netlist `ext` (C or R+C). spec: the block's record of blocks.json (instances with devmap and netmap).
    What the bench then measures against the plain schematic is what this block's layout alone does to the circuit."""
    sub = re.compile(r"(\.[tn]\d+)$")
    src = open(schematic_view(top, os.path.dirname(os.path.abspath(out)))).read()
    src = re.sub(r"\n\+", " ", src).splitlines()
    gone = {d for inst in spec["instances"] for d in inst["devmap"].values()}
    head = [l for l in src if not (l.split() and l.split()[0] in gone) and not l.lower().startswith(".ends")]
    ground = ground or "VSS"
    L = []
    for inst in spec["instances"]:
        nm, pre = inst["netmap"], re.sub(r"\W", "_", inst["name"])

        def net(n):
            m = sub.search(n)
            b, sfx = (n[:m.start()], m.group(1)) if m else (n, "")
            if b in ("VSUBS", "0"):
                return nm.get(ground, ground)
            if b in nm and not sfx:
                return nm[b]
            return f"{pre}__{b}{sfx}"                       # a net inside the block, or a sub-node of one of its nets
        for l in re.sub(r"\n\+", " ", open(ext).read()).splitlines():
            t = l.split()
            if not t or t[0][0] in ".*":
                continue
            k = t[0][0].upper()
            if k == "X":
                i = next(j for j, x in enumerate(t) if x.lower().startswith("sky130_fd_pr__"))
                L.append(" ".join([f"X{pre}_{t[0][1:]}"] + [net(x) for x in t[1:i]] + t[i:]))
            elif k in "CR" and len(t) >= 4:
                a, b = net(t[1]), net(t[2])
                if a != b:
                    L.append(f"{k}{pre}_{t[0][1:]} {a} {b} {t[3]}")
    open(out, "w").write("\n".join(head + [f"* block {spec.get('design_name', '')}: extracted"] + L + [".ends", ""]))
    return out


def module_sim(top, spec, ext, cwd, sch=None, quick=True, rc=None):
    """The post-layout simulation of ONE module: the top-level bench with this block extracted and everything else schematic.
    Returns {"exercised", "schematic", "module", "change_pct", "over_limit", ...}; "exercised" is False (and nothing is run) when
    the block touches none of the nets the bench starts or measures. None when the design has no bench."""
    from . import checks as K
    tb = testbench({"name": top})
    if tb is None or not available():
        return None
    mine = {n for inst in spec["instances"] for n in inst["netmap"].values()}
    if not mine & bench_nets(tb):
        return {"exercised": False, "note": "this block touches no net that the open-loop bench starts or measures: judge it by its parasitics (RT-18)"}
    cwd = os.path.abspath(cwd)
    os.makedirs(cwd, exist_ok=True)
    t0 = time.time()
    if sch is None:
        sch = schematic_result(top, os.path.join(cwd, "sch"))
    views = {"pex": module_netlist(top, spec, ext, os.path.join(cwd, "module_pex.spice"), tb["ground"][0])}
    if rc and os.path.exists(rc):
        views["rc"] = module_netlist(top, spec, rc, os.path.join(cwd, "module_rc.spice"), tb["ground"][0])
    if "error" in sch:
        return {"exercised": True, "error": f"the schematic did not simulate: {sch['error']}", "module": {}, "change_pct": {}, "view": "pex",
                "schematic": {}, "f_out_change_pct": None}
    res = {"sch": sch, **simulate({"name": top}, views, cwd, quick)}
    R = K.rules()
    lim = R.get("RT-19", {}).get("max_change_pct", 10.0)
    cmp_ = compare(res, {"f_out_Hz": lim})
    v = "rc" if "rc" in res and "error" not in res["rc"] and res["rc"].get("f_out_Hz") else "pex"
    out = {"exercised": True, "bench": tb["bench"] + (" (lock point only)" if quick else ""), "view": v,
           "schematic": {k: sch.get(k) for k in ("f_out_Hz", "power_W", "divide_ratio") if k in sch},
           "module": {vv: {k: r.get(k) for k in ("f_out_Hz", "power_W", "divide_ratio", "error", "note") if k in r} for vv, r in res.items() if vv != "sch"},
           "change_pct": {vv: c.get("change_pct", {}) for vv, c in cmp_.items()}, "limit_pct": lim, "seconds": round(time.time() - t0, 1)}
    out["f_out_change_pct"] = out["change_pct"].get(v, {}).get("f_out_Hz")
    return out


_SCH_LOCK = {}
_SCH_GUARD = __import__("threading").Lock()


def schematic_result(top, cwd, shared=None):
    """The schematic under the bench (simulated once; `shared`: a json file the blocks of one run share). The blocks of a run
    finish in parallel threads: one of them simulates, the others wait for its file instead of writing into the same folder."""
    with _SCH_GUARD:
        lock = _SCH_LOCK.setdefault(os.path.abspath(shared or cwd), __import__("threading").Lock())
    with lock:
        if shared and os.path.exists(shared):
            try:
                r = json.load(open(shared))
                if "error" not in r:
                    return r
            except Exception:
                pass
        r = simulate({"name": top}, {"sch": schematic_view(top, cwd)}, cwd).get("sch", {"error": "no result"})
        if shared and "error" not in r:
            os.makedirs(os.path.dirname(shared), exist_ok=True)
            tmp = f"{shared}.{os.getpid()}.tmp"
            json.dump(r, open(tmp, "w"))
            os.replace(tmp, shared)
        return r


def compare(res, limits=None, base="sch"):
    """Change of every metric against the schematic (percent), and the changes over their limit.
    limits: {"f_out_Hz": 10, ...} = largest allowed change in percent (absolute value)."""
    limits = limits or {}
    b = res.get(base) or {}
    out = {}
    for v, r in res.items():
        if v == base or not isinstance(r, dict):
            continue
        if "error" in r or "error" in b:
            out[v] = {"error": r.get("error") or ("schematic: " + str(b.get("error")))}
            continue
        mag = lambda k, x: abs(x) if k.startswith("kvco") else x          # a tuning slope may be negative: compare its size
        chg = {k: round((mag(k, r[k]) - mag(k, b[k])) / abs(b[k]) * 100, 2) for k in r
               if isinstance(r.get(k), (int, float)) and isinstance(b.get(k), (int, float)) and abs(b[k]) > 1e-30
               and k not in ("runtime_s", "divide_ratio")}
        over = {k: {"change_pct": chg[k], "limit_pct": lim} for k, lim in limits.items() if k in chg and abs(chg[k]) > lim}
        o = {"change_pct": chg, "over_limit": over}
        if "divide_ratio" in b:
            o["divide_ratio"] = {"schematic": b["divide_ratio"], "post_layout": r.get("divide_ratio"),
                                 "same": r.get("divide_ratio") is not None and abs(r["divide_ratio"] - b["divide_ratio"]) < 0.02 * b["divide_ratio"]}
        out[v] = o
    return out


def post_route(name, pex, cwd, D=None, home=None, rc=None, sch=None, net_C=None, quick=False):
    """The post-route stage of one PLL layout. pex / rc: extracted netlists of the top cell. D: the top Design (net classes), home:
    {net: [block instances]}, sch: an earlier schematic result (it never changes within a run), net_C: {net: fF} when already known.
    None when the design has no testbench."""
    from . import checks as K
    d = {"name": name}
    tb = testbench(d)
    if tb is None or not available():
        return None
    R = K.rules()
    t0 = time.time()
    if sch is None:
        sch = simulate(d, {"sch": schematic_view(name, os.path.join(cwd, "sch"))}, os.path.join(cwd, "sch")).get("sch", {"error": "no result"})
    views = {"pex": pex, **({"rc": rc} if rc else {})}
    res = {"sch": sch, **simulate(d, views, cwd, quick)}
    cmp_ = compare(res, {"f_out_Hz": R["PS-01"]["max_change_pct"], "power_W": R["PS-03"]["max_change_pct"]})
    if net_C is None:
        from .engine import net_caps
        net_C = net_caps(pex)[0]
    big = []
    if D is not None:
        held = {x["pin"] for x in tb["sources"]} | {c["pin"] for c in tb["control"]} | set(tb["ground"])     # driven by the bench: not switching
        keep = lambda n: n in D.nets and n not in held and D.net_type(n) not in ("supply", "bias") and not D.nets[n].get("sensitive")
        big = [{"net": n, "C_fF": round(c, 2), "class": D.net_type(n), "blocks": (home or {}).get(n, [])}
               for n, c in sorted(((n, c) for n, c in net_C.items() if keep(n)), key=lambda x: -x[1])[:12]]
    held = {x["pin"] for x in tb["sources"]} | {c["pin"] for c in tb["control"]} | set(tb["ground"]) | {"VSUBS", "0"}
    if D is not None:
        held |= {n for n in D.nets if D.net_type(n) in ("supply", "bias")}
    out = {"bench": tb["bench"] + (" (lock point only)" if quick else ""), "views": res, "compare": cmp_, "most_wire_capacitance_fF": big,
           "schematic": "designs/<pll>/schematic.spice with drain / source areas added (0.29 um of diffusion on each side of a gate)"}
    if quick:                                              # no simulation: only the list of dummies that load a net
        add = [a for a in added_devices(os.path.join(C.DESIGNS_DIR, name, "schematic.spice"), pex, held) if a["loads"]]
        out["breakdown"] = {"added_devices_that_load_a_net": [{"device": a["line"][:90], "loads": a["loads"]} for a in add]}
    elif "error" not in sch and "error" not in res.get("pex", {"error": 1}):
        try:
            out["breakdown"] = breakdown(name, pex, os.path.join(cwd, "breakdown"), sch, held)
        except Exception as e:
            out["breakdown"] = {"error": f"{type(e).__name__}: {str(e)[:200]}"}
    out["seconds"] = round(time.time() - t0, 1)
    return out


def add_view(sim, name, view, net, cwd, quick=True):
    """One more extracted view (e.g. "rc") into a post_route() result; the comparison is made again."""
    from . import checks as K
    R = K.rules()
    out = dict(sim, views=dict(sim["views"]))
    t0 = time.time()
    out["views"].update(simulate({"name": name}, {view: net}, cwd, quick))
    out["compare"] = compare(out["views"], {"f_out_Hz": R["PS-01"]["max_change_pct"], "power_W": R["PS-03"]["max_change_pct"]})
    out["seconds"] = round(sim.get("seconds", 0) + time.time() - t0, 1)
    out.setdefault("notes", []).append(f"{view} view: " + ("lock point only" if quick else "full bench"))
    return out


def rules(sim):
    """PS-01 .. PS-03 from a post_route() result (the R+C view when there is one, else the C view)."""
    from . import checks as K
    R, out = K.rules(), []
    if sim is None:
        return out
    view = "rc" if "rc" in sim["views"] and "error" not in sim["views"]["rc"] else "pex"
    post, sch, cp = sim["views"].get(view) or {}, sim["views"].get("sch") or {}, sim["compare"].get(view, {})
    T1 = R["PS-01"]["max_change_pct"]
    if "error" in post or "error" in sch or "error" in cp or not post.get("f_out_Hz"):
        err = post.get("error") or sch.get("error") or cp.get("error") or "the output does not oscillate"
        return [K._r("PS-01", False, {"simulation": err}, f"within {T1} % of the schematic")]
    chg = cp["change_pct"]
    bd = sim.get("breakdown") or {}
    out.append(K._r("PS-01", abs(chg.get("f_out_Hz", 0.0)) <= T1,
                    {"view": view, "f_out_schematic_Hz": round(sch["f_out_Hz"]), "f_out_post_layout_Hz": round(post["f_out_Hz"]),
                     "change_pct": chg.get("f_out_Hz"), "tuning_slope_change_pct": {k: v for k, v in chg.items() if k.startswith("kvco")},
                     "nets_with_most_wire_capacitance": sim["most_wire_capacitance_fF"][:8],
                     **({"change_pct_without_wire_capacitance": bd["change_pct_vs_schematic"]} if bd.get("change_pct_vs_schematic") else {})},
                    f"within {T1} % of the schematic",
                    fix="the oscillator and its buffers slow down with every fF of wire on their nets. Between blocks: keep the nets listed "
                        "here short (blocks that share them side by side, pins facing each other). A net that lies in one block only is "
                        "that block's own wiring: it is fixed at this level"))
    dr = cp.get("divide_ratio")
    if dr and dr.get("post_layout") is None and view == "rc":            # the R+C view is a short run: the divider is judged on the C view
        dr = sim["compare"].get("pex", {}).get("divide_ratio")
    if dr and "lock point only" not in sim["bench"]:       # the short run inside a rule check does not measure the divider
        out.append(K._r("PS-02", bool(dr["same"]), dr, "the dividers divide by the same ratio after layout",
                        fix="a clock between the divider stages is too slow or too weak after layout: shorten that net"))
    T3 = R["PS-03"]["max_change_pct"]
    out.append(K._r("PS-03", abs(chg.get("power_W", 0.0)) <= T3,
                    {"power_schematic_W": sch.get("power_W"), "power_post_layout_W": post.get("power_W"), "change_pct": chg.get("power_W")},
                    f"within {T3} % of the schematic"))
    live = bd.get("added_devices_that_load_a_net")
    if live is not None and "PS-04" in R:
        out.append(K._r("PS-04", not live, {"devices": live[:12], "count": len(live)}, "no dummy is a load on a net",
                        fix="a dummy capacitor or resistor must have all its terminals on one net, and a dummy transistor its gate on its "
                            "body net; these come from the block that draws them"))
    return out


def table(sim):
    """Markdown lines of a post-route result: one row per metric, schematic / extracted C / extracted R+C with the change."""
    v = sim["views"]
    sch = v.get("sch", {})
    ext = [(k, t) for k, t in (("pex", "Extracted C"), ("rc", "Extracted R+C")) if k in v]
    if "error" in sch or not ext:
        return [f"Post-route simulation failed: {sch.get('error') or 'no extracted view'}"]
    fmt = lambda k, x: "-" if x is None else (f"{x / 1e6:.1f} MHz/V" if k.endswith("_Hz_per_V") else f"{x / 1e6:.1f} MHz" if k.endswith("_Hz")
                                             else f"{x * 1e3:.3f} mW" if k.endswith("_W") else f"{x * 1e3:.3f} mA" if k.endswith("_A") else f"{x}")
    notes = list(sim.get("notes") or []) + [f"{t}: {v[e]['note']}" for e, t in ext if isinstance(v.get(e), dict) and v[e].get("note")]
    L = [f"Bench: {sim['bench']}." + (" " + "; ".join(notes) + "." if notes else "")
         + (f" Schematic: {sim['schematic']}." if sim.get("schematic") else ""), "",
         "| Metric | Schematic | " + " | ".join(f"{t} | Change" for _, t in ext) + " |", "|---|---|" + "---|---|" * len(ext)]
    for k in [k for k in sch if k not in ("runtime_s", "swing_V", "divide_ratio") and not k.endswith(("_lo_Hz", "_hi_Hz"))]:
        row = f"| {k} | {fmt(k, sch.get(k))} |"
        for e, _ in ext:
            if "error" in v[e]:
                row += f" failed: {v[e]['error'][:60]} | - |"
                continue
            chg = sim["compare"].get(e, {}).get("change_pct", {})
            row += f" {fmt(k, v[e].get(k))} | {str(chg.get(k)) + ' %' if k in chg else '-'} |"
        L.append(row)
    if "divide_ratio" in sch:
        L.append(f"| divide_ratio | {sch['divide_ratio']} |" + "".join(
            f" {v[e].get('divide_ratio', '-')} | {'same' if sim['compare'].get(e, {}).get('divide_ratio', {}).get('same') else ('-' if v[e].get('divide_ratio') is None else 'DIFFERENT')} |"
            for e, _ in ext))
    bd = sim.get("breakdown") or {}
    cps = bd.get("change_pct_vs_schematic") or {}
    if cps:
        txt = {"devices_only": "the extracted devices without any wire capacitance",
               "devices_only_without_them": "the same without the dummies that load a net",
               "wires_without_them": "with wire capacitance but without those dummies"}
        L += ["", "Where the change of the output frequency comes from (lock point, against the schematic): "
              + "; ".join(f"{txt.get(k, k)} {v} %" for k, v in cps.items() if v is not None) + "."]
    if bd.get("added_devices_that_load_a_net"):
        L += ["", f"**{len(bd['added_devices_that_load_a_net'])} dummy device(s) are a real load** on: "
              + ", ".join(f"{n} ({k})" for n, k in sorted((bd.get("nets_loaded_by_added_devices") or {}).items())) + "."]
    big = sim.get("most_wire_capacitance_fF") or []
    if big:
        L += ["", "Switching nets with the most wire capacitance (fF; the blocks whose devices the net touches): "
              + ", ".join(f"{b['net']} {b['C_fF']} ({'/'.join(b['blocks']) or '-'})" for b in big[:8]) + "."]
    return L
