"""Digital macros for the analog hierarchy: a small Verilog module -> a DRC- and LVS-clean sky130_fd_sc_hd macro.

    synth(verilog_files, top, out_dir, ...)   yosys: gate-level netlist, cell count, area, ports, clock
    shapes(cell_area_um2, n_pins, util=...)   the outlines such a macro can take, smallest first
    build(verilog_files, top, out_dir, ...)   synthesis, floorplan, pins, power, placement, CTS, routing, fill (OpenROAD),
                                              GDS / .mag export, DRC and extraction (Magic), LVS (netgen) -> macro.json

How the macro presents itself (what the top level of a hierarchical design needs, see skills/digital/flow/README.md):
  * outline (0,0)-(W,H); every pin is a vertical met3 column over the full height: signals 0.40 um wide on a 0.92 um
    or larger pitch (centre x on a met2 track), the two supplies 0.60 um wide, by default ground at the left edge and
    power at the right edge, each tied to every met1 rail of its net by a met1-met2-met3 via stack; pin_order / pin_x
    of build() move any column;
  * only li1 / met1 / met2 inside plus the met3 of the columns and of the via pads on them; nothing on met4 / met5;
  * cells: the logic, one tap cell per row every 13 um or less, fill cells. No decap, no antenna diode; a tie cell
    (conb_1) only when the netlist really has a constant left after synthesis.

The stage scripts are the files in skills/digital/flow (one source for the flow and for the skill); every run copies them
next to its logs. Nothing here imports the analog engine: only ola.config for the Magic rc file and the netgen setup.
"""
import argparse
import json
import math
import os
import re
import shutil
import struct
import subprocess
import sys
import time

try:
    from . import config as C
except ImportError:                                  # run as a script: python ola/digital.py ...
    sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
    from ola import config as C

# ---------------------------------------------------------------------------------------------------- technology
SC = os.path.join(C.PDKPATH, "libs.ref/sky130_fd_sc_hd")
LIB = os.path.join(SC, "lib/sky130_fd_sc_hd__tt_025C_1v80.lib")
TLEF = os.path.join(SC, "techlef/sky130_fd_sc_hd__nom.tlef")
LEF = os.path.join(SC, "lef/sky130_fd_sc_hd.lef")
CELL_SPICE = os.path.join(SC, "spice/sky130_fd_sc_hd.spice")
CELL_MAG = os.path.join(SC, "mag")
OPENLANE = os.path.join(C.PDKPATH, "libs.tech/openlane/sky130_fd_sc_hd")
FLOW_DIR = os.environ.get("OLA_DIGITAL_FLOW", os.path.join(C.ROOT, "skills/digital/flow"))
STAGES = ("floorplan", "place", "cts", "route", "finish")

SITE_W, ROW_H = 0.46, 2.72        # unithd site
MX, MY = 0.92, 0.68               # margin between the outline and the rows (2 sites; 2 met1 tracks)
RING_X, RING_Y = 0.92, 1.02       # isolation ring: the margin grows by this much (2 sites; 3 met1 tracks)
RING_W, RING_IN = 0.43, 0.13      # ring of p-tap + li1 at the outline, this wide; its contact strip this far inside the tap
SUPPLY_W = 0.60                   # supply column (met3), at x = 0 .. 0.60 and W - 0.60 .. W
PIN_W = 0.40                      # signal column (met3)
PIN_GRID, PIN_OFF = 0.46, 0.23    # column centres are on the met2 tracks: x = 0.23 + k x 0.46
PIN_PITCH = 0.92                  # smallest centre-to-centre distance of two columns (two tracks)
PIN_FIRST = 1.15                  # centre of the first / last column beside a supply column at the edge
PIN_CLEAR = 0.30                  # met3 of another net stays this far from a column
TAP_PITCH = 13.0                  # tap cells of one row at most this far apart
UTILS = (0.70, 0.62, 0.55, 0.48, 0.42, 0.35)      # utilizations tried in turn (cell area / row area)
CTS_MIN_SINKS = 10                # a clock with more flip-flops than this gets a clock tree
THREADS = int(os.environ.get("OLA_DIGITAL_THREADS", "4"))
FORBIDDEN_GDS = {71: "met4 / via4", 72: "met5"}    # GDS layer numbers that must not appear; via3 is (70, 44)
CLOCK_PINS = ("CLK", "CLK_N", "GATE", "GATE_N", "CLKN", "GCLK")
OUT_PINS = ("X", "Y", "Q", "Q_N", "HI", "LO", "COUT", "SUM", "Z", "GCLK")


def _env():
    env = dict(os.environ)
    extra = [C.EDA_BIN, os.path.expanduser("~/.local/bin"), "/data/apps/iverilog/bin"]
    env["PATH"] = os.pathsep.join([p for p in extra if p not in env.get("PATH", "")] + [env.get("PATH", "")])
    env.setdefault("PDK_ROOT", C.PDK_ROOT)
    env.setdefault("PDK", "sky130A")
    env.setdefault("PDKPATH", C.PDKPATH)
    return env


def _run(cmd, cwd, log, timeout=3600):
    """Run one tool, everything it prints goes to `log`; -> (return code, text). A run over `timeout` is killed (own PID only)."""
    t0 = time.time()
    with open(log, "w") as f:
        p = subprocess.Popen(cmd, cwd=cwd, stdin=subprocess.DEVNULL, stdout=f, stderr=subprocess.STDOUT, env=_env())
        try:
            rc = p.wait(timeout=timeout)
        except subprocess.TimeoutExpired:
            p.terminate()                   # openroad may be a container client: SIGTERM is passed on, SIGKILL is not
            try:
                p.wait(timeout=30)
            except subprocess.TimeoutExpired:
                p.kill()
                p.wait()
            rc = -9
    txt = open(log, errors="replace").read()
    if rc == -9:
        txt += f"\nOLA timeout after {timeout} s\n"
    return rc, txt, time.time() - t0


def _dont_use():
    """Cells the flow does not use: the ones Magic's DRC flags (drc_exclude.cells of the PDK's openlane folder), the low-power
    cells (they need supplies the macro does not have), probes and the spare-cell macro. Glob patterns."""
    cells = []
    p = os.path.join(OPENLANE, "drc_exclude.cells")
    if os.path.exists(p):
        cells = [l.strip() for l in open(p) if l.strip() and not l.startswith("#")]
    return sorted(set(cells)) + ["sky130_fd_sc_hd__lpflow_*", "sky130_fd_sc_hd__probe*", "sky130_fd_sc_hd__macro_sparecell"]


_AREAS = {}


def cell_areas():
    """{cell: area um2} of the liberty file (cell width = area / 2.72)."""
    if not _AREAS:
        cur = None
        for m in re.finditer(r'^\s*cell\s*\(\s*"?([\w$]+)"?\s*\)|^\s{0,8}area\s*:\s*([\d.eE+-]+)', open(LIB).read(), re.M):
            if m.group(1):
                cur = m.group(1)
            elif cur and cur not in _AREAS:
                _AREAS[cur] = float(m.group(2))
    return _AREAS


def spice_name(name):
    """A port name as a SPICE node: din[3] -> din_3."""
    s = re.sub(r"[^A-Za-z0-9_]+", "_", name).strip("_")
    return s or "n"


# ---------------------------------------------------------------------------------------------------- synthesis
def _ports_of(module):
    """Ports of a yosys JSON module -> [{name, dir, width, msb, lsb, bits: [bit names, LSB first]}] and {bit id: bit name}."""
    ports, ids = [], {}
    for name, p in module["ports"].items():
        w, off, upto = len(p["bits"]), int(p.get("offset", 0)), bool(p.get("upto", 0))
        if w == 1 and not off:
            bits, msb, lsb = [name], 0, 0
        else:
            idx = [off + w - 1 - i for i in range(w)] if upto else [off + i for i in range(w)]
            bits = [f"{name}[{i}]" for i in idx]
            msb, lsb = (off, off + w - 1) if upto else (off + w - 1, off)
        ports.append({"name": name, "dir": p["direction"], "width": w, "msb": msb, "lsb": lsb, "bits": bits})
        for b, n in zip(p["bits"], bits):
            if isinstance(b, int):
                ids[b] = n
    return ports, ids


def _find_clocks(module, ids, ports):
    """Input ports that clock flip-flops / latches, through buffers and gates if need be -> {port bit: number of sinks}."""
    inputs = {b for p in ports if p["dir"] == "input" for b in p["bits"]}
    driver = {}
    for cname, c in module["cells"].items():
        dirs = c.get("port_directions", {})
        for pin, bits in c["connections"].items():
            if dirs.get(pin) == "output" or (pin not in dirs and pin in OUT_PINS):
                for b in bits:
                    driver[b] = cname
    seq = {n for n, c in module["cells"].items() if any(p in c["connections"] for p in CLOCK_PINS[:5])}
    clocks, nseq = {}, 0
    for cname in seq:
        nseq += 1
        c = module["cells"][cname]
        todo = [b for p in CLOCK_PINS[:5] for b in c["connections"].get(p, [])]
        seen = set()
        while todo:
            b = todo.pop()
            if b in seen or not isinstance(b, int):
                continue
            seen.add(b)
            if ids.get(b) in inputs:
                clocks[ids[b]] = clocks.get(ids[b], 0) + 1
            elif b in driver and driver[b] not in seq:
                d = module["cells"][driver[b]]
                dirs = d.get("port_directions", {})
                for pin, bits in d["connections"].items():
                    if not (dirs.get(pin) == "output" or (pin not in dirs and pin in OUT_PINS)):
                        todo += bits
    return clocks, nseq


