"""Paths and constants. Everything is overridable through the environment (see env.sh)."""
import os

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
PDK_ROOT = os.environ.get("PDK_ROOT", "/home/USER/PV_agent/opensource/pdks")
PDKPATH = os.environ.get("PDKPATH", os.path.join(PDK_ROOT, "sky130A"))
KLAYOUT_PATH = os.environ.get("KLAYOUT_PATH", os.path.join(PDKPATH, "libs.tech/klayout"))
EDA_BIN = os.environ.get("EDA_BIN", "/home/USER/PV_agent/opensource/eda/bin")
# The evaluation set (2026-11-28): every design the project runs, sorted by kind of circuit. designs/<name> is a link to
# <EVAL_SET>/<group>/.../<name>/agent_input (what the agents may read); the reference data of a design (reference layout,
# extracted netlists, simulation results: the answers) is <...>/<name>/reference, reached by the scoring code only through
# <EVAL_SET>/tools/<level>/<category>/<name>. tools/ also holds the reference flows (testbenches) and the layout scorer, in
# the layout the code has always used below TEST_DATA, so TEST_DATA is now that folder. scripts/eval_set_tool.py keeps the
# links and the index. Without an evaluation set the old Test_data folder is used.
EVAL_SET = os.environ.get("OLA_EVAL_SET", "/home/USER/Analog_layout/eval_set")
# the datasets the designs were imported from (import scripts only: PLL variants, sky130-analog-designs); no run reads it
SOURCE_DATA = os.environ.get("OLA_SOURCE_DATA", "/home/USER/Analog_layout/Test_data")
TEST_DATA = os.environ.get("OLA_TEST_DATA") or (os.path.join(EVAL_SET, "tools") if os.path.isdir(os.path.join(EVAL_SET, "tools"))
                                                else "/home/USER/Analog_layout/Test_data")

# the vendored flow reads these at import time
os.environ.setdefault("PDKPATH", PDKPATH)
os.environ.setdefault("KLAYOUT_PATH", KLAYOUT_PATH)
if EDA_BIN not in os.environ.get("PATH", ""):
    os.environ["PATH"] = EDA_BIN + os.pathsep + os.environ.get("PATH", "")

MAGICRC = os.path.join(PDKPATH, "libs.tech/magic/sky130A.magicrc")
NETGEN_SETUP = os.path.join(PDKPATH, "libs.tech/netgen/sky130A_setup.tcl")
KL_DRC_DECK = os.path.join(KLAYOUT_PATH, "drc/sky130A_mr.drc")
KL_DRC_DECK_FULL = os.path.join(KLAYOUT_PATH, "drc/sky130A.lydrc")

DESIGNS_DIR = os.path.join(ROOT, "designs")          # sanitised design inputs (the only design data agents see)
RUNS_DIR = os.path.join(ROOT, "runs")
PRINCIPLES_DIR = os.path.join(ROOT, "principles")
PDK_DIR = os.path.join(ROOT, "pdk")

# ---- model back end
#   local        a vLLM server (OpenAI-compatible chat completions; Qwen thinking through the chat template). No key.
#   openai       the OpenAI Responses API (its reasoning models accept function tools only there). Needs a key.
#   openai-chat  any hosted OpenAI-compatible chat-completions API (set OLA_API_BASE). Needs a key.
PROVIDER = os.environ.get("OLA_PROVIDER", "local")
MODEL_NAME = os.environ.get("OLA_MODEL_NAME", "qwen3.5-9b")
API_BASE = os.environ.get("OLA_API_BASE", "http://127.0.0.1:8111/v1")
REVIEW_API_BASE = os.environ.get("OLA_REVIEW_API_BASE", API_BASE)
OPENAI_BASE = "https://api.openai.com/v1"
REASONING_EFFORT = os.environ.get("OLA_REASONING_EFFORT", "medium")      # hosted reasoning models: none | low | medium | high
API_MAX_OUTPUT = int(os.environ.get("OLA_API_MAX_OUTPUT", "16000"))       # hosted models: reply limit, reasoning included
API_KEY_FILE = os.path.expanduser(os.environ.get("OLA_API_KEY_FILE", "~/.config/openlayout-a/openai.key"))


