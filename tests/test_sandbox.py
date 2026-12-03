#!/usr/bin/env python3
"""Answer-leak checks (spec recommendation 5). Run: python tests/test_sandbox.py

1. guard_path() refuses the reference area and anything outside the sandbox.
2. The sanitised design files contain no reference finger pattern and no layout wording.
3. No run-time module of the agents reads Test_data (only design.import_design and evaluate.py do, offline).
4. The tool schemas expose no file-path argument.
"""
import glob, json, os, re, sys
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from ola import config as C, design as D, tools as TL

fails = []


def check(ok, msg):
    print(("PASS  " if ok else "FAIL  ") + msg)
    if not ok:
        fails.append(msg)


for p in [os.path.join(C.TEST_DATA, "device-level/current_mirror/cm_n_1to1/cm_n_1to1.gds"),
          os.path.join(C.TEST_DATA, "device-level/current_mirror/cm_n_1to1/placement.json"),
          os.path.join(C.TEST_DATA, "medium-hard-level/flow/designs.py"),
          os.path.join(C.DESIGNS_DIR, "_audit/cm_n_1to1.json"), "/etc/passwd",
          os.path.join(C.DESIGNS_DIR, "cm_n_1to1/../../../Test_data/principles.md")]:
    try:
        D.guard_path(p)
        check(False, f"guard_path allowed {p}")
    except PermissionError:
        check(True, f"guard_path blocks {p}")
check(bool(D.guard_path(os.path.join(C.DESIGNS_DIR, "cm_n_1to1/design.json"))), "guard_path allows the sanitised design file")

pat = re.compile(r"ABBA|AABB|ABAB|BAAB|\bA B B A\b|\bDUM\b|interleav|interdigit|centroid|\brows?\b|\bring\b|stacked", re.I)
for f in sorted(glob.glob(os.path.join(C.DESIGNS_DIR, "*", "design.json"))):
    d = json.load(open(f))
    text = " ".join([d["title"], d["description"], d["sizing"]])
    hit = pat.findall(text)
    # requirement text is design intent ("centroids coincide", "continuous ring") and is kept; only explicit patterns are banned in it
    hit += D.PATTERN_WORDS.findall(d["requirement"]["text"])
    if d["category"] == "guard_ring":             # there the ring IS the requirement (latch-up protection), not a leaked answer
        hit = [h for h in hit if h.lower() != "ring"]
    keys = set(d) - {"name", "level", "category", "title", "description", "sizing", "requirement", "pins", "netlist", "devices", "notes", "nets", "pdk"}
    if d["level"] in ("pll", "dac", "adc", "ldo", "bandgap") and os.path.exists(os.path.join(os.path.dirname(f), "hier.json")):
        # A PLL comes with the circuit designer's layout guide instead of a reference layout. Its free text (cell roles, group notes,
        # net rules, floorplan and general notes) is given to the agents as it is, and it does contain advice in words ("ring" is
        # also the oscillator type). What must NOT reach them are the explicit per-group answers: pattern, match, dummies, sizes.
        g = json.load(open(os.path.join(os.path.dirname(f), "hier.json")))["guide"]
        leaked = sorted({k for c in g["cells"].values() for grp in c["groups"] for k in grp} & {"pattern", "match", "dummies", "sizes"})
        ok_keys = {"operating_point", "engine", "source"}       # engine: device models it cannot draw yet; source: where the netlist came from
        check(not leaked and keys <= ok_keys, f"{d['name']}: designer's guide without the per-group pattern / match / dummies / sizes fields {leaked}, "
                                             f"no extra fields {sorted(keys - ok_keys)}")
        continue
    check(not hit and not keys, f"{d['name']}: no layout wording {hit[:3]} and no extra fields {sorted(keys)}")

for f in sorted(glob.glob(os.path.join(C.ROOT, "ola", "**", "*.py"), recursive=True)):
    src = open(f).read()
    uses = "TEST_DATA" in src
    # postsim: testbenches only, returns numbers. layout_eval: runs the benchmark's scorer CODE on our own GDS with a spec built from
    # the design's own labels; it never reads the benchmark's specs, reference placements or results (checked below)
    ok = (not uses) or os.path.basename(f) in ("config.py", "design.py", "postsim.py", "layout_eval.py")
    if uses or True:
        check(ok, f"{os.path.relpath(f, C.ROOT)}: " + ("references TEST_DATA (allowed: config defines it, design.py imports offline and guards it)" if uses else "no reference-data access"))

le = open(os.path.join(C.ROOT, "ola", "layout_eval.py")).read()
check('"--spec"' in le and not re.search(r"['\"](specs|results|judge)['\"]", le), "layout_eval.py always passes its own --spec and names no specs / results / judge folder of the benchmark")
paths = [t["name"] for t in TL.SPECS for k in t["parameters"]["properties"] if re.search(r"path$|file|dir", k) and k != "path"]
check(not paths, f"no tool takes a file path argument {paths}")
filetools = [t["name"] for t in TL.SPECS if "path" in t["parameters"]["properties"] and t["parameters"]["properties"]["path"].get("type") == "string"]
check(filetools == ["read_file"], f"read_file is the only tool that takes a file name {filetools}")

# read_file: only the run folder and designs/ (no reference data, no way out by .., by an absolute path or by a link)
import tempfile
from ola.design import Design
from ola.engine import Engine, EngineError
from ola.state import StateStore
_n = "ota_5t"
_rd = tempfile.mkdtemp(dir=os.path.join(C.RUNS_DIR)) if os.path.isdir(C.RUNS_DIR) else tempfile.mkdtemp()
_d = Design(_n)
_st = StateStore(_n, _rd)
_tb = TL.Toolbox(_d, _st, Engine(_d, _st, os.path.join(_rd, "work")), _rd)
open(os.path.join(_rd, "note.txt"), "w").write("inside\n")
os.symlink(os.path.dirname(C.ROOT), os.path.join(_rd, "way_out"))
check(_tb.t_read_file("note.txt")["text"].endswith("inside"), "read_file reads a file of the run folder")
check("lines_in_file" in _tb.t_read_file("schematic"), "read_file reads the design's schematic")
for bad_path in (os.path.join(C.TEST_DATA, "anything"), "../../../Test_data/x", "/etc/hostname", "way_out/Test_data/x", os.path.join(C.ROOT, "evaluate.py"),
                 os.path.join(C.DESIGNS_DIR, "_audit", _n + ".json"), os.path.join(C.DESIGNS_DIR, "cm_n_1to1", "design.json"),
                 os.path.expanduser("~/.config/openlayout-a/openai.key")):
    try:
        _tb.t_read_file(bad_path)
        check(False, f"read_file refuses {bad_path[-40:]}")
    except EngineError as e:
        check("only files of this run folder" in str(e), f"read_file refuses ...{bad_path[-34:]}")
import shutil as _sh
_sh.rmtree(_rd, ignore_errors=True)
print("\n%d failure(s)" % len(fails))
sys.exit(1 if fails else 0)
