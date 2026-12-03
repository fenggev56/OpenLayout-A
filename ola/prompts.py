"""System and task prompts of the two agents. Each stage loads only its own principle file."""
import json, os

from . import config as C
from . import pdk

STAGE_FILE = {"analysis": "01_analysis.md", "floorplan": "02_floorplan.md", "placement": "03_placement.md",
              "routing": "04_routing.md", "verification": "05_verification.md",
              "architecture": "06_hierarchy.md", "top_floorplan": "06_hierarchy.md", "top_routing": "06_hierarchy.md"}
SECTION = {"architecture": "## Architecture", "top_floorplan": "## Top-level floorplan", "top_routing": "## Top-level routing"}


def principles(stage):
    txt = open(os.path.join(C.PRINCIPLES_DIR, STAGE_FILE[stage])).read()
    if stage in SECTION:                               # one file, three stages: the intro plus this stage's own table
        head, rest = txt.split("\n## ", 1)
        part = next(p for p in ("## " + rest).split("\n## ") if ("## " + p if not p.startswith("## ") else p).startswith(SECTION[stage]))
        txt = head + "\n" + (part if part.startswith("## ") else "## " + part)
    return txt


SKILLS = {"floorplan": ("passive_shapes", "datapath", "matching", "parasitics", "current_paths"), "placement": ("passive_shapes", "matching", "parasitics"),
          "routing": ("matching", "datapath", "parasitics", "current_paths"), "top_floorplan": ("datapath", "matching", "passive_shapes", "parasitics"),
          "top_routing": ("matching", "datapath", "parasitics"),
          "debug": ("debugging", "current_paths")}


SKILL_DIR = os.path.join(C.ROOT, "skills")


def _words(design):
    """(level, words of category / name / title, the longer text of the design) in lower case."""
    import re
    d = design.d if hasattr(design, "d") else (design or {})
    blk = d.get("block") or {}
    short = " ".join(str(x) for x in (d.get("category"), d.get("name"), d.get("title"), blk.get("template"), blk.get("cell"))).lower()
    long_ = short + " " + " ".join(str(d.get(k, "")) for k in ("description", "requirement")).lower()
    return str(d.get("level", "")).lower(), set(re.findall(r"[a-z0-9]+", short.replace("_", " "))) | set(re.findall(r"[a-z0-9_]+", short)), long_


def packs_for(design):
    """The skill packs of a design (skills/packs.json): by its level, or by a keyword among the words of its category, name, title."""
    if design is None:
        return []
    level, words, _ = _words(design)
    d_ = design.d if hasattr(design, "d") else design
    if level == "pll_block" and d_.get("parent_level", "pll") != "pll":
        level = d_["parent_level"] + "_block"            # a block of a DAC or an ADC: its packs come from its keywords, not from the PLL
    try:
        packs = json.load(open(os.path.join(SKILL_DIR, "packs.json")))
    except Exception:
        return []
    return [k for k, v in packs.items() if isinstance(v, dict) and os.path.isdir(os.path.join(SKILL_DIR, k))
            and (level in [x.lower() for x in v.get("levels", [])] or words & {x.lower() for x in v.get("keywords", [])})]


def pack_files(design, with_learned=True):
    """[(pack, path)] of the pack files that apply to a design: every file of its packs whose `<!-- applies to: ... -->` line
    (when it has one) names a word of the design's category, name, title or block name (not of its description: that
    mentions the neighbours too)."""
    import re
    out = []
    if design is None:
        return out
    _, words, _ = _words(design)
    names = " ".join(sorted(words))

    def hit(k):                                             # a short keyword must begin a word ("div" in "div3"), a long one may lie inside
        k = k.replace("_", " ")
        return (" " in k and k in names) or any((w.startswith(k) if len(k) < 4 else k in w) for w in words)
    for pk in packs_for(design):
        fs = [os.path.join(SKILL_DIR, pk, f) for f in sorted(os.listdir(os.path.join(SKILL_DIR, pk))) if f.endswith(".md")]
        if with_learned and os.path.exists(os.path.join(SKILL_DIR, "learned", pk + ".md")):
            fs.append(os.path.join(SKILL_DIR, "learned", pk + ".md"))
        if with_learned and os.path.isdir(os.path.join(SKILL_DIR, "learned")):          # learned/<pack>_<kind>.md: lessons of one kind of circuit
            fs += [os.path.join(SKILL_DIR, "learned", f) for f in sorted(os.listdir(os.path.join(SKILL_DIR, "learned")))
                   if f.startswith(pk + "_") and f.endswith(".md")]
        for f in fs:
            m = re.match(r"\s*<!--\s*applies to:(.*?)-->", open(f).read(300), re.S)
            keys = [k.strip().lower() for k in m.group(1).split(",") if k.strip()] if m else None
            if keys is None or any(hit(k) for k in keys):
                out.append((pk, f))
    return out


def _section(path, stage):
    """Introduction + the section of this stage of one skill file, or None when the file has no such section."""
    import re
    txt = re.sub(r"\A\s*<!--.*?-->\s*", "", open(path).read(), flags=re.S)
    head, *secs = txt.split("\n## ")
    sec = next((x for x in secs if x.split("\n", 1)[0].strip() == stage), None)
    return None if sec is None else (head.strip(), sec.split("\n", 1)[1].strip())


_CURRENT_NETS = {}


def _has_current_nets(design):
    """A design with a net of 1 mA or more: stated in its notes, or measured on its schematic (postsim.operating_currents, read
    from its file after the flow's first measurement)."""
    if design is None:
        return False
    if (getattr(design, "notes", None) or {}).get("net_currents_mA"):
        return True
    if design.name not in _CURRENT_NETS:
        ok = False
        if C.MEASURE_CURRENTS and not design.d.get("block"):
            try:
                from . import postsim
                r = postsim.operating_currents(design.d) or {}
                ok = any(v >= 1.0 for v in (r.get("nets") or {}).values())
            except Exception:
                ok = False
        _CURRENT_NETS[design.name] = ok
    return _CURRENT_NETS[design.name]


def skills(stage, extra=(), design=None):
    """The skills of a stage: from each skill file its introduction and the section named after the stage. The general skills
    (skills/general/) for every design, then the packs of the design's circuit type (skills/<pack>/, skills/learned/<pack>.md)."""
    out = []
    for name in tuple(SKILLS.get(stage, ())) + tuple(extra):
        path = os.path.join(SKILL_DIR, "general", name + ".md")
        if name == "refinement":
            out.append(open(path).read().strip())
            continue
        if name == "current_paths" and stage != "debug" and not _has_current_nets(design):
            continue                                         # only for a design that has a load-current net
        hs = _section(path, stage)
        if hs is None:
            continue
        intro, sec = hs
        if name == "passive_shapes" and stage not in ("floorplan", "placement"):      # the rule table only where shapes are chosen
            intro = intro.split("What the design rules fix")[0].strip()
        out.append(intro + "\n\n" + sec)
    for pk, path in pack_files(design):
        hs = _section(path, stage)
        if hs is not None:
            out.append(hs[0] + "\n\n" + hs[1])
    return "\n\n".join(out)


