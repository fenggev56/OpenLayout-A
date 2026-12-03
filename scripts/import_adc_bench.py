#!/usr/bin/env python3
"""Copy the ADC testbenches of the dataset into the evaluation set (eval_set/tools/adc_testbench/src).

The three ADCs of the evaluation set (SAR vanelzakker2010, delta-sigma prefasi2009, pipeline ryu2007) come with their own
transistor-level benches in Test_data/sky130-analog-designs/adc/flow/designs/<d>/ (`sim_adc.py <variant> sch|post <task>`
plus `bench/`), on top of the bench libraries of the dataset (adc_lib -> dac_lib -> pll_lib -> ldo_lib). Those files carry
absolute paths of the machine they were written on and need a model library that is not shipped. This script copies what
the benches import, keeps the relative folder layout of the dataset, and rewrites the foreign paths so that everything
is found from one root, the environment variable ADCB_SRC (set by eval_set/tools/adc_testbench/bench.py):

  <src>/adc_sizing/paper_designs      bench libraries (adc_lib.py, adc_ext.py, tb.py, compbench.py), designs/<d>.py
  <src>/adc_sizing/paper_designs/<d>  -> link to eval_set/adc/adc_<d>/reference/paper_design   (perf.json of the paper design)
  <src>/adc_sizing/reuse_component    the shared circuit blocks the design modules are built from
  <src>/dac|pll|ldo/paper_designs     dac_lib.py, pll_lib.py, ldo_lib.py and the model-library builder
  <src>/adc/flow/designs/<d>          sim_adc.py and bench/ of the design
  <src>/adc/variants/<d>/base         -> link to eval_set/adc/adc_<d>/reference/variant_base   (netlist.spice, params.json)

Reference data: nothing here is shown to a layout agent. Run again after the dataset changes:
  python3 scripts/import_adc_bench.py [--check]
"""
import os, re, shutil, sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
BASE = os.path.dirname(ROOT)
DATA = os.environ.get("OLA_TEST_DATA_SRC") or os.path.join(BASE, "Test_data", "sky130-analog-designs")
EV = os.environ.get("OLA_EVAL_SET") or os.path.join(BASE, "eval_set")
OUT = os.path.join(EV, "tools", "adc_testbench", "src")
DESIGNS = ("vanelzakker2010", "prefasi2009", "ryu2007")

FOREIGN = "/home/OTHERUSER/tmp_test/ic_agent/analog_layout"
# longest first: where each foreign folder is below <src>
MAP = [(FOREIGN + "/dataset_building/adc", "/adc_sizing"),
       (FOREIGN + "/dataset_building", "/_dataset_building"),
       (FOREIGN + "/layout/adc_layout", "/adc"),
       (FOREIGN + "/layout/pll_layout", "/_pll_layout"),
       (FOREIGN, "/_origin")]
SRC_EXPR = '__import__("os").environ["ADCB_SRC"] + '


def rewrite(text):
    """String literals that start with a foreign path become `<ADCB_SRC> + '<folder below src>...'`; what is left (comments) is
    made anonymous. Returns (text, number of rewritten literals)."""
    n = 0
    for old, new in MAP:
        pat = re.compile(r"(?P<f>[fFrR]?)(?P<q>['\"])" + re.escape(old) + r"(?![\w.])")
        text, k = pat.subn(lambda m: SRC_EXPR + m.group("f") + m.group("q") + new, text)
        n += k
    text = text.replace(FOREIGN, "<origin>")
    # the simulator of this machine, not of the one the benches were written on
    text = text.replace("NGSPICE = os.path.expanduser('~/eda_open/bin/ngspice')",
                        "NGSPICE = os.environ.get('ADCB_NGSPICE') or os.path.expanduser('~/eda_open/bin/ngspice')")
    return text, n


def put(src, dst, stats):
    os.makedirs(os.path.dirname(dst), exist_ok=True)
    if src.endswith(".py"):
        t, n = rewrite(open(src).read())
        open(dst, "w").write(t)
        stats["rewritten"] += n
    else:
        shutil.copyfile(src, dst)
    stats["files"] += 1


def tree(src, dst, stats, keep=(".py", ".json", ".md", ".sh"), skip_dirs=("work", "__pycache__", "bak", "out", "logs")):
    for d, sub, files in os.walk(src):
        sub[:] = [s for s in sub if s not in skip_dirs]
        for f in files:
            if f.endswith(keep) and not f.endswith((".pid", ".log", ".out")):
                put(os.path.join(d, f), os.path.join(dst, os.path.relpath(os.path.join(d, f), src)), stats)


def link(target, name):
    os.makedirs(os.path.dirname(name), exist_ok=True)
    if os.path.islink(name):
        os.unlink(name)
    os.symlink(os.path.relpath(target, os.path.dirname(name)), name)