def synth(verilog_files, top, out_dir, params=None, tie_high=(), tie_low=(), period_ns=5.0):
    """Synthesise module `top` to sky130_fd_sc_hd with yosys.

    params    {name: value} of the top module, applied with `chparam -set`
    tie_high / tie_low   input ports tied to 1 / 0 BEFORE synthesis: a wrapper module without these ports instantiates the
              design with constants, so the logic behind them is optimised away and the macro has no such pin
    -> {"netlist", "top", "cells", "cell_area_um2", "cell_types", "max_cell_width_um", "ports": [{name, dir, width, msb, lsb,
        bits}], "has_clock", "clocks": {port: sinks}, "flops", "tie_cells", "tied": {port: 0 | 1}, "log"}
    Raises RuntimeError with the yosys message when synthesis fails."""
    if isinstance(verilog_files, str):
        verilog_files = [verilog_files]
    files = [os.path.abspath(f) for f in verilog_files]
    for f in files:
        if not os.path.exists(f):
            raise RuntimeError(f"no such Verilog file: {f}")
    out_dir = os.path.abspath(out_dir)
    os.makedirs(out_dir, exist_ok=True)
    read = "\n".join(f"read_verilog -sv {f}" for f in files)
    chparam = "\n".join(f"chparam -set {k} {_vparam(v)} {top}" for k, v in (params or {}).items())
    tied = {**{p: 1 for p in tie_high}, **{p: 0 for p in tie_low}}
    tie = ""
    if tied:
        # the ports of the elaborated design (with the parameters applied) are needed to write the wrapper
        pj = os.path.join(out_dir, f"{top}.ports.json")
        ys = os.path.join(out_dir, "elab.ys")
        open(ys, "w").write(f"{read}\n{chparam}\nhierarchy -check -top {top}\nproc\nwrite_json {pj}\n")
        rc, txt, _ = _run(["yosys", "-q", "-s", ys], out_dir, os.path.join(out_dir, "elab.log"), 600)
        if rc or not os.path.exists(pj):
            raise RuntimeError("yosys elaboration failed: " + _last_error(txt))
        cports, _ = _ports_of(json.load(open(pj))["modules"][top])
        byname = {p["name"]: p for p in cports}
        for p in tied:
            if p not in byname or byname[p]["dir"] != "input":
                raise RuntimeError(f"tie_high / tie_low: {p!r} is not an input port of {top} (ports: {sorted(byname)})")
        rng = lambda p: f"[{p['msb']}:{p['lsb']}] " if p["width"] > 1 or p["msb"] else ""
        decl = ", ".join(f"{p['dir']} {rng(p)}{p['name']}" for p in cports if p["name"] not in tied)
        conn = ", ".join(f".{p['name']}({{{p['width']}{{1'b{tied[p['name']]}}}}})" if p["name"] in tied else f".{p['name']}({p['name']})"
                         for p in cports)
        wrap = os.path.join(out_dir, f"{top}.wrapper.v")
        open(wrap, "w").write(f"// {top} with {', '.join(f'{k} = {v}' for k, v in tied.items())}: written by ola/digital.py\n"
                              f"module {top} ({decl});\n  {top}__core u_core ({conn});\nendmodule\n")
        tie = f"rename {top} {top}__core\nread_verilog -sv {wrap}\nhierarchy -check -top {top}"
    dont = _dont_use()
    areas = cell_areas()
    names = sorted(n for n in areas if any(re.fullmatch(d.replace("*", ".*"), n) for d in dont))
    dont_use = " ".join(f"-dont_use {n}" for n in names)
    latch = os.path.join(OPENLANE, "latch_map.v")
    out_v, out_j, out_s = (os.path.join(out_dir, f"{top}.{x}") for x in ("synth.v", "synth.json", "stat.json"))
    for f in (out_v, out_j, out_s):
        if os.path.exists(f):
            os.remove(f)
    tpl = open(os.path.join(FLOW_DIR, "synth.ys")).read()
    for k, v in {"READ": read, "CHPARAM": chparam, "TOP": top, "TIE": tie, "LIB": LIB, "DONT_USE": dont_use,
                 "LATCH_MAP": f"techmap -map {latch}" if os.path.exists(latch) else "",
                 "PERIOD_PS": str(int(round(period_ns * 1000))), "OUT_V": out_v, "OUT_JSON": out_j, "OUT_STAT": out_s}.items():
        tpl = tpl.replace("{{" + k + "}}", v)
    ys = os.path.join(out_dir, "synth.ys")
    open(ys, "w").write(tpl)
    log = os.path.join(out_dir, "synth.log")
    rc, txt, _ = _run(["yosys", "-q", "-s", ys], out_dir, log, 1800)
    if rc or not os.path.exists(out_v) or not os.path.exists(out_s):
        raise RuntimeError("yosys synthesis failed: " + _last_error(txt))
    module = json.load(open(out_j))["modules"][top]
    ports, ids = _ports_of(module)
    stat = json.load(open(out_s))
    st = stat.get("design") or next(iter(stat["modules"].values()))
    types = dict(st.get("num_cells_by_type", {}))
    unmapped = sorted(t for t in types if not t.startswith("sky130_"))
    if unmapped:
        raise RuntimeError(f"cells not mapped to the library: {unmapped}")
    clocks, nseq = _find_clocks(module, ids, ports)
    return {"netlist": out_v, "top": top, "cells": int(st["num_cells"]), "cell_area_um2": round(float(st.get("area", 0.0)), 3),
            "cell_types": types, "max_cell_width_um": round(max([areas.get(t, 0.0) for t in types] + [0.0]) / ROW_H, 3),
            "ports": ports, "has_clock": bool(clocks), "clocks": clocks, "flops": nseq,
            "tie_cells": int(types.get("sky130_fd_sc_hd__conb_1", 0)), "tied": tied, "log": log}


def netlist_info(netlist, top, out_dir):
    """The facts synth() returns, for a gate-level netlist of library cells that exists already (build(netlist=...)):
    the synthesis netlist of an earlier build (macro.json "netlist_synth") or its final netlist without power pins."""
    netlist = os.path.abspath(netlist)
    if not os.path.exists(netlist):
        raise RuntimeError(f"no such netlist: {netlist}")
    out_dir = os.path.abspath(out_dir)
    os.makedirs(out_dir, exist_ok=True)
    out_j, out_s = os.path.join(out_dir, f"{top}.netlist.json"), os.path.join(out_dir, f"{top}.stat.json")
    for f in (out_j, out_s):
        if os.path.exists(f):
            os.remove(f)
    ys = os.path.join(out_dir, "netlist.ys")
    open(ys, "w").write(f"read_liberty -lib {LIB}\nread_verilog {netlist}\nhierarchy -check -top {top}\n"
                        f"write_json {out_j}\ntee -o {out_s} stat -json -liberty {LIB}\n")
    log = os.path.join(out_dir, "netlist.log")
    rc, txt, _ = _run(["yosys", "-q", "-s", ys], out_dir, log, 600)
    if rc or not os.path.exists(out_j) or not os.path.exists(out_s):
        raise RuntimeError("yosys could not read the netlist: " + _last_error(txt))
    module = json.load(open(out_j))["modules"][top]
    ports, ids = _ports_of(module)
    stat = json.load(open(out_s))
    st = stat.get("design") or stat["modules"].get("\\" + top) or next(iter(stat["modules"].values()))
    types = {t: n for t, n in st.get("num_cells_by_type", {}).items()}
    unmapped = sorted(t for t in types if not t.startswith("sky130_"))
    if unmapped:
        raise RuntimeError(f"the netlist has cells that are not library cells: {unmapped}")
    areas = cell_areas()
    phys = lambda t: bool(re.search(r"__(fill|tap|decap)", t))          # removed again by the floorplan stage
    logic = {t: n for t, n in types.items() if not phys(t)}
    clocks, nseq = _find_clocks(module, ids, ports)
    return {"netlist": netlist, "top": top, "cells": sum(logic.values()),
            "cell_area_um2": round(sum(areas.get(t, 0.0) * n for t, n in logic.items()), 3), "cell_types": logic,
            "max_cell_width_um": round(max([areas.get(t, 0.0) for t in logic] + [0.0]) / ROW_H, 3),
            "ports": ports, "has_clock": bool(clocks), "clocks": clocks, "flops": nseq,
            "tie_cells": int(types.get("sky130_fd_sc_hd__conb_1", 0)), "tied": {}, "log": log}


def _vparam(v):
    if isinstance(v, bool):
        return str(int(v))
    if isinstance(v, (int, float)):
        return str(v)
    s = str(v)
    return s if re.fullmatch(r"[-+]?\d+|\d*'[sS]?[bodhBODH][0-9a-fA-F_xzXZ]+", s) else '"' + s.strip('"') + '"'


def _last_error(txt):
    lines = [l.strip() for l in txt.splitlines() if re.search(r"error|ERROR|syntax", l)]
    return (lines[-1] if lines else txt.strip()[-400:])[:600]