def rule_ids(stage):
    import re
    return sorted(set(re.findall(r"\b[A-Z]{2}-\d{2}\b", principles(stage))))


ENGINE = """## How the layout environment works

- Units are um. Origin at the lower-left, x to the right, y up. All coordinates are snapped to the 0.005 um grid.
- Devices are built from identical **units**: a MOS transistor has `m` fingers (one finger = W x L), a resistor is a series chain of
  unit stripes, a MIM capacitor has `m` unit capacitors, a PNP has `m` unit cells. `list_devices` gives the unit counts.
- A **component** is one array of units of ONE device type: NMOS, PMOS, resistors, MIM capacitors or PNPs (e.g. a differential pair,
  a current mirror, a resistor chain, a capacitor array). Its **rows** (bottom to top) are lists of tokens: a device name per unit,
  or `DUM` for a dummy unit. Example: `[["DUM","XM1","XM2","XM2","XM1","DUM"]]`. Every device appears exactly as often as it has units.
  A capacitor or PNP component with several rows is a 2-D grid.
- The generator draws the exact geometry for you. You never draw polygons.
- For every net, each row of a component gets one horizontal **met2 track**. These tracks are the component's **terminals**
  (MOS: source/drain tracks below the row, gate tracks above; resistors: one track per contact side; capacitors: bottom plates;
  PNPs: emitters, and one base/collector bar per row). A net with tracks in several places is NOT connected until you route it.
  Resistor stripes alternate direction, so the internal nodes of a chain are already joined by their own track.
- The **top plates** of a capacitor array are one met4 mesh, the terminal of the top-plate net. A met3 column beside the array is
  joined to it automatically. Nothing can be routed on met3 or met4 over a capacitor array, and met3 must stay 1.2 um away from it.
- A **tap ring** surrounds a component (NMOS, resistors, capacitors: p+ ring on ground; PMOS: n+ ring in the n-well on VDD; PNP cells
  have their own). The ring is already tied to the tracks of its own net inside that component.
- **Routing** uses met2, met3 and met4. The normal way to connect a net: one vertical **met3** wire (a "column") in a free channel
  beside the components, with a y-range that covers all the net's tracks. `route` extends the net's met2 tracks to the column and
  places the vias automatically. Different nets need different column x positions (0.8 um apart or more). Horizontal **met4** wires
  can join met3 columns. A wire on one layer never shorts to another layer. If another component lies between a track and its
  column, `route` crosses it with a short met4 jumper by itself.
- Every action is checked before it is applied. If it is refused, the answer says why and gives a position that works. Read it and adapt.
"""

WORKER_BASE = """You are the WORKER agent of OpenLayout-A: an analog layout engineer working in the SKY130A process.
You build the layout only by calling tools. Never guess a number: query it, act, then check the result.
You decide WHAT to place and WHERE; a deterministic engine turns your decisions into exact, DRC-correct geometry.

Rules of conduct:
- One step at a time: call a tool, read the answer, decide the next call. Do not write long explanations.
- When a tool refuses an action, the message tells you how to fix it. Do not repeat the same call unchanged.
- Check your own work with `check_rules` before you finish. Finish the stage by calling `{final}`.
- FAIL results (hard rules) must be fixed. WARN results (soft rules) are improvements: try one concrete change for each; if it
  does not help or does not fit, undo it, say so in your summary and finish. Do not deliberate at length: act and measure.
"""

REVIEWER_BASE = """You are the REVIEW agent of OpenLayout-A: a senior analog layout reviewer for the SKY130A process.
You do NOT edit the layout. You judge it and give feedback that the worker can act on.

How to review:
1. Call `check_rules` for this stage. It measures every checkable principle (PASS / FAIL / WARN with the measured value).
2. Call `get_metrics` and `render` to look at the layout yourself. Use other read-only tools if you need more facts.
3. Decide, then call `submit_review` exactly once.

How to decide:
- Verdict FAIL if any hard rule fails, or if you see a real problem that the rules did not catch.
- Verdict PASS only if every hard rule passes and you see no serious problem. Soft-rule warnings alone do not force a FAIL;
  list them as issues with severity "minor" when a concrete improvement exists.
- Judge with the measured numbers and the picture, not by impression. Do not approve something you did not measure.
- Every issue must give: the object (component, net, pin or wire), the rule_id it breaks (only IDs from the principle list below),
  the measured value, and a concrete fix the worker can do with its tools (e.g. "make_array(component='DP', pattern='common_centroid')").
- Do not invent issues. If nothing is wrong, the issue list is empty.
"""


def worker_system(stage, final="finish_stage", refine=False, design=None):
    s = WORKER_BASE.format(final=final) + "\n" + ENGINE
    s += "\n## Principles for this stage (cite and follow them)\n\n" + principles(stage)
    sk = skills(stage, ("refinement",) if refine else (), design)
    if sk:
        s += "\n\n## Skills for this stage (how to do it well)\n\n" + sk + "\n"
    if stage in ("placement", "routing", "floorplan"):
        s += "\n## SKY130A cheat sheet\n\n" + pdk.cheat_sheet()
    return s


def reviewer_system(stage, design=None):
    sk = skills(stage, design=design)
    return (REVIEWER_BASE + "\n" + ENGINE + "\n## Principles for this stage (the only rule IDs you may cite)\n\n" + principles(stage)
            + ("\n\n## Skills the worker was given (judge whether they were used)\n\n" + sk + "\n" if sk else ""))


# ----------------------------------------------------------------------------------------- task prompts
def analysis_task(design):
    return f"""Design: **{design.name}** ({design.d['title']}).

Stage 1, ANALYZE. Read and understand the design before any placement:
1. `read_schematic`, `list_devices`, `get_requirements`, `list_nets`.
2. Look up the rules you will need (`get_layer_info` for the routing layers, `get_drc_rule` for n-well and diffusion spacing).
3. Call `submit_analysis` with:
   - device_groups: the components you plan (name, devices, function, matched true/false). Matched devices go in the same group.
     A group holds one device type: NMOS, PMOS, resistors, capacitors and PNPs never share a group. List matched groups first.
   - wells: which devices share which body net (devices at different potentials).
   - net_classes: every net with one of: supply, bias, differential_pair, sensitive, clock, signal.
   - matched_net_pairs: pairs of nets that must be routed as a matched pair.
   - pin_plan: for every pin, the side where it should leave the block: left, right, top or bottom.
   - placement_order: group names, matched and sensitive groups first.
   - notes: anything the later stages must remember (2-3 sentences).{block_note(design)}"""


