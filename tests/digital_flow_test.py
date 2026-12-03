#!/usr/bin/env python3
"""Digital macro flow (ola/digital.py): three small modules, each built in two shapes, checked on the finished layout.

  python tests/digital_flow_test.py [div7] [deser4] [acc16] [pins] [ring]      (no argument: everything, about 4 minutes)

Per build: ok, Magic DRC 0 (hierarchical and flattened), LVS match, every pin a full-height met3 column on the pitch,
no met4 / met5 in the GDS, the flat transistor netlist with the pins in the order of macro.json.
`pins`: the deserializer twice in one size with the pin columns asked to the left third and to the right third (pin_x):
both clean, the columns where they were asked, and the same transistors in both (keep_netlist, second build from the
netlist of the first).
`ring`: the deserializer with the supplies moved inside by name and with the substrate tap ring (isolation_ring).
Outputs: runs/_scripted/digital_flow_test/.
"""
import json, os, re, shutil, sys, time
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from ola import digital as D

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
OUT = os.path.join(ROOT, "runs", "_scripted", "digital_flow_test")

MODULES = {
    "div7": """// divide-by-7 counter, no reset: counts 0..6, the unused state 7 goes to 0 (self-starting)
module div7 (input clk, output out);
    reg [2:0] q;
    always @(posedge clk) q <= (q >= 3'd6) ? 3'd0 : q + 3'd1;
    assign out = q[2];                 // high in states 4, 5, 6
endmodule
""",
    "deser4": """// 1:4 deserializer: serial data in, a 4-bit word and a strobe every fourth clock; the phase counter is free-running
module deser4 (input clk, input din, output reg [3:0] dout, output reg valid);
    reg [2:0] sh;
    reg [1:0] cnt;
    always @(posedge clk) begin
        sh    <= {sh[1:0], din};
        cnt   <= cnt + 2'd1;
        valid <= (cnt == 2'd3);
        if (cnt == 2'd3) dout <= {sh, din};
    end
endmodule
""",
    "acc16": """// 16-bit accumulator with a small state machine: start loads din, then din is added every clock until stop
module acc16 #(parameter W = 16) (
    input              clk,
    input              rst_n,
    input              start,
    input              stop,
    input  [W-1:0]     din,
    output reg [W-1:0] acc,
    output reg         busy,
    output             ovf
);
    localparam IDLE = 2'd0, LOAD = 2'd1, RUN = 2'd2, DONE = 2'd3;
    reg [1:0] st;
    reg       carry;
    wire [W:0] sum = {1'b0, acc} + {1'b0, din};
    assign ovf = carry;
    always @(posedge clk or negedge rst_n) begin
        if (!rst_n) begin
            st <= IDLE; acc <= {W{1'b0}}; busy <= 1'b0; carry <= 1'b0;
        end else begin
            case (st)
                IDLE: begin busy <= 1'b0; if (start) st <= LOAD; end
                LOAD: begin acc <= din; carry <= 1'b0; busy <= 1'b1; st <= RUN; end
                RUN:  begin acc <= sum[W-1:0]; carry <= carry | sum[W]; if (stop) st <= DONE; end
                DONE: begin busy <= 1'b0; if (!start) st <= IDLE; end
            endcase
        end
    end
endmodule
""",
}
CELLS = {"div7": (4, 30), "deser4": (10, 60), "acc16": (120, 320)}       # plausible cell counts
SHAPES = {"square": (1.0, 0.55, 1.8), "wide": (3.0, 2.0, 4.6)}          # aspect asked, accepted range of W / H

fails = []


def check(ok, msg):
    print(("  ok    " if ok else "  FAIL  ") + msg, flush=True)
    if not ok:
        fails.append(msg)
    return ok


def devices(spice):
    """The device lines of a flat netlist, sorted (the .subckt line is left out: its pin order follows the columns)."""
    return sorted(l.strip() for l in open(spice) if l.startswith("X"))


