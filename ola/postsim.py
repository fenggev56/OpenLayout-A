"""Post-layout simulation (ngspice) with the benchmark's own testbenches.

The testbenches live in the reference flow (`Test_data/<level>/flow/sim.py`; bias point, load, stimulus). They
describe how the circuit is measured, not how it is laid out, so using them does not leak the reference layout.
This module is the only run-time code that reads them. It never returns anything but simulation numbers.

  simulate(design, views, cwd)      views = {"sch": netlist, "pex": netlist, ...} -> {view: {metric: value}}
  gradient(design, fingers, ...)    device-level cells: the schematic is expanded to one instance per placed unit, each with
                                    the process deviation of its own position (linear in x, in y, and a centred bowl), and the
                                    testbench is run again: simulated gradient sensitivity, as in the reference `metrics.py`.
  targets(design, result)           medium-hard blocks: pass / fail of each requirement target.
"""
import importlib.util, json, os, re, shutil, sys, threading

from . import config as C

NGSPICE = os.environ.get("OLA_NGSPICE") or shutil.which("ngspice") or "/home/USER/miniforge3/envs/ngspice/bin/ngspice"
_LOCK = threading.Lock()
_MODS = {}


def available():
    return bool(NGSPICE) and os.path.exists(NGSPICE)


def _load(level):
    """Import the reference flow's designs / sim (/ metrics) modules of one benchmark level under private names."""
    with _LOCK:
        if level in _MODS:
            return _MODS[level]
        flow = os.path.join(C.TEST_DATA, level, "flow")
        saved = {k: sys.modules.pop(k, None) for k in ("designs", "sim", "metrics")}
        sys.path.insert(0, flow)
        try:
            mods = {}
            for name in ("designs", "sim") + (("metrics",) if os.path.exists(os.path.join(flow, "metrics.py")) else ()):
                spec = importlib.util.spec_from_file_location(name, os.path.join(flow, name + ".py"))
                m = importlib.util.module_from_spec(spec)
                sys.modules[name] = m
                spec.loader.exec_module(m)
                mods[name] = m
            mods["sim"].NGSPICE = NGSPICE
        finally:
            sys.path.remove(flow)
            for k in ("designs", "sim", "metrics"):
                sys.modules.pop(k, None)
                if saved[k] is not None:
                    sys.modules[k] = saved[k]
        _MODS[level] = mods
        return mods


def _bandgap_dir(design):
    """The folder with the bandgap's ready-to-run decks (evaluation set: bandgap/<name>/reference/testbench), or None."""
    d = os.path.join(C.EVAL_SET, "bandgap", design["name"], "reference", "testbench")
    return d if os.path.exists(os.path.join(d, "tb.json")) and os.path.exists(os.path.join(C.TEST_DATA, "bandgap_testbench", "measure.py")) else None


def _bandgap_dut(net, design, dst):
    """One netlist as the device under test of the bandgap decks: the cell under the design's name with its pins in the
    design's order (Magic writes them in its own order; a substrate node it adds is tied to the ground pin), and the
    xhigh-poly resistors on the corrected model the decks include."""
    txt = re.sub(r"\n\+", " ", open(net).read())
    pins = list(design["pins"])
    gnd = next((p for p in pins if p.lower() in ("vss", "gnd", "vssa", "avss", "0")), pins[1] if len(pins) > 1 else pins[0])
    out = []
    for l in txt.splitlines():
        if l.lower().startswith(".subckt"):
            t = l.split()
            ports = [x for x in t[2:] if "=" not in x]
            extra = [x for x in ports if x not in pins]
            miss = [x for x in pins if x not in ports]
            if miss:
                raise ValueError(f"the netlist has no port for the pins {miss}")
            l = f".subckt {design['name']} " + " ".join(pins)
            sub = extra
        elif l.lower().startswith(".ends"):
            l = ".ends"
        out.append(l)
    txt = "\n".join(out) + "\n"
    for x in locals().get("sub", []):
        txt = re.sub(rf"(?<![\w#.]){re.escape(x)}(?![\w#.])", gnd, txt)
    txt = txt.replace("sky130_fd_pr__res_xhigh_po_0p35", "bg_res_xhigh_po_0p35")
    open(dst, "w").write(txt)


