#!/usr/bin/env python3
"""Post-route simulation for finished runs that have none in their record (the bench was added after the run, or the
simulation was skipped): schematic, extracted C and, when the run has one, extracted R+C.

  source env.sh; $OLA_PY scripts/postsim_missing.py <run dir> [<run dir> ...]   or   --tsv logs/eval_sets_<tag>_runs.tsv

Only runs whose sign-off has an LVS match are simulated. The result goes to <run>/signoff/postsim.json and into
run_record.json ("signoff" -> "postsim", with "added_after_run": true); nothing else of the record is touched."""
import json, os, sys
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
from ola import postsim as PS, config as C


def one(rd):
    rd = os.path.abspath(rd)
    rp = os.path.join(rd, "run_record.json")
    if not os.path.exists(rp):
        return "no record"
    rec = json.load(open(rp))
    so = rec.get("signoff") or {}
    if "views" in (so.get("postsim") or {}):
        return "already simulated"
    if not (so.get("lvs") or {}).get("match"):
        return "no LVS match: not simulated"
    design = json.load(open(os.path.join(C.DESIGNS_DIR, rec["design"], "design.json")))
    design["_dir"] = os.path.join(C.DESIGNS_DIR, rec["design"])
    if not PS.available() or PS.testbench(design)[0] is None:
        return "no bench for this design"
    sd = os.path.join(rd, "signoff")
    views = {"sch": os.path.join(C.DESIGNS_DIR, rec["design"], "schematic.spice"), "pex": os.path.join(sd, "extracted_pex.spice"),
             "rc": os.path.join(sd, "extracted_rc.spice")}
    res = PS.simulate(design, views, os.path.join(sd, "sim"))
    ps = {"views": res, "targets": {v: PS.targets(design, r) for v, r in res.items() if "error" not in r}, "added_after_run": True}
    json.dump(ps, open(os.path.join(sd, "postsim.json"), "w"), indent=1)
    so["postsim"] = ps
    rec["signoff"] = so
    json.dump(rec, open(rp, "w"), indent=1, default=str)
    sj = os.path.join(sd, "signoff.json")
    if os.path.exists(sj):
        s2 = json.load(open(sj))
        s2["postsim"] = ps
        json.dump(s2, open(sj, "w"), indent=1, default=str)
    return "simulated: " + ", ".join(f"{v} {'error' if 'error' in r else 'ok'}" for v, r in res.items())


if __name__ == "__main__":
    args = sys.argv[1:]
    runs = []
    if args and args[0] == "--tsv":
        for l in open(args[1]).read().splitlines()[1:]:
            t = l.split("\t")
            if len(t) > 1 and t[1]:
                runs.append(t[1])
    else:
        runs = args
    for rd in runs:
        try:
            print(rd, "->", one(rd), flush=True)
        except Exception as e:
            print(rd, "-> FAILED", repr(e)[:300], flush=True)