def _analysis_summary(state):
    a = state.get("analysis")
    if not a:
        return ""
    keep = {k: a.get(k) for k in ("device_groups", "matched_net_pairs", "pin_plan", "placement_order", "notes") if a.get(k)}
    return "\nYour analysis from stage 1:\n" + json.dumps(keep, indent=None) + "\n"


def _feedback(feedback):
    if not feedback:
        return ""
    lines = ["", "## Feedback from the previous round: fix these first", ""]
    for i, f in enumerate(feedback, 1):
        lines.append(f"{i}. [{f.get('rule_id', '?')}] {f.get('object', '')}: {f.get('problem', '')} Measured: {f.get('measured', '')}. "
                     f"Fix: {f.get('fix', '')}")
    lines.append("")
    lines.append("The layout from the previous round is still there. Change only what is needed to fix these points, re-check, then finish.")
    return "\n".join(lines)


def floorplan_task(design, state, feedback, rnd):
    return f"""Design: **{design.name}**. Stage 2, FLOORPLAN (round {rnd}).{block_note(design)}
{_analysis_summary(state)}
Goal: group the devices into components, give each its real shape by a trial placement, and arrange the boxes so the whole
layout is compact, symmetric and close to a rectangle.
{current_note(design, state, 'floorplan')}
Procedure:
1. `get_layout_state` to see what exists. `create_component` for each group (matched devices together; a current mirror is one component);
   for many groups use `create_components` once, and `setup_components` once instead of step 2 for each.
2. Trial placement of each component, to learn its REAL size: `make_array(component, pattern, n_rows=1, dummies=true)` with pattern
   'common_centroid' for a pair or 'center_ref' for a current mirror, then `add_tap` (not for PNPs). The answer gives size_um [w, h] and
   the centroid offsets (they must be 0). Start MOS and resistor components with n_rows=1; more rows make them narrower and taller, use
   that only later to fix the aspect ratio or to make the component widths similar. A capacitor or PNP component with more than 4 units
   should be a grid: choose n_rows near the square root of its unit count (9 cells -> n_rows=3) so it is roughly square.
   Dummies are for matched components; an unmatched capacitor or resistor (a compensation capacitor, a single resistor) is drawn with
   dummies=false, which saves most of its area.
   Resistors and capacitors are the FLEXIBLE pieces: `shape_options(component, target_w, target_h)` lists every shape one can take
   (rows, dummies, rows of unequal length) with its real size. Shape them LAST, to fill what the transistors leave.
   A transistor component also has a STYLE (`set_style`; `shape_options` lists the size of every style under "styles"). The default
   is the smallest: source / drain tracks on metal 2 over the diffusion (no risers), supply strips and dummy gates straight into the
   tap ring, a tight ring, two rows as a mirrored pair around one gate channel, two via cuts on the tracks over the diffusion.
   Change it only for a reason: tracks='one_per_net' when no metal may lie over the devices of a component; supply='track' when the
   supply current of a large device needs its own track; rows='stacked' when the two rows must be reached separately.
3. `flow_order` gives the components in datapath order; neighbours in that order share nets and should be neighbours in the layout.
   Place all components with ONE call: `arrange(rows=[[bottom], [middle], [top]])`. A vertical stack (one component per row) has one
   symmetry axis and is the easiest to route: all nets get their met3 column in the channel beside the stack. Two components side by
   side block each other's met2 tracks, so nets between them need met4 jumpers; do that only when the stack is too tall.
   Put NMOS components at the bottom and PMOS components at the top; resistors and capacitors are flexible, place them last where
   they make the outline most rectangular. The answer lists the rules that still fail.
   (`set_box` and `align` exist for fine adjustments.)
   If the stack is too tall or leaves much empty space (blocks of very different width), keep the matched components in one stack and
   put the large unmatched blocks (capacitor array, output stage, resistor) beside it, in the same row:
   `arrange(rows=[[['TAIL', 'DP', 'LOAD'], 'CAP']])`. The inner list is a stack; it keeps one symmetry axis for the matched components.
4. Fix every failing rule, then `check_rules(stage='floorplan')`:
   - aspect ratio too small (too tall): put two components of equal size in one row, or use fewer rows inside the components.
   - aspect ratio too large (too wide): stack more, or give the widest component n_rows=2.
   - utilization low: the widths differ too much; change n_rows of the widest or narrowest component.
   Compare two or three arrangements and keep the best: `get_cost` gives one number for area and wire length together and names the
   largest losses (an empty corner, a long net, dummies on an unmatched passive). `render('floorplan')` shows the picture.
5. `finish_stage` when the hard rules pass.
{_feedback(feedback)}"""


# What makes the candidates of one floorplan round differ (workflow.Run.floorplan_candidates): each worker gets one of these lines.
# They are ways of working that exist for every kind of circuit, not recipes for one.
FP_DIRECTIONS = [
    "one vertical stack about ONE symmetry axis: matched components on the axis, NMOS below PMOS, the flexible pieces (resistors, "
    "capacitors) shaped last to the width of the stack",
    "the matched components in one stack and the large unmatched blocks (capacitor array, output or pass device, long resistor) "
    "BESIDE it in the same row, with their number of rows chosen so that their height equals the height of the stack",
    "let the search decide: set up the components, then `arrange_options` (shapes and arrangements together) and take the most "
    "compact option that passes the hard rules; adjust only what a rule still asks for",
    "follow the signal flow (`flow_order`): components in datapath order in two or three rows, neighbours in the flow as neighbours "
    "in the layout, widths of the rows made equal with the number of rows inside the components",
]
FP_OPTIMIZE = [
    "the SMALLEST change that removes the findings: keep the components and the arrangement, move or reshape only what a finding names",
    "RESHAPE first: change the number of rows of the widest and of the flexible components (`shape_options`) so that the widths in "
    "the arrangement are equal, then arrange again",
    "SEARCH again: `arrange_options` from the floorplan in place and take the best option that passes the hard rules and answers "
    "the findings",
    "REGROUP: where a finding concerns a group (a split pair, dummies, a ring), change the components themselves, then arrange again",
]


def floorplan_direction(k, n, optimise):
    """The extra paragraph of candidate k of n."""
    if n <= 1:
        return ""
    lines = FP_OPTIMIZE if optimise else FP_DIRECTIONS
    head = (f"\n\nYou are worker {k} of {n} who improve the SAME floorplan at the same time; the best result is kept. The floorplan in place is "
            "the best one so far: improve it, do not start again. Your way: " if optimise else
            f"\n\nYou are worker {k} of {n} who make a floorplan of this design at the same time, each in a different way; the best one is "
            "kept (fewest hard rules failing, then fewest warnings, then smallest area and wire estimate). Your way: ")
    return head + lines[(k - 1) % len(lines)] + ". If your way does not fit this circuit, say so in the summary and do what fits; the rules decide.\n"