def _bandgap_tb(d, net, cwd, tag):
    """The 15 PVT decks of the bandgap (corners tt ss ff sf fs x supply min / nominal / max: temperature sweep, start-up,
    PSRR, noise) on one netlist, measured by the evaluation set's measure.py. -> the numbers of the nominal point and the
    worst case over the grid."""
    import subprocess
    from concurrent.futures import ThreadPoolExecutor
    design, src = d["design"], d["dir"]
    folder = os.path.join(cwd, tag)
    shutil.rmtree(folder, ignore_errors=True)
    os.makedirs(os.path.join(folder, "dut"))
    shutil.copy(os.path.join(src, "tb.json"), folder)
    for f in os.listdir(os.path.join(src, "dut")):
        if f.startswith("bg_res"):
            shutil.copy(os.path.join(src, "dut", f), os.path.join(folder, "dut"))
    name = design["name"]
    _bandgap_dut(net, design, os.path.join(folder, "dut", name + ".spice"))
    pdk = os.environ.get("PDK_ROOT", "")
    decks = sorted(f for f in os.listdir(src) if f.startswith("tb_pvt_") and f.endswith(".sp"))

    def run(dk):
        r = os.path.join(folder, "out", dk[:-3])
        os.makedirs(r, exist_ok=True)
        txt = open(os.path.join(src, dk)).read().replace("@PDK_ROOT@", pdk).replace("@DUT@", os.path.join(folder, "dut"))
        open(os.path.join(r, "tb.sp"), "w").write(txt)
        init = "set ngbehavior=hsa\nset skywaterpdk\nset ng_nomodcheck\nset num_threads=1\noption noinit\n"
        if not re.search(r"^noise ", txt, re.M):
            init += "option klu\n"
        open(os.path.join(r, ".spiceinit"), "w").write(init)
        try:
            p = subprocess.run([NGSPICE, "-b", "tb.sp"], cwd=r, capture_output=True, text=True, timeout=float(os.environ.get("OLA_BANDGAP_DECK_S", "2400")),
                               env=dict(os.environ, OMP_NUM_THREADS="1"), stdin=subprocess.DEVNULL)
            open(os.path.join(r, "ngspice.log"), "w").write(p.stdout + p.stderr)
        except subprocess.TimeoutExpired:
            open(os.path.join(r, "ngspice.log"), "w").write("time limit")
    with ThreadPoolExecutor(len(decks) or 1) as ex:
        list(ex.map(run, decks))
    spec = importlib.util.spec_from_file_location("bandgap_measure", os.path.join(C.TEST_DATA, "bandgap_testbench", "measure.py"))
    M = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(M)
    b = M.Bench(folder)
    b.m["decks"] = {k: v for k, v in b.m["decks"].items() if v["kind"] == "pvt"}
    rows = b.pvt()
    json.dump(rows, open(os.path.join(folder, "pvt.json"), "w"), indent=1, default=str)
    ok = [r for r in rows if r.get("ok")]
    nom = next((r for r in ok if r["corner"] == "tt" and r["vdd"] == b.m["vdd"]), {})
    if not nom:
        raise RuntimeError("the nominal PVT point (tt, nominal supply) gave no result; see " + os.path.join(folder, "out"))
    return {"vref_27C_V": nom.get("value_27"), "tc_ppm_per_C": nom.get("tc_ppm"), "tc_worst_ppm_per_C": max((r["tc_ppm"] for r in ok), default=None),
            "power_uW": nom.get("power_uW"), "psrr_10Hz_dB": nom.get("psrr_10_db"), "startup_err_pct": nom.get("startup_err_pct"),
            "functional_pvt_points": sum(bool(r.get("functional")) for r in rows), "pvt_points": len(rows)}


def _ldo_ref(design):
    """The test conditions of an LDO of the evaluation set (ldo/<name>/reference/testbench/tb.json) when the bench is there too
    (tools/ldo_testbench/bench.py). None when the design has none."""
    f = os.path.join(C.EVAL_SET, "ldo", design["name"], "reference", "testbench", "tb.json")
    try:
        r = json.load(open(f))
        return r if r.get("conditions") and os.path.exists(os.path.join(C.TEST_DATA, "ldo_testbench", "bench.py")) else None
    except Exception:
        return None