# ---------------------------------------------------------------------------------------------------- outline
def _margins(ring=False):
    return (round(MX + RING_X, 3), round(MY + RING_Y, 3)) if ring else (MX, MY)


def _legal(rows, sites, ring=False):
    mx, my = _margins(ring)
    return round(2 * mx + sites * SITE_W, 3), round(2 * my + rows * ROW_H, 3)


def _min_sites(n_pins, min_cell_width=0.0, ring=False):
    w_pins = 2 * PIN_FIRST + max(0, n_pins - 1) * PIN_PITCH
    return max(int(math.ceil((w_pins - 2 * _margins(ring)[0]) / SITE_W - 1e-9)), int(math.ceil(min_cell_width / SITE_W - 1e-9)) + 2, 6)


def _taps(sites, max_cell_width=0.0):
    """Tap cells per row: one at the left end of a row up to 13 um long; a longer row has one at each end and so many
    between that two are at most 26 um apart, so no diffusion is further than 13 um from a tap of its own row
    (Magic's latch-up rules LU.2 / LU.3: 15 um)."""
    L = sites * SITE_W
    return 1 if L <= TAP_PITCH + 1e-9 else 1 + int(math.ceil(L / (2 * TAP_PITCH) - 1e-9))


def _sites_for(cell_area, rows, util, smin):
    """Fewest sites per row so that the cells fill at most `util` of the rows (the tap cells take their sites first)."""
    s = max(smin, int(math.ceil(cell_area / util / (rows * ROW_H) / SITE_W)))
    while (s - _taps(s)) * SITE_W * ROW_H * rows * util < cell_area - 1e-9:
        s += 1
    return s


def _candidates(cell_area, n_pins, util, min_cell_width=0.0, ring=False):
    smin = _min_sites(n_pins, min_cell_width, ring)
    out = []
    for rows in range(1, 400):
        s = _sites_for(cell_area, rows, util, smin)
        W, H = _legal(rows, s, ring)
        out.append({"rows": rows, "sites": s, "W": W, "H": H, "aspect": W / H, "area": W * H})
        if W / H < 0.2:
            break
    return out


def shapes(cell_area_um2, n_pins, util=0.6, min_cell_width=0.0, isolation_ring=False):
    """Outlines (width, height in um) a macro of this cell area and this many SIGNAL pins can take, smallest area first.

    One outline per number of rows, aspect ratios (width : height) from 1:4 to 4:1. Width = 1.84 um + sites x 0.46 um,
    height = 1.36 um + rows x 2.72 um; the width always holds the pin columns (2.30 um + (n_pins - 1) x 0.92 um).
    Any (W, H) of the list can be given to build(size=...). With isolation_ring the outlines are those of
    build(isolation_ring=True): 1.84 um wider and 2.04 um higher."""
    allc = _candidates(cell_area_um2, n_pins, util, min_cell_width, isolation_ring)
    # where the pin columns set the width, more rows only add empty area: keep the lowest of those
    smin = min(x["sites"] for x in allc)
    keep = [x for x in allc if x["sites"] > smin] + [x for x in allc if x["sites"] == smin][:1]
    c = [x for x in keep if 0.25 - 1e-6 <= x["aspect"] <= 4.0 + 1e-6]
    if not c:      # many pins on little logic: the nearest shapes there are
        c = sorted(keep, key=lambda x: abs(math.log(x["aspect"])))[:3]
    c.sort(key=lambda x: (round(x["area"], 3), abs(math.log(x["aspect"]))))
    return [(x["W"], x["H"]) for x in c]


def _outline(cell_area, n_pins, util, aspect, min_cell_width=0.0, ring=False):
    """The candidate nearest to the requested aspect ratio; of two about equally near, the smaller one."""
    c = _candidates(cell_area, n_pins, util, min_cell_width, ring)
    amin = min(x["area"] for x in c)
    return min(c, key=lambda x: abs(math.log(x["aspect"] / aspect)) + 0.25 * math.log(x["area"] / amin))


def _snap_size(size, ring=False):
    """An exact (W, H) request -> rows, sites of the largest legal outline inside it."""
    W, H = float(size[0]), float(size[1])
    mx, my = _margins(ring)
    sites = int(math.floor((W - 2 * mx) / SITE_W + 1e-6))
    rows = int(math.floor((H - 2 * my) / ROW_H + 1e-6))
    return rows, sites


class TooNarrow(ValueError):
    """The columns do not fit into the width; .need_um is the width they need."""
    def __init__(self, msg, need_um):
        super().__init__(msg)
        self.need_um = need_um


def _isotonic(u, w):
    """Weighted least-squares fit of a non-decreasing sequence to u (pool adjacent violators)."""
    blocks = []                                        # [mean, weight, count]
    for ui, wi in zip(u, w):
        blocks.append([ui, wi, 1])
        while len(blocks) > 1 and blocks[-2][0] > blocks[-1][0] + 1e-12:
            m2, w2, n2 = blocks.pop()
            m1, w1, n1 = blocks.pop()
            blocks.append([(m1 * w1 + m2 * w2) / (w1 + w2), w1 + w2, n1 + n2])
    return [m for m, _, n in blocks for _ in range(n)]


def place_columns(signals, W, power=("VPWR", "VGND"), order=None, pin_x=None):
    """Where the met3 columns of the macro stand.

    signals   signal pins (bit names of the netlist, port order)
    order     pin names left to right (netlist names `din[3]`, SPICE names `din_3`, the two supply names); pins not named
              follow in port order. A supply that is named nowhere stands at its edge: ground left, power right.
    pin_x     {pin name: wanted centre x from the left edge}. These pins are fixed points: sorted by wanted x (this wins over
              `order`), each as near to its x as the rules allow; the other pins are spread over the room between them.
    Rules: centre x on a met2 track, x = 0.23 + k x 0.46 um (the router's via2 then lands in the middle of the column,
    see floorplan.tcl), 0.92 um or more between two columns, the first / last one 0.23 um from the outline, or 1.15 um
    when a supply column stands at that edge. A supply at its edge is at x = 0.30 / W - 0.30.
    -> (columns sorted by x: [{net, name, kind: signal | power | ground, x, width, wanted_x?}], names of shifted pins,
        notes). Raises TooNarrow when the columns do not fit, ValueError for a name that is not a pin."""
    vdd, vss = power
    G = PIN_GRID
    key = {vdd: vdd, vss: vss}
    for n in signals:
        key[n] = key[spice_name(n)] = n
    kind = {**{n: "signal" for n in signals}, vdd: "power", vss: "ground"}
    notes = []

    def canon(names, what):
        out = []
        for o in names:
            if o not in key:
                raise ValueError(f"{what}: {o!r} is not a pin of the macro (pins: {[spice_name(x) for x in signals] + [vdd, vss]})")
            if key[o] not in out:
                out.append(key[o])
        return out

    want = {}
    for k, v in (pin_x or {}).items():
        want[canon([k], "pin_x")[0]] = float(v)
    named = canon(order or [], "pin_order")
    edge_left = vss if vss not in want and vss not in named else None
    edge_right = vdd if vdd not in want and vdd not in named else None
    lo = PIN_FIRST if edge_left else PIN_OFF
    hi = round(W - (PIN_FIRST if edge_right else PIN_OFF), 3)
    free = [n for n in named if n not in want] + [n for n in signals if n not in named and n not in want]
    anchors = sorted(want, key=lambda n: (want[n], named.index(n) if n in named else 1e9))
    k = len(anchors)
    at = [min(max(want[a], lo), hi) for a in anchors]          # anchor targets inside the allowed range

    # which gap between the fixed points each free pin goes to: by the room of the gaps, in the order of `free`, and on the
    # side of a fixed point that `order` puts it on
    edges = [lo] + at + [hi]
    room = []
    for j in range(k + 1):
        wdt = edges[j + 1] - edges[j]
        room.append(max(0, int(math.floor(wdt / PIN_PITCH + 1e-6)) + (1 if k == 0 else 0 if j in (0, k) else -1)))
    gap_of, prev, used = [], 0, [0] * (k + 1)
    tot = sum(room)
    for i, f in enumerate(free):
        if tot:
            acc, j = 0.0, 0
            for j in range(k + 1):
                acc += len(free) * room[j] / tot
                if acc > i + 0.5 - 1e-9:
                    break
        else:
            j = max(range(k + 1), key=lambda g: edges[g + 1] - edges[g])
        jmin, jmax = prev, k
        if f in named:
            before = [anchors.index(a) + 1 for a in named[:named.index(f)] if a in want]
            after = [anchors.index(a) for a in named[named.index(f) + 1:] if a in want]
            jmin = max([jmin] + before)
            if after and min(after) >= jmin:
                jmax = min(after)
        j = min(max(j, jmin), jmax)
        if used[j] >= room[j]:                          # full: the nearest gap this pin may go to that has room left
            left = [g for g in range(jmin, jmax + 1) if used[g] < room[g]]
            if left:
                j = min(left, key=lambda g: abs(g - j))
        used[j] += 1
        gap_of.append(j)
        prev = j
    seq, tgt = [], []
    for j in range(k + 1):
        mine = [f for f, g in zip(free, gap_of) if g == j]
        n = len(mine)
        for i, f in enumerate(mine):
            if k == 0:
                t = (lo + hi) / 2 if n == 1 else lo + (hi - lo) * i / (n - 1)
            elif j == 0:
                t = lo + (edges[1] - lo) * i / n
            elif j == k:
                t = edges[k] + (hi - edges[k]) * (i + 1) / n
            else:
                t = edges[j] + (edges[j + 1] - edges[j]) * (i + 1) / (n + 1)
            seq.append(f)
            tgt.append(t)
        if j < k:
            seq.append(anchors[j])
            tgt.append(at[j])
    if named and [n for n in seq if n in named] != named:
        notes.append("pin_order could not be kept for the pins that pin_x places: " + ", ".join(spice_name(n) for n in named))

    sep = [PIN_PITCH for _ in seq[1:]]
    c = [0.0]
    for d in sep:
        c.append(c[-1] + d)
    need = c[-1] + lo + (W - hi)
    if seq and c[-1] > hi - lo + 1e-6:
        raise TooNarrow(f"{len(seq)} pin columns need a width of {need:.2f} um (0.92 um from one to the next, 1.15 um from an "
                        f"edge with a supply column, 0.23 um from a free edge), the outline is {W:.2f} um wide", need)
    y = _isotonic([t - ci for t, ci in zip(tgt, c)], [1000.0 if n in want else 1.0 for n in seq])
    cols = []
    for n, yi, ci in zip(seq, y, c):
        yi = min(max(yi, lo), hi - c[-1])
        x = round(round((yi - PIN_OFF) / G) * G + PIN_OFF + ci, 3)
        col = {"net": n, "name": spice_name(n) if kind[n] == "signal" else n, "kind": kind[n], "x": x,
               "width": PIN_W if kind[n] == "signal" else SUPPLY_W}
        if n in want:
            col["wanted_x"] = want[n]
        cols.append(col)
    if edge_left:
        cols.append({"net": vss, "name": vss, "kind": "ground", "x": round(SUPPLY_W / 2, 3), "width": SUPPLY_W})
    if edge_right:
        cols.append({"net": vdd, "name": vdd, "kind": "power", "x": round(W - SUPPLY_W / 2, 3), "width": SUPPLY_W})
    cols.sort(key=lambda col: col["x"])
    shifted = [col["name"] for col in cols if "wanted_x" in col and abs(col["x"] - col["wanted_x"]) > G / 2 + 0.006]
    return cols, shifted, notes


