#!/usr/bin/env python3
"""ola/debug.py cached_module_sim: the module-level simulation of a block is run once per (extracted netlists, bench, schematic).

Model-free and without ngspice: the simulator is a stand-in that counts its calls. What is checked is the key: the same netlists
give a hit from another folder (another run), a changed netlist / instance map / schematic result / bench gives a miss, comment
lines do not matter, a result that was cut off from outside is not kept, and OLA_MEASURE_CACHE=0 switches the cache off."""
import json, os, shutil, sys, tempfile
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from ola import config as C, debug as D

fails = 0


def ok(c, text):
    global fails
    fails += not c
    print(("ok  " if c else "FAIL"), text)


class Bench:
    """Stand-in for ola/pllsim.py / ola/adcsim.py."""
    __name__ = "ola.fake_bench"
    __file__ = None
    calls = 0
    tb = {"tasks": ["lock"], "limit": 20}
    answer = {"exercised": True, "f_out_change_pct": -3.2, "change_pct": {"pex": {"f_out_Hz": -3.0}, "rc": {"f_out_Hz": -3.2}}}

    @classmethod
    def testbench(cls, d):
        return cls.tb

    @classmethod
    def module_sim(cls, top, spec, ext, cwd, sch=None, quick=True, rc=None):
        cls.calls += 1
        return json.loads(json.dumps(cls.answer))


tmp = tempfile.mkdtemp()
keep = C.RUNS_DIR
C.RUNS_DIR = os.path.join(tmp, "runs")
try:
    top = "cache_test_design"
    pex, rc = os.path.join(tmp, "a_pex.spice"), os.path.join(tmp, "a_rc.spice")
    open(pex, "w").write("* made in run A\n.subckt blk A B\nX0 A B VSS VSS nfet w=1 l=0.15\nC0 A VSS 1f\n.ends\n")
    open(rc, "w").write("* made in run A\n.subckt blk A B\nX0 A.t0 B VSS VSS nfet w=1 l=0.15\nR0 A A.t0 2.0\n.ends\n")
    spec = {"design_name": "t__blk", "instances": [{"name": "U1", "netmap": {"A": "N1", "B": "N2"}, "devmap": {"M1": "U1_M1"}}]}
    sch = {"f_out_Hz": 1e9, "runtime_s": 12.0}
    r1 = D.cached_module_sim(Bench, top, spec, pex, rc, os.path.join(tmp, "runA", "sim"), sch)
    ok(Bench.calls == 1 and "from_cache" not in r1, "first time: simulated")
    # another run: the same layout extracted into another folder, another comment line, another runtime of the schematic view
    pex2, rc2 = os.path.join(tmp, "b_pex.spice"), os.path.join(tmp, "b_rc.spice")
    open(pex2, "w").write(open(pex).read().replace("run A", "run B"))
    open(rc2, "w").write(open(rc).read().replace("run A", "run B"))
    r2 = D.cached_module_sim(Bench, top, spec, pex2, rc2, os.path.join(tmp, "runB", "sim"), {**sch, "runtime_s": 99.0})
    ok(Bench.calls == 1 and r2.get("from_cache") and r2["f_out_change_pct"] == -3.2, f"same netlists in another run: taken from the cache ({r2.get('from_cache', {}).get('simulated_in', '')[-9:]})")
    ok({k: v for k, v in r2.items() if k != "from_cache"} == r1, "the cached result is the simulated one")
    n = Bench.calls
    open(pex2, "a").write("C1 B VSS 0.5f\n")
    D.cached_module_sim(Bench, top, spec, pex2, rc2, os.path.join(tmp, "runB", "sim"), sch)
    ok(Bench.calls == n + 1, "one more capacitor in the C netlist: simulated again")
    n = Bench.calls
    open(rc2, "w").write(open(rc).read().replace("2.0", "2.5"))
    D.cached_module_sim(Bench, top, spec, pex, rc2, os.path.join(tmp, "runB", "sim"), sch)
    ok(Bench.calls == n + 1, "another resistance in the R+C netlist: simulated again")
    n = Bench.calls
    spec2 = json.loads(json.dumps(spec))
    spec2["instances"][0]["netmap"]["B"] = "N3"
    D.cached_module_sim(Bench, top, spec2, pex, rc, os.path.join(tmp, "runB", "sim"), sch)
    ok(Bench.calls == n + 1, "the block connected to another net of the design: simulated again")
    n = Bench.calls
    D.cached_module_sim(Bench, top, spec, pex, rc, os.path.join(tmp, "runB", "sim"), {**sch, "f_out_Hz": 1.1e9})
    ok(Bench.calls == n + 1, "another schematic result (the reference changed): simulated again")
    n = Bench.calls
    Bench.tb = {"tasks": ["lock"], "limit": 15}
    D.cached_module_sim(Bench, top, spec, pex, rc, os.path.join(tmp, "runB", "sim"), sch)
    ok(Bench.calls == n + 1, "another bench record: simulated again")
    Bench.tb = {"tasks": ["lock"], "limit": 20}
    n = Bench.calls
    D.cached_module_sim(Bench, top, spec, pex, rc, os.path.join(tmp, "runC", "sim"), sch)
    ok(Bench.calls == n, "back to the first bench and netlists: a hit again")
    D.cached_module_sim(Bench, top, spec, pex, rc, os.path.join(tmp, "runC", "sim"), sch, quick=False)
    ok(Bench.calls == n + 1, "the full bench instead of the quick one: simulated")
    # a run that was cut off is not kept
    Bench.answer = {"exercised": True, "module": {"pex": {"error": "ngspice: timeout after 3600 s"}}}
    open(pex, "a").write("C9 A B 0.1f\n")
    n = Bench.calls
    D.cached_module_sim(Bench, top, spec, pex, rc, os.path.join(tmp, "runC", "sim"), sch)
    D.cached_module_sim(Bench, top, spec, pex, rc, os.path.join(tmp, "runC", "sim"), sch)
    ok(Bench.calls == n + 2, "a simulation that ran into a timeout is not stored: it is run again")
    Bench.answer = {"exercised": True, "f_out_change_pct": -100.0, "module": {"pex": {"error": "the output does not oscillate"}}}
    open(pex, "a").write("C10 A B 0.1f\n")
    n = Bench.calls
    D.cached_module_sim(Bench, top, spec, pex, rc, os.path.join(tmp, "runC", "sim"), sch)
    D.cached_module_sim(Bench, top, spec, pex, rc, os.path.join(tmp, "runC", "sim"), sch)
    ok(Bench.calls == n + 1, "a circuit that does not work with this block extracted IS a result: stored")
    C.MEASURE_CACHE = False
    n = Bench.calls
    D.cached_module_sim(Bench, top, spec, pex, rc, os.path.join(tmp, "runC", "sim"), sch)
    ok(Bench.calls == n + 1, "OLA_MEASURE_CACHE=0: always simulated")
    C.MEASURE_CACHE = True
finally:
    C.RUNS_DIR = keep
    shutil.rmtree(tmp, ignore_errors=True)
print(f"\n{fails} failure(s)")
sys.exit(1 if fails else 0)
