#!/usr/bin/env python3
"""Where the runs of an LDO evaluation stand:  python3 scripts/ldo_eval_status.py <tag> [<tag> ...]  (logs/<tag>/<model>_runs.tsv)

One line per run: stage or DONE, clean, area, tokens, and from the post-route simulation the numbers a regulator is judged by on
the schematic / the C netlist / the R+C netlist."""
import glob, json, os, sys
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
KEYS = [("in_regulation_at_full_load", "reg", 0), ("vout_imax_V", "vout", 4), ("load_reg_mV_per_mA", "loadreg", 4), ("dropout_imax_mV", "drop", 0),
        ("psrr_1kHz_imax_dB", "psrr1k", 1), ("load_step_undershoot_mV", "under", 0)]


def rows(tag):
    out = []
    for tsv in sorted(glob.glob(os.path.join(ROOT, "logs", tag, "*_runs.tsv"))):
        model = os.path.basename(tsv).split("_runs")[0]
        for line in open(tsv).read().splitlines()[1:]:
            d, log = line.split("\t")
            txt = open(os.path.join(ROOT, log)).read() if os.path.exists(os.path.join(ROOT, log)) else ""
            rd = next((w.split()[-1] for w in txt.splitlines() if "run dir" in w), None)
            r = {"tag": tag, "model": model, "design": d, "run": rd, "log": log, "log_tail": (txt.strip().splitlines() or [""])[-1][:200]}
            rec = {}
            try:
                rec = json.load(open(os.path.join(rd, "run_record.json")))
            except Exception:
                pass
            so = rec.get("signoff") or {}
            V = (so.get("postsim") or {}).get("views") or {}
            fp = ((so.get("metrics") or {}).get("routing") or {}).get("final") or ((so.get("metrics") or {}).get("floorplan") or {})
            stage, t = None, None
            try:
                for l in open(os.path.join(rd, "events.jsonl")):
                    if '"stage"' in l:
                        e = json.loads(l)
                        stage, t = e.get("stage", stage), e.get("t", t)
            except Exception:
                pass
            r.update(done=bool(rec.get("wall_clock_s")), seconds=rec.get("wall_clock_s"), stage=stage, t=t, clean=so.get("clean"),
                     drc=[(so.get("drc_magic") or {}).get("count"), (so.get("drc_klayout") or {}).get("count")], lvs=(so.get("lvs") or {}).get("match"),
                     tokens=(rec.get("stats") or {}).get("tokens_total"), area=fp.get("area_um2"), bbox=fp.get("bbox_um"),
                     views={v: V.get(v) for v in ("sch", "pex", "rc")}, completed_by_engine=rec.get("completed_by_engine"),
                     failed="Traceback" in txt or "Error" in r["log_tail"])
            out.append(r)
    return out


if __name__ == "__main__":
    for tag in sys.argv[1:]:
        for r in rows(tag):
            f = lambda v, k, nd: "-" if not isinstance(r["views"].get(v), dict) or not isinstance(r["views"][v].get(k), (int, float)) else f"{r['views'][v][k]:.{nd}f}"
            st = f"DONE {r['seconds']:.0f} s" if r["done"] else ("CRASHED" if r["failed"] else f"at {r['stage']} t={r['t']}")
            print(f"{r['model']:8s} {r['design']:25s} {st:22s} clean {str(r['clean']):5s} area {str(r['area']):9s} tok {str(r['tokens']):9s} | "
                  + " ".join(f"{lab} {f('sch', k, nd)}/{f('pex', k, nd)}/{f('rc', k, nd)}" for k, lab, nd in KEYS))