# ---------------------------------------------------------------------------------------------------- layout files
def read_mag(path):
    """{layer: [(x0, y0, x1, y1) um]} of the paint of one .mag file (its own paint, not its subcells)."""
    rects, layer, scale = {}, None, 0.005
    for line in open(path):
        if line.startswith("magscale"):
            a, b = map(int, line.split()[1:3])
            scale = 0.01 * a / b
        elif line.startswith("<<"):
            layer = line.split()[1]
        elif line.startswith("rect") and layer:
            rects.setdefault(layer, []).append(tuple(round(int(v) * scale, 4) for v in line.split()[1:5]))
    return rects


def mag_cells(path):
    return sorted({l.split()[1] for l in open(path) if l.startswith("use ")})


def gds_layers(path):
    """{(layer, datatype)} of every shape and text of a GDS file."""
    data = open(path, "rb").read()
    out, i, layer = set(), 0, None
    while i + 4 <= len(data):
        n, rt = struct.unpack(">HB", data[i:i + 3])
        if n < 4:
            break
        if rt == 0x0D:
            layer = struct.unpack(">h", data[i + 4:i + 6])[0]
        elif rt in (0x0E, 0x16) and layer is not None:
            out.add((layer, struct.unpack(">h", data[i + 4:i + 6])[0]))
        i += n
    return out


def check_pins(mag_path, pins, W, H):
    """The pin rules on the finished layout: every column is met3 over the full height, columns are 0.8 um or more apart, and
    every other met3 shape either touches a column (then it is that net: LVS proves it) or keeps 0.3 um away.
    -> (problems, met3 obstructions = met3 that is not a column, as rectangles in um)"""
    rects = read_mag(mag_path)
    m3 = rects.get("metal3", []) + rects.get("via2", []) + rects.get("m3contact", [])
    bad = []
    if any(k in rects for k in ("metal4", "via3", "metal5", "via4", "m4contact")):
        bad.append("met4 / met5 paint in the macro")
    cols = sorted(((round(p["x"] - p["width"] / 2, 4), round(p["x"] + p["width"] / 2, 4), p["name"]) for p in pins))
    for a, b in zip(cols, cols[1:]):
        if (b[0] + b[1]) / 2 - (a[0] + a[1]) / 2 < 0.8 - 1e-6 or b[0] - a[1] < PIN_CLEAR - 1e-6:
            bad.append(f"columns {a[2]} and {b[2]} are too close")
    for x0, x1, name in cols:
        if abs(round((x0 + x1) / 2 / 0.005) * 0.005 - (x0 + x1) / 2) > 1e-6:
            bad.append(f"column {name} is off the 0.005 um grid")
        area = sum(max(0.0, min(r[2], x1) - max(r[0], x0)) * max(0.0, min(r[3], H) - max(r[1], 0.0)) for r in m3)
        if abs(area - (x1 - x0) * H) > 1e-4:
            bad.append(f"column {name} is not a full-height met3 stripe ({area:.3f} of {(x1 - x0) * H:.3f} um2 covered)")
    obs = []
    for r in m3:
        segs = [(r[0], r[2])]
        for x0, x1, _ in cols:
            segs = [s for a, b in segs for s in ((a, min(b, x0)), (max(a, x1), b)) if s[1] - s[0] > 1e-6]
        obs += [[round(a, 3), round(r[1], 3), round(b, 3), round(r[3], 3)] for a, b in segs]
    merged = []                                         # tiles of one shape stacked on each other -> one rectangle
    for o in sorted(obs, key=lambda o: (o[0], o[2], o[1])):
        if merged and merged[-1][0] == o[0] and merged[-1][2] == o[2] and abs(merged[-1][3] - o[1]) < 1e-6:
            merged[-1][3] = o[3]
        else:
            merged.append(list(o))
    obs = merged
    # connected met3 shapes (Magic stores a shape as several tiles): one that touches a column is that column's net
    order = sorted(range(len(m3)), key=lambda i: m3[i][0])
    parent = list(range(len(m3)))

    def find(i):
        while parent[i] != i:
            parent[i] = parent[parent[i]]
            i = parent[i]
        return i

    for ai, i in enumerate(order):
        a = m3[i]
        for j in order[ai + 1:]:
            b = m3[j]
            if b[0] > a[2] + 1e-9:
                break
            ox, oy = min(a[2], b[2]) - max(a[0], b[0]), min(a[3], b[3]) - max(a[1], b[1])
            if ox > -1e-9 and oy > -1e-9 and (ox > 1e-9 or oy > 1e-9):
                parent[find(i)] = find(j)
    touch = {}
    for i, r in enumerate(m3):
        for x0, x1, name in cols:
            if r[0] <= x1 + 1e-9 and r[2] >= x0 - 1e-9:
                touch.setdefault(find(i), set()).add(name)
    for g, names in touch.items():
        if len(names) > 1:
            bad.append(f"met3 joins the columns {sorted(names)}")
    seen = set()
    for i, r in enumerate(m3):
        mine = touch.get(find(i), set())
        for x0, x1, name in cols:
            g = max(r[0] - x1, x0 - r[2])
            if name not in mine and g < PIN_CLEAR - 1e-6 and (find(i), name) not in seen:
                seen.add((find(i), name))
                bad.append(f"met3 at {[round(v, 3) for v in r]} is {max(g, 0.0):.3f} um from column {name}")
    allr = [r for k, v in rects.items() if k not in ("checkpaint", "labels", "error_p", "error_s", "error_ps") for r in v]
    if allr:
        bb = [min(r[0] for r in allr), min(r[1] for r in allr), max(r[2] for r in allr), max(r[3] for r in allr)]
        if any(abs(a - b) > 1e-6 for a, b in zip(bb, (0.0, 0.0, W, H))):
            bad.append(f"paint of the top cell spans {bb}, the outline is [0, 0, {W}, {H}]")
    return bad, sorted(obs)


# ---------------------------------------------------------------------------------------------------- netlists
def _cell_subckts():
    """{cell: (ports, [device lines as token lists])} of the library's transistor-level netlists."""
    subs, cur = {}, None
    for raw in open(CELL_SPICE):
        line = raw.strip()
        if not line or line.startswith("*"):
            continue
        if line.startswith("+") and cur is not None and subs[cur][1]:
            subs[cur][1][-1] += line[1:].split()
            continue
        low = line.lower()
        if low.startswith(".subckt"):
            t = line.split()
            cur = t[1]
            subs[cur] = ([x for x in t[2:] if "=" not in x], [])
        elif low.startswith(".ends"):
            cur = None
        elif cur is not None and not line.startswith("."):
            subs[cur][1].append(line.split())
    return subs


