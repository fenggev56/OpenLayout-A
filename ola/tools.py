"""The environment: every tool the agents can call. They never guess; they query and act through this file.

  design info    read_schematic, list_devices, get_requirements, get_net_info, list_nets
  rules / PDK    get_drc_rule, get_layer_info, list_layers
  layout actions create_component, delete_component, make_array, add_dummy, add_guard_ring, add_tap,
                 remove_guard_ring, set_box, align, place, resize_box, route, add_via, delete_route,
                 clear_routes, add_pin                       (worker only; each limited to its stage)
  verification   run_drc, run_lvs, extract
  measurement    get_metrics, check_rules, get_layout_state
  visualisation  render
Every call is logged (arguments, result, duration). A failed layout action leaves the state unchanged.
"""
import hashlib, json, os, threading, time

from . import config as C
from . import checks as K
from . import metrics as M
from . import patterns as P
from . import pdk
from . import refine as RF
from .design import terminals as terminals_of
from .engine import LAYERS, VIAS, WIDE_UM, EngineError, ORIENTS, check_width, overlap, sn

WORKER, REVIEWER = "worker", "reviewer"
DEBUGGER = "debugger"            # the debugger agent: the reviewer's read-only tools, on the finished layout
STAGES = ("analysis", "floorplan", "placement", "compaction", "routing", "verification")


def T(name, desc, props=None, required=(), roles=(WORKER, REVIEWER), stages=STAGES, mutates=False):
    return {"name": name, "description": desc, "roles": roles, "stages": stages, "mutates": mutates,
            "parameters": {"type": "object", "properties": props or {}, "required": list(required)}}


S, N, I, B = {"type": "string"}, {"type": "number"}, {"type": "integer"}, {"type": "boolean"}
COMP = {"type": "string", "description": "component name"}
NET = {"type": "string", "description": "net name"}
FP, PLc, RT = ("floorplan",), ("placement",), ("routing",)
CPn = ("compaction",)        # between placement and routing: single components are moved or reshaped (ola/compact.py)

SPECS = [
    # ------------------------------------------------------------------ design info
    T("read_schematic", "The design: title, description and the SPICE netlist (authoritative for W, L and finger count m)."),
    T("list_devices", "Every placeable device with its type and size: MOS (W, L, fingers m), resistor chains (number of unit stripes), "
                      "MIM capacitors (unit capacitors m) and PNPs (unit cells m), their nets, and the device each must match."),
    T("get_requirements", "Requirement text and targets, sizing rationale, and the layout notes: matched groups, matched net pairs, "
                          "sensitive / bias / supply / noisy nets."),
    T("list_nets", "All nets with their type (supply, bias, differential_pair, signal, clock), sensitivity and pin flag."),
    T("get_net_info", "One net: type, what it carries, device terminals, and (after placement) its met2 terminal tracks with coordinates, "
                      "its connectivity islands and its routed wires.", {"net": NET}, ["net"]),
    # ------------------------------------------------------------------ rules
    T("get_drc_rule", "Look up design rules by rule id (e.g. 'm2.2', 'met3.1', 'nwell.2a'), by layer ('met2', 'poly', 'via2', 'nwell', 'capm') "
                      "or by a word ('enclosure'). Returns rule_id, layer, type, value_um, description.",
      {"query": {"type": "string", "description": "rule id, layer name or keyword"}}, ["query"]),
    T("get_layer_info", "One layer: min width, min spacing, wide-metal spacing, min area, sheet resistance, direction, pitch, how this flow uses it, and its vias.",
      {"layer": {"type": "string", "description": "li1, met1..met5, or a cut: licon, mcon, via, via2, via3, via4"}}, ["layer"]),
    T("list_layers", "All layers and cuts, with the routing layers the route action accepts."),
    # ------------------------------------------------------------------ state / measurement
    T("get_layout_state", "Current layout: components (devices, rows, rings, size, box), free routing channels, routed wires per net, pins, bounding box."),
    T("get_metrics", "Measured numbers. scope='floorplan': area, aspect ratio, utilization, symmetry error, clearances, wire-length estimate. "
                     "scope=<component name>: matching (centroid offsets), dummies, rings, tap distance, box fit. "
                     "scope='routing': per-net length / layers / vias, matched-net length difference, metal over matched devices, pins.",
      {"scope": {"type": "string", "description": "'floorplan', 'routing', or a component name"}}, ["scope"]),
    T("get_cost", "One number for how good this stage's result is, with its parts (area, wire length, mismatch of matched nets, ...) and the "
                  "largest losses, each with the object and a way to reduce it. Lower is better. Use it to compare two versions of the layout "
                  "and in a refinement round.", stages=FP + PLc + CPn + RT),
    T("shape_options", "Every shape a component can take, with its REAL size: number of rows, units per row, with or without dummies, rectangle or "
                       "rows of unequal length (capacitors). Resistors and capacitors are the flexible pieces: choose the shape that fills the "
                       "gap. target_w / target_h (um): the size you want to match; the list is then sorted by fit. Each option shows the "
                       "make_array call that applies it. Nothing is changed by this tool.",
      {"component": COMP, "target_w": N, "target_h": N}, ["component"], stages=FP + PLc + CPn),
    T("flow_order", "The components in datapath order: input side first, components that share most nets next to each other, with the nets "
                    "between each neighbouring pair and the pins on each component. Use it as the order of the stack or the rows in `arrange`.",
      stages=FP + CPn),
    T("check_rules", "Check every checkable principle of a stage against the layout: PASS / FAIL / WARN with the measured value and a fix hint. "
                     "For stage='placement' give the component.",
      {"stage": {"type": "string", "enum": ["floorplan", "placement", "routing"]}, "component": COMP}, ["stage"]),
    T("view_schematic", "Show a picture that came with the design: the device-level schematic with its layout labels (matched groups boxed, "
                        "critical nets thick, a notes panel), or for a hierarchical design the top-level block diagram (blocks, connections, "
                        "signal flow) or the sheet of one cell; for a block of a hierarchical design also the architecture of the whole design (where "
                        "the block sits, what its pins lead to). Without `cell`: the main picture. The answer lists the pictures there are.",
      {"cell": {"type": "string", "description": "cell name; 'top', 'architecture' or 'block_diagram' for the picture of the whole design; or the name of a paper figure from the list (optional)"}}, []),
    T("render", "Draw a PNG and show it. scope='floorplan': the component boxes with names and coordinates. scope='all': the real layout. "
                "scope=<component name>: the real layout of one component.",
      {"scope": {"type": "string", "description": "'floorplan', 'all', or a component name"}}, ["scope"]),
    # ------------------------------------------------------------------ verification
    T("run_drc", "Run DRC. scope = a component name (Magic, fast) or 'all' (whole layout). Returns every violation with rule id, rule text, "
                 "value, layer and location. tool='klayout' or 'both' adds the KLayout sign-off deck (whole layout only).",
      {"scope": {"type": "string", "description": "component name or 'all'"}, "tool": {"type": "string", "enum": ["magic", "klayout", "both"]}}, ["scope"]),
    T("run_lvs", "Extract the layout with Magic and compare it with the schematic (netgen). Also reports open nets (terminal islands), shorts and unlabelled pins.",
      stages=("routing", "verification")),
    T("extract", "Parasitic extraction (Magic): capacitance per net, coupling between nets, and the capacitance difference of each matched net pair.",
      stages=("routing", "verification")),
    T("simulate", "Post-layout simulation (ngspice) of the routed layout with the design's testbench: extracts the parasitic capacitances, "
                  "simulates the schematic and the extracted layout, and returns both sets of numbers, the change of each, and pass / fail "
                  "of every requirement target. Use it when LVS matches. Takes up to a minute.",
      stages=("routing", "verification")),
    T("score_layout", "Programmatic check of the routed layout by the placement scorer: matching of every matched group (centroid offset, "
                      "gradient, equal surroundings), protection (matched fingers with a neighbour or dummy on both sides, guard rings), "
                      "symmetry, sensitive-to-noisy separation, orientation, wells; each as a score from 0 to 100 with the worst groups "
                      "named. The groups are this design's matched groups and the labels given from outside. Use it in a review to "
                      "back a finding with a number. Takes up to a few minutes.",
      roles=(REVIEWER,), stages=("routing", "verification")),
    T("get_parasitics", "What the extracted layout puts on a net, both kinds of capacitance separately: to ground (substrate, supplies: it slows "
                        "the net) and coupling to other signals (it slows the net and carries their edges onto it), with the largest coupling "
                        "partners, the capacitance of the net's own devices, and the wire resistance (driver to load; supply pin to devices). "
                        "Without `net`: the critical nets (feedback loops, clocks, sensitive nets, matched pairs), worst first.",
      {"net": NET, "resistance": {"type": "boolean", "description": "also extract the wire resistance (slower); default true"}}, [],
      stages=("routing", "verification")),
    T("read_file", "Read a text file of this run or of the design folder, e.g. the extracted netlist. path: 'extracted' (C netlist), "
                   "'extracted_rc' (R+C netlist), 'schematic', or a path inside the run folder. grep: only lines that match this regular "
                   "expression (e.g. a net name). Returns at most `lines` lines (default 80, max 200) from line `start`.",
      {"path": S, "grep": S, "start": {"type": "integer"}, "lines": {"type": "integer"}}, ["path"]),
    # ------------------------------------------------------------------ floorplan / placement actions
    T("create_component", "Group devices into a component (e.g. a differential pair, a current mirror, a resistor chain, a capacitor array, "
                          "a PNP array). One component holds ONE device type: NMOS, PMOS, resistors, MIM capacitors or PNPs (MOS: same body net; "
                          "capacitors: same top-plate net and unit size). Starts with a plain trial array: sequential, no dummies, no ring.",
      {"name": {"type": "string", "description": "short name, e.g. DP, TAIL, LOAD, RZ, CC"}, "devices": {"type": "array", "items": S}}, ["name", "devices"],
      roles=(WORKER,), stages=FP, mutates=True),
    T("create_components", "Several create_component calls in one: groups = [{name, devices}, ...]. Use it for a block with many devices.",
      {"groups": {"type": "array", "items": {"type": "object", "properties": {"name": S, "devices": {"type": "array", "items": S}},
                                             "required": ["name", "devices"]}}}, ["groups"], roles=(WORKER,), stages=FP, mutates=True),
    T("setup_components", "For several components at once (all when `components` is omitted): make_array with one pattern, then add_tap. Gives "
                          "every component its real size in one call. pattern as in make_array (default common_centroid); dummies default true. "
                          "A capacitor or PNP component with more than 4 units becomes a near-square grid. Refine single components with "
                          "make_array afterwards.",
      {"components": {"type": "array", "items": S}, "pattern": S, "dummies": {"type": "boolean"}}, [], roles=(WORKER,), stages=FP, mutates=True),
    T("delete_component", "Remove a component (its devices become unassigned).", {"name": COMP}, ["name"], roles=(WORKER,), stages=FP, mutates=True),
    T("make_stages", "Build the STAGES of a ring oscillator, a divider or any chain of CMOS logic stages (inverter, delay cell, gate, latch). "
                     "One stage becomes ONE cell: its N devices in rows below its P devices, an N and a P device with the same gate "
                     "standing above each other on one shared poly line (no gate wiring at all), n-well and taps included. A stage "
                     "that cannot be drawn as one cell becomes two components <stage>_N and <stage>_P to stack in arrange. Arrange "
                     "the stages side by side in signal order; in the routing stage route_stages wires them with short straps.",
      {"stages": {"type": "array", "items": {"type": "object", "properties": {"name": S, "devices": {"type": "array", "items": S}},
                                             "required": ["name", "devices"]}},
       "cell": {"type": "boolean", "description": "false: always two stacked components instead of one cell (default true)"}},
      ["stages"], roles=(WORKER,), stages=FP, mutates=True),
    T("make_array", "Set the unit arrangement of a component and get its real size back. Units are MOS fingers, resistor stripes, unit "
                    "capacitors or PNP cells. Either choose a pattern: 'common_centroid' (A B B A, symmetric about the centre), 'center_ref' "
                    "(reference device in the middle; current mirrors), 'interdigitated' (A B A B), 'sequential' (A A B B); with n_rows and "
                    "dummies. For MOS and resistors n_rows is the number of rows per size (2 gives A B B A over B A A B). For capacitors and "
                    "PNPs n_rows > 1 builds a 2-D grid that is point-symmetric about its centre (e.g. 9 PNP cells with n_rows=3), and "
                    "dummies=true adds a dummy ring. Or pass rows explicitly: a list of rows from bottom to top, each a list of device names "
                    "and 'DUM', e.g. [['DUM','XM1','XM2','XM2','XM1','DUM']]. Each device must appear exactly as often as it has units. "
                    "uneven=true (unmatched capacitors only, with n_rows): rows of unequal length instead of padding the grid with dummy "
                    "units, e.g. 10 units in 3 rows = 4 + 3 + 3 (an L-shaped array). `shape_options` lists all shapes with their sizes.",
      {"component": COMP, "pattern": {"type": "string", "enum": ["common_centroid", "center_ref", "interdigitated", "sequential", "mirror"]},
       "n_rows": I, "dummies": B, "uneven": B, "rows": {"type": "array", "items": {"type": "array", "items": S}}}, ["component"],
      roles=(WORKER,), stages=("floorplan", "placement", "compaction"), mutates=True),
    T("add_dummy", "Add dummy units (DUM) at the row ends of a component; a capacitor or PNP grid gets a full dummy ring. "
                   "side: 'both' (default), 'left' or 'right'.",
      {"component": COMP, "side": {"type": "string", "enum": ["both", "left", "right"]}}, ["component"],
      roles=(WORKER,), stages=("floorplan", "placement"), mutates=True),
    T("add_tap", "Add the tap ring a component needs: NMOS, resistors and capacitors a p+ substrate ring on ground; PMOS an n+ well-tap ring "
                 "in its n-well on its body net. PNP cells have their own rings and need none.",
      {"component": COMP}, ["component"], roles=(WORKER,), stages=("floorplan", "placement"), mutates=True),
    T("add_guard_ring", "Add a ring around a component (inner to outer). type 'p': p+ substrate ring; 'n': n+ well-tap ring (PMOS, first ring); "
                        "'nw': outer n-well guard ring around an NMOS component (after its p ring). net: the supply it is tied to.",
      {"component": COMP, "type": {"type": "string", "enum": ["p", "n", "nw"]}, "net": NET}, ["component", "type", "net"],
      roles=(WORKER,), stages=("floorplan", "placement"), mutates=True),
    T("set_style", "Choose how a transistor component's rows are drawn (a trade between area, wire length on its nets, and how it is routed). "
                   "tracks: 'over' (default) = the source / drain tracks lie on metal 2 over the diffusion, each along the whole row, so there "
                   "are no risers and no track rows below (as many nets as the finger width holds: 1 from 0.32 um, 2 from 0.82 um, 3 from "
                   "1.32 um; the others get a row below); 'one_per_net' = every net in its own track row below / above the diffusion and no "
                   "metal 2 over the devices; 'packed' = as one_per_net, but two nets whose strips stand apart share a row (each is then "
                   "reached from its own side only). "
                   "supply: 'ring' (default) = source / drain strips and dummy gates on the ring's net run straight into the tap ring, no track; "
                   "'track' = the supply keeps a metal-2 track tied to the ring at both ends (for a device with a large supply current). "
                   "ring_gap: 'tight' (default, 0.30 um between the array and its tap ring) or 'wide' (0.45 um). "
                   "rows (components of 2 or more rows): 'mirrored' (default) = rows in pairs, the upper one upside down, so both rows' gates "
                   "face one channel between them and both source / drain sides face the ring: a gate net shared by the fingers above "
                   "each other has ONE track for both rows (already joined, nothing to route), a matched pair in ABBA over BAAB keeps a "
                   "track per row with each net once near and once far, and both rows send the ring's net straight into the ring; "
                   "'stacked' = every row upright with its own gate tracks. "
                   "vias: 'double' (default) = a track over the diffusion is 0.6 um wide with two via1 cuts on every strip where the finger "
                   "width allows (no single via in a current path; a little more metal over the devices); 'single' = 0.3 um, one cut. "
                   "build: 'array' (default) = all of the above. 'grid' = the rows on a 0.46 um grid with shared diffusion and a tap strip "
                   "between the rows, and EVERY net of the component wired inside it on metal 1 / metal 2, over the devices: rows of "
                   "one component that belong together (a differential pair above its tail and bias devices, a mirror below its "
                   "cascodes: put them in ONE component, a row each, the row on the supply next to its rail) are joined without any "
                   "column, and each net shows one pin bar on metal 2. Smaller, and less wire capacitance on the nets inside (measured on "
                   "a pair with its tail: 97 um2 instead of 106 um2 plus columns, unity-gain frequency -7 % instead of -11 %). Use rows "
                   "of two-finger units with the sources outside (A A B B B B A A, not A B B A A B B A): every drain is then shared "
                   "by two fingers of its own device. Its tap ring is the outer tap strips closed at both sides; the other keys do not apply. "
                   "Returns the new size and tracks; shape_options lists the size of every style without changing anything.",
      {"component": COMP, "supply": {"type": "string", "enum": ["ring", "track"]}, "tracks": {"type": "string", "enum": ["over", "one_per_net", "packed"]},
       "ring_gap": {"type": "string", "enum": ["tight", "wide"]}, "rows": {"type": "string", "enum": ["mirrored", "stacked"]},
       "vias": {"type": "string", "enum": ["double", "single"]}, "build": {"type": "string", "enum": ["array", "grid"]}}, ["component"],
      roles=(WORKER,), stages=("floorplan", "placement"), mutates=True),
    T("remove_guard_ring", "Remove the outermost ring of a component.", {"component": COMP}, ["component"],
      roles=(WORKER,), stages=("floorplan", "placement"), mutates=True),
    T("set_box", "Place a component: lower-left corner (x, y) in um. Without w and h the box is exactly the trial size (recommended). "
                 "Refused if it overlaps another box or is closer than the required clearance.",
      {"component": COMP, "x": N, "y": N, "w": N, "h": N}, ["component", "x", "y"], roles=(WORKER,), stages=FP, mutates=True),
    T("arrange", "Place ALL components in one step. rows: list of rows from BOTTOM to TOP; each row is a list of items from left to right. An "
                 "item is a component name, or a list of component names = a vertical stack (bottom to top) standing in that row. Every row is "
                 "centred on the common axis, the required clearances are kept (items side by side that share nets get a small routing "
                 "channel), and the layout starts at (0, 0). Examples: a vertical stack [['TAIL'], ['DP'], ['LOAD']]; a stack of the matched "
                 "components with a big block beside it [[['TAIL', 'DP', 'LOAD'], 'CAP']]; two side by side under one [['A', 'B'], ['C']]. "
                 "gap: extra spacing in um (default 0.3). Returns the floorplan numbers and the rules that still fail.",
      {"rows": {"type": "array", "items": {"type": "array", "items": {}}}, "gap": N}, ["rows"], roles=(WORKER,), stages=FP + CPn, mutates=True),
    T("arrange_options", "Search for compact arrangements. Tries the components in several orders (signal flow, NMOS below PMOS, tall first), "
                         "cut into rows in every way, with short neighbours stacked, and returns the smallest ones measured with the floorplan "
                         "rules: rows, width, height, area, utilization, the hard rules that still fail, and the `arrange` call that applies "
                         "each. It also tries other shapes of the components (number of rows) so that neighbours get the same height. Without `apply` "
                         "nothing is changed; apply=<n> puts option n in place. Use it when the floorplan is loose (FP-04) or before the first arrange.",
      {"max_options": I, "apply": {"type": "integer", "description": "number of the option to put in place (its shapes and its rows)"},
       "shapes": {"type": "boolean", "description": "also try other shapes of the components (default true)"}, "gap": N}, [],
      roles=(WORKER,), stages=FP + CPn, mutates=True),
    T("align", "Move components so that their centres share one axis. axis='x': same centre x (a vertical symmetry axis; use it for a vertical stack). "
               "axis='y': same centre y (a row). at: the axis coordinate (default: centre of the widest / tallest of them).",
      {"components": {"type": "array", "items": S}, "axis": {"type": "string", "enum": ["x", "y"]}, "at": N}, ["components", "axis"],
      roles=(WORKER,), stages=FP + CPn, mutates=True),
    # ------------------------------------------------------------------ single moves after the placement (compaction, and routing rounds that allow them)
    T("move_options", "Moves of SINGLE components, each measured before anything is changed. goal='area' (default): moves that make the "
                      "outline smaller: a component at the edge of the outline is put into free room inside it, a resistor or capacitor "
                      "component also in another shape (they are the flexible pieces; transistor components keep the shape their placement "
                      "gave them). goal='wire': moves that bring the components of long nets together without a larger outline (a component "
                      "to free room near its partners, or to another slot of the row it stands in); nets = "
                      "the nets to shorten (default: the routed nets that are long because their components stand apart). An option is one "
                      "move or a chain of moves, with the outline, area, utilization, estimated wire length and the hard floorplan rules after "
                      "it; a move that would make a rule fail that passes now is not offered. Without `apply` nothing is changed; apply=<n> "
                      "puts option n in place. In the routing stage the wires of the nets on a moved component (and wires that cross its new "
                      "place) are removed and listed: route those nets again (auto_route(nets=[...])). Current straps and the components "
                      "under them never move.",
      {"goal": {"type": "string", "enum": ["area", "wire"]}, "nets": {"type": "array", "items": NET}, "max_options": I,
       "apply": {"type": "integer", "description": "number of the option to put in place"}}, [],
      roles=(WORKER,), stages=CPn + RT, mutates=True),
    T("move_component", "Move ONE component to a new lower-left corner (x, y) in um; its layout and shape stay. Refused if it would overlap "
                        "another component or come closer than the required clearance. Before routing the whole layout is then moved back "
                        "to the origin. In the routing stage the wires of its nets and the wires that cross its new place are removed and "
                        "listed: route those nets again. `move_options` lists moves with their measured gain.",
      {"component": COMP, "x": N, "y": N}, ["component", "x", "y"], roles=(WORKER,), stages=CPn + RT, mutates=True),
    T("place", "Position and orient the device array inside its fixed box. x, y: lower-left of the array in um (omit both to centre it). "
               "orient: R0, MY (mirror left-right), MX (flip the row order), R180.",
      {"component": COMP, "x": N, "y": N, "orient": {"type": "string", "enum": list(ORIENTS)}}, ["component"],
      roles=(WORKER,), stages=PLc, mutates=True),
    T("resize_box", "Change the size of a fixed box during placement (only if the new box keeps the clearances). Logged as a floorplan change.",
      {"component": COMP, "w": N, "h": N}, ["component", "w", "h"], roles=(WORKER,), stages=PLc, mutates=True),
    # ------------------------------------------------------------------ routing actions
    T("route", "Draw a Manhattan wire of one net. layer: met2, met3 or met4. path: list of [x, y] points in um (centre line). width in um "
               "(default 0.30 on met2, 0.40 on met3/met4). Checked before it is drawn: refused if it would short to or crowd another net, with the "
               "nearest free position in the answer. Vias are placed automatically wherever the wire crosses the same net on the next layer, and "
               "a vertical met3 wire automatically pulls the net's met2 tracks (within its y-range) out to it. The answer lists what got connected.",
      {"net": NET, "layer": {"type": "string", "enum": ["met2", "met3", "met4"]},
       "path": {"type": "array", "items": {"type": "array", "items": N}, "description": "[[x0, y0], [x1, y1], ...]"}, "width": N},
      ["net", "layer", "path"], roles=(WORKER,), stages=RT, mutates=True),
    T("auto_route", "Route nets automatically: one vertical met3 column per net, placed as near to the net's own tracks as possible (between "
                    "components, over resistors and unmatched devices, over the matched component the net itself belongs to when the matched "
                    "devices are covered equally (the two nets of a matched pair as mirrored columns), or in the side channel; never over "
                    "matched devices of other nets, and a clocked / noisy column stays 1 um from sensitive ones), and every met2 "
                    "track of the net is extended to it (a met4 jumper where another track is in the way). nets: which nets, in "
                    "order: the FIRST net chooses its column first (shortest wires), so list the critical nets first. Omit nets to "
                    "route every net that is still open (matched pairs and sensitive nets first, supplies last). Pin nets get their pin label and, in a block of a larger design, a column over the "
                    "full height of the block; a pin that such a column would load too much gets a short column over its own terminals, "
                    "and its met3 track up to the block edge is kept free for the top level (reported as short_pin_column). Nets that are already connected are skipped. Check the result: a net can stay "
                    "open if a track is boxed in; route that one by hand. Routes made here can be removed with delete_route / clear_routes.",
      {"nets": {"type": "array", "items": S, "description": "net names in priority order (optional)"},
       "side": {"type": "string", "enum": ["right", "left"]},
       "symmetric": {"type": "boolean", "description": "default true in a design with matched net pairs: the two nets of a pair get columns that are "
                     "mirror images about the axis of the components, and a net that is its own mirror image (clock, tail, supply) gets a twin "
                     "column on the other side. The answer lists `mirrored_pairs` and `not_mirrored`. false: columns wherever the wires are shortest"},
       "widths": {"type": "object", "description": "optional {net: width in um}; default 0.4, supplies 0.6"},
       "interior": {"type": "boolean", "description": "default true: a column is put where the net's own tracks are, also over resistors and "
                                                      "unmatched devices and over its own matched component with equal cover (never over matched devices of other "
                                                      "nets), so the wires are short. false: side channel only"}},
      [], roles=(WORKER,), stages=RT, mutates=True),
    T("strap_net", "For a net that carries LOAD CURRENT (tens of mA or more: the input and the output of a pass device, an output stage, a "
                   "power switch). A thin column cannot carry it: 1 um of met3 is about 0.05 ohm per um of length, so 100 um of it drop "
                   "1 V at 200 mA. This tool draws the current path of ONE net over ONE component: wide stripes across the component at "
                   "right angles to its tracks, on met3 and met4 on top of each other, each joined to every track of the net by via "
                   "arrays; one wide trunk along the chosen side of the component that joins the stripes; and the pin label on the trunk. "
                   "The two current nets of a device get OPPOSITE sides: their stripes then alternate across "
                   "the device and never cross. Call it FIRST in the routing stage, before auto_route or any route of these nets; the "
                   "other terminals of the net are then routed to it as usual (a thin sense wire to the trunk at the pin). Returns the "
                   "stripes drawn, the via cuts, and the estimated resistance; check_rules('routing') measures the real one (RT-24).",
      {"net": NET, "component": S,
       "side": {"type": "string", "enum": ["top", "bottom"], "description": "where the trunk and the pin go. Omit it: the side that faces the "
                                                                              "net's other components is taken (strap the OUTPUT net first: "
                                                                              "its divider must sit near its pin), the next net gets the other side"},
       "stripes": {"type": "integer", "description": "how many stripes (default: every second slot that fits, the other slots stay free for the other current net)"},
       "width": {"type": "number", "description": "stripe width in um (default 5)"},
       "trunk": {"type": "number", "description": "trunk width in um (default 8)"},
       "pin": {"type": "boolean", "description": "default true: the net's pin label goes on the trunk"}},
      ["net", "component"], roles=(WORKER,), stages=RT, mutates=True),
    T("sense_wire", "For a net that has current straps (strap_net): connect ONE other component on the net (the feedback divider, a "
                    "compensation capacitor, the supply of the amplifier) by its own thin wire to the trunk AT THE PIN. Along a strap "
                    "the load current drops millivolts; a divider that taps the strap at the far end regulates that point and the pin is "
                    "lower by the drop (Kelvin connection, supply star). Call it after strap_net, once per component, before auto_route. "
                    "A component already joined to the net elsewhere must be freed first (delete_route of that wire).",
      {"net": NET, "component": S}, ["net", "component"], roles=(WORKER,), stages=RT, mutates=True),
    T("match_length", "Make the two nets of a matched pair equal in total wire length (rule RT-05). Both nets must already be routed. The engine "
                      "lengthens the met3 column of the shorter net by the difference (a stub at its free end) and returns the new lengths.",
      {"net_a": NET, "net_b": NET}, ["net_a", "net_b"], roles=(WORKER,), stages=RT, mutates=True),
    T("trim_wires", "Cut every wire back to its last connection (via, pin, wire of the same net, device track) and remove wires and vias "
                    "that lead nowhere. A wire that runs on past its last connection is only load: it adds capacitance, blocks tracks and "
                    "can make the layout larger (rule RT-23, hard). Open nets are not touched. The stubs of match_length / match_capacitance "
                    "stay unless the wire they stand on was cut; pairs that were equal before are matched again. Returns what was removed. "
                    "The flow runs it when you finish the stage; call it yourself to see the result first.",
      {"net": {"type": "string", "description": "only this net (default: all nets)"}}, [], roles=(WORKER,), stages=RT, mutates=True),
    T("complete_routing", "The engine's last-resort router, for what auto_route and your own wires left undone. It (1) joins the pieces of every "
                          "open net by a shortest path on met2 / met3 / met4 around everything in the way (vias included), (2) labels pins "
                          "that have no label, and (3) in a block of a larger design gives every pin its met3 column from the bottom to the "
                          "top edge (RT-17). It adds wires only; nothing of yours is moved, and what would add a DRC error is taken back. "
                          "Use it when a net stays open after auto_route and one or two tries by hand: it is faster than searching for a "
                          "free track yourself. Returns what was closed and what still is not. The flow runs it when you finish the stage.",
      {"net": {"type": "string", "description": "only this net (default: every open net and every pin)"}}, [], roles=(WORKER,), stages=RT, mutates=True),
    T("match_capacitance", "Make the two nets of a matched pair equal in EXTRACTED capacitance. Use it after match_length when the lengths are "
                           "equal but `extract` still shows a difference (one net has more neighbours or more diffusion). The engine lengthens "
                           "a met3 column of the lighter net in two steps, measuring the capacitance per um after the first, and returns the "
                           "capacitances before and after. It cannot shorten: route the pair alike first.",
      {"net_a": NET, "net_b": NET}, ["net_a", "net_b"], roles=(WORKER,), stages=RT, mutates=True),
    T("match_coupling", "Make the two nets of a matched pair couple EQUALLY to a clocked or noisy net (rule RT-21), by measurement. Both nets get "
                        "the same short met2 finger from their column to the nearest column of the aggressor; the finger of the net that couples "
                        "less lies under that column for longer, sized from the extraction until the two couplings agree (default to 0.01 fF). "
                        "Use it after the pair is routed as mirror images and RT-21 still shows a difference: on the regeneration nodes of a "
                        "latch 0.1 fF of clock coupling on one side is several mV of offset. aggressor: one net; omitted: every clocked / noisy net.",
      {"net_a": NET, "net_b": NET, "aggressor": NET, "tolerance_fF": N}, ["net_a", "net_b"], roles=(WORKER,), stages=RT, mutates=True),
    T("null_offset", "Cancel the systematic input offset that is LEFT on a layout whose matched pairs are already mirror images (a few mV): both "
                     "nets of a pair get the same met2 finger to the nearest column of a clocked net, and the leg of one finger under that column "
                     "is sized against the offset the design's own bench measures on the extracted layout, until it is under 0.1 mV. Needs an "
                     "LVS-clean, fully routed layout and a bench that measures an offset (comparators). Omit the nets: the pair on the "
                     "regeneration loop is taken. It cannot repair a layout whose halves differ by design (unequal rows, one-sided columns): "
                     "the bench then cannot measure the offset at all; make the halves alike first (pattern 'mirror', auto_route).",
      {"net_a": NET, "net_b": NET, "aggressor": NET, "tolerance": N}, [], roles=(WORKER,), stages=RT, mutates=True),
    T("add_via", "Add a via at (x, y) between two adjacent layers ('from', 'to': met2/met3 or met3/met4). Both layers must already have metal of the same net there.",
      {"x": N, "y": N, "from": S, "to": S}, ["x", "y", "from", "to"], roles=(WORKER,), stages=RT, mutates=True),
    T("route_stages", "Wire the stages made with make_stages, shortest first: for every net one short met3 strap inside each stage (it "
                      "joins the net's tracks of the N and the P component), then met4 links between the straps of neighbouring stages and "
                      "to the other components on the net (capacitors, buffers). Call it FIRST in the routing stage, before auto_route "
                      "or any route: the nets of the feedback loop then get the shortest wires. Nets it cannot finish are listed; "
                      "auto_route or route completes them. nets: only these nets (default: every net that touches a stage, supplies "
                      "and pins excepted).",
      {"nets": {"type": "array", "items": NET}}, [], roles=(WORKER,), stages=RT, mutates=True),
    T("pull_in_wires", "Take wires that lie OUTSIDE the outline of the components back inside. A net that was taken around the whole cell (a run "
                       "below or above all components to a column on the far side) makes the cell larger and the net long. For every such net "
                       "the engine removes the routes with the outside pieces and joins the net again by the shortest free path on met2 / met3 / "
                       "met4; a net it cannot join again inside, or whose new wires add a DRC error or reach as far out as before, is put back "
                       "exactly as it was, so no net is ever left open. Without arguments: the bands below and above the components, and a band "
                       "beside them when it costs 5 % of the area or more. net: "
                       "only this net, on any side (a column in the side channel is normal; name its net only if you want that column inside). "
                       "Current straps stay. Returns per net what was removed, how it was joined, and the outline before and after.",
      {"net": NET}, [], roles=(WORKER,), stages=RT, mutates=True),
    T("shorten_nets", "Route LONG nets again by the shortest way. A net whose wire is much longer than the distance between its terminals "
                      "(it was taken to a column in a far channel and back) is taken out and joined again by the shortest free path on met2 / "
                      "met3 / met4. The path may run over resistors, unmatched devices and (on met2) capacitors, and over the matched "
                      "component the net itself belongs to when it covers the matched devices equally; never over a matched component of "
                      "other nets, and a clocked / noisy net is kept off components that carry sensitive nets. A net is put back exactly as "
                      "it was unless it is connected again, at least a tenth shorter, keeps its pin, meets RT-06 and adds no DRC error. "
                      "Without arguments: the nets with the largest detours (supplies and current straps stay). net: only this net. Returns "
                      "per net the length before and after. Matched pairs that were routed again: match_length afterwards.",
      {"net": NET}, [], roles=(WORKER,), stages=RT, mutates=True),
    T("widen_net", "Give the wires of ONE routed net another width, in place. Wider metal lowers the wire resistance (a supply or ground that "
                   "reaches its devices through tens of ohms, a net that carries DC current, a bias line with an IR drop); narrower metal "
                   "lowers the capacitance of a fast net. Every route of the net is redrawn on the same centre line with the new width, "
                   "vias included; a route that would then crowd another net stays as it was (the answer lists which and why), so the net "
                   "is never left open. The width is remembered: when the engine routes this net again (complete_routing, pull_in_wires, "
                   "shorten_nets) it uses it. Current straps (strap_net) are not touched; for tens of mA use strap_net, not this. "
                   "width in um, 0.3 .. 2.0.",
      {"net": NET, "width": N}, ["net", "width"], roles=(WORKER,), stages=RT, mutates=True),
    T("delete_route", "Remove one route (all its wires and vias) by its id, e.g. 'R12'.", {"route_id": S}, ["route_id"], roles=(WORKER,), stages=RT, mutates=True),
    T("clear_routes", "Remove all routing of one net, or of ALL nets when `net` is omitted (one call instead of one per net). The wide current "
                      "straps made by strap_net stay unless straps=true.",
      {"net": NET, "straps": {"type": "boolean", "description": "also remove the straps made by strap_net (default false)"}}, [],
      roles=(WORKER,), stages=RT, mutates=True),
    T("add_pin", "Label a pin: a point (x, y) on an existing wire of that net on the given layer (met3 or met4, at the layout edge).",
      {"net": NET, "layer": {"type": "string", "enum": ["met2", "met3", "met4"]}, "x": N, "y": N}, ["net", "layer", "x", "y"],
      roles=(WORKER,), stages=RT, mutates=True),
]
SPEC_BY_NAME = {t["name"]: t for t in SPECS}


MOVE_TOOLS = ("move_options", "move_component")


def openai_tools(role, stage, extra=(), moves=False):
    """The tools of a role in a stage. The move tools belong to the compaction step; in the routing stage they are offered only
    in a round that allows placement moves (moves=True, with Toolbox.moves_allowed)."""
    out = []
    for t in SPECS:
        if stage == "routing" and t["name"] in MOVE_TOOLS and not moves:
            continue
        if role in t["roles"] and stage in t["stages"]:
            out.append({"type": "function", "function": {"name": t["name"], "description": t["description"], "parameters": t["parameters"]}})
    return out + list(extra)


STRUCTURE_KINDS = ("architecture", "block_diagram", "paper_figure")


def view_picture(imgs, cell=None):
    """The answer of `view_schematic` in both flows. `cell`: a cell name (its sheet), 'top' / nothing (the main picture: the
    architecture drawing, else the block diagram, else the first sheet), a kind ('architecture', 'block_diagram') or the name of a
    paper figure as listed under "available"."""
    if not imgs:
        return {"available": [], "note": "no picture came with this design: use read_schematic (the netlist) and get_requirements"}
    main = next((i for k_ in STRUCTURE_KINDS[:2] for i in imgs if i["kind"] == k_), None) or imgs[0]
    pick, c = None, (str(cell).strip() if cell else "")
    if c and c.lower() != "top":
        pick = next((i for i in imgs if i["kind"] == "schematic" and i.get("cell") == c), None) \
            or next((i for i in imgs if c in (i["kind"], i.get("figure"), i.get("file"), os.path.splitext(i.get("file", ""))[0])), None) \
            or next((i for i in imgs if i.get("cell") == c), None)
        if pick is None:
            raise EngineError(f"no picture '{cell}'. Sheets of cells: {sorted({i.get('cell') for i in imgs if i['kind'] == 'schematic'})}; "
                              f"pictures of the whole design: {[i.get('figure') or i['kind'] for i in imgs if i['kind'] in STRUCTURE_KINDS]}")
    pick = pick or main
    out = {"image": pick["path"], "title": pick.get("title"), "how_to_read": pick.get("how_to_read"),
           "available": [{"cell": i.get("cell"), "kind": i["kind"], **({"name": i.get("figure") or i["kind"]} if i["kind"] in STRUCTURE_KINDS else {}),
                          "title": i.get("title")} for i in imgs],
           "note": "the picture shows structure and layout labels; the netlist (read_schematic) stays authoritative for sizes and connections"}
    for k_ in ("boxes", "this_block_is_in", "signal_flow"):
        if pick.get(k_):
            out[k_] = pick[k_]
    return out


class Toolbox:
    def __init__(self, design, store, engine, run_dir, log=None, lock=None):
        self.D, self.store, self.eng, self.run_dir = design, store, engine, run_dir
        # every tool call runs under this lock, so several agents can share one layout state: a call sees a consistent
        # state and its check-then-change (or its rollback) is atomic. The LLM calls, which take the time, run outside it.
        self.lock = lock or threading.RLock()
        self.img_dir = os.path.join(run_dir, "images")
        os.makedirs(self.img_dir, exist_ok=True)
        self.stage = "analysis"
        self.current_component = None
        self.log = log
        self.calls = []                                   # (role, stage, tool, ok) for statistics
        self._cache = {}
        self._img_n = 0
        self._sim_sch = None
        self.D_path = os.path.join(design.d.get("_dir", ""), "design.json")
        self.arrangements = set()
        # arrange_options: the answers of its search by content (see _arrange_cached). arrange_cache = a folder shared with the
        # other workers of the run (workflow.Run sets it), None = this toolbox only
        self.arrange_cache, self._arrange_mem = None, {}
        self.arrange_stats = {"searched": 0, "reused": 0, "waited": 0, "seconds_searching": 0.0, "seconds_saved": 0.0}

    @property
    def s(self):
        return self.store.s

    def child(self, component):
        """The toolbox of one agent that places `component` while other agents place other components. Same design,
        state, engine and lock; its own stage pointer, call history, caches and transcript; it can change only its component."""
        tb = Toolbox(self.D, self.store, self.eng, self.run_dir, self.log.child(component) if self.log else None, self.lock)
        tb.stage, tb.current_component = "placement", component
        tb.parallel = True
        tb._img_tag = component + "_"
        return tb

    # ------------------------------------------------------------------ dispatch
    def call(self, role, name, args, call_id=None):
        with self.lock:
            res = self._call(role, name, args)
            if res.get("ok") and self.stage == "routing" and (SPEC_BY_NAME.get(name) or {}).get("mutates"):
                try:
                    self._track_routing(name, args, res)
                except Exception as e:
                    if self.log:
                        self.log.event("track_routing_error", error=repr(e)[:200])
            if C.TRACE and call_id and res.get("ok") and (SPEC_BY_NAME.get(name) or {}).get("mutates"):
                self._trace(role, name, args, call_id)
            return res

    # ------------------------------------------------------------------ routing: the best state so far, and going in circles
    def routing_score(self):
        """(nets still open, pins still missing): what has to be zero before LVS can pass. Cheap, so it is taken after every change."""
        con = self.eng.connectivity()
        have = {q["net"] for q in self.s["pins"]}
        return (sum(1 for v in con.values() if not v["connected"]), sum(1 for p in self.D.pins if p not in have))

    def new_episode(self):
        """Start of a worker's episode in any stage: the counters of the guards against going in circles start at zero (they must
        not carry over from the round before), and in routing the state as it is counts as the best so far."""
        self._arr_best, self._arr_since, self.no_progress = None, 0, None
        self._mv_refused = {}
        if self.stage == "routing":
            self.new_routing_episode()

    def new_routing_episode(self):
        """Start of a worker's routing episode: the counters of this episode start at zero, the state as it is counts as the best so far."""
        self._rt_clears, self._rt_best, self.no_progress = {}, None, None
        self._rt_checked = None
        if self.stage == "routing":
            self._rt_best = (self.routing_score(), self._routing_state())

    def _routing_state(self):
        return json.loads(json.dumps({k: self.s.get(k) for k in ("wires", "vias", "pins", "strap_n", "strap_nb", "next_id")}))

    def _put_routing_state(self, state):
        """Put a saved routing state (_routing_state) back. A key the layout did not have then is removed again, not set to None."""
        for k, v in state.items():
            if v is None:
                self.s.pop(k, None)
            else:
                self.s[k] = json.loads(json.dumps(v))
        self.store.version += 1

    def _track_routing(self, name, args, res):
        sc = self.routing_score()
        best = getattr(self, "_rt_best", None)
        if best is None or sc <= best[0]:                    # as good as the best so far: the later state is kept (it holds the agent's refinements)
            self._rt_best = (sc, self._routing_state())
        if name == "clear_routes":
            net = (args or {}).get("net") or "*"
            cl = getattr(self, "_rt_clears", None)
            if cl is None:
                cl = self._rt_clears = {}
            cl[net] = cl.get(net, 0) + 1
            n = cl[net]
            if n >= 3:
                res["note"] = (f"You have now cleared {'all nets' if net == '*' else 'net ' + net} {n} times in this episode. Clearing a net also "
                               "removes its pin. Routing it again the same way gives the same result: keep the wires, and change only what a rule "
                               "names (match_length or match_capacitance for a matched pair, delete_route for one segment).")
            if n >= 5:
                self.no_progress = (f"{'all nets were' if net == '*' else 'net ' + net + ' was'} cleared and routed again {n} times without a better result; "
                                    "the episode ends here on the best routing it reached")

    def _inside_error(self, name, e):
        """A tool failed with an error of the program itself (not a refusal with advice). The third time one tool fails the same
        way it is a fault of the engine, not of the agent: calling it again cannot help, so the episode is ended and the fault
        is logged with its place in the code (event engine_fault). Seen 2026-11-28: list_devices failed 60 times in a row and
        the worker spent the whole analysis and floorplan stages on it."""
        import traceback
        n = self.__dict__.setdefault("_inside_errors", {})
        key = (name, f"{type(e).__name__}: {e}"[:200])
        n[key] = n.get(key, 0) + 1
        if n[key] == 3:
            if self.log:
                self.log.event("engine_fault", tool=name, stage=self.stage, error=repr(e)[:300], times=3, traceback=traceback.format_exc()[-1500:])
            self.engine_fault = f"{name} failed three times with the same internal error ({key[1]})"
            self.no_progress = (f"{name} fails inside the engine ({key[1]}); calling it again cannot help. The episode ends here; "
                                "the fault is logged for the developers.")

    def restore_best_checked(self, hard_now):
        """After a worker's routing episode whose layout fails more hard rules than a layout the same episode had checked before
        (check_rules): put that checked layout back. Seen 2026-11-28 on a block of a DAC: auto_route gave a layout that passed
        every hard rule, the worker then cleared and re-drew nets for 40 calls to improve a warning, lost the full-height pin
        columns and ended with a clean layout that the top level could not use. Returns what was done, or None."""
        best = getattr(self, "_rt_checked", None)
        if self.stage != "routing" or best is None or best[0][0] >= hard_now:
            return None
        with self.lock:
            self._put_routing_state(best[1])
        return {"restored": True, "hard_failures_of_the_restored_layout": best[2], "hard_failures_before": hard_now}

    def restore_best_routing(self):
        """After a worker's routing episode: if the layout is now worse than it was at its best in this episode (more open nets or
        missing pins, e.g. the step limit fell just after a clear_routes), put that best state back. Returns what was done, or None."""
        best = getattr(self, "_rt_best", None)
        if self.stage != "routing" or best is None:
            return None
        now = self.routing_score()
        if now <= best[0]:
            return None
        with self.lock:
            self._put_routing_state(best[1])
        return {"restored": True, "open_nets_and_missing_pins_now": list(best[0]), "it_was": list(now)}

    def _trace(self, role, name, args, call_id):
        """A picture of the layout right after a call that changed it (C.TRACE): the floorplan diagram in the floorplan stage, the
        component being placed in the placement stage, the whole layout in routing. Never fails the call."""
        try:
            d = os.path.join(self.run_dir, "trace")
            os.makedirs(d, exist_ok=True)
            path = os.path.join(d, f"{int(time.time() * 1000)}_{self.stage}_{name}.png")
            if self.stage in ("floorplan", "compaction"):
                from .render import render_floorplan
                render_floorplan(self.eng, path)
                what = "floorplan"
            elif self.stage == "placement":
                what = (args or {}).get("component") or self.current_component
                if not what or not self.s["components"].get(what, {}).get("box"):
                    return
                self.eng.render_gds(path, what, maxpx=1100)
            else:
                what = "all"
                self.eng.render_gds(path, "all", maxpx=1400)
            with open(os.path.join(d, "index.jsonl"), "a") as f:
                f.write(json.dumps({"call_id": call_id, "role": role, "stage": self.stage, "tool": name, "shows": what, "image": path}) + "\n")
        except Exception as e:
            if self.log:
                self.log.event("trace_error", tool=name, error=repr(e)[:200])

    def _call(self, role, name, args):
        t0 = time.time()
        spec = SPEC_BY_NAME.get(name)
        if spec is None:
            res = {"ok": False, "error": f"unknown tool '{name}'"}
        elif (REVIEWER if role == DEBUGGER else role) not in spec["roles"]:
            res = {"ok": False, "error": f"the {role} cannot call {name}: the reviewer only judges and never edits the layout"}
        elif self.stage not in spec["stages"]:
            res = {"ok": False, "error": f"{name} is not available in the {self.stage} stage (it belongs to: {', '.join(spec['stages'])})"}
        else:
            miss = [k for k in spec["parameters"]["required"] if k not in (args or {})]
            if miss:
                res = {"ok": False, "error": f"missing argument(s) {miss} for {name}"}
            else:
                if spec["mutates"]:
                    self.store.checkpoint()
                try:
                    res = getattr(self, "t_" + name)(**{k.replace("from", "frm") if k == "from" else k: v for k, v in args.items()})
                    res = {"ok": True, **res}
                    if spec["mutates"]:
                        self.store.commit({"tool": name, "args": args, "role": role})
                        self.store._undo.pop()
                except EngineError as e:
                    if spec["mutates"]:
                        self.store.rollback_last()
                    res = {"ok": False, "error": str(e)}
                except TypeError as e:
                    if spec["mutates"]:
                        self.store.rollback_last()
                    res = {"ok": False, "error": f"bad arguments for {name}: {e}"}
                except (KeyError, ValueError) as e:
                    if spec["mutates"]:
                        self.store.rollback_last()
                    res = {"ok": False, "error": f"{type(e).__name__}: {e}"}
                    self._inside_error(name, e)
                except Exception as e:                    # any other failure inside a tool (a file a tool expected is missing, an external
                    import traceback                      # program failed, ...): the agent gets an error and goes on; the stage is not lost
                    if spec["mutates"]:
                        self.store.rollback_last()
                    res = {"ok": False, "error": f"{name} failed inside the tool ({type(e).__name__}: {e}). The layout is unchanged; "
                                                 "go on with another tool, or call this one again later."}
                    if self.log:
                        self.log.event("tool_exception", tool=name, stage=self.stage, error=repr(e), traceback=traceback.format_exc()[-1500:])
                    self._inside_error(name, e)
        streak = 1
        for c in reversed(self.calls):
            if c["tool"] != name or c["role"] != role:
                break
            streak += 1
        if name == "set_box" and streak >= 6 and streak % 3 == 0:
            res["note"] = (f"{streak} set_box calls in a row. Stop moving boxes by hand: call check_rules('floorplan') to see what fails, change a "
                           "component's shape with make_array (n_rows), or place everything at once with arrange(rows=[[...], [...]]).")
        dt = round(time.time() - t0, 3)
        self.calls.append({"role": role, "stage": self.stage, "tool": name, "ok": bool(res.get("ok")), "dt": dt})
        if self.log:
            self.log.tool(role, self.stage, name, args, res, dt)
        return res

    def extraction(self, rc=False):
        """The extraction of the current layout version. Both kinds write into the same work folder, so a C-only extraction is
        never run after an R+C one (it would remove the R+C netlist that earlier results point to): the R+C result serves both."""
        if rc or ("extract_rc", self.store.version) in self._cache:
            return self.cached("extract_rc", lambda: self.eng.extract(rc=True))
        return self.cached("extract", lambda: self.eng.extract(rc=False))

    def cached(self, key, fn):
        k = (key, self.store.version)
        if k not in self._cache:
            self._cache = {kk: v for kk, v in self._cache.items() if kk[1] == self.store.version}
            self._cache[k] = fn()
        return self._cache[k]

    def _comp(self, name):
        if name not in self.s["components"]:
            raise EngineError(f"no component '{name}'. Components: {sorted(self.s['components'])}")
        return self.s["components"][name]

    def _editable(self, name):
        comp = self._comp(name)
        if self.stage == "placement" and self.current_component and name != self.current_component:
            raise EngineError(f"you can only change component {self.current_component}; {name} belongs to "
                              + ("another worker that is placing it right now" if getattr(self, "parallel", False) else "a later step") + " and is locked")
        return comp

    # ------------------------------------------------------------------ design info
    def t_read_schematic(self):
        d = self.D.d
        return {"name": d["name"], "title": d["title"], "description": d["description"], "pins": d["pins"], "netlist": d["netlist"]}

    def t_view_schematic(self, cell=None):
        return view_picture(self.D.images, cell)

    def t_list_devices(self):
        match = {}
        for a, b in self.D.matched_pairs():
            match.setdefault(a, []).append(b)
            match.setdefault(b, []).append(a)
        comp_of = {d: n for n, c in self.s["components"].items() for d in c["devices"]}
        out = []
        for n, u in self.D.units.items():
            d = self.D.devices[u["members"][0]]
            rec = {"name": n, "type": u["type"], "model": u["model"]}
            if u["type"] in ("nfet", "pfet"):
                rec.update(W_um=d["w"], L_um=d["l"], fingers_m=d["m"], D=d["D"], G=d["G"], S=d["S"], body=d["B"],
                           diode_connected=d["D"] == d["G"])
            elif u["type"] == "res":
                last = self.D.devices[u["members"][-1]]
                rec.update(unit_stripes=u["count"], unit_L_um=d["l"], series_chain_from=d["A"], to=last["B_"], substrate=d["SUB"],
                           unit_devices=u["members"], note="place it as the token '%s' repeated %d times (one per unit stripe)" % (n, u["count"]))
            elif u["type"] == "cap":
                rec.update(unit_capacitors_m=u["count"], unit_W_um=d["w"], unit_L_um=d["l"], top_plate=d["TOP"], bottom_plate=d["BOT"])
            elif u["type"] == "pnp":
                rec.update(unit_cells_m=u["count"], emitter=d["E"], base=d["B"], collector=d["C"])
            rec["must_match"] = match.get(n, [])
            rec["component"] = comp_of.get(n)
            out.append(rec)
        return {"devices": out, "note": "one component holds one device type: NMOS, PMOS, resistor, MIM capacitor or PNP"}

    def t_get_requirements(self):
        d = self.D.d
        return {"requirement": d["requirement"], "sizing": d["sizing"], "notes": d["notes"], "pdk": d["pdk"]}

    def t_list_nets(self):
        out = [{"net": n, "type": i["type"], "carries": i["carries"], "sensitive": i["sensitive"], "is_pin": i["is_pin"],
                "matched_with": i["matched_with"], "connections": i["connections"]} for n, i in self.D.nets.items()]
        for o in out:
            if o["is_pin"] and not o["connections"]:
                o["note"] = ("no device terminal uses this pin: it must be drawn as a guard ring (add_guard_ring: type 'p' around a PMOS "
                             "component, type 'nw' around an NMOS component), or as the tap ring / dummies of a capacitor array")
        return {"nets": out}

    def t_get_net_info(self, net):
        if net not in self.D.nets:
            raise EngineError(f"unknown net '{net}'. Nets: {sorted(self.D.nets)}")
        i = self.D.nets[net]
        out = {"net": net, "type": i["type"], "carries": i["carries"], "sensitive": i["sensitive"], "is_pin": i["is_pin"],
               "matched_with": i["matched_with"], "device_terminals": i["connections"]}
        terms = self.eng.terminals(net)
        if terms:
            what = {"sd": "source/drain track", "g": "gate track", "ring": "ring tie", "rt": "resistor contact track (top ends)",
                    "rb": "resistor contact track (bottom ends)", "cap": "capacitor bottom-plate track", "e": "emitter track",
                    "bar": "base/collector bar of one PNP row", "top": "capacitor top-plate mesh (met4): a met3 column beside the array "
                    "is joined to it by a met4 strap automatically"}
            out["terminals"] = [{"id": t["id"], "component": t["comp"], "layer": t["layer"], "y": round((t["rect"][1] + t["rect"][3]) / 2, 3),
                                 "x_from": t["rect"][0], "x_to": t["rect"][2],
                                 "what": what.get(t["id"].split(".")[-1].rstrip("0123456789_"), "track")
                                 + (" (already tied to this component's ring)" if (t["group"] or "").split(":")[-1].startswith("ring") else "")}
                                for t in terms]
            con = self.eng.connectivity(net)
            out["connected"] = con["connected"]
            out["islands"] = con["islands"]
            if con["dangling_routes"]:
                out["floating_wires"] = con["dangling_routes"]
            ys = [x["y"] for x in out["terminals"]]
            if not con["connected"]:
                out["hint"] = (f"{len(con['islands'])} separate islands. One vertical met3 wire whose y-range covers y = {min(ys)} .. {max(ys)} joins "
                               "every track it can reach (tracks are extended to the wire automatically).")
            ws = [w for w in self.s["wires"] if w["net"] == net and w["kind"] == "wire"]
            out["wires"] = [{"route": w["route"], "layer": w["layer"], "x": [w["rect"][0], w["rect"][2]], "y": [w["rect"][1], w["rect"][3]]} for w in ws]
            pin = next((p for p in self.s["pins"] if p["net"] == net), None)
            if i["is_pin"]:
                out["pin_label"] = {"layer": pin["layer"], "at": [pin["x"], pin["y"]]} if pin else "missing (add_pin)"
        else:
            out["terminals"] = ("none: no device terminal uses this pin. Give a component a guard ring on it (add_guard_ring, floorplan stage)"
                                if not i["connections"] else "none yet: the components of this net have no box")
        return out

    # ------------------------------------------------------------------ rules
    def t_get_drc_rule(self, query):
        hits = pdk.lookup(query)
        if not hits:
            return {"rules": [], "note": f"nothing found for '{query}'. Try a layer (poly, diff, nwell, licon, li, mcon, met1..met5, via..via4, capm) or a rule id."}
        return {"rules": [{k: r.get(k) for k in ("rule_id", "layer", "type", "value_um", "description")} for r in hits], "count": len(hits)}

    def t_get_layer_info(self, layer):
        info = pdk.layer_info(layer)
        if not info:
            raise EngineError(f"unknown layer '{layer}'. Layers: li1, met1, met2, met3, met4, met5; cuts: licon, mcon, via, via2, via3, via4")
        return info

    def t_list_layers(self):
        return pdk.list_layers()

    # ------------------------------------------------------------------ state
    def t_get_layout_state(self):
        comps = {}
        for n, c in self.s["components"].items():
            w, h = self.eng.size(n)
            rec = {"type": self.D.units[c["devices"][0]]["type"], "devices": c["devices"], "rows_bottom_to_top": [" ".join(r) for r in c["rows"]],
                   "rings_inner_to_outer": [f"{r['type']}:{r['net']}" for r in c["rings"]],
                   "size_um": [w, h], "box": c.get("box"), "fixed": bool(c.get("fixed"))}
            if c.get("box"):
                g = self.eng.placed(n)
                rec["matched_devices_x_um" if any(d in self.D.matched_devices() for d in c["devices"]) else "devices_x_um"] = \
                    [round(min(d[0] for d in g["active_boxes"]), 3), round(max(d[2] for d in g["active_boxes"]), 3)]
            comps[n] = rec
        out = {"stage": self.stage, "components": comps,
               "unassigned_devices": sorted(d for d in self.D.units if not any(d in c["devices"] for c in self.s["components"].values()))}
        bb = self.eng.layout_bbox()
        if bb:
            out["layout_bbox_um"] = [round(v, 3) for v in bb]
        if self.stage in ("routing", "verification") and bb:
            placed = self.eng.placed_all()
            xr = round(max(g["bbox"][2] for g in placed.values()), 3)
            xl = round(min(g["bbox"][0] for g in placed.values()), 3)
            # first free met3 column on each side (a capacitor array keeps met3 1.2 um away from its plates)
            shapes = [sh for sh in self.eng.tagged() if sh["kind"] != "wire" and sh["kind"] != "viapad"]
            probe = lambda x: (x - 0.2, bb[1], x + 0.2, bb[3])
            dr = self.eng._free_coord("met3", probe(xr + 0.5), "?", 0, shapes) if self.eng.conflicts("met3", probe(xr + 0.5), "?", shapes) else 0.0
            dl = self.eng._free_coord("met3", probe(xl - 0.5), "?", 0, shapes) if self.eng.conflicts("met3", probe(xl - 0.5), "?", shapes) else 0.0
            x_first_r, x_first_l = round(xr + 0.5 + max(dr or 0.0, 0.0), 2), round(xl - 0.5 + min(dl or 0.0, 0.0), 2)
            cols = sorted([{"net": w["net"], "route": w["route"], "x": round((w["rect"][0] + w["rect"][2]) / 2, 3), "y": [w["rect"][1], w["rect"][3]],
                            "width": round(w["rect"][2] - w["rect"][0], 3)}
                           for w in self.s["wires"] if w["layer"] == "met3" and w["kind"] == "wire" and (w["rect"][3] - w["rect"][1]) >= (w["rect"][2] - w["rect"][0])],
                          key=lambda c: c["x"])
            con = self.eng.connectivity()
            out["routing"] = {
                "right_channel": f"x > {xr} (right of every component): first met3 column at x = {x_first_r}, then every 0.8 um",
                "left_channel": f"x < {xl} (left of every component): first met3 column at x = {x_first_l}, then every 0.8 um leftwards",
                "gaps_between_components": self._gaps(placed),
                "met3_columns": cols,
                "other_wires": [{"net": w["net"], "route": w["route"], "layer": w["layer"], "x": [w["rect"][0], w["rect"][2]], "y": [w["rect"][1], w["rect"][3]]}
                                for w in self.s["wires"] if w["kind"] == "wire" and not (w["layer"] == "met3" and (w["rect"][3] - w["rect"][1]) >= (w["rect"][2] - w["rect"][0]))],
                "net_status": {n: ("connected" if v["connected"] else
                                   (f"OPEN: {len(v['islands'])} islands" if len(v["islands"]) > 1 else
                                    f"floating wire(s) {v['dangling_routes']} not attached to the net")) for n, v in con.items()},
                "pins_labelled": sorted(p["net"] for p in self.s["pins"]), "pins_missing": [p for p in self.D.pins if p not in {x["net"] for x in self.s["pins"]}]}
        return out

    def _gaps(self, placed):
        """Vertical channels between side-by-side components (x interval free of component boxes)."""
        out = []
        items = sorted(placed.items(), key=lambda kv: kv[1]["bbox"][0])
        for i, (a, ga) in enumerate(items):
            for b, gb in items[i + 1:]:
                A, Bx = ga["bbox"], gb["bbox"]
                if min(A[3], Bx[3]) - max(A[1], Bx[1]) > 0.5 and Bx[0] - A[2] >= 0.29:
                    out.append({"between": [a, b], "x_from": A[2], "x_to": Bx[0], "width_um": round(Bx[0] - A[2], 3),
                                "fits_met3_columns": int(max(0, (Bx[0] - A[2] - 0.6)) // 0.8 + (1 if Bx[0] - A[2] >= 1.0 else 0))})
        return out

    def t_get_metrics(self, scope):
        if scope == "floorplan":
            return {"scope": scope, "metrics": M.floorplan(self.eng)}
        if scope in ("routing", "all"):
            m = M.routing(self.eng)
            if scope == "all":
                return {"scope": scope, "floorplan": M.floorplan(self.eng), "routing": m,
                        "components": {n: M.component(self.eng, n) for n in self.s["components"]}}
            return {"scope": scope, "metrics": m}
        self._comp(scope)
        return {"scope": scope, "metrics": M.component(self.eng, scope)}

    def rule_results(self, stage, component=None):
        if stage == "floorplan":
            return K.floorplan(self.eng)
        if stage == "placement":
            names = [component] if component else [n for n, c in self.s["components"].items() if c.get("box")]
            out = []
            for n in names:
                drc = self.cached(("drc", n), lambda n=n: self.eng.drc_magic(n)) if self.s["components"][n].get("box") else None
                out += K.placement(self.eng, n, drc)
            return out
        if stage == "routing":
            drc = self.cached(("drc", "all"), lambda: self.eng.drc_magic("all"))
            lvs = self.cached("lvs", self.eng.lvs)
            ex = self.extraction(False) if lvs.get("match") else None
            res = K.routing(self.eng, drc, lvs, ex)
            cur = self.net_currents()
            if cur:                                                # load-current nets: resistance of the path (needs the R+C netlist)
                rcx = self.extraction(True) if lvs.get("match") else None
                res += K.load_current_paths(self.eng, rcx, cur, bool(lvs.get("match")))
            if lvs.get("match") and drc["count"] == 0 and not [r for r in res if r["status"] == "FAIL"]:
                if self.D.d.get("block"):                            # only on a layout that is otherwise clean (it costs a simulation)
                    rcx = self.extraction(True)
                    res.append(K.supply_paths(self.eng, rcx))
                    res.append(K.module_gap(self.module_sim(), self.eng, rcx))
                else:
                    res.append(K.postlayout(self.sim_result()))
            return [r for r in res if r]
        raise EngineError("stage must be floorplan, placement or routing")

    def t_check_rules(self, stage, component=None):
        if stage == "placement" and component:
            self._comp(component)
        if stage == "routing" and self.stage not in ("routing", "verification"):
            raise EngineError("routing rules can be checked from the routing stage on")
        res = self.rule_results(stage, component)
        summ = K.summarise(res)
        if stage == "routing" and self.stage == "routing":       # the best layout this episode has had checked (restore_best_checked)
            sc = (len(summ["hard_failures"]), len(summ["soft_warnings"]))
            best = getattr(self, "_rt_checked", None)
            if best is None or sc < best[0]:
                self._rt_checked = (sc, self._routing_state(), list(summ["hard_failures"]))
        return {"stage": stage, "summary": summ, "results": res}

    # ------------------------------------------------------------------ verification
    def t_run_drc(self, scope, tool="magic"):
        if scope != "all":
            self._comp(scope)
            if not self.s["components"][scope].get("box"):
                raise EngineError(f"component {scope} has no box yet (set_box first)")
        out = {}
        if tool in ("magic", "both") or scope != "all":
            out["magic"] = self.cached(("drc", scope), lambda: self.eng.drc_magic(scope))
        if tool in ("klayout", "both") and scope == "all":
            out["klayout"] = self.cached("kl", self.eng.drc_klayout)
        out["clean"] = all(v.get("count") == 0 for v in out.values())
        return out

    def t_run_lvs(self):
        r = dict(self.cached("lvs", self.eng.lvs))
        r.pop("report", None)
        return r

    def t_extract(self):
        r = dict(self.extraction(True))
        r.pop("files", None)
        return r

    def sim_result(self):
        """Schematic vs post-layout (extracted C) simulation; None when the design has no testbench or ngspice is missing."""
        from . import postsim
        design = self.D.d
        if design.get("block"):                                 # a block of a hierarchical design: the module-level simulation
            return self.module_sim()
        if not postsim.available() or postsim.testbench(design)[0] is None:
            return None

        def run():
            cwd = os.path.join(self.run_dir, "sim", f"v{self.store.version}")
            if self._sim_sch is None:
                self._sim_sch = postsim.simulate(design, {"sch": os.path.join(os.path.dirname(self.D_path), "schematic.spice")},
                                                 os.path.join(self.run_dir, "sim", "sch")).get("sch", {"error": "no result"})
            ex = self.extraction(False)
            post = postsim.simulate(design, {"pex": ex["files"]["pex"]}, cwd).get("pex", {"error": "no result"})
            out = {"schematic": self._sim_sch, "post_layout": post}
            if "error" not in post and "error" not in self._sim_sch:
                chg = {}
                for k, v in post.items():
                    b = self._sim_sch.get(k)
                    if isinstance(v, (int, float)) and isinstance(b, (int, float)) and abs(b) > 1e-9:
                        chg[k] = round((v - b) / abs(b) * 100, 2)
                out["change_pct"] = chg
                out["targets"] = postsim.targets(design, post)
                out["targets_failed"] = [t["metric"] for t in out["targets"] if not t["pass"]]
                out["targets_schematic"] = postsim.targets(design, self._sim_sch)
            return out
        return self.cached("sim", run)

    # ---- a block of a hierarchical design: its own extracted netlist inside the schematic of the whole design
    def block_spec(self):
        """(top design name, this block's record of blocks.json, the run folder of the whole design) or None."""
        b = self.D.d.get("block")
        f = os.path.join(os.path.dirname(os.path.dirname(os.path.dirname(self.D_path))), "blocks.json")
        if not b or not os.path.exists(f):
            return None
        sp = json.load(open(f)).get(b["template"])
        return (b["pll"], sp, os.path.dirname(f)) if sp else None

    def module_sim(self, quick=True, rc=True):
        """Top-level bench with this block extracted (C, and R+C when extresist works) and everything else schematic."""
        from . import hiersim as HS
        bs = self.block_spec()
        if bs is None or os.environ.get("OLA_MODULE_SIM") == "0":
            return None
        PS = HS.of(bs[0])                                   # the PLL bench or the ADC benches (same functions)
        if PS.testbench({"name": bs[0]}) is None or not PS.available():
            return None

        def run():
            top, sp, home = bs
            sch = PS.schematic_result(top, os.path.join(home, "sim", "sch"), os.path.join(home, "sim", "schematic_result.json"))
            ex = self.extraction(True) if rc else self.extraction(False)
            return PS.module_sim(top, sp, ex["files"]["pex"], os.path.join(self.run_dir, "sim", f"v{self.store.version}"), sch=sch, quick=quick,
                                 rc=ex["files"].get("rc"))
        return self.cached(("module_sim", quick, rc), run)

    def t_score_layout(self):
        from . import layout_eval as LE
        if not LE.available():
            return {"available": False, "note": "the placement scorer is not installed"}

        def run():
            gds, top, W = self.eng.write_gds("all")
            out = os.path.join(self.run_dir, "score", f"v{self.store.version}")
            os.makedirs(out, exist_ok=True)
            sch = os.path.join(out, "layout_netlist.spice")
            open(sch, "w").write(self.eng.lvs_netlist())
            r = LE.score(gds, top, sch, LE.spec(self.D), out)
            lab = K.outside_labels(self.eng)
            if lab is not None:
                r["labels_from_outside"] = lab
            return r
        return self.cached("score_layout", run)

    def t_get_parasitics(self, net=None, resistance=True):
        from . import parasitics as P
        lvs = self.cached("lvs", self.eng.lvs)
        if net is not None:
            self.eng._net(net)
        ex = self.extraction(True) if resistance else self.extraction(False)
        out = P.report(self.D, ex["files"]["pex"], ex["files"].get("rc") if resistance else None, nets=[net] if net else None)
        if not lvs.get("match"):
            out["warning"] = f"LVS does not match yet ({lvs.get('result')}): nets that are open or shorted have wrong numbers"
        if resistance and "rc" not in ex["files"]:
            out["resistance"] = ex.get("rc_extraction") or "not available"
        out["how_to_read"] = ("to_ground_fF and coupling_fF are the two kinds of wire capacitance; on a net of a feedback loop the stage slows down by "
                              "about wire / (wire + device), coupling to another net of the loop counting about double. resistance.wire_only_ohm is "
                              "the wire between the devices that drive the net and the gates / plates it loads; supply_paths is pin to device")
        return out

    def t_read_file(self, path, grep=None, start=1, lines=80):
        import re as _re
        from . import config as C_
        short = {"schematic": os.path.join(os.path.dirname(self.D_path), "schematic.spice")}
        if path in ("extracted", "extracted_rc"):
            ex = self.extraction(True) if path == "extracted_rc" else self.extraction(False)
            f = ex["files"].get("rc" if path == "extracted_rc" else "pex")
            if not f:
                raise EngineError(f"no {path} netlist: {ex.get('rc_extraction', 'extraction failed')}")
        else:
            f = short.get(path) or (path if os.path.isabs(path) else os.path.join(self.run_dir, path))
        f = os.path.realpath(f)
        # this run's folder, this design's own input folder, and for a block the input folder of the design it belongs to;
        # never the reference data or the import audit (design.guard_path), whatever the path looks like
        from .design import guard_path
        own = [self.D.d.get("name"), (self.D.d.get("block") or {}).get("pll")]
        roots = [os.path.realpath(self.run_dir), os.path.realpath(os.path.dirname(self.D_path))] + \
                [os.path.realpath(os.path.join(C_.DESIGNS_DIR, n)) for n in own if n]
        try:
            guard_path(f)
            inside = any(f == r or f.startswith(r + os.sep) for r in roots)
        except PermissionError:
            inside = False
        if not inside:
            raise EngineError("read_file: only files of this run folder and of the design folder can be read")
        if not os.path.isfile(f):
            near = sorted(os.listdir(os.path.dirname(f)))[:40] if os.path.isdir(os.path.dirname(f)) else []
            raise EngineError(f"read_file: no such file. In that folder: {near}")
        if os.path.getsize(f) > 60e6:
            raise EngineError("read_file: file larger than 60 MB")
        try:
            rx = _re.compile(grep) if grep else None
        except _re.error as e:
            raise EngineError(f"read_file: grep is not a valid regular expression ({e})")
        lines, start = max(1, min(int(lines or 80), 200)), max(1, int(start or 1))
        got, total, hit = [], 0, 0
        with open(f, errors="replace") as fh:
            for i, l in enumerate(fh, 1):
                total = i
                if rx is not None and not rx.search(l):
                    continue
                hit += 1
                if hit >= start and len(got) < lines:
                    got.append(f"{i}: {l.rstrip()[:300]}")
        return {"file": os.path.relpath(f, os.path.realpath(self.run_dir)) if f.startswith(os.path.realpath(self.run_dir)) else os.path.basename(f),
                "lines_in_file": total, "lines_matching": hit, "shown_from": start, "text": "\n".join(got),
                "more": hit > start - 1 + len(got)}

    def t_simulate(self):
        lvs = self.cached("lvs", self.eng.lvs)
        if not lvs.get("match"):
            raise EngineError(f"simulate needs an LVS-clean layout first (LVS: {lvs.get('result')})")
        if self.D.d.get("block"):
            from . import parasitics as P
            r = self.module_sim()
            if r is None:
                return {"available": False, "note": "no testbench for the design this block belongs to (or ngspice is not installed)"}
            ex = self.extraction(True)
            out = dict(r)
            out["what_this_is"] = ("the bench of the whole design with THIS block extracted and every other block as schematic: the change is "
                                   "what this block's layout alone does to the circuit")
            out["critical_nets"] = P.report(self.D, ex["files"]["pex"], ex["files"].get("rc"), top=8)
            return out
        r = self.sim_result()
        if r is None:
            return {"available": False, "note": "no testbench for this design (or ngspice is not installed)"}
        out = dict(r)
        ex = self.extraction(False)
        big = sorted(((n, c) for n, c in ex["net_C_fF"].items() if self.D.net_type(n) != "supply"), key=lambda x: -x[1])[:6]
        out["largest_parasitic_C_fF"] = dict(big)
        dums = {}
        for n, c in self.s["components"].items():
            for d in self.eng.gen(n)["dummies"]:
                if d["type"] == "cap":
                    dums[d["nets"][0]] = dums.get(d["nets"][0], 0) + 1
        if dums:
            out["dummy_capacitors_on_net"] = dums
            out["note"] = ("a dummy capacitor is shorted onto its top-plate net: it adds only the stray capacitance of its plate (under 1 fF for "
                           "a small unit)")
        return out

    def t_render(self, scope):
        self._img_n += 1
        path = os.path.join(self.img_dir, f"{getattr(self, '_img_tag', '')}{self._img_n:03d}_{self.stage}_{scope}.png")
        if scope == "floorplan":
            from .render import render_floorplan
            render_floorplan(self.eng, path)
            note = ("floorplan diagram: one rectangle per component (blue = PMOS in n-well, green = NMOS, orange = resistors, "
                    "purple = MIM capacitors, red = PNP), axes in um")
        else:
            if scope != "all":
                self._comp(scope)
            self.eng.render_gds(path, scope)
            note = ("real layout (SKY130 colours): red poly gates, green/brown diffusion, tap rings, magenta met2 tracks, cyan met3 wires, "
                    "pin labels as text")
        return {"image": path, "note": note}

    # ------------------------------------------------------------------ component actions
    def _after_geometry_change(self, name, before):
        """Keep the box consistent with the new content size."""
        comp = self.s["components"][name]
        self.eng.validate_component(name, comp)
        w, h = self.eng.size(name)
        note = None
        if comp.get("box"):
            b = comp["box"]
            if self.stage in ("floorplan", "compaction"):
                if (b["w"], b["h"]) != (w, h):
                    comp["box"] = {"x": b["x"], "y": b["y"], "w": w, "h": h}
                    note = f"box resized to the new size {w} x {h} um (lower-left kept at {b['x']}, {b['y']})"
                    cf = self.eng.box_conflicts(name, comp["box"])
                    if cf:
                        note += ". WARNING: it now " + "; ".join(cf) + (" -> call arrange(...) again (or set_box) to re-place the boxes" if self.stage == "floorplan"
                                                                         else " -> move_component it to a free place (move_options lists them), or arrange(...) again")
            else:
                if w > b["w"] + 1e-6 or h > b["h"] + 1e-6:
                    raise EngineError(f"the new array is {w} x {h} um but the fixed box of {name} is {b['w']} x {b['h']} um. "
                                      f"Choose an arrangement that fits (before: {before[0]} x {before[1]}), or resize_box if the neighbours leave room.")
                comp["offset"] = None
        self.store.version += 1
        out = {"component": name, "rows_bottom_to_top": [" ".join(r) for r in comp["rows"]],
               "rings_inner_to_outer": [f"{r['type']}:{r['net']}" for r in comp["rings"]], "size_um": [w, h]}
        if note:
            out["note"] = note
        return out

    def _tokens(self, devices):
        """Device names or tokens -> tokens (a resistor chain is one token; naming any of its units selects the chain)."""
        out = []
        for d in devices:
            t = self.D.token_of(str(d))
            if t is None:
                raise EngineError(f"unknown device '{d}'. Placeable devices: {sorted(self.D.units)}")
            if t not in out:
                out.append(t)
        return out

    def _trial_rows(self, tokens, style, n_rows, dummies, ref=None):
        kind = self.D.units[tokens[0]]["type"]
        if kind in ("cap", "pnp") and int(n_rows or 1) > 1:
            first = self.D.matched_devices()
            tokens = sorted(tokens, key=lambda t: t not in first)          # a matched odd-count device gets the centre cell
            return P.make_grid([(t, self.D.units[t]["count"]) for t in tokens], int(n_rows), dummies,
                               "sequential" if P.ALIASES.get(str(style).lower()) == "sequential" else "common_centroid")
        st = style
        if kind in ("cap", "pnp", "res") and P.ALIASES.get(str(style).lower()) == "center_ref":
            st = "common_centroid"
        mates = {a: b for p_ in self.D.matched_pairs() if p_[0] in tokens and p_[1] in tokens for a, b in (p_, p_[::-1])}
        return P.make_rows([(t, self.D.units[t]["count"], tuple(self.D.units[t]["size"])) for t in tokens], st, int(n_rows or 1), dummies, ref=ref, mates=mates)

    def _mirror_if_unequal(self, component, n_rows, dummies):
        """From generation 5: when the rows a pattern gave leave the two nets of a matched pair with different diffusion strips,
        end strips or dummy gates (rule PL-11: the load is in the devices, no wire can repair it), the mirror rows are taken
        instead, if they make them equal. -> the differences that were removed, or None (nothing changed)."""
        comp = self.s["components"][component]
        if (self.s.get("gen") or 0) < 5 or self.D.units[comp["devices"][0]]["type"] not in ("nfet", "pfet"):
            return None
        bal = lambda: [r for r in M.strip_balance(self.eng, [component]) if all(r["load"][n] for n in r["nets"])]
        b0 = bal()
        if not b0 or all(r["equal"] for r in b0):
            return None
        keep = comp["rows"]
        try:
            new, _ = self._trial_rows(comp["devices"], "mirror", n_rows, dummies)
            comp["rows"] = new
            if all(r["equal"] for r in bal()):
                return [{"nets": r["nets"], "differences": r["differences"]} for r in b0 if not r["equal"]]
        except (ValueError, EngineError):
            pass
        comp["rows"] = keep
        return None

    def t_create_component(self, name, devices):
        name = str(name).strip().replace(" ", "_")
        if not name or not name.replace("_", "").isalnum():
            raise EngineError("component name must be alphanumeric, e.g. DP, TAIL, LOAD1")
        if name in self.s["components"]:
            raise EngineError(f"component {name} already exists (devices {self.s['components'][name]['devices']}). delete_component first to regroup.")
        if isinstance(devices, str):
            devices = [devices]
        tokens = self._tokens(devices)
        for d in tokens:
            for n, c in self.s["components"].items():
                if d in c["devices"]:
                    raise EngineError(f"device {d} already belongs to component {n}")
        kinds = {self.D.units[t]["type"] for t in tokens}
        if len(kinds) > 1:
            raise EngineError(f"a component holds one device type; got {sorted(kinds)}. Make one component per type "
                              "(NMOS, PMOS, resistor, capacitor, PNP)")
        try:
            rows, _ = self._trial_rows(tokens, "sequential", 1, False)
        except ValueError as e:
            raise EngineError(str(e))
        kind = kinds.pop()
        lone = kind == "res" and any(len(r) < 2 for r in rows)       # one stripe alone cannot pass rpm.1: it gets its end dummies now
        if lone:
            rows = [["DUM"] + r + ["DUM"] if len(r) < 2 else r for r in rows]
        self.s["components"][name] = {"devices": tokens, "rows": rows, "rings": [], "box": None, "fixed": False, "orient": "R0", "offset": None}
        out = self._after_geometry_change(name, None)
        out["type"] = kind
        out["note"] = {
            "nfet": "trial array: sequential order, no dummies, no tap ring. Next: make_array (matching pattern, rows), add_dummy, add_tap; "
                    "the size changes with each of them. Then set_box.",
            "res": "trial row of resistor stripes: sequential, no dummy stripes, no ring. Next: make_array (pattern, dummies), add_tap (p+ ring on the "
                   "substrate net). Stripes alternate direction automatically, so the internal nodes of a chain need no routing.",
            "cap": "trial row of unit capacitors: sequential, no dummies, no ring. Next: make_array (pattern; n_rows > 1 gives a 2-D grid, usually the "
                   "better shape), add_tap. The top plates are one met4 mesh; the bottom plates come out on met2 tracks.",
            "pnp": "trial row of PNP cells. Next: make_array (n_rows gives a grid, e.g. 3 for 9 cells; common_centroid puts the single device in "
                   "the centre). PNP cells have their own rings: no add_tap."}.get(kind if kind != "pfet" else "nfet")
        if lone:
            out["note"] = ("single resistor stripe: a dummy stripe was added on each side, because one stripe alone is narrower than the minimum "
                           "poly-resistor implant (rpm.1) and cannot pass DRC. Matched resistors are better grouped in ONE component. Next: add_tap.")
        return out

    def t_create_components(self, groups):
        out, errs = {}, {}
        for g in groups:
            try:
                r = self.t_create_component(g.get("name"), g.get("devices"))
                out[r["component"]] = {"type": r["type"], "size_um": r["size_um"]}
            except (EngineError, KeyError, TypeError, ValueError) as e:
                errs[str(g.get("name"))] = str(e)[:300]
        return {"created": out, "errors": errs, "unassigned_devices": sorted(d for d in self.D.units if not any(d in c["devices"] for c in self.s["components"].values())),
                "next": "setup_components() gives every component its array and tap ring; then arrange(rows=[...])"}

    def t_setup_components(self, components=None, pattern=None, dummies=None):
        names = components or list(self.s["components"])
        out, errs = {}, {}
        for n in names:
            try:
                c = self._comp(n)
                kind = self.D.units[c["devices"][0]]["type"]
                total = sum(self.D.units[t]["count"] for t in c["devices"])
                nrows = max(1, round(total ** 0.5)) if kind in ("cap", "pnp") and total > 4 else None
                r = self.t_make_array(n, pattern=pattern or "common_centroid", n_rows=nrows, dummies=(kind != "pnp") if dummies is None else dummies)
                if kind != "pnp" and not c["rings"]:
                    r = self.t_add_tap(n)
                out[n] = {"type": kind, "rows_bottom_to_top": r["rows_bottom_to_top"], "rings": r["rings_inner_to_outer"], "size_um": r["size_um"]}
            except (EngineError, KeyError, TypeError, ValueError) as e:
                errs[n] = str(e)[:300]
        return {"components": out, "errors": errs}

    def _stage_rows(self, by):
        """Rows of a stage cell, bottom to top: N rows (the longest last, next to the P rows), then P rows (the longest first, its
        devices in the order of the N gates below, so that equal gates stand above each other and share their poly)."""
        size = lambda t: tuple(self.D.units[t]["size"])
        rows = {"nfet": {}, "pfet": {}}
        for k in rows:
            for t in by[k]:                                   # a device of m fingers stands m times in its row, the fingers side by side
                rows[k].setdefault(size(t), []).extend([t] * int(self.D.units[t].get("count", 1)))
        nr = sorted(rows["nfet"].values(), key=len)
        pr = sorted(rows["pfet"].values(), key=lambda r: -len(r))
        gate = lambda t: self.D.devices[self.D.token_of(t) if hasattr(self.D, "token_of") and t not in self.D.devices else t]["G"]
        left, order = list(pr[0]), []
        for g in [gate(t) for t in nr[-1]]:
            m = next((t for t in left if gate(t) == g), None)
            if m:
                order.append(m)
                left.remove(m)
        pr[0] = order + left
        return nr + pr

    def t_make_stages(self, stages, cell=True):
        made, errs = {}, {}
        for g in stages or []:
            nm = str(g.get("name", "")).strip().replace(" ", "_")
            try:
                if not nm or not nm.replace("_", "").isalnum():
                    raise EngineError("stage name must be alphanumeric")
                toks = self._tokens(g.get("devices") or [])
                by = {"nfet": [], "pfet": []}
                for t in toks:
                    k = self.D.units[t]["type"]
                    if k not in by:
                        raise EngineError(f"a stage holds transistors only; {t} is a {k}")
                    if any(t in c["devices"] for c in self.s["components"].values()):
                        raise EngineError(f"device {t} already belongs to a component")
                    by[k].append(t)
                if not by["nfet"] or not by["pfet"]:
                    raise EngineError(f"stage {nm} needs N and P devices (got {len(by['nfet'])} N, {len(by['pfet'])} P): use create_component for a one-type group")
                done = None
                if cell and nm not in self.s["components"]:   # one component: N rows below P rows, equal gates on shared poly
                    try:
                        # N devices first: tools that look at a component's first device then see what the engine sees, an NMOS component
                        self.s["components"][nm] = {"devices": by["nfet"] + by["pfet"], "rows": self._stage_rows(by), "rings": [], "box": None, "fixed": False,
                                                    "orient": "R0", "offset": None, "cmos": True, "stage": nm}
                        self._after_geometry_change(nm, None)
                        r = self.t_add_tap(nm)
                        shared = sorted({b_["net"] for b_ in self.eng.gen(nm)["bars"] if b_.get("hidden")})
                        done = {"cell": nm, "size_um": r["size_um"], "rows_bottom_to_top": self.s["components"][nm]["rows"], "gates_on_shared_poly": shared}
                    except (EngineError, KeyError, ValueError) as e:
                        self.s["components"].pop(nm, None)
                        done = None
                        why = str(e)[:160]
                if done is None:                             # two components, N below P, to be stacked in arrange
                    part = {}
                    for k, sfx in (("nfet", "N"), ("pfet", "P")):
                        cn = f"{nm}_{sfx}"
                        self.t_create_component(cn, by[k])
                        rows = {}
                        for t in by[k]:                       # one row per device size, the row with most devices lowest
                            rows.setdefault(tuple(self.D.units[t]["size"]), []).extend([t] * int(self.D.units[t].get("count", 1)))
                        self.t_make_array(cn, rows=sorted(rows.values(), key=lambda r: -len(r)), dummies=False)
                        r = self.t_add_tap(cn)
                        self.s["components"][cn]["stage"] = nm
                        part[cn] = r["size_um"]
                    done = {"components": part, "stack": [f"{nm}_N", f"{nm}_P"]}
                    if cell:
                        done["note"] = f"no single cell for this stage ({why}): two components to stack"
                made[nm] = done
            except (EngineError, KeyError, TypeError, ValueError) as e:
                errs[nm] = str(e)[:300]
                for cn in (nm, f"{nm}_N", f"{nm}_P"):
                    if self.s["components"].get(cn, {}).get("stage") == nm:
                        self.s["components"].pop(cn, None)
        self.store.version += 1
        return {"stages": made, "errors": errs,
                "next": "arrange the stages side by side in signal order, about 0.4 um apart (a stage given as 'stack' is a vertical stack of "
                        "its two components): arrange(rows=[[" + ", ".join(json.dumps(v.get("cell") or v["stack"]) for v in list(made.values())[:3])
                        + ", ...]], gap=0.4). Other components (capacitors, buffers) go beside the stage they connect to. In the routing "
                        "stage call route_stages first."}

    def t_delete_component(self, name):
        self._comp(name)
        del self.s["components"][name]
        self.store.version += 1
        return {"deleted": name, "components": sorted(self.s["components"])}

    def _uneven_rows(self, comp, n_rows):
        """An unmatched capacitor array in rows of unequal length (longest at the bottom, left-aligned), no dummy units."""
        kind = self.D.units[comp["devices"][0]]["type"]
        if kind != "cap":
            raise EngineError("uneven=true is for capacitor arrays; a resistor chain changes its outline with n_rows")
        if any(d in self.D.matched_devices() for d in comp["devices"]):
            raise EngineError("this capacitor array is matched: it keeps its symmetric grid and dummies (uneven rows would move the centroids)")
        toks = [t for t in comp["devices"] for _ in range(self.D.units[t]["count"])]
        nr = max(1, min(int(n_rows or 1), len(toks)))
        base, extra = divmod(len(toks), nr)
        out, i = [], 0
        for r in range(nr):
            n = base + (1 if r < extra else 0)
            out.append(toks[i:i + n])
            i += n
        return out

    def t_make_array(self, component, pattern=None, n_rows=None, dummies=None, rows=None, uneven=None):
        comp = self._editable(component)
        before = self.eng.size(component)
        kind = self.D.units[comp["devices"][0]]["type"]
        if self.stage == "compaction":
            from . import compact as CP
            if not CP.flexible(self, component):
                raise EngineError(f"{component} keeps the arrangement its placement gave it: after the placement only resistor and capacitor components "
                                  f"change shape (here: {sorted(n for n in self.s['components'] if CP.flexible(self, n))}); move it with move_component instead")
        if uneven and not rows:
            rows = self._uneven_rows(comp, n_rows)
        if rows:
            if not all(isinstance(r, list) and r for r in rows):
                raise EngineError("rows must be a list of non-empty lists of tokens, bottom row first")
            new = [[("DUM" if str(t).upper() in ("DUM", "DUMMY", "D") else str(t)) for t in r] for r in rows]
            warns = []
        else:
            has_dum = all(r[0] == "DUM" and r[-1] == "DUM" for r in comp["rows"])
            ref = next((d for d in comp["devices"] if kind in ("nfet", "pfet") and self.D.devices[d]["G"] == self.D.devices[d]["D"]), None)
            try:
                new, warns = self._trial_rows(comp["devices"], pattern or "common_centroid", n_rows or 1,
                                              has_dum if dummies is None else bool(dummies), ref=ref)
            except ValueError as e:
                raise EngineError(str(e))
        comp["rows"] = new
        mirrored = None
        if not rows and P.ALIASES.get(str(pattern or "common_centroid").lower()) != "mirror":
            mirrored = self._mirror_if_unequal(component, n_rows or 1, has_dum if dummies is None else bool(dummies))
        out = self._after_geometry_change(component, before)
        if warns:
            out["warnings"] = warns
        if mirrored:
            out["rows_taken"] = ("pattern 'mirror' instead of '" + str(pattern or "common_centroid") + "': with that pattern the two nets of a matched "
                                 "pair carried different diffusion strips or dummy gates (rule PL-11), which no routing can repair. "
                                 f"Rows now: {[' '.join(r_) for r_ in comp['rows']]}. Removed: {json.dumps(mirrored)[:300]}")
        m = M.component(self.eng, component)
        ndum = sum(t == "DUM" for r in new for t in r)
        if kind in ("cap", "pnp", "res") and ndum and not m["matched_pairs"]:
            nact = sum(t != "DUM" for r in new for t in r)
            out["note"] = (out.get("note", "") + f" This component has no matched devices, so its {ndum} dummy units (next to {nact} real ones) are "
                           "optional: dummies=false gives a much smaller array. Keep them only if the design asks for it.").strip()
        if m["matched_pairs"]:
            out["matching"] = [{"pair": p["pair"], "centroid_dx_um": p["centroid_dx_um"], "centroid_dy_um": p["centroid_dy_um"]} for p in m["matched_pairs"]]
            for p, o_ in zip(m["matched_pairs"], out["matching"]):
                if p.get("mirror_row"):
                    o_["mirror_row"] = "the two devices are mirror images about the centre of the row: both nets see the same (rule PL-11)"
            bad = [p["pair"] for p in m["matched_pairs"] if max(abs(p["centroid_dx_um"]), abs(p["centroid_dy_um"])) > K.centroid_limit(m, p) + 1e-6]
            if bad:
                out.setdefault("warnings", []).append(
                    f"centroids of {bad} are further apart than rule PL-01 allows (0.5 um; two neighbouring units when both devices have an "
                    "odd unit count; 2 um in a mirror row). A row shares the centroid if it is a palindrome with an even unit count per "
                    "device; a mirror row of many fingers goes in two rows (pattern='mirror', n_rows=2).")
        if rows and (self.s.get("gen") or 0) >= 5 and kind in ("nfet", "pfet"):
            # rows written out by hand: the same measurement the patterns get (PL-11), with the arrangement that passes it
            unequal = [r for r in M.strip_balance(self.eng, [component]) if all(r["load"][n] for n in r["nets"]) and not r["equal"]]
            if unequal:
                keep_ = comp["rows"]
                try:
                    alt, _ = self._trial_rows(comp["devices"], "mirror", len(keep_), all(r[0] == "DUM" and r[-1] == "DUM" for r in keep_))
                    comp["rows"] = alt
                    ok_ = bool(self.eng.size(component)) and all(r["equal"] for r in M.strip_balance(self.eng, [component])
                                                                  if all(r["load"][n] for n in r["nets"]))
                except (ValueError, EngineError):
                    alt, ok_ = None, False
                comp["rows"] = keep_
                out.setdefault("warnings", []).append(
                    "in these rows the two nets of a matched pair carry different diffusion strips or dummy gates (rule PL-11: "
                    + json.dumps([{"nets": r["nets"], "differences": r["differences"]} for r in unequal])[:300] + "); no routing repairs that"
                    + (f". make_array('{component}', pattern='mirror', n_rows={len(keep_)}) gives rows that are equal: {[' '.join(r) for r in alt]}" if ok_ else ""))
        return out

    def _row_counts(self, comp, kind, total, top, size1):
        """Row counts worth trying for a component: 1 .. top, and for a transistor or resistor component of more than 16 units the
        counts around a square outline. In at most four rows a device of hundreds of fingers is a strip of hundreds of um that no
        floorplan can use (seen: utilization 0.05 to 0.34). size1 = (width, height) of the one-row shape; rows must divide the
        finger count of every device, so the divisors nearest to half, once and twice sqrt(width / height) are taken."""
        tries = list(range(1, top + 1))
        if kind in ("nfet", "pfet", "res") and total > 16:
            import math as _m
            sq = max(1, round((size1[0] / max(size1[1], 1e-6)) ** 0.5))
            g_ = self.D.row_gcd(comp["devices"])
            divs = [n_ for n_ in range(1, g_ + 1) if g_ % n_ == 0 and n_ <= max(1, total // 2)] or [1]
            near = lambda x_: min(divs, key=lambda n_: (abs(_m.log(n_ / max(x_, 1))), n_))
            tries = sorted(set(tries) | {near(max(1, sq // 2)), near(sq), near(2 * sq)})
        return tries

    def t_shape_options(self, component, target_w=None, target_h=None):
        comp = self._comp(component)
        D = self.D
        kind = D.units[comp["devices"][0]]["type"]
        total = sum(D.units[t]["count"] for t in comp["devices"])
        matched = any(d in D.matched_devices() for d in comp["devices"])
        keep, cur = [list(r) for r in comp["rows"]], self.eng.size(component)
        box = comp.get("box") if (self.stage == "placement" or (comp.get("fixed") and self.stage != "compaction")) else None
        ref = next((d for d in comp["devices"] if kind in ("nfet", "pfet") and D.devices[d]["G"] == D.devices[d]["D"]), None)
        top = {"cap": min(total, 12), "pnp": min(total, 6), "res": max(1, min(total // 2, 8))}.get(kind, min(4, max(1, total // 2)))
        cands = []
        for nr in self._row_counts(comp, kind, total, top, (cur[0] * len(keep), cur[1] / len(keep))):
            for dum in ((True,) if matched else (False, True)):
                try:
                    rows, _ = self._trial_rows(comp["devices"], "common_centroid" if matched else "sequential", nr, dum, ref=ref)
                except (ValueError, EngineError):
                    continue
                cands.append((rows, f"make_array('{component}', n_rows={nr}, dummies={'true' if dum else 'false'})", False))
            if kind == "cap" and not matched and nr > 1 and total % nr:
                cands.append((self._uneven_rows(comp, nr), f"make_array('{component}', n_rows={nr}, uneven=true)", True))
        out, seen = [], set()
        try:
            for rows, how, unev in cands:
                comp["rows"] = rows
                try:
                    w, h = self.eng.size(component)
                except EngineError:
                    continue
                if (w, h) in seen:
                    continue
                seen.add((w, h))
                o = {"rows": len(rows), "units_per_row": [len(r) for r in rows] if len({len(r) for r in rows}) > 1 else len(rows[0]),
                     "dummy_units": sum(t == "DUM" for r in rows for t in r), "outline": "rows of unequal length" if unev else "rectangle",
                     "size_um": [w, h], "area_um2": round(w * h, 1), "w_over_h": round(w / h, 2), "apply": how}
                if box:
                    o["fits_the_box"] = w <= box["w"] + 1e-6 and h <= box["h"] + 1e-6
                    o["fill_of_the_box"] = round(w * h / (box["w"] * box["h"]), 2)
                if target_w or target_h:
                    o["misfit"] = round((abs(w - target_w) / target_w if target_w else 0.0) + (abs(h - target_h) / target_h if target_h else 0.0), 3)
                try:
                    est = self.eng.current_path_estimate(component)
                except EngineError:
                    est = None
                if est:                                      # a device that carries load current: what its straps reach in this shape
                    o["current_path_ohm"] = round(max(e["wire_ohm"] for e in est.values()), 4)
                    if any("wire_drop_mV" in e for e in est.values()):
                        o["current_path_drop_mV"] = round(sum(e.get("wire_drop_mV", 0.0) for e in est.values()), 1)
                out.append(o)
        finally:
            comp["rows"] = keep
        out.sort(key=lambda o: (o.get("misfit", 0.0), o["area_um2"]))
        carrier = any("current_path_ohm" in o for o in out)
        if carrier:                                          # the list is cut to 14: never without the shapes with the shortest current path
            best = sorted((o for o in out if "current_path_ohm" in o), key=lambda o: o["current_path_ohm"])[:4]
            out = out[:10] + [o for o in best if o not in out[:10]]
        note = ("matched: only symmetric shapes with dummies are offered" if matched else
                "not matched: free in shape; no dummies needed" + (" (one stripe alone always gets a dummy on each side)" if kind == "res" else ""))
        return {"component": component, "type": kind, "units": total, "matched": matched, "current_size_um": list(cur), "note": note,
                "box_um": [box["w"], box["h"]] if box else None, "options": out[:14],
                "style_now": self.eng.style(comp), "styles": self._style_sizes(component),
                "sorted_by": "fit to the target, then area" if (target_w or target_h) else "area",
                **({"load_current": "this component carries a load current: choose its shape by current_path_ohm (stripes + trunk of its current straps, "
                                    "rule FP-18), not by area; the options with the smallest value are in the list"} if carrier else {})}

    def t_flow_order(self):
        D, comps = self.D, self.s["components"]
        if not comps:
            raise EngineError("no components yet: create_component first")
        of = {d: n for n, c in comps.items() for d in c["devices"]}
        on, wgt = {}, {}
        for net, info in D.nets.items():
            cs = sorted({of[t] for t in (D.token_of(c.split(".")[0]) for c in info["connections"]) if t in of})
            for c in cs:
                on.setdefault(c, []).append(net)
            if info["type"] == "supply" or len(cs) < 2:
                continue
            w = (3.0 if info.get("sensitive") else 1.0) / (len(cs) - 1)
            for a in cs:
                for b in cs:
                    if a != b:
                        wgt[(a, b)] = wgt.get((a, b), 0.0) + w
                        wgt.setdefault(("nets", a, b), [])
                        wgt[("nets", a, b)].append(net)
        plan = (self.s.get("analysis") or {}).get("pin_plan") or {}
        pins = {c: [p for p in D.pins if p in on.get(c, []) and D.nets[p]["type"] != "supply"] for c in comps}
        start = [c for c in comps if any(str(plan.get(p, "")).lower() in ("left", "bottom") for p in pins[c])]
        tot = {c: sum(v for k, v in wgt.items() if len(k) == 2 and k[0] == c) for c in comps}
        left = sorted(comps, key=lambda c: (c not in start, -tot[c], c))
        order = [left.pop(0)]
        while left:
            sc = lambda c: wgt.get((order[-1], c), 0.0) + (0.5 * wgt.get((order[-2], c), 0.0) if len(order) > 1 else 0.0)
            nxt = max(left, key=lambda c: (sc(c), -left.index(c)))
            left.remove(nxt)
            order.append(nxt)
        steps = [{"component": c, "type": D.units[comps[c]["devices"][0]]["type"], "signal_pins": pins[c],
                  "nets_to_the_next": sorted(set(wgt.get(("nets", c, order[i + 1]), []))) if i + 1 < len(order) else []} for i, c in enumerate(order)]
        loose = [c for c in comps if not tot[c]]
        return {"datapath_order": order, "steps": steps, "components_without_signal_nets": loose,
                "note": "neighbours in this order share nets; keep them neighbours in arrange (a stack bottom to top, or a row left to right). NMOS at "
                        "the bottom and PMOS at the top still holds inside a stack: where the two orders disagree, keep the well order and put the "
                        "passive components where their nets are."}

    def t_get_cost(self):
        stage = "floorplan" if self.stage == "compaction" else self.stage
        scope = self.current_component if stage == "placement" else None
        if stage == "placement" and not scope:
            raise EngineError("get_cost in the placement stage needs the component you are placing")
        c = RF.cost(self, stage, scope)
        base = getattr(self, "cost_base", {}).get((stage, scope)) or c["raw"]
        return {"stage": stage, "component": scope, "cost": RF.score(c["raw"], base, stage) if c["raw"] else None, "how_it_is_computed": RF.explain(stage),
                "parts": c["raw"], "parts_at_the_start": base, "largest_losses": c["losses"][:6], **c["info"]}

    def t_add_dummy(self, component, side="both"):
        comp = self._editable(component)
        before = self.eng.size(component)
        kind = self.D.units[comp["devices"][0]]["type"]
        for r in comp["rows"]:
            if side in ("both", "left") and r[0] != "DUM":
                r.insert(0, "DUM")
            if side in ("both", "right") and r[-1] != "DUM":
                r.append("DUM")
        if kind in ("cap", "pnp") and len(comp["rows"]) > 1 and side == "both":      # a grid gets a full dummy ring
            n = max(len(r) for r in comp["rows"])
            for r in comp["rows"]:
                r += ["DUM"] * (n - len(r))
            if any(t != "DUM" for t in comp["rows"][0]):
                comp["rows"].insert(0, ["DUM"] * n)
            if any(t != "DUM" for t in comp["rows"][-1]):
                comp["rows"].append(["DUM"] * n)
        return self._after_geometry_change(component, before)

    def t_add_tap(self, component):
        comp = self._editable(component)
        before = self.eng.size(component)
        u = self.D.units[comp["devices"][0]]
        kind = u["type"]
        if kind == "pnp":
            raise EngineError("PNP cells carry their own base and collector rings (tied to the collector net); a PNP component needs no tap ring")
        body = self.D.ground if kind == "cap" else u["body"]
        if body is None:
            raise EngineError("no ground net found for the ring")
        want = {"type": "n" if kind == "pfet" else "p", "net": body}
        if comp["rings"] and comp["rings"][0]["type"] == want["type"]:
            comp["rings"][0]["net"] = body
            out = self._after_geometry_change(component, before)
            out["note"] = "this component already has its tap ring"
            return out
        comp["rings"].insert(0, want)
        return self._after_geometry_change(component, before)

    def t_add_guard_ring(self, component, type, net):
        comp = self._editable(component)
        before = self.eng.size(component)
        if net not in self.D.nets:
            raise EngineError(f"unknown net '{net}'. Supply nets: {self.D.notes['supply_nets']}")
        if any(r["type"] == type for r in comp["rings"]):
            raise EngineError(f"component {component} already has a '{type}' ring: {[r['type'] + ':' + r['net'] for r in comp['rings']]}")
        comp["rings"].append({"type": type, "net": net})
        return self._after_geometry_change(component, before)

    def t_set_style(self, component, supply=None, tracks=None, ring_gap=None, rows=None, vias=None, build=None):
        comp = self._editable(component)
        if (self.s.get("gen") or 0) < 2:
            raise EngineError("this layout was started with the earlier generators: its components have one style only")
        before = self.eng.size(component)
        new = {k: v for k, v in (("supply", supply), ("tracks", tracks), ("ring_gap", ring_gap), ("rows", rows), ("vias", vias), ("build", build))
               if v is not None}
        for k, v in new.items():
            if v not in self.eng.STYLE_KEYS[k]:
                raise EngineError(f"{k} must be one of {list(self.eng.STYLE_KEYS[k])}")
        if not new:
            raise EngineError("give at least one of supply, tracks, ring_gap, rows, vias, build")
        comp["style"] = {**(comp.get("style") or {}), **new}
        out = self._after_geometry_change(component, before)
        g = self.eng.gen(component)
        res = {**(out or {}), "style": self.eng.style(comp), "size_um": list(self.eng.size(component)), "size_before_um": list(before),
               "tracks": [{"net": b["net"], "kind": b["kind"], "y_um": b["y"]} for b in g["bars"]]}
        if self.eng.style(comp).get("build") == "grid":
            if g.get("build") == "grid":
                res["grid_build"] = {"nets_wired_inside_on": g.get("routed_on"), "pin_bars": len(g["bars"]),
                                     "note": "every net of this component is already joined inside it; route only what leaves the component"}
            else:
                res["grid_build"] = {"not_drawn_as_grid": getattr(self.eng, "grid_notes", {}).get(component, "not possible for this component"),
                                     "drawn_as": "array"}
        return res

    def _style_sizes(self, component):
        """The size of a component in every style: [{supply, tracks, ring_gap, size_um, area_um2, call}], smallest first."""
        comp = self.s["components"][component]
        if (self.s.get("gen") or 0) < 2 or self.eng.gen(component)["kind"] not in ("nfet", "pfet") or comp.get("cmos"):
            return []
        keep, out, seen = comp.get("style"), [], set()
        now = self.eng.style(comp)
        try:
            comp["style"] = {"build": "grid"}                # the grid build: one size (its rows carry their own tap strips)
            try:
                g = self.eng.gen(component)
                if g.get("build") == "grid":
                    w, h = g["size"]
                    out.append({"build": "grid", "size_um": [w, h], "area_um2": round(w * h, 1), "tracks_to_route": 0,
                                "nets_wired_inside": len({b["net"] for b in g["bars"]}),
                                "apply": f"set_style('{component}', build='grid')"})
            except EngineError:
                pass
            for ro in (("mirrored", "stacked") if len(comp["rows"]) > 1 else (now["rows"],)):
                for su in ("ring", "track"):
                    for tr in ("over", "one_per_net", "packed"):
                        for rg in ("tight", "wide"):
                            comp["style"] = {"supply": su, "tracks": tr, "ring_gap": rg, "rows": ro, "vias": now["vias"], "build": "array"}
                            try:
                                w, h = self.eng.size(component)
                            except EngineError:
                                continue
                            if (w, h) in seen:
                                continue
                            seen.add((w, h))
                            out.append({"supply": su, "tracks": tr, "ring_gap": rg, "rows": ro, "size_um": [w, h], "area_um2": round(w * h, 1),
                                        "tracks_to_route": len(self.eng.gen(component)["bars"]),
                                        "apply": f"set_style('{component}', supply='{su}', tracks='{tr}', ring_gap='{rg}'"
                                                 + (f", rows='{ro}'" if len(comp["rows"]) > 1 else "") + ")"})
        finally:
            if keep is None:
                comp.pop("style", None)
            else:
                comp["style"] = keep
        return sorted(out, key=lambda o: o["area_um2"])

    def t_remove_guard_ring(self, component):
        comp = self._editable(component)
        before = self.eng.size(component)
        if not comp["rings"]:
            raise EngineError(f"component {component} has no ring")
        comp["rings"].pop()
        return self._after_geometry_change(component, before)

    def t_set_box(self, component, x, y, w=None, h=None):
        comp = self._comp(component)
        cw, ch = self.eng.size(component)
        x, y = sn(float(x)), sn(float(y))
        w = cw if w is None else sn(float(w))
        h = ch if h is None else sn(float(h))
        if w < cw - 1e-6 or h < ch - 1e-6:
            raise EngineError(f"box {w} x {h} um is smaller than the component's real size {cw} x {ch} um (trial placement). "
                              "Omit w and h to use the real size, or change the array (n_rows) to change the shape.")
        box = {"x": x, "y": y, "w": w, "h": h}
        cf = self.eng.box_conflicts(component, box)
        if cf:
            raise EngineError(f"box for {component} at x {x}..{round(x + w, 3)}, y {y}..{round(y + h, 3)} " + "; ".join(cf) + ".")
        comp["box"] = box
        comp["offset"] = None
        self.store.version += 1
        self.arrangements.add(json.dumps({n: c.get("box") for n, c in sorted(self.s["components"].items())}, sort_keys=True))
        m = M.floorplan(self.eng)
        return {"component": component, "box": box, "x_range": [x, round(x + w, 3)], "y_range": [y, round(y + h, 3)],
                "layout": {k: m.get(k) for k in ("bbox_um", "aspect_ratio", "utilization") if k in m},
                "components_without_box": m["components_without_box"]}

    def _comp_nets(self, n):
        """The signal nets of a component (kept per component and device list: the search asks for them millions of times)."""
        devs = tuple(self.s["components"][n]["devices"])
        memo = self.__dict__.setdefault("_comp_nets_memo", {})
        if memo.get(n, (None,))[0] != devs:
            memo[n] = (devs, frozenset(net for d in devs for m_ in self.D.units[d]["members"]
                                       for net in terminals_of(self.D.devices[m_]).values() if self.D.net_type(net) != "supply"))
        return memo[n][1]

    def _arrange_boxes(self, grid, gap=None):
        """The boxes `arrange` gives for a grid of rows (bottom to top) of items (a component or a vertical stack): {name: box}.
        Nothing is changed."""
        names = [n for r in grid for it in r for n in it]
        g = max(0.0, float(gap)) if gap is not None else 0.3
        size = {n: self.eng.size(n) for n in names}
        nets_of = {n: self._comp_nets(n) for n in names}
        vg = lambda a, b: max(g, self.eng.min_gap(a, b))

        def hgap(A, B):
            """Two items side by side: the clearance, plus a routing channel (room for up to two met3 columns) if they share nets."""
            k = len(set().union(*[nets_of[a] for a in A]) & set().union(*[nets_of[b] for b in B]))
            return max([g] + [self.eng.min_gap(a, b) for a in A for b in B] + [min(0.8 * k + 0.6, 2.2) if k else 0.0])
        iw = lambda it: max(size[n][0] for n in it)
        ih = lambda it: sum(size[n][1] for n in it) + sum(vg(a, b) for a, b in zip(it, it[1:]))
        def gaps(r):
            """The gaps of a row; in a row whose items mirror each other in width (A B A') the two mirrored gaps are made equal,
            so the middle item stays on the axis even when only one neighbour shares a net with it."""
            gs = [hgap(a, b) for a, b in zip(r, r[1:])]
            if len(r) >= 3 and all(abs(iw(r[i]) - iw(r[-1 - i])) < 0.05 for i in range(len(r) // 2)):
                gs = [max(gs[i], gs[-1 - i]) for i in range(len(gs))]
            return gs
        G = [gaps(r) for r in grid]
        widths = [sum(iw(it) for it in r) + sum(G[i]) for i, r in enumerate(grid)]
        W = max(widths)
        y, out = 0.0, {}
        for i, r in enumerate(grid):
            if i:
                y += max([g] + [self.eng.min_gap(a, b) for A in grid[i - 1] for a in A[-1:] for B in r for b in B[:1]]
                         + [self.eng.min_gap(a, b) for A in grid[i - 1] for a in A for B in r for b in B])
            h = max(ih(it) for it in r)
            x = (W - widths[i]) / 2
            for j, it in enumerate(r):
                if j:
                    x += G[i][j - 1]
                yy = y + (h - ih(it)) / 2
                for k, n in enumerate(it):
                    if k:
                        yy += vg(it[k - 1], n)
                    out[n] = {"x": sn(x + (iw(it) - size[n][0]) / 2), "y": sn(yy), "w": size[n][0], "h": size[n][1]}
                    yy += size[n][1]
                x += iw(it)
            y += h
        return out

    def _shape_choices(self, name, limit=4):
        """The shapes a component can take in the floorplan stage: [(rows, (w, h), make_array call or None for the current one)]."""
        comp, D = self.s["components"][name], self.D
        cur = [list(r) for r in comp["rows"]]
        out, seen = [(cur, self.eng.size(name), None)], {self.eng.size(name)}
        if comp.get("cmos") or (comp.get("fixed") and not (self.stage == "compaction" and D.units[comp["devices"][0]]["type"] in ("res", "cap"))):
            return out                                              # after the placement only the resistors and capacitors change shape
        kind = D.units[comp["devices"][0]]["type"]
        total = sum(D.units[t]["count"] for t in comp["devices"])
        matched = any(d in D.matched_devices() for d in comp["devices"])
        ref = next((d for d in comp["devices"] if kind in ("nfet", "pfet") and D.devices[d]["G"] == D.devices[d]["D"]), None)
        has_dum = any(t == "DUM" for r in cur for t in r)
        top = {"cap": min(total, 8), "pnp": min(total, 6), "res": max(1, min(total // 2, 6))}.get(kind, min(4, max(1, total // 2)))
        w1, h1 = out[0][1] if len(cur) == 1 else (out[0][1][0] * len(cur), out[0][1][1] / len(cur))
        tries = self._row_counts(comp, kind, total, top, (w1, h1))
        if len(tries) > top:
            limit = max(limit, 6)
        try:
            for nr in tries:
                try:
                    rows, _ = self._trial_rows(comp["devices"], "common_centroid" if matched else "sequential", nr, True if matched else has_dum, ref=ref)
                    comp["rows"] = rows
                    sz = self.eng.size(name)
                except (ValueError, EngineError):
                    continue
                if sz not in seen:
                    seen.add(sz)
                    out.append((rows, sz, f"make_array('{name}', n_rows={nr}, dummies={'true' if (matched or has_dum) else 'false'})"))
        finally:
            comp["rows"] = cur
        if len(out) > limit:                                    # keep the current shape and the spread of the others (smallest to largest rows)
            rest = out[1:]
            pick = sorted({round(i * (len(rest) - 1) / (limit - 2)) for i in range(limit - 1)})
            out = [out[0]] + [rest[i] for i in pick]
        return out[:limit]

    def _column_boxes(self, centre, sides, loose, loose_at, align, gap=None):
        """A floorplan in three columns about one vertical axis. centre: the items stacked on the axis, bottom to top (an item is one
        component, or two of the same size side by side). sides: [(a, b)] partners of the same size, a in the left column and b
        at the same height in the right column. loose: components without a partner; loose_at 'left_bottom' / 'left_top' puts
        them into the left column (the right column keeps the heights of its partners), 'top' / 'bottom' into a row of their own.
        align: 'bottom' or 'center' of the side columns against the centre column. Returns {name: box}."""
        g = max(0.0, float(gap)) if gap is not None else 0.3
        size = lambda n: self.eng.size(n)
        vg = lambda a, b: max(g, self.eng.min_gap(a, b))
        nets_of = self._comp_nets

        def hgap(a, b):
            k = len(nets_of(a) & nets_of(b))
            return max(g, self.eng.min_gap(a, b), min(0.8 * k + 0.6, 2.2) if k else 0.0)
        out = {}
        # centre column
        cw = [sum(size(n)[0] for n in it) + (hgap(it[0], it[1]) if len(it) == 2 else 0.0) for it in centre]
        Wc = max(cw) if cw else 0.0
        ych, y = [], 0.0
        for i, it in enumerate(centre):
            if i:
                y += max(vg(a, b) for a in centre[i - 1] for b in it)
            ych.append(y)
            y += max(size(n)[1] for n in it)
        Hc = y
        # left column: loose components (if asked) and the left partners; the right partners copy the heights
        left = ([("L", n) for n in loose] if loose_at == "left_bottom" else []) + [("P", k) for k in range(len(sides))] \
            + ([("L", n) for n in loose] if loose_at == "left_top" else [])
        ys, y, prev = {}, 0.0, None
        for kind_, v in left:
            n = v if kind_ == "L" else sides[v][0]
            if prev:
                y += vg(prev, n)
            ys[(kind_, v)] = y
            y += size(n)[1]
            prev = n
        Hs = y
        Ws = max([size(sides[k][0])[0] for k in range(len(sides))] + [size(n)[0] for n in loose if loose_at.startswith("left")] + [0.0])
        allc = [n for it in centre for n in it]
        side_names = [x for pr in sides for x in pr] + (list(loose) if loose_at.startswith("left") else [])
        gs = max([hgap(a, c) for a in side_names for c in allc] + [g]) if side_names and allc else 0.0
        dy_s = max(0.0, (Hc - Hs) / 2) if align == "center" else 0.0
        dy_c = max(0.0, (Hs - Hc) / 2) if align == "center" else 0.0
        x_c = (Ws + gs) if side_names else 0.0
        for i, it in enumerate(centre):
            x = x_c + (Wc - cw[i]) / 2
            for j, n in enumerate(it):
                if j:
                    x += hgap(it[0], it[1])
                h_it = max(size(m)[1] for m in it)
                out[n] = {"x": sn(x), "y": sn(ych[i] + dy_c + (h_it - size(n)[1]) / 2), "w": size(n)[0], "h": size(n)[1]}
                x += size(n)[0]
        for (kind_, v), yy in ys.items():
            if kind_ == "L":
                out[v] = {"x": sn((Ws - size(v)[0]) / 2), "y": sn(yy + dy_s), "w": size(v)[0], "h": size(v)[1]}
            else:
                a_, b_ = sides[v]
                out[a_] = {"x": sn((Ws - size(a_)[0]) / 2), "y": sn(yy + dy_s), "w": size(a_)[0], "h": size(a_)[1]}
                out[b_] = {"x": sn(x_c + Wc + gs + (Ws - size(b_)[0]) / 2), "y": sn(yy + dy_s), "w": size(b_)[0], "h": size(b_)[1]}
        if loose and loose_at in ("top", "bottom"):                  # a row of their own, centred on the axis
            Wtot = (2 * (Ws + gs) if side_names else 0.0) + Wc
            lw = sum(size(n)[0] for n in loose) + sum(hgap(a, b) for a, b in zip(loose, loose[1:]))
            lh = max(size(n)[1] for n in loose)
            body = list(out)
            gapv = max([vg(a, b) for a in loose for b in body] + [g]) if body else 0.0
            top_y = max([out[n]["y"] + out[n]["h"] for n in body] + [0.0])
            if loose_at == "bottom":
                for n in body:
                    out[n]["y"] = sn(out[n]["y"] + lh + gapv)
            x = max(0.0, (Wtot - lw) / 2)
            if lw > Wtot:                                            # the row is the widest thing: everything else moves to its middle
                for n in body:
                    out[n]["x"] = sn(out[n]["x"] + (lw - Wtot) / 2)
            for i, n in enumerate(loose):
                if i:
                    x += hgap(loose[i - 1], n)
                out[n] = {"x": sn(x), "y": sn(0.0 if loose_at == "bottom" else top_y + gapv), "w": size(n)[0], "h": size(n)[1]}
                x += size(n)[0]
        return out

    def _arrange_key(self, shapes, gap):
        """What the arrangement search depends on, as a hash: the layout state without the boxes (the search lays every
        component out anew), the arguments and the limits of the search."""
        st = {k: v for k, v in self.s.items() if k not in ("history", "next_id", "stage", "components")}
        st["components"] = [[n, {k: v for k, v in c.items() if k not in ("box", "offset")}] for n, c in self.s["components"].items()]
        txt = json.dumps([st, bool(shapes), gap, C.ARRANGE_SECONDS, C.ARRANGE_CUTS, C.ARRANGE_CUTS_PRUNED, self.D.name, K.rules()], default=str)
        return hashlib.sha1(txt.encode()).hexdigest()[:24]

    def _arrange_cached(self, shapes, gap):
        """The arrangement search, run once per set of components and shapes: a second call on the same content (to apply an
        option after listing them, by another worker of the same floorplan round, in a later round) takes the stored answer.
        The store is a folder (self.arrange_cache, shared by the workers of a run: one file per search); a search that another
        process has under way is waited for instead of being run a second time. -> (results, searched, limited)."""
        st = self.arrange_stats
        key = self._arrange_key(shapes, gap)
        d = self.arrange_cache
        path = os.path.join(d, key + ".json") if d else None

        def load():
            if key in self._arrange_mem:
                return self._arrange_mem[key]
            if path and os.path.exists(path):
                try:
                    return json.load(open(path))
                except Exception:
                    return None
            return None
        t0 = time.time()
        got, mine = load(), None
        if got is None and path:
            os.makedirs(d, exist_ok=True)
            lock = path[:-5] + ".lock"
            while got is None:
                try:
                    fd = os.open(lock, os.O_CREAT | os.O_EXCL | os.O_WRONLY)
                    os.write(fd, str(os.getpid()).encode())
                    os.close(fd)
                    mine = lock
                    break
                except FileExistsError:
                    pass
                try:                                             # another process searches the same content: wait for its answer
                    pid = int(open(lock).read().strip() or 0)
                    os.kill(pid, 0)
                    alive = pid != os.getpid()
                except (OSError, ValueError):
                    alive = False
                if not alive or time.time() - t0 > C.ARRANGE_SECONDS + 60:
                    try:
                        os.remove(lock)                          # it ended without an answer (a worker stopped early)
                    except OSError:
                        pass
                    if time.time() - t0 > C.ARRANGE_SECONDS + 60:
                        break
                    continue
                time.sleep(0.25)
                got = load()
                if got is not None:
                    st["waited"] += 1
        if got is not None:
            st["reused"] += 1
            st["seconds_saved"] = round(st["seconds_saved"] + max(0.0, got.get("seconds", 0.0) - (time.time() - t0)), 1)
            self._arrange_mem[key] = got
            return [dict(o) for o in got["results"]], got["searched"], set(got["limited"])
        try:
            results, searched, limited = self._arrange_search(shapes, gap)
            got = {"results": results, "searched": searched, "limited": sorted(limited), "seconds": round(time.time() - t0, 2)}
            got = json.loads(json.dumps(got))                   # what a later call reads back from the file, also for this one
            self._arrange_mem[key] = got
            st["searched"] += 1
            st["seconds_searching"] = round(st["seconds_searching"] + got["seconds"], 1)
            if path:
                tmp = f"{path}.{os.getpid()}.tmp"
                json.dump(got, open(tmp, "w"))
                os.replace(tmp, path)
        finally:
            if mine:
                try:
                    os.remove(mine)
                except OSError:
                    pass
        return [dict(o) for o in got["results"]], got["searched"], set(got["limited"])

    def _arrange_search(self, shapes=True, gap=None):
        """The search of arrange_options (see there). The layout state is left as it was. -> (results, searched, limited)."""
        import heapq, itertools, math
        t_end = time.time() + C.ARRANGE_SECONDS
        limited = set()

        class _TimeUp(Exception):
            pass
        comps = self.s["components"]
        names = list(comps)
        keep = {nm: ([list(r) for r in c["rows"]], dict(c["box"]) if c.get("box") else None, c.get("offset")) for nm, c in comps.items()}
        ver = self.store.version
        try:
            flow = [c for c in self.t_flow_order()["datapath_order"] if c in comps]
        except Exception:
            flow = []
        flow += [n for n in names if n not in flow]
        kind = lambda n: self.eng.gen(n)["kind"]
        matched = {n for n in names if any(d in self.D.matched_devices() for d in comps[n]["devices"])}
        R5, R8 = K.rules()["FP-05"], K.rules()["FP-08"]
        if C.BALANCE and (self.s.get("gen") or 0) >= 5 and self.D.matched_net_pairs():      # as rule FP-05 / FP-08 judge such a design:
            R5 = {**R5, "aspect_min": float(R5.get("aspect_min_matched_nets", 0.15))}        # one axis exactly, a tall stack allowed
            R8 = {**R8, "max_symmetry_error_um": float(R8.get("max_symmetry_error_um_matched_nets", 0.02))}
        choices = {n: (self._shape_choices(n) if shapes else [([list(r) for r in comps[n]["rows"]], self.eng.size(n), None)]) for n in names}
        targets = sorted({round(sz[1], 1) for n in names for _, sz, _ in choices[n]})
        combos, seen_c = [], set()
        for T in [None] + targets:              # shapes as they are, then every component at the shape whose height is nearest to a common target
            pick = {n: (0 if T is None else min(range(len(choices[n])), key=lambda i: (abs(choices[n][i][1][1] - T), i))) for n in names}
            key = tuple(pick[n] for n in names)
            if key not in seen_c:
                seen_c.add(key)
                combos.append(pick)
        results, searched = [], 0
        fz = self.eng.frozen()                  # sizes and clearances by component name while the shapes of a set stay as they are
        fz.__enter__()
        try:
            for ci, pick in enumerate(combos[:10]):
                now_ = time.time()
                t_combo = now_ + max(0.0, t_end - now_) / (len(combos[:10]) - ci)       # every set of shapes gets its share of the time left

                def tick(frac=1.0):
                    if time.time() > t_combo - (1.0 - frac) * (t_combo - now_):
                        limited.add("time")
                        raise _TimeUp()
                for n in names:
                    comps[n]["rows"] = [list(r) for r in choices[n][pick[n]][0]]
                fz.reset()
                size = {n: self.eng.size(n) for n in names}
                same = lambda a, b: abs(size[a][0] - size[b][0]) < 0.05 and abs(size[a][1] - size[b][1]) < 0.05
                cands = []                                           # (description, boxes)
                # (a) columns about one axis
                M_, U_ = [n for n in flow if n in matched], [n for n in flow if n not in matched]
                pairs, used = [], set()
                for grp in (M_, U_):
                    for a_ in grp:
                        if a_ in used:
                            continue
                        b_ = next((x for x in grp if x != a_ and x not in used and same(a_, x)), None)
                        if b_:
                            used |= {a_, b_}
                            pairs.append((a_, b_))
                singles_m = [n for n in M_ if n not in used]
                loose = [n for n in U_ if n not in used]
                stack_orders = {json.dumps(o): o for o in (singles_m, sorted(singles_m, key=lambda n: (kind(n) == "pfet", flow.index(n))),
                                                           sorted(singles_m, key=lambda n: -size[n][0]))}.values()
                np_ = len(pairs)
                if np_ <= 6:
                    masks = list(itertools.product((0, 1), repeat=np_))                # 1 = this pair goes to the side columns
                else:                                                                  # 2^n is out of reach: the first or the last 1..3 pairs
                    limited.add("pairs")
                    masks = [(0,) * np_] + [tuple(int(i < j) for i in range(np_)) for j in (1, 2, 3)] + [tuple(int(i >= np_ - j) for i in range(np_)) for j in (1, 2, 3)]
                try:
                  for cen in stack_orders:
                    for mask in masks:
                      side0 = [p_ for p_, m_ in zip(pairs, mask) if m_]
                      inrow = [list(p_) for p_, m_ in zip(pairs, mask) if not m_]
                      for side in (itertools.permutations(side0) if len(side0) <= 3 else [tuple(side0)]):
                        side = list(side)
                        for centre in ([[n] for n in cen] + inrow, inrow + [[n] for n in cen]):
                            if not centre:
                                continue
                            for loose_at in (("top", "bottom", "left_bottom", "left_top") if loose else ("top",)):
                                for align in ("bottom", "center"):
                                    tick(0.5)
                                    try:
                                        bx = self._column_boxes(centre, side, loose, loose_at, align, gap)
                                    except Exception:
                                        continue
                                    if len(bx) == len(names):
                                        cands.append(({"columns": {"left": ([*loose] if loose_at == "left_bottom" else []) + [p_[0] for p_ in side]
                                                                   + ([*loose] if loose_at == "left_top" else []),
                                                                   "centre": [(it[0] if len(it) == 1 else it) for it in centre], "right": [p_[1] for p_ in side],
                                                                   "row_of_its_own": {loose_at: loose} if loose and loose_at in ("top", "bottom") else None}}, bx))
                except _TimeUp:
                    pass
                # (b) every cut of a few orders into rows
                orders = [flow, flow[::-1], sorted(flow, key=lambda n: (kind(n) == "pfet", flow.index(n))), sorted(flow, key=lambda n: (-size[n][1], flow.index(n)))]

                def variants(row):
                    out_ = [[[n] for n in row]]
                    hmax = max(size[n][1] for n in row)
                    st, i = [], 0
                    while i < len(row):
                        grp = [row[i]]
                        while i + 1 < len(row) and sum(size[n][1] for n in grp) + size[row[i + 1]][1] + 0.6 <= hmax and size[row[i]][1] < 0.75 * hmax:
                            i += 1
                            grp.append(row[i])
                        st.append(grp)
                        i += 1
                    if any(len(x) > 1 for x in st):
                        out_.append(st)
                    return out_
                nn = len(names)
                kmax = nn if R5["aspect_min"] < 0.3 else min(nn, 5)       # a design drawn about one axis may be ONE stack, however many rows
                full = len(orders) * sum(math.comb(nn - 1, k - 1) for k in range(1, kmax + 1)) <= C.ARRANGE_CUTS
                quota = max(8, C.ARRANGE_CUTS_PRUNED // (len(orders) * kmax))

                def outline(order, cuts):
                    """Estimate for a cut into rows: (outside the allowed aspect ratio, area)."""
                    W = H = 0.0
                    for a_, b_ in zip((0,) + cuts, cuts + (nn,)):
                        W = max(W, min(sum(max(size[n][0] for n in it) for it in v_) + 0.3 * (len(v_) - 1) for v_ in variants(order[a_:b_])))
                        H += max(size[n][1] for n in order[a_:b_]) + 0.3
                    return (not R5["aspect_min"] * 0.7 <= W / H <= R5["aspect_max"] * 1.4, W * H)
                try:
                  for order in orders:
                    for k in range(1, kmax + 1):
                        n_k = math.comb(nn - 1, k - 1)
                        all_cuts = itertools.combinations(range(1, nn), k - 1)
                        if not full and n_k > quota:
                            limited.add("cuts")
                            all_cuts = heapq.nsmallest(quota, itertools.islice(all_cuts, 0, None, max(1, n_k // 40000)), key=lambda c_: outline(order, c_))
                        for cuts in all_cuts:
                            tick()
                            rows = [order[a_:b_] for a_, b_ in zip((0,) + cuts, cuts + (nn,))]
                            for g_ in itertools.islice(itertools.product(*[variants(r) for r in rows]), 4):
                                grid = [list(r) for r in g_]
                                cands.append(({"rows": [[(it[0] if len(it) == 1 else it) for it in r] for r in grid]}, self._arrange_boxes(grid, gap)))
                except _TimeUp:
                    pass
                nets_c = {}
                for n in names:
                    for d_ in comps[n]["devices"]:
                        for m_ in self.D.units[d_]["members"]:
                            for net in terminals_of(self.D.devices[m_]).values():
                                if self.D.net_type(net) != "supply":
                                    nets_c.setdefault(net, set()).add(n)
                wnet = {net: (3.0 if self.D.nets.get(net, {}).get("sensitive") else 1.0) for net in nets_c}

                def hpwl(bx):
                    """Half perimeter of the component centres on each net (sensitive nets count three times)."""
                    t = 0.0
                    for net, cs in nets_c.items():
                        if len(cs) > 1:
                            xs = [bx[c]["x"] + bx[c]["w"] / 2 for c in cs]
                            ys = [bx[c]["y"] + bx[c]["h"] / 2 for c in cs]
                            t += wnet[net] * (max(xs) - min(xs) + max(ys) - min(ys))
                    return t
                cheap, seen = [], set()
                for desc, bx in cands:
                    key = json.dumps(sorted((n, b["x"], b["y"]) for n, b in bx.items()))
                    if key in seen:
                        continue
                    seen.add(key)
                    x0, y0 = min(b["x"] for b in bx.values()), min(b["y"] for b in bx.values())
                    W = max(b["x"] + b["w"] for b in bx.values()) - x0
                    H = max(b["y"] + b["h"] for b in bx.values()) - y0
                    if R5["aspect_min"] * 0.7 <= W / H <= R5["aspect_max"] * 1.4:
                        mb = [(n, (bx[n]["x"], bx[n]["y"], bx[n]["x"] + bx[n]["w"], bx[n]["y"] + bx[n]["h"])) for n in names if n in matched]
                        cheap.append((M.symmetry_error(mb)["error_um"] > R8["max_symmetry_error_um"], W * H, hpwl(bx), desc, bx))
                searched += len(seen)
                amin = min((c[1] for c in cheap if not c[0]), default=min((c[1] for c in cheap), default=1.0))
                # symmetric first; areas within 4 % of each other count as equal, and among those the shortest nets win
                cheap.sort(key=lambda c: (c[0], int(c[1] / (0.04 * amin)), c[2]))
                for _, area, _wl, desc, bx in cheap[:20]:
                    for nm, b in bx.items():
                        comps[nm]["box"], comps[nm]["offset"] = dict(b), None
                    self.store.version += 1
                    res = K.floorplan(self.eng)
                    m = M.floorplan(self.eng)
                    results.append({**desc, "shape_changes": [choices[n][pick[n]][2] for n in names if choices[n][pick[n]][2]],
                                    "_shapes": {n: [list(r) for r in comps[n]["rows"]] for n in names if pick[n]}, "_boxes": {n: dict(b) for n, b in bx.items()},
                                    "width_um": m.get("width_um"), "height_um": m.get("height_um"), "area_um2": m.get("area_um2"),
                                    "utilization": m.get("utilization"), "wirelength_estimate_um": m.get("wirelength_estimate_um"),
                                    "hard_rules_failing": sorted({r["id"] for r in res if r["status"] == "FAIL"}),
                                    "warnings": sorted({r["id"] for r in res if r["status"] == "WARN"})})
        finally:
            fz.__exit__()
            for nm, (rows, b, off) in keep.items():
                comps[nm]["rows"], comps[nm]["box"], comps[nm]["offset"] = rows, b, off
            self.store.version = ver
        return results, searched, limited

    def t_arrange_options(self, max_options=4, apply=None, shapes=True, gap=None):
        """Search for a compact floorplan that passes the hard rules: shapes of the components (number of rows) and their arrangement
        together. Per set of shapes it tries (a) column floorplans about one vertical axis: the matched components stacked on the
        axis, partners of equal size mirrored left and right at the same height, components without a partner in a row of their
        own or in the left column; (b) orders of all components (signal flow, its reverse, NMOS below PMOS, tall first) cut into
        rows in every way, with short neighbours stacked. The most compact are measured with the floorplan rules. `apply` = the
        number of an option: its shapes and boxes are put in place.

        Small layouts are searched in full. From about 14 components on the number of ways to cut an order into rows explodes
        (29 components: 24,000 cuts per order, a search of hours), so then only the cuts with the smallest estimated outline are
        laid out per order and number of rows, and of many equal pairs only the first or last one to three go to the side
        columns. A time limit (C.ARRANGE_SECONDS) is the last resort; the answer says when either limit was used."""
        comps = self.s["components"]
        names = list(comps)
        if len(names) < 2:
            raise EngineError("arrange_options needs at least two components")
        results, searched, limited = self._arrange_cached(shapes, gap)
        if all(c.get("box") for c in comps.values()):              # the floorplan as it is competes too: the search must not offer worse
            res0, m0 = K.floorplan(self.eng), M.floorplan(self.eng)
            results.append({"current": True, "shape_changes": [], "_shapes": {}, "_boxes": {n: dict(c["box"]) for n, c in comps.items()},
                            "width_um": m0.get("width_um"), "height_um": m0.get("height_um"), "area_um2": m0.get("area_um2"),
                            "utilization": m0.get("utilization"), "wirelength_estimate_um": m0.get("wirelength_estimate_um"),
                            "hard_rules_failing": sorted({r["id"] for r in res0 if r["status"] == "FAIL"}),
                            "warnings": sorted({r["id"] for r in res0 if r["status"] == "WARN"})})
        a0 = min((o["area_um2"] for o in results if o["area_um2"]), default=1.0)
        results.sort(key=lambda o: (len(o["hard_rules_failing"]), int((o["area_um2"] or 1e9) / (0.04 * a0)), len(o["warnings"]),
                                    not o.get("current"), o["wirelength_estimate_um"] or 1e9))
        best, sig = [], set()
        for o in results:
            k_ = (o["area_um2"], o["width_um"], tuple(o["hard_rules_failing"]), tuple(o["shape_changes"]))      # one option per distinct outline
            if k_ not in sig:
                sig.add(k_)
                best.append(o)
            if len(best) >= max(1, int(max_options)):
                break
        now = M.floorplan(self.eng) if all(c.get("box") for c in comps.values()) else {}
        out = {"searched": searched, "measured_with_the_rules": len(results),
               "now": {k: now.get(k) for k in ("width_um", "height_um", "area_um2", "utilization")} if now else None}
        if limited:
            why = {"cuts": "of the ways to cut an order into rows only the most compact were laid out",
                   "pairs": "of the equal pairs only the first or last one to three were tried in the side columns",
                   "time": f"the time limit of {C.ARRANGE_SECONDS:g} s ended it"}
            out["search_limited"] = f"{len(names)} components are too many to try every arrangement: " + "; ".join(why[k] for k in sorted(limited)) \
                + ". Calling it again gives the same answer; change shapes (make_array) or merge components to get other options."
        if apply:
            k_ = int(apply)
            if not 1 <= k_ <= len(best):
                raise EngineError(f"apply must be between 1 and {len(best)}")
            o = best[k_ - 1]
            if o.get("current"):
                out.update(applied=k_, note_on_apply="option %d is the floorplan as it is: nothing found is better, so nothing was changed" % k_)
            for nm, rows in o["_shapes"].items():
                comps[nm]["rows"] = [list(r) for r in rows]
            for nm, bx in o["_boxes"].items():
                comps[nm]["box"], comps[nm]["offset"] = dict(bx), None
            self.store.version += 1
            self.arrangements.add(json.dumps({n: c.get("box") for n, c in sorted(comps.items())}, sort_keys=True))
            m, res = M.floorplan(self.eng), K.floorplan(self.eng)
            out.update(applied=k_, shape_changes=o["shape_changes"], boxes={n: comps[n]["box"] for n in names},
                       layout={k: m.get(k) for k in ("bbox_um", "width_um", "height_um", "aspect_ratio", "aspect_ratio_with_channel", "utilization", "symmetry")},
                       rules=K.summarise(res), failing=[{k: r.get(k) for k in ("id", "rule", "measured", "threshold", "fix")} for r in res if r["status"] == "FAIL"])
        opts = []
        for i, o in enumerate(best):
            o = {k: v for k, v in o.items() if not k.startswith("_")}
            o["option"] = i + 1
            if o.get("current"):
                o["how"] = "this is the floorplan as it is: keep it" + (" (nothing found is better)" if i == 0 else "")
                opts.append(o)
                continue
            o["how"] = f"arrange_options(apply={i + 1}) puts it in place" + (" (it changes shapes: " + "; ".join(o["shape_changes"]) + ")" if o["shape_changes"] else "") \
                + (". By hand: arrange(rows=" + json.dumps(o["rows"]) + ")" if "rows" in o and not o["shape_changes"] else "")
            opts.append(o)
        out["options"] = opts
        out["note"] = ("fewest hard rules failing first, then smallest area (areas within 4 % count as equal: fewer warnings and shorter nets "
                       "decide). 'columns' = matched components stacked on one axis with equal-size "
                       "partners mirrored left and right; 'rows' = what arrange(rows=...) draws.")
        return out

    def t_arrange(self, rows, gap=None):
        if not rows or not all(isinstance(r, list) and r for r in rows):
            raise EngineError("rows must be a list of non-empty lists, bottom row first, e.g. [['TAIL'], ['DP'], ['LOAD']]")
        # an item of a row is a component, or a list of components = a vertical stack (bottom to top) standing in that row
        grid = [[(list(it) if isinstance(it, list) else [it]) for it in r] for r in rows]
        names = [n for r in grid for it in r for n in it]
        for n in names:
            self._comp(n)
        if len(set(names)) != len(names):
            raise EngineError("a component appears twice in rows")
        rest = [n for n in self.s["components"] if n not in names]
        if rest:
            raise EngineError(f"arrange places all components at once; missing: {rest}")
        for n, bx in self._arrange_boxes(grid, gap).items():
            self.s["components"][n]["box"] = bx
            self.s["components"][n]["offset"] = None
        self.store.version += 1
        self.arrangements.add(json.dumps({n: c.get("box") for n, c in sorted(self.s["components"].items())}, sort_keys=True))
        m = M.floorplan(self.eng)
        return {"component": component, "box": box, "x_range": [x, round(x + w, 3)], "y_range": [y, round(y + h, 3)],
                "layout": {k: m.get(k) for k in ("bbox_um", "aspect_ratio", "utilization") if k in m},
                "components_without_box": m["components_without_box"]}

    def t_arrange(self, rows, gap=None):
        if not rows or not all(isinstance(r, list) and r for r in rows):
            raise EngineError("rows must be a list of non-empty lists, bottom row first, e.g. [['TAIL'], ['DP'], ['LOAD']]")
        # an item of a row is a component, or a list of components = a vertical stack (bottom to top) standing in that row
        grid = [[(list(it) if isinstance(it, list) else [it]) for it in r] for r in rows]
        names = [n for r in grid for it in r for n in it]
        for n in names:
            self._comp(n)
        if len(set(names)) != len(names):
            raise EngineError("a component appears twice in rows")
        rest = [n for n in self.s["components"] if n not in names]
        if rest:
            raise EngineError(f"arrange places all components at once; missing: {rest}")
        g = max(0.0, float(gap)) if gap is not None else 0.3
        size = {n: self.eng.size(n) for n in names}
        nets_of = {n: self._comp_nets(n) for n in names}
        vg = lambda a, b: max(g, self.eng.min_gap(a, b))

        def hgap(A, B):
            """Two items side by side: the clearance, plus a routing channel (room for up to two met3 columns) if they share nets."""
            k = len(set().union(*[nets_of[a] for a in A]) & set().union(*[nets_of[b] for b in B]))
            return max([g] + [self.eng.min_gap(a, b) for a in A for b in B] + [min(0.8 * k + 0.6, 2.2) if k else 0.0])
        iw = lambda it: max(size[n][0] for n in it)
        ih = lambda it: sum(size[n][1] for n in it) + sum(vg(a, b) for a, b in zip(it, it[1:]))
        widths = [sum(iw(it) for it in r) + sum(hgap(a, b) for a, b in zip(r, r[1:])) for r in grid]
        W = max(widths)
        y = 0.0
        for i, r in enumerate(grid):
            if i:
                y += max([g] + [self.eng.min_gap(a, b) for A in grid[i - 1] for a in A[-1:] for B in r for b in B[:1]]
                         + [self.eng.min_gap(a, b) for A in grid[i - 1] for a in A for B in r for b in B])
            h = max(ih(it) for it in r)
            x = (W - widths[i]) / 2
            for j, it in enumerate(r):
                if j:
                    x += hgap(r[j - 1], it)
                yy = y + (h - ih(it)) / 2
                for k, n in enumerate(it):
                    if k:
                        yy += vg(it[k - 1], n)
                    self.s["components"][n]["box"] = {"x": sn(x + (iw(it) - size[n][0]) / 2), "y": sn(yy), "w": size[n][0], "h": size[n][1]}
                    self.s["components"][n]["offset"] = None
                    yy += size[n][1]
                x += iw(it)
            y += h
        self.store.version += 1
        sig = json.dumps({n: c.get("box") for n, c in sorted(self.s["components"].items())}, sort_keys=True)
        again = sig in self.arrangements
        self.arrangements.add(sig)
        m = M.floorplan(self.eng)
        res = K.floorplan(self.eng)
        out = {"boxes": {n: self.s["components"][n]["box"] for n in names},
               "layout": {k: m.get(k) for k in ("bbox_um", "width_um", "height_um", "aspect_ratio", "aspect_ratio_with_channel", "utilization", "symmetry")},
               "rules": K.summarise(res),
               "failing": [{k: r.get(k) for k in ("id", "rule", "measured", "threshold", "fix")} for r in res if r["status"] == "FAIL"]}
        # arranging by hand without getting anywhere: say so, point to the search, and after a while end the episode
        score = (len(out["rules"]["hard_failures"]), -round(m.get("utilization") or 0.0, 3))
        best = getattr(self, "_arr_best", None)
        if best is None or score < best:
            self._arr_best, self._arr_since = score, 0
        else:
            self._arr_since = getattr(self, "_arr_since", 0) + 1
        if out["failing"] and (again or self._arr_since >= 3):
            out["note"] = (("You have had exactly this arrangement before. " if again else "")
                           + f"{self._arr_since} arrange calls in a row without fewer failing rules or a tighter floorplan. Stop arranging by hand: "
                             "arrange_options searches shapes and arrangements together; arrange_options(apply=1) puts the best one in place.")
        if out["failing"] and self._arr_since >= 8:
            self.no_progress = (f"{self._arr_since} arrange calls in a row changed nothing for the better; the episode ends here and the best "
                                "arrangement so far is kept by the review loop")
        return out

    def t_align(self, components, axis, at=None):
        comps = [self._comp(n) for n in components]
        if any(not c.get("box") for c in comps):
            raise EngineError("every component needs a box before it can be aligned (set_box first)")
        k, dim = ("x", "w") if axis == "x" else ("y", "h")
        if at is None:
            big = max(comps, key=lambda c: c["box"][dim])
            at = big["box"][k] + big["box"][dim] / 2
        old = {n: dict(self.s["components"][n]["box"]) for n in components}
        for n in components:
            b = self.s["components"][n]["box"]
            b[k] = sn(float(at) - b[dim] / 2)
        self.store.version += 1
        for n in components:
            cf = self.eng.box_conflicts(n, self.s["components"][n]["box"])
            if cf:
                raise EngineError(f"aligning would make {n} " + "; ".join(cf) + ". Separate the boxes along the other axis first.")
        self.arrangements.add(json.dumps({n: c.get("box") for n, c in sorted(self.s["components"].items())}, sort_keys=True))
        m = M.floorplan(self.eng)
        return {"axis": axis, "at": round(float(at), 3), "boxes": {n: self.s["components"][n]["box"] for n in components},
                "moved": {n: [old[n][k], self.s["components"][n]["box"][k]] for n in components},
                "layout": {k2: m.get(k2) for k2 in ("bbox_um", "aspect_ratio", "utilization", "symmetry") if k2 in m}}

    # ------------------------------------------------------------------ single moves after the placement (ola/compact.py)
    def _moves_ok(self):
        if self.stage == "routing" and not getattr(self, "moves_allowed", False):
            raise EngineError("components are not moved in this routing round: route with the placement as it is (the flow opens a round for "
                              "placement moves when a net is long because of where its components stand)")

    def _ripup_after_move(self, moved):
        """After components changed place in a routed layout: the wires of every net with a terminal or ring on a moved component
        go, and the wires of other nets that cross its new place; current straps stay. moved = {component: (rect before, rect after)}.
        Returns what the worker has to route again."""
        from . import compact as CP
        from .engine import expand, overlap
        if not (self.s.get("wires") or self.s.get("vias")):
            return {}
        nets, new = set(), [expand(r1, 0.3) for _, r1 in moved.values()]
        for n in moved:
            nets |= CP.all_nets(self, n)
        for w in self.s["wires"]:
            if any(overlap(w["rect"], q) for q in new):
                if w.get("strap"):
                    raise EngineError(f"the new place lies under the current strap of {w['net']} (strap_net): choose a place clear of the straps")
                nets.add(w["net"])
        for v in self.s["vias"]:
            if not v.get("strap") and any(overlap(v["box"], q) for q in new):
                nets.add(v["net"])
        routed = {w["net"] for w in self.s["wires"] if not w.get("strap")} | {v["net"] for v in self.s["vias"] if not v.get("strap")}
        gone = {net: self.eng.clear_routes(net) for net in sorted(nets & routed)}
        self._complete_tried = None
        out = {"wires_removed_of_nets": sorted(gone), "shapes_removed": sum(gone.values())}
        if gone:
            out["route_again"] = (f"auto_route(nets={json.dumps(sorted(gone))}) routes exactly these nets again (critical ones first in the list); "
                                  "a net with current straps keeps its straps: sense_wire / auto_route join the moved component to them")
        return out

    def _to_origin(self):
        """Before routing: the boxes back to the first quadrant at the origin (FP-07) after a move freed the left or bottom edge."""
        bx = [c["box"] for c in self.s["components"].values() if c.get("box")]
        if self.s.get("wires") or not bx:
            return
        x0, y0 = min(b["x"] for b in bx), min(b["y"] for b in bx)
        if abs(x0) > 1e-6 or abs(y0) > 1e-6:
            for b in bx:
                b["x"], b["y"] = sn(b["x"] - x0), sn(b["y"] - y0)
            self.store.version += 1

    def t_move_component(self, component, x, y):
        from . import compact as CP
        self._moves_ok()
        comp = self._comp(component)
        if not comp.get("box"):
            raise EngineError(f"component {component} has no box")
        if component in CP.strapped(self):
            raise EngineError(f"{component} stands under a current strap (strap_net): its place is part of the current path and stays")
        w, h = self.eng.size(component)
        box = {"x": sn(float(x)), "y": sn(float(y)), "w": w, "h": h}
        cf = self.eng.box_conflicts(component, box)
        if cf:
            # the free place nearest to the one asked for (the same places the search tries: against and aligned with the others)
            sr = CP.Search(self)
            bs = sr.boxes()
            others = {o: r for o, r in bs.items() if o != component}
            xs, ys = {box["x"]}, {box["y"]}
            for o, r in others.items():
                hg, vg, _ = sr.gaps(component, o)
                xs |= {r[0], r[2] - w, r[2] + hg, r[0] - hg - w}
                ys |= {r[1], r[3] - h, r[3] + vg, r[1] - vg - h}
            near = sorted(((abs(x_ - box["x"]) + abs(y_ - box["y"]), sn(x_), sn(y_)) for x_ in xs for y_ in ys), key=lambda t: t[0])
            free = next(((x_, y_) for _, x_, y_ in near[:4000] if sr.fits(component, (x_, y_, x_ + w, y_ + h), others)), None)
            key = json.dumps([component, box["x"], box["y"]])
            self._mv_refused = getattr(self, "_mv_refused", {})
            self._mv_refused[key] = self._mv_refused.get(key, 0) + 1
            if self._mv_refused[key] >= 3:
                self.no_progress = (f"move_component('{component}', {box['x']}, {box['y']}) was refused {self._mv_refused[key]} times for the same reason; "
                                    "the episode ends here with the layout as it is")
            raise EngineError(f"{component} at x {box['x']}..{round(box['x'] + w, 3)}, y {box['y']}..{round(box['y'] + h, 3)} " + "; ".join(cf)
                              + (f". The nearest free place for it is ({free[0]}, {free[1]}): move_component('{component}', {free[0]}, {free[1]})" if free else
                                 ". There is no free place for it near there")
                              + ". Whether that makes the outline smaller: move_options lists the places that do; the same call again will be refused again.")
        old = CP.rect(comp["box"])
        comp["box"], comp["offset"] = box, None
        self.store.version += 1
        rip = self._ripup_after_move({component: (old, CP.rect(box))})
        self._to_origin()
        self.s.setdefault("floorplan_changes", []).append({"component": component, "box": dict(comp["box"]), "stage": self.stage})
        self.arrangements.add(json.dumps({n: c.get("box") for n, c in sorted(self.s["components"].items())}, sort_keys=True))
        m = M.floorplan(self.eng)
        return {"component": component, "box": comp["box"], "layout": {k: m.get(k) for k in ("width_um", "height_um", "area_um2", "utilization",
                                                                                              "wirelength_estimate_um")}, **rip}

    def t_move_options(self, goal="area", nets=None, max_options=4, apply=None):
        from . import compact as CP
        self._moves_ok()
        goal = str(goal or "area").lower()
        if goal not in ("area", "wire"):
            raise EngineError("goal must be 'area' or 'wire'")
        if not all(c.get("box") for c in self.s["components"].values()):
            raise EngineError("every component needs a box first")
        out = {"goal": goal}
        if goal == "wire":
            if nets:
                nets = [self.eng._net(n) for n in nets]
            else:
                found = CP.long_nets(self) if self.s.get("wires") else []
                nets = [r["net"] for r in found] or [n for n, v in sorted(CP.net_spreads(self).items(), key=lambda kv: -kv[1][0])[:3]]
                out["nets_long_because_of_the_placement"] = found
            out["nets"] = nets
            if not nets:
                raise EngineError("no signal net joins two components: nothing a move could shorten")
        sr = CP.Search(self)
        opts, base = sr.options(goal, nets, max_options=max(1, int(max_options or 4)))
        show = ("width_um", "height_um", "area_um2", "utilization", "wirelength_estimate_um")
        out["now"] = {**{k: base[k] for k in show}, "hard_rules_failing": base["fail"]}
        if goal == "wire":
            out["now"]["named_nets_estimate_um"] = base["named_nets_um"]
        rows = []
        for i, o in enumerate(opts, 1):
            a = o["after"]
            r = {"option": i, "moves": [{"component": m["component"], "from": [m["from"]["x"], m["from"]["y"]], "to": [m["to"]["x"], m["to"]["y"]],
                                         "size_um": [m["to"]["w"], m["to"]["h"]], **({"new_shape": m["new_shape"]} if m["new_shape"] else {}),
                                         **({"row_after_the_move_left_to_right": m["row_order"]} if m.get("row_order") else {})} for m in o["moves"]],
                 **{k: a[k] for k in show}, "area_change_pct": round(100 * (a["area_um2"] / base["area_um2"] - 1), 1),
                 "hard_rules_failing": a["fail"], "warnings": a["warn"], "how": f"move_options(goal='{goal}'" + (f", nets={json.dumps(nets)}" if goal == "wire" else "") + f", apply={i})"}
            if goal == "wire":
                r["named_nets_estimate_um"] = a["named_nets_um"]
            rows.append(r)
        out["options"] = rows
        locked = sorted(sr.locked)
        if locked:
            out["never_moved"] = {"components": locked, "why": "they stand under current straps"}
        flex = sorted(n for n in sr.names if CP.flexible(self, n))
        out["components_that_may_change_shape"] = flex
        if not rows:
            m = M.floorplan(self.eng)
            bx = [CP.rect(c["box"]) for c in self.s["components"].values()]
            out["largest_empty_areas"] = RF.empty_rects(bx, m["bbox_um"])
            out["note"] = ("no move of a single component " + ("makes the outline at least 2 % smaller" if goal == "area" else "shortens these nets by 10 % "
                           "without a larger outline") + " and keeps the hard rules that pass now. Components at the edges and the largest empty "
                           "areas are listed; " + ("arrange_options searches whole arrangements. " if self.stage == "compaction" else "")
                           + "If nothing fits, the placement is as compact as single moves make it: finish.")
        if apply:
            k = int(apply)
            if not 1 <= k <= len(opts):
                raise EngineError(f"apply must be between 1 and {len(opts)}" if opts else "there is no option to apply")
            moved = sr.apply(opts[k - 1])
            self.store.version += 1
            rip = self._ripup_after_move(moved)
            for n in moved:
                self.s.setdefault("floorplan_changes", []).append({"component": n, "box": dict(self.s["components"][n]["box"]), "stage": self.stage})
            self.arrangements.add(json.dumps({n: c.get("box") for n, c in sorted(self.s["components"].items())}, sort_keys=True))
            m, res = M.floorplan(self.eng), K.floorplan(self.eng)
            out.update(applied=k, moved=sorted(moved), boxes={n: self.s["components"][n]["box"] for n in sorted(moved)},
                       layout={k2: m.get(k2) for k2 in show}, rules=K.summarise(res), **rip)
        return out

    def t_place(self, component, x=None, y=None, orient=None):
        comp = self._editable(component)
        if not comp.get("box"):
            raise EngineError(f"component {component} has no box")
        if orient:
            if orient not in ORIENTS:
                raise EngineError(f"orient must be one of {ORIENTS}")
            comp["orient"] = orient
        w, h = self.eng.size(component)
        b = comp["box"]
        if x is None and y is None:
            comp["offset"] = None
        else:
            ox = sn(float(x) - b["x"]) if x is not None else sn((b["w"] - w) / 2)
            oy = sn(float(y) - b["y"]) if y is not None else sn((b["h"] - h) / 2)
            if ox < -1e-6 or oy < -1e-6 or ox + w > b["w"] + 1e-6 or oy + h > b["h"] + 1e-6:
                raise EngineError(f"the array ({w} x {h} um) at ({x}, {y}) leaves its box x {b['x']}..{round(b['x'] + b['w'], 3)}, "
                                  f"y {b['y']}..{round(b['y'] + b['h'], 3)}")
            comp["offset"] = [ox, oy]
        self.store.version += 1
        o = self.eng.origin(component)
        return {"component": component, "array_lower_left": list(o), "orient": comp["orient"], "size_um": [w, h], "box": b}

    def t_resize_box(self, component, w, h):
        comp = self._editable(component)
        cw, ch = self.eng.size(component)
        w, h = sn(float(w)), sn(float(h))
        if w < cw - 1e-6 or h < ch - 1e-6:
            raise EngineError(f"box {w} x {h} um is smaller than the content {cw} x {ch} um")
        box = {**comp["box"], "w": w, "h": h}
        cf = self.eng.box_conflicts(component, box)
        if cf:
            raise EngineError("the resized box " + "; ".join(cf))
        comp["box"] = box
        comp["offset"] = None
        self.s.setdefault("floorplan_changes", []).append({"component": component, "box": box, "stage": self.stage})
        self.store.version += 1
        out = {"component": component, "box": box, "note": "floorplan changed after approval (logged)"}
        ax = self.keep_axis()
        if ax:
            out["box"], out["mirror_axis"] = comp["box"], ax
        return out

    def keep_sides(self):
        """Designs with matched net pairs (generation 5), before any wire is drawn: components are turned about the vertical axis
        (orientation R0 <-> MY, MX <-> R180: the row read backwards) so that each net of a matched pair has its terminals on
        the SAME side of the axis in every component, as far as the circuit allows.

        Why: the router gives the two nets of a pair mirrored columns, one left and one right. A net whose terminal lies left
        in one component and right in another must cross its partner there, and the partner crosses back at the same height:
        the two jumpers need the same piece of met4, the second net does not reach its mirror place, and the pair is left
        unmirrored. Seen 2026-12-02 (comp_lewis_gray): a latch component placed with R180 beside two with R0 left one pair of
        six unmirrored, 0.25 fF of difference between its nets and an input, 12.8 mV of offset. A row and its mirror image are
        the same component for every rule (same devices, same strips, same box).
        -> None (does not apply, or every choice is as good as the present one) or {"turned": {component: [before, after]},
        "nets_on_both_sides": [before, after]}."""
        if not C.KEEP_AXIS:
            return None
        if not C.BALANCE or (self.s.get("gen") or 0) < 5 or not self.D.matched_net_pairs() or self.s.get("wires") or self.s.get("vias"):
            return None
        eng, D = self.eng, self.D
        pairs = D.matched_net_pairs()
        comps = [n for n, c in self.s["components"].items() if c.get("box")]
        if len(comps) < 2:
            return None

        def sides():
            """{component: {pair index: +1 / -1}}: the first net of the pair right (+1) or left (-1) of its partner there."""
            self.store.version += 1
            out = {}
            for i, (a, b) in enumerate(pairs):
                ta, tb_ = {}, {}
                for net, acc in ((a, ta), (b, tb_)):
                    for t in eng.terminals(net):
                        acc.setdefault(str(t["id"]).split(".")[0], []).append((t["rect"][0] + t["rect"][2]) / 2)
                for cn in set(ta) & set(tb_):
                    dx = sum(ta[cn]) / len(ta[cn]) - sum(tb_[cn]) / len(tb_[cn])
                    if abs(dx) > 0.2:
                        out.setdefault(cn, {})[i] = 1 if dx > 0 else -1
            return out
        s0 = sides()
        names = sorted(s0)
        if len(names) < 2 or len(names) > 12:
            return None
        crossed = lambda f: sum(1 for i in range(len(pairs))
                                if len({f[k] * s0[cn][i] for k, cn in enumerate(names) if i in s0[cn]}) > 1)
        best, bf = None, None
        for m in range(1 << (len(names) - 1)):                 # the first component keeps its orientation: only relative turns count
            f = [1] + [(-1 if (m >> k) & 1 else 1) for k in range(len(names) - 1)]
            key = (crossed(f), sum(1 for x in f if x < 0))
            if best is None or key < best:
                best, bf = key, f
        c0 = crossed([1] * len(names))
        if best[0] >= c0:
            return None
        flip = {"R0": "MY", "MY": "R0", "MX": "R180", "R180": "MX"}
        turned = {}
        for cn, f in zip(names, bf):
            if f < 0:
                c = self.s["components"][cn]
                o = c.get("orient", "R0")
                c["orient"] = flip[o]
                turned[cn] = [o, c["orient"]]
        s1 = sides()
        after = sum(1 for i in range(len(pairs)) if len({s1[cn][i] for cn in s1 if i in s1[cn]}) > 1)
        if after >= c0:                                        # the turn did not do what the terminal positions promised: as it was
            for cn, (o, _) in turned.items():
                self.s["components"][cn]["orient"] = o
            self.store.version += 1
            return None
        return {"turned": turned, "nets_on_both_sides": [c0, after],
                "why": "each net of a matched pair on one side of the axis in every component: the router then mirrors the pair without a crossing"}

    def keep_axis(self):
        """Designs with matched net pairs (generation 5), before any wire is drawn: the components the floorplan rule FP-08 wants on
        ONE vertical axis are put back on it when they have left it, if no box then meets another one.

        Why the engine does it: the floorplan stage ends with the axis exact, and the router mirrors the columns of matched nets
        about it. A box that grows afterwards (resize_box for an array with more dummies, a new arrangement in the compaction)
        grows from its lower-left corner and moves its centre by half the growth. Seen 2026-12-02 (comp_lewis_gray, Qwen3.5-9B):
        one component 1.03 um wider after the placement stood 0.51 um off the axis, the router reported it, and the layout kept
        13.7 mV of offset. Components that are mirror partners of each other (same size, mirrored places) stay where they are.
        -> None (does not apply or nothing to do) or {"moved": {component: [x before, x after]}, "error_um": [before, after]}."""
        if not C.KEEP_AXIS:
            return None
        if not C.BALANCE or (self.s.get("gen") or 0) < 5 or not self.D.matched_net_pairs() or self.s.get("wires") or self.s.get("vias"):
            return None
        sym = M.floorplan(self.eng).get("symmetry") or {}
        lim = float(K.rules()["FP-08"].get("max_symmetry_error_um_matched_nets", 0.02))
        comps = self.s["components"]
        names = [n for n in sym.get("components") or [] if comps.get(n, {}).get("box")]
        if len(names) < 2 or (sym.get("error_um") or 0.0) <= lim:
            return None
        cx = {n: comps[n]["box"]["x"] + comps[n]["box"]["w"] / 2 for n in names}
        mid = sorted(cx.values())[len(cx) // 2]
        # the ones standing ON the axis (it runs through their box); two beside it are a mirrored couple and stay
        on = [n for n in names if abs(cx[n] - mid) < comps[n]["box"]["w"] / 2]
        if len(on) < 2:
            return None
        at = sorted(cx[n] for n in on)[len(on) // 2]
        off0 = max(abs(cx[n] - at) for n in on)
        if off0 <= lim:
            return None                                        # the stack itself is exact: what fails stands beside it (the rule says so)
        keep = {n: dict(comps[n]["box"]) for n in on}
        try:
            self.t_align(on, "x", at=at)
        except EngineError:
            for n, b in keep.items():
                comps[n]["box"] = b
            self.store.version += 1
            return None
        after = max(abs(comps[n]["box"]["x"] + comps[n]["box"]["w"] / 2 - at) for n in on)
        self._to_origin()
        moved = {n: [round(keep[n]["x"], 3), round(comps[n]["box"]["x"], 3)] for n in on if abs(keep[n]["x"] - comps[n]["box"]["x"]) > 1e-6}
        for n in moved:
            self.s.setdefault("floorplan_changes", []).append({"component": n, "box": dict(comps[n]["box"]), "stage": self.stage, "by": "keep_axis"})
        return {"moved": moved, "error_um": [round(off0, 3), round(after, 3)],
                "why": "components with matched nets stand on one vertical axis (FP-08): the router mirrors their columns about it"}

    # ------------------------------------------------------------------ routing actions
    def _net_status(self, net):
        con = self.eng.connectivity(net)
        allc = self.eng.connectivity()
        out = {"net": net, "connected": con["connected"], "islands": con["islands"] if len(con["islands"]) > 1 else len(con["islands"]),
               "still_open_nets": sorted(n for n, v in allc.items() if not v["connected"])}
        if con["dangling_routes"]:
            out["floating_wires"] = con["dangling_routes"]
            out["problem"] = (f"route(s) {con['dangling_routes']} are not attached to any terminal of {net}: delete_route them and choose a column "
                              "position whose y-range covers the terminal and that the track can reach")
        if con["pin_on_floating_wire"]:
            out["problem"] = out.get("problem", "") + " The pin label sits on a floating wire."
        return out

    def t_route(self, net, layer, path, width=None):
        info = self.eng.route(net, layer, path, width)
        if width is not None and layer in ("met3", "met4"):
            self.eng.note_width(self.eng._net(net), width)       # the engine routes this net with the same width if it has to do it again
        info["status"] = self._net_status(net)
        if not info["vias"] and not info["extended_terminals"] and not info.get("bridged_terminals"):
            if info["status"].get("floating_wires"):
                info["warnings"].append("this wire touches nothing of its net yet (no via placed, no wire of the net joined)")
            else:
                info["note"] = "joined to the net's existing wire on the same layer (no new via needed)"
        self._crossing_notes(net, info)
        if not info["warnings"]:
            info.pop("warnings")
        if not info["blocked"]:
            info.pop("blocked")
        return info

    def _crossing_notes(self, net, info):
        """What the wires of the route just drawn run over, said at once (RT-06 / RT-10 measure the same at the gate)."""
        eng = self.eng
        net = eng._net(net)
        ws = [w for w in self.s["wires"] if w.get("route") == info.get("route") and w["kind"] == "wire"]
        up = [w for w in ws if w["layer"] in ("met3", "met4")]
        if any(eng.over_keepout(w["rect"], net) for w in up):
            info["warnings"].append("this wire runs over matched devices of a component the net does not belong to (RT-06, hard): "
                                    "delete_route it and go through a channel, over a resistor or an unmatched device")
        elif any(eng.over_keepout(w["rect"]) for w in up):
            bad = eng.cover_balance(eng.net_comps(net), tol_pct=K.rules()["RT-06"].get("max_cover_diff_pct", 10.0))
            if bad:
                info["warnings"].append(f"over its own matched component this wire covers one matched device more than the other (RT-06, hard): "
                                        f"{bad[0]['devices']} cover {bad[0]['cover_um2_per_finger']} um2 per finger. Move it to where it crosses both alike")
            else:
                info["over_own_matched_component"] = "allowed: the net belongs to the component and the matched devices are covered equally"
        x = [c_ for w in ws for c_ in eng.crossing_conflicts(net, w["rect"], w["layer"], min_run=2.0)]
        if x:
            info["warnings"].append(f"this {eng.net_class(net)} wire lies along {x[0]['net']} ({x[0]['layer']}) for {x[0]['run_um']} um: a clocked / noisy "
                                    f"net and a sensitive net couple there (RT-10, RT-21 / RT-22). Cross it at a right angle or keep 1 um away")

    def t_strap_net(self, net, component, side=None, stripes=None, width=None, trunk=None, pin=True):
        """The current path of one net over one component: stripes on met3 + met4 across its tracks, a trunk on the chosen side,
        the pin on the trunk. Slots across the component are shared between the nets strapped on it: this net takes every second
        free slot unless `stripes` says how many."""
        eng = self.eng
        net = eng._net(net)
        comp = self._comp(component)
        if not comp.get("box"):
            raise EngineError(f"component {component} is not placed yet")
        if side not in ("top", "bottom", None, "auto"):
            raise EngineError("side must be 'top' or 'bottom' (the trunk runs along that edge of the component), or omitted")
        g = eng.placed(component)
        # the net's other components (the divider, the capacitor, the supply branch of the amplifier): the trunk faces them and the
        # pin stands nearest to them, so their sense wire is short
        rest = [t for t in eng.terminals(net) if not str(t["id"]).startswith(component + ".")]
        cy = sum((t["rect"][1] + t["rect"][3]) / 2 for t in rest) / len(rest) if rest else None
        cx = sum((t["rect"][0] + t["rect"][2]) / 2 for t in rest) / len(rest) if rest else None
        bbg = g["bbox"]
        if side in (None, "auto"):
            mid = (bbg[1] + bbg[3]) / 2
            side = "top" if (cy is None or cy >= mid) else "bottom"
            for w in self.s["wires"]:                           # that side already holds the trunk of another net: the other side
                r_ = w["rect"]
                if w.get("strap") and w["net"] != net and (r_[2] - r_[0]) > (r_[3] - r_[1]) and r_[0] < bbg[2] and r_[2] > bbg[0]:
                    if (side == "top" and r_[1] >= mid and r_[1] < bbg[3] + 12) or (side == "bottom" and r_[3] <= mid and r_[3] > bbg[1] - 12):
                        side = "bottom" if side == "top" else "top"
                        break
        bars = [b for b in g["bars"] if b["net"] == net and not b.get("hidden")]
        if not bars:
            raise EngineError(f"component {component} has no track of net {net}. Its tracks: {sorted({b['net'] for b in g['bars']})}")
        if any((b["rect"][3] - b["rect"][1]) > (b["rect"][2] - b["rect"][0]) for b in bars):
            raise EngineError(f"the tracks of {component} run vertically; strap_net handles horizontal tracks (rows)")
        W = round(check_width(width or 5.0), 2)
        if trunk:
            check_width(trunk, "trunk width")
        if stripes is not None and not 1 <= int(stripes) <= 400:
            return {"ok": False, "error": f"stripes = {stripes}: give 1 .. 400 (leave it out and the tool fills the device with stripes)"}
        Wt = round(float(trunk or 8.0), 2)
        if W < WIDE_UM or Wt < WIDE_UM:
            raise EngineError(f"a current stripe or trunk is at least {WIDE_UM} um wide (you gave stripe {W}, trunk {Wt}); for a thin wire use route")
        # one raster for every current net of the component, over the span their LONG tracks share. A component may hold a second,
        # small device beside the large one (a 740-finger pass device with a 2-finger sense device in the same row): the span all
        # tracks share was then 2.25 um, one slot, and the large device was never strapped (215 ohm instead of 0.2; 2026-11-29)
        hot = {net} | set((g.get("halo") or {}).get("for_the_current_nets", []))       # the nets whose current flows through this component
        span = []
        for n_ in sorted(hot):
            bn = [b for b in g["bars"] if b["net"] == n_ and not b.get("hidden") and (b.get("kind") == "sd" or n_ == net)]
            if not bn:
                continue
            longest = max(b["rect"][2] - b["rect"][0] for b in bn)
            long_ = [b for b in bn if (b["rect"][2] - b["rect"][0]) >= 0.5 * longest]
            span.append((max(b["rect"][0] for b in long_), min(b["rect"][2] for b in long_)))
        x0, x1 = max(a_ for a_, _ in span), min(b_ for _, b_ in span)
        bars = [b for b in bars if b["rect"][2] > x0 and b["rect"][0] < x1]                       # the tracks the stripes cross
        ylo, yhi = min(b["rect"][1] for b in bars), max(b["rect"][3] for b in bars)
        bb = g["bbox"] if "bbox" in g else None
        ox, oy = eng.origin(component)
        cw, ch = eng.size(component)
        gap = 1.0
        pitch = W + gap
        nslot = int((x1 - x0 + gap) // pitch)
        if nslot < 1:
            raise EngineError(f"the tracks of {net} on {component} are {round(x1 - x0, 2)} um long: no room for a stripe of {W} um; give a smaller width")
        first = x0 + ((x1 - x0) - (nslot * pitch - gap)) / 2 + W / 2
        slots = [round(first + k * pitch, 2) for k in range(nslot)]
        # the trunk: beside the component, clear of its ring
        halo = g.get("halo") or {}                              # room the component keeps for its trunks (engine: TRUNK_HALO)
        top_in, bot_in = oy + ch - halo.get("top", 0.0), oy + halo.get("bottom", 0.0)
        yt = (top_in + 0.6 + Wt / 2) if side == "top" else (bot_in - 0.6 - Wt / 2)
        # path ends: the engine draws a wire half its width past each end of its path. The stripe ends flush with the far edge of
        # the trunk and 0.3 um past the last track (a stripe that stuck out below the trunk stood in the way of the sense wire)
        ya, yb = (ylo - 0.3 + W / 2, yt + Wt / 2 - W / 2) if side == "top" else (yt - Wt / 2 + W / 2, yhi + 0.3 - W / 2)
        taken = {}                                              # slot -> net of a wide stripe already there
        for w in self.s["wires"]:
            r = w["rect"]
            if w["layer"] in ("met3", "met4") and (r[2] - r[0]) >= WIDE_UM - 1e-6 and r[3] > ylo and r[1] < yhi:
                for k, x in enumerate(slots):
                    if r[0] < x + W / 2 + gap - 1e-6 and r[2] > x - W / 2 - gap + 1e-6:
                        taken[k] = w["net"]
        free = [k for k in range(nslot) if k not in taken]
        mine_old = [k for k, n in taken.items() if n == net]
        if stripes is None:
            others = bool([n for n in taken.values() if n != net])
            want = free if others else free[(0 if side == "top" else 1)::2] or free[:1]
        else:
            n = max(1, int(stripes))
            want = free if n >= len(free) else [free[round(i * (len(free) - 1) / max(n - 1, 1))] for i in range(n)] if n > 1 else [free[len(free) // 2]]
            want = sorted(set(want))
        if not want:
            raise EngineError(f"no free slot for a stripe of {net} on {component}: {len(taken)} of {nslot} slots are taken ({sorted(set(taken.values()))}). "
                              "Give a smaller width, or clear_routes of a net strapped there")
        done, blocked, rids, cuts = [], [], [], 0
        for k in want:
            x = slots[k]
            ok = True
            for layer in ("met3", "met4"):
                try:
                    info = eng.route(net, layer, [[x, round(ya, 3)], [x, round(yb, 3)]], W, extend=False)
                    rids.append(info["route"])
                    for v in info.get("vias") or []:
                        vv = next((q for q in self.s["vias"] if q["id"] == v["id"]), {})
                        c = vv.get("cuts") or [1, 1]
                        cuts += c[0] * c[1] if vv.get("type") == "via2" else 0
                except EngineError as e:
                    ok = False
                    blocked.append({"x": x, "layer": layer, "why": str(e)[:160]})
                    break
            if ok:
                done.append(x)
        if not done:
            raise EngineError(f"no stripe of {net} could be drawn over {component}: " + json.dumps(blocked)[:600])
        xa, xb = min(done + [slots[k] for k in mine_old]) - W / 2, max(done + [slots[k] for k in mine_old]) + W / 2
        trunk_ok = []
        for layer in ("met3", "met4"):
            try:
                pa, pb = xa + Wt / 2, xb - Wt / 2                # flush with the outer stripes
                if pb - pa < 0.2:
                    pa, pb = (xa + xb) / 2 - 0.1, (xa + xb) / 2 + 0.1
                info = eng.route(net, layer, [[round(pa, 3), round(yt, 3)], [round(pb, 3), round(yt, 3)]], Wt, extend=False)
                rids.append(info["route"])
                trunk_ok.append(layer)
            except EngineError as e:
                blocked.append({"trunk": layer, "why": str(e)[:200]})
        for x in self.s["wires"] + self.s["vias"]:               # kept by the routers that take a net out and route it again
            if x["route"] in rids:
                x["strap"] = True
        out = {"net": net, "component": component, "side": side, "stripes_at_x": done, "stripe_width_um": W, "layers": ["met3", "met4"],
               "trunk": {"y": round(yt, 3), "x": [round(xa, 3), round(xb, 3)], "width_um": Wt, "layers": trunk_ok},
               "via2_cuts_to_the_tracks": cuts, "routes": rids}
        if blocked:
            out["blocked"] = blocked
        if not trunk_ok:
            out["warning"] = "the stripes are drawn but the trunk is blocked on both layers: the stripes are not joined. Choose the other side, or move what is in the way"
        elif pin and net in self.D.pins:
            self.s["pins"] = [q for q in self.s["pins"] if q["net"] != net]
            try:
                py = round(yt + (Wt / 2 - 0.3 if side == "top" else -(Wt / 2 - 0.3)), 3)
                # the pin at the MIDDLE of the trunk: the current then runs half the trunk at most. At the end nearest to the net's
                # other components (as before) the whole trunk lay in the path of the far stripes: 28 mV instead of 23 mV on a
                # 77 um trunk at 100 mA, and with the supply side the difference between -2 dB and -9 dB of supply rejection at
                # full load (ldo_leung2004, 2026-11-30). The sense wire carries no current and may be as long as it has to be
                px = (xa + xb) / 2
                out["pin"] = eng.add_pin(net, "met3" if "met3" in trunk_ok else "met4", round(px, 3), py)
            except EngineError as e:
                out["pin_not_placed"] = str(e)[:200]
        # what it should measure: stripes in parallel (current drawn along their length: a third of the end-to-end value), the trunk
        # from its middle, both layers in parallel
        rs = 0.047 / 2
        L = yhi - ylo
        n_all = len(done) + len(mine_old)
        out["estimated_ohm"] = round(rs * L / W / 3 / n_all + rs * (xb - xa) / Wt / 4, 3)
        i_ma = self.net_currents().get(net)
        if i_ma:
            out["current_mA"] = i_ma
            out["estimated_drop_mV"] = round(out["estimated_ohm"] * i_ma, 1)
            out["via2_cuts_needed_at_0.3mA_per_cut"] = int(-(-i_ma // 0.3))
        out["status"] = self._net_status(net)
        return out

    def current_straps_missing(self, nets=None):
        """[(net, component)]: a load-current net whose carrying component (Engine: halo) has no current straps over it. A net
        that is connected by thin wires is not an open net, so nothing else notices it: an agent took the straps out to get a
        thin wire of another net through (40.8 ohm in an output path, 2026-12-02)."""
        eng, out = self.eng, []
        for cname, comp in self.s["components"].items():
            if not comp.get("box"):
                continue
            try:
                halo = eng.gen(cname).get("halo")
            except EngineError:
                continue
            ox_, oy_ = eng.origin(cname)
            cw_, ch_ = eng.size(cname)
            here = lambda w: w["rect"][0] < ox_ + cw_ and w["rect"][2] > ox_ and w["rect"][1] < oy_ + ch_ and w["rect"][3] > oy_
            for net in (halo or {}).get("for_the_current_nets", []):
                if (not nets or net in nets) and not any(w.get("strap") and w["net"] == net and here(w) for w in self.s["wires"]):
                    out.append((net, cname))
        return out

    def strap_current_nets(self, nets=None):
        """Every load-current net of a component with trunk room (Engine: halo) that has no straps yet gets them: the net's thin
        wires are taken out first, the output (non-supply) net is strapped first so that its trunk faces its divider. Called by
        auto_route and by the completion router, so a current path never depends on somebody remembering it. -> [records]"""
        eng, out = self.eng, []
        for cname, comp in self.s["components"].items():
            if not comp.get("box"):
                continue
            try:
                halo = eng.gen(cname).get("halo")
            except EngineError:
                continue
            for net in sorted((halo or {}).get("for_the_current_nets", []), key=lambda n: (self.D.net_type(n) == "supply", n)):
                ox_, oy_ = eng.origin(cname)
                cw_, ch_ = eng.size(cname)
                here = lambda w: w["rect"][0] < ox_ + cw_ and w["rect"][2] > ox_ and w["rect"][1] < oy_ + ch_ and w["rect"][3] > oy_
                if (nets and net not in nets) or any(w.get("strap") and w["net"] == net and here(w) for w in self.s["wires"]):
                    continue                                    # this component has its straps of this net (another component may not)
                keep = self._routing_state()
                try:
                    if not any(w.get("strap") and w["net"] == net for w in self.s["wires"]):
                        eng.clear_routes(net)                   # the net's thin wires, once: its straps on another component stay
                    r = self.t_strap_net(net, cname)
                    out.append({"net": net, "component": cname, "side": r["side"], "stripes": len(r["stripes_at_x"]), "trunk_layers": r["trunk"]["layers"],
                                **({"blocked": r["blocked"][:2]} if r.get("blocked") else {})})
                except EngineError as e:
                    self._put_routing_state(keep)
                    out.append({"net": net, "component": cname, "failed": str(e)[:200]})
        return out

    def _strap_target(self, net):
        """The place a sense wire of a strapped net arrives at: the piece of its trunk beside the pin (a shape for maze.join), or None."""
        ws = [w for w in self.s["wires"] if w["net"] == net and w.get("strap") and (w["rect"][2] - w["rect"][0]) > (w["rect"][3] - w["rect"][1])]
        if not ws:
            ws = [w for w in self.s["wires"] if w["net"] == net and w.get("strap")]
        if not ws:
            return None
        pin = next((p for p in self.s["pins"] if p["net"] == net), None)
        inside = lambda w: pin and w["rect"][0] - 0.01 <= pin["x"] <= w["rect"][2] + 0.01 and w["rect"][1] - 0.01 <= pin["y"] <= w["rect"][3] + 0.01
        w = next((w for w in ws if inside(w)), ws[0])
        r = list(w["rect"])
        if pin and inside(w):                                    # a spot of 1 um around the pin: the current spreads out from the
            r = [max(r[0], pin["x"] - 0.5), max(r[1], pin["y"] - 0.5), min(r[2], pin["x"] + 0.5), min(r[3], pin["y"] + 0.5)]   # pin, and a
            # tap even a few um away already sees part of that drop
        sh = next((t for t in self.eng.tagged() if t["id"] == w["id"]), None)
        if not sh:
            return None
        out = dict(sh, rect=tuple(r))
        if pin and inside(w):
            # the way in: a corridor from outside the trunk's edge nearest to the pin, straight onto the pin spot. The wire arrives
            # on the trunk's own layer and touches it there (the extraction then puts the tap and the pin on one node; a via under
            # the trunk's via arrays is not seen as a tap at that place)
            R0 = w["rect"]
            d = {"down": pin["y"] - R0[1], "up": R0[3] - pin["y"], "left": pin["x"] - R0[0], "right": R0[2] - pin["x"]}
            side = min(d, key=d.get)
            c = list(r)
            if side == "down":
                c[1] = R0[1] - 1.6
            elif side == "up":
                c[3] = R0[3] + 1.6
            elif side == "left":
                c[0] = R0[0] - 1.6
            else:
                c[2] = R0[2] + 1.6
            out["corridor"] = tuple(c)
        return out

    def _sense_join(self, net, piece, seconds=90.0):
        """One piece of a strapped net (terminals of other components) -> the trunk at the pin. maze.join result."""
        from . import maze
        dst = self._strap_target(net)
        if dst is None:
            return {"ok": False, "why": "the net has no strap"}
        # the wire may touch the straps nowhere but at the pin: every strap is an obstacle on the way, the target is the opening
        straps = {w["id"] for w in self.s["wires"] if w["net"] == net and w.get("strap")}
        eng = self.eng
        try:
            # the engine joins a wire to its own net wherever the two cross on neighbouring layers; for this wire only at the target
            eng._no_via, eng._via_allow = straps, None
            # the way may lead round the whole strapped device: a longer search than a join between neighbours
            r = maze.join(eng, net, piece, [dst], seconds=seconds, avoid=straps, allow=(dst["layer"], dst.get("corridor") or dst["rect"]),
                          max_expand=8000000)
            if not r.get("ok"):                                  # the pin cannot be reached on the trunk's layer: from below, on met2
                eng._no_via, eng._via_allow = None, None
                r1 = self._sense_under_trunk(net, piece, straps, seconds)
                if r1 and r1.get("ok"):
                    return r1
            if not r.get("ok"):                                  # no way to the pin: the trunk anywhere is still better than a stripe
                full = next((t for t in eng.tagged() if t["id"] == dst["id"]), None)
                if full:
                    eng._no_via, eng._via_allow = straps - {dst["id"]}, None
                    r2 = maze.join(eng, net, piece, [full], seconds=seconds, avoid=straps - {dst["id"]}, max_expand=8000000)
                    if r2.get("ok"):
                        r2["note"] = "joined to the trunk, but not at the pin (no free path there): part of the trunk's drop is in the sensed voltage"
                        return r2
                r3 = self._join_track_of_strapped(net, piece, straps, seconds)
                if r3 and r3.get("ok"):
                    return r3
                eng._no_via, eng._via_allow = None, None
                r4 = self._bridge_over_trunk(net, piece, seconds)
                if r4 and r4.get("ok"):
                    return r4
            return r
        finally:
            eng._no_via, eng._via_allow = None, None

    def _sense_under_trunk(self, net, piece, straps, seconds=60.0):
        """A sense wire to the pin when the pin cannot be reached on the trunk's own layer (a capacitor stands right beside the
        trunk and takes met3 and met4 there): a LEAD on met2 from exactly under the pin, under the trunk, to 2 um past the
        trunk's end, joined to the trunk by one via2 at the pin and nowhere else; the piece is then joined to the lead like to
        any wire. The room of the trunk holds no device, so met2 is free there. Without it the wire joined the END of the trunk
        and an amplifier whose sources stand on the output sensed half the trunk's drop (0.099 ohm shared with the load path at
        50 mA; with the lead 0.029; 2026-12-02). -> maze.join result or None."""
        from . import maze
        eng = self.eng
        pin = next((p for p in self.s["pins"] if p["net"] == net), None)
        if not pin or pin["layer"] != "met3":
            return None
        spot = (pin["x"] - 0.01, pin["y"] - 0.01, pin["x"] + 0.01, pin["y"] + 0.01)
        trunk = next((w for w in self.s["wires"] if w["net"] == net and w.get("strap") and w["layer"] == "met3" and overlap(w["rect"], spot)
                      and (w["rect"][2] - w["rect"][0]) > (w["rect"][3] - w["rect"][1])), None)
        if trunk is None:
            return None
        t_end = time.time() + seconds
        left = lambda: max(10.0, min(60.0, t_end - time.time()))

        def lead_now():
            if not any(v["type"] == "via2" and v["net"] == net and abs(v["x"] - pin["x"]) < 0.02 and abs(v["y"] - pin["y"]) < 0.02 for v in self.s["vias"]):
                return None
            return next((t for t in eng.tagged() if t["net"] == net and t["layer"] == "met2" and t["kind"] not in ("viapad", "term")
                         and overlap(t["rect"], spot)), None)
        note = "on met2 under the trunk, joined to it by one via exactly at the pin"
        try:
            lead = lead_now()
            if lead is not None:                             # the lead another piece of the net drew
                eng._no_via, eng._via_allow = set(straps), None
                r = maze.join(eng, net, piece, [lead], seconds=left(), avoid=set(straps), max_expand=8000000)
                if r.get("ok"):
                    r["note"] = note
                    return r
                return None
            rs = [sh["rect"] for sh in piece["shapes"]]
            px = sum((r_[0] + r_[2]) / 2 for r_ in rs) / max(len(rs), 1)
            R0 = trunk["rect"]
            for xe in sorted((R0[0] - 2.0, R0[2] + 2.0), key=lambda x: abs(x - px)):
                if time.time() > t_end - 5:
                    break
                keep = self._routing_state()
                try:
                    eng._no_via, eng._via_allow = set(straps), None
                    i2 = eng.route(net, "met2", [[min(pin["x"], xe), pin["y"]], [max(pin["x"], xe), pin["y"]]], 0.3, extend=False)
                    eng._no_via = None
                    eng.add_via(pin["x"], pin["y"], "met2", "met3")
                    lead = next((t for t in eng.tagged() if t["net"] == net and t["layer"] == "met2" and t["kind"] != "viapad"
                                 and str(t.get("id", "")).startswith(i2["route"])), None)
                    if lead is None:
                        raise EngineError("the lead under the trunk was not drawn")
                    eng._no_via, eng._via_allow = set(straps), None
                    r = maze.join(eng, net, piece, [lead], seconds=left(), avoid=set(straps), max_expand=8000000)
                    if not r.get("ok"):
                        raise EngineError(r.get("why") or "no path to the lead")
                    r["note"] = note
                    return r
                except EngineError:
                    self._put_routing_state(keep)
                    self.store.version += 1
            return None
        finally:
            eng._no_via, eng._via_allow = None, None

    def _bridge_over_trunk(self, net, piece, seconds=60.0):
        """Last way of a piece of a strapped net to the rest of it when the strapped device lies between the piece and the net's
        trunk: a bridge on met5 from the end of one of the net's own stripes, OVER the trunk of the other current net (which
        takes met3 and met4 along the whole side of the device), down to a met4 pad outside the device, and from there an
        ordinary wire to the piece. A pass device that fills the width of the layout left the supply rings of every small
        component on the output side unconnected in three of fourteen runs (2026-12-02). The branch carries no load current;
        it leaves the strap at a stripe, not at the pin. -> maze.join result (with the bridge) or None."""
        from . import maze
        eng = self.eng
        rs = [sh["rect"] for sh in piece["shapes"]]
        if not rs:
            return None
        px, py = sum((r[0] + r[2]) / 2 for r in rs) / len(rs), sum((r[1] + r[3]) / 2 for r in rs) / len(rs)
        t_end = time.time() + seconds
        W5, PAD = LAYERS["met5"]["min_w"], 1.3
        for cname, comp in self.s["components"].items():
            if not comp.get("box"):
                continue
            try:
                g = eng.placed(cname)
            except EngineError:
                continue
            if net not in ((g.get("halo") or {}).get("for_the_current_nets") or []):
                continue
            ox, oy = eng.origin(cname)
            cw, ch = eng.size(cname)
            up = py > oy + ch / 2                                  # the piece lies above the device: the bridge leaves at the top
            stripes = [w for w in self.s["wires"] if w["net"] == net and w.get("strap") and w["layer"] == "met4"
                       and (w["rect"][3] - w["rect"][1]) > (w["rect"][2] - w["rect"][0]) and w["rect"][0] >= ox - 0.01 and w["rect"][2] <= ox + cw + 0.01]
            for w in sorted(stripes, key=lambda w: abs((w["rect"][0] + w["rect"][2]) / 2 - px))[:6]:
                r = w["rect"]
                x = sn((r[0] + r[2]) / 2)
                ya = sn(r[3] - 1.0) if up else sn(r[1] + 1.0)
                for d_ in (1.1, 2.2, 3.4, 5.0):
                    if time.time() > t_end - 5:
                        return None
                    yb = sn(oy + ch + d_) if up else sn(oy - d_)
                    keep = self._routing_state()
                    try:
                        i5 = eng.route(net, "met5", [[x, min(ya, yb)], [x, max(ya, yb)]], W5, extend=False)
                        i4 = eng.route(net, "met4", [[x, yb - 0.3], [x, yb + 0.3]], PAD, extend=False)
                        pad = next((t for t in eng.tagged() if t.get("id", "").startswith(i4["route"]) and t["layer"] == "met4" and t["kind"] != "viapad"), None)
                        if pad is None or not any(v["type"] == "via4" and v["route"] in (i5["route"], i4["route"]) for v in self.s["vias"]):
                            raise EngineError("the bridge has no via4 at one of its ends")
                        rj = maze.join(eng, net, piece, [pad], seconds=max(10.0, min(40.0, t_end - time.time())), max_expand=4000000)
                        if rj.get("ok"):
                            rj["note"] = (f"joined over the trunk of the other current net by a met5 bridge from a stripe of {net} on {cname}: "
                                          "this branch leaves the strap at the stripe, not at the pin")
                            rj["bridge"] = {"x": x, "y": [min(ya, yb), max(ya, yb)], "routes": [i5["route"], i4["route"]]}
                            return rj
                        raise EngineError(rj.get("why") or "no path from the pad to the piece")
                    except EngineError:
                        self._put_routing_state(keep)
                        self.store.version += 1
        return None

    def _join_track_of_strapped(self, net, piece, straps, seconds):
        """Last way of a piece of a strapped net to the rest of it: on metal 2 straight onto the nearest TRACK of the net in the
        strapped component, from the side the piece lies on. A device that fills the width of the layout has the trunk of the
        other current net along that side on met3 and met4 and its own trunk on the far side; under the other trunk only met2
        is free, and a wire that reaches a track of its own net end-on is otherwise not found (the search keeps clear of the
        sides of its own metal). The wire lands where a stripe of ANOTHER net lies above, clear of this net's via pads.
        -> maze.join result or None."""
        from . import maze
        eng = self.eng
        ys = [(sh["rect"][1] + sh["rect"][3]) / 2 for sh in piece["shapes"]]
        xs = [(sh["rect"][0] + sh["rect"][2]) / 2 for sh in piece["shapes"]]
        if not ys:
            return None
        py, px = sum(ys) / len(ys), sum(xs) / len(xs)
        t_end = time.time() + seconds
        for cname, comp in self.s["components"].items():
            if not comp.get("box"):
                continue
            try:
                g = eng.placed(cname)
            except EngineError:
                continue
            if net not in ((g.get("halo") or {}).get("for_the_current_nets") or []):
                continue
            sd = sorted((b for b in g["bars"] if b.get("kind") == "sd" and not b.get("hidden")), key=lambda b: b["rect"][1])
            if not sd:
                continue
            side, bar = ("down", sd[0]) if py < sd[0]["rect"][1] else ("up", sd[-1]) if py > sd[-1]["rect"][3] else (None, None)
            if bar is None or bar["net"] != net:
                continue
            br = bar["rect"]
            sh = next((t for t in eng.tagged() if t["net"] == net and t["kind"] == "term" and t["layer"] == "met2"
                       and abs(t["rect"][1] - br[1]) < 0.02 and abs(t["rect"][3] - br[3]) < 0.02 and t["rect"][0] < br[2] and t["rect"][2] > br[0]), None)
            if sh is None:
                continue
            pads = [t["rect"] for t in eng.tagged() if t["net"] == net and t["kind"] == "viapad" and t["layer"] == "met2"
                    and t["rect"][3] > br[1] - 0.5 and t["rect"][1] < br[3] + 0.5]
            spots = sorted({round((w["rect"][0] + w["rect"][2]) / 2, 2) for w in self.s["wires"]
                            if w.get("strap") and w["net"] != net and (w["rect"][3] - w["rect"][1]) > (w["rect"][2] - w["rect"][0])
                            and w["rect"][0] >= br[0] and w["rect"][2] <= br[2] and w["rect"][1] <= br[3] and w["rect"][3] >= br[1]},
                           key=lambda x: abs(x - px))
            spots = [x for x in spots if not any(p[0] < x + 1.0 and p[2] > x - 1.0 for p in pads)][:4]
            for x in spots:
                left = t_end - time.time()
                if left < 5:
                    return None
                spot = (x - 0.5, br[1], x + 0.5, br[3])
                cor = (x - 0.5, br[1] - 1.6, x + 0.5, br[3]) if side == "down" else (x - 0.5, br[1], x + 0.5, br[3] + 1.6)
                dst = dict(sh, rect=spot)
                eng._no_via, eng._via_allow = set(straps) | {sh["id"]}, None
                r = maze.join(eng, net, piece, [dst], seconds=min(left, max(20.0, seconds / 2)), avoid=set(straps) | {sh["id"]}, allow=("met2", cor), max_expand=8000000)
                if r.get("ok"):
                    r["note"] = f"joined on met2 to a track of {net} in {cname} (the trunk could not be reached from this side)"
                    return r
        return None

    def _sense_rest(self, net, seconds=90.0):
        """Every piece of a strapped net that is not on the straps yet -> the trunk at the pin. [{from, length_um | failed}]"""
        from . import maze
        out = []
        for p in [q for q in maze.islands(self.eng, net) if q["terms"]]:
            if any(w.get("strap") for w in self.s["wires"] if any(sh["id"] == w["id"] for sh in p["shapes"])):
                continue
            try:
                r = self._sense_join(net, p, seconds=seconds)
            except EngineError as e:
                r = {"ok": False, "why": str(e)[:160]}
            out.append({"from": p["terms"][:3], **({"length_um": r["length_um"], **({"note": r["note"]} if r.get("note") else {})} if r.get("ok")
                                                   else {"failed": r.get("why")})})
        return out

    def t_sense_wire(self, net, component):
        from . import maze
        net = self.eng._net(net)
        self._comp(component)
        if not any(w.get("strap") and w["net"] == net for w in self.s["wires"]):
            raise EngineError(f"net {net} has no current straps; call strap_net(net, component, side) first (or use route for an ordinary net)")
        pieces = maze.islands(self.eng, net)
        mine = [p for p in pieces if any(t.startswith(component + ".") for t in p["terms"])]
        if not mine:
            raise EngineError(f"component {component} has no terminal on net {net}")
        out = {"net": net, "component": component, "wires": []}
        for p in mine:
            if any(sh.get("strap") or (sh["kind"] == "wire" and next((w for w in self.s["wires"] if w["id"] == sh["id"] and w.get("strap")), None)) for sh in p["shapes"]):
                routes = sorted({w["route"] for w in self.s["wires"] if w["net"] == net and not w.get("strap") and any(sh["id"] == w["id"] for sh in p["shapes"])})
                out["wires"].append({"already_joined_to_the_strap_through": routes or "its own tracks (it lies under a stripe)",
                                     "note": "to make it a sense connection at the pin, delete_route these and call sense_wire again" if routes else
                                             "this component carries the straps itself"})
                continue
            r = self._sense_join(net, p)
            if not r.get("ok"):                                  # e.g. a capacitor terminal: it leaves through a short column of its own
                ar = self.t_auto_route([net], retry=False)
                done = [x for x in ar.get("routed", []) if x.get("net") == net]
                if not done or not self.eng.connectivity(net)["connected"] and not any("length_um" in y for x in done for y in x.get("sense_wires") or []):
                    raise EngineError(f"no path from {component} to the trunk of {net} at the pin: {r.get('why')}; " + json.dumps(ar.get("failed"))[:200])
                out["wires"].append({"through_a_column_of_its_own": done[0].get("x"), "sense_wires": done[0].get("sense_wires")})
                continue
            out["wires"].append({k: r[k] for k in ("routes", "length_um", "vias", "layers") if k in r} | ({"note": r["note"]} if r.get("note") else {}))
        out["status"] = self._net_status(net)
        return out

    def net_currents(self):
        """{net: mA} of the nets that carry load current (Engine.net_currents)."""
        return self.eng.net_currents()

    def measure_currents(self):
        """Once per layout state, at the start of a flow: the currents of the nets and devices from a simulation of the schematic
        under the bench conditions with the largest currents (postsim.operating_currents; 15 s, kept on disk), written to the
        state (currents_mA) where Engine.net_currents and Engine.current_carriers read them. Nothing happens for a design whose
        bench gives no such conditions, for a block of a larger design, or with OLA_MEASURE_CURRENTS=0. -> the record or None"""
        if not C.MEASURE_CURRENTS or "currents_mA" in self.s or self.D.d.get("block"):
            return self.s.get("currents_mA") or None
        from . import postsim
        try:
            r = postsim.operating_currents(self.D.d)
        except Exception as e:
            r = {"error": repr(e)[:200]}
        if not r:
            return None
        if "error" in r:
            self.s["currents_mA"] = {"error": r["error"]}
            return self.s["currents_mA"]
        keep = lambda d: {k: v for k, v in d.items() if v >= 0.01}
        self.s["currents_mA"] = {"condition": r["condition"], "nets": {n: v for n, v in keep(r["nets"]).items() if n in self.D.nets},
                                 "devices": keep(r["devices"]), "source": "simulation of the schematic"}
        self.eng._gen_cache.clear()
        self.eng._carriers = (None, None)
        return self.s["currents_mA"]

    # ---- stages (make_stages): short straps inside a stage, met4 links between stages
    def _try_route(self, net, layer, path, width=None):
        try:
            return self.eng.route(net, layer, path, width, extend=False)["route"]
        except EngineError:
            return None

    def _anchor(self, net, bars, xr):
        """One met3 strap over the tracks `bars` of a net (all inside the x range xr of one stage or component), each track pulled
        to it along its own height. -> ({"x", "y0", "y1"}, [route ids]) or (None, [])."""
        ys = [(b["rect"][1] + b["rect"][3]) / 2 for b in bars]
        y0, y1 = min(ys), max(ys)
        inside = lambda b, x: b["rect"][0] + 0.2 <= x <= b["rect"][2] - 0.2
        need = lambda b, x: 0.0 if inside(b, x) else min(abs(x - b["rect"][0]), abs(x - b["rect"][2]))
        cands = sorted((round(xr[0] + 0.1 * k, 3) for k in range(int((xr[1] - xr[0]) / 0.1) + 1)), key=lambda x: (round(sum(need(b, x) for b in bars), 1), x))
        for x in cands[:60]:
            rids = []
            r = self._try_route(net, "met3", [[x, y0 - 0.2], [x, y1 + 0.2]])
            ok = r is not None
            if ok:
                rids.append(r)
                for b, y in zip(bars, ys):
                    if inside(b, x):
                        continue
                    a = b["rect"][2] - 0.05 if x > b["rect"][2] - 0.2 else b["rect"][0] + 0.05
                    e = self._try_route(net, "met2", [[a, y], [x + (0.2 if x > a else -0.2), y]], round(b["rect"][3] - b["rect"][1], 2))
                    if e is None:
                        ok = False
                        break
                    rids.append(e)
            if ok:
                return {"x": x, "y0": y0 - 0.2, "y1": y1 + 0.2}, rids
            for r in rids:
                self.eng.delete_route(r)
        return None, []

    def _link(self, net, a, b):
        """A met4 wire between two anchors (straps or a capacitor mesh): straight when their heights overlap, else with one corner.
        A wire counts only when the net has fewer islands afterwards (a via that could not be placed leaves it unjoined)."""
        n0 = len(self.eng.connectivity(net)["islands"])

        def tried(path):
            r = self._try_route(net, "met4", path)
            if r and len(self.eng.connectivity(net)["islands"]) < n0:
                return r
            if r:
                self.eng.delete_route(r)
            return None
        for q, o in ((a, b), (b, a)):                         # a capacitor mesh is wide: aim at the point of it nearest to the other anchor
            if q.get("mesh"):
                q["x"] = round(min(max(o["x"], q["mx0"] + 0.3), q["mx1"] - 0.3), 3)
        lo, hi = max(a["y0"], b["y0"]) + 0.2, min(a["y1"], b["y1"]) - 0.2
        if abs(a["x"] - b["x"]) < 0.25:                       # one above the other: a vertical met4 piece from the one into the other
            dn, up = (a, b) if (a["y0"] + a["y1"]) < (b["y0"] + b["y1"]) else (b, a)
            for x in (a["x"], b["x"]):
                r = tried([[x, dn["y1"] - 0.5], [x, up["y0"] + 0.5]]) if up["y0"] - dn["y1"] > -0.6 else None
                if r:
                    return r
            return None
        ys = [round(lo + 0.2 * k, 3) for k in range(int(max(0.0, hi - lo) / 0.2) + 1)] if hi >= lo else []
        mid = (lo + hi) / 2
        for y in sorted(ys, key=lambda v: abs(v - mid))[:12]:
            r = tried([[a["x"], y], [b["x"], y]])
            if r:
                return r
        pts = lambda q: [round(q["y0"] + 0.3 + k * (q["y1"] - q["y0"] - 0.6) / 4, 3) for k in range(5)] if q["y1"] - q["y0"] > 0.8 else [round((q["y0"] + q["y1"]) / 2, 3)]
        near = lambda q, y: sorted(pts(q), key=lambda v: abs(v - y))
        xa = [a["x"]] if not a.get("mesh") else [round(a["mx0"] + 0.3 + k * (a["mx1"] - a["mx0"] - 0.6) / 3, 3) for k in range(4)]
        xb = [b["x"]] if not b.get("mesh") else [round(b["mx0"] + 0.3 + k * (b["mx1"] - b["mx0"] - 0.6) / 3, 3) for k in range(4)]
        for ya in near(a, (b["y0"] + b["y1"]) / 2):               # one corner: along from a at its height, then up or down into b; or the other way round
            for yb in near(b, ya):
                if abs(ya - yb) < 0.4:
                    continue
                for x1 in sorted(xa, key=lambda v: abs(v - b["x"])):
                    for x2 in sorted(xb, key=lambda v: abs(v - x1)):
                        for path in ([[x1, ya], [x1, yb], [x2, yb]], [[x1, ya], [x2, ya], [x2, yb]]):
                            r = tried(path)
                            if r:
                                return r
        return None

    def t_route_stages(self, nets=None):
        eng, D = self.eng, self.D
        comps = self.s["components"]
        stage_of = {n: c.get("stage") for n, c in comps.items() if c.get("stage") and c.get("box")}
        if not stage_of:
            raise EngineError("no stage is placed (make_stages builds stages in the floorplan stage)")
        placed = eng.placed_all()
        xr = {}
        for cn, stg in stage_of.items():
            b = placed[cn]["bbox"]
            xr[stg] = (min(xr.get(stg, (b[0], b[2]))[0], b[0]), max(xr.get(stg, (b[0], b[2]))[1], b[2]))
        from . import checks as K_
        loop = K_.all_loop_nets(D)
        cand = [n for n in D.nets if D.net_type(n) != "supply" and n not in D.pins and any(t.get("comp") in stage_of for t in eng.terminals(n))]
        if nets:
            cand = [eng._net(n) for n in nets]
        drives = lambda n: any(c_.endswith(".G") for c_ in D.nets[n].get("connections", []))
        cand.sort(key=lambda n: (n not in loop, not drives(n), n))        # nets inside a stage first get the straps nearest to their tracks
        cand.sort(key=lambda n: len({stage_of.get(t.get("comp"), t.get("comp")) for t in eng.terminals(n)}))
        out = {"routed": [], "partly": [], "failed": [], "skipped_already_connected": []}
        for net in cand:
            if eng.connectivity(net)["connected"]:
                out["skipped_already_connected"].append(net)
                continue
            groups = {}
            for t in eng.terminals(net):
                groups.setdefault(stage_of.get(t.get("comp")) or t.get("comp"), []).append(t)
            anchors, rids, bad = [], [], []
            order = sorted(groups.items(), key=lambda kv: min(t["rect"][0] for t in kv[1]))
            gb = {g: (min(placed[c]["bbox"][0] for c in {t["comp"] for t in ts}), max(placed[c]["bbox"][2] for c in {t["comp"] for t in ts})) for g, ts in order}
            is_cap = lambda g: g in placed and placed[g]["kind"] == "cap"
            done = set()
            for (g1, t1), (g2, t2) in zip(order, order[1:]):   # two neighbouring stages: ONE strap in the gap between them takes the tracks of both
                if g1 in done or g2 in done or is_cap(g1) or is_cap(g2) or g1 not in xr or g2 not in xr:
                    continue
                b1, b2 = [t for t in t1 if t["layer"] == "met2"], [t for t in t2 if t["layer"] == "met2"]
                y1r = (min(t["rect"][1] for t in b1), max(t["rect"][3] for t in b1)) if b1 else None
                y2r = (min(t["rect"][1] for t in b2), max(t["rect"][3] for t in b2)) if b2 else None
                if not b1 or not b2 or not (0.5 <= gb[g2][0] - gb[g1][1] <= 3.0) or min(y1r[1], y2r[1]) < max(y1r[0], y2r[0]) - 1.0:
                    continue
                a, rr = self._anchor(net, b1 + b2, (gb[g1][1] - 0.15, gb[g2][0] + 0.15))
                if a:
                    a["group"] = f"{g1}+{g2}"
                    anchors.append(a)
                    rids += rr
                    done |= {g1, g2}
            for g, ts in order:
                if g in done:
                    continue
                mesh = [t for t in ts if t["layer"] == "met4"]
                if mesh:                                      # a capacitor's top-plate mesh is its own anchor
                    r = mesh[0]["rect"]
                    anchors.append({"x": round((r[0] + r[2]) / 2, 3), "y0": r[1], "y1": r[3], "mesh": True, "mx0": r[0], "mx1": r[2], "group": g})
                    continue
                bars = [t for t in ts if t["layer"] == "met2"]
                if not bars:
                    continue
                spans = None
                if is_cap(g):                                 # bottom-plate tracks: no met3 inside a capacitor component; a stub beside it,
                    bb_ = placed[g]["bbox"]                    # first on the side that faces the rest of the net, nearest position first
                    others = [t["rect"][0] for g2, ts2 in groups.items() if g2 != g for t in ts2] or [bb_[2] + 1]
                    right = sum(o > (bb_[0] + bb_[2]) / 2 for o in others) * 2 >= len(others)
                    R_ = [(bb_[2] + 0.3 + 0.8 * k_, bb_[2] + 1.0 + 0.8 * k_) for k_ in range(4)]
                    L_ = [(bb_[0] - 1.0 - 0.8 * k_, bb_[0] - 0.3 - 0.8 * k_) for k_ in range(4)]
                    spans = [x_ for pair in zip(*((R_, L_) if right else (L_, R_))) for x_ in pair]
                    a, rr = None, []
                    while spans and a is None:
                        a, rr = self._anchor(net, bars, spans.pop(0))
                else:
                    span = xr.get(g) or (min(t["rect"][0] for t in bars) - 0.6, max(t["rect"][2] for t in bars) + 0.6)
                    a, rr = self._anchor(net, bars, span)
                if a is None:
                    bad.append(g)
                    continue
                a["group"] = g
                a.update(rids=rr, spans=spans, bars=bars)
                anchors.append(a)
                rids += rr
            # links, nearest first: each anchor not yet joined goes to the nearest one that is
            dist = lambda a, b: abs(a["x"] - b["x"]) + max(0.0, max(a["y0"], b["y0"]) - min(a["y1"], b["y1"]))
            joined, rest = anchors[:1], anchors[1:]
            while rest:
                a, b = min(((a, b) for a in rest for b in joined), key=lambda ab: dist(*ab))
                r = "same column" if eng.connectivity(net)["connected"] else None
                while r is None:
                    for b2 in sorted(joined, key=lambda q: dist(a, q))[:3]:
                        r = self._link(net, b2, a)
                        if r:
                            break
                    if r is not None or not a.get("spans"):
                        break
                    for x_ in a["rids"]:                          # a capacitor stub that cannot be reached: try the next position beside the capacitor
                        self.eng.delete_route(x_)
                        rids.remove(x_)
                    a2, rr2 = None, []
                    while a["spans"] and a2 is None:
                        a2, rr2 = self._anchor(net, a["bars"], a["spans"].pop(0))
                    if a2 is None:
                        a["rids"] = []
                        break
                    a.update(a2, rids=rr2)
                    rids += rr2
                if r is None:
                    bad.append(f"{a['group']}")
                elif r != "same column":
                    rids.append(r)
                rest.remove(a)
                joined.append(a)
            con = eng.connectivity(net)
            rec = {"net": net, "straps": len(anchors), "wires": len(rids)}
            if con["connected"]:
                out["routed"].append(rec)
            elif rids:
                out["partly"].append({**rec, "not_joined": bad, "islands": len(con["islands"])})
            else:
                out["failed"].append({"net": net, "not_joined": bad})
        self.store.version += 1
        out["next"] = ("auto_route() now completes the nets listed under partly / failed and routes supplies and pins; check_rules('routing') "
                       "measures the result (RT-18, RT-19)")
        return out

    def _column_x(self, net):
        """x of the met3 column of a net (its tallest vertical met3 wire), or None."""
        best = None
        for w_ in self.s["wires"]:
            if w_["net"] == net and w_["layer"] == "met3":
                r_ = w_["rect"]
                if r_[3] - r_[1] > max(r_[2] - r_[0], 1.0) and (best is None or r_[3] - r_[1] > best[0]):
                    best = (r_[3] - r_[1], round((r_[0] + r_[2]) / 2, 3))
        return best[1] if best else None

    def t_auto_route(self, nets=None, side="right", widths=None, interior=True, retry=True, _force_x=None, symmetric=None, _avoid=None):
        eng, D = self.eng, self.D
        bb = eng.comp_bbox()
        if not bb:
            raise EngineError("nothing is placed yet")
        # Mirrored columns (from generation 5, for a design with matched net pairs): the second net of a pair takes the mirror
        # image of its partner's column about the axis of the components, the first one only a place whose mirror image is free,
        # and a net that is its own mirror image (clock, tail, a supply) gets a twin column at the mirror place. The two halves
        # then see the same columns at the same distances: equal wire capacitance and equal coupling to every aggressor (RT-07,
        # RT-21) by construction, where the placement allows it. What could not be mirrored is listed in the answer.
        pairs_ = D.mirror_net_pairs() if D.matched_net_pairs() else []     # with the partners the circuit's symmetry implies
        sym_mode = bool(pairs_) and _force_x is None and (symmetric if symmetric is not None else (self.s.get("gen") or 0) >= 5)
        axis = round(round((bb[0] + bb[2]) / 2 / 0.005) * 0.005, 3)
        off_axis = []
        if sym_mode:
            # the axis is that of the components that hold the matched pairs (not the middle of the whole layout: a component
            # beside them would shift it), and those components should stand on it exactly
            md_ = D.matched_devices()
            cx_ = {cn: round(c_["box"]["x"] + c_["box"]["w"] / 2, 4) for cn, c_ in self.s["components"].items()
                   if c_.get("box") and any(d_ in md_ for d_ in c_["devices"])}
            if cx_:
                vs_ = sorted(cx_.values())
                axis = round(round(vs_[len(vs_) // 2] / 0.005) * 0.005, 3)
                off_axis = [{"component": cn, "off_um": round(v - axis, 3)} for cn, v in sorted(cx_.items()) if abs(v - axis) > 0.011]
        mirror_x = lambda xv: round(round((2 * axis - xv) / 0.005) * 0.005, 3)
        rank = {"differential_pair": 0, "bias": 1, "signal": 2, "clock": 3, "supply": 4}
        if sym_mode:                                           # the supply columns before the clocked ones: they then stand between the
            rank = {**rank, "supply": 3, "clock": 4}          # sensitive columns and the clock, on both sides (a shield, and equal)
        if nets:
            order = [eng._net(n) for n in nets]
        else:
            order = sorted(D.nets, key=lambda n: (rank.get(D.net_type(n), 2), not D.nets[n].get("sensitive"), n))
        if sym_mode:                                           # the partner right after its net: nothing may take the mirror place between them
            mate_of = {a_: b_ for a_, b_ in pairs_} | {b_: a_ for a_, b_ in pairs_}
            seq_, seen_ = [], set()
            for n_ in order:
                if n_ in seen_:
                    continue
                seq_.append(n_)
                seen_.add(n_)
                m_ = mate_of.get(n_)
                if m_ in order and m_ not in seen_:
                    seq_.append(m_)
                    seen_.add(m_)
            order = seq_
        widths = widths or {}
        sgn = 1 if side != "left" else -1
        full = D.d.get("level") == "pll_block"
        out = {"routed": [], "skipped_already_connected": [], "failed": []}
        st_ = self.strap_current_nets(nets) if retry else []     # load-current nets: their straps before any column
        if st_:
            out["current_straps"] = st_
        for net in order:
            con = eng.connectivity(net)
            is_pin = net in D.pins
            has_pin = any(p["net"] == net for p in self.s["pins"])
            on_strap = eng.strapped_terminals(net)
            if on_strap:
                # a current net: its pin stands on the trunk of its straps and stays there. Its other components get a thin column
                # of their own, which is then joined to the trunk AT THE PIN (a sense wire), never to the strap along the current path
                is_pin = False
            terms = [t for t in eng.terminals(net) if t["id"] not in on_strap]
            if not terms:
                continue
            acc = eng.pin_access().get(net) if (is_pin and full) else None
            if con["connected"] and (not is_pin or (has_pin and (not full or (acc and acc["ok"])))):
                out["skipped_already_connected"].append(net)
                continue
            if len(terms) == 1 and not is_pin and not on_strap:
                continue
            ys = [(t["rect"][1] + t["rect"][3]) / 2 for t in terms]
            y0, y1 = (bb[1], bb[3]) if (is_pin and full) else (min(ys), bb[3] if is_pin else max(ys))
            short = bool(is_pin and full and K.short_pin(D, net, bb[3] - bb[1]))
            if short:                                          # RT-17: over its own terminals only, at least the minimum height
                minh = float(K.rules()["RT-17"].get("short_column_min_um", 4.0))
                y0, y1 = min(ys), max(ys)
                if y1 - y0 < minh:
                    y0, y1 = (y0 + y1 - minh) / 2, (y0 + y1 + minh) / 2
                    y0, y1 = (bb[1], bb[1] + minh) if y0 < bb[1] else (bb[3] - minh, bb[3]) if y1 > bb[3] else (y0, y1)
                y0, y1 = sn(round(y0 / 0.005) * 0.005), sn(round(y1 / 0.005) * 0.005)
            # the height a place is TESTED over: a pin's track must be free over the whole block, also where a short column
            # leaves it empty, because the top level lengthens the column along it into a channel
            ty0, ty1 = (bb[1], bb[3]) if (is_pin and full) else (y0, y1)
            kept_ = {n_: t_ for n_, t_ in (self.s.get("pin_tracks") or {}).items() if n_ != net
                     and any(w_["net"] == n_ and w_["layer"] == "met3" and abs((w_["rect"][0] + w_["rect"][2]) / 2 - t_["x"]) < 0.01 for w_ in self.s["wires"])}
            if on_strap and y1 - y0 < 1.2:                     # one terminal beside the straps: a short column for the sense wire to start from
                y0, y1 = round(y0 - 0.6, 3), round(y1 + 0.6, 3)
            W = check_width(widths.get(net) or eng.net_width(net) or (0.6 if D.net_type(net) == "supply" else 0.4), f"width of {net}")
            if widths.get(net) or D.net_type(net) == "supply":
                eng.note_width(net, W)
            shapes = eng.tagged()
            # candidate column positions: anywhere from the left channel to the right channel, nearest to the net's own tracks first
            # (cost = total length the tracks must be extended). A column may run over resistors and unmatched devices, where met3
            # is free; it may not cross matched devices (keep-out), and capacitor plates block met3 anyway.
            side = (bb[2] if sgn > 0 else bb[0]) + sgn * (0.3 + W / 2)
            m2 = [t["rect"] for t in terms if t["layer"] == "met2"] or [t["rect"] for t in terms]
            cost = lambda xv: sum(max(0.0, r_[0] + 0.2 - xv, xv - (r_[2] - 0.2)) for r_ in m2) + (0.0 if bb[0] <= xv <= bb[2] else 0.3)
            n_in = int((bb[2] - bb[0]) / 0.2)
            cands = [round(bb[0] + 0.2 * k_, 3) for k_ in range(n_in + 1)] + [round(side + sgn * 0.1 * k_, 3) for k_ in range(600)]
            if not interior:
                cands = cands[n_in + 1:]
            cands.sort(key=lambda xv: (round(cost(xv), 1), abs(xv - side)))
            ok, err, tries = False, None, 0
            # inside a capacitor array a met3 column sits among plates, tabs and their vias (wide-metal spacing, via spacing): columns
            # stay out of capacitor components altogether. Wires that must cross capacitors do it on met5, at the top level.
            caps = [(g["bbox"][0] - 0.4, g["bbox"][1] - 0.4, g["bbox"][2] + 0.4, g["bbox"][3] + 0.4) for g in eng.placed_all().values() if g["kind"] == "cap"]
            in_cap = lambda r_: any(r_[0] < c_[2] and r_[2] > c_[0] and r_[1] < c_[3] and r_[3] > c_[1] for c_ in caps)
            # What a column may cross (2026-12-01). A matched component the net BELONGS to may be crossed when the column covers
            # its matched devices equally (checked after it is drawn: cover_balance); a matched component of other nets never.
            # A clocked / noisy net does not cross a component that carries a sensitive net, nor the other way round, and the two
            # kinds keep 1 um apart where they run side by side: such positions are tried only after all the others (class_bad).
            cls = eng.net_class(net)
            foes = [w_["rect"] for w_ in self.s["wires"] if w_["layer"] == "met3" and w_["net"] != net and cls
                    and eng.net_class(w_["net"]) == ("sensitive" if cls == "aggressor" else "aggressor")
                    and [net, w_["net"]] not in pairs_ and [w_["net"], net] not in pairs_]
            T10 = K.rules()["RT-10"]["max_parallel_run_um"]

            def class_bad(r_):
                if not cls:
                    return False
                if any(min(r_[3], f_[3]) - max(r_[1], f_[1]) > T10 and max(f_[0] - r_[2], r_[0] - f_[2]) < 1.0 for f_ in foes):
                    return True
                return bool(eng.crossing_conflicts(net, r_, "met3", min_run=T10))
            later = [x for x in cands if bb[0] - 1.2 <= x <= bb[2] + 1.2 and class_bad((x - W / 2, y0 - W / 2, x + W / 2, y1 + W / 2))] if cls else []
            if later:
                skip_ = set(later)
                cands = [x for x in cands if x not in skip_] + later
            if _force_x is not None:                           # the mirrored column of a matched pair: this place or none
                cands = [_force_x]
            mate = next((b_ if a_ == net else a_ for a_, b_ in pairs_ if net in (a_, b_)), None)
            want_x = why_not = None
            if sym_mode and mate:
                xp = self._column_x(mate)

                ys_m = [(t_["rect"][1] + t_["rect"][3]) / 2 for t_ in eng.terminals(mate)] or ys
                pin_m = mate in D.pins                         # the partner's own height: its column may be taller than this one
                my0, my1 = (bb[1], bb[3]) if (pin_m and full) else (min(ys_m + [y0]), bb[3] if pin_m else max(ys_m + [y1]))

                def place_free(xv, who):
                    r_ = (xv - W / 2, my0 - W / 2, xv + W / 2, my1 + W / 2)
                    return not eng.conflicts("met3", r_, who, shapes) and not (bb[0] <= xv <= bb[2] and (eng.over_keepout(r_, who) or in_cap(r_)))
                if xp is not None:                             # the partner stands: its mirror place first
                    want_x = mirror_x(xp)
                    cands = [want_x] + [c_ for c_ in cands if abs(c_ - want_x) > 1e-6]
                else:                                          # the first of the pair: a place whose mirror image is free for the partner
                    good_ = [c_ for c_ in cands if abs(mirror_x(c_) - c_) >= W + 0.3 and place_free(mirror_x(c_), mate)]
                    # on the side where its own bars stand: in a mirror row the partner's bar lies at the same height on the other
                    # half, and a track cannot pass through it (the partner could then not take the mirror place either)
                    ym_ = {round((t_["rect"][1] + t_["rect"][3]) / 2, 2) for t_ in eng.terminals(mate) if t_["layer"] == "met2"}
                    tied_ = [r_ for r_ in m2 if round((r_[1] + r_[3]) / 2, 2) in ym_] or m2      # the bars that share a height with the partner's
                    mx_ = sum((r_[0] + r_[2]) / 2 for r_ in tied_) / len(tied_)
                    if abs(mx_ - axis) > 0.3:
                        good_.sort(key=lambda c_: (c_ - axis) * (mx_ - axis) <= 0)
                    gs_ = set(good_)
                    cands = good_ + [c_ for c_ in cands if c_ not in gs_]
            if sym_mode and not mate and _force_x is None and D.net_type(net) != "supply" and not on_strap:
                # A net that is its own mirror image (a clock, a tail, a bias) and has no partner: first ON the axis, where both
                # halves see it at the same distance; then the places whose mirror place is free for a twin column; the rest
                # last. Seen 2026-12-02 (comp_double_tail, Qwen3.5-9B): the clock column stood 0.3 um beside the column of ONE
                # input over 4.5 um, 0.33 fF to that input and 0.02 fF to the other one, and the comparator decided wrongly
                # at every input below 10 mV although all three pairs were mirrored.
                free2_ = lambda xv: (lambda r_: not eng.conflicts("met3", r_, net, shapes)
                                     and not (bb[0] <= xv <= bb[2] and (eng.over_keepout(r_, net) or in_cap(r_))))((xv - W / 2, y0 - W / 2, xv + W / 2, y1 + W / 2))
                twin_ok = [c_ for c_ in cands if abs(mirror_x(c_) - c_) >= W + 0.3 and free2_(mirror_x(c_))]
                ts_ = set(twin_ok)
                cands = [axis] + [c_ for c_ in twin_ok if abs(c_ - axis) > 1e-6] + [c_ for c_ in cands if c_ not in ts_ and abs(c_ - axis) > 1e-6]
            if _avoid and _avoid.get(net):                    # places this net's column already had, where its partner found no mirror place
                cands = [c_ for c_ in cands if all(abs(c_ - a_) > 1e-6 for a_ in _avoid[net])]
            tol6 = K.rules()["RT-06"].get("max_cover_diff_pct", 10.0)
            def kept_track(xv):                              # the track of another net's short pin column, over the whole block
                return any(abs(xv - t_["x"]) < (W + t_["w"]) / 2 + 0.3 for t_ in kept_.values())
            for x in cands:
                rect = (x - W / 2, ty0 - W / 2, x + W / 2, ty1 + W / 2)
                if kept_track(x) or eng.conflicts("met3", rect, net, shapes) or (bb[0] <= x <= bb[2] and (eng.over_keepout(rect, net) or in_cap(rect))):
                    continue
                tries += 1
                if tries > 25:
                    break
                over_own = bb[0] <= x <= bb[2] and eng.over_keepout(rect)       # only its own matched component(s) can be under it here
                self.store.checkpoint()
                try:
                    info = eng.route(net, "met3", [[x, y0], [x, y1]], W)
                    if info.get("blocked") and bb[0] <= x <= bb[2] and tries <= 20:
                        raise EngineError("some tracks cannot reach this column")      # try the next position; the side channel comes last
                    if info.get("warnings") and tries <= 20:
                        raise EngineError("a via was refused at this column: " + str(info["warnings"][0])[:120])
                    if over_own and eng.cover_balance(eng.net_comps(net), tol_pct=tol6):
                        # alone it covers one matched device more than the other. The two nets of a matched pair go over their
                        # component as MIRRORED columns: the other net's column at the same distance on the other side of the
                        # component's axis, and the pair of them covers both devices alike
                        paired = False
                        if mate and _force_x is None and not eng.connectivity(mate)["connected"]:
                            for cn in sorted(eng.net_comps(net) & eng.net_comps(mate)):
                                kb = eng._ko[1].get(cn) or []
                                if not any(overlap(rect, k_) for k_ in kb):
                                    continue
                                # where the other net's column makes the cover equal depends on the pattern of the array: the
                                # mirror place for A B / A B A B, the neighbouring finger for A B B A. The mirror place first,
                                # then the fingers of the component, nearest to it first; each is tried and measured
                                axis = (min(k_[0] for k_ in kb) + max(k_[2] for k_ in kb)) / 2
                                xm = sn(round((2 * axis - x) / 0.005) * 0.005)
                                fxs = sorted({round(f_["x"], 3) for f_ in eng.placed(cn)["fingers"] if not f_.get("dummy")}, key=lambda v: abs(v - xm))
                                for x2 in [xm] + fxs[:6]:
                                    if abs(x2 - x) < W + 0.3:
                                        continue
                                    keep2 = self._routing_state()
                                    try:
                                        r2 = self.t_auto_route([mate], side="right" if sgn > 0 else "left", widths=widths, interior=True, retry=False, _force_x=x2)
                                    except EngineError:
                                        r2 = {"routed": []}
                                    if any(q["net"] == mate for q in r2.get("routed", [])) and not eng.cover_balance(eng.net_comps(net), tol_pct=tol6):
                                        paired = True
                                        out.setdefault("mirrored_pairs_over_their_component", []).append({"nets": [net, mate], "component": cn, "x": [x, x2]})
                                        out["routed"] += [q for q in r2.get("routed", []) if q["net"] == mate]
                                        break
                                    self._put_routing_state(keep2)
                                if paired:
                                    break
                        if not paired:
                            raise EngineError("over its own matched devices this column would cover one more than the other")
                    ok = True
                    self.store._undo.pop()
                    break
                except EngineError as e:
                    self.store.rollback_last()
                    err = str(e)[:260]
                    if want_x is not None and abs(x - want_x) < 1e-6:
                        why_not = err
            if not ok and _force_x is not None:
                out["failed"].append({"net": net, "reason": err or "the mirrored place is taken"})
                continue
            if not ok:                                        # nothing of this net can reach the side channel: start beside its own tracks
                tx0, tx1 = min(t["rect"][0] for t in terms), max(t["rect"][2] for t in terms)
                cands = sorted([round(tx1 + 0.5 + 0.1 * k, 3) for k in range(200)] + [round(tx0 - 0.5 - 0.1 * k, 3) for k in range(200)],
                               key=lambda v: min(abs(v - tx0), abs(v - tx1)))
                tries = 0
                for xc in cands:
                    if kept_track(xc) or eng.conflicts("met3", (xc - W / 2, ty0 - W / 2, xc + W / 2, ty1 + W / 2), net, shapes):
                        continue
                    tries += 1
                    if tries > 14:
                        break
                    self.store.checkpoint()
                    try:
                        info = eng.route(net, "met3", [[xc, y0], [xc, y1]], W)
                        self.store._undo.pop()
                        ok, x = True, xc
                        break
                    except EngineError as e:
                        self.store.rollback_last()
                        err = str(e)[:260]
            if not ok:
                out["failed"].append({"net": net, "reason": err or "no free column position found"})
                continue
            rec = {"net": net, "route": info["route"], "x": x, "y": [round(y0, 3), round(y1, 3)], "width": W}
            if short:
                rec["short_pin_column"] = True               # RT-17: its track to the block edges stays free for the top level
                self.s.setdefault("pin_tracks", {})[net] = {"x": x, "w": W}
            if info.get("blocked"):
                rec["blocked_terminals"] = info["blocked"]
            if info.get("bridged_terminals"):
                rec["met4_jumpers"] = len(info["bridged_terminals"])
            if is_pin:
                try:
                    eng.add_pin(net, "met3", x, y1 - 0.2)
                except EngineError as e:
                    rec["pin_error"] = str(e)[:160]
            if on_strap:
                rec["sense_wires"] = self._sense_rest(net)
            elif not eng.connectivity(net)["connected"]:
                extra = self._rescue(net, x, y1, W, bb, y0)
                if extra:
                    rec["extra_columns"] = extra
            if not eng.connectivity(net)["connected"]:
                rec["still_open"] = True
            if sym_mode and mate and want_x is not None:
                if abs(x - want_x) < 1e-6:
                    out.setdefault("mirrored_pairs", []).append({"nets": [mate, net], "x": [self._column_x(mate), x], "axis": axis})
                else:
                    out.setdefault("not_mirrored", []).append({"nets": [mate, net], "why": f"the mirror place x = {want_x} of {mate}'s column could not take {net}: "
                                                               + (why_not or "another wire stands there or over matched devices")[:200]})
            elif sym_mode and not mate and abs(x - axis) > W and not on_strap:
                # its own mirror image: a twin column at the mirror place, so that both halves see this net at the same distance
                xm = mirror_x(x)
                rm_ = (xm - W / 2, y0 - W / 2, xm + W / 2, y1 + W / 2)
                shapes2 = eng.tagged()
                if not eng.conflicts("met3", rm_, net, shapes2) and not (bb[0] <= xm <= bb[2] and (eng.over_keepout(rm_, net) or in_cap(rm_))):
                    self.store.checkpoint()
                    try:
                        i2 = eng.route(net, "met3", [[xm, y0], [xm, y1]], W)
                        if i2.get("blocked") or i2.get("warnings"):
                            raise EngineError("the twin column does not reach every track")
                        self.store._undo.pop()
                        for w_ in self.s["wires"]:                # a deliberate mirror copy: trim_wires and RT-23 leave its free end alone
                            if w_["route"] == i2["route"] and w_["layer"] == "met3":
                                w_["twin"] = True
                        self.store.version += 1
                        rec["twin_column_x"] = xm
                    except EngineError:
                        self.store.rollback_last()
                if "twin_column_x" not in rec and D.net_type(net) != "supply":
                    out.setdefault("not_mirrored", []).append({"nets": [net], "why": f"no twin column at x = {xm}: this net stands on one side only (x = {x})"})
            out["routed"].append(rec)
        if sym_mode and retry and _avoid is None and out.get("not_mirrored"):
            # A pair whose second net could not take the mirror place (a track of its own does not reach it, another wire stands
            # between): both nets once more, the first one at its next place, until the partner stands at the mirror place or
            # four places were tried. The other nets stay as they are; what does not get better is put back.
            # Seen 2026-12-02 (comp_lewis_gray): one such pair of the six left 0.25 fF of difference between an input and the
            # two tail-side nodes, and 12.8 mV of offset with every other pair mirrored.
            for nm in [r_ for r_ in out["not_mirrored"] if len(r_["nets"]) == 2]:
                a_, b_ = nm["nets"]                              # a_ was drawn first, b_ could not take its mirror place
                if eng.strapped_terminals(a_) or eng.strapped_terminals(b_):
                    continue
                tried = {a_: [x_ for x_ in [self._column_x(a_)] if x_ is not None]}
                open0_ = {n_ for n_, v_ in eng.connectivity().items() if not v_["connected"]}
                for _k in range(4):
                    keep_ = self._routing_state()
                    eng.clear_routes(a_)
                    eng.clear_routes(b_)
                    try:
                        r2 = self.t_auto_route([a_, b_], side=side, widths=widths, interior=interior, retry=False, symmetric=True, _avoid=tried)
                    except EngineError:
                        r2 = {}
                    xa_ = self._column_x(a_)
                    good_ = bool(r2.get("mirrored_pairs")) and not ({n_ for n_, v_ in eng.connectivity().items() if not v_["connected"]} - open0_)
                    if good_:
                        out["not_mirrored"].remove(nm)
                        out.setdefault("mirrored_pairs", []).extend(r2["mirrored_pairs"])
                        out.setdefault("mirrored_on_another_try", []).append({"nets": [a_, b_], "places_tried": len(tried[a_]) + 1})
                        new_ = {r_["net"]: r_ for r_ in r2.get("routed", [])}
                        out["routed"] = [new_.get(r_["net"], r_) for r_ in out["routed"]]
                        break
                    self._put_routing_state(keep_)
                    if xa_ is None or any(abs(xa_ - t_) < 1e-6 for t_ in tried[a_]):
                        break
                    tried[a_].append(xa_)
            if not out["not_mirrored"]:
                out.pop("not_mirrored")
        con = eng.connectivity()
        open_ = sorted(n for n, v in con.items() if not v["connected"])
        if retry and open_:
            # A net whose track could not reach its column (another component's track in the way and no room for the jumper) is
            # tried once more by itself with its column on the other side, then in the side channel only; the first attempt is
            # put back when neither closes it. Seen 2026-11-28: one such net left a flip-flop block of a DAC open in both attempts.
            other = "left" if side != "left" else "right"
            for net in [n for n in open_ if n in order]:
                keep = self._routing_state()
                for kw_ in ({"side": other, "interior": interior}, {"side": other, "interior": False}, {"side": side, "interior": False}):
                    eng.clear_routes(net)
                    try:
                        self.t_auto_route([net], widths=widths, retry=False, **kw_)
                    except EngineError:
                        pass
                    if eng.connectivity(net)["connected"] and all(eng.connectivity(m_)["connected"] for m_ in order if m_ not in open_):
                        out.setdefault("closed_on_a_second_try", []).append({"net": net, **kw_})
                        break
                    self._put_routing_state(keep)
            con = eng.connectivity()
        out["still_open_nets"] = sorted(n for n, v in con.items() if not v["connected"])
        out["pins_missing"] = [p for p in D.pins if p not in {q["net"] for q in self.s["pins"]}]
        if sym_mode:
            out["mirror_axis_x"] = axis
            if off_axis:
                out["components_off_the_mirror_axis"] = {"components": off_axis, "note": "the columns are mirror images about x = " + str(axis) + ", these "
                                                         "components are not: their two matched nets see the columns at different distances. They belong on "
                                                         "one axis in the floorplan (align(components, axis='x')); a component that is a mirror partner of "
                                                         "another one (same size, at the mirrored place) is fine as it is"}
        return out

    def _rescue(self, net, x_main, y_main_top, W, bb, y_main_bot=None):
        """Islands of `net` that its main column cannot reach (their tracks are boxed in by a neighbouring component): give such an
        island a second met3 column in the nearest free channel next to it, run that column out above (or below) the components,
        and join it to the main column with a met4 strap there. Straps of different nets get different heights. A boxed-in
        capacitor top plate leaves on a met4 riser instead. Returns what was added."""
        eng, done = self.eng, []
        y_main_bot = bb[1] if y_main_bot is None else y_main_bot
        for _ in range(8):
            con = eng.connectivity(net)
            if con["connected"] or len(con["islands"]) < 2:
                break
            terms = {t["id"]: t for t in eng.terminals(net)}
            zones = {"up": round(bb[3] + 0.8 + self.s.get("strap_n", 0) * 0.8, 3), "down": round(bb[1] - 0.8 - self.s.get("strap_nb", 0) * 0.8, 3)}
            shapes = eng.tagged()
            ok = None
            own = [sh["rect"] for sh in shapes if sh["net"] == net and sh["layer"] == "met3" and sh["kind"] == "wire"]
            # a second column right beside one the net already has would put their vias closer than the via spacing
            near = lambda xv: any(abs((r_[0] + r_[2]) / 2 - xv) < 0.9 for r_ in own)

            def join_main(direction, ys):
                eng.route(net, "met4", [[min(xc, x_main) - 0.2, ys], [max(xc, x_main) + 0.2, ys]], 0.4, extend=False)
                if direction == "up" and ys > y_main_top - 0.1:
                    eng.route(net, "met3", [[x_main, y_main_top - 0.3], [x_main, ys]], W, extend=False)
                if direction == "down" and ys < y_main_bot + 0.1:
                    eng.route(net, "met3", [[x_main, y_main_bot + 0.3], [x_main, ys]], W, extend=False)
                after = eng.connectivity(net)
                if len(after["islands"]) >= len(con["islands"]) or after["dangling_routes"]:
                    raise EngineError("did not reduce the islands")
            for isl in sorted(con["islands"], key=len):   # the island that already holds the main column gains nothing: it is skipped below
                ts = [terms[i] for i in isl if i in terms]     # met2 tracks and capacitor top-plate meshes (met4)
                if not ts:
                    continue
                ya, yz = min((t["rect"][1] + t["rect"][3]) / 2 for t in ts), max((t["rect"][1] + t["rect"][3]) / 2 for t in ts)
                x0, x1 = min(t["rect"][0] for t in ts), max(t["rect"][2] for t in ts)
                dirs = sorted(zones, key=lambda d_: (zones[d_] - yz) if d_ == "up" else (ya - zones[d_]))
                mesh = next((t for t in ts if t["layer"] == "met4"), None)
                if mesh:                                  # a capacitor top plate with no room for a column beside it: leave on met4
                    ty, r = (mesh["rect"][1] + mesh["rect"][3]) / 2, mesh["rect"]
                    for direction in dirs:
                        ys = zones[direction]
                        ye = round(bb[3] + 0.1, 3) if direction == "up" else round(bb[1] - 0.1, 3)   # met4 to the edge, met3 through the strap zone
                        k = 0
                        while r[0] + 0.6 + 0.5 * k <= r[2] - 0.6 and not ok:
                            xc = round(r[0] + 0.6 + 0.5 * k, 3)
                            k += 1
                            m4 = (xc - 0.2, min(r[3], ye) - 0.2, xc + 0.2, max(r[3], ye) + 0.2) if direction == "up" else (xc - 0.2, ye - 0.2, xc + 0.2, r[1])
                            m3 = (xc - 0.2, min(ye - 0.7, ys) - 0.2, xc + 0.2, max(ye + 0.7, ys) + 0.2) if direction == "down" else (xc - 0.2, ye - 0.7, xc + 0.2, ys + 0.2)
                            if near(xc) or eng.conflicts("met4", m4, net, shapes) or eng.conflicts("met3", m3, net, shapes):
                                continue
                            self.store.checkpoint()
                            try:
                                eng.route(net, "met4", [[xc, ty], [xc, ye]], 0.4, extend=False)
                                eng.route(net, "met3", [[xc, ye - 0.5 if direction == "up" else ye + 0.5], [xc, ys]], 0.4, extend=False)
                                join_main(direction, ys)
                                self.store._undo.pop()
                                ok = {"met4_riser_x": xc, "strap_met4_y": ys, "joined": sorted({t["comp"] for t in ts}), "zone": direction}
                            except EngineError:
                                self.store.rollback_last()
                        if ok:
                            break
                    if ok:
                        break
                cands = [round(x1 + 0.5 + 0.1 * k, 3) for k in range(200)] + [round(x0 - 0.5 - 0.1 * k, 3) for k in range(200)]
                cands.sort(key=lambda v: min(abs(v - x0), abs(v - x1)))
                for direction in dirs:
                    ys = zones[direction]
                    ca, cb = (ya, ys) if direction == "up" else (yz, ys)
                    tries = 0
                    for xc in cands:
                        if near(xc) or eng.conflicts("met3", (xc - 0.2, min(ca, cb) - 0.2, xc + 0.2, max(ca, cb) + 0.2), net, shapes):
                            continue
                        tries += 1
                        if tries > 14:
                            break
                        self.store.checkpoint()
                        try:
                            info = eng.route(net, "met3", [[xc, ca], [xc, cb]], 0.4)
                            if not (info["extended_terminals"] or info.get("bridged_terminals") or info["vias"]):
                                raise EngineError("joined nothing")
                            join_main(direction, ys)
                            self.store._undo.pop()
                            ok = {"column_x": xc, "strap_met4_y": ys, "joined": sorted({t["comp"] for t in ts}), "zone": direction}
                            break
                        except EngineError:
                            self.store.rollback_last()
                    if ok:
                        break
                if ok:
                    break
            if not ok:
                break
            key = "strap_n" if ok["zone"] == "up" else "strap_nb"
            self.s[key] = self.s.get(key, 0) + 1
            done.append(ok)
        return done

    def t_match_length(self, net_a, net_b):
        for n in (net_a, net_b):
            if n not in self.D.nets:
                raise EngineError(f"unknown net '{n}'")
        def lengths():
            m = M.routing(self.eng)["nets"]
            return m[net_a]["total_length_um"], m[net_b]["total_length_um"], m
        la, lb, m = lengths()
        if not m[net_a]["routes"] and not m[net_b]["routes"] and m[net_a]["connected"] and m[net_b]["connected"]:
            return {"already_matched": True, "note": "both nets are complete on their own met2 track and have no routed wire: nothing to equalise",
                    "total_length_um": {net_a: la, net_b: lb}}
        for n in (net_a, net_b):
            if not m[n]["routes"]:
                raise EngineError(f"net {n} is not routed yet; route both nets first, then match their lengths")
        d = round(abs(la - lb), 3)
        before = {"total_length_um": {net_a: la, net_b: lb}, "diff_pct": round(d / ((la + lb) / 2) * 100, 2)}
        if d < 0.2:
            return {"already_matched": True, **before}
        short = net_a if la < lb else net_b
        limit = max(3.0, 0.15 * min(la, lb))
        if d > limit:
            raise EngineError(f"{net_a} is {la} um and {net_b} is {lb} um long: a difference of {d} um is too large to fix with a stub "
                              f"(limit {round(limit, 2)} um). The two nets are routed differently. delete_route their columns and route both again "
                              "with neighbouring x and the SAME y-range, then call match_length.")
        if C.TUNING_STUBS == "off":
            raise EngineError(f"{net_a} is {la} um and {net_b} is {lb} um long. Dead-end stubs are switched off (OLA_TUNING_STUBS=off): make the "
                              "two nets equal by routing them alike. delete_route their columns and route both again on neighbouring "
                              "columns that start and end at mirrored connections.")
        cols = [w for w in self.s["wires"] if w["net"] == short and w["layer"] == "met3" and w["kind"] == "wire" and not w.get("stub")
                and (w["rect"][3] - w["rect"][1]) >= (w["rect"][2] - w["rect"][0])]
        if not cols:
            raise EngineError(f"net {short} has no vertical met3 column to lengthen; route it with a met3 column first")
        c = max(cols, key=lambda w: w["rect"][3] - w["rect"][1])
        wd = round(c["rect"][2] - c["rect"][0], 3)
        x = round((c["rect"][0] + c["rect"][2]) / 2, 3)
        y_lo, y_hi = round(c["rect"][1] + wd / 2, 3), round(c["rect"][3] - wd / 2, 3)
        bb = self.eng.layout_bbox()
        up = ([[x, y_hi], [x, round(y_hi + d, 3)]], "upper")
        down = ([[x, y_lo], [x, round(y_lo - d, 3)]], "lower")
        inside = lambda o: bb[1] - 1e-6 <= min(p[1] for p in o[0]) - wd / 2 and max(p[1] for p in o[0]) + wd / 2 <= bb[3] + 1e-6
        errs = []
        for path, where in sorted((up, down), key=lambda o: not inside(o)):      # the end that stays inside the layout first
            ys = [q[1] for q in path]
            if C.TUNING_STUBS != "any" and not inside((path, where)):    # a stub is a dummy load: it must not make the layout larger
                errs.append(f"{where} end: the stub would stick out of the layout outline (y {bb[1]}..{bb[3]})")
                continue
            if self.eng.over_keepout((x - wd / 2, min(ys), x + wd / 2, max(ys))):          # never a stub over matched devices (RT-06)
                errs.append(f"{where} end: the stub would run over matched devices")
                continue
            try:
                info = self.eng.route(short, "met3", path, wd, extend=False)      # a plain piece of metal: no track is pulled out to it
                self._tag_stub(info["route"], "length")
                la2, lb2, _ = lengths()
                out = {"lengthened": short, "by_um": d, "at": f"{where} end of its column at x={x}", "route": info["route"], "before": before,
                       "after": {"total_length_um": {net_a: la2, net_b: lb2},
                                 "diff_pct": round(abs(la2 - lb2) / ((la2 + lb2) / 2) * 100, 2)}}
                return out
            except EngineError as e:
                errs.append(f"{where} end: {e}")
        raise EngineError(f"could not lengthen the column of {short} by {d} um at either end. " + " | ".join(errs)[:500]
                          + " Route the two nets alike instead: neighbouring columns between mirrored connections.")

    def _tag_stub(self, rid, kind):
        """Mark the wires of a route as a tuning stub (a deliberate dummy load): trim_wires and rule RT-23 leave it alone."""
        for w in self.s["wires"]:
            if w["route"] == rid:
                w["stub"] = kind
        self.store.version += 1

    def t_widen_net(self, net, width):
        return self.widen_net(self.eng._net(net), width)

    def widen_net(self, net, width):
        """Redraw every route of `net` (straps and tuning stubs excepted) on its centre lines with `width`. Route by route: a
        route that cannot be drawn with the new width (it would crowd another net) is put back as it was. At the end the net
        must be connected as before, keep its pin and add no DRC error, else everything is put back. -> {"net", "width_um",
        "widened": [route ids], "kept_as_it_was": [{route, why}], "wire_R_ohm_est": [before, after]}"""
        eng = self.eng
        W = check_width(width, f"width of {net}")
        if not 0.3 <= W <= 2.0:
            raise EngineError(f"width {W:g} um: widen_net takes 0.3 .. 2.0 um (a path for tens of mA is strap_net(net, component))")
        res = lambda: (M.routing(eng)["nets"].get(net) or {}).get("wire_R_ohm_est")
        before, r0 = self._routing_state(), res()
        con0 = eng.connectivity(net)["connected"]
        pins0 = [dict(p) for p in self.s["pins"] if p["net"] == net]
        d0 = eng.drc_magic("all")["count"]
        rids = []
        for w in self.s["wires"]:
            if w["net"] == net and w.get("route") and not w.get("strap") and not w.get("stub") and w["route"] not in rids:
                rids.append(w["route"])
        out = {"net": net, "width_um": W, "widened": [], "kept_as_it_was": []}
        for rid in rids:
            ws = [w for w in self.s["wires"] if w.get("route") == rid]
            segs = [w for w in ws if w["kind"] == "wire"]
            if not segs or any(w.get("stub") for w in ws):
                continue
            wd0 = min(min(w["rect"][2] - w["rect"][0], w["rect"][3] - w["rect"][1]) for w in segs)
            if abs(wd0 - W) < 0.011:
                continue
            ext = any(w["kind"] != "wire" for w in ws)           # a column that pulled device tracks out to it: do that again
            keep = self._routing_state()
            try:
                eng.delete_route(rid)
                for w in segs:
                    r = w["rect"]
                    wo = min(r[2] - r[0], r[3] - r[1])
                    if r[3] - r[1] >= r[2] - r[0]:
                        x = sn((r[0] + r[2]) / 2)
                        path = [[x, sn(r[1] + wo / 2)], [x, sn(r[3] - wo / 2)]]
                    else:
                        y = sn((r[1] + r[3]) / 2)
                        path = [[sn(r[0] + wo / 2), y], [sn(r[2] - wo / 2), y]]
                    if path[0] == path[1]:                      # a square patch: a short piece of the new width around its centre
                        path = [[path[0][0], sn(path[0][1] - 0.05)], [path[0][0], sn(path[0][1] + 0.05)]]
                    eng.route(net, w["layer"], path, W, extend=ext)
                out["widened"].append(rid)
            except EngineError as e:
                self._put_routing_state(keep)
                out["kept_as_it_was"].append({"route": rid, "why": str(e)[:160]})
        # a route that has no room for the width where it lies is routed again somewhere else with that width: the path
        # router now draws the net with its remembered width (maze.Grid). Kept if the net is whole again; else put back.
        old_w = eng.net_width(net)
        still = []
        for x in out["kept_as_it_was"]:
            rid = x["route"]
            if not any(w.get("route") == rid for w in self.s["wires"]) or W <= (old_w or 0.4):
                still.append(x)
                continue
            keep = self._routing_state()
            ok = False
            try:
                eng.note_width(net, W)
                eng.delete_route(rid)
                self._complete_tried = None
                cr = self.complete_routing([net], rip_up=False)
                ok = eng.connectivity(net)["connected"] == con0 and not cr.get("failed")
            except EngineError:
                ok = False
            if ok:
                out["widened"].append(rid)
                out.setdefault("routed_again_with_the_width", []).append(rid)
            else:
                self._put_routing_state(keep)
                still.append(x)
        if old_w is None:
            (self.s.get("net_widths") or {}).pop(net, None)
        else:
            eng.note_width(net, old_w)
        out["kept_as_it_was"] = still
        why = None
        if out["widened"]:
            have = {(p["net"], p["layer"]) for p in self.s["pins"]}
            for p in pins0:                                      # a pin label that went with its wire: back at the same place
                if (p["net"], p["layer"]) not in have:
                    try:
                        eng.add_pin(net, p["layer"], p["x"], p["y"])
                    except EngineError:
                        why = "its pin label could not be put back"
            if not why and con0 and not eng.connectivity(net)["connected"]:
                why = "the net would no longer be connected"
            elif not why and eng.drc_magic("all")["count"] > d0:
                why = "the wider wires add a DRC error"
        if why:
            self._put_routing_state(before)
            out.update(widened=[], put_back=why)
        else:
            eng.note_width(net, W)
        self.store.version += 1
        out["wire_R_ohm_est"] = [r0, res()]
        return out

    def t_shorten_nets(self, net=None):
        if net is not None:
            net = self.eng._net(net)
        return self.shorten_nets(net)

    def long_nets(self, min_ratio=1.3, min_excess_um=4.0, most=8):
        """Routed nets whose wire is much longer than the span of their terminals: [{net, class, length_um, span_um, detour_ratio}],
        largest excess first. Supplies, nets on current straps and nets without a route are left out."""
        D = self.D
        strapped = {w["net"] for w in self.s["wires"] if w.get("strap")}
        out = []
        for n, v in M.routing(self.eng)["nets"].items():
            if D.net_type(n) == "supply" or n in strapped or not v.get("routes") or not v.get("connected"):
                continue
            L, sp = v.get("length_um") or 0.0, v.get("shortest_span_um") or 0.0
            if sp > 0.5 and L >= min_ratio * sp and L - sp >= min_excess_um:
                out.append({"net": n, "class": D.net_type(n), "length_um": round(L, 1), "span_um": round(sp, 1), "detour_ratio": round(L / sp, 2)})
        out.sort(key=lambda x: -(x["length_um"] - x["span_um"]))
        return out[:most]

    def shorten_nets(self, net=None, most=6, skip=(), min_gain=0.10):
        """Long nets (long_nets) are taken out one by one and joined again by the last-resort router (complete_routing: shortest
        free path), first with the net's own matched component open to it (eng.route_over_own), then without. Kept per net only if
        the net is connected again, its wire at least `min_gain` shorter, its pin kept, RT-06 met (no wire over a matched
        component of other nets, equal cover over its own), no new crossing of a component of the other class, the routed outline
        not larger and Magic DRC no worse; else the routing state from before that net is put back. Used by the tool and by the
        optimisation round of the routing stage."""
        eng, D = self.eng, self.D
        tol = K.rules()["RT-06"].get("max_cover_diff_pct", 10.0)
        area = lambda: (lambda b: (b[2] - b[0]) * (b[3] - b[1]))(eng.layout_bbox())
        length = lambda n: (M.routing(eng)["nets"].get(n) or {}).get("length_um") or 0.0      # routed wire, without the device tracks
        cross = lambda n: round(sum(c_["run_um"] for w in self.s["wires"] if w["net"] == n and w["kind"] == "wire"
                                    for c_ in eng.crossing_conflicts(n, w["rect"], w["layer"])), 1)
        T11 = K.rules()["RT-11"]["max_pin_edge_distance_um"]

        def pin_at_edge(n):                                     # RT-11: the pin on met3 / met4 within T11 of the layout edge
            ps = [q for q in M.routing(eng)["pins"] if q["net"] == n]
            return bool(ps) and all(q["layer"] != "met2" and q["distance_to_edge_um"] <= T11 for q in ps)
        cand = [x for x in self.long_nets(most=40) if x["net"] not in skip and (net is None or x["net"] == net)]
        if net is not None and not cand and D.net_type(net) != "supply" and any(w["net"] == net and not w.get("strap") for w in self.s["wires"]):
            cand = [{"net": net, "class": D.net_type(net)}]            # asked for by name: tried even if its detour is small
        out = {"shortened": [], "left_as_it_was": []}
        drc0 = eng.drc_magic("all")["count"]
        for x in cand[:most]:
            n_ = x["net"]
            routes = sorted({w["route"] for w in self.s["wires"] if w["net"] == n_ and w.get("route") and not w.get("strap")}
                            | {v["route"] for v in self.s["vias"] if v["net"] == n_ and v.get("route")})
            if not routes:
                continue
            keep, a0, l0, x0 = self._routing_state(), area(), length(n_), cross(n_)
            edge0 = n_ in D.pins and pin_at_edge(n_)
            why = None
            for own in (True, False):
                why = None
                try:
                    for r in routes:
                        try:
                            eng.delete_route(r)
                        except EngineError:
                            pass
                    self._complete_tried = None
                    eng.route_over_own = own
                    try:
                        cr = self.complete_routing([n_], rip_up=False)      # this net only: no other net is taken out for it
                    finally:
                        eng.route_over_own = False
                    l1 = length(n_)
                    mine = [w for w in self.s["wires"] if w["net"] == n_ and w["layer"] in ("met3", "met4")]
                    if not eng.connectivity(n_)["connected"] or cr.get("failed"):
                        why = "the router could not join it again"
                    elif n_ in D.pins and n_ not in {p["net"] for p in self.s["pins"]}:
                        why = "its pin label was lost"
                    elif edge0 and not pin_at_edge(n_):
                        why = "its pin would no longer stand at the edge of the layout (RT-11): the column to the edge is part of the net"
                    elif l1 > (1.0 - min_gain) * l0:
                        why = f"the shortest free path is not a tenth shorter ({round(l0, 1)} -> {round(l1, 1)} um)"
                    elif any(eng.over_keepout(w["rect"], n_) for w in mine):
                        why = "the path runs over a matched component of other nets"
                    elif any(eng.over_keepout(w["rect"]) for w in mine) and eng.cover_balance(eng.net_comps(n_), tol_pct=tol):
                        why = "over its own matched component the path covers one matched device more than the other"
                    elif cross(n_) > x0 + 1.0:
                        why = "the path lies along metal of the other class (clocked / noisy against sensitive) for longer than before"
                    elif area() > a0 + 0.05:
                        why = "the path makes the outline larger"
                    elif eng.drc_magic("all")["count"] > drc0:
                        why = "the new wires add a DRC error"
                except EngineError as e:
                    why = str(e)[:160]
                if not why:
                    break
                self._put_routing_state(keep)
                self.store.version += 1
                if "own matched" not in why and "other nets" not in why:
                    break                                       # the stricter search would find the same path
            if why:
                out["left_as_it_was"].append({"net": n_, "why": why})
            else:
                out["shortened"].append({"net": n_, "class": x.get("class"), "length_um": [round(l0, 1), round(l1, 1)],
                                         "over_its_own_matched_component": bool(any(eng.over_keepout(w["rect"]) for w in mine))})
        if out["shortened"]:
            out["note"] = "trim_wires removes what the removed routes left behind; matched pairs that were routed again: match_length"
        elif not out["left_as_it_was"]:
            out["note"] = "no net is much longer than the span of its terminals"
        return out

    def t_pull_in_wires(self, net=None):
        if net is not None:
            net = self.eng._net(net)
        return self.pull_in_wires(net)

    def pull_in_wires(self, net=None, most=8, skip=(), side_share=None):
        """Routes with wires outside the outline of the components (compact.outside_wires) are removed net by net and the net
        is joined again by the last-resort router (complete_routing: shortest free path). Kept per net only if the net is
        connected again, the routed outline is smaller than before and Magic DRC counts no more errors; else the routing state
        from before that net is put back. Without `net`: the bands below and above the components, and a band beside them
        only when it costs at least `side_share` per cent of the routed area (columns beside the components are how this flow
        routes; in a tall outline they are the expensive side). Used by the tool and by the optimisation round of the routing stage."""
        from . import compact as CP
        eng = self.eng
        side_share = CP.SIDE_SHARE if side_share is None else side_share
        area = lambda: (lambda b: (b[2] - b[0]) * (b[3] - b[1]))(eng.layout_bbox())
        out = {"outline_before_um2": round(area(), 1), "pulled_in": [], "left_outside": []}
        tried = set()
        drc0 = eng.drc_magic("all")["count"]
        for _ in range(most):
            ow = CP.outside_wires(self, min_share=0.0, most=40)
            cand = [(sd, x) for sd in ow["sides"] for x in sd["nets"]
                    if not x["strap"] and x["net"] not in skip and (x["net"], sd["side"]) not in tried
                    and (x["net"] == net if net else (sd["side"] in ("bottom", "top") or sd["area_share_pct"] >= side_share))]
            if not cand:
                break
            sd, x = max(cand, key=lambda c: c[0]["beyond_um"] * (1 if c[0]["side"] in ("left", "right") else 1.0) + c[1]["beyond_um"] * 0.01)
            n_, side = x["net"], sd["side"]
            tried.add((n_, side))
            routes = sorted({y["route"] for y in sd["nets"] if y["net"] == n_ and not y["strap"] and y["route"]})
            keep, a0 = self._routing_state(), area()
            why = None
            try:
                for r in routes:
                    eng.delete_route(r)
                self._complete_tried = None
                cr = self.complete_routing([n_])
                con = eng.connectivity(n_)
                a1 = area()
                if not con["connected"] or cr.get("failed"):
                    why = "the router could not join it again inside"
                elif n_ in self.D.pins and n_ not in {p["net"] for p in self.s["pins"]}:
                    why = "its pin label was lost"
                elif a1 > a0 - 0.05:
                    why = "the shortest path joins it without making the outline smaller"
                elif eng.drc_magic("all")["count"] > drc0:
                    why = "the new wires add a DRC error"
            except EngineError as e:
                why = str(e)[:160]
            if why:
                self._put_routing_state(keep)
                self.store.version += 1
                out["left_outside"].append({"net": n_, "side": side, "routes": routes, "why": why})
            else:
                out["pulled_in"].append({"net": n_, "side": side, "routes_removed": routes, "joined_by": (cr.get("closed") or [{}])[0].get("paths"),
                                         "outline_um2": [round(a0, 1), round(a1, 1)]})
        out["outline_after_um2"] = round(area(), 1)
        if out["pulled_in"]:
            out["note"] = "trim_wires removes what the removed routes left behind; matched pairs that were routed again: match_length"
        elif not out["left_outside"]:
            out["note"] = "no wire lies outside the outline of the components" + ("" if net else f" below or above them, and no band beside them costs {side_share:g} % of the area")
        return out

    def t_complete_routing(self, net=None):
        if net is not None:
            net = self.eng._net(net)
        return self.complete_routing([net] if net else None)

    def routing_gaps(self, nets=None):
        """What complete_routing would work on: {"open": [...], "unlabelled": [...], "short_columns": [...]}."""
        eng, D = self.eng, self.D
        con = eng.connectivity()
        want = lambda n: (not nets or n in nets) and bool(eng.terminals(n))
        have = {p["net"] for p in self.s["pins"]}
        out = {"open": [n for n in sorted(con) if want(n) and not con[n]["connected"] and (len(con[n]["islands"]) > 1 or con[n]["dangling_routes"]
                                                                                           or con[n]["pin_on_floating_wire"])],
               "unlabelled": [n for n in D.pins if want(n) and n not in have], "short_columns": []}
        if D.d.get("level") == "pll_block":
            acc = eng.pin_access()
            out["short_columns"] = [n for n in D.pins if want(n) and not (acc.get(n) and acc[n]["ok"])]
        return out

    def complete_routing(self, nets=None, verify=True, seconds=240.0, rip_up=True):
        """Finish without a model what the bus router and the hand routing left undone (ola/maze.py): open nets are joined by a
        shortest path on met2 / met3 / met4, pins without a label get one, and in a block every pin gets its full-height met3
        column. Wires are only added. verify=True: Magic DRC before and after; the nets whose new wires stand at a new error are
        taken back (all of it, if the count is still higher). -> what was done and what is still missing."""
        from . import maze
        eng, D = self.eng, self.D
        t0 = time.time()
        st_ = self.strap_current_nets(nets)                      # a load-current net still on thin wires: straps, then the rest again
        gaps = self.routing_gaps(nets)
        out = {"ok": True, "closed": [], "pins_labelled": [], "pin_columns": [], "failed": []}
        if st_:
            out["current_straps"] = st_
        if not any(gaps.values()):
            out["nothing_to_do"] = not st_
            return out
        before = self._routing_state()
        ids0 = {w["route"] for w in self.s["wires"]} | {v["route"] for v in self.s["vias"]}
        d0 = eng.drc_magic("all") if verify else None
        left = lambda: max(5.0, seconds - (time.time() - t0))
        for net in gaps["open"]:
            if time.time() - t0 > seconds:
                out["failed"].append({"net": net, "why": "time limit of this call"})
                continue
            if any(w.get("strap") and w["net"] == net for w in self.s["wires"]):     # the other components of a current net: a column
                try:                                                                  # of their own and a sense wire to the trunk at the pin
                    self.t_auto_route([net], retry=False)
                except EngineError:
                    pass
                sw = [x for x in self._sense_rest(net, seconds=max(60.0, min(90.0, left()))) if "length_um" in x]
                if sw:
                    out.setdefault("sense_wires", []).append({"net": net, "wires": sw})
            r = maze.close_net(eng, net, seconds=min(60.0, left()))
            if r["connected"] or r["joined"]:
                out["closed"].append({"net": net, "connected": r["connected"], "paths": [{k: j[k] for k in ("length_um", "vias", "layers")} for j in r["joined"]]})
            if not r["connected"] and len(eng.connectivity(net)["islands"]) > 1:
                out["failed"].append({"net": net, "why": r.get("why", "not joined")})
        full = D.d.get("level") == "pll_block"
        for net in D.pins:
            if (nets and net not in nets) or not eng.terminals(net):
                continue
            try:
                r = self._pin_column(net, maze, left()) if full else self._pin_label(net)
            except EngineError as e:
                r = {"failed": str(e)[:200]}
            if r and r.get("failed"):
                out["failed"].append({"net": net, "why": r["failed"]})
            elif r:
                out["pin_columns" if r.get("column") else "pins_labelled"].append({"net": net, **r})
        self.store.version += 1
        new_of = lambda: {x["net"] for x in self.s["wires"] + self.s["vias"] if x["route"] not in ids0}
        if verify and (new_of() or len(self.s["pins"]) != len(before["pins"])):
            d1 = eng.drc_magic("all")
            if d1["count"] > d0["count"]:
                # the nets whose new metal stands at an error box go back to what they were
                boxes = [b for v in d1["violations"] for b in v["locations_um"]]
                near = lambda r_: any(r_[0] - 0.6 <= b[2] and r_[2] + 0.6 >= b[0] and r_[1] - 0.6 <= b[3] and r_[3] + 0.6 >= b[1] for b in boxes)
                bad = {w["net"] for w in self.s["wires"] if w["route"] not in ids0 and near(w["rect"])}
                self._undo_nets(bad, before, ids0)
                d2 = eng.drc_magic("all") if bad else d1
                if d2["count"] > d0["count"]:
                    bad = new_of() | {p["net"] for p in self.s["pins"]} - {p["net"] for p in before["pins"]}
                    self._put_routing_state(before)
                out["taken_back_for_drc"] = sorted(bad)
                for k in ("closed", "pins_labelled", "pin_columns"):
                    out[k] = [x for x in out[k] if x["net"] not in bad]
                out["failed"] += [{"net": n, "why": "the added wires gave a DRC error; taken back"} for n in sorted(bad)]
        gaps = self.routing_gaps(nets)
        for net in gaps["open"] if rip_up else []:            # no path at all: take out what stands on its terminals, route it first
            if time.time() - t0 > seconds * 1.5:
                break
            r = self._rip_up(net, maze, verify)
            if r.get("ok"):
                out["closed"].append({"net": net, "connected": True, "paths": [], "ripped_up_and_rerouted": r["ripped"]})
                out["failed"] = [f for f in out["failed"] if f["net"] != net]
            else:
                out.setdefault("rip_up_failed", []).append({"net": net, "why": r.get("why")})
        gaps = self.routing_gaps(nets)
        out["still_open_nets"], out["pins_missing"] = gaps["open"], gaps["unlabelled"]
        if full:
            out["pins_without_full_column"] = gaps["short_columns"]
        out["seconds"] = round(time.time() - t0, 1)
        return out

    def _rip_up(self, net, maze, verify=True, max_nets=5):
        """`net` is in pieces and no path joins them: its small pieces lie under the wires of other nets. Those nets (at most
        five, never a supply) are taken out, `net` is routed first, and the others are routed again by the bus router and the
        path router. Kept only when `net` and every net taken out is complete again, no other net opened, and Magic DRC is not
        worse; else the layout is put back as it was. -> {"ok", "ripped": [...]} or {"ok": False, "why"}"""
        from .engine import overlap
        eng, D = self.eng, self.D
        pieces = [p for p in maze.islands(eng, net) if p["terms"]]
        if len(pieces) < 2:
            return {"ok": False, "why": "not in pieces"}
        count = {}
        for p in pieces[1:] if len(pieces[0]["shapes"]) > len(pieces[-1]["shapes"]) else pieces:
            for sh in p["shapes"]:
                if sh["kind"] != "term":
                    continue
                r = (sh["rect"][0] - 0.6, sh["rect"][1] - 0.6, sh["rect"][2] + 0.6, sh["rect"][3] + 0.6)
                for w in self.s["wires"]:
                    if w["net"] != net and overlap(tuple(w["rect"]), r) and D.net_type(w["net"]) != "supply":
                        count[w["net"]] = count.get(w["net"], 0) + 1
        ripped = sorted(count, key=lambda n: -count[n])[:max_nets]
        if not ripped:
            return {"ok": False, "why": "no wire of another net stands on its terminals"}
        keep = self._routing_state()
        con0 = eng.connectivity()
        gaps0 = self.routing_gaps()
        d0 = eng.drc_magic("all")["count"] if verify else 0
        try:
            for n in ripped:
                eng.clear_routes(n)
            eng.clear_routes(net)
            self.t_auto_route([net])
            if any(w.get("strap") and w["net"] == net for w in self.s["wires"]):     # a current net: sense wires to the trunk at the pin
                self._sense_rest(net)
            if not eng.connectivity(net)["connected"]:
                maze.close_net(eng, net, seconds=40.0)
            if not eng.connectivity(net)["connected"]:
                raise EngineError("still open with the other wires out of the way")
            self.t_auto_route(ripped)
            full = D.d.get("level") == "pll_block"
            for n in ripped + [net]:
                if not eng.connectivity(n)["connected"] and len(eng.connectivity(n)["islands"]) > 1:
                    maze.close_net(eng, n, seconds=40.0)
                if n in D.pins:
                    self._pin_column(n, maze, 30.0) if full else self._pin_label(n)
            con1, gaps1 = eng.connectivity(), self.routing_gaps()
            worse = [n for n in con1 if con0[n]["connected"] and not con1[n]["connected"]]
            if worse or not con1[net]["connected"]:
                raise EngineError(f"nets left open after the re-route: {worse or [net]}")
            if any(len(gaps1[k]) > len(gaps0[k]) for k in ("unlabelled", "short_columns")):
                raise EngineError("a pin lost its label or its column")
            if verify and eng.drc_magic("all")["count"] > d0:
                raise EngineError("the re-route added a DRC error")
            return {"ok": True, "ripped": ripped}
        except EngineError as e:
            self._put_routing_state(keep)
            return {"ok": False, "why": str(e)[:200], "tried_without": ripped}

    def reroute_at_errors(self, drc=None, max_nets=4):
        """Wires that stand at a DRC error: their nets are routed again by the bus router (and what it leaves open by the path
        router), one net at a time. A net stays re-routed only when the error count went down and no net is open that was
        closed before; else its old wires come back. -> {"before", "after", "rerouted": [...], "tried": [...]}"""
        eng = self.eng
        drc = drc or eng.drc_magic("all")
        out = {"before": drc["count"], "after": drc["count"], "rerouted": [], "tried": []}
        if not drc["count"]:
            return out
        boxes = [b for v in drc["violations"] for b in v["locations_um"]]
        at = lambda r_: any(r_[0] - 0.06 <= b[2] and r_[2] + 0.06 >= b[0] and r_[1] - 0.06 <= b[3] and r_[3] + 0.06 >= b[1] for b in boxes)
        hit = {}
        for x in self.s["wires"] + [{"net": v["net"], "rect": v["hi_pad"]} for v in self.s["vias"]]:
            if at(x["rect"]):
                hit[x["net"]] = hit.get(x["net"], 0) + 1
        open0 = {n for n, c in eng.connectivity().items() if not c["connected"]}
        for net in sorted(hit, key=lambda n: (self.D.net_type(n) == "supply", -hit[n]))[:max_nets]:
            keep, cur = self._routing_state(), out["after"]
            out["tried"].append(net)
            try:
                eng.clear_routes(net)
                self.t_auto_route([net])
                if not eng.connectivity(net)["connected"] or net in self.routing_gaps([net])["short_columns"]:
                    self.complete_routing([net], verify=False)
                d1 = eng.drc_magic("all")
                now_open = {n for n, c in eng.connectivity().items() if not c["connected"]}
                if d1["count"] < cur and now_open <= open0:
                    out["after"] = d1["count"]
                    out["rerouted"].append(net)
                    if not d1["count"]:
                        break
                    continue
            except EngineError:
                pass
            self._put_routing_state(keep)
        return out

    def _undo_nets(self, nets, before, ids0):
        """Remove what was added to these nets since `before` (routes not in ids0) and put their pin labels back."""
        self.s["wires"] = [w for w in self.s["wires"] if not (w["net"] in nets and w["route"] not in ids0)]
        self.s["vias"] = [v for v in self.s["vias"] if not (v["net"] in nets and v["route"] not in ids0)]
        old = {p["net"]: p for p in before["pins"]}
        self.s["pins"] = [p for p in self.s["pins"] if p["net"] not in nets] + [json.loads(json.dumps(old[n])) for n in sorted(nets) if n in old]
        self.store.version += 1

    def _pin_label(self, net):
        """A pin without a label: put it on the net's own metal (its tallest met3 column, else any wire); a net without any wire
        gets a short met3 stub on a terminal first."""
        eng = self.eng
        if any(p["net"] == net for p in self.s["pins"]):
            return None
        ws = [w for w in self.s["wires"] if w["net"] == net and w["kind"] == "wire"]
        if not ws:
            for t in sorted(eng.terminals(net), key=lambda t_: -(t_["rect"][2] - t_["rect"][0])):
                r = t["rect"]
                yc = sn((r[1] + r[3]) / 2)
                for x in [sn((r[0] + r[2]) / 2)] + [sn(r[0] + 0.25 + 0.4 * k) for k in range(int((r[2] - r[0] - 0.5) / 0.4) + 1)]:
                    if t["layer"] != "met2":
                        continue
                    keep = self._routing_state()
                    try:
                        info = eng.route(net, "met3", [[x, sn(yc - 0.2)], [x, sn(yc + 0.4)]], 0.4, extend=False)
                        if info["vias"]:
                            ws = [w for w in self.s["wires"] if w["route"] == info["route"]]
                            break
                    except EngineError:
                        pass
                    self._put_routing_state(keep)
                if ws:
                    break
            if not ws:
                return {"failed": "no wire of this net to carry the label, and no room for a met3 stub on its terminal"}
        rank = {"met3": 0, "met4": 1, "met2": 2}
        w = min(ws, key=lambda w_: (rank.get(w_["layer"], 3), -(w_["rect"][3] - w_["rect"][1])))
        r = w["rect"]
        at = eng.add_pin(net, w["layer"], (r[0] + r[2]) / 2, r[3] - 0.2)
        return {"label_on": w["layer"], "at": at["at"]}

    def _pin_column(self, net, maze, seconds=60.0):
        """Block of a larger design: the pin's met3 column from the bottom to the top edge of the component area (RT-17). First
        an existing column of the net is lengthened; else a new column is put in the nearest free track and joined to the net."""
        eng = self.eng
        t_end = time.time() + seconds
        bb = eng.comp_bbox()
        y0, y1 = bb[1], bb[3]
        acc = eng.pin_access().get(net)
        if acc and acc["ok"]:
            if any(p["net"] == net for p in self.s["pins"]):
                return None
            at = eng.add_pin(net, "met3", acc["x"], acc["y1"] - 0.2)
            return {"label_on": "met3", "at": at["at"]}
        shapes = eng.tagged()
        cols = sorted([w for w in self.s["wires"] if w["net"] == net and w["layer"] == "met3" and w["kind"] == "wire"
                       and (w["rect"][3] - w["rect"][1]) > (w["rect"][2] - w["rect"][0])], key=lambda w_: -(w_["rect"][3] - w_["rect"][1]))
        for w in cols[:4]:                                    # 1. lengthen a column the net already has
            r = w["rect"]
            x, W = sn((r[0] + r[2]) / 2), round(r[2] - r[0], 2)
            keep = self._routing_state()
            try:
                eng.route(net, "met3", [[x, y0], [x, y1]], W, extend=False)
                a2 = eng.pin_access().get(net)
                if a2 and a2["reaches_bottom"] and a2["reaches_top"] and len(eng.connectivity(net)["islands"]) <= 1:
                    at = eng.add_pin(net, "met3", x, y1 - 0.2)
                    return {"column": "lengthened", "x": x, "at": at["at"]}
            except EngineError:
                pass
            self._put_routing_state(keep)
        # 2. a new column: free tracks nearest to the net's own metal first
        W = eng.net_width(net) or 0.4
        mine = [s_["rect"] for s_ in shapes if s_["net"] == net and s_["kind"] in ("term", "wire")]
        mx0, mx1 = min(r[0] for r in mine), max(r[2] for r in mine)
        caps = [(g["bbox"][0] - 0.4, g["bbox"][1] - 0.4, g["bbox"][2] + 0.4, g["bbox"][3] + 0.4) for g in eng.placed_all().values() if g["kind"] == "cap"]
        in_cap = lambda r_: any(r_[0] < c_[2] and r_[2] > c_[0] and r_[1] < c_[3] and r_[3] > c_[1] for c_ in caps)
        lb = eng.layout_bbox()
        xs = [sn(lb[0] - 4.0 + 0.1 * k) for k in range(int((lb[2] - lb[0] + 8.0) / 0.1) + 1)]
        xs.sort(key=lambda x: (max(mx0 - x, x - mx1, 0.0), abs(x - (mx0 + mx1) / 2)))
        tried, why = 0, "no free met3 track for a full-height column"
        for x in xs:
            if time.time() > t_end or tried >= 8:
                break
            rect = (x - W / 2, y0 - W / 2, x + W / 2, y1 + W / 2)
            if eng.conflicts("met3", rect, net, shapes) or eng.over_keepout(rect) or in_cap(rect):
                continue
            tried += 1
            keep = self._routing_state()
            try:
                info = eng.route(net, "met3", [[x, y0], [x, y1]], W, extend=False)
                pieces = maze.islands(eng, net)
                col = next(p for p in pieces if any(s_.get("route") == info["route"] for s_ in p["shapes"]))
                rest = [s_ for p in pieces if p is not col and p["terms"] for s_ in p["shapes"]]
                ok = bool(col["terms"]) and not rest
                if not ok and rest:
                    src, dst = (col, rest) if not col["terms"] else ({"shapes": rest}, col["shapes"])
                    j = maze.join(eng, net, src, dst, seconds=max(5.0, min(30.0, t_end - time.time())))
                    ok, why = j["ok"], j.get("why", why)
                if ok and len([p for p in maze.islands(eng, net) if p["terms"]]) <= 1:
                    at = eng.add_pin(net, "met3", x, y1 - 0.2)
                    return {"column": "new", "x": x, "at": at["at"]}
            except EngineError as e:
                why = str(e)[:160]
            self._put_routing_state(keep)
        return {"failed": why}

    def t_trim_wires(self, net=None):
        if net is not None and net not in self.D.nets:
            raise EngineError(f"unknown net '{net}'")
        return self.trim_wires([net] if net else None)

    def trim_wires(self, nets=None, verify=True):
        """Engine.trim_wires, and the matched pairs kept in balance. The two nets of a matched pair often owe their equal length
        to dead ends of different size (two pin columns of the same height that are used at different places). Cutting both back
        to their last connection would trade the dead metal for a mismatch, so the net that lost more keeps as much of its cut-off
        end as the pair needs to be as equal as before: a tuning stub (inside the layout outline only; none at all with
        OLA_TUNING_STUBS=off; also outside it with =any). A pair that lost a match_capacitance stub is matched again by extracted capacitance. With
        `verify`, a trim that adds DRC errors is taken back. Used by the tool and by the flows at the end of routing."""
        T_ = K.rules()["RT-05"]["max_length_diff_pct"]
        length = lambda: {n: v["total_length_um"] for n, v in M.routing(self.eng)["nets"].items()}
        pct = lambda x, y: abs(x - y) / max(1e-9, (x + y) / 2) * 100
        L0 = length()
        keep = json.dumps([self.s["wires"], self.s["vias"], self.s["pins"]])
        res = self.eng.trim_wires(nets, stubs=C.TUNING_STUBS != "off")
        cuts = res.pop("cuts", [])
        if not res["trimmed_um"] and not res.get("tuning_stubs_removed"):
            return res
        if C.TUNING_STUBS == "off":
            return self._trim_verified(res, keep) if verify else res
        lost = {st["net"]: st["kind"] for st in res.get("tuning_stubs_removed", [])}
        bb = self.eng.layout_bbox() if C.TUNING_STUBS == "inside" else (-1e9, -1e9, 1e9, 1e9)
        kept = []
        L1 = length()
        L2 = dict(L1)                                                    # with the kept ends added
        for a, b in self.D.matched_net_pairs():
            L1[a], L1[b] = L2.get(a), L2.get(b)
            if not (L0.get(a) and L0.get(b)) or pct(L1[a], L1[b]) < T_ or pct(L1[a], L1[b]) <= pct(L0[a], L0[b]) + 0.01:
                continue
            if pct(L0[a], L0[b]) >= 2 * T_:                              # far apart before as well: equal length was never what
                continue                                                 # matched these two, so no dead end is kept for it
            short = a if L1[a] < L1[b] else b
            # as equal as before the trim (not more: the difference that was there is the routing's, not the trim's)
            g = abs(L1[a] - L1[b]) - min(abs(L0[a] - L0[b]), T_ / 100 * (L1[a] + L1[b]) / 2 * 0.5)
            g0 = g
            for c in sorted((c for c in cuts if c["net"] == short and c["now"] is not None), key=lambda c: -c["dangling_um"]):
                w = next((w for w in self.s["wires"] if w["id"] == c["id"]), None)
                if w is None or g < 0.1:
                    continue
                was, now = c["was"], list(w["rect"])
                ax = 1 if (was[3] - was[1]) >= (was[2] - was[0]) else 0
                for side in (1, 0):                                      # the upper / right end first, then the lower / left one
                    room = (min(was[ax + 2], bb[ax + 2]) - now[ax + 2]) if side else (now[ax] - max(was[ax], bb[ax]))
                    d = sn(min(g, room))
                    if d < 0.1:
                        continue
                    wd = min(now[2] - now[0], now[3] - now[1])              # the piece overlaps the wire by its width, like a wire
                    r = list(now)                                           # drawn on from the wire's last point: its length counts as d
                    r[ax], r[ax + 2] = (now[ax + 2] - wd, now[ax + 2] + d) if side else (now[ax] - d, now[ax] + wd)
                    n = sum(1 for x in self.s["wires"] if x["id"].startswith(c["id"] + ".s"))
                    self.s["wires"].append({"id": f"{c['id']}.s{n}", "route": w["route"], "net": short, "layer": w["layer"],
                                            "rect": [round(v, 3) for v in r], "kind": "wire", "stub": "length"})
                    g -= d
            if g0 - g > 0.05:
                self.store.version += 1
                L2[short] = round(L2[short] + (g0 - g), 3)
                kept.append({"nets": [a, b], "kept_on": short, "um": round(g0 - g, 2), "length_diff_pct": {"before": round(pct(L0[a], L0[b]), 2),
                             "cut_to_the_last_connection": round(pct(L1[a], L1[b]), 2), "now": round(pct(L2[a], L2[b]), 2)}})
        for a, b in self.D.matched_net_pairs():
            if "cap" in (lost.get(a), lost.get(b)):
                try:
                    r = self.t_match_capacitance(a, b)
                    kept.append({"nets": [a, b], "match_capacitance": r.get("after") or {k: r[k] for k in ("already_matched", "diff_pct") if k in r}})
                except Exception as e:
                    kept.append({"nets": [a, b], "capacitance_not_matched_again": str(e)[:220]})
        if kept:
            res["matched_pairs_kept_equal"] = kept
            res["trimmed_um"] = round(res["trimmed_um"] - sum(k.get("um", 0.0) for k in kept), 2)
        return self._trim_verified(res, keep) if verify else res

    def _trim_verified(self, res, keep):
        """A trim that adds DRC errors is taken back (`keep`: wires, vias and pins before it)."""
        try:
            n1 = self.eng.drc_magic("all")["count"]
            if n1:
                now = json.dumps([self.s["wires"], self.s["vias"], self.s["pins"]])
                self.s["wires"], self.s["vias"], self.s["pins"] = json.loads(keep)
                self.store.version += 1
                n0 = self.eng.drc_magic("all")["count"]
                if n0 < n1:
                    return {"trimmed_um": 0.0, "wires_shortened": 0, "wires_removed": 0, "vias_removed": 0,
                            "taken_back": f"trimming {res['trimmed_um']} um would have raised the DRC count from {n0} to {n1}"}
                self.s["wires"], self.s["vias"], self.s["pins"] = json.loads(now)
                self.store.version += 1
        except EngineError:
            pass
        return res

    def _lengthen(self, net, d, tag="cap"):
        """Lengthen the longest vertical met3 wire of `net` by d um at one of its ends (the one that stays inside the layout first)."""
        if C.TUNING_STUBS == "off":
            raise EngineError("dead-end stubs are switched off (OLA_TUNING_STUBS=off): equalise the pair by routing both nets alike")
        cols = [w for w in self.s["wires"] if w["net"] == net and w["layer"] == "met3" and w["kind"] == "wire" and not w.get("stub")
                and (w["rect"][3] - w["rect"][1]) >= (w["rect"][2] - w["rect"][0])]
        if not cols:
            raise EngineError(f"net {net} has no vertical met3 wire to lengthen")
        bb = self.eng.layout_bbox()
        errs = []
        for c in sorted(cols, key=lambda w: -(w["rect"][3] - w["rect"][1]))[:3]:
            wd = round(c["rect"][2] - c["rect"][0], 3)
            x = round((c["rect"][0] + c["rect"][2]) / 2, 3)
            y_lo, y_hi = round(c["rect"][1] + wd / 2, 3), round(c["rect"][3] - wd / 2, 3)
            ends = [([[x, y_hi], [x, round(y_hi + d, 3)]], "upper"), ([[x, y_lo], [x, round(y_lo - d, 3)]], "lower")]
            inside = lambda o: bb[1] - 1e-6 <= min(q[1] for q in o[0]) - wd / 2 and max(q[1] for q in o[0]) + wd / 2 <= bb[3] + 1e-6
            for path, where in sorted(ends, key=lambda o: not inside(o)):
                ys = [q[1] for q in path]
                if C.TUNING_STUBS != "any" and not inside((path, where)):
                    errs.append(f"x={x} {where}: the stub would stick out of the layout outline")
                    continue
                if self.eng.over_keepout((x - wd / 2, min(ys), x + wd / 2, max(ys))):      # never a stub over matched devices (RT-06)
                    errs.append(f"x={x} {where}: the stub would run over matched devices")
                    continue
                try:
                    info = self.eng.route(net, "met3", path, wd, extend=False)
                    self._tag_stub(info["route"], tag)
                    return {"net": net, "by_um": d, "at": f"{where} end of the wire at x={x}", "route": info["route"]}
                except EngineError as e:
                    errs.append(f"x={x} {where}: {str(e)[:120]}")
        raise EngineError(f"could not lengthen a met3 wire of {net} by {d} um. " + " | ".join(errs)[:500])

    def t_match_capacitance(self, net_a, net_b):
        for n in (net_a, net_b):
            if n not in self.D.nets:
                raise EngineError(f"unknown net '{n}'")
        def caps():
            ex = self.extraction(False)
            return ex["net_C_fF"].get(net_a, 0.0), ex["net_C_fF"].get(net_b, 0.0)
        ca, cb = caps()
        pct = lambda a, b: round(abs(a - b) / max(a, b, 1e-9) * 100, 2)
        before = {"C_fF": {net_a: ca, net_b: cb}, "diff_pct": pct(ca, cb)}
        if before["diff_pct"] <= 2.0:
            return {"already_matched": True, **before}
        light, dC = (net_a, cb - ca) if ca < cb else (net_b, ca - cb)
        if dC > 0.35 * max(ca, cb):
            raise EngineError(f"{net_a} has {ca} fF and {net_b} {cb} fF: too far apart to trim with a stub. The two nets are routed differently "
                              "(get_net_info of both): route the pair again with the same pattern, then match_length, then this tool.")
        steps = []
        L1 = round(min(max(dC / 0.15 / 2, 0.6), 25.0), 2)             # first half, assuming about 0.15 fF per um of met3
        steps.append(self._lengthen(light, L1))
        self.store.version += 1
        c1 = caps()
        gain = (c1[0] - ca) if light == net_a else (c1[1] - cb)
        rest = abs(c1[0] - c1[1])
        still_light = (c1[0] < c1[1]) == (light == net_a)
        if gain > 0.01 and still_light and pct(*c1) > 2.0:
            L2 = round(min(rest / (gain / L1), 40.0), 2)
            if L2 >= 0.4:
                try:
                    steps.append(self._lengthen(light, L2))
                    self.store.version += 1
                except EngineError as e:
                    steps.append({"second_step_refused": str(e)[:200]})
        c2 = caps()
        return {"lengthened": light, "steps": steps, "measured_fF_per_um": round(gain / L1, 3) if L1 else None, "before": before,
                "after": {"C_fF": {net_a: c2[0], net_b: c2[1]}, "diff_pct": pct(*c2)}}

    def _columns(self, net):
        """[(x, y_low, y_high)] of the vertical met3 wires of a net (stubs left out), tallest first."""
        out = []
        for w_ in self.s["wires"]:
            r_ = w_["rect"]
            if w_["net"] == net and w_["layer"] == "met3" and not w_.get("stub") and r_[3] - r_[1] > max(r_[2] - r_[0], 1.0):
                out.append((round((r_[0] + r_[2]) / 2, 3), round(r_[1], 3), round(r_[3], 3)))
        return sorted(out, key=lambda c_: -(c_[2] - c_[1]))

    def _coupling_stub(self, net, agg, leg, layer=None):
        """A met2 finger of `net` that leaves its met3 column, runs to the nearest column of `agg` and lies UNDER that column for
        `leg` um: a deliberate coupling capacitor (about 0.1 fF per um), drawn where metal 2 is free. -> the route."""
        eng = self.eng
        mine, theirs = self._columns(net), self._columns(agg)
        if not mine or not theirs:
            raise EngineError(f"{net} and {agg} both need a met3 column (auto_route) before their coupling can be trimmed")
        W2, errs = 0.3, []
        shapes = eng.tagged()
        # under the column on metal 2 where that is free; in a tight stack metal 2 is full of the components' own tracks, and
        # the finger then lies OVER the column on metal 4, which a cell uses for a few jumpers only (2026-12-02: a latch of six
        # stacked components had no place on metal 2 for any pair)
        for layer in (layer,) if layer else ("met2", "met4"):
            for xl, ly0, ly1 in mine[:2]:
                for xg, gy0, gy1 in sorted(theirs, key=lambda c_: abs(c_[0] - xl))[:2]:
                    lo, hi = max(ly0, gy0) + 0.4, min(ly1, gy1) - 0.4 - leg
                    if hi < lo or abs(xg - xl) < 0.6:
                        errs.append(f"columns at x={xl} and x={xg}: no common height for a leg of {leg} um")
                        continue
                    ys = [round(lo + 0.2 * k_, 3) for k_ in range(int((hi - lo) / 0.2) + 1)]
                    mid = (lo + hi) / 2
                    tries_ = 0
                    for y in sorted(ys, key=lambda v: abs(v - mid)):
                        for up in (1, -1):
                            ya, yb = (y, y + leg) if up > 0 else (y + leg, y)       # the corner at ya, the leg to yb
                            rh = (min(xl, xg) - W2 / 2, ya - W2 / 2, max(xl, xg) + W2 / 2, ya + W2 / 2)
                            rv = (xg - W2 / 2, min(ya, yb) - W2 / 2, xg + W2 / 2, max(ya, yb) + W2 / 2)
                            if eng.conflicts(layer, rh, net, shapes) or eng.conflicts(layer, rv, net, shapes) \
                                    or (layer == "met2" and (eng.over_keepout(rh) or eng.over_keepout(rv))):
                                continue
                            tries_ += 1
                            if tries_ > 24:                         # a refused place costs milliseconds; a via of the net itself often blocks the first ones
                                break
                            self.store.checkpoint()
                            try:
                                info = eng.route(net, layer, [[xl, ya], [xg, ya], [xg, yb]], W2, extend=False)
                                if info.get("warnings"):
                                    raise EngineError(str(info["warnings"][0])[:160])
                                if not info.get("vias"):
                                    eng.add_via(xl, ya, *(("met2", "met3") if layer == "met2" else ("met3", "met4")))
                                self.store._undo.pop()
                                self._tag_stub(info["route"], "coupling")
                                return {"net": net, "under": agg, "route": info["route"], "from_x": xl, "under_x": xg, "y": [min(ya, yb), max(ya, yb)],
                                        "leg_um": leg, "layer": layer}
                            except EngineError as e:
                                self.store.rollback_last()
                                errs.append(str(e)[:120])
                        if tries_ > 6 or len(errs) > 24:
                            break
        raise EngineError(f"no free place for a coupling finger of {net} under or over a column of {agg}: " + " | ".join(dict.fromkeys(errs[:8]))[:400])

    def t_match_coupling(self, net_a, net_b, aggressor=None, tolerance_fF=None):
        """Make the two nets of a matched pair couple equally to an aggressor (a clocked or noisy net), by measurement: both nets get
        the same met2 finger from their column to the nearest column of the aggressor, and the finger of the net that couples LESS
        lies under that column for longer. The leg is sized from the extraction in two steps (rule RT-21).
        When the aggressor is itself one net of a matched pair, net_a is compared against it and net_b against its partner (the
        mirror image): the fingers go to the two partner columns."""
        eng, D = self.eng, self.D
        if C.TUNING_STUBS == "off":
            raise EngineError("tuning stubs are switched off (OLA_TUNING_STUBS=off): equalise the pair by routing both nets alike")
        for n in (net_a, net_b) + ((aggressor,) if aggressor else ()):
            if n not in D.nets:
                raise EngineError(f"unknown net '{n}'")
        tol = float(tolerance_fF) if tolerance_fF else float(K.rules()["RT-21"].get("trim_to_fF", 0.01))
        aggs = [aggressor] if aggressor else [n for n in K._noisy(D) if n not in (net_a, net_b)]
        if not aggs:
            raise EngineError("this design has no clocked or noisy net; name the aggressor")

        mir = {x: y for x, y in D.mirror_net_pairs()} | {y: x for x, y in D.mirror_net_pairs()}

        def cc(x):                                              # net_a against x, net_b against the mirror image of x
            self.store.version += 1
            ex = self.extraction(False)
            from .engine import net_caps
            _, pair = net_caps(ex["files"]["pex"])
            return round(pair.get(tuple(sorted((net_a, x))), 0.0), 4), round(pair.get(tuple(sorted((net_b, mir.get(x, x)))), 0.0), 4)
        out = {"tolerance_fF": tol, "aggressors": []}
        for g in aggs:
            ca, cb = cc(g)
            row = {"aggressor": g, "before_fF": {net_a: ca, net_b: cb}}
            out["aggressors"].append(row)
            if abs(ca - cb) <= tol:
                row["already_equal"] = True
                continue
            light, heavy = (net_a, net_b) if ca < cb else (net_b, net_a)
            of = {net_a: g, net_b: mir.get(g, g)}                            # each net's own aggressor: g, or its partner on the other half
            L0 = 0.4
            keep = self._routing_state()
            try:
                made = [self._coupling_stub(heavy, of[heavy], L0)]           # the same finger on both nets: only the legs will differ
                probe, last = None, None
                for p_ in (1.0, 0.5, 0.25):                                    # the first leg that finds room: a short aggressor column
                    try:                                                       # (a node inside a stack) has no place for 1 um more
                        made.append(self._coupling_stub(light, of[light], L0 + p_))
                        probe = p_
                        break
                    except EngineError as e_:
                        last = e_
                if probe is None:
                    raise last
                c1 = cc(g)
                d0 = (ca - cb) if light == net_b else (cb - ca)                # what the light net lacked before
                d1 = (c1[0] - c1[1]) if light == net_b else (c1[1] - c1[0])    # what it lacks with `probe` um more leg than its partner
                per_um = (d0 - d1) / probe
                if per_um < 0.01:
                    raise EngineError(f"1 um of leg changed the difference by only {round(per_um, 4)} fF: no trim possible here")
                extra = max(0.0, min(d0 / per_um, 14.0))
                if abs(extra - probe) > 0.1:
                    eng.delete_route(made[1]["route"])
                    made[1] = self._coupling_stub(light, of[light], round(L0 + extra, 2))
                    c1 = cc(g)
                    d2 = (c1[0] - c1[1]) if light == net_b else (c1[1] - c1[0])
                    if abs(d2) > tol and abs(d2) < abs(d0):                    # one correction from the measured slope
                        slope = (d0 - d2) / max(extra, 1e-6)
                        extra2 = max(0.0, min(extra + d2 / max(slope, 1e-6), 14.0))
                        if abs(extra2 - extra) > 0.05:
                            eng.delete_route(made[1]["route"])
                            made[1] = self._coupling_stub(light, of[light], round(L0 + extra2, 2))
                            c1 = cc(g)
                row.update(fingers=made, measured_fF_per_um=round(per_um, 4), after_fF={net_a: c1[0], net_b: c1[1]},
                           diff_fF={"before": round(abs(ca - cb), 4), "after": round(abs(c1[0] - c1[1]), 4)})
                if abs(c1[0] - c1[1]) > abs(ca - cb):
                    raise EngineError("the trim made the difference larger")
            except EngineError as e:
                self._put_routing_state(keep)
                self.store.version += 1
                row["not_trimmed"] = str(e)[:260]
        return out

    def own_bench(self):
        """How this design's own bench is run on an extracted netlist: a function (netlist, folder) -> {metric: value} or
        {"error": why}; None when the design has no bench of its own.
        A cell: its bench (ola/postsim.py). A block of a hierarchical design that is the layout of ONE cell which has a bench of
        its own in the design's testbench (the quantiser comparator of a converter: delay and systematic offset): that bench,
        through the hierarchy's simulation module (ola/hiersim.py; `block_bench`). So the steps that measure against the bench
        (bench_now, null_offset, offset_sensitivity) serve a comparator inside a converter like a comparator on its own.
        2026-12-02, adc_prefasi2009: its comparator block was drawn without them and had 11 to 15 mV of offset."""
        from . import postsim
        design = self.D.d
        blk = design.get("block")
        if not blk:
            if not postsim.available() or postsim.testbench(design)[0] is None:
                return None
            return lambda net, cwd: postsim.simulate(design, {"pex": net}, cwd).get("pex", {"error": "no result"})
        if not isinstance(blk, dict) or blk.get("kind") != "cell" or not blk.get("cell") or not blk.get("pll"):
            return None
        from . import hiersim as HS
        top, cell = blk["pll"], blk["cell"]
        PS = HS.of(top)
        tb = PS.testbench({"name": top})
        if tb is None or not PS.available() or not hasattr(PS, "block_bench") or not PS.tasks_for(tb, "block", cell=cell):
            return None
        shared = os.path.join(C.RUNS_DIR, "_cache", "block_bench", top)

        def run(net, cwd):
            os.makedirs(shared, exist_ok=True)
            r = PS.block_bench(top, {"kind": "cell", "cell": cell}, net, cwd, shared_dir=shared)
            m = ((r or {}).get("module") or {}).get("pex")
            return m if isinstance(m, dict) else {"error": "the block's own bench gave no result"}
        return run

    def _offset_now(self):
        """(metric name, value) of the systematic offset the design's own bench measures on the extracted layout, or (None, why)."""
        bench = self.own_bench()
        if bench is None:
            return None, "this design has no bench of its own"
        self.store.version += 1
        ex = self.extraction(False)
        cwd = os.path.join(self.run_dir, "sim", f"offset_v{self.store.version}")
        r = bench(ex["files"]["pex"], cwd)
        if "error" in r:
            return None, "the bench did not run: " + str(r["error"])[:160]
        k = next((k_ for k_ in r if "offset" in k_.lower() or k_.lower().startswith("vos")), None)
        if k is None:
            return None, "the bench of this design measures no offset"
        if r[k] is None:
            return None, f"the bench could not measure {k} on this layout (outside its search range): make the two halves alike first"
        return k, float(r[k])

    def offset_sensitivity(self, pairs, aggs, dC=0.05, most=18):
        """How much the offset of the design's bench moves per fF of extra coupling between the FIRST net of a matched pair and
        an aggressor net, measured on copies of the extracted netlist (nothing is drawn): [{"pair", "aggressor", "per_fF"}],
        the strongest first. The candidates run in parallel. What it is for: null_offset leans a finger on the column of one
        aggressor; which pair and which aggressor answer differs from topology to topology (a StrongARM answers to the clock
        on its latch nodes with 35 to 40 mV per fF and hardly at all to ground; a latch whose inputs work as resistors answers
        ten times more strongly per fF, and not on the same nodes)."""
        from . import debug as DBG
        from concurrent.futures import ThreadPoolExecutor
        bench = self.own_bench()
        if bench is None:
            return []
        self.store.version += 1
        pex = self.extraction(False)["files"]["pex"]
        wd = os.path.join(self.run_dir, "sim", f"offset_scan_v{self.store.version}")
        os.makedirs(wd, exist_ok=True)
        cands = [(a, b, g) for a, b in pairs for g in aggs if g not in (a, b)][:most]

        def one(job):
            k, (n, g) = job
            try:
                net = DBG.with_extra_c(pex, os.path.join(wd, f"scan_{k}.spice"), n, g, dC) if g else pex
                r = bench(net, os.path.join(wd, f"scan_{k}"))
                key = next((k_ for k_ in r if "offset" in k_.lower() or k_.lower().startswith("vos")), None)
                return r.get(key) if key else None
            except Exception:
                return None
        # the extra capacitor once on each net of the pair: the two answers lie on either side of the present offset, so one
        # of them stays inside the range the bench searches when the offset is already near its edge
        jobs = [(None, None)] + [(n, g) for a, b, g in cands for n in (a, b)]
        with ThreadPoolExecutor(min(12, len(jobs))) as ex:
            res = list(ex.map(one, enumerate(jobs)))
        o0, num = res[0], lambda v: isinstance(v, (int, float))
        out = []
        for i, (a, b, g) in enumerate(cands):
            oa, ob = res[1 + 2 * i], res[2 + 2 * i]
            if num(oa) and num(ob):
                sl = (oa - ob) / (2 * dC)
            elif num(oa) and num(o0):
                sl = (oa - o0) / dC
            elif num(ob) and num(o0):
                sl = (o0 - ob) / dC
            else:
                continue
            out.append({"pair": [a, b], "aggressor": g, "per_fF": round(sl, 3)})
        return sorted(out, key=lambda r: -abs(r["per_fF"]))

    def t_null_offset(self, net_a=None, net_b=None, aggressor=None, tolerance=None):
        """Cancel the systematic offset that is left when a matched pair is already drawn as a mirror image: both nets get the same
        met2 finger to the nearest column of a clocked net, and the leg of ONE finger under that column is sized from the offset
        the design's bench measures on the extracted layout (secant steps: offset against leg length)."""
        eng, D = self.eng, self.D
        if C.TUNING_STUBS == "off":
            raise EngineError("tuning stubs are switched off (OLA_TUNING_STUBS=off)")
        pairs = [[net_a, net_b]] if net_a and net_b else []
        if not pairs:
            loop = K.loop_nets(D)
            cand = [p for p in D.matched_net_pairs() if all(self._columns(n) for n in p)]
            pairs = sorted(cand, key=lambda p: (not (set(p) <= loop), not all(D.nets[n].get("sensitive") for n in p)))
        if not pairs:
            raise EngineError("no matched net pair with met3 columns: route the pairs first (auto_route)")
        for p in pairs:
            for n in p:
                if n not in D.nets:
                    raise EngineError(f"unknown net '{n}'")
        key, o0 = self._offset_now()
        if key is None:
            raise EngineError(o0)
        unit_mV = 1.0 if key.lower().endswith("_mv") else 1e-3 if key.lower().endswith("_uv") else 1e3 if key.lower().endswith("_v") else 1.0
        tol = float(tolerance) if tolerance else float(K.rules().get("RT-21", {}).get("null_offset_to_mV", 0.1)) / unit_mV
        out = {"metric": key, "before": o0, "tolerance": tol, "steps": []}
        if abs(o0) <= tol:
            out["already_small"] = True
            return out
        aggs = [aggressor] if aggressor else [n for n in K._noisy(D) if self._columns(n)]
        if not aggs:
            raise EngineError("no clocked or noisy net with a met3 column to lean on; name the aggressor")
        keep0, best = self._routing_state(), (abs(o0), None)
        L0, STEP = 0.4, 1.5
        todo = [(a, b, g) for a, b in pairs[:2] for g in aggs[:2]]
        hint = {}
        if not aggressor and not (net_a and net_b):
            # which pair and which aggressor move the offset: measured on the netlist first, every single net with a column a
            # candidate (the clocked ones, the nets they switch, bias nets, the supplies). The fingers are then tried in that
            # order; a candidate that would need more than a finger can give (about 0.1 fF per um, 14 um) is left out.
            inpair_ = {n for p in D.matched_net_pairs() for n in p}
            wide = aggs + [n for n in K._switched(D) + sorted(D.nets) if n not in aggs and n not in inpair_ and self._columns(n)]
            wide = list(dict.fromkeys(wide))
            if len(pairs) * len(wide) > len(todo):
                try:
                    scan = self.offset_sensitivity(pairs, wide)
                except Exception as e:
                    scan = []
                    out["steps"].append({"offset_scan": "not possible: " + repr(e)[:160]})
                if scan:
                    out["steps"].append({"offset_scan_per_fF": scan[:8]})
                    use = [r_ for r_ in scan if abs(r_["per_fF"]) * 1.4 >= abs(o0) * 0.5 and abs(r_["per_fF"]) > 0]
                    seen_, ranked = set(), []
                    for r_ in use:                               # one finger per (pair, aggressor)
                        k_ = (frozenset(r_["pair"]), r_["aggressor"])
                        if k_ not in seen_:
                            seen_.add(k_)
                            # the net whose longer leg brings the offset towards zero comes first (more coupling of the first
                            # net of the pair moves the offset by per_fF; of its partner by the opposite)
                            a_, b_ = r_["pair"] if o0 * r_["per_fF"] < 0 else r_["pair"][::-1]
                            ranked.append((a_, b_, r_["aggressor"]))
                            hint[(a_, b_, r_["aggressor"])] = abs(r_["per_fF"])
                    if ranked:
                        todo = ranked[:5]
        for a, b, g in todo:
            # the first probe: 1.5 um more leg on one net. Where the scan measured how strongly this pair answers, a leg that is
            # expected to take half of the offset away (a finger gives about 0.1 fF per um): a pair that answers with 200 mV
            # per fF would otherwise be thrown out of the range the bench searches by the probe itself
            STEP = 1.5 if (a, b, g) not in hint else round(min(1.5, max(0.2, 0.5 * abs(o0) / (hint[(a, b, g)] * 0.1))), 2)
            for ly_ in ("met2", "met4"):                       # under the column on metal 2; where that has no room, over it on metal 4
                keep = self._routing_state()
                placed = False
                try:
                    fa, fb = self._coupling_stub(a, g, L0 + STEP, ly_), self._coupling_stub(b, g, L0, ly_)
                    eng.delete_route(fa["route"])
                    fa = self._coupling_stub(a, g, L0, ly_)
                    placed = True
                    _, o1 = self._offset_now()
                    eng.delete_route(fa["route"])
                    fa = self._coupling_stub(a, g, L0 + STEP, ly_)
                    _, o2 = self._offset_now()
                    if o1 is None or o2 is None or isinstance(o1, str) or isinstance(o2, str):
                        raise EngineError("the offset could not be measured with the fingers in place")
                    slope = (o2 - o1) / STEP                              # offset per um of extra leg on net a
                    out["steps"].append({"pair": [a, b], "aggressor": g, "layer": ly_, "equal_fingers": o1, f"{a}_leg_plus_{STEP}_um": o2, "per_um": round(slope, 4)})
                    if abs(slope) < tol / 10.0:
                        raise EngineError(f"{STEP} um of leg under {g} moved the offset by only {round(o2 - o1, 4)}: this pair does not answer to {g}")
                    need = -o1 / slope                                    # > 0: lengthen a's leg; < 0: lengthen b's
                    eng.delete_route(fa["route"])
                    la, lb = (L0 + min(need, 14.0), L0) if need > 0 else (L0, L0 + min(-need, 14.0))
                    eng.delete_route(fb["route"])
                    fa, fb = self._coupling_stub(a, g, round(la, 2), ly_), self._coupling_stub(b, g, round(lb, 2), ly_)
                    _, o3 = self._offset_now()
                    out["steps"].append({"legs_um": {a: round(la, 2), b: round(lb, 2)}, "offset": o3})
                    # corrections, at most four. Points (difference of the two legs, offset) so far: equal legs, the probe, the
                    # first estimate. Once two of them lie on either side of zero the next leg is interpolated BETWEEN the nearest
                    # such two (the offset is not a straight line in the leg: the finger moves when it grows, and a secant
                    # through the last two points was seen to jump from +0.96 to -1.83 mV and back); before that, the secant.
                    # The leg goes on the 5 nm grid: a pair that answers with 20 mV per um needs it. The best layout is kept.
                    g5 = lambda v: round(round(v / 0.005) * 0.005, 3)
                    pts = [(0.0, o1), (STEP, o2)] + ([(la - lb, o3)] if isinstance(o3, (int, float)) else [])
                    for _c in range(4):
                        if not isinstance(o3, (int, float)) or abs(o3) <= tol:
                            break
                        if abs(o3) < best[0]:
                            best = (abs(o3), {"pair": [a, b], "aggressor": g, "fingers": [fa, fb], "offset": o3})
                            keep_best = self._routing_state()
                        pos = min((p_ for p_ in pts if p_[1] > 0), key=lambda p_: p_[1], default=None)
                        neg = max((p_ for p_ in pts if p_[1] < 0), key=lambda p_: p_[1], default=None)
                        if pos and neg:
                            x4 = pos[0] + (neg[0] - pos[0]) * pos[1] / (pos[1] - neg[1])
                        else:
                            (xq, oq), (xr, orr) = sorted(pts, key=lambda p_: abs(p_[1]))[:2]
                            x4 = xq - oq * (xq - xr) / (oq - orr) if abs(oq - orr) > 1e-9 else xq
                        x4 = g5(max(-14.0, min(14.0, x4)))
                        if any(abs(x4 - p_[0]) < 0.004 for p_ in pts):
                            break                              # that leg has been measured: nothing finer to gain on the grid
                        la, lb = (g5(L0 + x4), L0) if x4 > 0 else (L0, g5(L0 - x4))
                        eng.delete_route(fa["route"])
                        eng.delete_route(fb["route"])
                        fa, fb = self._coupling_stub(a, g, la, ly_), self._coupling_stub(b, g, lb, ly_)
                        _, o4 = self._offset_now()
                        out["steps"].append({"legs_um": {a: la, b: lb}, "offset": o4})
                        o3 = o4
                        if isinstance(o4, (int, float)):
                            pts.append((x4, o4))
                    if isinstance(o3, (int, float)) and abs(o3) < best[0]:
                        best = (abs(o3), {"pair": [a, b], "aggressor": g, "fingers": [fa, fb], "offset": o3})
                        keep_best = self._routing_state()
                    if isinstance(o3, (int, float)) and abs(o3) <= tol:
                        break
                    self._put_routing_state(keep)
                    self.store.version += 1
                    break                                      # measured on this layer: the other one would tell the same
                except EngineError as e:
                    self._put_routing_state(keep)
                    self.store.version += 1
                    out["steps"].append({"pair": [a, b], "aggressor": g, "layer": ly_, "not_possible": str(e)[:240]})
                    if placed:                                 # the fingers had room: the other layer changes nothing
                        break
            if best[1] and best[0] <= tol:
                break
        if best[1] is None:
            self._put_routing_state(keep0)
            self.store.version += 1
            out["after"] = o0
            out["note"] = "no finger made the offset smaller: the layout is as it was"
            return out
        self._put_routing_state(keep_best)
        self.store.version += 1
        out.update(after=best[1]["offset"], trimmed=best[1])
        return out

    def pair_asymmetry(self, floor=0.03):
        """What the two nets of every matched pair see differently, from the extracted capacitors of the layout as it is:
        {"rows": [{"nets": [a, b], "to": net, "C_fF": [C(a, net), C(b, mirror of net)], "difference_fF"}], largest first,
         "total": [{"nets", "C_fF": [wire C of a, of b], "difference_fF"}], "worst_fF"}; None without an extraction.
        Every other net counts, the supplies too: a supply wire over one output only makes the two halves unequal as well."""
        D = self.D
        pairs = D.mirror_net_pairs()
        if not pairs or not self.s.get("wires"):
            return None
        self.store.version += 1
        Cn, cc = K._coupling(self.extraction(False))
        if Cn is None:
            return None
        mir = {a: b for a, b in pairs} | {b: a for a, b in pairs}
        rows, total = [], []
        for a, b in pairs:
            total.append({"nets": [a, b], "C_fF": [round(Cn.get(a, 0.0), 3), round(Cn.get(b, 0.0), 3)],
                          "difference_fF": round(abs(Cn.get(a, 0.0) - Cn.get(b, 0.0)), 3)})
            for n in D.nets:
                if n in (a, b):
                    continue
                ca, cb = cc(a, n), cc(b, mir.get(n, n))
                if abs(ca - cb) > floor:
                    rows.append({"nets": [a, b], "to": n, "C_fF": [round(ca, 3), round(cb, 3)], "difference_fF": round(abs(ca - cb), 3)})
        rows.sort(key=lambda r: -r["difference_fF"])
        return {"rows": rows, "total": total, "worst_fF": max([r["difference_fF"] for r in rows] + [t["difference_fF"] for t in total] + [0.0])}

    def bench_now(self):
        """What the design's own bench measures on the C-only extraction of the layout AS IT IS, for a design with matched net
        pairs (generation 5) that has a bench: {metric: value}; None when that does not apply. The flow calls it before the
        engine's own steps of the sign-off, so that a run record shows what the agents' layout did by itself and what the
        engine's steps (auto_mirror_routes, auto_null_offset) added."""
        if not C.BALANCE or (self.s.get("gen") or 0) < 5 or not self.D.matched_net_pairs() or not self.s.get("wires"):
            return None
        bench = self.own_bench()
        if bench is None:
            return None
        self.store.version += 1
        ex = self.extraction(False)
        r = bench(ex["files"]["pex"], os.path.join(self.run_dir, "sim", f"before_engine_v{self.store.version}"))
        return {k: v for k, v in r.items() if isinstance(v, (int, float, type(None), str))}

    def auto_mirror_routes(self):
        """The engine's pass before sign-off for a design with matched net pairs (generation 5): the nets that are NOT one of a
        pair (supplies, clocks, tail and bias nets) and couple more to one net of a pair than to its partner are taken out and
        drawn again by the mirroring router (auto_route, symmetric): on the axis, or as a column with its twin. If the halves
        still differ, every net without current straps is drawn again that way. Each step is kept only when all nets are
        connected again, the layout has no more DRC errors than before, LVS still matches and the largest difference between
        the halves became smaller; else the routing is put back.

        Why (2026-12-02, comp_double_tail drawn by Qwen3.5-9B): all three pairs stood as mirrored columns, but the worker had
        drawn the two tail nets by hand on one side (0.7 fF more to one output), the clock beside one input (0.33 fF) and a 1 um
        supply wire on met4 over one output's column (1.9 fF). 12 of 17 decisions right, offset beyond the 20 mV the bench
        searches. With the same placement and the same pair columns, these six nets drawn again by the router: 1.16 mV, and
        after null_offset 0.001 mV, 17 of 17 at all three corners.
        -> None (does not apply / nothing over the limit) or {"before_fF", "after_fF", "steps": [...]}."""
        if not C.BALANCE or not C.MIRROR_REROUTE or (self.s.get("gen") or 0) < 5 or not self.D.matched_net_pairs() or not self.s.get("wires"):
            return None
        eng, D = self.eng, self.D
        R = K.rules()["RT-21"]
        lim = float(R.get("reroute_above_fF", R["max_diff_fF"]))
        a0 = self.pair_asymmetry()
        if not a0 or a0["worst_fF"] <= lim:
            return None
        inpair = {n for p in D.mirror_net_pairs() for n in p}
        strapped = {w["net"] for w in self.s["wires"] if w.get("strap")}
        con0 = eng.connectivity()
        open0 = {n for n, v in con0.items() if not v["connected"]}
        lvs0 = bool(eng.lvs().get("match"))
        d0 = eng.drc_magic("all")["count"]
        out = {"before_fF": a0["worst_fF"], "largest_before": a0["rows"][:4], "steps": []}
        best = a0

        def attempt(nets, what):
            nonlocal best
            nets = [n for n in nets if n not in strapped]
            if not nets:
                return False
            keep = self._routing_state()
            step = {"step": what, "nets": nets}
            try:
                for n in nets:
                    eng.clear_routes(n)
                r = self.t_auto_route(nets, symmetric=True, widths=dict(self.s.get("net_widths") or {}))
                step["not_mirrored"] = r.get("not_mirrored")
                con = eng.connectivity()
                still = {n for n, v in con.items() if not v["connected"]} - open0
                pins = [p_ for p_ in D.pins if p_ not in {q["net"] for q in self.s["pins"]}]
                if still or pins:
                    raise EngineError(f"nets left open {sorted(still)}, pins missing {pins}")
                self.store.version += 1
                d1 = eng.drc_magic("all")["count"]
                if d1 > d0:
                    raise EngineError(f"{d1} DRC errors (before: {d0})")
                if lvs0 and not eng.lvs().get("match"):
                    raise EngineError("LVS no longer matches")
                a1 = self.pair_asymmetry()
                if not a1 or a1["worst_fF"] >= best["worst_fF"] - 0.02:
                    raise EngineError(f"the halves differ by {a1 and a1['worst_fF']} fF (before: {best['worst_fF']} fF): not better")
            except EngineError as e:
                self._put_routing_state(keep)
                self.store.version += 1
                step["taken_back"] = str(e)[:240]
                out["steps"].append(step)
                return False
            step["worst_fF"] = [best["worst_fF"], a1["worst_fF"]]
            out["steps"].append(step)
            best = a1
            return True

        single = []
        for r in a0["rows"]:
            if r["difference_fF"] > lim and r["to"] not in inpair and r["to"] not in single:
                single.append(r["to"])
        # with them the clocked nets and the nets they switch, whatever they couple to now: they are the aggressors, and the
        # offset step (null_offset) leans a finger of each net of a pair on a clock column, which needs that column on both sides
        single += [n for n in K._noisy(D) + K._switched(D) if n not in single and n not in inpair and any(w["net"] == n for w in self.s["wires"])]
        if single:
            attempt(single, "the single nets that couple unequally, drawn again as their own mirror image")
        if best["worst_fF"] > lim:
            rest = [n for n in D.nets if n not in strapped and any(w["net"] == n for w in self.s["wires"])]
            if set(rest) - set(single):
                attempt(rest, "every net drawn again by the mirroring router")
        out["after_fF"] = best["worst_fF"]
        out["largest_after"] = best["rows"][:4]
        out["kept"] = any("worst_fF" in s_ for s_ in out["steps"])
        return out

    def auto_equalise(self):
        """The engine's pass before the offset is nulled, for a design with matched net pairs (generation 5): a pair that couples
        unequally to a net nothing resets (checks._unreset: the nodes inside a transistor stack) is made equal THERE, with
        match_coupling, largest difference first. Such a difference must not be left to null_offset: that cancels the offset the
        bench measures in the steady state with an imbalance somewhere else, and the two do not weigh the same when the unreset
        net starts from another voltage (the first decision after start-up; rule RT-21, equalise_unreset_above_fF).
        A finger is kept only when the difference became smaller, the layout has no more DRC errors and LVS still matches.
        -> None (does not apply / nothing over the limit) or {"nets", "rows": [...]}."""
        if not C.BALANCE or not C.EQUALISE or (self.s.get("gen") or 0) < 5 or C.TUNING_STUBS == "off" or not self.D.matched_net_pairs() \
                or not self.s.get("wires"):
            return None
        eng, D = self.eng, self.D
        loose = set(K._unreset(D))
        if not loose:
            return None
        R = K.rules()["RT-21"]
        lim = float(R.get("equalise_unreset_above_fF", 0.03))
        mir = {a: b for a, b in D.mirror_net_pairs()} | {b: a for a, b in D.mirror_net_pairs()}
        a0 = self.pair_asymmetry(floor=lim)
        todo, seen = [], set()
        for r in (a0 or {}).get("rows", []):
            a, b = r["nets"]
            key = frozenset((frozenset((a, r["to"])), frozenset((b, mir.get(r["to"], r["to"])))))     # the same two capacitors, seen from either pair
            if r["to"] in loose and a not in loose and key not in seen:
                seen.add(key)
                todo.append(r)
        if not todo:
            return None
        lvs0 = bool(eng.lvs().get("match"))
        d0 = eng.drc_magic("all")["count"]
        out = {"nets": sorted(loose), "limit_fF": lim, "rows": []}
        for r in todo[:int(R.get("equalise_most", 4))]:
            a, b = r["nets"]
            row = {"nets": [a, b], "to": r["to"], "before_fF": r["C_fF"]}
            keep = self._routing_state()
            try:
                m = self.t_match_coupling(a, b, aggressor=r["to"], tolerance_fF=float(R.get("trim_to_fF", 0.01)))["aggressors"][0]
                if m.get("not_trimmed"):
                    raise EngineError(m["not_trimmed"])
                if m.get("already_equal"):
                    row["already_equal"] = True
                    out["rows"].append(row)
                    continue
                self.store.version += 1
                d1 = eng.drc_magic("all")["count"]
                if d1 > d0:
                    raise EngineError(f"{d1} DRC errors (before: {d0})")
                if lvs0 and not eng.lvs().get("match"):
                    raise EngineError("LVS no longer matches")
                row.update(after_fF=[m["after_fF"][a], m["after_fF"][b]], fingers=[{k: f_[k] for k in ("net", "under", "leg_um", "layer")} for f_ in m["fingers"]])
            except EngineError as e:
                self._put_routing_state(keep)
                self.store.version += 1
                row["not_possible"] = str(e)[:240]
            out["rows"].append(row)
        out["kept"] = any("after_fF" in r_ for r_ in out["rows"])
        return out

    def auto_null_offset(self):
        """The engine's pass before sign-off: null_offset on a clean layout of a design with matched net pairs whose bench measures
        an offset. Taken back when it adds a DRC error or breaks LVS. -> what was done, or None (does not apply)."""
        if not (C.BALANCE and C.NULL_OFFSET) or (self.s.get("gen") or 0) < 5 or C.TUNING_STUBS == "off" \
                or not self.D.matched_net_pairs() or not self.s.get("wires"):
            return None
        if self.own_bench() is None:                           # a cell with a bench, or a block that is a cell with one of its own
            return None
        if not self.eng.lvs().get("match"):
            return {"skipped": "the layout is not LVS-clean"}
        d0 = self.eng.drc_magic("all")["count"]
        keep = self._routing_state()
        try:
            r = self.t_null_offset()
        except EngineError as e:
            self._put_routing_state(keep)
            self.store.version += 1
            return {"skipped": str(e)[:240]}
        if r.get("trimmed"):
            self.store.version += 1
            if self.eng.drc_magic("all")["count"] > d0 or not self.eng.lvs().get("match"):
                self._put_routing_state(keep)
                self.store.version += 1
                return {"skipped": "the fingers added a DRC error or broke LVS: taken back", "tried": {k: r.get(k) for k in ("before", "after")}}
        return {k: r.get(k) for k in ("metric", "before", "after", "already_small", "note", "steps") if r.get(k) is not None} | \
            ({"pair": r["trimmed"]["pair"], "aggressor": r["trimmed"]["aggressor"],
              "legs_um": {f["net"]: f["leg_um"] for f in r["trimmed"]["fingers"]}} if r.get("trimmed") else {})

    def t_add_via(self, x, y, frm, to):
        r = self.eng.add_via(x, y, frm, to)
        r["status"] = self._net_status(r["net"])
        return r

    def t_delete_route(self, route_id):
        n = self.eng.delete_route(str(route_id))
        return {"deleted": route_id, "shapes_removed": n}

    def t_clear_routes(self, net=None, straps=False):
        if net is not None:
            self.eng._net(net)
        n = self.eng.clear_routes(net, straps=bool(straps))
        if net is None:
            self.s["strap_n"] = self.s["strap_nb"] = 0
        out = {"net": net or "all nets", "shapes_removed": n}
        left = sorted({w["net"] for w in self.s["wires"] if w.get("strap") and (net is None or w["net"] == net)})
        if left:
            out["current_straps_kept"] = left
            out["note"] = "the wide straps made by strap_net stay; clear_routes(net, straps=true) removes them too"
        return out

    def t_add_pin(self, net, layer, x, y):
        r = self.eng.add_pin(net, layer, x, y)
        r["pins_missing"] = [p for p in self.D.pins if p not in {q["net"] for q in self.s["pins"]}]
        return r
