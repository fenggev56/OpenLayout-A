#!/usr/bin/env python3
"""The ten comparators of the dataset sky130-comparators in the evaluation set (scripts/import_hf_comparators.py). No model.

  python tests/cmp_dataset_test.py              every design loads with its labels, is linked, hides its reference, and its own
                                                decks give every decision right on the schematic at tt, ss and ff (about 1 minute)
  python tests/cmp_dataset_test.py --layout [name ...]
                                                also: a layout of each design by the fixed policy (no model), DRC, LVS, and the
                                                same decks on the extracted netlists (about 10 minutes, the designs in parallel)
"""
import json, os, shutil, sys
from concurrent.futures import ThreadPoolExecutor, ProcessPoolExecutor
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "scripts"))
from ola import config as C, design as D, postsim as PS, prompts as PR, debug as DBG
import import_hf_comparators as I

bad = 0
OUT = os.path.join(C.RUNS_DIR, "_scripted", "cmp_dataset_test")


def ok(cond, what, info=""):
    global bad
    bad += 0 if cond else 1
    print(("ok  " if cond else "FAIL"), what, str(info)[:300], flush=True)


def layout(name):
    """One design by the fixed policy -> summary, and the bench on schematic, extracted C and extracted R+C."""
    from ola import scripted as SC
    rd = os.path.join(OUT, "layout", name)
    shutil.rmtree(rd, ignore_errors=True)
    os.makedirs(rd)
    try:
        r, tb = SC.run(name, rd, verbose=False)
    except BaseException as e:
        return name, {"error": f"{type(e).__name__}: {str(e)[:300]}"}, None
    out = {k: r.get(k) for k in ("lvs", "magic_drc", "klayout_drc", "null_offset")}
    bb = tb.eng.layout_bbox()
    out["size_um"] = [round(bb[2] - bb[0], 2), round(bb[3] - bb[1], 2)]
    sim = None
    try:
        ex = tb.extraction(True)
        f = ex["files"]
        sim = PS.simulate(tb.D.d, {"sch": os.path.join(C.DESIGNS_DIR, name, "schematic.spice"), "pex": f["pex"], "rc": f.get("rc")}, os.path.join(rd, "sim"))
    except BaseException as e:
        sim = {"error": f"{type(e).__name__}: {str(e)[:300]}"}
    return name, out, sim


if __name__ == "__main__":
    names = list(I.NAMES.values())
    idx = {r["design"]: r for r in json.load(open(os.path.join(C.EVAL_SET, "index.json")))}
    ok(all(n in idx and idx[n]["group"] == "cmp" and idx[n]["level"] == "cmp" and idx[n]["has_reference_layout"] is False for n in names), "the ten designs are in the index of the set, without a reference layout")
    for n in names:
        p = os.path.join(C.DESIGNS_DIR, n)
        d = D.Design(n)
        c = d.d.get("constraints") or {}
        grid = all(abs(round(v / C.GRID) * C.GRID - v) < 1e-9 for x in d.devices.values() for k, v in x.items() if k in ("w", "l"))
        ok(os.path.islink(p) and d.devices and grid and c.get("groups", 0) >= 1 and not c.get("unknown_devices") and not c.get("unknown_nets")
           and "comparator.md" in [os.path.basename(f) for _, f in PR.pack_files(d)] and len(d.images_for()) == 2,
           f"{n}: linked, on the grid, labels applied, comparator skills, two pictures", {k: c.get(k) for k in ("groups", "net_pairs", "nets")})
        ref = os.path.join(C.EVAL_SET, "cmp", n, "reference", "bench.json")
        try:
            D.guard_path(ref)
            ok(False, f"{n}: the reference folder is not readable as an agent")
        except PermissionError:
            pass
    # the bench on the schematics
    shutil.rmtree(os.path.join(OUT, "sch"), ignore_errors=True)

    def sch(n):
        return n, PS.simulate(json.load(open(os.path.join(C.DESIGNS_DIR, n, "design.json"))), {"sch": os.path.join(C.DESIGNS_DIR, n, "schematic.spice")}, os.path.join(OUT, "sch", n))
    with ThreadPoolExecutor(len(names)) as ex:
        R = dict(ex.map(sch, names))
    for n in names:
        s = R[n].get("sch", R[n])
        d = json.load(open(os.path.join(C.DESIGNS_DIR, n, "design.json")))
        t = PS.targets(d, s) if "error" not in s else []
        ref = json.load(open(os.path.join(C.EVAL_SET, "cmp", n, "reference", "results", "results.json")))["tt"]["metrics"]
        ok("error" not in s and t and all(x["pass"] for x in t) and len(t) == len(d["requirement"]["targets"])
           and abs(s["delay_ps"] / (ref["delay"] * 1e12) - 1) < 0.10 and abs(s["power_uW"] / (ref["power"] * 1e6) - 1) < 0.10,
           f"{n}: schematic on its own decks: every target met, delay and power within 10 % of the dataset's stored values",
           s.get("error") or {k: s.get(k) for k in ("delay_ps", "power_uW", "tau_ps", "offset_mV")})
    ok(DBG.sense_of("tau_ps") < 0 and DBG.sense_of("held_correct_of_10") > 0 and DBG.sense_of("corners_correct_of_3") > 0 and DBG.sense_of("kickback_fC") < 0,
       "the debugger knows which way each new metric is better")
    if "--layout" in sys.argv:
        want = [a for a in sys.argv[sys.argv.index("--layout") + 1:] if a in names] or [n for n in names if not idx[n]["engine_cannot_draw_yet"]]
        with ProcessPoolExecutor(len(want)) as ex:
            L = list(ex.map(layout, want))
        json.dump({n: {"layout": o, "sim": s} for n, o, s in L}, open(os.path.join(OUT, "layout_results.json"), "w"), indent=1, default=str)
        for n, o, s in L:
            clean = "error" not in o and str(o.get("lvs", "")).startswith("Circuits match") and o.get("magic_drc") == 0 and o.get("klayout_drc") == 0
            ok(clean, f"{n}: the fixed policy draws it, DRC and LVS clean", o)
            if clean:
                v = (s or {})
                ran = all(isinstance(v.get(k), dict) and "error" not in v[k] for k in ("sch", "pex", "rc"))
                ok(ran, f"{n}: its decks run on the extracted netlists (C and R+C)",
                   {k: ({m: v[k].get(m) for m in v[k] if m.startswith(("correct", "corners", "held", "delay_ps", "offset"))} if isinstance(v.get(k), dict) else v.get(k)) for k in ("pex", "rc")} if isinstance(v, dict) else v)
                t = PS.targets(json.load(open(os.path.join(C.DESIGNS_DIR, n, "design.json"))), v.get("pex") or {}) if ran else []
                print(f"     {n}: targets met after layout (extracted C): {sum(x['pass'] for x in t)} of {len(t)}; null_offset: {json.dumps({k_: (o.get('null_offset') or {}).get(k_) for k_ in ('before', 'after', 'pair', 'skipped', 'note')})[:200]}")
    print(f"{bad} failure(s)")
    sys.exit(1 if bad else 0)
