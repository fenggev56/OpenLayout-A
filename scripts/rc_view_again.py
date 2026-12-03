#!/usr/bin/env python3
"""Repair the ports / net names of a finished run's R+C netlist (ola/engine.py rc_ports) and simulate the R+C view again.

    $OLA_PY scripts/rc_view_again.py runs/pll_shi2007/20261201_140956 [--full]

Nothing of the run is overwritten: the repaired netlist is signoff/extracted_rc_ports_fixed.spice, the simulation runs in
signoff/sim_rc_ports_fixed/, the result is signoff/postsim_rc_ports_fixed.json."""
import json, os, shutil, sys, time
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from ola import engine, hiersim as HS

run = sys.argv[1].rstrip("/")
name = os.path.basename(os.path.dirname(run)) if not run.startswith("runs/_scripted") else (sys.argv[3] if len(sys.argv) > 3 and not sys.argv[3].startswith("-") else "pll_shi2007")
so = os.path.join(run, "signoff")
rc = os.path.join(so, "extracted_rc_ports_fixed.spice")
shutil.copy(os.path.join(so, "extracted_rc.spice"), rc)
fix = engine.rc_ports(rc, os.path.join(so, "extracted_pex.spice"), name)
sim = json.load(open(os.path.join(so, "postsim.json")))
old = {"view": (sim.get("views") or {}).get("rc"), "compare": (sim.get("compare") or {}).get("rc")}
t0 = time.time()
sim = HS.of(name).add_view(sim, name, "rc", os.path.abspath(rc), os.path.abspath(os.path.join(so, "sim_rc_ports_fixed")), quick="--full" not in sys.argv)
out = {"run": run, "netlist_fix": fix, "before_the_fix": old, "rc_view": sim["views"].get("rc"), "compare_rc": (sim.get("compare") or {}).get("rc"),
       "compare_pex": (sim.get("compare") or {}).get("pex"), "seconds": round(time.time() - t0, 1)}
json.dump(out, open(os.path.join(so, "postsim_rc_ports_fixed.json"), "w"), indent=1, default=str)
print(json.dumps(out, indent=1, default=str)[:2500])