def flat_spice(instances_txt, top, pin_names, power, out_path):
    """Flat transistor-level netlist of the macro: every cell instance replaced by the devices of the library's spice,
    exactly as written there (model names, w / l), internal nodes named <instance>__<node>.

    pin_names   [(net in the gate netlist, SPICE pin name)] in the order of the .subckt line
    -> (number of devices, {model: count})"""
    subs = _cell_subckts()
    vdd, vss = power
    used, name_of = {n.lower() for _, n in pin_names}, {net: n for net, n in pin_names}

    def node(net):
        if net not in name_of:
            base = spice_name(net)
            if base[0].isdigit():
                base = "n" + base
            s, k = base, 1
            while s.lower() in used:
                s, k = f"{base}_{k}", k + 1
            used.add(s.lower())
            name_of[net] = s
        return name_of[net]

    lines, models = [], {}

    def expand(prefix, cell, conn, depth=0):
        ports, devs = subs[cell]
        for d in devs:
            pos = [t for t in d if "=" not in t]
            par = [t for t in d if "=" in t]
            model, nodes = pos[-1], pos[1:-1]
            mapped = []
            for n in nodes:
                if n in conn:
                    mapped.append(conn[n])
                elif n in ports:                                    # a cell pin the netlist leaves open
                    dflt = {"VPWR": vdd, "VPB": vdd, "KAPWR": vdd, "VGND": vss, "VNB": vss}.get(n)
                    mapped.append(node(dflt) if dflt else node(f"{prefix}__{n}_nc"))
                else:
                    mapped.append(node(f"{prefix}__{n}"))
            if model in subs and depth < 4:                          # a cell built from other cells
                expand(f"{prefix}__{pos[0]}", model, dict(zip(subs[model][0], mapped)), depth + 1)
                continue
            models[model] = models.get(model, 0) + 1
            nm = re.sub(r"[^A-Za-z0-9_]+", "_", f"{prefix}__{pos[0]}")
            lines.append(f"X{nm} {' '.join(mapped)} {model} {' '.join(par)}")

    for raw in open(instances_txt):
        t = raw.split()
        if len(t) < 3 or t[0] != "I":
            continue
        inst, cell = t[1], t[2]
        if cell not in subs:
            raise RuntimeError(f"cell {cell} has no transistor-level netlist in {CELL_SPICE}")
        conn = {}
        for pc in t[3:]:
            pin, net = pc.split("=", 1)
            conn[pin] = node(net)
        expand(inst, cell, conn)
    with open(out_path, "w") as f:
        f.write(f"* {top}: flat transistor-level netlist (cells of sky130_fd_sc_hd expanded by ola/digital.py)\n"
                f"* devices exactly as in {os.path.basename(CELL_SPICE)}; bulk of the n devices = {vss}, of the p devices = {vdd}\n")
        f.write(_wrap(f".subckt {top} " + " ".join(n for _, n in pin_names)) + "\n")
        f.write("\n".join(lines) + "\n.ends\n")
    return len(lines), models


def _wrap(line, width=110):
    out, cur = [], ""
    for t in line.split():
        if cur and len(cur) + len(t) + 1 > width:
            out.append(cur)
            cur = "+ " + t
        else:
            cur = f"{cur} {t}" if cur else t
    return "\n".join(out + [cur])


# ---------------------------------------------------------------------------------------------------- one attempt
def _tcl_list(items):
    return "{" + " ".join("{" + str(i) + "}" for i in items) + "}"


def _write_config(run_dir, top, netlist, sdc, plan, cols, power, density, do_cts, sinks, keep_netlist=False, ntap=1, drt_iters=12):
    pins = [(c["net"], c["x"]) for c in cols if c["kind"] == "signal"]
    vdd_x = next(c["x"] for c in cols if c["kind"] == "power")
    vss_x = next(c["x"] for c in cols if c["kind"] == "ground")
    cfg = f"""# written by ola/digital.py: one run of the flow in skills/digital/flow
set top {top}
set run_dir {run_dir}
set flow_dir {run_dir}/flow
set netlist {netlist}
set sdc {sdc}
set lib {LIB}
set tlef {TLEF}
set lef {LEF}
# outline (um): (0,0)-(W,H), rows start at (mx, my)
set W {plan['W']}
set H {plan['H']}
set mx {plan.get('mx', MX)}
set my {plan.get('my', MY)}
set nrows {plan['rows']}
set nsites {plan['sites']}
set ntap {ntap}
# supplies: net names, width and centre x of the met3 columns
set vdd {power[0]}
set vss {power[1]}
set sw {SUPPLY_W}
set vss_x {vss_x}
set vdd_x {vdd_x}
# signal pins: name, centre x, width of the met3 column
set pins {{
{chr(10).join(f"    {{{{{n}}} {x} {PIN_W}}}" for n, x in pins)}
}}
set density {density:.3f}
set do_cts {int(do_cts)}
# 1: the cells of the netlist are final (no resizing, no buffers, no clock tree): only placement and routing may differ
set keep_netlist {int(keep_netlist)}
set clock_sinks {sinks}
set drt_iters {drt_iters}
set dont_use {_tcl_list(_dont_use())}
"""
    open(os.path.join(run_dir, "config.tcl"), "w").write(cfg)
    run = "source config.tcl\n" + "".join(
        f'puts "OLA stage_begin {s}"\nsource $flow_dir/{s}.tcl\nputs "OLA stage_done {s}"\n' for s in STAGES)
    open(os.path.join(run_dir, "run.tcl"), "w").write(run)


def _write_sdc(path, clocks, ports, period):
    ins = [b for p in ports if p["dir"] == "input" for b in p["bits"]]
    outs = [b for p in ports if p["dir"] == "output" for b in p["bits"]]
    g = lambda names: "[get_ports " + _tcl_list(names) + "]"
    lines = [f"# constraints of the macro, written by ola/digital.py (period {period} ns)"]
    for c in clocks:
        lines.append(f"create_clock -name {spice_name(c)} -period {period} {g([c])}")
    data = [i for i in ins if i not in clocks]
    if clocks:
        ck = spice_name(clocks[0])
        if data:
            lines.append(f"set_input_delay {0.2 * period:.3f} -clock {ck} {g(data)}")
        if outs:
            lines.append(f"set_output_delay {0.2 * period:.3f} -clock {ck} {g(outs)}")
    if ins:
        lines.append(f"set_driving_cell -lib_cell sky130_fd_sc_hd__inv_2 -pin Y {g(ins)}")
    if outs:
        lines.append(f"set_load 0.05 {g(outs)}")          # 50 fF: the column plus a top-level wire
    open(path, "w").write("\n".join(lines) + "\n")


def _ring_tcl(plan):
    """Variables of the isolation ring for magic_export.tcl: ring 1 = draw it; ring_ties = y of the ground rails."""
    if not plan.get("ring"):
        return "set ring 0"
    ys = [round(plan["my"] + i * ROW_H, 3) for i in range(0, plan["rows"] + 1, 2)]      # rail 0, 2, 4, ... is ground
    return (f"set ring 1\nset ring_w {RING_W}\nset ring_in {RING_IN}\nset W {plan['W']}\nset H {plan['H']}\n"
            f"set ring_ties {{{' '.join(str(y) for y in ys)}}}")


def _magic(script_name, run_dir, cwd, top, extra=""):
    tcl = (f"set top {top}\nset tlef {TLEF}\nset magic_def {run_dir}/{top}.magic.def\nset gds_out {run_dir}/{top}.gds\n"
           f"set lvs_out {run_dir}/{top}.extracted.spice\n{extra}\nsource {run_dir}/flow/{script_name}.tcl\nquit -noprompt\n")
    path = os.path.join(run_dir, script_name + ".run.tcl")
    open(path, "w").write(tcl)
    rc, txt, dt = _run(["magic", "-dnull", "-noconsole", "-rcfile", C.MAGICRC, path], cwd, os.path.join(run_dir, script_name + ".log"), 1800)
    return txt


def _drc_groups(txt, tag):
    groups = {}
    for line in txt.splitlines():
        if line.startswith(tag + "|"):
            _, why, box = line.split("|", 2)
            try:
                groups.setdefault(why.strip(), []).append([round(int(v) * 0.005, 3) for v in box.split()])
            except ValueError:
                pass
    return [{"rule_text": w, "count": len(b), "locations_um": b[:4]} for w, b in sorted(groups.items(), key=lambda kv: -len(kv[1]))]