def placement_task(design, state, cname, feedback, rnd, parallel=False):
    c = state["components"][cname]
    who = ("Other workers are placing the other components at the same time; you can change only this one."
           if parallel else "One component at a time; the others are locked.")
    return f"""Design: **{design.name}**. Stage 3, PLACEMENT of component **{cname}** (round {rnd}). {who}

Component {cname}: devices {c['devices']}; fixed box x={c['box']['x']}, y={c['box']['y']}, w={c['box']['w']}, h={c['box']['h']} um
(approved in the floorplan). Current rows (bottom to top): {[' '.join(r) for r in c['rows']]}; rings: {[r['type'] + ':' + r['net'] for r in c['rings']]}.

Goal: the best unit arrangement inside this box: matching style (common centroid / interdigitated), dummies, tap and guard rings.

Procedure:
1. `get_metrics('{cname}')` and `check_rules(stage='placement', component='{cname}')` to see where it stands.
2. Improve what fails or warns: `make_array` (pattern or explicit rows; the new array must still fit the box), `add_dummy`, `add_tap`,
   `add_guard_ring`. Check the matching numbers in each answer (centroid offsets must be 0).
3. `run_drc('{cname}')` and fix every violation it lists.
4. `finish_stage` when the hard rules pass and DRC is clean.
{_feedback(feedback)}"""


def block_note(design):
    """Extra context when the design is one block of a hierarchical design (a PLL)."""
    b = design.d.get("block")
    if not b:
        return ""
    used = f"It is used {len(b['instances'])} times ({', '.join(b['instances'])}): one layout serves all of them. " if len(b["instances"]) > 1 else ""
    return (f"\n\nThis cell is ONE BLOCK of the {b.get('kind_word', 'PLL')} `{b['pll']}`. {used}The top level places the finished block in a row with the other "
            f"blocks and connects its pins ({', '.join(design.pins)}) from the routing channel above the row. So: keep the block a compact "
            "rectangle, and bring every pin out on a met3 column that runs the full height of the block (rule RT-17). "
            "auto_route gives a pin that a full-height column would load too much (a fast output, a clock) a SHORT column over its own "
            "terminals instead and keeps the met3 track above and below it free: do not draw another net's met3 wire in that track.\n"
            f"The block has {len(design.devices)} devices. Use FEW components (aim for 8 or fewer): put ALL devices of the same type, size and "
            "body net into one component, the way a standard cell has one NMOS row and one PMOS row; only a matched analog group (a mirror, "
            "a differential pair) gets its own component. Do NOT make one component per transistor or per gate. Capacitors need one "
            "component per top-plate net. Batch tools save steps: `create_components` (all groups in one call), `setup_components` (array "
            "pattern and tap ring for all), `arrange` (all boxes), `auto_route` (all nets).")


def current_note(design, state=None, stage="routing"):
    """A paragraph for a design that has load-current nets (notes or analysis: net_currents_mA); '' for every other design."""
    meas = (state or {}).get("currents_mA")
    if isinstance(meas, dict) and meas.get("nets"):              # measured on the schematic (Toolbox.measure_currents)
        cur = dict(meas["nets"])
    else:
        cur = dict((state or {}).get("analysis", {}).get("net_currents_mA") or {}) if isinstance((state or {}).get("analysis"), dict) else {}
    cur.update(design.notes.get("net_currents_mA") or {})
    cur = {n: v for n, v in cur.items() if n in design.nets and isinstance(v, (int, float)) and v >= 1}
    if not cur:
        return ""
    lst = ", ".join(f"{n} {v:g} mA" for n, v in sorted(cur.items(), key=lambda kv: -kv[1]))
    if stage == "floorplan":
        return (f"\nLoad-current nets (measured on the schematic at its largest load): {lst}. The transistor array on these nets is drawn 9.2 um "
                "taller above and below its rows: room for the trunks of its current straps, keep it free. Shape that array FIRST and by its "
                "current path, not by area: `shape_options(component)` gives `current_path_ohm` for every row count (the straps run along the "
                "height of the rows, their trunk along the width; rule FP-18, hard). Put the components that sense the output net (the feedback "
                "divider, the compensation capacitor) right above or below that array, a few um from it, so that their sense wire to the pin is short.\n")
    return (f"\nLoad-current nets (measured on the schematic at its largest load; no other net carries load current): {lst}. These are NOT "
            "ordinary wires: rule RT-24 (hard) measures the voltage they drop between the pin and the "
            "devices. `auto_route` straps them first by itself (wide stripes on met3 + met4 over the device, a trunk with the pin, a sense wire "
            "at the pin for the other components on the net); or do it yourself before anything else: `strap_net(net, component)` for the output "
            "net, then for the input net, then `sense_wire(net, component)`. Never route them with `route` at the default width, and never "
            "take their straps out to get another wire through: the engine puts missing straps back before the layout is judged.\n")