def _ldo_tb(d, net, cwd, tag):
    """An LDO on the test conditions of its reference, with the bench of the evaluation set (tools/ldo_testbench/bench.py: no
    load, a slow ramp to full load, full load, the load step; see its README)."""
    spec = importlib.util.spec_from_file_location("ldo_bench", os.path.join(C.TEST_DATA, "ldo_testbench", "bench.py"))
    B = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(B)
    design = d["design"]
    tb = {k: v for k, v in d["tb"].items() if k != "kind"}
    r = B.run(net, design["name"], design["pins"], tb, os.path.join(cwd, tag), NGSPICE, C.PDKPATH)
    # a result that no circuit can give (VOUT at no load outside 0 .. supply: -340 V on one extracted netlist, 2026-12-02) is a
    # solver that landed on a wrong operating point (gmin stepping on a netlist with a node that floats at DC), not a regulator
    # out of regulation. It is run again with 100 G ohm from every node to ground (rshunt: 18 pA per node at 1.8 V), which gave
    # 1.603 V on that netlist, then with 10 G ohm; if neither is better, the view reports an error instead of numbers
    physical = lambda r_: isinstance(r_.get("vout_imin_V"), (int, float)) and -0.05 <= r_["vout_imin_V"] <= 1.05 * float(tb["vin"])
    if not physical(r):
        first = r.get("vout_imin_V")
        for rsh in ("1e11", "1e10"):                             # the weaker leak first (1e10 moved one output by 0.5 mV, 1e9 by 5 mV)
            tb2 = dict(tb, extra=list(tb.get("extra") or []) + [f".option rshunt={rsh}"])
            r = B.run(net, design["name"], design["pins"], tb2, os.path.join(cwd, f"{tag}_again_{rsh}"), NGSPICE, C.PDKPATH)
            if physical(r):
                r["solver_rerun_with_rshunt_" + rsh] = 1
                return r
        raise RuntimeError(f"the simulation gave no physical operating point (VOUT at no load = {first} V)")
    return r


def _cmp_ref(design):
    """The reference folder of a comparator of the dataset sky130-comparators (cmp/<name>/reference: bench.json and its decks)
    when the bench is there too (tools/cmp_testbench/bench.py). None when the design has none."""
    d = os.path.join(C.EVAL_SET, "cmp", design["name"], "reference")
    ok = os.path.exists(os.path.join(d, "bench.json")) and os.path.exists(os.path.join(C.TEST_DATA, "cmp_testbench", "bench.py"))
    return d if ok else None


def _cmp_tb(d, net, cwd, tag):
    """A comparator under the dataset's own decks (decision test at tt, ss and ff, offset search, held-input check) with the bench
    of the evaluation set (tools/cmp_testbench/bench.py: the cell in the decks is replaced by this netlist)."""
    spec = importlib.util.spec_from_file_location("cmp_bench", os.path.join(C.TEST_DATA, "cmp_testbench", "bench.py"))
    B = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(B)
    return B.run(d["dir"], net, os.path.join(cwd, tag), NGSPICE, C.PDK_ROOT)


def testbench(design):
    """(reference design record, testbench function) or (None, None) when the benchmark has no testbench for it."""
    if design.get("level") == "cmp":                      # the ten sized comparators: their own decks
        cd = _cmp_ref(design)
        return ({"design": design, "dir": cd, "tb": {"kind": "comparator_decks"}}, _cmp_tb) if cd else (None, None)
    if design.get("level") == "bandgap":                  # the three sized bandgaps: ready-made PVT decks per design
        bd = _bandgap_dir(design)
        return ({"design": design, "dir": bd, "tb": {"kind": "bandgap_pvt"}}, _bandgap_tb) if bd else (None, None)
    if design.get("level") == "ldo":                      # the LDOs: the test conditions of the sized reference design
        ref = _ldo_ref(design)
        return ({"design": design, "tb": dict(ref["conditions"], kind="ldo")}, _ldo_tb) if ref else (None, None)
    if not os.path.exists(os.path.join(C.TEST_DATA, design["level"], "flow", "sim.py")):
        return None, None                                 # e.g. the blocks of a hierarchical design: no testbench of their own
    mods = _load(design["level"])
    d = mods["designs"].BY_NAME.get(design["name"])
    if not d or d.get("tb", {}).get("kind") not in mods["sim"].TB:
        return None, None
    return d, mods["sim"].TB[d["tb"]["kind"]]