def _attempt(run_dir, top, syn, plan, cols, power, clocks, period, keep_netlist=False):
    """One pass floorplan -> LVS in run_dir. -> result dict with "ok", "why", "stage" and what was measured."""
    os.makedirs(run_dir, exist_ok=True)
    flow = os.path.join(run_dir, "flow")
    if os.path.isdir(flow):
        shutil.rmtree(flow)
    shutil.copytree(FLOW_DIR, flow, ignore=shutil.ignore_patterns("*.md"))
    W, H = plan["W"], plan["H"]
    res = {"ok": False, "why": "", "stage": "floorplan", "size_um": [W, H], "rows": plan["rows"], "sites": plan["sites"], "run_dir": run_dir}
    row_area = plan["rows"] * plan["sites"] * SITE_W * ROW_H
    ntap = _taps(plan["sites"], syn["max_cell_width_um"])
    tap_area = plan["rows"] * ntap * SITE_W * ROW_H
    density = min(0.95, max(0.30, syn["cell_area_um2"] / max(1e-9, row_area - tap_area) + 0.10))
    sinks = max(clocks.values()) if clocks else 0
    sdc = os.path.join(run_dir, f"{top}.sdc")
    _write_sdc(sdc, list(clocks), syn["ports"], period)
    do_cts = sinks > CTS_MIN_SINKS and not keep_netlist
    _write_config(run_dir, top, syn["netlist"], sdc, plan, cols, power, density, do_cts, sinks, keep_netlist, ntap)

    # ---- OpenROAD
    rc, txt, dt = _run(["openroad", "-no_splash", "-threads", str(THREADS), "-exit", "run.tcl"], run_dir,
                       os.path.join(run_dir, "openroad.log"), 3600)
    res["openroad_s"] = round(dt, 1)
    done = re.findall(r"OLA stage_done (\w+)", txt)
    if len(done) < len(STAGES):
        res["stage"] = STAGES[len(done)]
        res["why"] = f"OpenROAD stage {res['stage']} failed: " + _last_error(txt)
        return res
    res["stage"] = "route"
    m = re.findall(r"OLA route_violations (-?\d+)", txt)
    drvs = int(m[-1]) if m else -1
    if drvs < 0:
        v = re.findall(r"Number of violations = (\d+)", txt)
        drvs = int(v[-1]) if v else -1
    res["route_violations"] = drvs
    m = re.search(r"OLA cells (\d+) area ([\d.eE+-]+)", txt)
    res["cells"], res["cell_area_um2"] = int(m.group(1)), round(float(m.group(2)), 3)
    res["utilization"] = round(res["cell_area_um2"] / row_area, 3)
    m = re.search(r"OLA antenna_violations (-?\d+)", txt)
    res["antenna_violations"] = int(m.group(1)) if m else -1
    ws = re.findall(r"worst slack max ([-\d.eE+]+)", txt)
    wh = re.findall(r"worst slack min ([-\d.eE+]+)", txt)
    res["timing"] = {"period_ns": period if clocks else None, "wns_ns": float(ws[-1]) if ws else None,
                     "hold_wns_ns": float(wh[-1]) if wh else None, "clock_tree": bool(do_cts)}
    if drvs != 0:
        res["why"] = f"detailed routing left {drvs} violation(s)"
        return res

    # ---- Magic: DEF -> .mag, GDS. Bus pins get their SPICE names (din[3] -> din_3) on the way in.
    res["stage"] = "export"
    name = {c["net"]: c["name"] for c in cols if c["kind"] == "signal"}
    out, in_pins = [], False
    for line in open(os.path.join(run_dir, f"{top}.def")):
        if line.startswith("PINS "):
            in_pins = True
        elif line.startswith("END PINS"):
            in_pins = False
        elif in_pins:
            m = re.match(r"(\s*- )(\S+)( \+ NET .*)", line, re.S)
            if m and m.group(2).replace("\\", "") in name:
                line = m.group(1) + name[m.group(2).replace("\\", "")] + m.group(3)
        out.append(line)
    open(os.path.join(run_dir, f"{top}.magic.def"), "w").writelines(out)
    mag_dir = os.path.join(run_dir, "mag")
    if os.path.isdir(mag_dir):
        shutil.rmtree(mag_dir)
    os.makedirs(mag_dir)
    txt = _magic("magic_export", run_dir, mag_dir, top, _ring_tcl(plan))
    top_mag = os.path.join(mag_dir, top + ".mag")
    gds = os.path.join(run_dir, top + ".gds")
    if "OLA exported" not in txt or not os.path.exists(top_mag) or not os.path.exists(gds):
        res["why"] = "Magic export failed: " + txt.strip()[-400:]
        return res
    for c in mag_cells(top_mag):                       # the macro's folder holds every cell it uses
        src = os.path.join(CELL_MAG, c + ".mag")
        if os.path.exists(src):
            shutil.copy(src, mag_dir)
        else:
            res["why"] = f"cell {c} has no .mag view in {CELL_MAG}"
            return res
    # Magic wrote where it found each cell ("use <cell> <instance> $PDKPATH/..."): without the path the cells are taken from
    # the folder of <top>.mag (or, failing that, from the search path of the rc file), wherever the folder is copied to
    body = re.sub(r"(?m)^(use \S+\s+\S+)[ \t]+\S+$", r"\1", open(top_mag).read())
    open(top_mag, "w").write(body)
    res.update(gds=gds, mag_dir=mag_dir, **{"def": os.path.join(run_dir, f"{top}.def")})

    # ---- pins and layers
    res["stage"] = "pins"
    dirs = {b: p["dir"] for p in syn["ports"] for b in p["bits"]}
    res["pins"] = [{"name": c["name"], "net": c["net"], "dir": dirs.get(c["net"], "inout") if c["kind"] == "signal" else c["kind"],
                    "layer": "met3", "x": c["x"], "y0": 0.0, "y1": H, "width": c["width"],
                    **({"wanted_x": c["wanted_x"]} if "wanted_x" in c else {})} for c in cols]
    bad, obs = check_pins(top_mag, res["pins"], W, H)
    res["isolation_ring"] = bool(plan.get("ring"))
    res["obstructions"] = {"li1": [[0.0, 0.0, W, H]], "met1": [[0.0, 0.0, W, H]], "met2": [[0.0, 0.0, W, H]], "met3": obs}
    layers = gds_layers(gds)
    hit = sorted({FORBIDDEN_GDS[l] for l, d in layers if l in FORBIDDEN_GDS} | ({"via3"} if (70, 44) in layers else set()))
    if hit:
        bad.append("GDS has shapes on " + ", ".join(hit))
    res["pin_check"] = bad

    # ---- DRC (Magic, drc(full); hierarchical cell and flattened)
    res["stage"] = "drc"
    txt = _magic("magic_drc", run_dir, mag_dir, top)
    m, mf = re.search(r"OLA drc_count (\d+)", txt), re.search(r"OLA drc_flat_count (\d+)", txt)
    if not m or not mf:
        res["why"] = "Magic DRC failed: " + txt.strip()[-400:]
        return res
    res["drc_magic"], res["drc_magic_flat"] = int(m.group(1)), int(mf.group(1))
    res["drc_violations"] = _drc_groups(txt, "DRCBOX") or _drc_groups(txt, "DRCFLATBOX")

    kl = _drc_klayout(gds, top, run_dir)
    res["drc_klayout"], res["drc_klayout_rules"] = (kl["count"], kl["rules"]) if kl else (None, {})

    # ---- LVS: layout flattened and extracted to transistors against the cells' own transistor netlists
    res["stage"] = "lvs"
    sch = os.path.join(run_dir, f"{top}.spice")
    pin_names = [(p["net"], p["name"]) for p in res["pins"]]
    res["devices"], res["device_models"] = flat_spice(os.path.join(run_dir, "instances.txt"), top, pin_names, power, sch)
    res["netlist_spice"] = sch
    res["netlist_verilog"] = os.path.join(run_dir, f"{top}.pg.v")
    res["netlist_final"] = os.path.join(run_dir, f"{top}.v")
    txt = _magic("magic_extract", run_dir, mag_dir, top)
    ext = os.path.join(run_dir, f"{top}.extracted.spice")
    if "OLA extracted" not in txt or not os.path.exists(ext):
        res["why"] = "Magic extraction failed: " + txt.strip()[-400:]
        return res
    body = re.sub(rf"(?m)^(\.subckt\s+){re.escape(top)}_flat\b", rf"\g<1>{top}", open(ext).read())
    open(ext, "w").write(body)
    res["lvs"] = _lvs(ext, sch, top, run_dir)

    why = []
    if bad:
        why.append("pin rules: " + "; ".join(bad[:3]))
    if res["drc_magic"] or res["drc_magic_flat"]:
        why.append(f"Magic DRC: {res['drc_magic']} error(s) hierarchical, {res['drc_magic_flat']} flattened"
                   + (f" ({res['drc_violations'][0]['rule_text']})" if res["drc_violations"] else ""))
    if not res["lvs"]["match"]:
        why.append("LVS: " + res["lvs"]["result"])
    res["stage"] = "drc" if (res["drc_magic"] or res["drc_magic_flat"]) else "pins" if bad else "lvs" if why else "done"
    res["ok"], res["why"] = not why, "; ".join(why)
    return res


def _drc_klayout(gds, top, run_dir):
    """The project's second DRC (KLayout, sky130A_mr.drc, switches as in ola/engine.py drc_klayout): for information, the
    count of macro.json; `ok` is decided by Magic. -> {"count", "rules": {rule: count}}, or None without a report."""
    rep = os.path.join(run_dir, "drc_klayout.lyrdb")
    if os.path.exists(rep):
        os.remove(rep)
    try:
        _run(["klayout", "-b", "-r", C.KL_DRC_DECK, "-rd", f"input={gds}", "-rd", f"top_cell={top}", "-rd", f"report={rep}",
              "-rd", "feol=true", "-rd", "beol=true", "-rd", "offgrid=true", "-rd", "floating_met=false", "-rd", "seal=false",
              "-rd", f"thr={THREADS}"], run_dir, os.path.join(run_dir, "drc_klayout.log"), 1800)
        cats = re.findall(r"<item>.*?<category>'?([^<']+)'?</category>", open(rep).read(), re.S)
        return {"count": len(cats), "rules": {c: cats.count(c) for c in sorted(set(cats))}}
    except Exception:
        return None