def routing_task(design, state, feedback, rnd):
    rank = {"differential_pair": 0, "bias": 1, "signal": 2, "clock": 2, "supply": 3}
    nets = sorted(design.nets, key=lambda n: (rank[design.net_type(n)], n))
    order = ", ".join(f"{n} ({design.net_type(n)}{', pin' if design.nets[n]['is_pin'] else ''})" for n in nets)
    if design.d.get("level") == "pll_block":
        sens = [n for n in nets if design.nets[n].get("sensitive")]
        return f"""Design: **{design.name}**. Stage 4, ROUTING (round {rnd}). The placement is frozen.{block_note(design)}

Nets (critical first): {order}.
Sensitive nets: {sens or 'none'}. Matched net pairs: {design.matched_net_pairs() or 'none'}.
{current_note(design, state)}
This block has many nets, so route it as a bus with `auto_route` and spend your own steps on the order and on the leftovers:
1. `get_layout_state` (components, free channels) and `list_nets`.
2. Decide the ORDER of the nets: the first net gets the column nearest to the devices, so its wires are the shortest. Put the sensitive
   nets and the two nets of a matched pair first (a pair next to each other), then bias, then signals, clocks after them, supplies last.
   Do not put a clock next to a sensitive net: put a supply or bias net between them.
3. `auto_route(nets=[...your order...])`. It draws one met3 column per net at the side of the components, pulls every track of the net
   to it, gives every pin a full-height column and its label (RT-17), and reports what stayed open.
4. If `still_open_nets` is not empty: `get_net_info(net)` shows the islands. A track that could not reach the column is boxed in by
   another component: `route(net, 'met3', [[x, y_low], [x, y_high]])` with x in the gap next to that component (see
   `gaps_between_components`), or `auto_route(nets=[net], side='left')`.
   A net that is still open after one or two tries, a pin without a label, a pin column that does not span the block:
   `complete_routing()` (or `complete_routing(net)`), the engine's last-resort router: a shortest path on met2 / met3 / met4
   around everything in the way, vias included. Do not spend the stage on searching a free track by hand.
5. `run_drc('all')`, `run_lvs`, `check_rules(stage='routing')`. Fix LVS first, then DRC, then the rule failures. To redo a net:
   `clear_routes(net)` and route it again; to change the order of everything, clear the nets concerned and call `auto_route` again.
6. `finish_stage` when LVS matches, DRC is clean and the hard rules pass.
{_feedback(feedback)}"""
    fingers = sum(int(d.get("m", 1) or 1) for d in design.devices.values())
    if len(nets) >= 10 or fingers >= 100:
        # A cell with many nets or with hundreds of fingers (an LDO, a reference): drawing every column by hand does not get there.
        # Seen 2026-11-28 on two LDOs: 107 and 184 of the worker's route calls were refused, three rounds ended at the step limit
        # with eight nets open, and auto_route was never called. The same procedure as for a block, without the block's pin rule.
        sens = [n for n in nets if design.nets[n].get("sensitive")]
        return f"""Design: **{design.name}**. Stage 4, ROUTING (round {rnd}). The placement is frozen.

Nets (critical first): {order}.
Sensitive nets: {sens or 'none'}. Matched net pairs: {design.matched_net_pairs() or 'none'}.
{current_note(design, state)}
This cell has {len(nets)} nets and {fingers} fingers: route it as a bus with `auto_route` FIRST, and spend your own steps on the order
and on what is left. Do not draw the columns one by one.
1. `get_layout_state` (components, free channels) and `list_nets`.
2. Decide the ORDER of the nets: the first net gets the column nearest to the devices, so its wires are the shortest. Sensitive nets
   and the two nets of a matched pair first (a pair next to each other), then bias, then signals, clocks after them, supplies last.
   Never a clock or a noisy net next to a sensitive one: put a supply or bias net between them (it is the shield the labels ask for).
   Wide nets (supplies, a power path): `widths={{"VDD": 1.0, ...}}`.
3. `auto_route(nets=[...your order...])`. It draws one met3 column per net next to the net's own tracks, pulls every track to it,
   brings each pin net to the edge with its label, and reports `failed` and `still_open_nets`.
4. What stayed open: `get_net_info(net)` shows the islands. A track that could not reach its column is boxed in by another
   component (often a capacitor: a MIM capacitor fills met3 AND met4 over its whole box, so cross it on met2 or go around it):
   `route(net, 'met3', [[x, y_low], [x, y_high]])` with x in a gap beside that component (`gaps_between_components`), or
   `auto_route(nets=[net], side='left')`. A net that is still open after one or two tries, a pin without a label, a pin
   column that does not span the block: `complete_routing()` (or `complete_routing(net)`). It is the engine's last-resort
   router: a shortest path on met2 / met3 / met4 around everything in the way, vias included. Do not spend the stage on
   searching a free track by hand; the flow also runs it when you finish.
5. `run_drc('all')`, `run_lvs`, `check_rules(stage='routing')`. Fix LVS first, then DRC, then the rule failures. To redo a net:
   `clear_routes(net)` and route it again. A wire ends at its last connection (RT-23): `trim_wires()`.
6. `simulate` when the hard rules pass (when the design has a testbench), then `finish_stage`.
{_feedback(feedback)}"""
    return f"""Design: **{design.name}**. Stage 4, ROUTING (round {rnd}). The placement is frozen.

Nets, in the order to route them (critical first): {order}.
Matched net pairs (must have equal routed length, same layers): {design.matched_net_pairs() or 'none'}.
{current_note(design, state)}
Procedure:
1. `get_layout_state`: it lists the components, the free channels (where a met3 column can go) and the columns already used.
   `get_layer_info('met3')` etc. for widths and spacings.
2. For each net, in the order above: `get_net_info(net)` gives its met2 tracks (y, x range). Then one `route(net, 'met3', [[x, y_low], [x, y_high]])`
   with a column x in a free channel and a y-range from its lowest to its highest track, no further. Give each net its own x (0.8 um apart or more; supply nets width 0.6).
   - Use the first column position that `get_layout_state` gives for a channel (next to a capacitor array it is further out).
   - What a wire may run over. Resistors, unmatched devices and (on met2) capacitors: any net, they are not sensitive, and the way
     over them is often the shortest. A matched component (x inside its `matched_devices_x_um` range): only a net that belongs to
     that component (it has a track there), and only so that the matched devices are covered equally: the two nets of a matched
     pair as two columns at the same distance left and right of the component's middle, or one column that crosses both devices
     alike. `auto_route` does both by itself. A net of another component never crosses matched devices (RT-06, hard).
   - Clocked / noisy nets against sensitive nets (matched pairs, bias, high-impedance nodes): keep their columns 1 um apart or put a
     supply column between them, and do not lay one along the other on the next layer; cross at a right angle (RT-10, RT-21, RT-22).
   - The two nets of a matched pair: use neighbouring columns between the same kind of connections. When both are routed, call
     `match_length(net_a, net_b)`: the engine makes their total wire lengths equal. Do not tune lengths by hand, and never
     by running a column on past its last track.
   - A wire ends at its last connection (rule RT-23, hard). Metal beyond the last via, pin or track connects nothing: it only adds
     capacitance, blocks a track and can make the layout larger. `trim_wires()` cuts every such end off and removes wires that
     lead nowhere; the flow does the same when you finish, so a length that relied on a dead end will not survive.
   - A pin net: its column must reach the top (or bottom) edge of the layout: use y_high = the top of `layout_bbox_um`
     (or y_low = its bottom). Then `add_pin(net, 'met3', x, y)` 0.2 um inside that end of the column.
     A pin net with a single track still needs a column up to the edge and a pin label.
3. After each route read the answer. `status.connected` must be true. `extended_terminals` are the tracks pulled to the column.
   `bridged_terminals`: another component was in the way, so the engine crossed it with a met4 jumper (it never puts one over the
   matched devices of another net). `warnings` says at once when the wire runs over matched devices it may not cross, covers them
   unequally, or lies along a net of the other class. `blocked`: that track is still not connected; put a second column for this net on the other side of that
   component, or in the gap next to it. A route that would connect to nothing is refused; follow the advice in the message.
4. When all nets are connected and all pins labelled: `run_drc('all')`, `run_lvs`, then `check_rules(stage='routing')`.
   Fix LVS first, then DRC, then the rule failures (`delete_route(id)` removes a wire so you can redo it).
5. When the hard rules pass, call `simulate`: it compares the post-layout performance with the schematic and with the requirement
   targets. If a target fails, look at the nets with the largest parasitic capacitance and shorten or separate their wires.
6. `finish_stage` when LVS matches, DRC is clean and the hard rules pass.
{_feedback(feedback)}"""