def _largest_current_conditions(design):
    """The bench conditions under which the design carries its LARGEST currents, as source lines for a deck: {"lines": [...],
    "seconds": length of the transient that ends in that state, "watch": node to report}. None for a design whose bench does
    not say (the currents are then what the analysis declared). An LDO: full load, reached by a slow load ramp like its bench."""
    if design.get("level") == "ldo":
        ref = _ldo_ref(design)
        if not ref:
            return None
        tb = ref["conditions"]
        gnd = next((x for x in design["pins"] if x.lower() in ("vss", "gnd", "vssa", "avss")), "VSS")
        ramp, imin, imax = 2e-4, float(tb.get("imin", 0.0)), float(tb["imax"])
        L = [f"VDD VDD 0 dc {tb['vin']}", f"V{gnd} {gnd} 0 0"]
        L += [f"V{k} {k} 0 dc {v}" for k, v in (tb.get("vbias") or {}).items()]
        L += [f"I{k} VDD {k} dc {v}" for k, v in (tb.get("ibias") or {}).items()]
        L += list(tb.get("extra") or [])
        L += [f"CL VOUT cesr {tb['cl']}", f"RESR cesr 0 {tb.get('esr', 1e-3)}",
              f"IL VOUT 0 pwl(0 {imin} {0.1 * ramp} {imin} {1.1 * ramp} {imax})"]
        return {"lines": L, "seconds": 1.5 * ramp, "step": ramp / 400, "watch": "VOUT", "condition": f"full load ({imax * 1e3:g} mA)"}
    return None