def patch(path, old, new, count=1):
    t = open(path).read()
    if old not in t:
        raise SystemExit(f"{path}: expected text not found: {old[:80]}")
    open(path, "w").write(t.replace(old, new, count))


def main():
    st = {"files": 0, "rewritten": 0}
    keep = os.path.join(OUT, "dac", "paper_designs", "models")       # the generated model library (bench.ensure_models) survives a re-import
    tmp = OUT + "_models_keep"
    if os.path.isdir(keep):
        shutil.rmtree(tmp, ignore_errors=True)
        shutil.move(keep, tmp)
    shutil.rmtree(OUT, ignore_errors=True)
    if os.path.isdir(tmp):
        os.makedirs(os.path.dirname(keep), exist_ok=True)
        shutil.move(tmp, keep)
    pd = os.path.join(DATA, "adc_sizing", "paper_designs")
    for f in sorted(os.listdir(pd)):
        if f.endswith(".py"):
            put(os.path.join(pd, f), os.path.join(OUT, "adc_sizing", "paper_designs", f), st)
    for d in DESIGNS:
        put(os.path.join(pd, "designs", d + ".py"), os.path.join(OUT, "adc_sizing", "paper_designs", "designs", d + ".py"), st)
        link(os.path.join(EV, "adc", "adc_" + d, "reference", "paper_design"), os.path.join(OUT, "adc_sizing", "paper_designs", d))
        link(os.path.join(EV, "adc", "adc_" + d, "reference", "variant_base"), os.path.join(OUT, "adc", "variants", d, "base"))
        fd = os.path.join(DATA, "adc", "flow", "designs", d)
        put(os.path.join(fd, "sim_adc.py"), os.path.join(OUT, "adc", "flow", "designs", d, "sim_adc.py"), st)
        tree(os.path.join(fd, "bench"), os.path.join(OUT, "adc", "flow", "designs", d, "bench"), st)
    tree(os.path.join(DATA, "adc_sizing", "reuse_component"), os.path.join(OUT, "adc_sizing", "reuse_component"), st)
    for grp in ("dac", "pll", "ldo"):                 # the blocks of the other flows the ADC blocks are built from
        if os.path.isdir(os.path.join(DATA, grp, "reuse_component")):
            tree(os.path.join(DATA, grp, "reuse_component"), os.path.join(OUT, grp, "reuse_component"), st, keep=(".py",))
    put(os.path.join(DATA, "dac", "paper_designs", "dac_lib.py"), os.path.join(OUT, "dac", "paper_designs", "dac_lib.py"), st)
    for f in ("make_fast.py", "check_fast.py"):
        put(os.path.join(DATA, "dac", "paper_designs", "models", f), os.path.join(OUT, "dac", "paper_designs", "models", f), st)
    put(os.path.join(DATA, "pll", "paper_designs", "pll_lib.py"), os.path.join(OUT, "pll", "paper_designs", "pll_lib.py"), st)
    put(os.path.join(DATA, "ldo", "paper_designs", "ldo_lib.py"), os.path.join(OUT, "ldo", "paper_designs", "ldo_lib.py"), st)

    # where the results go: the folder the caller names (ADCB_OUT), not a work folder inside the bench sources
    fd = os.path.join(OUT, "adc", "flow", "designs")
    patch(os.path.join(fd, "vanelzakker2010", "sim_adc.py"), "SIM = f'{AD}/work/{V}/sim'", "SIM = os.environ.get('ADCB_OUT') or f'{AD}/work/{V}/sim'")
    patch(os.path.join(fd, "ryu2007", "sim_adc.py"), "SIM = f'{AD}/work/{V}/sim'", "SIM = os.environ.get('ADCB_OUT') or f'{AD}/work/{V}/sim'")
    patch(os.path.join(fd, "prefasi2009", "sim_adc.py"), "os.environ.setdefault('DUT_WORK', f'{AD}/work/{v}/sim')",
          "os.environ.setdefault('DUT_WORK', os.environ.get('ADCB_OUT') or f'{AD}/work/{v}/sim')")

    bad = []
    for d, _, files in os.walk(OUT):
        for f in files:
            p = os.path.join(d, f)
            if f.endswith(".py"):
                try:
                    compile(open(p).read(), p, "exec")
                except Exception as e:
                    bad.append((os.path.relpath(p, OUT), str(e)[:200]))
            if not os.path.islink(p) and f.endswith((".py", ".json", ".sh", ".md")) and "OTHERUSER" in open(p, errors="replace").read():
                bad.append((os.path.relpath(p, OUT), "a foreign path is left"))
    print(f"{st['files']} files -> {OUT}; {st['rewritten']} path literals rewritten; {len(bad)} problems")
    for b in bad:
        print("  ", *b)
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main())