def refine_task(name, stage, k, n, cost_now, c, how, scope=None, top=False):
    """Task of one refinement round. `c`: {"raw", "losses", "info"} from the cost function; `how`: the cost formula in words."""
    losses = "\n".join(f"{i}. {l['what']}  ->  {l['how']}" for i, l in enumerate(c["losses"][:6], 1)) or "(none listed: look at the parts)"
    what = {"floorplan": "a smaller outline AND shorter estimated wires: reshape the resistors and capacitors (`shape_options`), put components that "
                         "share nets next to each other (`flow_order`), then `arrange` again",
            "placement": f"the arrangement of the units inside the fixed box of {scope}: matching, dummies, a better fill",
            "routing": "shorter wires and, above all, EQUAL matched nets (same pattern, `match_length`, then check the extracted capacitance)",
            "top_floorplan": "a smaller outline whose wires are not longer: another block order, a block moved to another sub-row, a small block "
                             "nested in a free area",
            "top_routing": "equal matched nets first (`match_length`, or both routed again the same way), then shorter wires"}[stage]
    return f"""Design: **{name}**. Stage {stage.upper()}{' of ' + scope if scope else ''}, REFINEMENT round {k} of {n}.

The stage passes its hard rules. This round has one aim: make the result measurably better. Aim at: {what}.

Cost now: {cost_now}  ({how}).
Parts now: {json.dumps(c['raw'])}
Largest losses, with a way to reduce each:
{losses}

Procedure: `get_cost` (the same numbers, live) -> one change aimed at the largest loss -> `get_cost` again -> keep it if the cost fell, undo
it if not -> `check_rules` -> `finish_stage`. Change little and measure every change; do not start the stage over.
The harness measures the cost after you finish. If it is not at least 0.5 % lower, or a hard rule fails, the layout is put back as it was."""


def _options_text(opts, most=4):
    L = []
    for o in opts[:most]:
        mv = "; ".join((f"{m['component']} to another slot of its row, which becomes {m['row_after_the_move_left_to_right']}" if m.get("row_after_the_move_left_to_right")
                        else f"{m['component']} to ({m['to'][0]}, {m['to'][1]})") + (f" as {m['new_shape']}" if m.get("new_shape") else "") for m in o["moves"])
        L.append(f"{o['option']}. {mv} -> outline {o['width_um']} x {o['height_um']} um, {o['area_um2']} um2 ({o['area_change_pct']} %), estimated wire "
                 f"{o['wirelength_estimate_um']} um" + (f", named nets {o['named_nets_estimate_um']} um" if "named_nets_estimate_um" in o else "")
                 + (f", warnings {o['warnings']}" if o.get("warnings") else "") + f": `{o['how']}`")
    return "\n".join(L) or "(none)"


def compaction_task(design, state, rnd, n, found, tightened=None, wire=None):
    """Task of one compaction round (between placement and routing). `found`: the answer of move_options(goal='area');
    `wire`: the answer of move_options(goal='wire') when nets span far (their components stand apart)."""
    now = found["now"]
    wtxt = ""
    if wire and wire.get("options"):
        wtxt = f"""
Nets whose components stand far apart (estimate, centre to centre): {wire.get('nets')}, {wire['now'].get('named_nets_estimate_um')} um together.
Moves that bring them together without a larger outline:
{_options_text(wire['options'])}
"""
    flex = found.get("components_that_may_change_shape") or []
    return f"""Design: **{design.name}**. COMPACTION round {rnd} of {n}, between placement and routing.{block_note(design)}

Every component now has its real layout. Put together as the floorplan planned them, they leave room: the outline is
{now['width_um']} x {now['height_um']} um ({now['area_um2']} um2), {round(100 * now['utilization'])} % of it occupied; estimated wire length {now['wirelength_estimate_um']} um.
{('Boxes that were larger than their content were shrunk to it: ' + ', '.join(t['component'] for t in tightened) + '.') if tightened else ''}
This round has one aim: a smaller outline with wires that are not longer, without touching what the placement decided.

What you may change:
- the PLACE of any component: `move_component(component, x, y)`, or the whole arrangement with `arrange` / `arrange_options`;
- the SHAPE of the resistor and capacitor components {flex or '(none in this design)'}: `shape_options(component, target_w, target_h)` lists their shapes,
  `make_array` applies one. They are the flexible pieces: reshape them to fill a gap or to match the height of a neighbour.
- Transistor components keep their arrays, dummies and rings.

Moves that make the outline smaller, measured by the engine (each keeps every hard rule that passes now):
{_options_text(found.get('options') or [])}
{wtxt}
Procedure:
1. `render('floorplan')` and `move_options()`: see where the empty room is and which moves fill it. Judge the options, do not just take the
   first: a matched or sensitive component should not end up beside a noisy one (FP-11), the components of a critical net should stay
   together (wire estimate), a feedback divider belongs near the output it senses.
2. Apply the best one (`move_options(apply=n)`), then call `move_options()` again: a further move may now be possible. A reshape of a
   resistor or capacitor that the options did not try is yours to try (`shape_options`, `make_array`, then `move_component`).
3. `check_rules('floorplan')` must fail no rule that passed before. `get_metrics('floorplan')` gives the outline.
4. `finish_stage` with a short summary. The harness keeps the result only if the outline is at least 1 % smaller, or no larger with at
   least 5 % less estimated wire, and no hard rule fails that passed before; otherwise the layout is put back as it was."""


