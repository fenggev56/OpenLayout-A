"""Hierarchical flow for a PLL (150-300 transistors): architect -> block teams in parallel -> top floorplan -> top routing -> sign-off.

    architecture   one worker / reviewer pair cuts the netlist tree into blocks (rules HA-xx).
    blocks         every block TEMPLATE is laid out once by the ordinary OpenLayout-A flow (`workflow.Run`: analyze, floorplan,
                   placement in parallel, routing, sign-off), several blocks at a time, spread over the model servers. A sub-circuit
                   that is used n times is laid out once and instantiated n times. A block run that does not end clean is repeated
                   once; if it still fails, the scripted policy builds that block and the report says so.
    top_floorplan  a worker / reviewer pair arranges the finished blocks in rows (rules TF-xx).
    top_routing    the block layouts are copied into one flat layout; a worker / reviewer pair decides the order of the nets on the
                   channel tracks, routes them (`route_top`), fixes leftovers by hand, and checks DRC and LVS of the whole PLL (TR-xx).
    signoff        Magic + KLayout DRC, netgen LVS against the flat netlist, extraction, GDS, PNG, report.

Both top-level loops work like the block loops: worker episode -> deterministic gate -> reviewer episode; at most `max_rounds` rounds,
then the best round is kept and the remaining issues are logged.
"""
import copy, json, os, re, shutil, threading, time
from concurrent.futures import ThreadPoolExecutor

from . import assemble as A
from . import checks as K
from . import config as C
from . import hier as H
from . import prompts as PR
from . import tools as TL
from .design import Design
from .engine import Engine, EngineError, LAYERS
from .llm import LLM, run_episode
from . import refine as RF
from .runlog import RunLog
from .state import StateStore, failing_signature, layout_signature

W_, R_ = TL.WORKER, TL.REVIEWER
S = {"type": "string"}
ARR = lambda items: {"type": "array", "items": items}


def T(name, desc, props=None, required=(), roles=(W_, R_), stages=(), mutates=False):
    return {"name": name, "description": desc, "parameters": {"type": "object", "properties": props or {}, "required": list(required)},
            "roles": roles, "stages": stages, "mutates": mutates}


AR, FP, RT = ("architecture",), ("top_floorplan",), ("top_routing",)
SPECS = [
    # ---------------------------------------------------------------- architecture
    T("get_hierarchy", "The netlist tree: every sub-circuit instance with its cell, device count and children, and how often each cell is used.", stages=AR),
    T("get_designer_notes", "The circuit designer's notes. Without `cell`: the general notes and the floorplan groups. With `cell`: the role of "
                            "that sub-circuit, its device groups (mirror, pair, switch, ...) and the classes of its nets.",
      {"cell": S}, stages=AR + FP + RT),
    T("get_partition", "The current blocks: name, instances and loose devices in it, device count, and which blocks share one layout.", stages=AR + FP),
    T("set_partition", "Replace the whole partition. blocks: list of {name, instances: [instance paths like 'VCO.CCO.D1'], devices: [loose flat "
                       "device names]}. Refused unless every device ends up in exactly one block.",
      {"blocks": ARR({"type": "object", "properties": {"name": S, "instances": ARR(S), "devices": ARR(S)}, "required": ["name"]})}, ["blocks"],
      roles=(W_,), stages=AR, mutates=True),
    T("merge_blocks", "Merge several blocks into one (laid out together, flat).", {"names": ARR(S), "name": S}, ["names", "name"],
      roles=(W_,), stages=AR, mutates=True),
    T("split_block", "Split a block: a block with one instance becomes one block per child instance (plus one for its loose devices); a block "
                     "with several instances becomes one block per instance. With `devices` (flat device names of the block): those "
                     "devices become a block of their own and the rest stays together, e.g. a large capacitor array taken out of a "
                     "loop filter, so that the array is a full rectangle and the small parts can be placed where there is room.",
      {"name": S, "devices": ARR(S)}, ["name"], roles=(W_,), stages=AR, mutates=True),
    T("digital_candidates", "Sub-circuits that could be built as a SYNTHESIZED standard-cell block instead of a hand-drawn transistor block: plain "
                            "1.8 V logic with one supply and one ground and no matched or bias nets. For each: its instance path, device count, "
                            "what the designer says it does, and its boundary nets with their direction (input / output of the block). Also the "
                            "Verilog templates available (name, what each replaces, ports, parameters) and the rule for what may be "
                            "synthesized and what must stay custom. Read-only.", stages=AR),
    T("synthesize_block", "Build one sub-circuit as a synthesized standard-cell block: a Verilog template with your parameters is synthesized "
                          "(yosys), placed and routed (OpenROAD) on the sky130 cells, checked by DRC and LVS, and takes the place of the "
                          "sub-circuit's transistors in the design; it becomes ONE block of the partition with its own supply pins. Only for "
                          "logic the rule in digital_candidates allows (dividers after the prescaler, error correction, deserializers, "
                          "decoders, state machines at modest speed); a PFD, a prescaler, a comparator, a clock generator stay custom. "
                          "instance: the instance path from digital_candidates. template: a template name. params: {parameter: value}. "
                          "ports: {template port: net of the design}, one entry per boundary net of the sub-circuit (a bus bit as "
                          "'name[2]'); every boundary net must be connected. tie: {input port: 0 or 1} for template inputs the "
                          "sub-circuit has no net for (a reset the circuit does not have: {'rst_n': 1}, and the parameter USE_RESET = 0). "
                          "unused: boundary nets the new block does not need (an inverted clock: standard cells make their own); only "
                          "inputs of the block may be left out. "
                          "clock_MHz: the frequency of its clock (default 200). Takes one to a few minutes. Refused, with the reason, if the "
                          "connection is incomplete or the block does not come out clean; the design is then unchanged.",
      {"instance": S, "template": S, "params": {"type": "object"}, "ports": {"type": "object"}, "tie": {"type": "object"},
       "unused": ARR(S), "clock_MHz": {"type": "number"}}, ["instance", "template", "ports"], roles=(W_,), stages=AR, mutates=True),
    # ---------------------------------------------------------------- top floorplan
    T("get_blocks", "The finished block layouts: size, how they were built, their pins, and for every pair of blocks the nets they share "
                    "(with the class of each net).", stages=FP + RT),
    T("block_shapes", "The other SHAPES a block of resistors and capacitors only can take (a loop-filter capacitor, a resistor string, a "
                      "capacitor with its series resistor). Such a block is the flexible piece of the floorplan: its array can have more "
                      "or fewer rows, an unmatched array needs no dummy units, and its components can stand beside or above each other. "
                      "Blocks with transistors keep their layout. block: an instance or layout name. target_w / target_h (um): the size "
                      "you want (the width of the row it stands in, the height of its neighbour); the list is then sorted by fit. Sizes "
                      "are estimates (components plus the margin the block has now for its pin columns); nothing is changed. Every "
                      "option also says what the WHOLE layout is estimated to gain with it (`layout_area_change_pct_estimate`: all "
                      "blocks packed again with this block in that size). A block can shrink without the layout shrinking, and a "
                      "block of the same area in another outline can free a whole row: decide by that number.",
      {"block": S, "target_w": {"type": "number"}, "target_h": {"type": "number"}}, ["block"], stages=FP),
    T("align_block_pins", "Move the pin columns of a synthesized standard-cell block to where their nets go in the arrangement in place: each "
                          "pin is put above / below the pins of the same net on the neighbouring blocks, and the block is placed and routed "
                          "again in the same outline (a few minutes, no team). Kept only if it is clean and the top-level wire is not "
                          "longer. The flow does this by itself once, after the floorplan stage; call it yourself after you changed the "
                          "arrangement and want to see the wire length with the pins in place. block: one synthesized block (default: all).",
      {"block": S}, [], roles=(W_,), stages=FP, mutates=True),
    T("reshape_block", "Have a block of resistors and capacitors laid out again in one of the shapes `block_shapes` lists (option = its "
                       "number in the list that call returned). The block's own team places the new shape, routes it and signs it off; "
                       "this takes minutes. If the new layout is DRC- and LVS-clean with every pin on a full-height column, it replaces "
                       "the block (all its instances) and the arrangement in place is fitted again; otherwise the block stays as it "
                       "was. Use it when the outline has an empty area beside such a block, or when it is much wider or taller than "
                       "the row or stack it stands in. At most two reshapes per block and run. In a round whose goal is a smaller "
                       "layout, an option whose estimated gain for the whole layout is far below what that round needs is refused "
                       "(the answer has the numbers); force=true overrides, for a reason the estimate cannot see.",
      {"block": S, "option": {"type": "integer"}, "force": {"type": "boolean"}}, ["block", "option"], roles=(W_,), stages=FP, mutates=True),
    T("pack_blocks", "Let the engine fold the blocks into compact arrangements and try the best two (trial route, channels fitted). order: "
                     "ALL block instance names in the order you want them to stand (neighbours in the list become neighbours in the layout: "
                     "follow the signal flow, keep blocks that share sensitive nets adjacent, noisy blocks at one end); without it the engine "
                     "chains the blocks by shared nets. Low blocks are folded into STACKS beside the tall ones, and small blocks are NESTED in "
                     "the free areas inside the boxes of others (written \"LF(CP DIV3)\"). Returns the proposals with "
                     "measured area, utilization and routed wire length; the smallest routable one is left in place. Change it with "
                     "arrange_blocks if a rule or the wire length asks for it.",
      {"order": ARR(S)}, [], roles=(W_,), stages=FP, mutates=True),
    T("arrange_blocks", "Place all blocks yourself. rows: bottom row first; each row is a list of items from left to right. An item is a block "
                        "instance name, or a STACK written as ONE string: the names of each sub-row separated by spaces, sub-rows "
                        "separated by ' / ', bottom sub-row first. A stack fills the height of a tall neighbour. Example: "
                        "rows = [[\"DIV1 DIV2 / PFD CP\", \"LF\"]] puts two sub-rows of small blocks (DIV1 DIV2 below, PFD CP above) to the "
                        "left of LF. NESTING: the box of a block is not its outline; a block with a small part beside a large one (a loop "
                        "filter: resistor and small capacitor next to the array) has empty rectangles inside its box (get_blocks: "
                        "free_areas_inside_um). Blocks written in brackets after it are placed there: \"LF(CP DIV3)\". "
                        "The arrangement is trial-routed and every channel is then shrunk to the tracks in use; the result "
                        "reports the real outline, the routed wire length, nets that could not be routed, and where the largest empty "
                        "areas are. gap: space between neighbours in um (default 2, minimum 1.5).",
      {"rows": ARR(ARR(S)), "gap": {"type": "number"}}, ["rows"], roles=(W_,), stages=FP, mutates=True),
    # ---------------------------------------------------------------- top routing
    T("get_top_nets", "The nets between blocks: class, blocks and rows they join, whether they are connected, the channels (with the nets "
                      "that have a track in each) and the default track order.", stages=RT),
    T("route_top", "Route nets between blocks: over the blocks on met5 where their pins share a height range, else through the channels. "
                   "order: net names, FIRST = lowest track of a channel (nearest to the blocks below); nets you "
                   "leave out follow in the default order. nets: route only these (default: all that are still open). widths: {net: um}; "
                   "default 0.4, supplies 1.0. A wire that would short or break a spacing rule is refused and reported, not drawn. To change "
                   "the track order of nets that are already routed, `clear_top_routes` first.",
      {"order": ARR(S), "nets": ARR(S), "widths": {"type": "object"}}, [], roles=(W_,), stages=RT, mutates=True),
    T("clear_top_routes", "Remove the top-level wires of one net, or of all nets when `net` is omitted (the wiring inside the blocks stays).",
      {"net": S}, [], roles=(W_,), stages=RT, mutates=True),
    # ---------------------------------------------------------------- shared
    T("get_metrics", "Measured numbers of this stage.", stages=FP + RT),
    T("get_cost", "One number for how good this stage's result is, with its parts (area, wire length, mismatch of matched nets) and the largest "
                  "losses, each with a way to reduce it. Lower is better. Use it to compare two versions and in a refinement round.", stages=FP + RT),
    T("simulate", "Post-route simulation of the whole design: parasitic extraction of the layout as it is now, then the same open-loop bench on the "
                  "schematic and on the extracted netlist (control voltage held at lock; output frequency, tuning slope, divider ratio, supply "
                  "power). Returns both, the change in percent, and the nets with the most wire capacitance (with the block each lies in). "
                  "Needs an LVS-clean layout; takes one to three minutes.", stages=RT),
    T("score_layout", "Programmatic check of the whole routed layout by the placement scorer: matching of every matched group, protection "
                      "(dummies, guard rings), symmetry, sensitive-to-noisy separation, each 0 to 100 with the worst groups named, and how "
                      "many labels given from outside are followed. Takes several minutes on a whole design.", roles=(R_,), stages=RT),
    T("get_parasitics", "What the extracted layout puts on a net, both kinds of capacitance separately: to ground (substrate, supplies) and "
                        "coupling to other signals with the largest partners, against the capacitance of the net's own devices. Without `net`: "
                        "the critical nets (feedback loops, clocks, sensitive nets, matched pairs), worst first. resistance=true adds the wire "
                        "resistance from the R+C netlist (slower).",
      {"net": {"type": "string"}, "resistance": {"type": "boolean"}}, [], stages=RT),
    T("read_file", "Read a text file of this run, e.g. the extracted netlist. path: 'extracted' (C netlist), 'extracted_rc' (R+C netlist), "
                   "'schematic', or a path inside the run folder (a block's files: blocks/<block>/...). grep: only lines matching this "
                   "regular expression. At most `lines` lines (default 80, max 200) from line `start`.",
      {"path": {"type": "string"}, "grep": {"type": "string"}, "start": {"type": "integer"}, "lines": {"type": "integer"}}, ["path"], stages=RT),
    T("view_schematic", "Show a picture that came with the design: without `cell` the picture of its structure (the architecture drawing, "
                        "else the block diagram: blocks, the nets between them, signal flow, loops); with a cell name that cell's "
                        "device-level sheet; 'block_diagram' or the name of a paper figure from the list for the other pictures of the "
                        "whole design. The answer lists the pictures there are.",
      {"cell": {"type": "string", "description": "cell name, 'architecture', 'block_diagram' or a figure name (optional)"}}, [], stages=AR + FP + RT),
    T("check_rules", "Measure every checkable rule of this stage: PASS / FAIL / WARN with the measured value.", stages=AR + FP + RT),
    T("render", "Draw a PNG and show it: the block floorplan (top_floorplan) or the real layout (top_routing).", stages=FP + RT),
]
SPEC_BY_NAME = {t["name"]: t for t in SPECS}
DELEGATED = {"get_net_info": (W_, R_), "route": (W_,), "add_via": (W_,), "delete_route": (W_,), "add_pin": (W_,), "run_drc": (W_, R_),
             "match_length": (W_,), "match_capacitance": (W_,), "match_coupling": (W_,), "null_offset": (W_,), "complete_routing": (W_,),
             "run_lvs": (W_, R_), "extract": (W_, R_)}

SUBMIT_PARTITION = PR.tool("submit_partition", "Hand the partition to the reviewer. Call it when the hard rules pass.",
                           {"summary": {"type": "string", "description": "2-4 sentences: the blocks and why"}}, ["summary"])


def _tools(role, stage):
    out = [{"type": "function", "function": {k: t[k] for k in ("name", "description", "parameters")}} for t in SPECS
           if role in t["roles"] and stage in t["stages"]]
    if stage == "top_routing":
        out += [x for x in TL.openai_tools(role, "routing") if x["function"]["name"] in DELEGATED and role in DELEGATED[x["function"]["name"]]]
    return out


def block_reuse(old, now):
    """Can the finished layout of a block (design record `old`) serve the block `now`? Yes when the devices are the same (names,
    sizes, connections) and the matched net pairs are the same, and the pins of `now` are those of `old` or a part of them: a net
    that was a pin and now stays inside the block needs no new layout, only its pin label taken off. A NEW pin does: the net
    has no column to the block edge. -> None (not reusable) or {"pins_now_internal": [nets]} (empty: the very same block)."""
    try:
        if old["devices"] != now["devices"] or old["notes"]["matched_net_pairs"] != now["notes"]["matched_net_pairs"]:
            return None
        po, pn = list(old["pins"]), list(now["pins"])
        if set(pn) - set(po):
            return None
        return {"pins_now_internal": [p for p in po if p not in set(pn)]}
    except Exception:
        return None