def model_label():
    """The name a run is recorded under: $OLA_MODEL_LABEL when set, else the model's id. A second mode of one hosted model (thinking
    off, another effort) gets its own label, so its runs and result files stay apart from the first."""
    return os.environ.get("OLA_MODEL_LABEL") or MODEL_NAME


def api_key():
    """The key of the hosted API, first found of: $OLA_API_KEY, the first line of OLA_API_KEY_FILE (keep it mode 600, outside the
    project folder), $OPENAI_API_KEY. The file comes before the generic variable so that a key exported in the shell for some
    other service is not sent by accident. The key is never written to a run folder or a log."""
    k = os.environ.get("OLA_API_KEY")
    if not k and os.path.exists(API_KEY_FILE):
        k = (open(API_KEY_FILE).read().split() or [None])[0]
    k = k or os.environ.get("OPENAI_API_KEY")
    return k.strip().strip('"\u201c\u201d') if k else None


def use_provider(provider=None, model=None, effort=None, base=None):
    """Switch the whole process to another model back end (run.py / run_pll.py --provider ...)."""
    global PROVIDER, MODEL_NAME, API_BASE, REVIEW_API_BASE, REASONING_EFFORT
    if provider:
        PROVIDER = provider
        if provider == "openai" and not base:
            base = OPENAI_BASE
    if base:
        API_BASE = REVIEW_API_BASE = base
    if model:
        MODEL_NAME = model
    if effort:
        REASONING_EFFORT = effort


# Balance of matched nets (2026-11-27): dummies against supply diffusion (arraygen.orient_row), PL-11 / RT-21, RT-16 as a hard
# rule, and the target round after sign-off of a cell. Off unless OLA_BALANCE=1 (or run.py / run_pll.py --balance) while the model
# evaluation started before that date is still running, so that all its designs are made under the same rules.
BALANCE = os.environ.get("OLA_BALANCE", "0") == "1"
# arrange_options: up to ARRANGE_CUTS ways to cut the orders into rows are all laid out (per set of shapes; 13 components and fewer);
# above it only the ARRANGE_CUTS_PRUNED with the smallest estimated outline. ARRANGE_SECONDS ends the search whatever its size.
ARRANGE_CUTS = int(os.environ.get("OLA_ARRANGE_CUTS", "4000"))
ARRANGE_CUTS_PRUNED = int(os.environ.get("OLA_ARRANGE_CUTS_PRUNED", "600"))
ARRANGE_SECONDS = float(os.environ.get("OLA_ARRANGE_SECONDS", "240"))
# Levels (design.json "level") of designs that are laid out as a hierarchy of blocks (run_pll.py); everything else is a cell (run.py)
HIER_LEVELS = ("pll", "dac", "adc")
# Folding of long poly resistors (design.fold_plan): a flat cell's resistor longer than RES_FOLD_UM is drawn as k equal stripes in
# series, about RES_SEG_UM long, so that its array can take a shape that fits the floorplan (rows x stripes). Resistors of one
# poly type share the unit length where their lengths allow. 0 = never fold. The stripe length is corrected so that the k
# stripes have the resistance of the one long stripe by the PDK model (see design.FOLD_MODEL).
RES_FOLD_UM = float(os.environ.get("OLA_RES_FOLD_UM", "30"))
RES_SEG_UM = float(os.environ.get("OLA_RES_SEG_UM", "8"))
# Tuning stubs: match_length / match_capacitance lengthen the lighter net of a matched pair with a dead-end piece of met3 (a
# deliberate dummy load), and trim_wires leaves the net that lost more of a pair as much of its cut-off end as the pair needs.
#   inside (default)  only inside the layout outline: a stub never makes the layout larger. A pair that could only be equalised
#                     by metal sticking out stays unequal and fails RT-05 until both nets are routed alike.
#   any               also sticking out of the outline (the behaviour before 2026-11-28)
#   off               no dead-end metal at all: the two tools refuse and trim_wires removes every stub
TUNING_STUBS = {"0": "off", "off": "off", "1": "inside", "inside": "inside", "2": "any", "any": "any"}.get(os.environ.get("OLA_TUNING_STUBS", "inside"), "inside")
WAIVE_MIN_RES = os.environ.get("OLA_WAIVE_MIN_RES", "1") != "0"   # Magic flags its own l = 0.50 um poly resistor cell (engine._waive_min_res)