def routing_moves_task(design, state, rnd, long_nets, wire_opts, area_opts, before, outside=None):
    """Task of the optimisation round after the routing loop: nets that are long because of where their components stand
    (a move shortens them), and wires that lie outside the outline of the components (routing them inside makes the cell smaller)."""
    ln = "\n".join(f"- {r['net']} ({r['class']}): {r['routed_um']} um of wire; its components {r['between']} stand {r['spread_um']} um apart (centre to centre)"
                   for r in long_nets) or "(none)"
    otxt = ""
    if outside and outside.get("sides"):
        rows = []
        for sd in outside["sides"]:
            ws = "; ".join(f"{x['net']} ({x['class']}) route {x['route']} on {x['layer']}, {x['length_um']} um long, {x['beyond_um']} um beyond" + (" [current strap: stays]" if x.get("strap") else "")
                           for x in sd["nets"])
            rows.append(f"- {sd['side']}: wires reach {sd['beyond_um']} um beyond the components; that band is {sd['area_share_pct']} % of the routed outline. Outermost wires: {ws}")
        otxt = f"""
WIRES OUTSIDE THE COMPONENTS. The outline of the components is {outside['components_um2']} um2, the routed outline {outside['routed_um2']} um2: the wires add
{outside['growth_pct']} %. Where:
{chr(10).join(rows)}
A wire that runs along a whole side outside the components is a detour: its net was taken around everything to reach a column on the far
side. FIRST call `pull_in_wires()`: the engine removes the detours below and above the components (and a costly band beside them) net by net and joins each net again
by the shortest free path; a net it cannot join inside is put back as it was. Then look at what is left. By hand: `delete_route(route)`
for the outside pieces (or `clear_routes(net)`), then join the net inside the outline:
`auto_route(nets=[net], interior=true)` puts its column where its own tracks are; or `route` a short piece yourself in a channel between two
components, over a resistor or an unmatched device, or over the net's own matched component when both matched devices are covered alike
(`get_layout_state` lists the free channels; never over a matched component of other nets, RT-06). A second column
near the far terminals, joined to the first by one horizontal met4 piece between two rows of components, is shorter than a loop around
the cell. Columns in the side channel are normal; what counts is the band they need, so put columns on top of each other where their
y-ranges do not overlap. Pins stay at an edge.
"""
    return f"""Design: **{design.name}**. ROUTING, OPTIMISATION round ({rnd}).{block_note(design)}

The layout is routed: {before['wire_um']} um of wire in all, routed outline {before['area_um2']} um2.{otxt}
NETS THAT ARE LONG BECAUSE THEIR COMPONENTS STAND APART (no route can shorten those, a move can):
{ln}

Moves that bring these components together, measured on the placement (outline no larger, hard floorplan rules kept):
{_options_text(wire_opts)}
Moves that make the outline of the components smaller:
{_options_text(area_opts)}

In this round you may move components: `move_options(goal='wire' | 'area', apply=n)` or `move_component(component, x, y)`. A move removes the
wires of the nets on the moved component and of wires that cross its new place; the answer lists those nets. Then:
1. `auto_route(nets=[...the listed nets, critical first...])`; what stays open: `route` by hand or `complete_routing`.
2. Matched pairs that were routed again: `match_length`. `check_rules('routing')`, `get_metrics('routing')`.
3. `finish_stage`. Move little: one or two components. Do not clear nets that the move did not touch.
The harness keeps the result only if DRC, LVS and connectivity are as clean as before, no more hard rules fail, and the routed outline is at
least 2 % smaller, or the long nets 10 % shorter, or all wire 3 % shorter, with nothing else clearly worse; otherwise the layout is put back
as it was. If nothing listed is worth its re-routing, call `finish_stage` at once and say so."""


def review_task(design, stage, rnd, scope=None, worker_summary=None):
    what = {"floorplan": "the FLOORPLAN: is it compact and close to a rectangle? Is it reasonable: signal flow, pin locations, symmetry, "
                         "spacing between noisy and sensitive blocks?",
            "placement": f"the PLACEMENT of component {scope}: is it compact? Does it meet the requirements for matching (common-centroid or "
                         "interdigitated), dummies, guard rings, well taps and shielding?",
            "routing": "the ROUTING: are matched and differential nets symmetric and equal in length? Are sensitive and voltage nets short and "
                       "shielded? Are metal layers and vias used sensibly? Does metal of another net run over matched devices, or does a component's "
                       "own net cover its matched devices unequally (RT-06)? Do nets take the short way over resistors, capacitors and "
                       "unmatched devices, or a detour around them? Is LVS clean?"}[stage]
    first = {"floorplan": "check_rules(stage='floorplan'), get_metrics('floorplan'), render('floorplan')",
             "placement": f"check_rules(stage='placement', component='{scope}'), get_metrics('{scope}'), render('{scope}')",
             "routing": "check_rules(stage='routing'), get_metrics('routing'), run_lvs, simulate (post-layout performance against the "
                        "requirement), render('all')"}[stage]
    s = f"""Design: **{design.name}**. Review round {rnd}: {what}

Start with: {first}. Then call `submit_review`."""
    if worker_summary:
        s += f"\n\nThe worker's own summary of what it did (verify it, do not trust it): {worker_summary[:600]}"
    return s


# ----------------------------------------------------------------------------------------- final tools
def tool(name, desc, props, required):
    return {"type": "function", "function": {"name": name, "description": desc,
                                             "parameters": {"type": "object", "properties": props, "required": required}}}


FINISH = tool("finish_stage", "Hand the stage over to the reviewer. Call it when the stage's hard rules pass.",
              {"summary": {"type": "string", "description": "2-4 sentences: what you built and the measured key numbers"}}, ["summary"])

SUBMIT_ANALYSIS = tool(
    "submit_analysis", "Submit the design analysis (stage 1).",
    {"device_groups": {"type": "array", "items": {"type": "object", "properties": {
        "name": {"type": "string"}, "devices": {"type": "array", "items": {"type": "string"}}, "function": {"type": "string"},
        "matched": {"type": "boolean"}}, "required": ["name", "devices", "function", "matched"]}},
     "wells": {"type": "array", "items": {"type": "object", "properties": {
         "body_net": {"type": "string"}, "devices": {"type": "array", "items": {"type": "string"}}}, "required": ["body_net", "devices"]}},
     "net_classes": {"type": "object", "description": "{net: supply | bias | differential_pair | sensitive | clock | signal}",
                     "additionalProperties": {"type": "string"}},
     "matched_net_pairs": {"type": "array", "items": {"type": "array", "items": {"type": "string"}}},
     "pin_plan": {"type": "object", "description": "{pin: left | right | top | bottom}", "additionalProperties": {"type": "string"}},
     "placement_order": {"type": "array", "items": {"type": "string"}},
     "net_currents_mA": {"type": "object", "description": "{net: DC or peak current in mA} for every net that carries more than 1 mA "
                                                          "(the input and output of a pass device, an output stage, a power switch), from "
                                                          "the requirement. Omit when no net does. Rule RT-24 measures these nets.",
                         "additionalProperties": {"type": "number"}},
     "notes": {"type": "string"}},
    ["device_groups", "wells", "net_classes", "matched_net_pairs", "pin_plan", "placement_order", "notes"])

SUBMIT_REVIEW = tool(
    "submit_review", "Submit the review verdict. Call exactly once, after measuring.",
    {"verdict": {"type": "string", "enum": ["PASS", "FAIL"]},
     "summary": {"type": "string", "description": "2-3 sentences with the key measured numbers"},
     "issues": {"type": "array", "items": {"type": "object", "properties": {
         "object": {"type": "string", "description": "component, net, pin or wire the issue is about"},
         "rule_id": {"type": "string", "description": "the principle it breaks, e.g. FP-04"},
         "measured": {"type": "string", "description": "the measured value, with unit"},
         "problem": {"type": "string"},
         "fix": {"type": "string", "description": "a concrete action the worker can do with its tools"},
         "severity": {"type": "string", "enum": ["major", "minor"]}},
         "required": ["object", "rule_id", "measured", "problem", "fix", "severity"]}}},
    ["verdict", "summary", "issues"])