class PllRun:
    MAX_BLOCK = 45

    def __init__(self, design_name, run_dir=None, cfg=None):
        self.cfg = {"worker_temperature": 0.3, "reviewer_temperature": 0.6, "thinking": True, "max_tokens": 3000, "max_rounds": 3,
                    "steps": {"architecture": 30, "top_floorplan": 30, "top_routing": 50, "review": 14},
                    "api_bases": [x for x in os.environ.get("OLA_API_BASES", C.API_BASE).split(",") if x],
                    "block_parallel": 6, "block_attempts": 2, "block_time_limit_s": None,
                    # refinement rounds per stage after it passes (see refine.py); block stages are handed on to the block teams
                    "refine": {}, "refine_steps": None, "refine_patience": 1,
                    # post-route stage: parasitic extraction and simulation against the schematic (pllsim.py); "rules": also inside the
                    # top-routing rule check, so the agents see the result while they can still change the wiring
                    # postsim_rc: the R+C netlist at sign-off: "quick" (lock point only), "full" (whole bench) or "off"
                    "postsim": True, "postsim_in_rules": True, "postsim_rc": "quick",
                    # the debugger (debug.py). block_debug_rounds: a finished block is extracted and simulated inside the schematic of the
                    # whole design; when it alone changes the bench result by more than RT-19 allows, it gets a ticket and is laid out again
                    # (kept only when the measured gap got smaller). debug_rounds: the same after sign-off, from the whole-design result
                    "block_debug_rounds": 1, "debug_rounds": 1, "debug_max_per_block": 2,
                    # strategies.py: before a ticketed block goes back to its team, model-free recipes (stage cells in several
                    # arrangements) are built and measured; the best one is taken when it beats the layout in place
                    # area_rounds: after sign-off, when less than debug_min_occupied of the outline is occupied by blocks, the top-level
                    # floorplan gets an area ticket and is done again (then routing and sign-off); kept only if clean and smaller
                    "area_rounds": 1, "debug_min_occupied": 0.85,
                    # a review loop of the top level stops after this many rounds in a row that improve nothing (as in workflow.Run)
                    "stall_rounds": 2 if C.BALANCE else 0,
                    "stop_unchanged": C.STOP_UNCHANGED,        # as in a cell (workflow.Run.loop): a round that changes nothing ends its stage
                    "strategies": False,
                    # model_free_fallback: when the agents do not finish a block cleanly, fall back to the default router on their
                    # placement and then to the scripted policy. Off: every layout of a run is made by the agents, and a block they
                    # cannot finish stops the run with a message
                    "model_free_fallback": False,
                    "block_cfg": {"max_rounds": 3, "parallel_placement": 3,
                                  "steps": {"analysis": 30, "floorplan": 60, "placement": 26, "routing": 60, "review": 16}}, **(cfg or {})}
        self.name = design_name
        self.top, self.hier = H.load(design_name)
        ts = time.strftime("%Y%m%d_%H%M%S")
        self.run_dir = os.path.abspath(run_dir or C.new_run_dir(design_name))
        os.makedirs(self.run_dir, exist_ok=True)
        self.log = RunLog(self.run_dir)
        base = self.cfg["api_bases"][0]
        mk = lambda t: LLM(base, temperature=t, thinking=self.cfg["thinking"], max_tokens=self.cfg["max_tokens"])
        self.worker, self.reviewer = mk(self.cfg["worker_temperature"]), mk(self.cfg["reviewer_temperature"])
        # the debugger agent (ola/diagnose.py): the same model with its own thinking switch (cfg / OLA_DEBUGGER_THINKING)
        dth = self.cfg.get("debugger_thinking")
        if dth is None and os.environ.get("OLA_DEBUGGER_THINKING") in ("0", "1"):
            dth = os.environ["OLA_DEBUGGER_THINKING"] == "1"
        self.cfg["debugger_thinking"] = self.cfg["thinking"] if dth is None else bool(dth)
        self.debugger = LLM(base, temperature=self.cfg["reviewer_temperature"], thinking=self.cfg["debugger_thinking"], max_tokens=max(self.cfg["max_tokens"], 4000))
        self.stage, self.calls, self.lock = "architecture", [], threading.RLock()
        self.partition = H.default_partition(self.hier, max_dev=40)
        self.default_partition = copy.deepcopy(self.partition)
        self.specs, self.T, self.tb, self.eng, self.store, self.design = None, None, None, None, None, None
        self.block_results, self.order_used, self.widths_used = {}, [], {}
        self.apr = {}                                            # synthesized blocks (ola/apr.py): {block: {template, params, macro, pin_nets, ...}}
        self.record = {"design": design_name, "run_dir": self.run_dir, "config": self.cfg, "model": C.model_label(), "provider": C.PROVIDER,
                       "reasoning_effort": C.REASONING_EFFORT if C.PROVIDER != "local" else None, "stages": {}, "started": ts}
        self._img_n = 0
        json.dump(self.cfg, open(os.path.join(self.run_dir, "config.json"), "w"), indent=1)

    # ====================================================================== tool dispatch (same interface as tools.Toolbox)
    def call(self, role, name, args, call_id=None):
        with self.lock:
            t0 = time.time()
            spec = SPEC_BY_NAME.get(name)
            try:
                if spec is None and name in DELEGATED and self.stage == "top_routing":
                    if role not in DELEGATED[name]:
                        res = {"ok": False, "error": f"the {role} cannot call {name}: the reviewer only judges"}
                    else:
                        self.tb.stage = "routing"
                        res = self.tb._call(role, name, args)
                        self._track_top(name, args, res, bool((TL.SPEC_BY_NAME.get(name) or {}).get("mutates")))
                        return res                                  # logged by the inner toolbox
                elif spec is None:
                    res = {"ok": False, "error": f"unknown tool '{name}'"}
                elif role not in spec["roles"]:
                    res = {"ok": False, "error": f"the {role} cannot call {name}: the reviewer only judges"}
                elif self.stage not in spec["stages"]:
                    res = {"ok": False, "error": f"{name} is not available in the {self.stage} stage"}
                else:
                    miss = [k for k in spec["parameters"]["required"] if k not in (args or {})]
                    if miss:
                        res = {"ok": False, "error": f"missing argument(s) {miss} for {name}"}
                    else:
                        res = {"ok": True, **getattr(self, "t_" + name)(**args)}
            except EngineError as e:
                res = {"ok": False, "error": str(e)}
            except (TypeError, KeyError, ValueError, StopIteration) as e:
                res = {"ok": False, "error": f"{type(e).__name__}: {e}"}
            except Exception as e:                           # any other failure inside a tool: an error for the agent, not the end of the stage
                import traceback
                res = {"ok": False, "error": f"{name} failed inside the tool ({type(e).__name__}: {e}). Go on with another tool, or call it again later."}
                self.log.event("tool_exception", tool=name, stage=self.stage, error=repr(e), traceback=traceback.format_exc()[-1500:])
            self._track_top(name, args, res, bool(spec and spec.get("mutates")))
            if C.TRACE and call_id and res.get("ok") and spec and spec.get("mutates") and self.stage in ("top_floorplan", "top_routing"):
                try:                                         # trace: a picture after every call that changed the top level
                    d_ = os.path.join(self.run_dir, "trace")
                    os.makedirs(d_, exist_ok=True)
                    img = self.t_render().get("image")
                    if img:
                        with open(os.path.join(d_, "index.jsonl"), "a") as f:
                            f.write(json.dumps({"call_id": call_id, "role": role, "stage": self.stage, "tool": name, "shows": "top level", "image": img}) + "\n")
                except Exception as e:
                    self.log.event("trace_error", tool=name, error=repr(e)[:200])
            dt = round(time.time() - t0, 3)
            self.calls.append({"role": role, "stage": self.stage, "tool": name, "ok": bool(res.get("ok")), "dt": dt})
            self.log.tool(role, self.stage, name, args, res, dt)
            return res

    # ====================================================================== architecture tools
    def _block_devices(self, b):
        return list(b.get("devices", [])) + [d for r in b.get("roots", []) for d in H._all_devices(H._find(self.hier["tree"], r.split(".")))]

    def t_get_hierarchy(self):
        devs = self.top["devices"]
        use = {}

        def summ(node):
            use[node["cell"]] = use.get(node["cell"], 0) + 1
            types = {}
            for d in H._all_devices(node):
                t = devs[d]["type"] + ("_lvt" if devs[d]["model"].endswith("_lvt") else "")
                types[t] = types.get(t, 0) + 1
            rec = {"instance": ".".join(node["path"]) or "(top)", "cell": node["cell"], "devices": node["n"], "types": types}
            if node["devices"]:
                rec["own_devices"] = node["devices"] if len(node["devices"]) <= 8 else node["devices"][:8] + [f"... {len(node['devices'])} in all"]
            if node["children"]:
                rec["children"] = [summ(c) for c in node["children"]]
            return rec
        tree = summ(self.hier["tree"])
        out = {"design": self.name, "pins": self.top["pins"], "devices": len(devs), "tree": tree,
               "cells_used_more_than_once": {c: n for c, n in sorted(use.items()) if n > 1}}
        if self.apr:
            out = {"synthesized_blocks": self._apr_done(), **out}
        return out

    def t_get_designer_notes(self, cell=None):
        g = self.hier["guide"]
        if cell:
            if cell not in g["cells"]:
                raise EngineError(f"no notes for cell '{cell}'. Cells with notes: {sorted(g['cells'])}")
            syn = [k for k, a_ in (self.apr or {}).items() if a_.get("cell") == cell]
            return {"cell": cell, **g["cells"][cell],
                    **({"note_synthesized": f"instance(s) {syn} of this cell are NOT hand-drawn any more: built from standard cells (see "
                                            "digital_candidates, synthesized_blocks). The notes above describe the original circuit."} if syn else {})}
        return {"general": g["general"], "floorplan_groups": g["floorplan"]["blocks"], "floorplan_notes": g["floorplan"]["notes"],
                "cells_with_notes": sorted(g["cells"]), "note": "finger patterns and dummy counts are not part of these notes: they are your decision"}

    def _apr_done(self):
        """What is synthesized already, in words a reader of a tool result cannot miss."""
        out = []
        for k, a_ in (self.apr or {}).items():
            m = a_.get("macro") or {}
            out.append({"block": k, "was": f"instance {a_.get('instance')}" + (f" of cell {a_['cell']}" if a_.get("cell") else ""),
                        "status": "DONE: built from standard cells by synthesis and place-and-route, part of the design now. The hand-drawn "
                                  "transistors of this sub-circuit no longer exist (that is why it is missing from the hierarchy tree and "
                                  "from the candidates). Do not synthesize it again.",
                        "template": a_.get("template"), "params": a_.get("params"), "cells": m.get("cells"), "size_um": m.get("size_um"),
                        "transistors": {"hand_drawn_before": a_.get("transistors_before"), "in_standard_cells_now": a_.get("transistors_after")},
                        "drc": m.get("drc_magic"), "lvs_match": (m.get("lvs") or {}).get("match"),
                        "connection": {**(a_.get("ports") or {}), **{f"{q} (tied)": v for q, v in (a_.get("tie") or {}).items()}}})
        return out

    def _apr_hint(self):
        names = [".".join(n["path"]) for n in H._nodes(self.hier["tree"]) if n.get("path")]
        return (f". Instances of the hierarchy: {names[:40]}" + (f"; already synthesized (done, not to be repeated): {sorted(self.apr)}" if self.apr else "")
                + ". Use the `instance` of a row of digital_candidates.")

    def _partition_view(self):
        tree, devs = self.hier["tree"], self.top["devices"]
        out, tmpl = [], {}
        for b in self.partition:
            ds = self._block_devices(b)
            cell = H._find(tree, b["roots"][0].split("."))["cell"] if len(b["roots"]) == 1 and not b["devices"] else None
            if cell:
                tmpl.setdefault(cell, []).append(b["name"])
            types = {}
            for d in ds:
                types[devs[d]["type"]] = types.get(devs[d]["type"], 0) + 1
            out.append({"name": b["name"], "instances": b["roots"], "loose_devices": b["devices"], "devices": len(ds), "types": types,
                        "cell": cell, "designer_floorplan_group": b.get("tag")})
            if b.get("apr") and b["name"] in (self.apr or {}):
                a_ = self.apr[b["name"]]
                out[-1]["built_by"] = (f"synthesis and place-and-route (template {a_['template']}, {a_['macro'].get('cells')} standard cells): DONE, "
                                       f"replaces the hand-drawn {a_.get('instance')}")
        for o in out:
            if o["cell"] and len(tmpl[o["cell"]]) > 1:
                o["shares_one_layout_with"] = [n for n in tmpl[o["cell"]] if n != o["name"]]
        return out

    def t_get_partition(self):
        v = self._partition_view()
        return {"blocks": v, "n_blocks": len(v), "layouts_to_draw": len({(o["cell"] or o["name"]) for o in v})}

    def _set(self, blocks):
        bad = H.check_partition(self.hier, self.top["devices"], blocks)
        names = [b["name"] for b in blocks]
        bad += [f"block name '{n}' is used twice" for n in sorted({n for n in names if names.count(n) > 1})]
        bad += [f"block name '{n}' must be letters, digits and _" for n in names if not n.replace("_", "").isalnum()]
        if bad:
            raise EngineError("partition refused: " + "; ".join(bad[:8]))
        self.partition = blocks
        return self.t_get_partition()

    def t_set_partition(self, blocks):
        tag_of = {r: b.get("tag") for b in self.default_partition for r in b["roots"]}
        new = [copy.deepcopy(b) for b in self.partition if b.get("apr")]      # synthesized blocks stay what they are
        blocks = [b for b in blocks if str(b.get("name")) not in self.apr]
        for b in blocks:
            roots = [str(r) for r in (b.get("instances") or [])]
            new.append({"name": str(b["name"]), "roots": roots, "devices": [str(d) for d in (b.get("devices") or [])],
                        "tag": next((tag_of[r] for r in roots if tag_of.get(r)), None)})
        return self._set(new)

    def _no_apr(self, names):
        hit = [n for n in names if n in self.apr]
        if hit:
            raise EngineError(f"{hit} is a synthesized standard-cell block: it stays one block of its own")

    def t_merge_blocks(self, names, name):
        self._no_apr(list(names))
        sel = [b for b in self.partition if b["name"] in names]
        if len(sel) != len(set(names)) or len(sel) < 2:
            raise EngineError(f"merge needs two or more existing blocks; blocks: {[b['name'] for b in self.partition]}")
        merged = {"name": str(name), "roots": [r for b in sel for r in b["roots"]], "devices": [d for b in sel for d in b["devices"]], "tag": sel[0].get("tag")}
        return self._set([b for b in self.partition if b not in sel] + [merged])

    def t_split_block(self, name, devices=None):
        self._no_apr([name])
        b = next((x for x in self.partition if x["name"] == name), None)
        if not b:
            raise EngineError(f"no block '{name}'; blocks: {[x['name'] for x in self.partition]}")
        parts = []
        if devices:
            ds = self._block_devices(b)
            take = [str(d) for d in devices]
            bad = [d for d in take if d not in ds]
            if bad or len(take) >= len(ds):
                raise EngineError(f"devices must be some (not all) of the devices of {name}: {ds[:12]}{' ...' if len(ds) > 12 else ''}"
                                  + (f"; not in the block: {bad}" if bad else ""))
            parts = H.take_out(self.hier, b, take, base=name)
        elif len(b["roots"]) == 1 and not b["devices"]:
            node = H._find(self.hier["tree"], b["roots"][0].split("."))
            if not node["children"]:
                raise EngineError(f"{name} is one sub-circuit without children: it cannot be split further")
            parts = [{"name": "_".join(c["path"]), "roots": [".".join(c["path"])], "devices": [], "tag": b.get("tag")} for c in node["children"]]
            if node["devices"]:
                parts.append({"name": name + "_rest", "roots": [], "devices": list(node["devices"]), "tag": b.get("tag")})
        else:
            parts = [{"name": r.replace(".", "_"), "roots": [r], "devices": [], "tag": b.get("tag")} for r in b["roots"]]
            if b["devices"]:
                parts.append({"name": name + "_rest", "roots": [], "devices": list(b["devices"]), "tag": b.get("tag")})
        used = {x["name"] for x in self.partition if x is not b}
        for p in parts:
            while p["name"] in used:
                p["name"] += "x"
            used.add(p["name"])
        return self._set([x for x in self.partition if x is not b] + parts)

    # ---------------------------------------------------------------------- synthesized blocks (ola/apr.py, ola/digital.py)
    def _circuit_type(self):
        n = self.name.lower()
        return next((t for t in ("pll", "adc", "dac") if n.startswith(t) or self.top.get("level") == t), "common")

    def t_digital_candidates(self):
        from . import apr as APR
        devs, tree = self.top["devices"], self.hier["tree"]
        matched = {d for m_ in self.top["notes"].get("matching", []) for d in m_.get("devices", [])}
        cells_note = (self.hier.get("guide") or {}).get("cells", {})
        cands = []
        for node in H._nodes(tree):
            if not node.get("path"):
                continue
            ds = H._all_devices(node)
            if len(ds) < 8 or any(d in matched for d in ds) or any(devs[d]["type"] not in ("nfet", "pfet") or devs[d]["l"] > 0.2 for d in ds):
                continue
            b = APR.boundary(self.top, ds)
            if b["why_not"] or not b["signals"] or len(b["signals"]) > 48:
                continue
            if any(self.top["nets"].get(n, {}).get("type") in ("bias", "differential_pair") for n in b["signals"]):
                continue
            inside = set(ds)
            sup = set(self.top["notes"].get("supply_nets") or [])
            nets = []
            for n in b["signals"]:
                con = self.top["nets"][n]["connections"]
                ch_in = [c.split(".")[0] for c in con if c.split(".")[0] in inside and c.split(".")[1] in ("D", "S")]
                drv_in = bool(ch_in)
                drv_out = any(c.split(".")[0] not in inside and c.split(".")[1] in ("D", "S") for c in con) or (n in self.top["pins"] and not drv_in)
                # a net that meets drains / sources inside AND is driven outside: if none of those inside devices has its other
                # channel end on a supply, nothing inside pulls the net: it only passes through transmission gates, as the data
                # input of a transmission-gate flip-flop does. That is an input, and such a flip-flop is plain logic.
                pulls = any((devs[d]["S"] if devs[d]["D"] == n else devs[d]["D"]) in sup for d in ch_in)
                direction = ("output of the block" if drv_in and not drv_out else "input of the block" if not drv_in else
                             "input of the block (it enters through transmission gates, as the data input of a flip-flop does)" if not pulls else
                             "driven by the block AND from outside (a shared node: check what the designer says before you treat it as logic)")
                nets.append({"net": n, "direction": direction, "class": self.top["nets"][n].get("type")})
            cands.append({"instance": ".".join(node["path"]), "cell": node["cell"], "devices": len(ds), "supply": b["power"], "ground": b["ground"],
                          "what_the_designer_says": str((cells_note.get(node["cell"]) or {}).get("role", ""))[:300], "boundary_nets": nets,
                          "already_synthesized": "_".join(node["path"]) in self.apr})
        cands.sort(key=lambda c: -c["devices"])
        ct = self._circuit_type()
        tm = [{"template": t["name"], "replaces": t.get("replaces"), "ports": t.get("ports"), "parameters": t.get("parameters"),
               "when_to_use": t.get("when_to_use"), "not_for": t.get("not_for")}
              for t in APR.templates().values() if ct in (t.get("circuit_types") or []) or "common" in (t.get("circuit_types") or [])]
        rd = os.path.join(APR.SKILL_DIR, "README.md")
        done = self._apr_done()
        return {"summary": (f"{len(done)} sub-circuit(s) synthesized already and DONE: {[d_['block'] for d_ in done]}. " if done else "Nothing is synthesized yet. ")
                           + f"{len(cands)} further candidate(s)" + (": nothing more to synthesize." if done and not cands else "."),
                "synthesized_blocks": done, "candidates": cands[:14], "templates": tm, "synthesized_so_far": sorted(self.apr),
                "rule": open(rd).read()[:3500] if os.path.exists(rd) else "",
                "how": "synthesize_block(instance, template, params, ports={template port: net}, tie={unused input: 0 or 1}). Choose the LARGEST "
                       "sub-circuit that is one function of the table (the whole divider, not one of its flip-flops). A candidate listed here is "
                       "only technically possible: decide by its function. If nothing fits a template, leave it custom."}

    def t_synthesize_block(self, instance, template, ports, params=None, tie=None, clock_MHz=None, unused=None):
        from . import apr as APR
        from . import digital as DG
        tm = APR.templates()
        if template not in tm:
            raise EngineError(f"no template '{template}'. Templates: {sorted(tm)}")
        try:
            inst, ds, node = APR.resolve(self.top, self.hier, self.partition, instance)
        except ValueError as e:
            raise EngineError(str(e) + self._apr_hint())
        if inst in self.apr:
            a_ = self.apr[inst]
            raise EngineError(f"{inst} is DONE: it was built from standard cells by an earlier call (template {a_['template']}, "
                              f"{a_['macro'].get('cells')} cells, {a_['macro']['size_um'][0]} x {a_['macro']['size_um'][1]} um, DRC "
                              f"{a_['macro'].get('drc_magic')}, LVS {'match' if (a_['macro'].get('lvs') or {}).get('match') else 'no match'}) and is "
                              "part of the design. Do not call synthesize_block for it again. If `digital_candidates` lists no further "
                              "candidate, the digital part of this stage is finished: submit.")
        bnd = APR.boundary(self.top, ds)
        if bnd["why_not"]:
            raise EngineError(f"{instance} cannot be a standard-cell block: " + "; ".join(bnd["why_not"]))
        ports = {str(k): str(v) for k, v in (ports or {}).items()}
        tie = {str(k): int(v) for k, v in (tie or {}).items()}
        params = dict(params or {})
        if tie.get("rst_n") == 1 and "USE_RESET" not in params and any(p_["name"] == "USE_RESET" for p_ in tm[template].get("parameters") or []):
            params["USE_RESET"] = 0                             # a reset that is tied off: flip-flops without reset logic (and no tie cell)
        work = os.path.join(self.run_dir, "apr", inst)
        os.makedirs(work, exist_ok=True)
        vfile = os.path.join(APR.SKILL_DIR, tm[template].get("file") or f"templates/{template}.v")
        syn = DG.synth([vfile], template, os.path.join(work, "template"), params=params or None)
        unused = [str(x) for x in (unused or [])]
        devs_ = self.top["devices"]
        inside_ = set(ds)
        drv_out = set()
        for n_ in bnd["signals"]:                              # nets something OUTSIDE the block pulls to a supply through a channel, or pins
            con = self.top["nets"][n_]["connections"]
            ch_in = [c.split(".")[0] for c in con if c.split(".")[0] in inside_ and c.split(".")[1] in ("D", "S")]
            if any(c.split(".")[0] not in inside_ and c.split(".")[1] in ("D", "S") for c in con) or (n_ in self.top["pins"] and not ch_in):
                drv_out.add(n_)
        bad = APR.check_map(syn["ports"], ports, tie, bnd, unused=unused, driven_inside=bnd.get("driven_inside_only", ()),
                            roles={p_["name"]: p_.get("role") for p_ in tm[template].get("ports") or []},
                            net_type={n_: self.top["nets"][n_].get("type") for n_ in bnd["signals"]}, driven_outside=drv_out,
                            tie_default={p_["name"]: p_["tie_when_unused"] for p_ in tm[template].get("ports") or [] if "tie_when_unused" in p_})
        if bad:
            raise EngineError("the connection of the block is not complete: " + "; ".join(bad[:6]) + f". Boundary nets of {instance}: {bnd['signals']}; "
                              f"ports of {template} with these parameters: {sorted(APR.port_bits(syn['ports']))}")
        name = f"apr_{inst}"
        text, pin = APR.wrapper(name, template, syn["ports"], params or {}, ports, tie)
        wfile = os.path.join(work, name + ".v")
        open(wfile, "w").write(text)
        ck = next((pin[b] for b in ports if b in ("clk", "clock", "ck")), None)
        self._apr_unused = unused
        t0 = time.time()
        macro = DG.build([wfile, vfile], name, os.path.join(work, "build"), clock=ck, period_ns=round(1000.0 / float(clock_MHz or 200.0), 3),
                         isolation_ring=True)
        if not macro.get("ok"):
            raise EngineError(f"the block did not come out clean ({macro.get('why') or 'DRC / LVS'}): the design is unchanged. "
                              f"DRC {macro.get('drc_magic')}, LVS {(macro.get('lvs') or {}).get('match')}")
        if (macro.get("synth") or {}).get("tie_cells"):
            raise EngineError("a constant is left on a cell input after synthesis, which needs a tie cell that this flow does not put into the "
                              "design. It comes from an input tied to a value the logic cannot absorb: tie unused inputs to the value "
                              "digital_candidates gives for the template (tie_when_unused), and use the parameter USE_RESET = 0 when the "
                              "reset is tied. The design is unchanged; the template itself is fine")
        pin_nets = {DG.spice_name(pin[b]): n for b, n in ports.items()}
        for p_ in macro["pins"]:
            if p_.get("dir") == "power":
                pin_nets[p_["name"]] = bnd["power"]
            elif p_.get("dir") == "ground":
                pin_nets[p_["name"]] = bnd["ground"]
        tags = [b.get("tag") for b in self.partition if set(self._block_devices(b)) & set(ds) and b.get("tag")]
        keep = (copy.deepcopy(self.top["devices"]), copy.deepcopy(self.top["nets"]), copy.deepcopy(self.top["notes"]), self.top["netlist"],
                copy.deepcopy(self.hier["tree"]), copy.deepcopy(self.partition))
        try:
            APR.replace(self.top, self.hier, self.partition, inst, ds, macro, pin_nets, node, tag=tags[0] if tags else None)
        except Exception as e:
            self.top["devices"], self.top["nets"], self.top["notes"], self.top["netlist"], self.hier["tree"], self.partition = keep
            self.hier["_devs"] = self.top["devices"]
            raise EngineError(f"the synthesized block could not be put into the design: {e}")
        self.apr[inst] = {"template": template, "params": params or {}, "ports": ports, "tie": tie, "instance": instance, "macro": macro,
                          "pin_nets": pin_nets, "transistors_before": len(ds), "transistors_after": macro.get("devices"), "work": work,
                          "verilog": wfile, "seconds": round(time.time() - t0, 1), "cell": (node or {}).get("cell")}
        self._save_apr()
        self.log.event("synthesized_block", block=inst, template=template, cells=macro.get("cells"), size_um=macro.get("size_um"))
        self.log.md(f"\n- **synthesized block `{inst}`**: template `{template}` {params or ''}, {macro.get('cells')} cells, "
                    f"{macro['size_um'][0]} x {macro['size_um'][1]} um, DRC {macro.get('drc_magic')}, LVS {'match' if (macro.get('lvs') or {}).get('match') else 'NO'}; "
                    f"it replaces {len(ds)} hand-drawn transistors\n")
        return {"block": inst, "template": template, "cells": macro.get("cells"), "size_um": macro["size_um"],
                "area_um2": round(macro["size_um"][0] * macro["size_um"][1], 1), "utilization": macro.get("utilization"),
                "transistors": {"before_hand_drawn": len(ds), "now_in_standard_cells": macro.get("devices")},
                "drc": macro.get("drc_magic"), "lvs_match": (macro.get("lvs") or {}).get("match"), "timing": macro.get("timing"),
                "pins": {p_["name"]: pin_nets.get(p_["name"]) for p_ in macro["pins"]}, "seconds": self.apr[inst]["seconds"],
                "note": "it is one block of the partition now, with its own supply pins; at the top level it counts as a noisy block: keep it "
                        "away from the sensitive blocks. Its shape can be changed in the floorplan stage (block_shapes / reshape_block)",
                "partition": self.t_get_partition()}

    def _save_apr(self):
        json.dump({"apr": self.apr, "top": {k: v for k, v in self.top.items() if not k.startswith("_")}, "hier_tree": self.hier["tree"],
                   "hier_apr": self.hier.get("apr"), "partition": self.partition}, open(os.path.join(self.run_dir, "apr_state.json"), "w"), default=str)

    def _arch_state(self):
        return {"partition": copy.deepcopy(self.partition), "apr": copy.deepcopy(self.apr), "devices": copy.deepcopy(self.top["devices"]),
                "nets": copy.deepcopy(self.top["nets"]), "notes": copy.deepcopy(self.top["notes"]), "netlist": self.top["netlist"],
                "tree": copy.deepcopy(self.hier["tree"])}

    def _put_arch_state(self, st):
        self.partition, self.apr = st["partition"], st["apr"]
        self.top["devices"], self.top["nets"], self.top["notes"], self.top["netlist"] = st["devices"], st["nets"], st["notes"], st["netlist"]
        self.hier["tree"], self.hier["_devs"] = st["tree"], self.top["devices"]

    def rules_architecture(self):
        R, devs, tree = K.rules(), self.top["devices"], self.hier["tree"]
        out = []
        bad = H.check_partition(self.hier, devs, self.partition)
        out.append(K._r("HA-01", not bad, {"problems": bad[:6]}, "every device in exactly one block"))
        sizes = {b["name"]: len(self._block_devices(b)) for b in self.partition if not b.get("apr")}   # a synthesized block is one cell, whatever its transistor count
        mx = R["HA-02"]["max_devices"]
        out.append(K._r("HA-02", all(v <= mx for v in sizes.values()), {"too_large": {k: v for k, v in sizes.items() if v > mx}, "largest": max(sizes.values() or [0])},
                        f"<= {mx} devices per block", fix="split_block(name) the blocks that are too large"))
        roots = {b["roots"][0] for b in self.partition if len(b["roots"]) == 1 and not b["devices"]}
        cells = {}
        for node in H._nodes(tree):
            if node["path"] and node["n"] >= 8:
                cells.setdefault(node["cell"], []).append(".".join(node["path"]))
        lost = {c: [p for p in ps if p not in roots] for c, ps in cells.items() if len(ps) > 1 and 0 < len([p for p in ps if p not in roots]) < len(ps)
                or (len(ps) > 1 and all(p not in roots for p in ps) and any(len(b["roots"]) > 1 and set(ps) & set(b["roots"]) for b in self.partition))}
        reused = {c: ps for c, ps in cells.items() if len(ps) > 1 and all(p in roots for p in ps)}
        out.append(K._r("HA-03", not lost, {"reused_layouts": reused, "repeated_cells_drawn_flat": lost}, "instances of one cell share one layout",
                        fix="split_block the block that holds them, so that each instance of the repeated cell is its own block"))
        T4 = R["HA-04"]["min_array_area_um2"]
        mixed = {}
        for b in self.partition:
            ds = self._block_devices(b)
            cap = sum(devs[d]["w"] * devs[d]["l"] * devs[d]["m"] for d in ds if devs[d]["type"] == "cap")
            if cap > T4 and any(devs[d]["type"] in ("nfet", "pfet") for d in ds):
                mixed[b["name"]] = round(cap, 1)
        out.append(K._r("HA-04", not mixed, {"blocks_mixing_large_MIM_arrays_with_transistors_um2": mixed}, f"MIM arrays above {T4} um2 in their own block",
                        fix="split_block it and keep the capacitor (and its resistor) as a separate block"))
        tiny = {b["name"]: sizes[b["name"]] for b in self.partition if not b.get("apr") and sizes[b["name"]] < R["HA-05"]["min_devices"]
                and any(devs[d]["type"] in ("nfet", "pfet") for d in self._block_devices(b))}
        out.append(K._r("HA-05", not tiny, {"tiny_blocks": tiny}, f">= {R['HA-05']['min_devices']} devices per active block",
                        fix="merge_blocks a tiny block with the block it drives or is driven by"))
        dom = {}
        for b in self.partition:
            big = H.dominant_passive(devs, self._block_devices(b), R["HA-07"]["min_array_area_um2"], R["HA-07"]["min_share"])
            if big:
                dom[b["name"]] = {"array": big, "estimated_um2": round(H.est_area(devs[big])),
                                  "rest_of_the_block_um2": round(sum(H.est_area(devs[d]) for d in self._block_devices(b) if d != big))}
        out.append(K._r("HA-07", not dom, {"blocks_dominated_by_one_array": dom},
                        f"no block where one passive array is >= {int(R['HA-07']['min_share'] * 100)} % of the area and other devices share its box",
                        fix="split_block(name, devices=[the array]): the array becomes a full rectangle, and the small parts a small block "
                            "that the top level places where there is room. Otherwise the block's box has a large empty corner"))
        return out

    # ====================================================================== top floorplan tools
    def t_get_blocks(self):
        Tp = self.T
        nb = Tp.net_blocks()
        cls = lambda n: "sensitive" if self.design.nets[n].get("sensitive") else self.design.net_type(n)
        blocks = {}
        for b, v in Tp.blocks.items():
            r = self.block_results.get(v["template"], {})
            blocks[b] = {"layout": v["template"], "size_um": [v["w"], v["h"]], "area_um2": round(v["w"] * v["h"], 1),
                         "free_areas_inside_um": [[f[2], f[3]] for f in v["pockets"]],
                         "designer_floorplan_group": v["tag"], "built_by": r.get("built_by"),
                         "pins": {n: cls(n) for n in sorted(v["pins"])}, "role": self._role(b)}
        shared = {}
        for n, bs in nb.items():
            if self.design.net_type(n) == "supply":
                continue
            for i, a in enumerate(sorted(bs)):
                for c in sorted(bs)[i + 1:]:
                    shared.setdefault(f"{a} ~ {c}", []).append(f"{n} ({cls(n)})")
        out = {"blocks": blocks, "nets_shared_between_blocks": shared, "top_pins": self.design.pins}
        if Tp.pos:
            out["placement"] = Tp.placement()
        return out

    def _role(self, b):
        t = self.T.blocks[b]["template"]
        d = json.load(open(self.specs[t]["design"]))
        return d["description"][:260]

    def _mk_trial(self):
        """A fresh engine on an empty layout state, for a trial route of an arrangement."""
        d = os.path.join(self.run_dir, "top_trial")
        return Engine(self.design, StateStore(self.name, d), os.path.join(d, "work"))

    def _record_try(self, source):
        m = self.T.metrics()
        tr = m.get("trial_route") or {}
        hard_ok = not K.summarise(self.rules_top_floorplan(record=False))["hard_failures"]
        self.tried = getattr(self, "tried", [])
        e = {"rows": copy.deepcopy(self.T.rows), "source": source, "key": self._arr_key(self.T.rows, self.T.gap), "area_um2": m["area_um2"], "bbox_um": m["bbox_um"], "aspect": m["aspect_w_over_h"],
             "utilization": m["utilization"], "wire_um": tr.get("wire_um"), "unrouted_nets": sorted(set(tr.get("failed", []) + tr.get("still_open_nets", []))),
             "hard_rules_pass": hard_ok, "plan": (self.T.spec(), copy.deepcopy(self.T.trial))}
        self.tried.append(e)
        return e

    def _arr_key(self, rows, gap=None):
        """One key for an arrangement however it was written (a stack as a string, a dict or a list of lists)."""
        try:
            cols, inside = self.T._parse(rows)
            return json.dumps([cols, {h: list(v) for h, v in sorted(inside.items())}, round(float(gap if gap is not None else A.GAP), 3)], default=list)
        except Exception:
            return None

    def _tried_before(self, rows, gap=None):
        """The record of this exact arrangement if it was trial-routed before in this run (the trial route is deterministic:
        routing it again costs minutes and tells nothing new). The arrangement is put in place again."""
        key = self._arr_key(rows, gap)
        hit = next((t for t in getattr(self, "tried", []) if key and t.get("key") == key), None)
        if hit:
            self._set_plan(hit["plan"])
            hit["asked_again"] = hit.get("asked_again", 0) + 1
            self.log.event("arrangement_from_cache", source=hit["source"], asked_again=hit["asked_again"], area_um2=hit["area_um2"])
        return hit

    def _best_tried(self):
        """(smallest area, shortest wire among those within 10 % of that area) of the tried arrangements that pass the hard rules."""
        ok = [t for t in getattr(self, "tried", []) if t["hard_rules_pass"]]
        if not ok:
            return None, None
        amin = min(ok, key=lambda t: t["area_um2"])
        near = [t for t in ok if t["area_um2"] <= 1.10 * amin["area_um2"]]
        return amin, min(near, key=lambda t: t["wire_um"] or 1e12)

    _show = staticmethod(lambda t: {k: t[k] for k in ("rows", "area_um2", "utilization", "aspect", "wire_um", "unrouted_nets", "hard_rules_pass")} if t else None)

    def _set_plan(self, plan):
        spec, trial = plan
        self.T.arrange(**spec)
        self.T.trial = copy.deepcopy(trial)

    def t_arrange_blocks(self, rows, gap=None):
        again = self._tried_before(rows, gap)
        if not again:
            self.T.fit(rows, gap if gap is not None else A.GAP, self._mk_trial)
            self._record_try("arrange_blocks")
        amin, wmin = self._best_tried()
        m = self.T.metrics()
        out = {"placement": self.T.placement(), "metrics": m, "arrangements_tried": len(self.tried),
               "smallest_area_so_far": self._show(amin), "shortest_wire_among_the_compact_ones": self._show(wmin) if wmin is not amin else "the same"}
        if again:
            out["already_tried"] = (f"This exact arrangement was trial-routed before in this run ({again['source']}; asked again "
                                    f"{again['asked_again']} time(s)): the result is the same and nothing was routed again. It is in place now. "
                                    "Sending it once more changes nothing: change the rows (move or swap blocks), or finish_stage if the hard rules pass.")
        return out

    # ---------------------------------------------------------------- reshaping a block of passives for the top floorplan
    def _template_of(self, block):
        if block in self.specs:
            return block
        if block in self.T.blocks:
            return self.T.blocks[block]["template"]
        raise EngineError(f"no block '{block}'. Blocks: {sorted(self.T.blocks)}")

    def passive_templates(self):
        """Block layouts whose components are all resistors or capacitors: {template: [instances]}."""
        out = {}
        for k, sp in self.specs.items():
            try:
                state = json.load(open(os.path.join(self.run_dir, "blocks", k, "layout_state.json")))
                if state.get("components") and all(self._comp_kind(sp, state, n) in ("res", "cap") for n in state["components"]):
                    out[k] = sorted(b for b, v in self.T.blocks.items() if v["template"] == k)
            except Exception:
                continue
        return out

    def _comp_kind(self, sp, state, n):
        d = self._block_design(sp)
        return d.units[state["components"][n]["devices"][0]]["type"]

    def _block_design(self, sp):
        memo = self.__dict__.setdefault("_bd_memo", {})
        if sp["design_name"] not in memo:
            memo[sp["design_name"]] = Design(sp["design_name"], sp["design"])
        return memo[sp["design_name"]]

    def _shape_options(self, k):
        """The shapes block layout k can take: every combination of the shapes of its components (compact.Search.shapes: other row
        counts, an unmatched array without its dummy units), the components side by side or stacked. Sizes are the components'
        outline plus the margin the block has now around them (pin columns, wires). Kept per block layout as it is on disk."""
        import itertools
        from . import compact as CP
        f = os.path.join(self.run_dir, "blocks", k, "layout_state.json")
        key = (k, os.path.getmtime(f))
        memo = self.__dict__.setdefault("_shape_memo", {})
        if key in memo:
            return memo[key]
        sp = self.specs[k]
        d = self._block_design(sp)
        work = os.path.join(self.run_dir, "blocks", k, "shapes")
        shutil.rmtree(work, ignore_errors=True)
        st = StateStore(sp["design_name"], work)
        s0 = json.load(open(f))
        st.s = {**copy.deepcopy(s0), "wires": [], "vias": [], "pins": []}
        eng = Engine(d, st, os.path.join(work, "work"))
        tb = TL.Toolbox(d, st, eng, work)
        tb.stage = "compaction"
        comps = st.s["components"]
        names = list(comps)
        if not names or not all(CP.flexible(tb, n) for n in names):
            raise EngineError(f"block {k} has transistors: it keeps its layout. Blocks of resistors and capacitors only: {sorted(self.passive_templates())}")
        v = next(v for v in self.T.blocks.values() if v["template"] == k)
        bx = [CP.rect(c["box"]) for c in comps.values()]
        cw, ch = max(b[2] for b in bx) - min(b[0] for b in bx), max(b[3] for b in bx) - min(b[1] for b in bx)
        mx, my = max(0.0, v["w"] - cw), max(0.0, v["h"] - ch)
        sr = CP.Search(tb)
        choices = {n: sr.shapes(n) for n in names}
        keep = {n: [list(r) for r in comps[n]["rows"]] for n in names}
        found = {}
        try:
            for combo in itertools.islice(itertools.product(*[range(len(choices[n])) for n in names]), 240):
                rows = {n: (choices[n][i][0] or keep[n]) for n, i in zip(names, combo)}
                calls = {n: choices[n][i][2] for n, i in zip(names, combo) if choices[n][i][2]}
                for n in names:
                    comps[n]["rows"] = [list(r) for r in rows[n]]
                grids = [("single", [[[names[0]]]])] if len(names) == 1 else \
                    [("side by side", [[[n] for n in names]]), ("stacked", [[[n]] for n in names])] + \
                    ([("side by side, reversed", [[[n] for n in names[::-1]]])] if len(names) == 2 else [])
                for how, grid in grids:
                    try:
                        boxes = tb._arrange_boxes(grid, 0.3)
                    except Exception:
                        continue
                    w = max(b["x"] + b["w"] for b in boxes.values()) - min(b["x"] for b in boxes.values()) + mx
                    h = max(b["y"] + b["h"] for b in boxes.values()) - min(b["y"] for b in boxes.values()) + my
                    same = not calls and all(abs(boxes[n]["x"] - s0["components"][n]["box"]["x"]) < 0.5 and abs(boxes[n]["y"] - s0["components"][n]["box"]["y"]) < 0.5 for n in names)
                    if same or (abs(w - v["w"]) < 0.5 and abs(h - v["h"]) < 0.5):
                        continue
                    if max(w / h, h / w) > max(4.0, 1.2 * max(v["w"] / v["h"], v["h"] / v["w"])):
                        continue                                 # a strip of more than 4 : 1 fits no floorplan (unless the block is one now)
                    kk = (round(w), round(h))
                    if kk not in found or len(calls) < len(found[kk]["shapes"]):
                        found[kk] = {"shapes": calls, "arrangement": how, "estimated_size_um": [round(w, 2), round(h, 2)], "estimated_area_um2": round(w * h, 1),
                                     "_rows": {n: [list(r) for r in rows[n]] for n in names}, "_boxes": {n: dict(b) for n, b in boxes.items()}}
        finally:
            for n in names:
                comps[n]["rows"] = keep[n]
        # a reshape must not make the block larger (2 % for the estimate): the block is reshaped to give room, not to take it
        opts = sorted((o for o in found.values() if o["estimated_area_um2"] <= 1.02 * v["w"] * v["h"]), key=lambda o: o["estimated_area_um2"])
        small = opts[:6]
        rest = opts[6:]
        wide = sorted(rest, key=lambda o: -o["estimated_size_um"][0])[:2]
        tall = sorted(rest, key=lambda o: -o["estimated_size_um"][1])[:2]
        out = []
        for o in small + wide + tall:
            if o not in out:
                out.append(o)
        memo[key] = out
        return out

    def _apr_shapes(self, k):
        from . import digital as DG
        from . import apr as APR
        m = self.apr[k]["macro"]
        now = m["size_um"][0] * m["size_um"][1]
        out = []
        nsig = sum(1 for p_ in m["pins"] if p_.get("dir") not in ("power", "ground"))
        for w_, h_ in DG.shapes(m["cell_area_um2"], nsig, isolation_ring=True):
            W_, H_ = round(w_ + 2 * APR.HALO, 2), round(h_ + 2 * APR.HALO, 2)
            if abs(w_ - m["size_um"][0]) < 0.5 and abs(h_ - m["size_um"][1]) < 0.5:
                continue
            out.append({"size": [w_, h_], "estimated_size_um": [W_, H_], "estimated_area_um2": round(W_ * H_, 1)})
        return out

    def _apr_reshape(self, k, size, pin_x=None):
        """A synthesized block placed and routed again in another outline and / or with its pin columns at other places (no model:
        minutes of tool time). The gate-level netlist stays the one the design holds, so its transistors do not change."""
        from . import apr as APR
        from . import digital as DG
        a_ = self.apr[k]
        n = self.__dict__.setdefault("_apr_builds", {}).get(k, 0) + 1
        self._apr_builds[k] = n
        vfile = os.path.join(APR.SKILL_DIR, APR.templates()[a_["template"]].get("file") or f"templates/{a_['template']}.v")
        kw = {"isolation_ring": True}
        if a_["macro"].get("netlist_final") and os.path.exists(a_["macro"]["netlist_final"]):
            kw.update(netlist=a_["macro"]["netlist_final"], keep_netlist=True)     # the cells of the first build, buffers included
        if pin_x:
            kw["pin_x"] = pin_x
        macro = DG.build([a_["verilog"], vfile], a_["macro"]["top"], os.path.join(a_["work"], f"rebuild_{n}"), size=tuple(size),
                         clock=next((p_["name"] for p_ in a_["macro"]["pins"] if p_["name"] in ("clk", "clock", "ck")), None),
                         period_ns=(a_["macro"].get("timing") or {}).get("period_ns") or 5.0, **kw)
        if not macro.get("ok"):
            return None, macro.get("why") or "not DRC / LVS clean in this outline"
        sp = self.specs[k]
        d = Design(sp["design_name"], sp["design"])
        _, new = APR.spice_devices(macro["netlist_spice"], macro["top"])
        _, old = APR.spice_devices(a_["macro"]["netlist_spice"], a_["macro"]["top"])
        if sorted((x[1], x[6], x[7], x[8]) for x in new) != sorted((x[1], x[6], x[7], x[8]) for x in old):
            return None, "the new placement changed the cells (buffers or sizes), so its transistors differ from the netlist in the design"
        state, _e = APR.block_state(d, macro, a_["pin_nets"], os.path.join(self.run_dir, "blocks", k, f"apr_reshape_{n}"))
        return (macro, state), None

    def _apr_pin_targets(self, k):
        """Where the pin columns of synthesized block k should stand in the arrangement in place: for every signal pin the mean x of
        the pins of the same net on the other blocks, as an x inside its cell. -> ({pin name: wanted x}, misalignment now in um)."""
        from . import apr as APR
        a_ = self.apr[k]
        pl = self.T.placement() if getattr(self.T, "rows", None) else {}
        inst = next((b for b, v in self.T.blocks.items() if v["template"] == k), None)
        if not inst or inst not in pl:
            return {}, 0.0
        me, cw = pl[inst], a_["macro"]["size_um"][0]
        want, off = {}, 0.0
        for p_ in a_["macro"]["pins"]:
            if p_.get("dir") in ("power", "ground"):
                continue
            net = a_["pin_nets"][p_["name"]]
            xs = [pl[b]["x"] + q["x"] for b, v in self.T.blocks.items() if b != inst and b in pl for q in v["pins"].get(net, [])]
            if not xs:
                continue
            wx = min(max(sum(xs) / len(xs) - me["x"] - APR.HALO, 0.6), cw - 0.6)
            want[p_["name"]] = round(wx, 2)
            off += abs(p_["x"] - wx)
        return want, round(off, 1)

    def _apr_swap(self, k, macro, state, what, t0, before):
        """A rebuilt synthesized block takes the place of the one in the floorplan (same partition block, new macro)."""
        n = self.__dict__.setdefault("_apr_swaps", {}).get(k, 0) + 1
        self._apr_swaps[k] = n
        f = os.path.join(self.run_dir, "blocks", k, "layout_state.json")
        shutil.copy(f, os.path.join(self.run_dir, "blocks", k, f"layout_state_before_apr_change_{n}.json"))
        json.dump(state, open(f, "w"))
        self.apr[k]["macro"] = macro
        self._save_apr()
        rows, gap = (copy.deepcopy(self.T.rows), self.T.gap) if getattr(self.T, "rows", None) else (None, None)
        self._load_top()
        self.tried = []
        v2 = next(v for v in self.T.blocks.values() if v["template"] == k)
        self.block_results.setdefault(k, {}).setdefault("reshapes", []).append(
            {"what": what, "size_before_um": before, "size_after_um": [v2["w"], v2["h"]], "clean": True, "taken": True,
             "seconds": round(time.time() - t0, 1), "tokens": 0})
        out = {"block_layout": k, "size_before_um": before, "size_after_um": [v2["w"], v2["h"]], "seconds": round(time.time() - t0, 1)}
        if rows:
            try:
                self.T.fit(rows, gap if gap is not None else A.GAP, self._mk_trial)
                self._record_try("after " + what)
                out["arrangement_fitted_again"] = {"placement": self.T.placement(), "metrics": self.T.metrics()}
            except Exception as e:
                out["note"] = f"the arrangement that was in place does not fit ({str(e)[:160]}): pack_blocks or arrange_blocks again"
        else:
            out["note"] = "no arrangement is in place yet: pack_blocks or arrange_blocks"
        return out

    def t_align_block_pins(self, block=None):
        """The pin columns of a synthesized block moved to where their nets go in the arrangement in place."""
        ks = [self._template_of(block)] if block else sorted(self.apr)
        if block and ks[0] not in self.apr:
            raise EngineError(f"{block} is not a synthesized block: the pins of a hand-drawn block are where its team routed them")
        if not getattr(self.T, "rows", None):
            raise EngineError("no arrangement is in place yet: pack_blocks or arrange_blocks first, then align the pins to it")
        out = []
        for k in ks:
            t0 = time.time()
            want, off0 = self._apr_pin_targets(k)
            v = next(v for v in self.T.blocks.values() if v["template"] == k)
            if not want or off0 < 3.0:
                out.append({"block": k, "moved": False, "why": "its pins stand within 3 um (in total) of where their nets go", "misalignment_um": off0})
                continue
            wl0 = ((self.T.metrics() or {}).get("trial_route") or {}).get("wire_um")
            keep = (copy.deepcopy(self.apr[k]["macro"]), json.load(open(os.path.join(self.run_dir, "blocks", k, "layout_state.json"))))
            got, why = self._apr_reshape(k, self.apr[k]["macro"]["size_um"], pin_x=want)
            if not got:
                out.append({"block": k, "moved": False, "why": why, "misalignment_um": off0})
                continue
            res = self._apr_swap(k, got[0], got[1], "pins aligned with the floorplan", t0, [v["w"], v["h"]])
            _, off1 = self._apr_pin_targets(k)
            wl1 = ((self.T.metrics() or {}).get("trial_route") or {}).get("wire_um")
            if wl0 is not None and wl1 is not None and wl1 > wl0 + 0.5:          # the trial route got longer: the old pins back
                self._apr_swap(k, keep[0], keep[1], "pins put back (the wires got longer)", time.time(), [v["w"], v["h"]])
                out.append({"block": k, "moved": False, "why": f"with the pins moved the top-level wire was longer ({wl0} -> {wl1} um): put back",
                            "misalignment_um": off0})
                continue
            out.append({"block": k, "moved": True, "misalignment_um": [off0, off1], "top_wire_um": [wl0, wl1], "pins_x_um": want,
                        "seconds": res["seconds"]})
            self.log.event("apr_pins_aligned", block=k, misalignment_um=[off0, off1], wire_um=[wl0, wl1])
            self.log.md(f"\n- pins of synthesized block `{k}` aligned with the floorplan: misalignment {off0} -> {off1} um, top-level wire {wl0} -> {wl1} um\n")
        return {"blocks": out}

    def align_apr_pins(self):
        if not self.apr or not getattr(self.T, "rows", None):
            return None
        r = self.t_align_block_pins()
        self.record.setdefault("stages", {}).setdefault("top_floorplan", {})["synthesized_block_pins"] = r["blocks"]
        self.save_record()
        return r

    def _pack_estimate(self, sizes=None):
        """The smallest outline the packer estimates for all blocks, optionally with other sizes for some block layouts
        ({layout name: [w, h]}). No trial route, nothing is changed. Estimates of the same kind compare well with each other; the
        real outline is larger (routing channels), so only the RATIO of two estimates is used. -> um2 or None"""
        B, keep = self.T.blocks, {}
        key = json.dumps([sorted((b, v["w"], v["h"]) for b, v in B.items()), sorted((sizes or {}).items())], default=str)
        memo = self.__dict__.setdefault("_pack_memo", {})
        if key in memo:
            return memo[key]
        for b, v in B.items():
            if sizes and v["template"] in sizes:
                keep[b] = (v["w"], v["h"], v.get("pockets"))
                v["w"], v["h"], v["pockets"] = float(sizes[v["template"]][0]), float(sizes[v["template"]][1]), []
        try:
            props = self.T.pack(limit=3)
            memo[key] = min(c["estimated_area_um2"] for c in props) if props else None
        except Exception:
            memo[key] = None
        finally:
            for b, (w, h, pk) in keep.items():
                B[b]["w"], B[b]["h"], B[b]["pockets"] = w, h, pk
        return memo[key]

    def _layout_gain(self, k, size):
        """What the whole layout is estimated to gain when block layout `k` has the outline `size`: (percent change of the packed
        area, negative = smaller; estimate now; estimate then), or (None, None, None)."""
        try:
            now, then = self._pack_estimate(), self._pack_estimate({k: [size[0], size[1]]})
            if not now or not then:
                return None, None, None
            return round(100.0 * (then / now - 1.0), 1), now, then
        except Exception:
            return None, None, None

    def _with_layout_gain(self, k, rows, most=6):
        """block_shapes rows with the estimated effect on the whole layout (the first `most` rows: each costs one packing)."""
        t0 = time.time()
        for i, r in enumerate(rows):
            if i >= most or time.time() - t0 > float(os.environ.get("OLA_GAIN_SECONDS", "240")):
                break
            g, _, _ = self._layout_gain(k, r["estimated_size_um"])
            if g is not None:
                r["layout_area_change_pct_estimate"] = g
        goal = getattr(self, "_area_goal", None)
        note = ("layout_area_change_pct_estimate: all blocks packed again with this block in that size, against the same packing with "
                "the size it has now (no routing; negative = the layout gets smaller)")
        if goal:
            note += (f". THIS round keeps a new layout only if it is at least {goal['min_gain_pct']} % smaller than the "
                     f"{goal['area_um2']:,.0f} um2 it has: an option that estimates less than that is not worth a reshape")
        return note

    def _reshape_worth(self, k, size, force):
        """In a round whose goal is a smaller layout: refuse a reshape whose estimated gain for the whole layout is below half of
        what the round needs (EngineError with the numbers). Elsewhere, and with force, nothing."""
        goal = getattr(self, "_area_goal", None)
        if not goal or force:
            return None
        g, now, then = self._layout_gain(k, size)
        if g is None:
            return None
        need = goal["min_gain_pct"]
        if -g < 0.5 * need:
            sec = (self.block_results.get(k) or {}).get("seconds")
            raise EngineError(
                f"not worth it: with block {k} in {size[0]} x {size[1]} um the whole layout is estimated to change by {g:+.1f} % "
                f"(all blocks packed again: {now:,.0f} -> {then:,.0f} um2, no routing), and this round keeps a new layout only if it "
                f"is at least {need} % smaller." + (f" The last layout and measurement of this block took {sec / 60:.0f} min." if sec else "")
                + " Look for the block whose other shape frees a row or a column (block_shapes of the large resistor / capacitor "
                  "blocks: `layout_area_change_pct_estimate`), or change the arrangement. force=true does it anyway.")
        return g

    def t_block_shapes(self, block, target_w=None, target_h=None):
        k = self._template_of(block)
        if k in self.apr:
            v = next(v for v in self.T.blocks.values() if v["template"] == k)
            opts = self._apr_shapes(k)
            if target_w or target_h:
                opts.sort(key=lambda o: (abs(o["estimated_size_um"][0] - float(target_w)) / float(target_w) if target_w else 0.0) +
                                        (abs(o["estimated_size_um"][1] - float(target_h)) / float(target_h) if target_h else 0.0))
            self.__dict__.setdefault("_apr_opts", {})[k] = opts
            rows_ = [{"option": i + 1, "estimated_size_um": o["estimated_size_um"], "estimated_area_um2": o["estimated_area_um2"],
                      "area_change_pct": round(100 * (o["estimated_area_um2"] / (v["w"] * v["h"]) - 1), 1)} for i, o in enumerate(opts)]
            gain_note = self._with_layout_gain(k, rows_)
            return {"block_layout": k, "kind": "synthesized standard-cell block: its cells can be placed in almost any outline",
                    "size_now_um": [v["w"], v["h"]], "area_now_um2": round(v["w"] * v["h"], 1),
                    "options": rows_, "effect_on_the_whole_layout": gain_note,
                    "how": "reshape_block(block, option): placed and routed again in that outline by the tools (no team needed, a few minutes); "
                           "kept only if DRC and LVS are clean"}
        opts = self._shape_options(k)
        v = next(v for v in self.T.blocks.values() if v["template"] == k)
        area = v["w"] * v["h"]
        order = list(range(len(opts)))
        if (target_w or target_h) and opts:
            # the smallest shapes first (within a tenth of the smallest area), among them the best fit to the target; then the others by fit
            fit = lambda o: (abs(o["estimated_size_um"][0] - float(target_w)) / float(target_w) if target_w else 0.0) + \
                            (abs(o["estimated_size_um"][1] - float(target_h)) / float(target_h) if target_h else 0.0)
            amin = min(o["estimated_area_um2"] for o in opts)
            order.sort(key=lambda i: (opts[i]["estimated_area_um2"] > 1.1 * amin + 0.03 * area, fit(opts[i])))
        rows = [{"option": i + 1, "estimated_size_um": opts[i]["estimated_size_um"], "estimated_area_um2": opts[i]["estimated_area_um2"],
                 "area_change_pct": round(100 * (opts[i]["estimated_area_um2"] / area - 1), 1), "components": opts[i]["arrangement"],
                 "shape_changes": opts[i]["shapes"] or "none (only the arrangement of its components)"} for i in order]
        gain_note = self._with_layout_gain(k, rows)
        return {"block_layout": k, "instances": sorted(b for b, x in self.T.blocks.items() if x["template"] == k), "size_now_um": [v["w"], v["h"]],
                "area_now_um2": round(area, 1), "options": rows, "effect_on_the_whole_layout": gain_note,
                "sorted_by": "the smallest shapes first, among them the best fit to the target size" if (target_w or target_h) else "area, smallest first",
                **({} if rows else {"note": "this block has no other shape that is not larger than the one it has: keep it"}),
                "reshapes_left_for_this_block": max(0, int(self.cfg.get("reshape_per_block", 2)) - self.__dict__.setdefault("_reshaped", {}).get(k, 0)),
                "how": "reshape_block(block, option=<number>) has the block laid out again in that shape (its own team routes and signs it off; "
                       "minutes). The sizes are estimates; the real size is in its answer. Take the smallest shape that suits the place: the "
                       "area a block gives up is area the outline can lose. After a reshape the list is numbered anew: call block_shapes again."}

    def t_reshape_block(self, block, option, force=False):
        k = self._template_of(block)
        if k in self.apr:
            opts = self.__dict__.get("_apr_opts", {}).get(k) or self._apr_shapes(k)
            if not 1 <= int(option) <= len(opts):
                raise EngineError(f"option must be between 1 and {len(opts)} (block_shapes('{block}') lists them)")
            done = self.__dict__.setdefault("_reshaped", {})
            if done.get(k, 0) >= int(self.cfg.get("reshape_per_block", 2)):
                raise EngineError(f"block {k} was reshaped {done[k]} times in this run already: go on with the shape it has")
            v = next(v for v in self.T.blocks.values() if v["template"] == k)
            self._reshape_worth(k, opts[int(option) - 1]["estimated_size_um"], force)
            before, t0 = [v["w"], v["h"]], time.time()
            got, why = self._apr_reshape(k, opts[int(option) - 1]["size"])
            if got and getattr(self.T, "rows", None):             # the new outline with its pins where the nets go
                pass
            done[k] = done.get(k, 0) + 1
            if not got:
                return {"block_layout": k, "reshaped": False, "why": why, "size_um": before, "seconds": round(time.time() - t0, 1)}
            macro, state = got
            f = os.path.join(self.run_dir, "blocks", k, "layout_state.json")
            shutil.copy(f, os.path.join(self.run_dir, "blocks", k, f"layout_state_before_reshape_{done[k]}.json"))
            json.dump(state, open(f, "w"))
            self.apr[k]["macro"] = macro
            self._save_apr()
            rows, gap = (copy.deepcopy(self.T.rows), self.T.gap) if getattr(self.T, "rows", None) else (None, None)
            self._load_top()
            self.tried = []
            v2 = next(v for v in self.T.blocks.values() if v["template"] == k)
            self.block_results.setdefault(k, {}).setdefault("reshapes", []).append(
                {"what": "placed and routed again in another outline", "size_before_um": before, "size_after_um": [v2["w"], v2["h"]], "clean": True,
                 "taken": True, "seconds": round(time.time() - t0, 1), "tokens": 0})
            out = {"block_layout": k, "reshaped": True, "size_before_um": before, "size_after_um": [v2["w"], v2["h"]],
                   "area_change_pct": round(100 * (v2["w"] * v2["h"] / (before[0] * before[1]) - 1), 1), "seconds": round(time.time() - t0, 1)}
            if rows:
                try:
                    self.T.fit(rows, gap if gap is not None else A.GAP, self._mk_trial)
                    self._record_try("after reshape_block")
                    out["arrangement_fitted_again"] = {"placement": self.T.placement(), "metrics": self.T.metrics()}
                except Exception as e:
                    out["note"] = f"the arrangement that was in place does not fit the new size ({str(e)[:160]}): pack_blocks or arrange_blocks again"
            else:
                out["note"] = "no arrangement is in place yet: pack_blocks or arrange_blocks"
            return out
        opts = self._shape_options(k)
        if not 1 <= int(option) <= len(opts):
            raise EngineError(f"option must be between 1 and {len(opts)} (block_shapes('{block}') lists them)")
        done = self.__dict__.setdefault("_reshaped", {})
        if done.get(k, 0) >= int(self.cfg.get("reshape_per_block", 2)):
            raise EngineError(f"block {k} was reshaped {done[k]} times in this run already: go on with the shape it has")
        o = opts[int(option) - 1]
        self._reshape_worth(k, o["estimated_size_um"], force)
        sp, d = self.specs[k], self._block_design(self.specs[k])
        bdir = os.path.join(self.run_dir, "blocks", k)
        n = done.get(k, 0) + 1
        rd, placed = os.path.join(bdir, f"reshape_{n}"), os.path.join(bdir, f"reshape_{n}_start")
        for x in (rd, placed):
            shutil.rmtree(x, ignore_errors=True)
        os.makedirs(os.path.join(placed, "snapshots"))
        f = os.path.join(bdir, "layout_state.json")
        s0 = json.load(open(f))
        st = {**copy.deepcopy(s0), "wires": [], "vias": [], "pins": [], "stage": "placement"}
        for x in ("strap_n", "strap_nb"):
            st.pop(x, None)
        for cn, rows in o["_rows"].items():
            st["components"][cn]["rows"] = [list(r) for r in rows]
            st["components"][cn]["box"], st["components"][cn]["offset"] = dict(o["_boxes"][cn]), None
        json.dump(st, open(os.path.join(placed, "snapshots", "000_routing_all_r1_start.json"), "w"), indent=1)
        # the stage records the new run takes over: those of the attempt that made the block, else what is known from its layout
        stages = {}
        try:
            src = self._placed_dir(self.block_results.get(k) or {})
            if src:
                stages = json.load(open(os.path.join(src, "run_record.json"))).get("stages") or {}
        except Exception:
            stages = {}
        note = "taken over from the block layout that was reshaped"
        json.dump({"stages": {"analysis": stages.get("analysis") or {"submitted": True, "rejections": 0, "remaining_errors": [], "analysis": st.get("analysis"), "note": note},
                              "floorplan": stages.get("floorplan") or {"passed": True, "n_rounds": 0, "rounds": [], "remaining_issues": [], "note": note},
                              "placement": stages.get("placement") or {"passed": True, "n_rounds": 0, "components": {}, "note": note}}},
                  open(os.path.join(placed, "run_record.json"), "w"), indent=1, default=str)
        v = next(v for v in self.T.blocks.values() if v["template"] == k)
        before = [v["w"], v["h"]]
        text = (f"## Why this block is laid out again\n\nThe top-level floorplan of {self.name} asked for another SHAPE of this block: about "
                f"{o['estimated_size_um'][0]} x {o['estimated_size_um'][1]} um instead of {before[0]} x {before[1]} um, so that it fills the room it has there. "
                f"The components are already in that shape and place ({o['arrangement']}; shape changes: {o['shapes'] or 'none'}). Keep this shape: route the "
                "block, every pin on a met3 column over its full height, and finish. Do not reshape or regroup the components.\n")
        bases = self.cfg["api_bases"]
        cfg = {**self.cfg["block_cfg"], "thinking": self.cfg["thinking"], "api_base": bases[0], "compaction_rounds": 0, "routing_move_rounds": 1,
               "time_limit_s": self.cfg.get("block_time_limit_s"), "model_free_fallback": bool(self.cfg.get("model_free_fallback")),
               "ticket": {"text": text, "stages": ("routing",)}}
        done[k] = n
        t0 = time.time()
        self.log.event("block_reshape", block=k, option=int(option), target=o["estimated_size_um"], shapes=o["shapes"], arrangement=o["arrangement"])
        self.log.md(f"\n- top floorplan: block `{k}` laid out again in another shape ({before[0]} x {before[1]} -> about {o['estimated_size_um'][0]} x "
                    f"{o['estimated_size_um'][1]} um; {o['arrangement']}; {o['shapes'] or 'no shape change'})")
        att = {"run_dir": os.path.relpath(rd, self.run_dir), "what": "reshaped for the top floorplan", "option": {x: o[x] for x in ("shapes", "arrangement", "estimated_size_um")},
               "size_before_um": before}
        try:
            state, clean, pins_ok, rec = (getattr(self, "block_runner", None) or self._agent_block_run)(sp, d, rd, cfg, placed)
            att.update(clean=clean, pins_reachable=pins_ok, seconds=rec.get("wall_clock_s"), tokens=(rec.get("stats") or {}).get("tokens_total"))
        except Exception as e:
            state, clean, pins_ok = None, False, False
            att["error"] = repr(e)[:300]
        att["seconds"] = att.get("seconds") or round(time.time() - t0, 1)
        res = self.block_results.setdefault(k, {})
        res.setdefault("reshapes", []).append(att)
        if not (clean and pins_ok and state):
            att["taken"] = False
            self.log.md(f"  - result: not clean or a pin without its column ({json.dumps({x: att.get(x) for x in ('clean', 'pins_reachable', 'error')})}): the block stays as it was")
            return {"block_layout": k, "reshaped": False, "why": "the new layout was not DRC- and LVS-clean with every pin on a full-height column"
                    + (f" ({att['error']})" if att.get("error") else ""), "size_um": before, "seconds": att["seconds"],
                    "note": "the block is as it was; another option of block_shapes may route, or keep its shape"}
        shutil.copy(f, os.path.join(bdir, f"layout_state_before_reshape_{n}.json"))
        json.dump(state, open(f, "w"))
        rows, gap = (copy.deepcopy(self.T.rows), self.T.gap) if getattr(self.T, "rows", None) else (None, None)
        self._load_top()
        self.tried = []                                          # the arrangements tried so far were measured with the old size
        v2 = next(v for v in self.T.blocks.values() if v["template"] == k)
        att.update(taken=True, size_after_um=[v2["w"], v2["h"]])
        res["built_by"] = f"agents (reshaped for the top floorplan: {o['arrangement']}; {o['shapes'] or 'no shape change'})"
        res.setdefault("attempts", []).append({"run_dir": att["run_dir"], "clean": True, "pins_reachable": True, "what": att["what"],
                                               "seconds": att.get("seconds"), "tokens": att.get("tokens")})
        self.log.md(f"  - result: clean, {before[0]} x {before[1]} -> {v2['w']} x {v2['h']} um: the new layout replaces the block")
        out = {"block_layout": k, "reshaped": True, "size_before_um": before, "size_after_um": [v2["w"], v2["h"]],
               "area_change_pct": round(100 * (v2["w"] * v2["h"] / (before[0] * before[1]) - 1), 1), "seconds": att["seconds"]}
        if rows:
            try:
                self.T.fit(rows, gap if gap is not None else A.GAP, self._mk_trial)
                self._record_try("after reshape_block")
                out["arrangement_fitted_again"] = {"placement": self.T.placement(), "metrics": self.T.metrics()}
            except Exception as e:
                out["note"] = f"the arrangement that was in place does not fit the new size ({str(e)[:160]}): pack_blocks or arrange_blocks again"
        else:
            out["note"] = "no arrangement is in place yet: pack_blocks or arrange_blocks"
        return out

    def t_pack_blocks(self, order=None):
        if order is not None and (not isinstance(order, list) or any(not isinstance(b, str) for b in order)):
            raise EngineError("order is a list of block instance names")
        unk = [b for b in (order or []) if b not in self.T.blocks]
        if unk:
            raise EngineError(f"unknown blocks in order: {unk}. Blocks: {sorted(self.T.blocks)}")
        props, out, done = self.T.pack(order, limit=12), [], []
        plain = next((c for c in props if not c["nested"]), None)
        todo = ([plain] if plain else []) + [c for c in props if c["nested"]][:3]      # one without nesting, then nested ones until one routes
        t0, budget, routed_now = time.time(), float(os.environ.get("OLA_PACK_SECONDS", "1500")), []
        for c in todo:
            if done and time.time() - t0 > budget:               # a large design: one trial route takes many minutes. The proposals
                break                                            # not tried are listed; arrange_blocks tries any of them
            routed_now.append(c)
            e = self._tried_before(c["rows"], A.GAP)             # a proposal that was trial-routed before is not routed again
            if not e:
                self.T.fit(c["rows"], A.GAP, self._mk_trial)
                e = self._record_try("pack_blocks")
            done.append(e)
            out.append({**self._show(e), "bbox_um": e["bbox_um"], "largest_empty_areas": self.T.metrics()["largest_empty_areas"][:3]})
            if c["nested"] and not e["unrouted_nets"]:
                break
        props = [c for c in props if c not in routed_now][:2] + [None, None]
        good = [e for e in done if not e["unrouted_nets"]] or done
        best = min(good, key=lambda e: e["area_um2"])
        self._set_plan(best["plan"])
        return {"proposals_tried": out, "further_proposals_not_tried": [{k: c[k] for k in ("rows", "estimated_area_um2", "aspect_w_over_h", "estimated_wire_um")} for c in props if c],
                "in_place_now": best["rows"], "order_used": [b for row in self.T.flat_rows() for b in row],
                "note": "the order inside rows and stacks follows your order; to change one detail, copy `in_place_now`, edit it and call arrange_blocks"}

    def _noisy_sensitive(self):
        Tp, D = self.T, self.design
        noisy, quiet = set(), set()
        for b, v in Tp.blocks.items():
            sig = [n for n in v["pins"] if D.net_type(n) != "supply"]
            if v["template"] in self.apr or (sig and sum(D.net_type(n) == "clock" for n in sig) / len(sig) >= 0.5):
                noisy.add(b)                                  # a synthesized logic block switches with its data: always a noisy block
            elif any(D.nets[n].get("sensitive") for n in sig):
                quiet.add(b)
        return noisy, quiet

    def rules_top_floorplan(self, record=True):
        R, m = K.rules(), self.T.metrics()
        out = [K._r("TF-01", m["arranged"], {"arranged": m["arranged"]}, "every block placed", fix="arrange_blocks(rows=[[...], [...]])")]
        if not m["arranged"]:
            return out
        a = m["aspect_w_over_h"]
        out.append(K._r("TF-02", R["TF-02"]["min_aspect"] <= a <= R["TF-02"]["max_aspect"], {"aspect_w_over_h": a, "bbox_um": m["bbox_um"]},
                        f"{R['TF-02']['min_aspect']} .. {R['TF-02']['max_aspect']}",
                        fix="too wide: use more rows; too tall: fewer rows, or move tall blocks into one row"))
        # Compact means little EMPTY area. A design with many nets between many blocks needs area for the wires: once the
        # channels are fitted to the tracks in use (the trial route), their area counts as used, with a higher limit.
        T3 = R["TF-03"]
        with_ch = m["share_of_outline_used_by_blocks_and_channels"] if m["channels_fitted_to_the_tracks_in_use"] else None
        out.append(K._r("TF-03", m["utilization"] >= T3["min_utilization"] or (with_ch is not None and with_ch >= T3["min_used_with_channels"]),
                        {"utilization": m["utilization"], "blocks_plus_fitted_routing_channels": with_ch, "area_um2": m["area_um2"],
                         "largest_empty_areas": m["largest_empty_areas"][:4]},
                        f"blocks >= {T3['min_utilization']} of the outline, or blocks + routing channels (fitted to the tracks in use) >= "
                        f"{T3['min_used_with_channels']}",
                        fix="pack_blocks(order=[...]) gives a compact start; then remove the largest empty areas: stack low blocks in sub-rows "
                            "beside a tall block (one string \"A B / C D\" in the row), make the sub-rows of a stack equally wide, fill short rows"))
        free = [w for w in m["largest_empty_areas"] if w["where"].startswith("free area") and w["area_um2"] >= R["TF-09"]["min_area_um2"]]
        out.append(K._r("TF-09", not free, {"unused_free_areas_inside_block_boxes": free, "nested_now": m["blocks_nested_inside_others"]},
                        f"no unused free area above {R['TF-09']['min_area_um2']} um2 in which a block would fit",
                        fix="nest the named blocks: write HOST(A B) in the row of the host; keep it only if the trial route still connects every "
                            "net and the outline got smaller"))
        tr = m.get("trial_route")
        if tr is not None:
            bad = sorted(set(tr["failed"] + tr["still_open_nets"]))
            out.append(K._r("TF-08", not bad, {"nets_the_trial_route_could_not_connect": bad, "routed_wire_um": tr["wire_um"]}, "0 nets",
                            fix="these nets have no free way between their blocks in this arrangement: put their blocks in the same sub-row, "
                                "in neighbouring sub-rows of one stack, or beside each other; then arrange_blocks again"))
        half = sum(m["bbox_um"])
        sens = m["sensitive_nets_estimated_um"]
        via = [n for n in m["nets_between_rows"] if n in sens]
        long_ = {n: v for n, v in sens.items() if v > R["TF-04"]["max_len_over_half_perimeter"] * half}
        out.append(K._r("TF-04", not via and not long_, {"sensitive_nets_between_rows": via, "too_long_um": long_, "limit_um": round(0.5 * half, 1)},
                        "no sensitive net between rows; each <= 0.5 x (W + H)",
                        fix="put the blocks that share the sensitive net next to each other in one row (get_blocks lists the shared nets)"))
        nb = self.T.net_blocks()
        multi = [n for n, bs in nb.items() if len(bs) > 1 and self.design.net_type(n) != "supply"]
        share = round(len([n for n in m["nets_between_rows"] if n in multi]) / max(len(multi), 1), 3)
        out.append(K._r("TF-05", share <= R["TF-05"]["max_spine_share"], {"share_of_signal_nets_between_rows": share,
                                                                         "nets": [n for n in m["nets_between_rows"] if n in multi]},
                        f"<= {R['TF-05']['max_spine_share']}", fix="blocks that follow each other in the signal flow go in the same row"))
        noisy, quiet = self._noisy_sensitive()
        adj = [[a_, b_] for a_, b_ in self.T.neighbours() if (a_ in noisy and b_ in quiet) or (a_ in quiet and b_ in noisy)]
        out.append(K._r("TF-06", not adj, {"noisy_next_to_sensitive": adj, "noisy_blocks": sorted(noisy), "blocks_with_sensitive_pins": sorted(quiet)},
                        "no noisy block within 5 um of a block with sensitive pins", fix="put another block between them, or move one to another row or stack"))
        if record:
            tried = getattr(self, "tried", [])
            amin, wmin = self._best_tried()
            T7 = R["TF-07"]
            wire = (m.get("trial_route") or {}).get("wire_um")
            a_ok = amin is None or m["area_um2"] <= T7["max_area_over_best"] * amin["area_um2"] + 1.0
            w_ok = wmin is None or wire is None or not wmin["wire_um"] or wire <= T7["max_wire_over_best"] * wmin["wire_um"] + 1.0
            out.append(K._r("TF-07", len(tried) >= T7["min_tried"] and a_ok and w_ok,
                            {"arrangements_tried": len(tried), "area_um2_now": m["area_um2"], "routed_wire_um_now": wire,
                             "smallest_area_tried": self._show(amin), "shortest_wire_among_the_compact_ones": self._show(wmin) if wmin is not amin else "the same"},
                            f">= {T7['min_tried']} arrangements tried; area now <= {T7['max_area_over_best']} x the smallest tried; routed wire <= "
                            f"{T7['max_wire_over_best']} x the shortest among the compact ones",
                            fix="arrange_blocks again with the rows of `shortest_wire_among_the_compact_ones` (it satisfies this rule), or try "
                                "further arrangements first (pack_blocks with another order; a block moved to another sub-row or stack)"))
        return out

    # ====================================================================== top routing tools
    def _top_wires(self, net=None):
        return [w for w in self.store.s["wires"] if not w.get("block") and (net is None or w["net"] == net)]

    def t_get_top_nets(self):
        Tp, D = self.T, self.design
        nb, pl = Tp.net_blocks(), Tp.placement()
        con = self.eng.connectivity()
        cls = lambda n: "sensitive" if D.nets[n].get("sensitive") else D.net_type(n)
        nets = {}
        for n in Tp.default_order():
            rows = sorted({pl[b]["row"] for b in nb[n]})
            nets[n] = {"class": cls(n), "blocks": nb[n], "rows": rows, "between_rows": len(rows) > 1, "is_pin": n in D.pins,
                       "matched_with": D.nets[n].get("matched_with"), "connected": con[n]["connected"],
                       "top_wires": len(self._top_wires(n))}
            if D.nets[n].get("designer_rule"):
                nets[n]["designer_rule"] = D.nets[n]["designer_rule"]
        return {"nets_between_blocks": nets, "default_order_lowest_track_first": Tp.default_order(),
                "channels": [{"id": c["id"], "where": (f"above row {c['row']}" if c["kind"] == "row" else
                                                        f"inside the stack in row {c['row']}, column {c['col']}"),
                              "y": [c["y0"], c["y1"]], "nets_with_a_track": c["nets"]} for c in Tp.channels if c["nets"]],
                "open_nets": sorted(n for n, v in con.items() if not v["connected"]),
                "pins_missing": [p for p in D.pins if p not in {q["net"] for q in self.store.s["pins"]}]}

    def t_route_top(self, order=None, nets=None, widths=None):
        self.store.checkpoint()
        try:
            rep = self.T.route(self.eng, nets=nets, order=order, widths=widths)
        except EngineError:
            self.store.rollback_last()
            raise
        self.store._undo.pop()
        self.store.commit({"tool": "route_top", "order": order, "nets": nets})
        if order:
            self.order_used = list(order)
        self.widths_used.update(widths or {})
        todo = sorted(set(f["net"] for f in rep["failed"]) | set(rep["still_open_nets"]))
        if todo and len(todo) <= A.PATH_MAX_NETS:              # what no track scheme could route: the last-resort path router,
            try:                                              # checked by Magic, nets with a new error taken back
                self.tb.stage, self.tb.top_level = "routing", True
                r2 = self.tb.complete_routing(nets=todo, seconds=A.PATH_SECONDS)
                done = {c["net"] for c in r2.get("closed", []) if c.get("connected")}
                rep["closed_by_the_path_router"] = sorted(done)
                rep["failed"] = [f for f in rep["failed"] if f["net"] not in done]
                con = self.eng.connectivity()
                rep["still_open_nets"] = sorted(n for n, v in con.items() if not v["connected"])
                rep["pins_missing"] = [p for p in self.design.pins if p not in {q["net"] for q in self.store.s["pins"]}]
                if r2.get("taken_back_for_drc"):
                    rep["path_router_taken_back_for_drc"] = r2["taken_back_for_drc"]
            except Exception as e:
                rep["path_router_error"] = repr(e)[:200]
        return rep

    def t_clear_top_routes(self, net=None):
        s = self.store.s
        n0 = len(s["wires"]) + len(s["vias"])
        keep = lambda x: x.get("block") or (net is not None and x["net"] != net)
        s["wires"] = [w for w in s["wires"] if keep(w)]
        s["vias"] = [v for v in s["vias"] if keep(v)]
        s["pins"] = [p for p in s["pins"] if net is not None and p["net"] != net]
        self.store.version += 1
        self.store.commit({"tool": "clear_top_routes", "net": net})
        return {"removed": n0 - len(s["wires"]) - len(s["vias"]), "open_nets": sorted(n for n, v in self.eng.connectivity().items() if not v["connected"])}

    def _trunks(self):
        """Per channel: the met4 trunks drawn at the top level, bottom to top: [(y, net, width)]."""
        out = []
        for ch in self.T.channels:
            tr = []
            for w in self._top_wires():
                r = w["rect"]
                if (w["layer"] == "met4" and (r[2] - r[0]) > (r[3] - r[1]) and ch["y0"] - 0.6 <= (r[1] + r[3]) / 2 <= ch["y1"] + 0.6
                        and ch["x0"] - 1.5 <= (r[0] + r[2]) / 2 <= ch["x1"] + 1.5):
                    tr.append((round((r[1] + r[3]) / 2, 3), w["net"], round(r[3] - r[1], 3)))
            out.append(sorted(set(tr)))
        return out

    def _top_lengths(self):
        ln = {}
        for w in self._top_wires():
            r = w["rect"]
            ln[w["net"]] = round(ln.get(w["net"], 0.0) + max(r[2] - r[0], r[3] - r[1]), 2)
        return ln

    def rules_top_routing(self):
        R, D, eng = K.rules(), self.design, self.eng
        con = eng.connectivity()
        opens = {n: len(v["islands"]) for n, v in con.items() if not v["connected"]}
        shorts = self.tb.cached("shorts", eng.shorts)
        out = [K._r("TR-01", not opens and not shorts, {"open_nets_islands": dict(list(opens.items())[:12]), "n_open": len(opens), "shorts": shorts[:4]},
                    "0 open nets, 0 shorts", fix="route_top(nets=[...]) for open nets between blocks; get_net_info(net) shows the islands")]
        lvs = self.tb.cached("lvs", eng.lvs) if not opens else {"match": False, "result": "not run: nets are still open"}
        out.append(K._r("TR-02", bool(lvs.get("match")), {k: lvs.get(k) for k in ("result", "devices_layout_vs_schematic", "nets_layout_vs_schematic",
                                                                                 "netgen_messages", "unlabelled_pins") if lvs.get(k)},
                        "circuits match uniquely", fix="fix open nets and missing pins first, then run_lvs"))
        drc = self.tb.cached(("drc", "all"), lambda: eng.drc_magic("all"))
        out.append(K._r("TR-03", drc["count"] == 0, {"violations": drc["count"], "first": [{k: v[k] for k in ("rule_id", "rule_text", "layer", "locations_um")}
                                                                                         for v in drc["violations"][:4]]}, "0",
                        fix="the wire at the reported location breaks the rule: delete_route it (get_net_info gives the route ids) and route again"))
        miss = [p for p in D.pins if p not in {q["net"] for q in self.store.s["pins"]}]
        out.append(K._r("TR-04", not miss, {"unlabelled_pins": miss}, "0", fix="route_top(nets=[pin net]) labels the pin; or add_pin on a wire of it"))
        trunks = self._trunks()
        thin = sorted({(n, w) for ch in trunks for _, n, w in ch if D.net_type(n) == "supply" and w < R["TR-05"]["min_width_um"] - 1e-6})
        out.append(K._r("TR-05", not thin, {"thin_supply_trunks": thin}, f">= {R['TR-05']['min_width_um']} um",
                        fix="clear_top_routes(net) and route_top(nets=[net], widths={net: 1.0})"))
        cls = lambda n: "sensitive" if D.nets[n].get("sensitive") else D.net_type(n)
        adj = [[a[1], b[1]] for ch in trunks for a, b in zip(ch, ch[1:]) if {cls(a[1]), cls(b[1])} == {"sensitive", "clock"}]
        out.append(K._r("TR-06", not adj, {"sensitive_next_to_clock": adj, "tracks_bottom_to_top": [[f"{n} ({cls(n)})" for _, n, _ in ch] for ch in trunks]},
                        "0 adjacent (sensitive, clock) track pairs",
                        fix="clear_top_routes() and route_top(order=[...]) with a supply or bias net between the sensitive nets and the clocks"))
        cdiff = {}
        if not opens and lvs.get("match") and D.matched_net_pairs():       # the real test of matched nets: extracted capacitance
            ex = self.tb.extraction(False)
            cp = [p for p in ex.get("matched_nets", [])]
            cdiff = {tuple(p["nets"]): p["diff_pct"] for p in cp}
            Tc = R["TR-11"]["max_c_diff_pct"]
            out.append(K._r("TR-11", all(p["diff_pct"] <= Tc for p in cp), cp, f"<= {Tc} %",
                            fix="match_length(a, b) first; if the lengths are equal and the capacitances are not, match_capacitance(a, b); a pair "
                                "that is far apart was routed two different ways: clear_top_routes of both, route_top(nets=[a, b])"))
        ln = self._top_lengths()
        pairs = []
        for a, b in D.matched_net_pairs():
            if a in ln and b in ln:
                pairs.append({"nets": [a, b], "length_um": [ln[a], ln[b]], "diff_pct": round(abs(ln[a] - ln[b]) / max(ln[a], ln[b], 1e-9) * 100, 1)})
        Tm = R["TR-07"]["max_length_diff_pct"]
        for p in pairs:                                           # equal length stands in for equal capacitance: where the extracted
            p["extracted_C_diff_pct"] = cdiff.get(tuple(p["nets"]))   # capacitance agrees, a trimming stub may make the lengths unequal
        c_ok = lambda p: p["extracted_C_diff_pct"] is not None and p["extracted_C_diff_pct"] <= R["TR-11"]["max_c_diff_pct"]
        out.append(K._r("TR-07", all(p["diff_pct"] <= Tm or c_ok(p) for p in pairs), pairs or "no matched pair is routed between blocks",
                        f"<= {Tm} %, or extracted capacitance within the TR-11 limit",
                        fix="give the two nets neighbouring tracks (next to each other in the order); a remaining difference comes from the block positions"))
        over = [{"net": w["net"], "layer": w["layer"], "rect": w["rect"]} for w in self._top_wires() if eng.over_keepout(w["rect"])]
        out.append(K._r("TR-09", not over, {"top_wires_over_matched_devices": over[:6], "n": len(over)}, "0",
                        fix="clear_top_routes(net) and route_top(nets=[net]) again; the router keeps off matched devices by itself"))
        tot = self._top_lengths()
        out.append({"id": "TR-10", "severity": "info", "status": "INFO", "rule": "wire length between blocks (reported)",
                    "measured": {"total_um": round(sum(tot.values()), 1), "longest_nets_um": dict(sorted(tot.items(), key=lambda kv: -kv[1])[:8])},
                    "threshold": "reported"})
        idx = {"sensitive": [], "clock": []}
        for ch in trunks:
            for i, (_, n, _) in enumerate(ch):
                if cls(n) in idx:
                    idx[cls(n)].append(i / max(len(ch) - 1, 1))
        mean = {k: round(sum(v) / len(v), 3) for k, v in idx.items() if v}
        out.append(K._r("TR-08", not ("sensitive" in mean and "clock" in mean) or mean["sensitive"] <= mean["clock"], {"mean_track_position_0_bottom_1_top": mean},
                        "sensitive nets lower than clocks", fix="list the sensitive nets first in route_top(order=[...])"))
        if self.cfg.get("postsim_in_rules", True) and not opens and lvs.get("match") and not [r for r in out if r["status"] == "FAIL"]:
            try:                                           # only on a layout that is otherwise clean: it costs a simulation
                out += self.rules_post_route(self.post_sim(quick=self.stage != "verification"))
            except Exception as e:
                self.log.event("postsim_error", error=repr(e)[:300])
        return out

    # ====================================================================== post-route simulation
    def _net_home(self):
        """flat net -> the block instance(s) whose devices it touches."""
        home = {}
        for sp in self.specs.values():
            for ins in sp["instances"]:
                for f in set(ins["netmap"].values()):
                    home.setdefault(f, []).append(ins["name"])
        return home

    def post_sim(self, pex=None, rc=None, cwd=None, quick=False):
        """Schematic against the extracted layout under the PLL bench (pllsim.post_route). None when the design has no testbench.
        Without arguments: the layout as it is now, cached until it changes."""
        from . import hiersim as HS
        PS = HS.of(self.name)                               # the PLL bench or the ADC benches of the evaluation set
        if not self.cfg.get("postsim", True) or PS.testbench({"name": self.name}) is None or not PS.available():
            return None

        def run():
            ex = self.tb.extraction(False) if pex is None else None
            sim = PS.post_route(self.name, pex or ex["files"]["pex"], cwd or os.path.join(self.run_dir, "sim", f"v{self.store.version}"),
                                D=self.design, home=self._net_home(), rc=rc, sch=getattr(self, "_sim_sch", None), quick=quick)
            self._sim_sch = sim["views"]["sch"]            # the schematic never changes: simulated once per run
            return sim
        if pex is not None or self.tb is None:
            return run()
        if quick and ("postsim", self.store.version) in self.tb._cache:       # the full result of this very layout is already there
            return self.tb._cache[("postsim", self.store.version)]
        return self.tb.cached("postsim_quick" if quick else "postsim", run)

    def rules_post_route(self, sim):
        from . import hiersim as HS
        return HS.of(self.name).rules(sim)

    def t_score_layout(self):
        return self.tb.t_score_layout()

    def t_get_parasitics(self, net=None, resistance=False):
        return self.tb.t_get_parasitics(net, bool(resistance))

    def _images(self):
        """The pictures that came with the design. The top-level Design object exists only once the blocks are made; before that
        (the architecture stage) they are read from the design folder."""
        if self.design is not None:
            return self.design.images
        if getattr(self, "_images0", None) is None:
            try:
                self._images0 = Design(self.name).images
            except Exception:
                self._images0 = []
        return self._images0

    def t_view_schematic(self, cell=None):
        return TL.view_picture(self._images(), cell)

    def _with_diagram(self, stage, text):
        """The task of the architecture and top-floorplan stages with the pictures of the design's STRUCTURE attached (C.IMAGE_STAGES):
        the architecture drawing that came with the design, the main figure of its paper, and the block diagram drawn from the
        netlist hierarchy; whichever exist, at most three."""
        want = {"architecture": "analysis", "top_floorplan": "floorplan"}.get(stage)
        imgs = self._images()
        pick = [i for k_ in ("architecture", "paper_figure", "block_diagram") for i in [next((x for x in imgs if x["kind"] == k_), None)] if i]
        if not pick or want not in C.IMAGE_STAGES or not isinstance(text, str):
            return text
        note = "\n\n## Pictures of the structure that came with the design (attached)\n\n" + "\n".join(
            f"- **{i.get('title')}**. {i.get('how_to_read', '')}"
            + (f"\n  Boxes of the drawing and the block instances of the netlist they stand for: {json.dumps(i['boxes'])}" if i.get("boxes") else "")
            for i in pick) + (
            "\n\nUse them for the structure: which blocks there are, which nets join them, in what order the signal passes them and where the "
            "loops close. Blocks that follow each other in the signal flow, and the blocks of one loop, belong next to each other; the two "
            "halves of a differential path belong mirrored about one axis; what a drawing shows side by side on the signal path is a "
            "sound first order of the floorplan. The netlist stays authoritative for the connections. `view_schematic(cell)` shows the "
            "device-level sheet of one cell; `view_schematic` lists the further figures.")
        return [{"type": "text", "text": text + note}] + [{"type": "image_path", "path": i["path"]} for i in pick]

    def t_read_file(self, path, grep=None, start=1, lines=80):
        if path == "schematic":
            path = os.path.join(C.DESIGNS_DIR, self.name, "schematic.spice")
        elif not os.path.isabs(path) and path not in ("extracted", "extracted_rc"):
            path = os.path.join(self.run_dir, path)             # the top level may read the whole run folder, its blocks included
        self.tb.run_dir, keep = self.run_dir, self.tb.run_dir
        try:
            return self.tb.t_read_file(path, grep, start, lines)
        finally:
            self.tb.run_dir = keep

    def t_simulate(self):
        lvs = self.tb.cached("lvs", self.eng.lvs)
        if not lvs.get("match"):
            raise EngineError(f"simulate needs an LVS-clean layout first (LVS: {lvs.get('result')})")
        sim = self.post_sim()
        if sim is None:
            return {"available": False, "note": "no testbench for this design (or ngspice is not installed, or post-route simulation is switched off)"}
        short = lambda r: {k: v for k, v in r.items() if not k.endswith(("_lo_Hz", "_hi_Hz"))}
        return {"bench": sim["bench"], "schematic": short(sim["views"]["sch"]), "post_layout": short(sim["views"].get("pex", {})),
                "compare": sim["compare"].get("pex"), "most_wire_capacitance_fF": sim["most_wire_capacitance_fF"],
                "rules": [{k: r[k] for k in ("id", "status", "threshold")} for r in self.rules_post_route(sim)], "seconds": sim["seconds"]}

    # ====================================================================== shared tools
    def rule_results(self, stage):
        return {"architecture": self.rules_architecture, "top_floorplan": self.rules_top_floorplan, "top_routing": self.rules_top_routing}[stage]()

    def t_check_rules(self):
        res = self.rule_results(self.stage)
        return {"stage": self.stage, "summary": K.summarise(res), "results": res}

    def _pair_lengths(self):
        ln = self._top_lengths()
        return [{"nets": [a, b], "length_um": [ln[a], ln[b]], "diff_pct": round(abs(ln[a] - ln[b]) / max(ln[a], ln[b], 1e-9) * 100, 1)}
                for a, b in self.design.matched_net_pairs() if a in ln and b in ln]

    def _top_cost(self, stage):
        if stage == "top_floorplan":
            m = self.T.metrics()
            if not m.get("arranged"):
                return {"raw": {}, "losses": [{"what": "no arrangement yet", "how": "pack_blocks(order=[...])"}], "info": {}}
            tr = m.get("trial_route") or {}
            raw = {"area_um2": m["area_um2"], "wire_um": tr.get("wire_um") or m["estimated_wire_um_total"]}
            losses = [{"what": f"{w['where']}: {w['area_um2']} um2", "how": w["fix"]} for w in m["largest_empty_areas"][:4]]
            for n, v in list((tr.get("longest_nets_um") or {}).items())[:3]:
                losses.append({"what": f"net {n} is {v['um']} um long in the trial route; it joins {v['blocks']}",
                               "how": "make these blocks neighbours (side by side in one sub-row, or one above the other), then arrange_blocks again"})
            bad = sorted(set(tr.get("failed", []) + tr.get("still_open_nets", [])))
            if bad:
                losses.insert(0, {"what": f"the trial route could not connect {bad}", "how": "put their blocks in the same or neighbouring sub-rows"})
            return {"raw": raw, "losses": losses, "info": {"utilization": m["utilization"], "bbox_um": m["bbox_um"], "nested": m["blocks_nested_inside_others"]}}
        res = self.rule_results("top_routing")
        summ = K.summarise(res)
        ln, pairs = self._top_lengths(), self._pair_lengths()
        t11 = next((r for r in res if r["id"] == "TR-11"), None)
        cpairs = t11["measured"] if (t11 and isinstance(t11.get("measured"), list)) else []
        seen = {tuple(p["nets"]) for p in cpairs}                 # length counts only where the capacitance is not known
        raw = {"wire_um": round(sum(ln.values()), 1), "matched_length_diff_pct": round(sum(p["diff_pct"] for p in pairs if tuple(p["nets"]) not in seen), 1),
               "matched_C_diff_pct": round(sum(p["diff_pct"] for p in cpairs), 1), "soft_warnings": len(summ["soft_warnings"])}
        losses = [{"what": f"matched nets {p['nets']} are {p['length_um']} um long between blocks: {p['diff_pct']} % apart",
                   "how": f"match_length('{p['nets'][0]}', '{p['nets'][1]}'); if it refuses (too far apart): clear_top_routes of both and "
                          f"route_top(nets={p['nets']}) so both are routed the same way, then match_length"}
                  for p in sorted(pairs, key=lambda p: -p["diff_pct"]) if p["diff_pct"] > 2 and tuple(p["nets"]) not in seen][:4]
        losses = [{"what": f"matched nets {p['nets']} have {p['C_fF']} fF extracted: {p['diff_pct']} % apart",
                   "how": f"match_length('{p['nets'][0]}', '{p['nets'][1]}') if their lengths differ; then match_capacitance('{p['nets'][0]}', "
                          f"'{p['nets'][1]}'): it lengthens the lighter net until the capacitances agree"}
                  for p in sorted(cpairs, key=lambda p: -p["diff_pct"]) if p["diff_pct"] > 3][:4] + losses
        losses += [{"what": f"{r['id']} {r['rule']}: measured {json.dumps(r['measured'], default=str)[:160]}", "how": r.get("fix", "")}
                   for r in res if r["status"] == "WARN" and r["id"] not in ("TR-07", "TR-11")]
        losses += [{"what": f"net {n} is {v} um long between blocks, one of the three longest", "how": "clear_top_routes(net) and route_top(nets=[net]) "
                    "after the nets it competes with, or a hand-made shorter route"} for n, v in sorted(ln.items(), key=lambda kv: -kv[1])[:3]]
        return {"raw": raw, "losses": losses, "info": {"hard_failures": summ["hard_failures"], "matched_pairs": pairs}}

    def t_get_cost(self):
        c = self._top_cost(self.stage)
        base = getattr(self, "cost_base", {}).get(self.stage) or c["raw"]
        return {"stage": self.stage, "cost": RF.score(c["raw"], base, self.stage) if c["raw"] else None, "how_it_is_computed": RF.explain(self.stage),
                "parts": c["raw"], "parts_at_the_start": base, "largest_losses": c["losses"][:6], **c["info"]}

    def _refine(self, stage, save, restore):
        """Refinement rounds of a top-level stage: as Run.refine of the block flow. Kept only when no hard rule fails and the
        cost fell by 0.5 % or more; otherwise what `save` returned before the round is given to `restore`."""
        n = int((self.cfg.get("refine") or {}).get(stage, 0) or 0)
        out = {"budget": n, "rounds": [], "how": RF.explain(stage)}
        if n <= 0:
            return out
        self.stage = stage
        if K.summarise(self.rule_results(stage))["hard_failures"]:
            out["skipped"] = "hard rules fail: nothing to refine"
            return out
        base = dict(self._top_cost(stage)["raw"])
        self.cost_base = {**getattr(self, "cost_base", {}), stage: base}
        out["start"] = {"cost": RF.score(base, base, stage), "parts": base}
        steps = int(self.cfg.get("refine_steps") or max(12, self.cfg["steps"][stage] // 2))
        misses = 0
        for k in range(1, n + 1):
            snap = save()
            cb = self._top_cost(stage)
            before = RF.score(cb["raw"], base, stage)
            t0 = time.time()
            self.log.md(f"\n\n## Refinement {stage} round {k} of {n}: cost {before}\n")
            try:
                ep, _ = run_episode(self.worker, self.log, self, W_, stage, f"refine{k}", PR.worker_system(stage, refine=True, design=self.design) + HIER_ENGINE,
                                    PR.refine_task(self.name, stage, k, n, before, cb, RF.explain(stage), top=True), _tools(W_, stage) + [PR.FINISH],
                                    {"finish_stage": lambda a: (True, {"ok": True, "accepted": True, "note": "the harness now measures the cost"})},
                                    max_steps=steps)
            except Exception as e:
                self.log.event("worker_error", stage=stage, error=repr(e), traceback=__import__("traceback").format_exc()[-1500:])
                ep = {"steps": 0, "ended": f"error: {e!r}"}
            summ = K.summarise(self.rule_results(stage))
            ca = self._top_cost(stage)
            after = RF.score(ca["raw"], base, stage) if ca["raw"] else 1e9
            keep = not summ["hard_failures"] and before > 0 and after <= before * (1 - RF.MIN_GAIN)
            if not keep:
                restore(snap)
            out["rounds"].append({"round": k, "cost_before": before, "cost_after": after, "parts_before": cb["raw"], "parts_after": ca["raw"],
                                  "hard_failures_after": summ["hard_failures"], "kept": keep, "worker_steps": ep.get("steps"),
                                  "worker_ended": ep.get("ended"), "seconds": round(time.time() - t0, 1)})
            self.log.event("refine", stage=stage, round=k, cost_before=before, cost_after=after, kept=keep)
            self.log.md(f"\n**REFINEMENT {stage} round {k}: cost {before} -> {after}: {'kept' if keep else 'put back'}**\n")
            misses = 0 if keep else misses + 1
            if misses >= int(self.cfg.get("refine_patience", 1)):
                break
        cf = self._top_cost(stage)
        out["end"] = {"cost": RF.score(cf["raw"], base, stage), "parts": cf["raw"]}
        out["kept_rounds"] = sum(1 for r in out["rounds"] if r["kept"])
        self.record["stages"][stage]["refinement"] = out
        self.save_record()
        return out

    def t_get_metrics(self):
        if self.stage == "top_floorplan":
            return {"metrics": self.T.metrics()}
        bb = self.eng.layout_bbox()
        con = self.eng.connectivity()
        return {"metrics": {"bbox_um": [round(bb[2] - bb[0], 2), round(bb[3] - bb[1], 2)], "area_um2": round((bb[2] - bb[0]) * (bb[3] - bb[1]), 1),
                            "open_nets": sorted(n for n, v in con.items() if not v["connected"]),
                            "top_wire_length_um_by_net": dict(sorted(self._top_lengths().items(), key=lambda kv: -kv[1])[:25]),
                            "matched_net_pairs": self._pair_lengths(),
                            "tracks_bottom_to_top_per_channel": [[n for _, n, _ in ch] for ch in self._trunks()],
                            "components": len(self.store.s["components"]), "wires": len(self.store.s["wires"])}}

    def t_render(self):
        self._img_n += 1
        os.makedirs(os.path.join(self.run_dir, "images"), exist_ok=True)
        path = os.path.join(self.run_dir, "images", f"{self._img_n:03d}_{self.stage}.png")
        if self.stage == "top_floorplan":
            render_blocks(self.T, self.design, path, self._noisy_sensitive())
            return {"image": path, "note": "block floorplan: one rectangle per block (red outline = noisy, blue = has sensitive pins), grey bands = "
                                           "routing channels (as high as their tracks), white = empty area, axes in um"}
        self.eng.render_gds(path, "all")
        return {"image": path, "note": "real layout of the whole design"}

    # ====================================================================== review loop
    def _review(self, stage, rnd, worker_summary, summ, task):
        ids = set(PR.rule_ids(stage))
        st = {"rejected": 0}
        mark = len(self.calls)

        def submit(args):
            v = str(args.get("verdict", "")).upper()
            issues = args.get("issues") or []
            errs = []
            if v not in ("PASS", "FAIL"):
                errs.append("verdict must be PASS or FAIL")
            for i, it in enumerate(issues):
                if it.get("rule_id") not in ids:
                    errs.append(f"issue {i + 1}: rule_id '{it.get('rule_id')}' is not a principle of this stage. Allowed: {sorted(ids)}")
            if not any(c["role"] == R_ and c["tool"] == "check_rules" for c in self.calls[mark:]):
                errs.append("you have not measured anything: call check_rules first")
            if v == "PASS" and summ["hard_failures"]:
                errs.append(f"hard rules fail: {summ['hard_failures']}; the verdict cannot be PASS")
            if v == "FAIL" and not summ["hard_failures"] and not any(it.get("severity") == "major" for it in issues):
                errs.append("a FAIL verdict needs a major issue; every hard rule passes here. Mark a finding major and say why, or the verdict is PASS")
            if v == "PASS" and any(it.get("severity") == "major" for it in issues):
                errs.append("a PASS verdict cannot contain major issues")
            if errs and st["rejected"] < 2:
                st["rejected"] += 1
                return False, {"ok": False, "accepted": False, "errors": errs}
            return True, {"ok": True, "accepted": True, "format_errors": errs}
        out, _ = run_episode(self.reviewer, self.log, self, R_, stage, f"r{rnd}", PR.reviewer_system(stage, design=self.design) + HIER_ENGINE, self._with_diagram(stage, task),
                             _tools(R_, stage) + [PR.SUBMIT_REVIEW], {"submit_review": submit}, max_steps=self.cfg["steps"]["review"])
        rv = out["final"] or {"verdict": "FAIL", "summary": "the reviewer did not submit a verdict within its step budget", "issues": []}
        rv["verdict"] = str(rv.get("verdict", "FAIL")).upper()
        rv["issues"] = [it for it in (rv.get("issues") or []) if it.get("rule_id") in ids]
        self.log.event("review", stage=stage, round=rnd, verdict=rv["verdict"], issues=len(rv["issues"]))
        self.log.md(f"\n**REVIEW {stage} round {rnd}: {rv['verdict']}** - {rv.get('summary', '')}\n")
        return rv

    def _track_top(self, name, args, res, mutates):
        """Top-level routing: the same guard as in a cell (tools.Toolbox): the best state of the episode is remembered, and
        clearing the same net again and again is named and then ends the episode."""
        if self.stage != "top_routing" or not mutates or not isinstance(res, dict) or not res.get("ok"):
            return
        try:
            self.tb.stage = "routing"
            self.tb._track_routing("clear_routes" if name == "clear_top_routes" else name, args, res)
            if self.tb.no_progress:
                self.no_progress, self.tb.no_progress = self.tb.no_progress, None
        except Exception as e:
            self.log.event("track_routing_error", error=repr(e)[:200])

    def _loop(self, stage, task_fn, review_task, save, restore, final=("finish_stage", PR.FINISH), sig=None):
        """`sig()`: a signature of what the stage has made so far (None: not known). A round after which it is one that was
        reviewed before, or after which the same hard rules fail with the same measured values, ends the stage without a second
        review (cfg["stop_unchanged"], as in workflow.Run.loop)."""
        self.stage = stage
        self.log.event("stage", stage=stage)
        self.log.md(f"\n\n# Stage: {stage}\n")
        rounds, feedback, best, stalled = [], None, None, 0
        seen, fail_before, ended_by, seen_last = {}, None, None, None
        t0 = time.time()
        for rnd in range(1, self.cfg["max_rounds"] + 1):
            self.no_progress = None
            if stage == "top_routing":
                self.tb.stage = "routing"
                self.tb.new_routing_episode()

            def finish(args):
                summ = K.summarise(self.rule_results(stage))
                if summ["hard_failures"]:
                    return False, {"ok": False, "accepted": False, "error": f"hard rules still fail: {summ['hard_failures']}. check_rules shows the "
                                                                              "measured values and the fix for each."}
                return True, {"ok": True, "accepted": True, "soft_warnings": summ["soft_warnings"]}
            try:
                out, _ = run_episode(self.worker, self.log, self, W_, stage, f"r{rnd}", PR.worker_system(stage, final[0], design=self.design) + HIER_ENGINE,
                                     self._with_diagram(stage, task_fn(feedback, rnd)),
                                     [t_ for t_ in _tools(W_, stage) if not getattr(self, "_only_tools", None) or t_["function"]["name"] in self._only_tools] + [final[1]],
                                     {final[0]: finish}, max_steps=self.cfg["steps"][stage])
            except Exception as e:
                self.log.event("worker_error", stage=stage, error=repr(e), traceback=__import__("traceback").format_exc()[-1500:])
                out = {"final": None, "steps": 0, "ended": f"error: {e!r}"}
            if stage == "top_routing" and out.get("ended") != final[0]:        # step limit or circles: not worse than the episode's best
                self.tb.stage = "routing"
                back = self.tb.restore_best_routing()
                if back:
                    self.log.event("routing_restored_to_best", round=rnd, **back)
                    out["restored_to_best"] = back
            if stage == "top_routing":                             # as at a cell's routing gate: what the engine can finish is finished
                self._complete_top()
            res = self.rule_results(stage)
            summ = K.summarise(res)
            snap = save()
            key = self._round_key(stage, summ)
            stalled = 0 if (best is None or key < best[0]) else stalled + 1
            if best is None or key < best[0]:
                best = (key, snap, rnd)
            try:
                now_sig = sig() if sig else None
            except Exception:
                now_sig = None
            fails = failing_signature(res)
            same_made = now_sig is not None and now_sig in seen
            unchanged = bool(self.cfg.get("stop_unchanged", True)) and rnd > 1 and (same_made or (bool(summ["hard_failures"]) and fails == fail_before))
            fail_before = fails
            if unchanged:
                k0, rv0 = seen[now_sig] if same_made else (rounds[-1]["round"], seen_last)
                rv = {**rv0, "reused_from_round": rv0.get("reused_from_round") or k0}
                self.log.md(f"\n**{stage} round {rnd}: nothing changed** (" + ("what the stage made is what round %d made" % k0 if same_made else
                            "the same hard rules fail with the same measured values") + "): not reviewed again, the stage ends here.\n")
            else:
                rv = self._review(stage, rnd, (out.get("final") or {}).get("summary"), summ, review_task(rnd, (out.get("final") or {}).get("summary")))
                if now_sig is not None:
                    seen[now_sig] = (rnd, rv)
            seen_last = rv
            passed = rv["verdict"] == "PASS" and not summ["hard_failures"]
            rounds.append({"round": rnd, "worker_steps": out["steps"], "worker_ended": out["ended"], "gate": summ, "verdict": rv["verdict"],
                           "review_summary": rv.get("summary"), "issues": rv["issues"], "passed": passed,
                           **({"nothing_changed": True, "reviewed": False, "reused_from_round": rv["reused_from_round"]} if unchanged else {})})
            self.log.event("round", stage=stage, round=rnd, passed=passed, gate=summ["gate"], verdict=rv["verdict"])
            if passed:
                break
            if unchanged:
                ended_by = "nothing_changed"
                self.log.event("stalled", stage=stage, rounds_done=len(rounds), best_round=best[2], why="the round changed nothing")
                break
            if self.cfg.get("stall_rounds") and stalled >= int(self.cfg["stall_rounds"]):      # as in a cell: rounds that improve nothing end the loop
                self.log.event("stalled", stage=stage, rounds_done=len(rounds), best_round=best[2])
                ended_by = "stalled"
                break
            feedback = [it for it in rv["issues"]] + [{"rule_id": r["id"], "object": str(r.get("object", "")), "problem": r["rule"],
                                                      "measured": json.dumps(r["measured"], default=str)[:300], "fix": r.get("fix", "")}
                                                     for r in res if r["status"] == "FAIL" and r["id"] not in {i.get("rule_id") for i in rv["issues"]}]
        passed = rounds[-1]["passed"]
        rolled = None
        if not passed:
            summ = K.summarise(self.rule_results(stage))
            if best and self._round_key(stage, summ) > best[0]:
                restore(best[1])
                rolled = best[2]
        res = self.rule_results(stage)
        rec = {"passed": passed, "n_rounds": len(rounds), "rounds": rounds, "rolled_back_to_round": rolled, "final_rules": K.summarise(res),
               "ended_by": "passed" if passed else (ended_by or "rounds_used_up"),
               "remaining_issues": [{"id": r["id"], "status": r["status"], "measured": r["measured"]} for r in res if r["status"] in ("FAIL", "WARN")],
               "seconds": round(time.time() - t0, 1)}
        self.record["stages"][stage] = rec
        self.save_record()
        return rec

    def _round_key(self, stage, summ):
        """How good the result of a round is, smaller is better. At the top level the nets that are not connected come first: an
        arrangement or a routing with every net connected is always better than one with open nets, whatever else fails. Then the
        number of hard failures and of warnings; between floorplans that are equal in all of that, the smaller outline."""
        lead, tail = 0, ()
        try:
            if stage == "top_floorplan":
                if not self.T.pos:
                    lead = 10 ** 6
                else:
                    tr = self.T.trial or {}
                    lead = len(set(tr.get("failed", []) + tr.get("still_open_nets", [])))
                    tail = (self.T.metrics()["area_um2"],)
            elif stage == "top_routing":
                lead = sum(1 for v in self.eng.connectivity().values() if not v["connected"])
        except Exception as e:
            self.log.event("round_key_error", stage=stage, error=repr(e)[:200])
        return (lead, len(summ["hard_failures"]), len(summ["soft_warnings"])) + tail

    def _complete_top(self):
        """Top level: the nets the channel router left in pieces are joined by the last-resort path router (Toolbox.complete_routing,
        with rip-up), and missing pin labels are set. Only when something is missing and once per layout version. Never fails the run."""
        tb = self.tb
        try:
            with self.lock:
                tb.stage, tb.top_level = "routing", True
                if not tb.s.get("wires"):
                    return None
                gaps = tb.routing_gaps()
                if not (gaps["open"] or gaps["unlabelled"]):
                    return None
                key = hash(json.dumps([tb.s["wires"], tb.s["pins"]], sort_keys=True, default=str))
                if getattr(tb, "_complete_tried", None) == key:
                    return None
                r = tb.complete_routing(seconds=float(os.environ.get("OLA_TOP_COMPLETE_SECONDS", "1200")))
                tb._complete_tried = hash(json.dumps([tb.s["wires"], tb.s["pins"]], sort_keys=True, default=str))
        except Exception as e:
            self.log.event("complete_routing_error", stage="top_routing", error=repr(e)[:300])
            return None
        rec = {"level": "top", "closed": [c["net"] for c in r.get("closed", [])], "pins_labelled": [c["net"] for c in r.get("pins_labelled", [])],
               "failed": [f["net"] for f in r.get("failed", [])], "still_open": r.get("still_open_nets"),
               "taken_back_for_drc": r.get("taken_back_for_drc"), "seconds": r.get("seconds")}
        self.log.event("complete_routing", stage="top_routing", **rec)
        self.record.setdefault("completed_by_engine", []).append(rec)
        return r

    def save_record(self):
        self.record["stats"] = self.log.stats()
        json.dump(self.record, open(os.path.join(self.run_dir, "run_record.json"), "w"), indent=1, default=str)

    # ====================================================================== stages
    def architecture(self, digital_only=False):
        """digital_only: the partition of an earlier run is taken as it is (its block layouts are reused); the agent only decides
        which sub-circuits are built as synthesized standard-cell blocks (a resumed run with cfg digital_round)."""
        def task_digital(fb, rnd):
            return f"""Design: **{self.name}**: a hierarchical design ({self._circuit_type().upper()}) with {len(self.top['devices'])} devices. Stage A, ARCHITECTURE: the digital parts (round {rnd}).

The partition into blocks is fixed and the analog blocks are laid out already. One decision is left: which sub-circuits are plain logic
that is better built from standard cells by synthesis and place-and-route than drawn by hand.

1. `digital_candidates`: the sub-circuits that are technically possible, with their boundary nets and what the designer says they do; the
   Verilog templates; and the rule for what may be synthesized and what must stay custom. `get_hierarchy` and
   `get_designer_notes(cell)` tell you more about a candidate.
2. For each candidate decide by its FUNCTION. The rule allows it and a template covers it (a divider after the prescaler, error
   correction, a deserializer or demux, a decoder, a slow state machine, registers): `synthesize_block(instance, template, params,
   ports, tie, unused)`. Take the largest sub-circuit that is one such function (the whole divider, not one of its flip-flops).
   ports maps every boundary net: the block's clock input to the template's `clk`, data inputs and outputs to the matching ports
   (a bus bit as 'dout[2]'). A template input the circuit has no net for is tied (`tie`: a missing reset is {{'rst_n': 1}} with the
   parameter USE_RESET = 0). An input net the new block does not need (an inverted clock) goes into `unused`.
   If the tool refuses, read its reason and correct the call. What the rule calls custom stays as it is.
3. `submit_partition` with what you synthesized and why, or why nothing was suitable.
{PR._feedback(fb)}"""

        def task(fb, rnd):
            if digital_only:
                return task_digital(fb, rnd)
            return f"""Design: **{self.name}**: a hierarchical design ({self._circuit_type().upper()}) with {len(self.top['devices'])} devices. Stage A, ARCHITECTURE (round {rnd}).

Cut the design into blocks. Each block is then laid out by its own team; the top level only places finished blocks and wires their pins.
A starting partition exists (cut along the netlist tree to at most 40 devices per block, tiny cells merged with a neighbour of the same
floorplan group). Your job is to check it against the function of the circuit and improve it where needed.

1. `get_hierarchy` (the tree, and which cells are used several times), `get_designer_notes` (general notes and floorplan groups),
   `get_designer_notes(cell)` for the cells you want to understand, `get_partition`.
2. Change it where it helps: `merge_blocks`, `split_block`, or `set_partition` for a full rewrite. Think about: which devices belong to
   one function; which cell is used several times (keep each instance as its own block, then ONE layout serves all); large capacitor
   arrays on their own (also apart from the small passives of the same filter: `split_block(name, devices=[the array])`, rule HA-07);
   no block above {self.MAX_BLOCK} devices; no stray two-transistor blocks.
3. Digital parts. `digital_candidates` lists the sub-circuits that are plain logic, the Verilog templates, and the rule for what may be
   synthesized. A sub-circuit the rule allows (a divider after the prescaler, error correction, a deserializer or demux, a decoder, a
   slow state machine, registers) and that a template covers: `synthesize_block(instance, template, params, ports, tie)`. It is then
   built from standard cells by synthesis and place-and-route, smaller and faster to make than a hand-drawn block, and becomes one
   block with its own supply pins. What the rule calls custom (PFD, prescaler, comparator, clock generator, retiming latch, switch
   driver) stays as it is. No candidate, or no template that fits: go on without.
4. `check_rules`, then `submit_partition` with the list of blocks and the reason for each change you made (or why none was needed).
{PR._feedback(fb)}"""
        rev = lambda rnd, ws: (f"Design: **{self.name}**. Review round {rnd}: the ARCHITECTURE. Are the blocks functional units a team can lay out "
                               "(size, one function)? Are repeated cells reused? Are large passive arrays separate? Start with check_rules, "
                               "get_partition, get_hierarchy. Then submit_review." + (f"\n\nWorker's summary (verify it): {ws[:500]}" if ws else ""))
        start = self._arch_state()
        if digital_only:
            self._only_tools = {"get_hierarchy", "get_designer_notes", "get_partition", "digital_candidates", "synthesize_block", "check_rules",
                                "view_schematic", "read_file"}
            rev = lambda rnd, ws: (f"Design: **{self.name}**. Review round {rnd}: the DIGITAL PARTS of the architecture. `digital_candidates` lists what "
                                   "could still be synthesized, and under `synthesized_blocks` what WAS (those are done: they are no longer in the hierarchy tree "
                                   "or hand-drawn, whatever the designer notes of the original cell say). Is every synthesized block a function the rule allows (no PFD, prescaler, "
                                   "comparator, clock generator)? Is a plain-logic sub-circuit that a template covers still hand-drawn? Then "
                                   "submit_review." + (f"\n\nWorker's summary (verify it): {ws[:500]}" if ws else ""))
        try:
            r = self._loop("architecture", task, rev, self._arch_state, self._put_arch_state,
                           final=("submit_partition", SUBMIT_PARTITION), sig=lambda: json.dumps([self.partition, sorted(self.apr)], sort_keys=True, default=str))
        finally:
            self._only_tools = None
        if digital_only:
            r["digital_round_only"] = True
        bad = H.check_partition(self.hier, self.top["devices"], self.partition)
        if bad or any(len(self._block_devices(b)) > self.MAX_BLOCK for b in self.partition if not b.get("apr")):
            self._put_arch_state(start)                                   # never continue with an invalid partition
            self.partition = copy.deepcopy(self.default_partition)
            r["fallback"] = "the default partition is used: the agents' partition was not valid"
        r["synthesized_blocks"] = {k: {"template": v["template"], "params": v["params"], "cells": v["macro"].get("cells"), "size_um": v["macro"].get("size_um"),
                                       "transistors_before": v["transistors_before"], "transistors_after": v["transistors_after"]} for k, v in self.apr.items()}
        if self.apr:
            self._save_apr()
        r["partition"] = self._partition_view()
        r["changed_from_default"] = sorted(b["name"] for b in self.partition if b not in self.default_partition)
        json.dump(self.partition, open(os.path.join(self.run_dir, "partition.json"), "w"), indent=1)
        self.save_record()
        return r

    def blocks(self):
        from . import scripted as SF
        from .workflow import Run
        self.stage = "blocks"
        self.log.event("stage", stage="blocks")
        t0 = time.time()
        bdir = os.path.join(self.run_dir, "blocks")
        self.specs = H.make_blocks(self.top, self.hier, self.partition, bdir)
        json.dump(self.specs, open(os.path.join(self.run_dir, "blocks.json"), "w"), indent=1)
        json.dump(self.top, open(os.path.join(self.run_dir, "top_design.json"), "w"))
        self.design = Design(self.name, os.path.join(self.run_dir, "top_design.json"))
        self.log.md(f"\n\n# Stage: blocks\n\n{len(self.specs)} block layouts for {sum(len(s['instances']) for s in self.specs.values())} instances: "
                    + ", ".join(f"`{k}` ({s['n_devices']} devices, x{len(s['instances'])})" for k, s in self.specs.items())
                    + ". Each block has its own run folder under `blocks/<name>/`.\n")
        bases = self.cfg["api_bases"]
        self.block_meas, self._debug_count = {}, {}

        def one(i_k):
            i, k = i_k
            sp = self.specs[k]
            d = Design(sp["design_name"], sp["design"])
            res = {"devices": sp["n_devices"], "instances": [x["name"] for x in sp["instances"]], "attempts": []}
            t1 = time.time()
            state = None
            if k in self.apr:                                 # a synthesized block: its layout exists already (ola/apr.py)
                from . import apr as APR
                a_ = self.apr[k]
                try:
                    state, e_ = APR.block_state(d, a_["macro"], a_["pin_nets"], os.path.join(bdir, k, "apr"))
                    res["attempts"].append({"run_dir": os.path.relpath(a_["work"], self.run_dir), "what": f"synthesis and place-and-route of template {a_['template']}",
                                            "clean": True, "pins_reachable": True, "magic_drc": a_["macro"].get("drc_magic"),
                                            "lvs": "Circuits match uniquely." if (a_["macro"].get("lvs") or {}).get("match") else "no match",
                                            "cells": a_["macro"].get("cells"), "size_um": a_["macro"].get("size_um"), "seconds": a_.get("seconds"), "tokens": 0})
                    res["built_by"] = f"synthesis and place-and-route (template {a_['template']})"
                except Exception as e:
                    res["attempts"].append({"what": "synthesized block", "error": repr(e)[:300]})
            old, old_res = getattr(self, "_resume", None) or (None, {})
            if old and str(old_res.get(k, {}).get("built_by", "")).startswith("agents"):
                od, ost = os.path.join(old, "blocks", k, "design.json"), os.path.join(old, "blocks", k, "layout_state.json")
                how = block_reuse(json.load(open(od)), json.load(open(sp["design"]))) if os.path.exists(od) and os.path.exists(ost) else None
                st_old = json.load(open(ost)) if how is not None else None
                if how and how["pins_now_internal"]:              # the same block, fewer pins: its layout without those pin labels
                    st_old, how = self._without_pins(k, d, st_old, how, os.path.join(bdir, k, "reuse_check"))
                if st_old is not None:
                    state = st_old
                    res = {**old_res[k], "instances": res["instances"]}
                    if how and how.get("pins_now_internal"):
                        res["pins_now_internal"] = how
                    res["built_by"] = old_res[k]["built_by"].split(", reused")[0] + f", reused from {os.path.basename(old)}"
                    res["attempts"] = [{**x, "run_dir": os.path.join(old, x["run_dir"]) if not os.path.isabs(x.get("run_dir", "/")) else x["run_dir"]}
                                       for x in old_res[k].get("attempts", [])]
                    res["reused_seconds"] = old_res[k].get("reused_seconds") or old_res[k].get("seconds")
                    rr = os.path.join(old, "blocks", k, "reroute.json")
                    if os.path.exists(rr):                # the harness re-routed this block afterwards (scripts/reroute_blocks.py)
                        j = json.load(open(rr))
                        res["rerouted"] = {x: j.get(x) for x in ("adopted", "old_wire_um", "new_wire_um")}
                        shutil.copy(rr, os.path.join(bdir, k, "reroute.json"))
                    with self.lock:
                        self.record["resumed_from"]["blocks_reused"].append(k)
            if state is None and old and old_res.get(k) and not old_res[k].get("built_by"):
                state = self._complete_old_attempts(k, d, sp, old, old_res[k], res)
            # an earlier agent run of this very block that got through placement but not through routing: retry its routing only
            placed = None
            if state is None and old:
                import glob
                same = lambda a_, b_: a_["devices"] == b_["devices"] and a_["notes"]["matched_net_pairs"] == b_["notes"]["matched_net_pairs"]   # a placement does not depend on the pins
                now = json.load(open(sp["design"]))
                for sn in sorted(glob.glob(os.path.join(C.RUNS_DIR, self.name, "*", "blocks", k, "agent_*", "snapshots", "*_routing_all_r1_start.json")),
                                 key=os.path.getmtime, reverse=True):
                    bd = os.path.dirname(os.path.dirname(os.path.dirname(sn)))
                    if os.path.exists(os.path.join(bd, "design.json")) and same(json.load(open(os.path.join(bd, "design.json"))), now):
                        placed = os.path.dirname(os.path.dirname(sn))
                        break
            for a in range(self.cfg["block_attempts"] if state is None else 0):
                rd = os.path.join(bdir, k, f"agent_{a + 1}")
                try:
                    run = Run(sp["design_name"], rd, {**self.cfg["block_cfg"], "thinking": self.cfg["thinking"], "api_base": bases[(i + a) % len(bases)],
                                                      "refine": {k: v for k, v in (self.cfg.get("refine") or {}).items() if k in ("floorplan", "placement", "routing")},
                                                      "refine_steps": self.cfg.get("refine_steps"), "refine_patience": self.cfg.get("refine_patience", 1),
                                                      "time_limit_s": self.cfg.get("block_time_limit_s"), "model_free_fallback": bool(self.cfg.get("model_free_fallback"))}, design=d)
                    if placed and a == 0:
                        run.resume_after_placement(placed)
                    rec = run.run()
                    so = rec.get("signoff", {})
                    acc = run.eng.pin_access()
                    pins_ok = all(v and v["ok"] for v in acc.values())
                    ok = bool(so.get("clean")) and pins_ok
                    st = rec.get("stages", {})
                    res["attempts"].append({"run_dir": os.path.relpath(rd, self.run_dir), "clean": bool(so.get("clean")), "pins_reachable": pins_ok,
                                            "magic_drc": so.get("drc_magic", {}).get("count"), "klayout_drc": so.get("drc_klayout", {}).get("count"),
                                            "lvs": so.get("lvs", {}).get("result"), "seconds": rec.get("wall_clock_s"),
                                            "stopped_by_time_budget": bool(run.deadline and time.time() > run.deadline),
                                            "routing_only_on_placement_of": os.path.relpath(placed, C.RUNS_DIR) if (placed and a == 0) else None,
                                            "review_rounds": {s: st[s].get("n_rounds") for s in ("floorplan", "placement", "routing") if s in st},
                                            "passed": {s: st[s].get("passed") for s in ("floorplan", "placement", "routing") if s in st},
                                            "tokens": rec.get("stats", {}).get("tokens_total")})
                    if ok:
                        state, res["built_by"] = run.store.s, f"agents (attempt {a + 1})"
                        break
                except Exception as e:
                    res["attempts"].append({"run_dir": os.path.relpath(rd, self.run_dir), "error": repr(e)[:300]})
            if state is None and not placed:                      # this run's own attempts may have got through placement
                import glob
                own = sorted(glob.glob(os.path.join(bdir, k, "agent_*", "snapshots", "*_routing_all_r1_start.json")), key=os.path.getmtime)
                placed = os.path.dirname(os.path.dirname(own[-1])) if own else None
            if state is None and not self.cfg.get("model_free_fallback"):
                placed = None
                res["built_by"], res["error"] = None, "the agents did not finish this block cleanly (model-free fallback is off: --model-free turns it on)"
            if state is None and placed:                          # second tier: the agents' floorplan and placement, default bus routing
                try:
                    import glob
                    sn = sorted(glob.glob(os.path.join(placed, "snapshots", "*_routing_all_r1_start.json")))[0]
                    st2 = StateStore(sp["design_name"], os.path.join(bdir, k, "agent_placement_auto_route"))
                    st2.s = json.load(open(sn))
                    st2.s["wires"], st2.s["vias"], st2.s["pins"] = [], [], []
                    st2.s.pop("strap_n", None), st2.s.pop("strap_nb", None)
                    e2 = Engine(d, st2, os.path.join(bdir, k, "agent_placement_auto_route", "work"))
                    t2 = TL.Toolbox(d, st2, e2, os.path.join(bdir, k, "agent_placement_auto_route"))
                    t2.stage = "routing"
                    rep = t2.call("worker", "auto_route", {})
                    if rep.get("still_open_nets") or any(t2.routing_gaps().values()):
                        rep["completed_by_engine"] = t2.complete_routing()
                        rep["still_open_nets"] = rep["completed_by_engine"]["still_open_nets"]
                    drc, lv, kd = e2.drc_magic("all"), e2.lvs(), e2.drc_klayout()
                    acc = e2.pin_access()
                    ok2 = (not rep.get("still_open_nets") and drc["count"] == 0 and kd["count"] == 0 and lv.get("match")
                           and all(v and v["ok"] for v in acc.values()))
                    res["attempts"].append({"run_dir": os.path.relpath(os.path.join(bdir, k, "agent_placement_auto_route"), self.run_dir),
                                            "what": "default auto_route on the agents' placement", "placement_of": os.path.relpath(placed, C.RUNS_DIR),
                                            "clean": bool(ok2), "pins_reachable": True, "magic_drc": drc["count"], "klayout_drc": kd["count"],
                                            "lvs": lv.get("result"), "open_nets": rep.get("still_open_nets"), "seconds": round(time.time() - t1, 1)})
                    if ok2:
                        state = st2.s
                        res["built_by"] = "agents' floorplan and placement, default bus routing (the agents' own routing did not end clean)"
                except Exception as e:
                    res["attempts"].append({"run_dir": "agent_placement_auto_route", "error": repr(e)[:300]})
            if state is None and self.cfg.get("model_free_fallback"):   # last resort: the scripted policy, so the PLL can still be assembled
                try:
                    _, tb = SF.run(sp["design_name"], os.path.join(bdir, k, "scripted"), verbose=False, design=d)
                    state, res["built_by"] = tb.store.s, "scripted policy (the agent runs did not end clean)"
                except Exception as e:
                    res["built_by"], res["error"] = None, repr(e)[:300]
            if state is not None:
                try:
                    state = self._block_debug(i, k, d, sp, state, res)        # module-level extraction and simulation, ticket, reopen
                except Exception as e:
                    res["module"] = {"error": repr(e)[:300]}
                    self.log.event("block_debug_error", block=k, error=repr(e)[:300])
                json.dump(state, open(os.path.join(bdir, k, "layout_state.json"), "w"))
            res["seconds"] = round(time.time() - t1, 1)
            self.log.event("block_done", block=k, built_by=res["built_by"], seconds=res["seconds"])
            self.log.md(f"- block `{k}`: {res['built_by']}, {res['seconds']} s, attempts: {json.dumps(res['attempts'], default=str)[:500]}")
            with self.lock:
                self.block_results[k] = res
                self.record["stages"]["blocks"] = {"blocks": self.block_results}
                self.save_record()
            return k
        order = sorted(self.specs, key=lambda k: -self.specs[k]["n_devices"])
        with ThreadPoolExecutor(max(1, int(self.cfg["block_parallel"]))) as ex:
            list(ex.map(one, enumerate(order)))
        rec = {"blocks": self.block_results, "n_layouts": len(self.specs), "n_instances": sum(len(s["instances"]) for s in self.specs.values()),
               "by_agents": sorted(k for k, v in self.block_results.items() if str(v.get("built_by", "")).startswith("agents (")),
               "by_agents_placement_default_routing": sorted(k for k, v in self.block_results.items() if str(v.get("built_by", "")).startswith("agents'")),
               "by_scripted_fallback": sorted(k for k, v in self.block_results.items() if str(v.get("built_by", "")).startswith("scripted")),
               "by_synthesis": sorted(k for k, v in self.block_results.items() if str(v.get("built_by", "")).startswith("synthesis")),
               "failed": sorted(k for k, v in self.block_results.items() if not v.get("built_by")),
               "wall_clock_s": round(time.time() - t0, 1), "sum_of_block_seconds": round(sum(v["seconds"] for v in self.block_results.values()), 1)}
        self.record["stages"]["blocks"] = rec
        self.save_record()
        if rec["failed"]:
            raise RuntimeError(f"blocks without a layout: {rec['failed']}")
        return rec

    # ------------------------------------------------------------------ the debugger: measure a block, reopen it with a ticket
    def _placed_dir(self, res):
        """The run folder of the attempt that made this block's layout, when it kept its placement snapshot (routing can restart there)."""
        import glob
        for x in reversed(res.get("attempts", [])):
            rd = x.get("run_dir")
            if not rd or not x.get("clean"):
                continue
            rd = rd if os.path.isabs(rd) else os.path.join(self.run_dir, rd)
            if glob.glob(os.path.join(rd, "snapshots", "*_routing_all_r1_start.json")):
                return rd
        return None

    def _agent_block_run(self, sp, d, rd, cfg, placed):
        """One agent run of a block -> (layout state, clean, pins reachable, run record)."""
        from .workflow import Run
        run = Run(sp["design_name"], rd, cfg, design=d)
        if placed:
            run.resume_after_placement(placed)
        rec = run.run()
        acc = run.eng.pin_access()
        return run.store.s, bool(rec.get("signoff", {}).get("clean")), all(v and v["ok"] for v in acc.values()), rec

    def _complete_old_attempts(self, k, d, sp, old, old_rec, res):
        """A block the earlier run could not finish. Its attempts each ended with a layout; often that layout only lacked pin
        labels or full-height pin columns, or had one net in two pieces. The engine finishes such a layout without a model
        (Toolbox.complete_routing) and checks it like any other; the first that is clean is taken. -> layout state or None"""
        import glob
        from .state import StateStore
        from .engine import Engine
        now = json.load(open(sp["design"]))
        same = lambda a_, b_: all(a_[x] == b_[x] for x in ("devices", "pins")) and a_["notes"]["matched_net_pairs"] == b_["notes"]["matched_net_pairs"]
        od = os.path.join(old, "blocks", k, "design.json")
        if not os.path.exists(od) or not same(json.load(open(od)), now):
            return None
        # every attempt of this block in any earlier run of the design (same devices and pins), the newest first
        dirs = sorted(glob.glob(os.path.join(C.RUNS_DIR, self.name, "*", "blocks", k, "agent_[0-9]*")), key=os.path.getmtime, reverse=True)
        for rd in dirs[:8]:
            bd_ = os.path.dirname(rd)
            if os.path.abspath(os.path.dirname(os.path.dirname(bd_))) == os.path.abspath(self.run_dir):
                continue
            snaps = sorted(glob.glob(os.path.join(rd, "snapshots", "*_signoff.json"))) or sorted(glob.glob(os.path.join(rd, "snapshots", "*_routing_done.json")))
            if not snaps or not os.path.exists(os.path.join(bd_, "design.json")) or not same(json.load(open(os.path.join(bd_, "design.json"))), now):
                continue
            tag = f"completed_{os.path.basename(os.path.dirname(os.path.dirname(bd_)))}_{os.path.basename(rd)}"
            wd = os.path.join(self.run_dir, "blocks", k, tag)
            t1 = time.time()
            try:
                st2 = StateStore(sp["design_name"], wd)
                st2.s = json.load(open(snaps[-1]))
                e2 = Engine(d, st2, os.path.join(wd, "work"))
                t2 = TL.Toolbox(d, st2, e2, wd)
                t2.stage = "routing"
                rep = t2.complete_routing()
                t2.trim_wires()
                d_ = e2.drc_magic("all")
                if d_["count"]:                           # wires at a DRC error: their nets through the bus router once more
                    rep["rerouted_at_drc_errors"] = t2.reroute_at_errors(d_)
                    t2.trim_wires()
                e2.normalise_origin()
                drc, lv, kd, acc = e2.drc_magic("all"), e2.lvs(), e2.drc_klayout(), e2.pin_access()
                pins_ok = all(v and v["ok"] for v in acc.values())
                ok = drc["count"] == 0 and kd["count"] == 0 and bool(lv.get("match")) and pins_ok
                res["attempts"].append({"run_dir": os.path.relpath(wd, self.run_dir), "what": "an attempt of the earlier run, finished by the engine without a model",
                                        "attempt_of": os.path.relpath(rd, C.RUNS_DIR), "clean": bool(ok), "pins_reachable": pins_ok,
                                        "magic_drc": drc["count"], "klayout_drc": kd["count"], "lvs": lv.get("result"),
                                        "engine": {**{x: [c["net"] for c in rep.get(x, [])] for x in ("closed", "pins_labelled", "pin_columns", "failed")},
                                                   "ripped_up": [c["net"] for c in rep.get("closed", []) if c.get("ripped_up_and_rerouted")],
                                                   "rerouted_at_drc_errors": (rep.get("rerouted_at_drc_errors") or {}).get("rerouted")},
                                        "magic_drc_waived": drc.get("waived"), "seconds": round(time.time() - t1, 1)})
                if ok:
                    res["built_by"] = (f"agents ({os.path.basename(rd).replace('agent_', 'attempt ')} of {os.path.basename(os.path.dirname(os.path.dirname(bd_)))}), "
                                       "finished by the engine without a model")
                    self.log.event("block_completed_by_engine", block=k, attempt=os.path.relpath(rd, C.RUNS_DIR),
                                   **{x: [c["net"] for c in rep.get(x, [])] for x in ("closed", "pins_labelled", "pin_columns")})
                    return st2.s
            except Exception as e:
                res["attempts"].append({"run_dir": os.path.relpath(wd, self.run_dir), "what": "engine completion of an earlier attempt", "error": repr(e)[:300]})
        return None

    def _reopen(self, i, k, d, sp, ticket, tag, res, meas):
        """Lay out block k again with a debugger ticket. -> (state, measurement, attempt record); state is None unless the new layout
        is clean, reachable, and its measured gap is smaller than before by more than 2 points."""
        from . import debug as DBG
        bdir = os.path.join(self.run_dir, "blocks", k)
        rd = os.path.join(bdir, f"debug_{tag}")
        json.dump(ticket, open(os.path.join(bdir, f"ticket_{tag}.json"), "w"), indent=1, default=str)
        stage = ticket["owner"]["stage"]
        bases = self.cfg["api_bases"]
        cfg = {**self.cfg["block_cfg"], "thinking": self.cfg["thinking"], "api_base": bases[i % len(bases)],
               "refine": {x: v for x, v in (self.cfg.get("refine") or {}).items() if x in ("floorplan", "placement", "routing")},
               "refine_steps": self.cfg.get("refine_steps"), "refine_patience": self.cfg.get("refine_patience", 1),
               "time_limit_s": self.cfg.get("block_time_limit_s"), "model_free_fallback": bool(self.cfg.get("model_free_fallback")),
               "ticket": {"text": DBG.text(ticket), "stages": ("floorplan", "placement", "routing") if stage == "floorplan" else ("routing",)}}
        placed = self._placed_dir(res) if stage == "routing" else None
        with self.lock:
            self._debug_count[k] = self._debug_count.get(k, 0) + 1
        self.log.event("block_reopened", block=k, ticket=ticket["id"], stage=stage, causes=[c["cause"] for c in ticket["causes"]])
        self.log.md(f"\n- debugger: block `{k}` reopened at the {stage} ({', '.join(c['cause'] for c in ticket['causes'])}); "
                    f"it alone changes the {str(ticket['evidence'].get('headline') or 'output frequency').split(' (')[0]} by "
                    f"{ticket['evidence']['f_out_change_pct_this_block_alone']} %")
        t0 = time.time()
        att = {"run_dir": os.path.relpath(rd, self.run_dir), "ticket": ticket["id"], "reopened_at": stage, "causes": [c["cause"] for c in ticket["causes"]],
               "gap_before_pct": DBG.gap(meas)}
        state = meas2 = None
        try:
            st, clean, pins_ok, rec = (getattr(self, "block_runner", None) or self._agent_block_run)(sp, d, rd, cfg, placed)
            att.update(clean=clean, pins_reachable=pins_ok, seconds=rec.get("wall_clock_s"), tokens=rec.get("stats", {}).get("tokens_total"))
            if clean and pins_ok:
                meas2 = DBG.measure_block(self.name, sp, d, st, os.path.join(bdir, f"measure_{tag}"), self.run_dir)
                g1, g2 = DBG.gap(meas), DBG.gap(meas2)
                att.update(gap_after_pct=g2, size_before_um=meas.get("size_um"), size_after_um=meas2.get("size_um"))
                if g1 is not None and g2 is not None and abs(g2) < abs(g1) - 2.0:
                    state = st
        except Exception as e:
            att["error"] = repr(e)[:300]
        att["accepted"] = state is not None
        att["seconds"] = att.get("seconds") or round(time.time() - t0, 1)
        if "error" not in att:                                  # a run that produced a layout, kept or not, is a lesson; a crash is not
            try:
                DBG.lesson(self.name, ticket, DBG.brief(meas), DBG.brief(meas2) if meas2 else {k_: att.get(k_) for k_ in ("clean", "pins_reachable")},
                           att["accepted"])
            except Exception:
                pass
        self.log.md(f"  - result: {json.dumps({x: att.get(x) for x in ('clean', 'pins_reachable', 'gap_before_pct', 'gap_after_pct', 'accepted', 'error')})}")
        return state, (meas2 if state is not None else meas), att

    def _ablate(self, k, sp, d, meas, tag):
        """The measured cause of a block over its limit (debug.wire_c_ablation), once per measurement, before its ticket is
        written: the ticket then names the nets whose wire capacitance was measured to cost the result."""
        from . import debug as DBG
        if not C.ABLATION or not isinstance(meas, dict) or meas.get("wire_c_ablation") is not None:
            return
        try:
            ab = DBG.wire_c_ablation(self.name, sp, d, meas, os.path.join(self.run_dir, "blocks", k, f"ablation_{tag}"), self.run_dir)
        except Exception as e:
            ab = {"error": repr(e)[:300]}
        meas["wire_c_ablation"] = ab or {}
        if ab:
            self.log.event("wire_c_ablation", block=k, verdict=ab.get("verdict"), nets=(ab.get("nets") or [])[:12], before_pct=ab.get("before_pct"),
                           groups=[{x: r.get(x) for x in ("group", "gap_pct", "within_limit")} for r in ab.get("groups", [])],
                           seconds=ab.get("seconds"), error=ab.get("error"))
            if ab.get("what"):
                self.log.md(f"\n- debugger: block `{k}`: {ab['what']}")

    def _agent_ticket(self, k, d, state, meas, ticket, tag):
        """Block level first: the debugger agent looks at this block's parasitics and turns the rule's ticket into a diagnosis
        (ola/diagnose.py). The rule's ticket comes back unchanged when the agent is off, has no model calls left, or fails."""
        if not ticket or not self.cfg.get("debugger_agent", True) or int(self.cfg.get("block_attempts", 1)) <= 0 or state is None:
            return ticket
        from . import diagnose as DG
        t = DG.block_diagnosis(self.debugger, d, state, meas, ticket, os.path.join(self.run_dir, "blocks", k, f"diagnose_{tag}"), k, tag)
        ag = t.get("agent") or {}
        self.log.event("block_diagnosis", block=k, tag=tag, by=t.get("by", "rules"), submitted=ag.get("submitted"), steps=ag.get("steps"), error=ag.get("error"))
        if t.get("summary"):
            self.log.md(f"\n- debugger agent on block `{k}`: {t['summary']}")
        return t

    def _block_debug(self, i, k, d, sp, state, res):
        """Step 2 and 3 of a module: extract it, simulate it inside the schematic of the whole design, and when it alone costs more
        than RT-19 allows, reopen it with a ticket. Returns the layout state to use."""
        from . import debug as DBG
        bdir = os.path.join(self.run_dir, "blocks", k)
        meas = DBG.measure_block(self.name, sp, d, state, os.path.join(bdir, "measure_0"), self.run_dir)
        res["module"], res["debug"] = DBG.brief(meas), []
        t0_ = DBG.block_ticket(k, d, meas)
        if t0_ and self.cfg.get("strategies") and int(self.cfg.get("block_debug_rounds", 0)) > 0:    # recipes without a model first: free, measured like everything else
            from . import strategies as ST
            try:
                sr = ST.improve(self.name, sp, d, meas, os.path.join(bdir, "strategies"), self.run_dir)
                res["strategies"] = {"before_pct": sr["before_pct"], "tried": sr["tried"], "taken": sr["best"]}
                if sr["best"]:
                    DBG.lesson(self.name, t0_, DBG.brief(meas), DBG.brief(sr["meas"]), True, note=f"strategy {sr['best']} (no model)")
                    state, meas = sr["state"], sr["meas"]
                    res["module"] = DBG.brief(meas)
                    res["built_by"] = f"strategy {sr['best']} (model-free recipe, taken by the debugger)"
                    self.log.md(f"\n- debugger: block `{k}`: strategy `{sr['best']}` taken, alone {sr['before_pct']} % -> {DBG.gap(meas)} %")
            except Exception as e:
                res["strategies"] = {"error": repr(e)[:300]}
        rounds = int(self.cfg.get("block_debug_rounds", 0)) if int(self.cfg.get("block_attempts", 1)) > 0 else 0     # block_attempts 0: no model calls at all
        for n in range(1, rounds + 1):
            if not DBG.block_ticket(k, d, meas) or self._debug_count.get(k, 0) >= int(self.cfg.get("debug_max_per_block", 2)):
                break
            self._ablate(k, sp, d, meas, f"b{n}")                # measured cause first; the ticket is written with it
            t = DBG.block_ticket(k, d, meas)
            t = self._agent_ticket(k, d, state, meas, t, f"b{n}")
            new, meas, att = self._reopen(i, k, d, sp, t, f"b{n}", res, meas)
            att["diagnosis"] = {"by": t.get("by", "rules"), "summary": t.get("summary"), "agent": t.get("agent")}
            res["debug"].append(att)
            if new is None:
                break
            state = new
            res["built_by"] = f"agents (debugger round {n}, ticket {'/'.join(att['causes'])})"
            res["attempts"].append({"run_dir": att["run_dir"], "clean": True, "pins_reachable": True, "what": "reopened by the debugger",
                                    "seconds": att.get("seconds"), "tokens": att.get("tokens")})
            res["module"] = DBG.brief(meas)
        with self.lock:
            self.block_meas[k] = meas
        return state

    def debug(self):
        """After sign-off: when the whole design misses PS-01, triage into tickets (debug.py), reopen the block that costs most, and
        run the top level and the sign-off again. The earlier sign-off is kept and restored when the new one is not better."""
        from . import debug as DBG
        out = {"rounds": []}
        self.record.setdefault("stages", {})["debug"] = out
        for n in range(1, int(self.cfg.get("debug_rounds", 0)) + 1):
            so = self.record.get("signoff") or {}
            sim = so.get("postsim")
            ps = {r["id"]: r["status"] for r in ((so.get("rules") or {}).get("post_route") or [])}
            if not sim or not so.get("clean") or ps.get("PS-01") in (None, "PASS"):
                out["ended"] = "no post-route result" if not sim else "the sign-off is not clean" if not so.get("clean") else "PS-01 passes"
                break
            hk = sim.get("headline") or "f_out_Hz"            # output frequency (PLL) or the performance index (ADC)
            view = "rc" if sim["views"].get("rc", {}).get(hk) else "pex"
            chg = lambda s_: (s_.get("compare") or {}).get(view, {}).get("change_pct", {}).get(hk)
            designs = {k: Design(sp["design_name"], sp["design"]) for k, sp in self.specs.items()}
            tickets = DBG.top_tickets(self.name, getattr(self, "block_meas", {}), sim, designs=designs)
            json.dump(tickets, open(os.path.join(self.run_dir, f"tickets_round{n}.json"), "w"), indent=1, default=str)
            self.log.event("progress", text=f"debugger, round {n}: {len(tickets)} ticket(s) from the post-route result; the stages that own the causes are done again")
            rnd = {"round": n, "f_out_change_pct": chg(sim), "view": view,
                   "tickets": [{"id": t["id"], "owner": t["owner"], "causes": [c["cause"] for c in t["causes"]], "expected_gain": t["expected_gain"]} for t in tickets]}
            out["rounds"].append(rnd)
            self.log.md(f"\n\n# Debugger, round {n}\n\nThe whole design: {str(sim.get('headline_label') or 'output frequency').split(' (')[0]} {chg(sim)} % ({view}). Tickets: "
                        + "; ".join(f"{t['owner']['level']} {t['owner']['block'] or ''} ({', '.join(c['cause'] for c in t['causes'])})" for t in tickets) + "\n")
            if any(t["owner"]["level"] == "tool" for t in tickets):
                rnd["result"] = out["ended"] = "a tool defect was found: no layout action fixes it, a person has to look"
                break
            cand = [t for t in tickets if t["owner"]["level"] == "block" and self._debug_count.get(t["owner"]["block"], 0) < int(self.cfg.get("debug_max_per_block", 2))]
            if not cand:
                rnd["result"] = out["ended"] = "no block ticket left to work on" + (" (the remaining tickets belong to the top level)" if tickets else "")
                break
            t = cand[0]
            k = t["owner"]["block"]
            sp, res = self.specs[k], self.block_results[k]
            self._ablate(k, sp, designs[k], self.block_meas.get(k), f"t{n}")
            t = DBG.block_ticket(k, designs[k], self.block_meas[k]) or t
            spath = os.path.join(self.run_dir, "blocks", k, "layout_state.json")
            try:                                                 # the same block-level diagnosis after sign-off
                t = self._agent_ticket(k, designs[k], json.load(open(spath)), self.block_meas[k], t, f"t{n}")
            except Exception as e:
                self.log.event("block_diagnosis_error", block=k, error=repr(e)[:200])
            new, meas, att = self._reopen(list(self.specs).index(k), k, designs[k], sp, t, f"t{n}", res, self.block_meas[k])
            att["diagnosis"] = {"by": t.get("by", "rules"), "summary": t.get("summary"), "agent": t.get("agent")}
            res.setdefault("debug", []).append(att)
            rnd["block"], rnd["attempt"] = k, att
            if new is None:
                rnd["result"] = out["ended"] = "the new block layout was not better: the earlier one stays"
                self.save_record()
                break
            keep = {"signoff": so, "stages": {x: self.record["stages"].get(x) for x in ("top_floorplan", "top_routing", "post_route")},
                    "state": json.load(open(spath)), "meas": self.block_meas[k], "module": res.get("module"), "built_by": res.get("built_by")}
            sdir = os.path.join(self.run_dir, "signoff")
            bak = os.path.join(self.run_dir, f"signoff_before_debug_{n}")
            shutil.rmtree(bak, ignore_errors=True)
            shutil.copytree(sdir, bak)
            json.dump(new, open(spath, "w"))
            self.block_meas[k], res["module"] = meas, DBG.brief(meas)
            res["built_by"] = f"agents (debugger after sign-off, round {n})"
            self.save_record()
            self._resume, self.tried = (self.run_dir, self.block_results), []
            try:
                self.top_floorplan()
                try:                                          # a new floorplan: the pins of synthesized blocks follow it
                    self.align_apr_pins()
                except Exception as e:
                    self.log.event("apr_pins_not_aligned", error=repr(e)[:300])
                self.top_routing()
                self.signoff()
                so2 = self.record.get("signoff") or {}
                c1, c2 = chg(sim), chg(so2.get("postsim") or {})
                rnd.update(f_out_change_pct_after=c2, clean_after=bool(so2.get("clean")))
                better = bool(so2.get("clean")) and c1 is not None and c2 is not None and abs(c2) < abs(c1)
            except Exception as e:
                rnd["error"], better = repr(e)[:300], False
            if not better:                                      # back to the earlier layout, files and record
                shutil.rmtree(os.path.join(self.run_dir, f"signoff_debug_{n}_rejected"), ignore_errors=True)
                if os.path.isdir(sdir):
                    shutil.move(sdir, os.path.join(self.run_dir, f"signoff_debug_{n}_rejected"))
                shutil.copytree(bak, sdir)
                json.dump(keep["state"], open(spath, "w"))
                self.record["signoff"] = keep["signoff"]
                self.record["stages"].update({x: v for x, v in keep["stages"].items() if v is not None})
                self.block_meas[k], res["module"], res["built_by"] = keep["meas"], keep["module"], keep["built_by"]
                rnd["result"] = out["ended"] = "the whole design was not better with the new block: the earlier sign-off was restored"
                self.save_record()
                break
            rnd["result"] = "adopted"
            self.save_record()
        else:
            out["ended"] = out.get("ended") or "round budget used up"
        self.save_record()
        return out

    def debug_area(self):
        """The area side of the optimization loop: an outline with too much empty space gets a ticket for the top-level floorplan,
        which is done again together with routing and sign-off. The earlier sign-off is restored unless the new one is clean, at
        least 2 % smaller, and not more than 1 point worse in output frequency."""
        from . import debug as DBG
        out = self.record.setdefault("stages", {}).setdefault("debug", {}).setdefault("area", {"rounds": []})
        hk_ = lambda so_: (so_.get("postsim") or {}).get("headline") or "f_out_Hz"
        fq = lambda so_: next((c.get("change_pct", {}).get(hk_(so_)) for v_, c in sorted(((so_.get("postsim") or {}).get("compare") or {}).items(), reverse=True)
                               if c.get("change_pct", {}).get(hk_(so_)) is not None), None)
        for n in range(1, int(self.cfg.get("area_rounds", 0)) + 1):
            so = self.record.get("signoff") or {}
            t = DBG.area_ticket(self.record, float(self.cfg.get("debug_min_occupied", 0.85)))
            if not t or not so.get("clean"):
                out["ended"] = "the sign-off is not clean" if not so.get("clean") else "enough of the outline is occupied"
                break
            a1, f1 = (so.get("size") or {}).get("area_um2"), fq(so)
            if so.get("postsim") and f1 is None and not self.cfg.get("area_without_performance"):
                # a bench exists, it ran, and it gives no number on this layout (the circuit does not work after layout, or the bench
                # fails on it): a smaller layout could be compared with nothing. The function comes first (the debugger's tickets).
                err_ = next((str(v_.get("error"))[:160] for v_ in ((so.get("postsim") or {}).get("compare") or {}).values() if isinstance(v_, dict) and v_.get("error")), None)
                out["ended"] = ("skipped: the post-layout simulation gives no number on this layout" + (f" ({err_})" if err_ else "")
                                + ", so a smaller layout could not be compared with it. Get the circuit to work after layout first "
                                  "(run_pll.py --area-blind does the area round anyway and marks its result as unchecked)")
                self.log.md(f"\n\n# Debugger, area round {n}\n\n{out['ended']}\n")
                break
            self._area_goal = {"area_um2": a1, "min_gain_pct": round(100 * C.AREA_MIN_GAIN, 1)} if a1 else None
            rnd = {"round": n, "ticket": t["id"], "occupied_before": t["evidence"]["occupied_share_of_outline"], "area_before_um2": a1, "f_out_change_pct_before": f1}
            out["rounds"].append(rnd)
            json.dump(t, open(os.path.join(self.run_dir, f"ticket_area_{n}.json"), "w"), indent=1, default=str)
            self.log.md(f"\n\n# Debugger, area round {n}\n\n{t['causes'][0]['what']}. The top-level floorplan is done again.\n")
            self.log.event("progress", text=f"debugger, area round {n}: the top-level floorplan is done again ({str(t['causes'][0]['what'])[:140]}); the result is kept only if it is smaller, clean and not slower")
            keep = {"signoff": so, "stages": {x: self.record["stages"].get(x) for x in ("top_floorplan", "top_routing", "post_route")}}
            lay = {k_: (open(os.path.join(self.run_dir, "blocks", k_, "layout_state.json")).read(), copy.deepcopy(self.block_results.get(k_)))
                   for k_ in self.specs if os.path.exists(os.path.join(self.run_dir, "blocks", k_, "layout_state.json"))}     # reshape_block may replace them
            sdir, bak = os.path.join(self.run_dir, "signoff"), os.path.join(self.run_dir, f"signoff_before_area_{n}")
            shutil.rmtree(bak, ignore_errors=True)
            shutil.copytree(sdir, bak)
            self._ticket_text, self._resume, self.tried = DBG.text(t), (self.run_dir, self.block_results), []
            try:
                self.top_floorplan()
                try:                                          # a new floorplan: the pins of synthesized blocks follow it
                    self.align_apr_pins()
                except Exception as e:
                    self.log.event("apr_pins_not_aligned", error=repr(e)[:300])
                self.top_routing()
                self.signoff()
                so2 = self.record.get("signoff") or {}
                a2, f2 = (so2.get("size") or {}).get("area_um2"), fq(so2)
                rnd["blocks_reshaped"] = [{"block": k_, **{x: r_.get(x) for x in ("size_before_um", "size_after_um", "taken", "seconds", "tokens")}}
                                          for k_, v_ in self.block_results.items() for r_ in (v_.get("reshapes") or [])[len((lay.get(k_, ("", {}))[1] or {}).get("reshapes") or []):]]
                rnd.update(area_after_um2=a2, f_out_change_pct_after=f2, clean_after=bool(so2.get("clean")),
                           occupied_after=((self.record["stages"].get("top_floorplan") or {}).get("metrics") or {}).get("occupied_share_of_outline"))
                rnd["performance_checked"] = f1 is not None and f2 is not None
                better = bool(so2.get("clean")) and a1 and a2 and a2 < (1.0 - C.AREA_MIN_GAIN) * a1 and (f1 is None or f2 is None or abs(f2) <= abs(f1) + 1.0)
            except Exception as e:
                rnd["error"], better = repr(e)[:300], False
            finally:
                self._ticket_text, self._area_goal = "", None
            try:
                DBG.lesson(self.name, t, {"area_um2": a1, "f_out_change_pct": f1}, {"area_um2": rnd.get("area_after_um2"), "f_out_change_pct": rnd.get("f_out_change_pct_after")}, better)
            except Exception:
                pass
            if not better:
                shutil.rmtree(os.path.join(self.run_dir, f"signoff_area_{n}_rejected"), ignore_errors=True)
                if os.path.isdir(sdir):
                    shutil.move(sdir, os.path.join(self.run_dir, f"signoff_area_{n}_rejected"))
                shutil.copytree(bak, sdir)
                back = []
                for k_, (txt, res_) in lay.items():              # blocks reshaped in the rejected round get their earlier layout back
                    f_ = os.path.join(self.run_dir, "blocks", k_, "layout_state.json")
                    if open(f_).read() != txt:
                        open(f_, "w").write(txt)
                        back.append(k_)
                        if res_ is not None:
                            self.block_results[k_] = {**res_, "reshapes": (self.block_results.get(k_) or {}).get("reshapes")}
                if back:
                    rnd["blocks_put_back"] = back
                    try:
                        self._load_top()
                    except Exception as e:
                        self.log.event("load_top_error", error=repr(e)[:300])
                self.record["signoff"] = keep["signoff"]
                self.record["stages"].update({x: v for x, v in keep["stages"].items() if v is not None})
                rnd["result"] = out["ended"] = "not smaller (or not clean, or slower): the earlier sign-off was restored"
                self.save_record()
                break
            rnd["result"] = "adopted"
            self.save_record()
        self.save_record()
        return out

    def _load_top(self):
        self.T = A.Top(self.design, self.specs)
        self.block_engines = {}
        for k, sp in self.specs.items():
            st = StateStore(sp["design_name"], os.path.join(self.run_dir, "blocks", k, "asm"))
            st.s = json.load(open(os.path.join(self.run_dir, "blocks", k, "layout_state.json")))
            self.block_engines[k] = Engine(Design(sp["design_name"], sp["design"]), st, os.path.join(self.run_dir, "blocks", k, "asm", "work"))
            self.T.load_block(k, st.s, self.block_engines[k])

    def _without_pins(self, k, d, state, how, wd):
        """A block layout of an earlier run for a block that has the same devices and FEWER pins now (a net that left the block
        then stays inside it now, e.g. the inverted clock after its only outside user became a synthesized block). The pin labels
        of those nets are taken off; the dead metal of their pin columns is trimmed when the layout stays clean with it. The
        layout is taken only when DRC and LVS are clean and every remaining pin is reachable. -> (state or None, record)"""
        gone = set(how["pins_now_internal"])
        t0 = time.time()
        try:
            base = {**copy.deepcopy(state), "pins": [p for p in state.get("pins", []) if p.get("net") not in gone]}
            for what, st_, trim in (("pin labels removed, dead ends trimmed", copy.deepcopy(base), True), ("pin labels removed", base, False)):
                shutil.rmtree(wd, ignore_errors=True)
                store = StateStore(d.name, wd)
                store.s = st_
                eng = Engine(d, store, os.path.join(wd, "work"))
                tr = None
                if trim:
                    tb = TL.Toolbox(d, store, eng, wd)
                    tb.stage = "routing"
                    try:
                        tr = tb.trim_wires(sorted(n for n in gone if n in d.nets))
                    except Exception as e:
                        tr = {"error": repr(e)[:200]}
                    if not (tr or {}).get("trimmed_um"):
                        continue                                  # nothing to trim: the plain variant is the same layout
                drc, kd, lv, acc = eng.drc_magic("all"), eng.drc_klayout(), eng.lvs(), eng.pin_access()
                ok = drc["count"] == 0 and kd["count"] == 0 and bool(lv.get("match")) and all(v and v["ok"] for v in acc.values())
                rec = {**how, "what": what, "magic_drc": drc["count"], "klayout_drc": kd["count"], "lvs": lv.get("result"), "taken": ok,
                       "trimmed_um": (tr or {}).get("trimmed_um"), "seconds": round(time.time() - t0, 1)}
                self.log.event("block_reused_with_fewer_pins", block=k, **{x: rec[x] for x in ("pins_now_internal", "what", "taken", "magic_drc", "lvs", "trimmed_um")})
                if ok:
                    self.log.md(f"\n- block `{k}`: the layout of the earlier run is taken although its pin list changed: {sorted(gone)} "
                                f"no longer leave the block ({what}; DRC 0, LVS match)")
                    return store.s, rec
            return None, {**how, "taken": False}
        except Exception as e:
            self.log.event("block_reuse_check_failed", block=k, error=repr(e)[:300])
            return None, {**how, "taken": False, "error": repr(e)[:300]}

    def _adapt_arrangement(self, rows):
        """An earlier arrangement for the blocks of NOW: blocks that no longer exist (a sub-circuit that became one synthesized
        block) are taken out, and the blocks it does not know stand where the first of those stood (or at the end of the last row)."""
        cur = set(self.T.blocks) if getattr(self, "T", None) is not None and getattr(self.T, "blocks", None) else None
        if not cur or not rows:
            return rows
        seen = set(re.findall(r"[A-Za-z0-9_]+", json.dumps(rows)))
        gone, new = seen - cur, sorted(cur - seen)
        if not gone and not new:
            return rows
        state = {"put": not new}

        def tok(m):
            n = m.group(0)
            if n in cur:
                return n
            if not state["put"]:
                state["put"] = True
                return " ".join(new)
            return ""

        def fix(x):
            if isinstance(x, list):
                return [y for y in (fix(v) for v in x) if y not in ("", [], None)]
            if not isinstance(x, str):
                return x
            t = re.sub(r"[A-Za-z0-9_]+", tok, x)
            t = re.sub(r"\(\s*\)", "", t)                           # a nest that lost its only guest
            parts = [re.sub(r"\s+", " ", q).strip() for q in t.split("/")]
            return " / ".join(q for q in parts if q)
        out = fix(rows)
        if not state["put"]:                                       # nothing left the arrangement: the new blocks close the last row
            r_ = out
            while isinstance(r_, list) and r_ and isinstance(r_[-1], list):
                r_ = r_[-1]
            if isinstance(r_, list) and r_ and isinstance(r_[-1], str):
                r_[-1] = r_[-1] + " " + " ".join(new)
        self.log.event("seed_floorplan_adapted", gone=sorted(gone), new=new)
        return out

    def _old_arrangement(self, old_dir):
        """The arrangement an earlier run of this design ended with; if that run stopped before its floorplan stage was over, the
        best one its agents tried (fewest nets unrouted in the trial, then the smallest outline), read from its tool calls."""
        try:
            return json.load(open(os.path.join(old_dir, "run_record.json")))["stages"]["top_floorplan"]["rows"]
        except Exception:
            pass
        best = None
        for l in open(os.path.join(old_dir, "tool_calls.jsonl")):
            try:
                c = json.loads(l)
            except Exception:
                continue
            res = c.get("result") or {}
            cands = []
            if c.get("tool") == "arrange_blocks" and isinstance(res.get("metrics"), dict) and res["metrics"].get("arranged"):
                m = res["metrics"]
                tr = m.get("trial_route") or {}
                cands.append((len(set(tr.get("failed", []) + tr.get("still_open_nets", []))), m["area_um2"], m["rows_bottom_to_top"]))
            if c.get("tool") == "pack_blocks":
                cands += [(len(p.get("unrouted_nets") or []), p["area_um2"], p["rows"]) for p in res.get("proposals_tried", []) if p.get("rows")]
            for k in cands:
                if best is None or k[:2] < best[:2]:
                    best = k
        if best is None:
            raise KeyError("no arrangement in the earlier run")
        return best[2]

    def _check_copies(self):
        """Before any arrangement is tried: every block copied into a top-level layout must be drawn exactly as in its own layout,
        and no net that lies inside one block may be open there. Otherwise every trial route reports the same nets as unroutable
        whatever the arrangement (2026-11-29: three designs lost their whole floorplan stage that way). Seconds, no model."""
        T = self.T
        try:
            T.arrange([[b] for b in T.default_block_order()], A.GAP, use="estimate")
            st = StateStore(self.name, os.path.join(self.run_dir, "top_trial", "copy_check"))
            eng = Engine(self.design, st, os.path.join(self.run_dir, "top_trial", "copy_check", "work"))
            T.assemble(st)
            diff = T.verify(eng, self.block_engines)
            con, nb = eng.connectivity(), T.net_blocks()
            inner = sorted(n for n, v in con.items() if not v["connected"] and len(nb.get(n, [])) <= 1 and n not in self.design.pins)
        finally:
            T.pos, T.channels, T.rows, T.cols, T.inside, T.free_left, T.trial = {}, [], None, [], {}, {}, None
        self.log.event("block_copies_checked", geometry_differences=diff[:8], nets_open_inside_one_block=inner[:12])
        if diff or inner:
            raise RuntimeError(f"the blocks copied to the top level are not the block layouts: {diff[:4]}; nets open inside one block: {inner[:8]}")

    def _agents_only(self, stage, what):
        """With the model-free parts off, a top-level step the agents did not do is not done for them: the run stops and says why."""
        if self.cfg.get("model_free_fallback"):
            return
        self.record.setdefault("stages", {}).setdefault(stage, {})["stopped"] = what + " (the model-free completion is off; run_pll.py --model-free turns it on)"
        self.save_record()
        raise RuntimeError(f"{stage}: {what}")

    def _budget_left(self, stage):
        from . import llm as LM
        if LM.over_budget() or LM.FATAL:
            self._agents_only(stage, "the token budget was used up (or the API refused the key) before the agents could work on this stage")

    def top_floorplan(self):
        self._load_top()
        self._check_copies()
        self._budget_left("top_floorplan")
        seeded = ""
        if getattr(self, "_resume", None):                         # a resumed run: the earlier floorplan is the first candidate
            try:
                old = self._adapt_arrangement(self._old_arrangement(self._resume[0]))
                self.stage = "top_floorplan"
                self.T.fit(old, A.GAP, self._mk_trial)
                e = self._record_try("floorplan of the earlier run")
                seeded = (f"\nThe floorplan of the earlier run is in place as a starting point ({e['area_um2']} um2, routed wire {e['wire_um']} um): "
                          f"{json.dumps(e['rows'])}. Keep it unless you find a smaller one whose wires are not much longer.")
            except Exception as ex:
                self.log.event("seed_floorplan_skipped", error=repr(ex)[:200])

        def task(fb, rnd):
            try:
                pas = self.passive_templates() if int(self.cfg.get("reshape_per_block", 2)) > 0 else {}
            except Exception:
                pas = {}
            flex = ""
            if pas:
                sizes = "; ".join(f"{', '.join(v)} ({self.T.blocks[v[0]]['w']} x {self.T.blocks[v[0]]['h']} um)" for k_, v in pas.items() if v)
                flex = f"""
FLEXIBLE BLOCKS. Blocks of resistors and capacitors only can take another shape: {sizes}. They are usually the largest blocks, so
their shape decides how well the outline is filled. When the arrangement leaves an empty area beside such a block, or the block is
much wider or taller than the row or stack it stands in: `block_shapes(block, target_w=..., target_h=...)` lists its other shapes
(more or fewer rows, an unmatched array without dummy units, its components beside or above each other; never larger than now), and
`reshape_block(block, option)` has it laid out again in that shape by its own team (minutes; at most two per block). Do this BEFORE
you fine-tune the arrangement: first `pack_blocks` and `block_shapes` of each flexible block; if a block can become much smaller
(`area_change_pct` of -10 % or more), reshape it to the SMALLEST shape whose width or height suits its neighbours, then `pack_blocks`
again. Of shapes with the same area, take the one that makes a row or a stack even (the same height as the block beside it, the same
width as the block above it). Blocks with transistors keep their layout.
"""
            return f"""Design: **{self.name}**. Stage C, TOP FLOORPLAN (round {rnd}). The {len(self.T.blocks)} block instances are finished layouts
of fixed size. Place them so that the outline is COMPACT (little empty area) and the wires between them are short.
{flex}
1. `get_blocks`: sizes, pins, and which blocks share which nets. `get_designer_notes` for the signal flow and the floorplan notes.
2. Decide the ORDER of the blocks: follow the signal flow as a ring (REF -> PFD -> CP -> LF -> VCO -> buffers -> divider -> PFD);
   blocks that share sensitive nets (VCO control, charge-pump output, bias) are neighbours; noisy blocks (dividers, clock buffers)
   stand at the other end from the loop filter and the charge pump.
3. `pack_blocks(order=[all blocks in your order])`: the engine folds them into rows and STACKS (several sub-rows of low blocks beside a
   tall block, so no area stays empty above the low ones) and NESTS small blocks in the free areas inside the boxes of others (a box
   is not an outline: an L-shaped block has an empty corner). It trial-routes the best two and leaves the smallest one in place.
   Read the measured area, utilization, routed wire and the largest empty areas.
4. Improve it: `arrange_blocks(rows=[...])` with your own change (move a block to another sub-row, swap two blocks, make the sub-rows
   of a stack equally wide), or `pack_blocks` with another order. In `rows` a stack is ONE string, sub-rows bottom to top separated
   by " / ": [["DIV1 DIV2 / PFD CP", "LF"]]. Blocks nested inside the box of another follow it in brackets: "LF(CP DIV3)" (only blocks
   that fit in its `free_areas_inside_um`; best those that share nets with it). Copy `in_place_now` and edit it; never write a row
   from memory. Each call is trial-routed; `largest_empty_areas` says where area is
   lost and how to recover it. Compare by measured area first, then routed wire. `check_rules` and `render` to see it.
   Area is not everything: a nested or tighter arrangement whose wires are much longer is NOT better (rule TF-07, hard: among the
   arrangements within 10 % of the smallest area, the final one must be within 25 % of the shortest wire).
5. `finish_stage` when the hard rules pass; the arrangement in place then is the floorplan (`arrange_blocks` with the rows of the
   best one if the last one tried was worse).
{seeded}
{getattr(self, '_ticket_text', '')}
{PR._feedback(fb)}"""
        rev = lambda rnd, ws: (f"Design: **{self.name}**. Review round {rnd}: the TOP FLOORPLAN. Compact (utilization, the largest empty areas)? "
                               "Every net routable in the trial? Sensitive nets short? Signal flow followed? Noisy blocks away from the quiet "
                               "ones? Start with check_rules, get_metrics, render, get_blocks. Then submit_review."
                               + (f"\n\nWorker's summary (verify it): {ws[:500]}" if ws else ""))
        r = self._loop("top_floorplan", task, rev, lambda: (self.T.spec(), copy.deepcopy(self.T.trial)) if self.T.pos else None,
                       lambda plan: plan and self._set_plan(plan),
                       sig=lambda: json.dumps(self.T.pos, sort_keys=True, default=str) if self.T.pos else None)
        if self.T.pos:
            self._refine("top_floorplan", lambda: (self.T.spec(), copy.deepcopy(self.T.trial)), lambda plan: plan and self._set_plan(plan))
        tr = self.T.trial or {}
        if self.T.pos and (tr.get("failed") or tr.get("still_open_nets")):     # the arrangement in place leaves nets open in the trial route:
            ok = [t for t in getattr(self, "tried", []) if not t["unrouted_nets"]]   # one that the agents tried and that routes fully is better
            if ok:
                pick = min(ok, key=lambda t: (not t["hard_rules_pass"], t["area_um2"]))
                self._set_plan(pick["plan"])
                r["replaced_by_routable"] = {"unrouted_before": sorted(set(tr.get("failed", []) + tr.get("still_open_nets", []))),
                                             "source": pick["source"], "area_um2": pick["area_um2"], "wire_um": pick["wire_um"]}
                self.log.event("floorplan_replaced_by_routable", **r["replaced_by_routable"])
                tr = self.T.trial or {}
        if not self.T.pos:
            self._agents_only("top_floorplan", "the agents produced no arrangement of the blocks")
        if (not self.T.pos or tr.get("failed") or tr.get("still_open_nets")) and self.cfg.get("model_free_fallback"):   # the engine's own packing
            keep = (self.T.spec(), copy.deepcopy(self.T.trial)) if self.T.pos else None
            done = []
            for c in self.T.pack()[:3]:
                self.T.fit(c["rows"], A.GAP, self._mk_trial)
                done.append((self.T.metrics()["area_um2"], len(self.T.trial["failed"]) + len(self.T.trial["still_open_nets"]),
                             (self.T.spec(), copy.deepcopy(self.T.trial))))
                if done[-1][1] == 0:
                    break
            good = [d for d in done if d[1] == 0]
            if good:
                self._set_plan(min(good)[2])
                r["fallback"] = "the engine's packing (the agents' arrangement was missing or could not be routed in the trial)"
            elif keep:
                self._set_plan(keep)
            else:
                self._set_plan(min(done, key=lambda d: (d[1], d[0]))[2])
                r["fallback"] = "the engine's packing (the agents produced no arrangement)"
        r["rows"], r["metrics"], r["plan"] = self.T.rows, self.T.metrics(), self.T.spec()
        r["tried"] = [{k: t[k] for k in ("source", "rows", "area_um2", "utilization", "aspect", "wire_um", "unrouted_nets", "hard_rules_pass")}
                      for t in getattr(self, "tried", [])]
        self.save_record()
        return r

    def _adopt_top(self):
        """A resumed run whose earlier run stopped at the top level (nets left open, budget, a crash): the agents' own top-level
        layout of that run is taken over as it is, the engine finishes it (`_complete_top`: open nets, pin labels) and the run goes
        on to sign-off. No model call. Only when the blocks are still the same layouts and every net is connected afterwards;
        otherwise nothing is kept and the stages run as usual. -> True if adopted."""
        old = (getattr(self, "_resume", None) or (None,))[0]
        if not old or os.path.abspath(old) == os.path.abspath(self.run_dir) or os.environ.get("OLA_ADOPT_TOP", "1") == "0":
            return False
        try:
            orec = json.load(open(os.path.join(old, "run_record.json")))
            if (orec.get("signoff") or {}).get("clean") is not None:          # that run reached sign-off: a resume asks for new work
                return False
            import glob
            snaps = sorted(glob.glob(os.path.join(old, "top", "snapshots", "*_top_routing_*.json")))
            gap = (((orec.get("stages") or {}).get("top_floorplan") or {}).get("plan") or {}).get("gap", A.GAP)
            if not snaps:
                return False
            self.stage = "top_routing"
            self._load_top()
            self.store = StateStore(self.name, os.path.join(self.run_dir, "top"))
            self.eng = Engine(self.design, self.store, os.path.join(self.run_dir, "top", "work"))
            self.tb = TL.Toolbox(self.design, self.store, self.eng, os.path.join(self.run_dir, "top"), self.log, self.lock)
            self.tb.stage, self.tb.top_level = "routing", True
            sig = lambda st: sorted(json.dumps([x.get("block"), x["net"], x.get("layer") or x.get("type"), x.get("rect") or [x.get("x"), x.get("y")]])
                                    for x in st["wires"] + st["vias"] if x.get("block"))
            best = None
            for f in reversed(snaps[-6:]):                                    # the newest state with the fewest open nets
                st = json.load(open(f))
                top = st.get("top") or {}
                if not top.get("rows"):
                    continue
                self.T.arrange(top["rows"], gap, use=top.get("use"))
                ref = StateStore(self.name, os.path.join(self.run_dir, "top", "adopt_check"))
                self.T.assemble(ref)
                if sig(ref.s) != sig(st) or sorted(ref.s["components"]) != sorted(st["components"]) or any(
                        ref.s["components"][c]["box"] != st["components"][c].get("box") for c in ref.s["components"]):
                    self.log.event("adopt_top_skipped", snapshot=os.path.basename(f), why="the blocks of this run are not the layouts that state was routed on")
                    continue
                self.store.s = st
                self.store.version += 1
                n_open = sum(1 for v in self.eng.connectivity().values() if not v["connected"])
                if best is None or n_open < best[0]:
                    best = (n_open, f, top)
                if n_open == 0:
                    break
            if best is None:
                return False
            n_open, f, top = best
            self.T.arrange(top["rows"], gap, use=top.get("use"))
            self.store.s = json.load(open(f))
            self.store.version += 1
            if self.T.verify(self.eng, self.block_engines):
                return False
            self.store.snapshot("adopted")
            self._complete_top()
            con = self.eng.connectivity()
            still = sorted(n for n, v in con.items() if not v["connected"])
            self.log.event("adopt_top", snapshot=os.path.relpath(f, C.RUNS_DIR), open_before=n_open, open_after=len(still))
            if still:
                return False
            ofp = (orec.get("stages") or {}).get("top_floorplan") or {}
            fp = {k: ofp[k] for k in ("passed", "n_rounds", "rounds", "final_rules", "tried") if k in ofp}
            fp.update(rows=self.T.rows, metrics=self.T.metrics(), plan=self.T.spec(), adopted_from=os.path.basename(old))
            self.record["stages"]["top_floorplan"] = fp
            ort = (orec.get("stages") or {}).get("top_routing") or {}
            r = {k: ort[k] for k in ("n_rounds", "rounds") if k in ort}
            r.update(passed=False, adopted_from=os.path.basename(old), final_rules=K.summarise(self.rule_results("top_routing")),
                     built_by=f"agents (run {os.path.basename(old)}), finished by the engine without a model"
                              if n_open else f"agents (run {os.path.basename(old)})",
                     open_nets_closed_by_the_engine=n_open)
            self.record["stages"]["top_routing"] = r
            self._finish_top_routing(r)
            return True
        except Exception as e:
            self.log.event("adopt_top_error", error=repr(e)[:300], traceback=__import__("traceback").format_exc()[-1200:])
            return False

    def top_routing(self):
        self._budget_left("top_routing")
        self.store = StateStore(self.name, os.path.join(self.run_dir, "top"))
        self.eng = Engine(self.design, self.store, os.path.join(self.run_dir, "top", "work"))
        self.tb = TL.Toolbox(self.design, self.store, self.eng, os.path.join(self.run_dir, "top"), self.log, self.lock)
        self.tb.stage = "routing"
        self.tb.top_level = True                                  # stubs of match_length are plain wires here: no block track is pulled out
        self.T.assemble(self.store)
        diff = self.T.verify(self.eng, self.block_engines)
        if diff:
            raise RuntimeError(f"the copied blocks do not reproduce the block geometry: {diff[:4]}")
        self.store.snapshot("assembled")

        def task(fb, rnd):
            return f"""Design: **{self.name}**. Stage D, TOP ROUTING (round {rnd}). The blocks are placed and already routed inside. Connect them.

1. `get_top_nets`: the nets between blocks with their class, and the default track order. `get_designer_notes` gives the rule of each net.
2. Decide the ORDER of the nets on the channel tracks (first = lowest track, nearest to the blocks = shortest pin columns): sensitive nets
   first, the two nets of a matched pair next to each other, then a supply or bias net as a shield, signals, clocks last. Never a clock
   on the track next to a sensitive net. Supplies 1.0 um wide (the default).
3. `route_top(order=[...])` routes every net between blocks and labels the pins. Pins that share a height range are joined over the
   blocks on met5 (the order does not matter for them); the order sets the tracks of the nets that need a channel. Every channel is
   exactly as high as the tracks that were used in the floorplan's trial route (`get_top_nets` lists them), plus one spare.
   Read the report: `how` each net was routed, its length, `failed` and `still_open_nets`.
4. A net that failed: `get_net_info(net)`, then `route_top(nets=[net])` again after `clear_top_routes(net)`, or draw it by hand with
   `route` (met3 vertical, met4 horizontal; a via is placed where they cross on the same net).
5. `run_drc('all')`, `run_lvs`, `check_rules`. Fix LVS first, then DRC, then the warnings (to change the track order: `clear_top_routes()`
   then `route_top(order=[...])`).
   MATCHED NET PAIRS ({self.design.matched_net_pairs() or 'none'}): `get_metrics` lists each pair with its routed length. The two nets of
   a pair must be routed the same way and be equally long: `match_length(net_a, net_b)` closes a small difference; a large one means
   the two were routed differently: `clear_top_routes` of both, then `route_top(nets=[a, b])` so they are routed together.
   Equal length is not yet equal capacitance: `check_rules` (TR-11) compares the EXTRACTED capacitance of each pair, and
   `match_capacitance(net_a, net_b)` lengthens the lighter net until they agree.
6. `finish_stage` when the hard rules pass.
{PR._feedback(fb)}"""
        rev = lambda rnd, ws: (f"Design: **{self.name}**. Review round {rnd}: the TOP ROUTING of the whole {H.KIND_WORD.get(self.design.d.get('level'), 'design')}. Every net connected, LVS and DRC clean? "
                               "Sensitive nets shielded from clocks on the tracks? Matched pairs equal? Supplies wide? Start with check_rules, "
                               "get_metrics, get_top_nets, render. Then submit_review." + (f"\n\nWorker's summary (verify it): {ws[:500]}" if ws else ""))
        r = self._loop("top_routing", task, rev, lambda: self.store.snapshot("top_routing_round"), lambda p: self.store.restore(p),
                       sig=lambda: layout_signature(self.store.s))
        self._refine("top_routing", lambda: self.store.snapshot("top_routing_refine"), lambda p: self.store.restore(p))
        self._complete_top()                                      # the last-resort router first: it keeps everything the agents routed
        con = self.eng.connectivity()
        if any(not v["connected"] for v in con.values()):         # the agents left nets open: complete them in the default order
            self._agents_only("top_routing", "the agents left nets open after the review loop: " + ", ".join(sorted(n for n, v in con.items() if not v["connected"])[:12]))
            rep = self.T.route(self.eng)
            r["fallback"] = {"what": "open nets after the review loop were routed in the default order", "routed": [x["net"] for x in rep["routed"]],
                             "failed": rep["failed"], "still_open": rep["still_open_nets"]}
            if rep["still_open_nets"]:                            # still open: everything again exactly as in the floorplan's trial route
                self.T.assemble(self.store)
                rep = self.T.route(self.eng)
                r["fallback"] = {"what": "the top level was routed again from scratch in the default order (the order of the trial route)",
                                 "failed": rep["failed"], "still_open": rep["still_open_nets"]}
            if rep["still_open_nets"] and isinstance(self.T.use, dict):   # last resort: a track for every net in every channel
                sp = self.T.spec()
                self.T.arrange(sp["rows"], sp["gap"], use=None)
                self.T.assemble(self.store)
                rep = self.T.route(self.eng)
                r["fallback"] = {"what": "channels widened to a track for every net, then routed in the default order",
                                 "failed": rep["failed"], "still_open": rep["still_open_nets"]}
            self._complete_top()
        return self._finish_top_routing(r)

    def _finish_top_routing(self, r):
        # The top level is final now: cut every wire back to its last connection. Above all the pin columns of the blocks, which run
        # the full block height so that the top level could reach them from either side and are used at one place only.
        try:
            n_before = sum(max(w["rect"][2] - w["rect"][0], w["rect"][3] - w["rect"][1]) for w in self.store.s["wires"])
            with self.lock:
                t = self.tb.trim_wires()
            r["trim"] = {**{k: v for k, v in t.items() if k != "largest"}, "wire_um_before": round(n_before, 1)}
            self.log.event("trim_wires", **r["trim"])
        except Exception as e:
            r["trim"] = {"error": repr(e)[:300]}
        r["tracks"] = [[n for _, n, _ in ch] for ch in self._trunks()]
        r["top_wire_um"] = round(sum(self._top_lengths().values()), 1)
        r["top_wire_by_layer_um"] = {}
        for w in self._top_wires():
            r["top_wire_by_layer_um"][w["layer"]] = round(r["top_wire_by_layer_um"].get(w["layer"], 0.0) + max(w["rect"][2] - w["rect"][0], w["rect"][3] - w["rect"][1]), 1)
        self.save_record()
        return r

    def signoff(self):
        self.stage = "verification"
        self.log.event("progress", text="sign-off of the whole design: DRC, LVS, extraction")
        eng, name = self.eng, self.name
        out_dir = os.path.join(self.run_dir, "signoff")
        os.makedirs(out_dir, exist_ok=True)
        so = {}
        try:
            so["drc_magic"] = eng.drc_magic("all")
            so["lvs"] = eng.lvs()
            so["drc_klayout"] = eng.drc_klayout()
            W, top, files = eng.extract_run(rc=False, pex=True)
            from .engine import net_caps
            Cn, pair = net_caps(files["pex"])
            D = self.design
            so["extract"] = {"net_C_fF": {n: round(v, 2) for n, v in sorted(Cn.items()) if n in D.nets and D.net_type(n) != "supply"},
                             "sensitive_net_C_fF": {n: round(Cn.get(n, 0.0), 2) for n in D.nets if D.nets[n].get("sensitive") and n in Cn},
                             "matched_net_pairs": [{"nets": p, "C_fF": [round(Cn.get(p[0], 0.0), 2), round(Cn.get(p[1], 0.0), 2)],
                                                    "diff_pct": round(abs(Cn.get(p[0], 0.0) - Cn.get(p[1], 0.0)) / max(Cn.get(p[0], 0.0), Cn.get(p[1], 0.0), 1e-9) * 100, 1)}
                                                   for p in D.matched_net_pairs() if p[0] in Cn and p[1] in Cn]}
            for k, f in files.items():
                shutil.copy(f, os.path.join(out_dir, f"extracted_{k}.spice"))
            shutil.copy(os.path.join(W, "schematic_lvs.spice"), os.path.join(out_dir, "schematic_lvs.spice")) if os.path.exists(os.path.join(W, "schematic_lvs.spice")) else None
            gds, _, _ = eng.write_gds("all")
            shutil.copy(gds, os.path.join(out_dir, f"{name}.gds"))
            Wt, _ = eng.build("all", tag="final")
            shutil.copy(os.path.join(Wt, f"{eng.top_name('all')}.mag"), os.path.join(out_dir, f"{name}.mag"))
            eng.render_gds(os.path.join(out_dir, f"{name}.png"), "all", maxpx=2400)
            render_blocks(self.T, self.design, os.path.join(out_dir, f"{name}_floorplan.png"), self._noisy_sensitive())
        except Exception as e:
            so["error"] = repr(e)
        bb = eng.layout_bbox()
        if bb:
            devA = sum((d["w"] * d["l"] * d["m"]) if d["type"] != "res" else 0.35 * d["l"] for d in self.top["devices"].values())
            so["size"] = {"w_um": round(bb[2] - bb[0], 2), "h_um": round(bb[3] - bb[1], 2), "area_um2": round((bb[2] - bb[0]) * (bb[3] - bb[1]), 1),
                          "device_area_um2": round(devA, 1)}
        so["counts"] = {"devices": len(self.top["devices"]), "nets": len(self.top["nets"]), "components": len(self.store.s["components"]),
                        "wires": len(self.store.s["wires"]), "vias": len(self.store.s["vias"]),
                        "dummies": sum(len(eng.gen(c)["dummies"]) for c in self.store.s["components"])}
        so["rules"] = {"top_floorplan": self.rules_top_floorplan(), "top_routing": self.rules_top_routing() if "error" not in so else []}
        so["clean"] = bool(so.get("lvs", {}).get("match")) and so.get("drc_magic", {}).get("count") == 0 and so.get("drc_klayout", {}).get("count") == 0
        try:
            self.log.event("progress", text=f"sign-off: Magic DRC {so.get('drc_magic', {}).get('count')}, KLayout DRC {so.get('drc_klayout', {}).get('count')}, "
                           f"LVS {'match' if so.get('lvs', {}).get('match') else 'NO match'}; now the post-route simulation (schematic against the extracted netlists)")
        except Exception:
            pass
        self.post_route(so, out_dir)
        json.dump(so, open(os.path.join(out_dir, "signoff.json"), "w"), indent=1, default=str)
        json.dump(self.store.s, open(os.path.join(out_dir, "layout_state.json"), "w"))
        self.record["signoff"] = so
        self.save_record()
        return so

    def post_route(self, so, out_dir):
        """Stage: post-route. The parasitic netlist of the finished layout (C, and R+C when asked for) simulated against the schematic."""
        t0 = time.time()
        st = {"ran": False}
        self.record["stages"]["post_route"] = st
        pex = os.path.join(out_dir, "extracted_pex.spice")
        if not self.cfg.get("postsim", True):
            st["note"] = "switched off (--no-postsim)"
        elif not so.get("lvs", {}).get("match") or not os.path.exists(pex):
            st["note"] = "not run: the layout is not LVS clean (a simulation of a wrong circuit says nothing)"
        else:
            try:
                from . import hiersim as HS
                PS = HS.of(self.name)
                sim = self.post_sim() if self.tb is not None else self.post_sim(pex=pex, cwd=os.path.join(out_dir, "sim"))
                mode = self.cfg.get("postsim_rc") or "off"
                if sim is not None and mode in ("quick", "full"):
                    _, _, files = self.eng.extract_run(rc=True, pex=False)
                    if "rc" in files:
                        rc = os.path.join(out_dir, "extracted_rc.spice")
                        shutil.copy(files["rc"], rc)
                        st["rc_netlist_resistors"] = sum(1 for l in open(rc) if l.startswith("R"))
                        sim = PS.add_view(sim, self.name, "rc", rc, os.path.join(out_dir, "sim"), quick=mode == "quick")
                    else:
                        st["rc_extraction"] = self.eng.rc_error or "no R+C netlist"
                if sim is None:
                    st["note"] = "no testbench for this design (designs/<name>/testbench.json), or ngspice is not installed"
                else:
                    rules = self.rules_post_route(sim)
                    so["postsim"] = sim
                    so["rules"]["post_route"] = rules
                    st.update(ran=True, views=sim["views"], compare=sim["compare"], most_wire_capacitance_fF=sim["most_wire_capacitance_fF"],
                              rules=[{k: r.get(k) for k in ("id", "status", "severity", "threshold")} for r in rules],
                              passed=not [r for r in rules if r["status"] in ("FAIL", "WARN")])
                    json.dump(sim, open(os.path.join(out_dir, "postsim.json"), "w"), indent=1)
            except Exception as e:
                st["error"] = repr(e)[:300]
        st["seconds"] = round(time.time() - t0, 1)
        self.log.event("stage_done", stage="post_route", ran=st["ran"], seconds=st["seconds"])
        try:                                                # one line for whoever watches the run (ola/progress.py)
            parts = []
            for v_, c_ in (st.get("compare") or {}).items():
                if not isinstance(c_, dict):
                    continue
                if c_.get("error"):
                    parts.append(f"{v_}: {str(c_['error'])[:90]}")
                elif "over_limit" in c_:
                    ov = c_.get("over_limit") or {}
                    parts.append(f"{v_}: " + ("over the limit: " + ", ".join(f"{m_} {x_.get('change_pct')} %" for m_, x_ in ov.items()) if ov else "within the limits"))
            if parts:
                self.log.event("progress", text="post-route simulation against the schematic: " + "; ".join(parts))
        except Exception:
            pass
        return st

    def resume(self, old_run_dir, repartition=False):
        """Start from an earlier run of the same design: its partition is taken over (the architecture stage is not repeated) and
        every block layout it finished clean is reused when the block design is unchanged. Everything else runs again.
        repartition: the architecture stage runs again from today's default partition; the blocks it leaves unchanged are still reused."""
        old = os.path.abspath(old_run_dir)
        rec = json.load(open(os.path.join(old, "run_record.json")))
        if repartition:
            self.record["resumed_from"] = {"run_dir": old, "taken_over": [], "blocks_reused": []}
            self._repartition = True
        else:
            ap = os.path.join(old, "apr_state.json")
            if os.path.exists(ap):                            # synthesized blocks of that run: the design as it was after them
                st_ = json.load(open(ap))
                for k_, v_ in st_["top"].items():
                    self.top[k_] = v_
                self.hier["tree"], self.hier["_devs"], self.apr = st_["hier_tree"], self.top["devices"], st_["apr"]
                if st_.get("hier_apr"):
                    self.hier["apr"] = st_["hier_apr"]
                self._save_apr()
            self.partition = json.load(open(os.path.join(old, "partition.json")))
            if H.check_partition(self.hier, self.top["devices"], self.partition):
                raise RuntimeError(f"the partition of {old} does not fit this design any more")
            self.record["stages"]["architecture"] = rec["stages"].get("architecture")
            self.record["resumed_from"] = {"run_dir": old, "taken_over": ["architecture"], "blocks_reused": []}
            json.dump(self.partition, open(os.path.join(self.run_dir, "partition.json"), "w"), indent=1)
        self._resume = (old, rec.get("stages", {}).get("blocks", {}).get("blocks", {}))
        if int(self.cfg.get("area_rounds", 0)) > 0:           # the earlier floorplan of these blocks wasted area: say so in the first floorplan task
            from . import debug as DBG
            t_ = DBG.area_ticket(rec, float(self.cfg.get("debug_min_occupied", 0.85)))
            if t_:
                self._ticket_text = DBG.text(t_)
                self.record["resumed_from"]["area_ticket"] = {"occupied_before": t_["evidence"]["occupied_share_of_outline"], "area_before_um2": t_["evidence"]["area_um2"]}

    def run(self):
        t0 = time.time()
        self.log.event("progress", text="run starts (hierarchical flow: architecture, blocks, top floorplan, top routing, sign-off, post-route simulation)")
        try:
            if not getattr(self, "_resume", None) or getattr(self, "_repartition", False):
                self.architecture()
            elif self.cfg.get("digital_round") and not self.apr:   # a resumed run: its partition stays, the digital parts are decided now
                prev = self.record["stages"].get("architecture")
                r_ = self.architecture(digital_only=True)
                self.record["stages"]["architecture"] = {**(prev or {}), "digital_round": r_, "synthesized_blocks": r_.get("synthesized_blocks")}
                json.dump(self.partition, open(os.path.join(self.run_dir, "partition.json"), "w"), indent=1)
                self.save_record()
            self.blocks()
            if not self._adopt_top():
                self.top_floorplan()
                try:
                    self.align_apr_pins()                     # the pins of synthesized blocks move to where their nets go
                except Exception as e:
                    self.log.event("align_pins_error", error=repr(e)[:400])
                self.top_routing()
            self.signoff()
            if int(self.cfg.get("debug_rounds", 0)) > 0:
                try:
                    self.debug()
                except Exception as e:
                    self.log.event("debug_error", error=repr(e)[:400])
                    self.record.setdefault("stages", {}).setdefault("debug", {})["error"] = repr(e)[:400]
            if int(self.cfg.get("area_rounds", 0)) > 0:
                try:
                    self.debug_area()
                except Exception as e:
                    self.log.event("debug_area_error", error=repr(e)[:400])
        finally:
            from . import llm as _L
            self.record["llm"] = _L.status()              # whole process, blocks included (hosted API: input / cached / output tokens)
            self.record["wall_clock_s"] = round(time.time() - t0, 1)
            self.save_record()
            try:
                write_report(self.run_dir)
            except Exception as e:
                self.log.event("report_error", error=repr(e))
            try:
                so_ = self.record.get("signoff") or {}
                self.log.event("run_done", text=f"{'DRC and LVS clean' if so_.get('clean') else 'NOT clean'}, {time.time() - t0:.0f} s; files in {self.run_dir}")
            except Exception:
                pass
        return self.record


HIER_ENGINE = """
## The top level of a hierarchical design

- The design is cut into BLOCKS. A block is a finished layout of fixed size (laid out by its own team); a sub-circuit that is used
  several times is one layout with several instances.
- Floorplan: ROWS, bottom row first. A row holds COLUMNS from left to right. A column is one block, or a STACK: several sub-rows of
  low blocks on top of each other, so that they fill the height of a tall block beside them instead of leaving empty area above.
  Above every row lies a routing CHANNEL; between the sub-rows of a stack lie small channels of their own.
- The BOX of a block is not its outline. A block made of a large part and a small part (a capacitor array with a resistor beside it)
  has empty rectangles inside its box; small blocks can be NESTED there, so the outlines interlock instead of leaving the corner
  empty. A nested block is joined to the others by met5 wires over the blocks, through the channels of its host where nothing of the
  host is in the way, or by a riser beside it.
- An arrangement is always trial-routed. Every channel is then made exactly as high as the tracks in use (a channel nobody needs has
  no height), so the reported outline and wire length are the real ones.
- Routing: every pin of a block is a vertical met3 column that runs the full height of the block.
  - Pins that share a height range (blocks of one sub-row; a sub-row and the tall block beside it) are joined by a single horizontal
    met5 wire OVER the blocks, crossing the pin columns (a via stack at each). It may pass over capacitors, resistors and unmatched
    devices; never over matched devices; a clock never over a component that carries a sensitive net. This is the shortest
    connection: its length is the distance between the pin columns.
  - Sub-rows of one stack, and neighbouring rows, are joined by a met4 trunk on a track of the channel between them; the pin columns
    are lengthened up or down to it.
  - Blocks further apart: a trunk near each, joined by a met3 riser at the nearest free place. These are the long wires.
  So blocks in the same sub-row or beside each other are joined by the shortest wire, blocks above each other by a short one.
- Tracks of a channel are numbered from the bottom (nearest to the blocks below). Neighbouring tracks couple to each other.
"""


# ============================================================================ pictures and report
def render_blocks(Tp, design, path, noisy_quiet=((), ()), px=1100):
    from PIL import Image, ImageDraw
    from .render import _font
    noisy, quiet = noisy_quiet
    img = Image.new("RGB", (px, px), "white")
    d = ImageDraw.Draw(img)
    f, fs = _font(16), _font(12)
    if not Tp.pos:
        d.text((40, 40), "no arrangement yet (arrange_blocks)", fill="black", font=f)
        img.save(path)
        return path
    m = Tp.metrics()
    Wd, Hh = m["bbox_um"]
    M = 60
    sc = (px - 2 * M) / max(Wd, Hh)
    X = lambda x: M + x * sc
    Y = lambda y: px - M - y * sc
    for ch in Tp.channels:
        if ch["y1"] - ch["y0"] <= 0:
            continue
        d.rectangle([X(ch["x0"]), Y(ch["y1"]), X(ch["x1"]), Y(ch["y0"])], fill=(228, 228, 228))
        if (ch["y1"] - ch["y0"]) * sc >= 11:
            d.text((X(ch["x0"]) + 4, Y(ch["y1"]) + 1), f"{ch['id']}: {len(ch['nets'])} tracks", fill=(90, 90, 90), font=fs)
    for b, (x, y) in Tp.pos.items():
        v = Tp.blocks[b]
        col = (200, 40, 40) if b in noisy else (40, 80, 200) if b in quiet else (40, 40, 40)
        d.rectangle([X(x), Y(y + v["h"]), X(x + v["w"]), Y(y)], fill=(245, 240, 225), outline=col, width=3)
        ty = Y(y + v["h"]) + 4
        for i, t in enumerate([b, f"{v['w']:.0f} x {v['h']:.0f} um", v["template"] if v["template"] != b else ""]):
            if t and ty + 14 < Y(y) and X(x) + 6 + len(t) * 7 < X(x + v["w"]) + 40:
                d.text((X(x) + 5, ty), t, fill="black", font=f if i == 0 else fs)
                ty += 20 if i == 0 else 15
    d.rectangle([X(0), Y(Hh), X(Wd), Y(0)], outline=(200, 0, 0), width=2)
    d.text((X(0), Y(Hh) - 20), f"outline {Wd:.0f} x {Hh:.0f} um, aspect {m['aspect_w_over_h']}, utilization {m['utilization']}", fill=(200, 0, 0), font=fs)
    img.save(path)
    return path


def write_report(run_dir):
    r = json.load(open(os.path.join(run_dir, "run_record.json")))
    so, st = r.get("signoff", {}), r.get("stages", {})
    L = [f"# OpenLayout-A hierarchical run: {r['design']}", "", f"Run folder: `{run_dir}`. Model: {r.get('model')}. "
         + (f"Back end: {r.get('provider')}, reasoning effort {r.get('reasoning_effort')}; whole run incl. blocks: {r.get('llm', {}).get('calls')} model calls, "
          f"{r.get('llm', {}).get('input')} input tokens ({r.get('llm', {}).get('cached')} cached), {r.get('llm', {}).get('output')} output tokens"
          + ("; TOKEN BUDGET USED UP" if r.get('llm', {}).get('budget_used_up') else "")
          + (f"; API ERROR: {r.get('llm', {}).get('fatal_error')}" if r.get('llm', {}).get('fatal_error') else "") + ". "
          if r.get('provider') not in (None, 'local') else "")
         + f"Wall-clock {r.get('wall_clock_s')} s; {r.get('stats', {}).get('llm_calls')} model calls, {r.get('stats', {}).get('tokens_total')} tokens "
         f"at the top level (the block runs count their own; see the block table).", "",
         "## Result", "", "| Check | Result |", "|---|---|",
         f"| Magic DRC | {so.get('drc_magic', {}).get('count')} |", f"| KLayout DRC (sky130A_mr.drc) | {so.get('drc_klayout', {}).get('count')} |",
         f"| netgen LVS (whole PLL, flat) | {so.get('lvs', {}).get('result')} {so.get('lvs', {}).get('devices_layout_vs_schematic', '')} |",
         f"| Size | {so.get('size')} |", f"| Counts | {so.get('counts')} |"]
    if so.get("error"):
        L.append(f"| Sign-off error | {so['error']} |")
    a = st.get("architecture", {})
    L += ["", "## Stages", "", "| Stage | Passed review | Rounds | Remaining issues | Fallback |", "|---|---|---|---|---|"]
    for s in ("architecture", "top_floorplan", "top_routing"):
        x = st.get(s, {})
        L.append(f"| {s} | {'yes' if x.get('passed') else 'NO'} | {x.get('n_rounds')} | {[i['id'] for i in x.get('remaining_issues', [])]} | {x.get('fallback', '')} |")
    L += ["", f"Architecture: {len(a.get('partition', []))} blocks; changed from the default partition: {a.get('changed_from_default')}.", "",
          "## Blocks", "", "| Layout | Devices | Instances | Built by | Attempts (clean / pins reachable, review rounds) | Seconds |", "|---|---|---|---|---|---|"]
    for k, v in st.get("blocks", {}).get("blocks", {}).items():
        at = "; ".join((f"{'clean' if x.get('clean') else 'NOT clean'} / {'ok' if x.get('pins_reachable') else 'NO'}, DRC {x.get('magic_drc')}/{x.get('klayout_drc')}, "
                        f"LVS {'match' if 'uniquely' in str(x.get('lvs')) else x.get('lvs')}, rounds {x.get('review_rounds')}") if "error" not in x else x["error"][:80]
                       for x in v.get("attempts", []))
        L.append(f"| `{k}` | {v['devices']} | {len(v['instances'])} | {v.get('built_by')} | {at} | {v.get('seconds')} |")
    b = st.get("blocks", {})
    L += ["", f"Blocks: {b.get('wall_clock_s')} s wall-clock for {b.get('sum_of_block_seconds')} s of block work. Built by the agents: "
          f"{len(b.get('by_agents', []))}; by the scripted fallback: {b.get('by_scripted_fallback')}."]
    fp = st.get("top_floorplan", {})
    L += ["", "## Top level", "", f"Rows (bottom to top): {fp.get('rows')}", "", f"Floorplan metrics: {json.dumps({k: v for k, v in (fp.get('metrics') or {}).items() if k in ('bbox_um', 'area_um2', 'aspect_w_over_h', 'utilization', 'nets_between_rows')})}",
          "", f"Channel tracks (bottom to top): {st.get('top_routing', {}).get('tracks')}"]
    ex = so.get("extract", {})
    if ex:
        L += ["", "## Extracted parasitics (C only)", "", f"Sensitive nets (fF): {ex.get('sensitive_net_C_fF')}", "",
              "| Matched net pair | C (fF) | Difference |", "|---|---|---|"]
        L += [f"| {p['nets'][0]} / {p['nets'][1]} | {p['C_fF'][0]} / {p['C_fF'][1]} | {p['diff_pct']} % |" for p in ex.get("matched_net_pairs", [])]
    if so.get("postsim"):
        from . import hiersim as HS
        L += ["", "## Post-route simulation", ""] + HS.of(r["design"]).table(so["postsim"])
    elif st.get("post_route"):
        L += ["", "## Post-route simulation", "", f"Not available: {st['post_route'].get('note') or st['post_route'].get('error')}"]
    bl = st.get("blocks", {}).get("blocks", {})
    if any("module" in v for v in bl.values()):
        L += ["", "## Modules: each block extracted alone inside the schematic of the whole design", "",
              "RT-19: the bench of the whole design with one block extracted (C, and R+C) and all others schematic. A block the bench does not "
              "exercise is judged by its parasitics only. A block over the limit gets a debugger ticket and is laid out again; the new layout "
              "is kept only when its gap is smaller.", "",
              "| Block | Output frequency change by this block alone | by view | Wire C on switching nets (fF) | Supply path, pin to device (Ohm, max) | Debugger |",
              "|---|---|---|---|---|---|"]
        for k, v in bl.items():
            m = v.get("module") or {}
            dbg = "; ".join(f"reopened at the {a_.get('reopened_at')} ({', '.join(a_.get('causes') or [])}): {a_.get('gap_before_pct')} % -> "
                            f"{a_.get('gap_after_pct')} %, {'kept' if a_.get('accepted') else 'not kept'}" + (f" ({a_['error'][:60]})" if a_.get("error") else "")
                            for a_ in (v.get("debug") or [])) or "-"
            gap_ = "not exercised by the bench" if m.get("exercised") is False else (f"{m.get('f_out_change_pct')} %" if m.get("f_out_change_pct") is not None else str(m.get("error", "-"))[:60])
            L.append(f"| `{k}` | {gap_} | {m.get('change_pct_by_view') or '-'} | {m.get('switching_wire_C_fF')} | {m.get('supply_paths_ohm') or '-'} | {dbg} |")
    dg = st.get("debug") or {}
    if dg.get("rounds") or dg.get("ended") or dg.get("error"):
        L += ["", "## Debugger after sign-off", ""]
        for rd_ in dg.get("rounds", []):
            L.append(f"- round {rd_['round']}: the whole design {rd_.get('f_out_change_pct')} % ({rd_.get('view')}). Tickets: "
                     + ("; ".join(f"{t_['owner']['level']} {t_['owner'].get('block') or ''} ({', '.join(t_['causes'])}; {t_['expected_gain']})" for t_ in rd_.get("tickets", [])) or "none")
                     + (f". Reopened `{rd_['block']}`: {rd_['attempt'].get('gap_before_pct')} % -> {rd_['attempt'].get('gap_after_pct')} % alone" if rd_.get("block") else "")
                     + (f"; whole design afterwards {rd_.get('f_out_change_pct_after')} %" if "f_out_change_pct_after" in rd_ else "")
                     + f". Result: {rd_.get('result')}.")
        L.append(f"- ended: {dg.get('ended') or dg.get('error')}.")
    L += ["", "## Rules at sign-off", ""]
    for s, rs in (so.get("rules") or {}).items():
        L += [f"**{s}**: " + ", ".join(f"{x['id']} {x['status']}" for x in rs), ""]
    L += ["## Files", "", f"`signoff/{r['design']}.gds`, `.mag`, `.png`, `{r['design']}_floorplan.png`, `signoff/signoff.json`, `signoff/layout_state.json`, "
          "`blocks/<name>/agent_<k>/` (each block's own run with its report), `transcript.md`, `events.jsonl`, `llm_calls.jsonl`, `tool_calls.jsonl`."]
    open(os.path.join(run_dir, "report.md"), "w").write("\n".join(L) + "\n")