# Trace for learning / debugging (run.py --trace or OLA_TRACE=1): after every tool call that changes the layout a picture is saved to
# <run>/trace/ with the id of the call, and scripts/trace_html.py turns the run into one HTML page (every input, output and picture).
TRACE = os.environ.get("OLA_TRACE", "0") == "1"

# Pictures per request at most (a vLLM server started by serve/start_vllm.sh accepts 8): the pictures of the task plus the latest renders.
MAX_IMAGES = int(os.environ.get("OLA_MAX_IMAGES", "6"))
# Stages whose task carries the pictures that came with the design (designs/<name>/images): "" turns it off.
IMAGE_STAGES = tuple(x for x in os.environ.get("OLA_IMAGE_STAGES", "analysis,floorplan").split(",") if x)

# Floorplan candidates (2026-11-29): the floorplan stage of a cell makes FP_CANDIDATES floorplans at once (one worker each, in its
# own process), the best one is reviewed; when it does not pass, the next round starts FP_CANDIDATES workers from that best one
# with the review's findings, at most FP_OPTIMIZE such rounds. 1 candidate = the earlier loop (one worker per round).
FP_CANDIDATES = int(os.environ.get("OLA_FP_CANDIDATES", "3"))
FP_OPTIMIZE = int(os.environ.get("OLA_FP_OPTIMIZE", "3"))
FP_CANDIDATE_SECONDS = float(os.environ.get("OLA_FP_CANDIDATE_SECONDS", "2700"))      # one candidate's process is stopped after this
# a floorplan round does not wait for every worker: the first floorplan that meets all hard rules ends it (FP_FIRST_PASS); the
# last worker still running gets FP_STRAGGLER times the time the others took (0 = wait); an improvement round that removes no
# hard-rule failure is the last one (FP_STOP_NO_GAIN). Measured 2026-11-30 on four cells, see README
FP_FIRST_PASS = os.environ.get("OLA_FP_FIRST_PASS", "1") != "0"
FP_STRAGGLER = float(os.environ.get("OLA_FP_STRAGGLER", "1.3"))
FP_STOP_NO_GAIN = os.environ.get("OLA_FP_STOP_NO_GAIN", "1") != "0"
# every stage loop: a round that leaves the layout, or the failing hard rules and their measured values, as they were ends the
# stage, and a layout that was reviewed before is not reviewed (and simulated) again. Measured 2026-11-30: in 10 of 12 cell runs
# the routing rounds after the first changed nothing and took 58 % of the routing time
STOP_UNCHANGED = os.environ.get("OLA_STOP_UNCHANGED", "1") != "0"
# after the placement: rounds in which single components are moved or reshaped while that makes the outline smaller
# (workflow.Run.compaction); after the routing loop: rounds in which components of long nets are moved and those nets routed
# again (Run.routing_moves). 0 switches a step off
COMPACTION_ROUNDS = int(os.environ.get("OLA_COMPACTION_ROUNDS", "2"))
ROUTING_MOVE_ROUNDS = int(os.environ.get("OLA_ROUTING_MOVE_ROUNDS", "1"))
# 2026-12-01: a net may run over the matched component it belongs to (equal cover of the matched devices, RT-06), the two nets of
# a matched pair as mirrored columns; long nets are routed again by the shortest path after the routing loop. 0 = as before.
ROUTE_OVER_OWN = os.environ.get("OLA_ROUTE_OVER_OWN", "1") == "1"
SHORTEN_NETS = os.environ.get("OLA_SHORTEN_NETS", "1") == "1"
WIDEN_NETS = os.environ.get("OLA_WIDEN_NETS", "1") == "1"     # supply nets over the RT-20 resistance limit are redrawn wider after routing
# The module-level simulation of a block (this block extracted, the rest schematic) takes minutes to an hour. Its result depends
# only on the extracted netlists, the bench and the schematic, so it is kept under runs/_cache/module_sim and reused by every
# later run, resume, debugger round or reshape that arrives at the same netlists (ola/debug.py measure_block). "0" switches it off.
MEASURE_CACHE = os.environ.get("OLA_MEASURE_CACHE", "1") == "1"
# The area round keeps a new layout only when it is this much smaller (share of the area)
AREA_MIN_GAIN = float(os.environ.get("OLA_AREA_MIN_GAIN", "0.02"))
# a block over its RT-19 limit is simulated again with the wire capacitance of groups of nets left out (debug.wire_c_ablation):
# the ticket then names the nets that were MEASURED to cost the result, not the ones a rule of thumb suspects
ABLATION = os.environ.get("OLA_ABLATION", "1") == "1"
# before sign-off the engine cancels the systematic offset that is left on a layout with matched net pairs (tools.t_null_offset:
# a coupling finger sized against the offset the design's own bench measures); only with OLA_BALANCE=1 and from generation 5
NULL_OFFSET = os.environ.get("OLA_NULL_OFFSET", "1") == "1"
# before that, the single nets (supplies, clock, tail) that couple more to one net of a matched pair than to the other are drawn
# again by the mirroring router, kept only when the halves then differ less (tools.auto_mirror_routes); same conditions
MIRROR_REROUTE = os.environ.get("OLA_MIRROR_REROUTE", "1") == "1"
# the engine's pass before the offset trim: a matched pair that couples unequally to a net nothing resets (a node inside a
# transistor stack) is made equal there by coupling fingers (Toolbox.auto_equalise); OLA_EQUALISE=0 switches it off
EQUALISE = os.environ.get("OLA_EQUALISE", "1") == "1"
# a block of a larger design: the pin column of a net that a full-height column would load with more wire capacitance than
# its devices have covers the net's own terminals only, and the met3 track from its end to the block edge is kept free for the
# top level (rule RT-17, checks.short_pin); OLA_SHORT_PINS=0 gives every pin its full-height column again
SHORT_PINS = os.environ.get("OLA_SHORT_PINS", "1") == "1"
# the nets that are mirror images of each other through the circuit's own symmetry, beyond the pairs the notes list
# (design.symmetry_net_pairs: internal nets only), are routed and compared as partners; OLA_MIRROR_CLOSURE=0 switches it off
MIRROR_CLOSURE = os.environ.get("OLA_MIRROR_CLOSURE", "1") == "1"
# the currents of the nets and devices come from a short simulation of the schematic under the bench conditions with the
# largest currents (postsim.operating_currents: an LDO at full load), not from what the analysis declares: the trunk room of
# the device that carries them, the automatic straps and rule RT-24 then do not depend on a model. OLA_MEASURE_CURRENTS=0:
# the analysis' own statement again
MEASURE_CURRENTS = os.environ.get("OLA_MEASURE_CURRENTS", "1") == "1"
# before routing the engine puts the matched components back on their mirror axis and turns components so that each net of a
# pair keeps its side (tools.keep_axis, tools.keep_sides); same conditions
KEEP_AXIS = os.environ.get("OLA_KEEP_AXIS", "1") == "1"


