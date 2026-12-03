#!/usr/bin/env python3
"""Tool-layer regression over every imported design, with the fixed (non-LLM) policy of scripted_flow.py.

  python tests/regress_all.py [out_dir]   -> one line per design, results/scripted_all.json
It answers one question: can the tools build a DRC- and LVS-clean layout of this design at all?"""
import glob, json, os, shutil, sys, tempfile, traceback
from concurrent.futures import ProcessPoolExecutor

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, ROOT)
sys.path.insert(0, HERE)


def one(args):
    name, out = args
    import scripted_flow
    rd = os.path.join(out, name)
    shutil.rmtree(rd, ignore_errors=True)
    os.makedirs(rd)
    try:
        s, tb = scripted_flow.run(name, rd, verbose=False)
        kinds = sorted({u["type"] for u in tb.D.units.values()})
        return {"design": name, "types": kinds, "units": len(tb.D.units), "magic_drc": s["magic_drc"], "klayout_drc": s["klayout_drc"], "lvs": s["lvs"],
                "size_um": [s["final"]["width_um"], s["final"]["height_um"]], "area_um2": s["final"]["area_um2"],
                "hard_failures": sorted(x for k in ("floorplan", "placement", "routing") for x in s[k]["hard_failures"])}
    except Exception as e:
        return {"design": name, "error": f"{type(e).__name__}: {str(e)[:300]}", "trace": traceback.format_exc()[-600:]}


if __name__ == "__main__":
    out = sys.argv[1] if len(sys.argv) > 1 else tempfile.mkdtemp(prefix="ola_regress_")
    from ola import config as C_
    names = sorted(os.path.basename(os.path.dirname(p)) for p in glob.glob(os.path.join(ROOT, "designs", "*", "design.json"))
                   if json.load(open(p)).get("level") not in C_.HIER_LEVELS)             # hierarchical designs: tests/scripted_pll.py
    names = [n for n in names if n in sys.argv[2:]] if len(sys.argv) > 2 else names      # further arguments: only these designs
    with ProcessPoolExecutor(int(os.environ.get("OLA_REGRESS_JOBS", "8"))) as ex:
        res = list(ex.map(one, [(n, out) for n in names]))
    ok = 0
    for r in res:
        if "error" in r:
            print(f"{r['design']:18s} ERROR {r['error']}")
            continue
        clean = r["magic_drc"] == 0 and r["klayout_drc"] == 0 and r["lvs"] == "Circuits match uniquely."
        ok += clean
        print(f"{r['design']:18s} {'/'.join(r['types']):22s} DRC {r['magic_drc']} / {r['klayout_drc']}  LVS {r['lvs'][:24]:24s} "
              f"{r['size_um'][0]:6.2f} x {r['size_um'][1]:6.2f}  hard-rule fails {r['hard_failures']}")
    print(f"\n{ok} of {len(res)} designs DRC- and LVS-clean")
    os.makedirs(os.path.join(ROOT, "results"), exist_ok=True)
    json.dump(res, open(os.path.join(ROOT, "results", "scripted_all.json"), "w"), indent=1)
