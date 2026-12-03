#!/usr/bin/env python3
"""Where the runs of a comparator evaluation stand: scripts/cmp_eval_status.py <tag> (logs/<tag>/<model>_runs.tsv)."""
import json, os, sys, glob
tag = sys.argv[1]
for tsv in sorted(glob.glob(f"logs/{tag}/*_runs.tsv")):
    model = os.path.basename(tsv).split("_runs")[0]
    for line in open(tsv).read().splitlines()[1:]:
        d, log = line.split("\t")
        txt = open(log).read() if os.path.exists(log) else ""
        rd = next((w.split()[-1] for w in txt.splitlines() if "run dir" in w), None)
        if not rd:
            print(f"{model:9s} {d:26s} not started"); continue
        rec = json.load(open(rd + "/run_record.json")) if os.path.exists(rd + "/run_record.json") else {}
        ev = [json.loads(l) for l in open(rd + "/events.jsonl") if l.strip()] if os.path.exists(rd + "/events.jsonl") else []
        stage = next((e.get("stage") for e in reversed(ev) if e.get("stage")), "?")
        so = rec.get("signoff") or {}
        v = ((so.get("postsim") or {}).get("views") or {})
        g = lambda view, k: (v.get(view) or {}).get(k)
        key = next((k for k in (v.get("sch") or {}) if k.startswith("correct_of")), "correct_of_17")
        done = rec.get("wall_clock_s")
        fin = ((so.get("metrics") or {}).get("routing") or {}).get("final") or {}
        print(f"{model:9s} {d:26s} {'DONE ' + str(round(done)) + ' s' if done else 'at ' + stage + ' t=' + str(round(ev[-1]['t']) if ev else 0):22s} "
              f"clean {so.get('clean')} | right sch/C/RC {g('sch', key)}/{g('pex', key)}/{g('rc', key)} held {g('pex', 'held_correct_of_10')} "
              f"offset {g('pex', 'offset_mV')} delay {g('sch', 'delay_ps')}->{g('pex', 'delay_ps')} | {fin.get('width_um')}x{fin.get('height_um')} | tokens {((rec.get('stats') or {}).get('tokens_total'))} | {os.path.basename(rd)}")