def child_env():
    """The environment of a child process of this run (ola.fpcand): the switches that run.py / run_pll.py set in this process
    (model back end, balance) as the variables a new process reads them from. The API key is not in it: the child finds it the
    same way this process did (OLA_API_KEY / OLA_API_KEY_FILE)."""
    env = dict(os.environ)
    env.update(OLA_PROVIDER=PROVIDER, OLA_MODEL_NAME=MODEL_NAME, OLA_API_BASE=API_BASE, OLA_REVIEW_API_BASE=REVIEW_API_BASE,
               OLA_REASONING_EFFORT=REASONING_EFFORT, OLA_BALANCE="1" if BALANCE else "0", OLA_TRACE="0")
    return env


GRID = 0.005                                          # manufacturing grid, um
MAX_REVIEW_ROUNDS = 5


def new_run_dir(design_name):
    """A run folder of its own: runs/<design>/<date>_<time>, made here. Two runs of one design started in the same second (two
    evaluation jobs side by side) would otherwise share a folder; the second gets <date>_<time>_2, which still sorts by time."""
    import time
    ts = time.strftime("%Y%m%d_%H%M%S")
    for k in range(1, 100):
        d = os.path.join(RUNS_DIR, design_name, ts if k == 1 else f"{ts}_{k}")
        try:
            os.makedirs(d)
            return d
        except FileExistsError:
            continue
    raise RuntimeError(f"no free run folder for {design_name} at {ts}")