def operating_currents(design, cwd=None):
    """The DC current in every net and device of the SCHEMATIC under the bench conditions with the largest currents (an LDO at
    full load). The devices of the netlist are written at the top level of a deck, every device terminal gets a 0 V source in
    series, and the currents of those sources at the end of the run are read: nothing here knows a device type.
      -> {"nets": {net: mA flowing THROUGH the net}, "devices": {device: mA, its largest terminal current}, "condition": text}
         or None when the bench does not give such conditions (or ngspice is missing), {"error": ...} when the run failed.
    A net's current is what enters it (= what leaves it): the sum of the terminal currents of one sign. The result is kept in
    runs/_cache/op_currents (one file per netlist and conditions): the run takes a few seconds."""
    import hashlib, subprocess
    if not available():
        return None
    cond = _largest_current_conditions(design)
    if cond is None:
        return None
    txt = re.sub(r"\n\+\s*", " ", design.get("netlist") or "")
    m = re.search(rf"^\.subckt\s+{re.escape(design['name'])}\s+.*$", txt, re.M | re.I)
    if not m:
        return None
    body = [l.strip() for l in txt[m.end():].split(".ends")[0].splitlines() if l.strip() and not l.strip().startswith("*")]
    key = hashlib.sha1(json.dumps([body, cond["lines"], 2]).encode()).hexdigest()[:16]
    cache = os.path.join(C.RUNS_DIR, "_cache", "op_currents", f"{design['name']}_{key}.json")
    try:
        return json.load(open(cache))
    except Exception:
        pass
    lines, probes = [], []                                    # probes: (source name, device, net)
    for l in body:
        t = l.split()
        if t[0][0].lower() not in "xmrcqdl" or len(t) < 3:
            lines.append(l)
            continue
        npar = next((i for i, x in enumerate(t) if "=" in x), len(t))
        nodes = t[1:npar - 1]                                 # the last word before the parameters is the model (or the value)
        dev = t[0]
        new = []
        for i, n in enumerate(nodes):
            if n == "0":
                new.append(n)
                continue
            src, mid = f"Vprobe{len(probes)}", f"prb{len(probes)}"
            probes.append((src, dev, n))
            lines.append(f"{src} {n} {mid} 0")
            new.append(mid)
        lines.append(" ".join([dev] + new + t[npar - 1:]))
    wd = cwd or os.path.join(C.RUNS_DIR, "_cache", "op_currents", f"{design['name']}_{key}")
    shutil.rmtree(wd, ignore_errors=True)
    os.makedirs(wd)
    lib = os.path.join(C.PDKPATH, "libs.tech/ngspice/sky130.lib.spice")
    names = [s for s, _, _ in probes]
    ctl = ["set noaskquit", "save v(%s) %s" % (cond["watch"], " ".join(f"i({s})" for s in names)),
           f"tran {cond['step']} {cond['seconds']} 0 {cond['step']}", "set wr_singlescale"]
    for k in range(0, len(names), 25):                        # short command lines: 25 vectors per file
        ctl.append(f"wrdata cur{k // 25}.txt " + " ".join(f"i({s})" for s in names[k:k + 25]))
    ctl.append(f"wrdata watch.txt v({cond['watch']})")
    deck = [f"* operating currents: {design['name']}, {cond['condition']}", f'.lib "{lib}" tt'] + lines + cond["lines"] + \
           [".option gmin=1e-15 reltol=1e-4 abstol=1e-13 vntol=1e-7", ".control"] + ctl + [".endc", ".end", ""]
    open(os.path.join(wd, "tb.sp"), "w").write("\n".join(deck))
    open(os.path.join(wd, ".spiceinit"), "w").write("set ngbehavior=hsa\nset skywaterpdk\nset ng_nomodcheck\nset num_threads=1\noption noinit\noption klu\n")
    try:
        q = subprocess.run([NGSPICE, "-b", "tb.sp"], cwd=wd, capture_output=True, text=True, timeout=float(os.environ.get("OLA_OP_CURRENTS_S", "600")),
                           env=dict(os.environ, OMP_NUM_THREADS="1"), stdin=subprocess.DEVNULL)
        open(os.path.join(wd, "ngspice.log"), "w").write(q.stdout + q.stderr)
        val = []
        for k in range(0, len(names), 25):
            rows = [l.split() for l in open(os.path.join(wd, f"cur{k // 25}.txt")) if l.strip()]
            val += [float(x) for x in rows[-1][1:]]
        if len(val) != len(names) or float(rows[-1][0]) < 0.99 * cond["seconds"]:
            raise RuntimeError("the run did not reach its end")
        w = [l.split() for l in open(os.path.join(wd, "watch.txt")) if l.strip()]
    except Exception as e:
        return {"error": f"{type(e).__name__}: {str(e)[:200]}", "folder": wd}
    pos, neg, dev = {}, {}, {}
    for (src, d, n), i in zip(probes, val):                   # i > 0: from the net into the device
        (pos if i > 0 else neg)[n] = (pos if i > 0 else neg).get(n, 0.0) + abs(i)
        dev[d] = max(dev.get(d, 0.0), abs(i))
    nets = {n: max(pos.get(n, 0.0), neg.get(n, 0.0)) for n in set(pos) | set(neg)}
    out = {"condition": cond["condition"], "nets": {n: round(v * 1e3, 6) for n, v in sorted(nets.items(), key=lambda kv: -kv[1])},
           "devices": {d: round(v * 1e3, 6) for d, v in sorted(dev.items(), key=lambda kv: -kv[1])},
           cond["watch"].lower() + "_start_V": float(w[0][1]), cond["watch"].lower() + "_end_V": float(w[-1][1])}
    os.makedirs(os.path.dirname(cache), exist_ok=True)
    json.dump(out, open(cache, "w"), indent=1)
    return out


def simulate(design, views, cwd):
    if not available():
        return {"error": "ngspice not found (set OLA_NGSPICE)"}
    d, tb = testbench(design)
    if d is None:
        return {"error": "the benchmark has no testbench for this design"}
    cwd = os.path.abspath(cwd)
    os.makedirs(cwd, exist_ok=True)
    out = {}
    for v, net in views.items():
        if not net or not os.path.exists(net):
            continue
        try:
            net = _as_subckt(os.path.abspath(net), design, cwd, v)
            r = tb(d, net, cwd, v)
            out[v] = {k: val for k, val in r.items() if isinstance(val, (int, float)) or val is None}
        except Exception as e:
            out[v] = {"error": f"{type(e).__name__}: {str(e)[:200]}"}
    return out


def _as_subckt(net, design, cwd, tag):
    """Extracted netlists written without a .subckt wrapper (flat SPICE3 format) get one, with the design's pins."""
    txt = open(net).read()
    if re.search(r"^\.subckt\s", txt, re.M | re.I):
        return net
    body = [re.sub(r"\s+\*\*.*$", "", l) for l in txt.splitlines() if l.strip() and not l.lower().startswith((".end", ".option"))]
    out = os.path.join(cwd, f"{tag}_netlist.spice")
    open(out, "w").write("\n".join([body[0], f".subckt {design['name']} " + " ".join(design["pins"])] + body[1:] + [".ends", ""]))
    return out


