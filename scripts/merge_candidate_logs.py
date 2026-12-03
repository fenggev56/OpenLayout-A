#!/usr/bin/env python3
"""Runs made before 2026-11-30 00:10 kept the episodes of their floorplan candidates only in <run>/floorplan_candidates/: put
them into the run's own logs afterwards (what ola.fpcand.merge_logs does during a run since then).

  $OLA_PY scripts/merge_candidate_logs.py <run dir> [...]        also every blocks/*/agent_* run below a hierarchical run
A candidate's episode gets a number that sorts just before the review of its round. Safe to call twice (a merged run is skipped)."""
import glob, json, os, re, sys
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from ola import fpcand as FC


def one(rd):
    cd = sorted(glob.glob(os.path.join(rd, "floorplan_candidates", "r*_c*")), key=lambda p: [int(x) for x in re.findall(r"\d+", os.path.basename(p))])
    if not cd or glob.glob(os.path.join(rd, "episodes", "*_floorplan_worker_all_r*_c*.json")):
        return 0
    t0 = os.path.getmtime(os.path.join(rd, "config.json"))
    done = 0
    for d in cd:
        rnd = int(re.match(r"r(\d+)_c", os.path.basename(d)).group(1))
        rev = sorted(glob.glob(os.path.join(rd, "episodes", f"*_floorplan_reviewer_all_r{rnd}.json")))
        if rev:
            before = int(os.path.basename(rev[0])[:3]) - 1
        else:                                               # a round without a review of its own: after the last floorplan episode
            fl = sorted(glob.glob(os.path.join(rd, "episodes", "*_floorplan_*.json"))) or sorted(glob.glob(os.path.join(rd, "episodes", "*_analysis_*.json")))
            before = int(os.path.basename(fl[-1])[:3]) if fl else 0
        k = int(re.search(r"_c(\d+)$", os.path.basename(d)).group(1))
        sp = os.path.join(d, "spec.json")
        off = (os.path.getmtime(sp) - t0) if os.path.exists(sp) else 0.0
        done += FC.merge_logs(rd, d, os.path.basename(d), round(off, 2), lambda: f"{before:03d}{'abcdefghij'[rnd % 10]}{k}")
    return done


if __name__ == "__main__":
    for r in sys.argv[1:]:
        for rd in [r] + sorted(glob.glob(os.path.join(r, "blocks", "*", "agent_*"))):
            n = one(rd)
            if n:
                print(f"{os.path.relpath(rd)}: {n} candidate episodes merged")