def verify(tag, r):
    """Everything that must hold for a finished macro, measured on the files and not taken from macro.json's own verdict."""
    top = r["top"]
    check(r["ok"], f"{tag}: ok" + ("" if r["ok"] else f" (why: {r['why']})"))
    if not r.get("gds") or not r.get("mag_dir") or not r.get("size_um"):
        check(False, f"{tag}: no layout written")
        return
    W, H = r["size_um"]
    check(r["drc_magic"] == 0 and r.get("drc_magic_flat") == 0, f"{tag}: Magic DRC {r['drc_magic']} (flattened {r.get('drc_magic_flat')})")
    check(bool(r["lvs"].get("match")) and os.path.exists(r["lvs"]["report"] or ""), f"{tag}: LVS {r['lvs'].get('result')} "
          f"(devices layout / schematic {r['lvs'].get('devices_layout_vs_schematic')})")
    on_disk = json.load(open(os.path.join(os.path.dirname(r["gds"]), "macro.json")))
    check(on_disk["ok"] == r["ok"] and on_disk["pins"] == r["pins"], f"{tag}: macro.json holds the returned result")

    # ---- pins on the layout: Magic's own paint of the top cell
    mag = os.path.join(r["mag_dir"], top + ".mag")
    rects = D.read_mag(mag)
    m3 = rects.get("metal3", []) + rects.get("via2", [])
    bad = []
    for p in r["pins"]:
        x0, x1 = p["x"] - p["width"] / 2, p["x"] + p["width"] / 2
        area = sum(max(0.0, min(q[2], x1) - max(q[0], x0)) * max(0.0, min(q[3], H) - max(q[1], 0.0)) for q in m3)
        if p["layer"] != "met3" or p["width"] < 0.4 - 1e-9 or p["y0"] != 0.0 or abs(p["y1"] - H) > 1e-9 or abs(area - p["width"] * H) > 1e-4:
            bad.append(f"{p['name']} is not a full-height met3 column")
        if abs(round(p["x"] / 0.005) * 0.005 - p["x"]) > 1e-9 or x0 < -1e-9 or x1 > W + 1e-9:
            bad.append(f"{p['name']} off grid or outside")
    xs = sorted((p["x"], p["width"], p["name"]) for p in r["pins"])
    for a, b in zip(xs, xs[1:]):
        if b[0] - a[0] < 0.8 - 1e-9 or (b[0] - b[1] / 2) - (a[0] + a[1] / 2) < 0.3 - 1e-9:
            bad.append(f"{a[2]} and {b[2]} are {b[0] - a[0]:.3f} um apart")
    for o in r["obstructions"]["met3"]:                      # met3 that is not a column: on a column (its net) or 0.3 um away
        for p in r["pins"]:
            g = max(o[0] - (p["x"] + p["width"] / 2), (p["x"] - p["width"] / 2) - o[2])
            if 0.2 < g < 0.3 - 1e-6:                         # nearer than that it is the via pad of the column itself
                bad.append(f"met3 {o} is {g:.3f} um from {p['name']}")
    bad += D.check_pins(mag, r["pins"], W, H)[0]
    kinds = sorted(p["dir"] for p in r["pins"] if p["dir"] in ("power", "ground"))
    check(not bad and kinds == ["ground", "power"], f"{tag}: {len(r['pins'])} pins, all full-height met3 columns on the pitch, one power and one "
          f"ground column" + (f" ({bad[:3]})" if bad else ""))
    allr = [q for k, v in rects.items() if k not in ("labels", "checkpaint") for q in v]
    bb = [min(q[0] for q in allr), min(q[1] for q in allr), max(q[2] for q in allr), max(q[3] for q in allr)]
    check(all(abs(a - b) < 1e-6 for a, b in zip(bb, (0, 0, W, H))), f"{tag}: the layout is exactly the outline (0, 0)-({W}, {H})")

    # ---- layers of the GDS
    layers = D.gds_layers(r["gds"])
    high = sorted(l for l in layers if l[0] in (71, 72) or l == (70, 44))
    check((70, 20) in layers and not high, f"{tag}: GDS has met3 and nothing on via3 / met4 / via4 / met5" + (f" (found {high})" if high else ""))
    check(not any(k in rects for k in ("metal4", "metal5", "via3", "via4")), f"{tag}: no met4 / met5 paint in {top}.mag")

    # ---- files
    need = [top + ".mag"] + [c + ".mag" for c in D.mag_cells(mag)]
    check(all(os.path.exists(os.path.join(r["mag_dir"], f)) for f in need), f"{tag}: mag folder holds {top}.mag and its {len(need) - 1} cell(s)")
    sp = open(r["netlist_spice"]).read()
    head = re.search(r"(?ms)^\.subckt\s+(.*?)^X", sp).group(1).replace("\n+", " ").split()
    check(head == [top] + [p["name"] for p in r["pins"]] and len(devices(r["netlist_spice"])) == r["devices"] > 0,
          f"{tag}: flat netlist: .subckt {top} with the {len(r['pins'])} pins in the order of macro.json, {r['devices']} devices")
    check(all(re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*", p["name"]) for p in r["pins"]), f"{tag}: pin names are plain SPICE node names")
    check(all(os.path.exists(r[k] or "") for k in ("def", "netlist_verilog", "netlist_synth", "netlist_final")) and
          "VPWR" in open(r["netlist_verilog"]).read(), f"{tag}: DEF, gate-level netlists (with power pins / without) written")


def shapes_case(name):
    src = os.path.join(OUT, "src", name + ".v")
    lo, hi = CELLS[name]
    for shape, (aspect, amin, amax) in SHAPES.items():
        tag = f"{name}/{shape}"
        out = os.path.join(OUT, f"{name}_{shape}")
        shutil.rmtree(out, ignore_errors=True)
        t0 = time.time()
        r = D.build(src, name, out, aspect=aspect)
        print(f"{tag}: {r['cells']} cells, {r['size_um']} um, utilization {r['utilization']}, {len(r['attempts'])} attempt(s), "
              f"wns {r['timing'].get('wns_ns')} ns, {time.time() - t0:.0f} s", flush=True)
        verify(tag, r)
        if r.get("size_um"):
            W, H = r["size_um"]
            check(amin <= W / H <= amax, f"{tag}: aspect {W / H:.2f} (asked {aspect})")
        check(lo <= r["cells"] <= hi, f"{tag}: {r['cells']} cells (expected {lo} .. {hi})")
        sh = D.shapes(r["synth"]["cell_area_um2"], len(r["pins"]) - 2, r["attempts"][-1]["util_target"], r["synth"]["max_cell_width_um"])
        legal = all(abs((w - 1.84) / 0.46 - round((w - 1.84) / 0.46)) < 1e-6 and abs((h - 1.36) / 2.72 - round((h - 1.36) / 2.72)) < 1e-6 and
                    w >= 2 * D.PIN_FIRST + (len(r["pins"]) - 3) * D.PIN_PITCH - 1e-6 for w, h in sh)
        areas = [w * h for w, h in sh]
        check(legal and tuple(r["size_um"]) in sh and all(a <= b + 1e-3 for a, b in zip(areas, areas[1:])),
              f"{tag}: shapes() offers {len(sh)} legal outlines, smallest first, aspect {min(w / h for w, h in sh):.2f} .. "
              f"{max(w / h for w, h in sh):.2f}, the built one among them")


def pins_case():
    """One netlist, one size, the columns asked to two different places."""
    name, src = "deser4", os.path.join(OUT, "src", "deser4.v")
    s = D.synth(src, name, os.path.join(OUT, "pins_synth"))
    sig = [b for p in s["ports"] for b in p["bits"]]
    W, H = next((w, h) for w, h in D.shapes(s["cell_area_um2"], len(sig), util=0.5) if w / h >= 2.0)
    left = {D.spice_name(n): round(2.3 + 1.15 * i, 3) for i, n in enumerate(sig)}             # all in the left part
    right = {n: round(W - x, 3) for n, x in left.items()}                                    # mirrored: same pins, right part
    runs = []
    for tag, pin_x, kw in (("pins/left", left, {"verilog_files": src}), ("pins/right", right, {"verilog_files": None})):
        out = os.path.join(OUT, tag.replace("/", "_"))
        shutil.rmtree(out, ignore_errors=True)
        if runs:                                             # the second build starts from the netlist of the first
            kw["netlist"] = runs[0]["netlist_synth"]
        r = D.build(top=name, out_dir=out, size=(W, H), pin_x=pin_x, keep_netlist=True, **kw)
        print(f"{tag}: {r['cells']} cells, {r['size_um']} um, pin placement: {r['pin_placement']}", flush=True)
        verify(tag, r)
        shifted = r["pin_placement"].split(": ", 1)[1].split(", ") if (r["pin_placement"] or "").startswith("shifted") else []
        off = [(p["name"], p["x"], p.get("wanted_x")) for p in r["pins"] if p["name"] in pin_x and
               (p.get("wanted_x") != pin_x[p["name"]] or (abs(p["x"] - pin_x[p["name"]]) > 1.0 and p["name"] not in shifted))]
        check(not off and r["size_um"] == [W, H], f"{tag}: size {[W, H]} as given, every column within 1.0 um of its wanted x"
              + (f" or listed as shifted {shifted}" if shifted else "") + (f" (off: {off})" if off else ""))
        runs.append(r)
    a, b = runs
    if a.get("netlist_spice") and b.get("netlist_spice"):
        da, db = devices(a["netlist_spice"]), devices(b["netlist_spice"])
        check(da == db and len(da) > 0, f"pins: the two builds have the same {len(da)} transistors (names, nets, sizes)")
        xa, xb = {p["name"]: p["x"] for p in a["pins"]}, {p["name"]: p["x"] for p in b["pins"]}
        check(all(abs(xa[n] - xb[n]) > 3.0 for n in left), "pins: every signal column stands somewhere else in the second build")
    # supplies and order by name; a size too narrow for the pins is refused with a reason
    c, shifted, _ = D.place_columns(sig, W, ("VPWR", "VGND"), order=["valid", "VPWR", "clk"], pin_x={"VGND": W / 2})
    names = [x["name"] for x in c]
    check(names.index("valid") < names.index("VPWR") < names.index("clk") and abs(c[names.index("VGND")]["x"] - W / 2) <= 0.24 and not shifted,
          f"place_columns: order valid < VPWR < clk kept, ground column asked to the middle stands at {c[names.index('VGND')]['x']}")
    # a size too narrow is refused with the reason: for the cells here, and for the pin columns of a module with many pins
    out = os.path.join(OUT, "pins_narrow")
    shutil.rmtree(out, ignore_errors=True)
    r = D.build(None, name, out, size=(6.44, H), netlist=a.get("netlist_synth"), keep_netlist=True)
    check(not r["ok"] and "widest cell" in r["why"], f"pins: deser4 in 6.44 um width is refused: {r['why'][:90]}")
    src = os.path.join(OUT, "src", "inv12.v")
    open(src, "w").write("module inv12 (input [11:0] a, output [11:0] y);\n    assign y = ~a;\nendmodule\n")
    out = os.path.join(OUT, "pins_inv12")
    shutil.rmtree(out, ignore_errors=True)
    r = D.build(src, "inv12", out, size=(12.88, 6.8))
    check(not r["ok"] and f"pin columns need a width of {2 * D.PIN_FIRST + 23 * D.PIN_PITCH:.2f}" in r["why"], f"pins: 24 pins in 12.88 um width are refused: {r['why'][:70]}")
    w0 = D.shapes(r["synth"]["cell_area_um2"], 24)[0][0]
    check(w0 >= 2 * D.PIN_FIRST + 23 * D.PIN_PITCH - 1e-6, f"pins: shapes() for these 24 pins starts at {w0} um width")


def ring_case():
    """Supply columns placed by name, other supply names, and the isolation ring around the macro."""
    name, src = "deser4", os.path.join(OUT, "src", "deser4.v")
    out = os.path.join(OUT, "ring_supplies_inside")
    shutil.rmtree(out, ignore_errors=True)
    r = D.build(src, name, out, aspect=1.5, power=("VDD", "VSS"), pin_x={"VDD": 10.0, "VSS": 4.0}, pin_order=["valid", "din"])
    print(f"ring/supplies: {r['cells']} cells, {r['size_um']} um, pins {[(p['name'], p['x']) for p in r['pins']]}", flush=True)
    verify("ring/supplies", r)
    x = {p["name"]: p["x"] for p in r["pins"]}
    check(abs(x.get("VDD", 0) - 10.0) <= 0.24 and abs(x.get("VSS", 0) - 4.0) <= 0.24 and x["valid"] < x["din"] and r["pin_placement"] == "as requested",
          f"ring/supplies: VDD at {x.get('VDD')} (asked 10.0), VSS at {x.get('VSS')} (asked 4.0), valid left of din")
    out = os.path.join(OUT, "ring_isolation")
    shutil.rmtree(out, ignore_errors=True)
    r = D.build(src, name, out, isolation_ring=True)
    print(f"ring/isolation: {r['cells']} cells, {r['size_um']} um, KLayout DRC {r.get('drc_klayout')}", flush=True)
    verify("ring/isolation", r)
    if r.get("mag_dir"):
        rects = D.read_mag(os.path.join(r["mag_dir"], name + ".mag"))
        W, H = r["size_um"]
        tap = rects.get("psubdiff", []) + rects.get("psubdiffcont", [])
        edges = [min(q[0] for q in tap), min(q[1] for q in tap), max(q[2] for q in tap), max(q[3] for q in tap)] if tap else []
        ties = [q for q in rects.get("viali", []) if q[2] <= D.RING_W or q[0] >= W - D.RING_W]
        rails = (r["size_um"][1] - 2 * (D.MY + D.RING_Y)) / D.ROW_H // 2 + 1          # ground rails: every second one
        sh = D.shapes(r["synth"]["cell_area_um2"], len(r["pins"]) - 2, r["attempts"][-1]["util_target"], r["synth"]["max_cell_width_um"],
                      isolation_ring=True)
        check(r.get("isolation_ring") and edges == [0.0, 0.0, W, H] and len(ties) == 2 * rails and (W, H) in sh,
              f"ring/isolation: p-tap ring along the outline {edges}, tied to the {int(rails)} ground rails at both ends ({len(ties)} contacts), "
              f"outline from shapes(isolation_ring=True)")


def main():
    want = [a for a in sys.argv[1:] if not a.startswith("-")] or list(MODULES) + ["pins", "ring"]
    os.makedirs(os.path.join(OUT, "src"), exist_ok=True)
    for name, text in MODULES.items():
        open(os.path.join(OUT, "src", name + ".v"), "w").write(text)
    t0 = time.time()
    for name in want:
        if name in MODULES:
            shapes_case(name)
        elif name == "pins":
            pins_case()
        elif name == "ring":
            ring_case()
        else:
            check(False, f"unknown case {name!r} (cases: {list(MODULES) + ['pins', 'ring']})")
    print(f"\n{len(fails)} failure(s)   ({time.time() - t0:.0f} s, outputs in {OUT})")
    sys.exit(1 if fails else 0)


if __name__ == "__main__":
    main()