def _lvs(layout, schematic, top, run_dir):
    """netgen, called as ola/engine.py does (same setup file) -> {"match", "result", "report", ...}"""
    rpt = os.path.join(run_dir, f"{top}.lvs.txt")
    if os.path.exists(rpt):
        os.remove(rpt)
    rc, out, dt = _run(["netgen", "-batch", "lvs", f"{layout} {top}", f"{schematic} {top}", C.NETGEN_SETUP, rpt], run_dir,
                       os.path.join(run_dir, "netgen.log"), 1800)
    txt = (open(rpt, errors="replace").read() if os.path.exists(rpt) else "") + out
    found = re.findall(r"(Circuits match uniquely\.|Netlists do not match\.|Netlists match[^\n]*|Top level cell failed pin matching\.)", txt)
    result = found[-1] if found else "LVS ERROR (no result from netgen)"
    if any("failed pin matching" in x for x in found):
        result = "Top level cell failed pin matching."
    elif any("do not match" in x for x in found):
        result = "Netlists do not match."
    elif re.search(r"Property errors were found|property errors", txt):
        result = "Circuits match, with property errors."
    res = {"match": result == "Circuits match uniquely.", "result": result, "report": rpt, "runtime_s": round(dt, 1)}
    m = re.findall(r"Number of devices:\s*(\d+)[^|\n]*\|\s*Number of devices:\s*(\d+)", txt)
    n = re.findall(r"Number of nets:\s*(\d+)[^|\n]*\|\s*Number of nets:\s*(\d+)", txt)
    if m:
        res["devices_layout_vs_schematic"] = [int(m[-1][0]), int(m[-1][1])]
    if n:
        res["nets_layout_vs_schematic"] = [int(n[-1][0]), int(n[-1][1])]
    if not res["match"]:
        res["netgen_messages"] = [l.rstrip() for l in txt.splitlines()
                                  if re.search(r"Mismatch|no matching|not match|disconnected|failed|Unmatched|only in", l, re.I)][:14]
    return res


# ---------------------------------------------------------------------------------------------------- build
def build(verilog_files, top, out_dir, params=None, size=None, aspect=1.0, util=None, pin_order=None, power=("VPWR", "VGND"),
          clock=None, period_ns=5.0, tie_high=(), tie_low=(), isolation_ring=False, pin_x=None, netlist=None, keep_netlist=False):
    """Verilog module -> finished macro in out_dir. Returns the dict that is also written to <out_dir>/macro.json.

    size       (W, H) um: exactly this outline (snapped down to whole sites and rows), one attempt
    aspect     width : height wanted when no size is given (1.0 = square, 3.0 = three times as wide as high)
    util       first utilization tried (cell area / row area, default 0.70); on a failure of placement, routing, DRC or the
               pin rules the next lower one of 0.70 .. 0.35 is tried, each making the outline larger at the same aspect
    pin_order  pins left to right: signal pins (as in the netlist `din[3]` or as in macro.json `din_3`) and / or the two
               supply pins. Pins not named follow in port order; a supply named nowhere stands at its edge (ground left,
               power right).
    pin_x      {pin name: wanted centre x in um from the left edge}; wins over pin_order for the pins it names. Each such
               column is put as near to its x as the column rules allow (see place_columns); two wishes that collide keep
               their left-to-right order and move apart by the least needed. macro.json: "wanted_x" per pin and
               "pin_placement": "as requested" | "shifted: <names>" (shifted = more than 0.24 um from the wanted x).
    power      (power net, ground net): names of the two supply pins of the macro
    clock      clock port(s); default: the input ports found on the clock pins of the flip-flops
    netlist    a gate-level netlist of library cells to build from instead of synthesising (verilog_files, params, tie_* are
               then not used): macro.json "netlist_synth" or "netlist_final" of an earlier build
    keep_netlist  the cells of the netlist are final: no resizing or buffering in placement, no clock tree, no timing repair.
               Two builds of one netlist that differ only in size / pin_x / pin_order then have the same transistors.
    "ok" is true only with 0 Magic DRC errors, an LVS match and every pin rule met."""
    t0 = time.time()
    out_dir = os.path.abspath(out_dir)
    log_dir = os.path.join(out_dir, "logs")
    os.makedirs(log_dir, exist_ok=True)
    notes = []
    res = {"top": top, "ok": False, "why": "", "cells": 0, "cell_area_um2": 0.0, "size_um": None, "utilization": None, "pins": [],
           "pin_placement": None, "obstructions": {}, "gds": None, "mag_dir": None, "def": None, "netlist_verilog": None,
           "netlist_spice": None, "netlist_synth": None, "netlist_final": None, "devices": 0, "drc_magic": None,
           "lvs": {"match": False, "report": None}, "timing": {"period_ns": period_ns, "wns_ns": None}, "seconds": 0.0,
           "log_dir": log_dir, "notes": notes, "attempts": []}

    def done():
        res["seconds"] = round(time.time() - t0, 1)
        with open(os.path.join(out_dir, "macro.json"), "w") as f:
            json.dump(res, f, indent=1)
        return res

    try:
        if netlist:
            syn = netlist_info(netlist, top, os.path.join(log_dir, "synth"))
        else:
            syn = synth(verilog_files, top, os.path.join(log_dir, "synth"), params=params, tie_high=tie_high, tie_low=tie_low,
                        period_ns=period_ns)
    except Exception as e:
        res["why"] = f"{'netlist' if netlist else 'synthesis'}: {e}"
        return done()
    res["synth"] = {k: syn[k] for k in ("cells", "cell_area_um2", "cell_types", "max_cell_width_um", "ports", "has_clock", "clocks", "flops",
                                        "tie_cells", "tied")}
    res["cells"], res["cell_area_um2"] = syn["cells"], syn["cell_area_um2"]
    if os.path.abspath(syn["netlist"]) != os.path.join(out_dir, top + ".synth.v"):
        shutil.copy(syn["netlist"], os.path.join(out_dir, top + ".synth.v"))
    res["netlist_synth"] = os.path.join(out_dir, top + ".synth.v")
    if syn["cells"] == 0:
        res["why"] = "no cells (the module has no logic)"
        return done()
    if syn["tie_cells"]:
        notes.append(f"{syn['tie_cells']} tie cell(s) sky130_fd_sc_hd__conb_1 in the macro (an output is constant): its two poly "
                     "resistors are devices in LVS and in the flat netlist")
    sig = [b for p in syn["ports"] for b in p["bits"]]
    if power[0] in sig or power[1] in sig:
        res["why"] = (f"a port of the module has the name of a supply net {list(power)}"
                      + (" (a netlist with power pins? give netlist_synth or netlist_final)" if netlist else ""))
        return done()
    names = [spice_name(b) for b in sig] + list(power)
    if len({n.lower() for n in names}) != len(names):
        res["why"] = "two ports get the same SPICE name: " + ", ".join(sorted({n for n in names if [x.lower() for x in names].count(n.lower()) > 1}))
        return done()
    if clock:
        want = [clock] if isinstance(clock, str) else list(clock)
        miss = [c for c in want if c not in sig]
        if miss:
            res["why"] = f"clock port(s) {miss} not among the ports {sig}"
            return done()
        clocks = {c: syn["clocks"].get(c, syn["flops"]) for c in want}
    else:
        clocks = dict(syn["clocks"])
        if syn["flops"] and not clocks:
            notes.append("flip-flops found but no input port clocks them directly: no clock constraint, timing not checked")
    ring = bool(isolation_ring)
    mx, my = _margins(ring)
    if ring:
        notes.append(f"isolation ring: p-tap + li1 ring {RING_W} um wide along the outline, tied to {power[1]} where each ground rail "
                     f"crosses it (left and right); the outline is {2 * RING_X:.2f} um wider and {2 * RING_Y:.2f} um higher than without, "
                     "the band between the ring and the cells' wells is 1.08 um or more and holds only rails and columns")
    if keep_netlist:
        notes.append("keep_netlist: no resizing, no buffers, no clock tree, no timing repair; the clock is routed as a plain net"
                     + (f" to {max(clocks.values())} flip-flops" if clocks else ""))

    area, n = syn["cell_area_um2"], len(sig)
    if size:
        rows, sites = _snap_size(size, ring)
        if rows < 1 or sites < 1:
            res["why"] = f"size {list(size)} is smaller than one row of cells ({2 * mx:.2f} + 0.46 um wide, {2 * my:.2f} + 2.72 um high)"
            return done()
        W, H = _legal(rows, sites, ring)
        if abs(W - size[0]) > 1e-6 or abs(H - size[1]) > 1e-6:
            notes.append(f"size {list(size)} snapped to {[W, H]} (width = {2 * mx:.2f} + sites x 0.46, height = {2 * my:.2f} + rows x 2.72)")
        if sites * SITE_W < syn["max_cell_width_um"] + SITE_W:
            res["size_um"] = [W, H]
            res["why"] = f"size {[W, H]}: the rows are {sites * SITE_W:.2f} um long, the widest cell is {syn['max_cell_width_um']} um"
            return done()
        plans = [{"rows": rows, "sites": sites, "W": W, "H": H, "util_target": None, "mx": mx, "my": my, "ring": ring}]
    else:
        first = util if util else UTILS[0]
        utils = [first] + [u for u in UTILS if u < first - 0.02]
        plans = []
        for u in utils:
            p = dict(_outline(area, n, u, aspect, syn["max_cell_width_um"], ring), util_target=u, mx=mx, my=my, ring=ring)
            if not plans or (p["rows"], p["sites"]) != (plans[-1]["rows"], plans[-1]["sites"]):
                plans.append(p)

    best = None
    for k, plan in enumerate(plans, 1):
        tag = f"a{k}_" + (f"u{int(round(plan['util_target'] * 100)):02d}" if plan["util_target"] else "size")
        run_dir = os.path.join(log_dir, tag)
        try:
            try:
                cols, shifted, pnotes = place_columns(sig, plan["W"], power, pin_order, pin_x)
            except TooNarrow as e:
                if size:
                    raise
                # pin wishes that need more width than the cells do: the outline grows to hold the columns
                plan["sites"] = int(math.ceil((e.need_um - 2 * mx) / SITE_W - 1e-9))
                plan["W"], plan["H"] = _legal(plan["rows"], plan["sites"], ring)
                cols, shifted, pnotes = place_columns(sig, plan["W"], power, pin_order, pin_x)
            r = _attempt(run_dir, top, syn, plan, cols, power, clocks, period_ns, keep_netlist)
            r["pin_placement"] = "shifted: " + ", ".join(shifted) if shifted else "as requested"
            r["pin_notes"] = pnotes
        except (TooNarrow, ValueError) as e:
            res["size_um"] = [plan["W"], plan["H"]]
            res["why"] = f"pins: {e}"
            return done()
        except Exception as e:
            r = {"ok": False, "why": f"{type(e).__name__}: {e}", "stage": "flow", "size_um": [plan["W"], plan["H"]], "run_dir": run_dir}
        res["attempts"].append({"run": tag, "util_target": plan["util_target"], "size_um": r["size_um"], "ok": r["ok"], "stage": r["stage"],
                                "why": r["why"], **{k2: r[k2] for k2 in ("utilization", "route_violations", "drc_magic", "openroad_s") if k2 in r}})
        best = r
        if r["ok"]:
            break
    r = best
    for k in ("cells", "cell_area_um2", "size_um", "utilization", "pins", "pin_placement", "obstructions", "devices", "device_models",
              "drc_magic", "drc_magic_flat", "drc_violations", "drc_klayout", "drc_klayout_rules", "isolation_ring", "lvs", "timing", "antenna_violations", "route_violations", "pin_check"):
        if k in r:
            res[k] = r[k]
    notes += r.get("pin_notes", [])
    res["ok"], res["why"] = r["ok"], r["why"]
    # the result files next to macro.json (the run folders under logs/ keep everything else)
    if r.get("mag_dir"):
        dst = os.path.join(out_dir, "mag")
        if os.path.isdir(dst):
            shutil.rmtree(dst)
        shutil.copytree(r["mag_dir"], dst, ignore=shutil.ignore_patterns("*.ext", "*_flat.mag", "*_drcflat.mag"))
        res["mag_dir"] = dst
    for key, ext in (("gds", ".gds"), ("def", ".def"), ("netlist_verilog", ".pg.v"), ("netlist_final", ".v"), ("netlist_spice", ".spice")):
        if r.get(key) and os.path.exists(r[key]):
            dst = os.path.join(out_dir, top + ext)
            shutil.copy(r[key], dst)
            res[key] = dst
    if r.get("lvs", {}).get("report") and os.path.exists(r["lvs"]["report"]):
        dst = os.path.join(out_dir, top + ".lvs.txt")
        shutil.copy(r["lvs"]["report"], dst)
        res["lvs"] = dict(r["lvs"], report=dst)
    if res.get("size_um"):
        res["keep_clear"] = {"nwell_from_left_right_um": round(mx - 0.19, 3), "nwell_from_top_bottom_um": round(my - 0.19, 3),
                             "met1_rail_from_top_bottom_um": round(my - 0.24, 3),
                             "note": "met3 columns (top and bottom) and met1 rails (left and right) reach the outline: neighbours keep their own spacing to it"}
    if res.get("drc_klayout"):
        notes.append(f"KLayout DRC (sky130A_mr.drc) reports {res['drc_klayout']} violation(s) {res.get('drc_klayout_rules')}; Magic's "
                     "count decides `ok`. npc.2 is the nitride-poly-cut gap between two abutting library cells (the deck itself says "
                     "'should be manually merged'), not something the routing made")
    if (res.get("timing") or {}).get("wns_ns") is not None and res["timing"]["wns_ns"] < 0:
        notes.append(f"setup slack is negative ({res['timing']['wns_ns']} ns at a period of {period_ns} ns, estimated wire RC): "
                     "the layout is clean but the logic is slower than the period asked")
    if res.get("antenna_violations"):
        notes.append(f"antenna check: {res['antenna_violations']} violation(s) reported by OpenROAD (no diodes are inserted)"
                     if res["antenna_violations"] > 0 else "antenna check did not run")
    notes.append("pins are listed left to right; the flat SPICE subckt has them in this order")
    notes.append("cells besides the logic: tap cells sky130_fd_sc_hd__tapvpwrvgnd_1 and fill cells fill_1/2/4/8 (no devices: LVS "
                 "compares transistors only); no decap, no antenna diode")
    return done()