def gradient(design, fingers, base, cwd_parent):
    """Simulated gradient sensitivity of OUR placement (device-level cells only). `fingers`: placement.json of the run."""
    if not os.path.exists(os.path.join(C.TEST_DATA, design["level"], "flow", "sim.py")):
        return None
    mods = _load(design["level"])
    if "metrics" not in mods:
        return None
    d = mods["designs"].BY_NAME.get(design["name"])
    if not d or d["tb"]["kind"] not in mods["metrics"].KEYS:
        return None
    P = {"fingers": []}
    for f in fingers:                                   # our unit names -> the names the reference netlist expander expects
        g = dict(f)
        if d["type"] == "res" and not f["dummy"]:
            g["dev"] = f.get("unit", f["dev"])
        elif d["type"] == "cap" and not f["dummy"]:
            g["dev"] = f["dev"][1:] if f["dev"][1:] in d["devices"] else f["dev"]
        P["fingers"].append(g)
    cwd_parent = os.path.abspath(cwd_parent)
    os.makedirs(os.path.join(cwd_parent, "sim"), exist_ok=True)
    try:
        return mods["metrics"].gradients(d, cwd_parent, P, base)
    except Exception as e:
        return {"error": f"{type(e).__name__}: {str(e)[:200]}"}


def targets(design, res):
    """Pass / fail of the requirement targets that are written as '<op> <number> <unit>' and keyed by a simulated metric."""
    out = []
    t = design.get("requirement", {}).get("targets", {})
    val = dict(res)
    if "sr_rise_V_per_us" in val and "sr_fall_V_per_us" in val:
        val["sr_min"] = min(val["sr_rise_V_per_us"], val["sr_fall_V_per_us"])
    for metric, target in t.items():
        if not isinstance(target, str):
            continue
        m = re.match(r"\s*(>=|<=|<|>)\s*([-\d.]+)\s*(\S*)", target)
        key = metric if metric in val else next((k for k in val if k.split("_")[0] == metric.split("_")[0]), None)   # exact name first
        if not m or key is None or val.get(key) is None:
            continue
        x, lim, unit = val[key], float(m.group(2)), m.group(3)
        scale = {"MHz": 1e6, "kHz": 1e3, "GHz": 1e9}.get(unit, 1.0) if key.endswith("_Hz") else 1.0
        if "magnitude" in metric or metric.startswith("vos"):
            x = abs(x)
        ok = {">=": x >= lim * scale, "<=": x <= lim * scale, "<": x < lim * scale, ">": x > lim * scale}[m.group(1)]
        out.append({"metric": metric, "target": target, "value": x, "pass": bool(ok)})
    return out


def run_for(run_dir, with_reference=True, with_gradient=True):
    """All simulations of one finished run -> <run>/signoff/postsim.json."""
    rec = json.load(open(os.path.join(run_dir, "run_record.json")))
    design = json.load(open(os.path.join(C.DESIGNS_DIR, rec["design"], "design.json")))
    so = os.path.join(run_dir, "signoff")
    name = design["name"]
    views = {"sch": os.path.join(C.DESIGNS_DIR, name, "schematic.spice"),
             "pex": os.path.join(so, "extracted_pex.spice"), "rc": os.path.join(so, "extracted_rc.spice")}
    if with_reference:
        ref = os.path.join(C.TEST_DATA, design["level"], design["category"], name)
        views.update(ref_pex=os.path.join(ref, "extracted_pex.spice"), ref_rc=os.path.join(ref, "extracted_rc.spice"))
    out = {"ngspice": NGSPICE, "views": simulate(design, views, os.path.join(so, "sim"))}
    if isinstance(out["views"], dict) and "error" not in out["views"]:
        out["targets"] = {v: targets(design, r) for v, r in out["views"].items() if "error" not in r}
        pj = os.path.join(so, "placement.json")
        if with_gradient and os.path.exists(pj) and "sch" in out["views"] and "error" not in out["views"]["sch"]:
            out["gradient"] = gradient(design, json.load(open(pj))["fingers"], out["views"]["sch"], so)
    json.dump(out, open(os.path.join(so, "postsim.json"), "w"), indent=1)
    return out