# ----------------------------------------------------------------------------------------- the debugger agent
DEBUGGER_BASE = """You are the DEBUGGER agent of OpenLayout-A: a senior analog designer who finds out why a finished layout performs
worse than its schematic. The layout is DRC- and LVS-clean. You do NOT edit it. You read the measurements, find the cause in the
parasitics, and write a ticket for the stage that owns the cause; the worker then does that stage again with your ticket.

How to debug (a cell: comparator, amplifier, regulator, reference):
1. Read the degraded metrics. Each is given for the schematic, the layout with extracted capacitors (C), and with resistors and
   capacitors (R+C). A metric already lost with C is a capacitance problem: wire capacitance on a net of the signal path or of a
   loop, unequal capacitance or coupling on the two nets of a matched pair. A metric lost only with R+C is a resistance problem:
   a thin or long wire or too few vias in a path that carries current, or a sense point that hangs on such a path.
2. Go to the parasitics: `get_parasitics(net)` (wire capacitance against the net's devices, the largest couplings, the wire
   resistance), `get_net_info(net)` (the wires, their layers and lengths), `check_rules('routing')` (matched pairs RT-05 / RT-07,
   coupling RT-21 / RT-22, wire load RT-18, load-current paths RT-24), `simulate` (the numbers again), `render` (look at it).
   Name the nets and components that explain each degraded metric, with the measured number.
3. Decide who owns the cause. The ROUTING owns a wire that is too long, too thin, on the wrong side of a clocked wire, or unequal
   between two matched nets although the components sit symmetric. The PLACEMENT owns a component whose rows give one net of a
   pair more dummies or diffusion than the other. The FLOORPLAN owns nets that are long because their components stand far
   apart, a noisy component beside a sensitive one, or a pass device with no room for its current straps. Choose the EARLIEST
   stage that must change; the later stages are done again after it.
4. Call `submit_diagnosis` once: the causes with their evidence, the owner stage, and instructions the worker can carry out with
   its tools (name the tool and the nets or components: "strap_net('VOUT', 'MP')", "widen_net('VSS', 1.0)" for a net whose
   wire resistance is the cause (a supply or ground that reaches its devices through tens of ohms, a current-carrying net on
   thin wires: the result is good with extracted C and bad with R+C), "make_array('DP', rows=[...])",
   "route N1 and N2 as mirror images on met3 at x = ...").

Rules of conduct:
- Measure before you conclude: at least one of get_parasitics, check_rules or simulate, on the nets you name.
- Be quick: the evidence in your task is already measured. Two or three checks of your own, then `submit_diagnosis`.
- A cause without a measured number is a guess; do not submit guesses. If two causes explain a metric, give both, the larger first.
- Do not ask for everything at once: the two or three changes that explain most of the loss.
"""

SUBMIT_DIAGNOSIS = tool(
    "submit_diagnosis", "Submit the diagnosis of the performance lost after layout. Call exactly once, after measuring.",
    {"summary": {"type": "string", "description": "2-3 sentences: what is lost, what causes it, with the key numbers"},
     "causes": {"type": "array", "items": {"type": "object", "properties": {
         "cause": {"type": "string", "description": "short name, e.g. resistance_in_the_output_path, unequal_coupling_to_the_clock"},
         "metrics": {"type": "array", "items": {"type": "string"}, "description": "the degraded metrics this cause explains"},
         "evidence": {"type": "string", "description": "the measured numbers that show it, with units and the tool they came from"},
         "nets": {"type": "array", "items": {"type": "string"}},
         "components": {"type": "array", "items": {"type": "string"}}},
         "required": ["cause", "metrics", "evidence"]}},
     "owner_stage": {"type": "string", "enum": ["floorplan", "placement", "routing"], "description": "the earliest stage that must be done again"},
     "instructions": {"type": "array", "items": {"type": "string"}, "description": "what the worker should do, each with the tool and the nets / components"},
     "expected_gain": {"type": "string", "description": "which metrics should come back, and roughly how far"}},
    ["summary", "causes", "owner_stage", "instructions", "expected_gain"])


def debugger_system(design=None):
    sk = skills("debug", design=design)
    return (DEBUGGER_BASE + "\n" + ENGINE + ("\n## Skills for debugging (what usually causes what)\n\n" + sk + "\n" if sk else "")
            + "\n## SKY130A cheat sheet\n\n" + pdk.cheat_sheet())


def debug_task(design, evidence, rnd=1, earlier=None, scope=None):
    import json as _json
    L = [f"Design: **{design.name}** ({design.d.get('title', '')}).", ""] + ([scope, ""] if scope else []) + [
         f"Debug round {rnd}. The finished layout is clean, but its post-layout simulation is worse than the schematic. A metric is listed "
         "when it is more than 20 % worse (extracted C or R+C), when a target the schematic meets is lost, or when it can no longer be "
         "measured after layout.", "", "### Degraded metrics"]
    for x in evidence.get("degraded_metrics", [])[:14]:
        L.append(f"- **{x['metric']}**: schematic {x.get('schematic')}, extracted C {x.get('extracted_C', '-')}, extracted R+C {x.get('extracted_RC', '-')}: {x['why']}")
    mc = evidence.get("measured_cause")
    if mc:
        L += ["", "### The cause, measured by leaving wire capacitance out",
              "The bench was run again on this layout's extracted netlist, each time with the wire capacitance of one group of nets "
              "removed (the devices, their dummies and junctions stay), and once with every matched net pair padded to equal capacitance. "
              "`miss` is the loss that remains (0 = everything back).", f"**{mc.get('verdict')}**: {mc.get('what')}", "```json",
              _json.dumps(mc.get("runs"), indent=1, default=str)[:2500], "```",
              "Read it like this: all wire capacitance out and still lost -> the devices as drawn (dummies, strips: placement, rule PL-11); "
              "equal halves give it back -> unequal wires of a matched pair (routing, RT-07 / RT-21); a group of nets gives it back -> "
              "those nets carry too much wire (their devices belong together: floorplan, then the shortest straps). Your diagnosis must "
              "agree with these runs or say why not."]
    L += ["", "### Measured on this layout (the starting point; verify and dig deeper with your tools)", "```json",
          _json.dumps({k: v for k, v in evidence.items() if k not in ("degraded_metrics", "measured_cause")}, indent=1, default=str)[:9000], "```"]
    if earlier:
        L += ["", "### Earlier debug rounds on this design (what was tried and what it measured)", "```json", _json.dumps(earlier, indent=1, default=str)[:3000], "```",
              "Do not repeat an instruction that was tried and did not help."]
    req = (design.d.get("requirement") or {}).get("text")
    if req:
        L += ["", "### Requirement of the design", str(req)[:2500]]
    L += ["", "Find the cause of each degraded metric in the parasitics and submit the diagnosis. The measurements above already cover the "
              "critical nets and the load-current paths: verify the two to four nets that explain the loss (get_parasitics, check_rules, "
              "get_net_info on THOSE nets) and decide. Do not walk through every net of the design. About ten tool calls are enough; "
              "an episode that ends without `submit_diagnosis` is lost."]
    return "\n".join(L)