# ---------------------------------------------------------------------------------------------------- command line
def main(argv=None):
    ap = argparse.ArgumentParser(description="Verilog module -> sky130_fd_sc_hd macro with full-height met3 pin columns")
    sub = ap.add_subparsers(dest="cmd", required=True)
    for name in ("build", "synth"):
        p = sub.add_parser(name)
        p.add_argument("--verilog", nargs="+", required=(name == "synth"))
        p.add_argument("--top", required=True)
        p.add_argument("--out", required=True)
        p.add_argument("--param", action="append", default=[], metavar="NAME=VALUE")
        p.add_argument("--tie-high", nargs="*", default=[])
        p.add_argument("--tie-low", nargs="*", default=[])
        p.add_argument("--period", type=float, default=5.0, help="clock period in ns")
        if name == "build":
            p.add_argument("--aspect", type=float, default=1.0, help="width : height")
            p.add_argument("--size", nargs=2, type=float, metavar=("W", "H"))
            p.add_argument("--util", type=float)
            p.add_argument("--pin-order", nargs="*", help="pins left to right")
            p.add_argument("--pin-x", nargs="*", default=[], metavar="PIN=X", help="wanted centre x of a pin column in um")
            p.add_argument("--netlist", help="build from this gate-level netlist instead of synthesising")
            p.add_argument("--keep-netlist", action="store_true", help="no resizing, buffering or clock tree")
            p.add_argument("--power", nargs=2, default=["VPWR", "VGND"], metavar=("POWER", "GROUND"))
            p.add_argument("--clock", nargs="*")
            p.add_argument("--isolation-ring", action="store_true")
    p = sub.add_parser("shapes")
    p.add_argument("--area", type=float, required=True, help="cell area in um2")
    p.add_argument("--pins", type=int, required=True, help="number of signal pins")
    p.add_argument("--util", type=float, default=0.6)
    a = ap.parse_args(argv)
    if a.cmd == "shapes":
        for w, h in shapes(a.area, a.pins, a.util):
            print(f"{w:8.2f} x {h:7.2f} um   {w * h:9.1f} um2   aspect {w / h:.2f}")
        return 0
    params = {}
    for kv in a.param:
        k, _, v = kv.partition("=")
        params[k] = int(v) if re.fullmatch(r"-?\d+", v) else v
    if a.cmd == "synth":
        r = synth(a.verilog, a.top, a.out, params=params, tie_high=a.tie_high, tie_low=a.tie_low, period_ns=a.period)
        print(json.dumps(r, indent=1))
        return 0
    if not a.verilog and not a.netlist:
        ap.error("build needs --verilog or --netlist")
    r = build(a.verilog, a.top, a.out, params=params, size=tuple(a.size) if a.size else None, aspect=a.aspect, util=a.util,
              pin_order=a.pin_order, power=tuple(a.power), clock=a.clock or None, period_ns=a.period, tie_high=a.tie_high,
              tie_low=a.tie_low, isolation_ring=a.isolation_ring, netlist=a.netlist, keep_netlist=a.keep_netlist,
              pin_x={kv.partition("=")[0]: float(kv.partition("=")[2]) for kv in a.pin_x} or None)
    lv = r["lvs"]
    print(f"{r['top']}: {'OK' if r['ok'] else 'FAILED: ' + r['why']}")
    if r.get("size_um"):
        print(f"  {r['cells']} cells, {r['size_um'][0]} x {r['size_um'][1]} um, utilization {r['utilization']}, "
              f"DRC {r['drc_magic']}, LVS {'match' if lv.get('match') else lv.get('result', 'not run')}, pins {r['pin_placement']}, "
              f"{r['seconds']} s")
    print(f"  {os.path.join(os.path.abspath(a.out), 'macro.json')}")
    return 0 if r["ok"] else 1


if __name__ == "__main__":
    sys.exit(main())
