#!/usr/bin/env python3
"""Hierarchical tool-layer test with a fixed, non-LLM policy: default partition, every block with the scripted block policy,
then (assemble=True) the top level. Proves the tools can build a PLL DRC / LVS clean before any agent is involved.

  python tests/scripted_pll.py pll_schober2016 [run_dir] [--blocks-only] [--only BLOCK]
"""
import json, os, sys, tempfile, time, traceback
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from concurrent.futures import ThreadPoolExecutor
from ola import design as D, hier as H
from ola import scripted as SF


def block(name, spec, run_dir):
    t0 = time.time()
    try:
        d = D.Design(spec["design_name"], spec["design"])
        s, tb = SF.run(spec["design_name"], os.path.join(run_dir, "blocks", name, "run"), verbose=False, design=d)
        bb = tb.eng.comp_bbox()
        json.dump(tb.store.s, open(os.path.join(run_dir, "blocks", name, "layout_state.json"), "w"))
        return name, {"ok": s["magic_drc"] == 0 and s["klayout_drc"] == 0 and "uniquely" in s["lvs"], "magic_drc": s["magic_drc"],
                      "klayout_drc": s["klayout_drc"], "lvs": s["lvs"], "size": [round(bb[2] - bb[0], 2), round(bb[3] - bb[1], 2)],
                      "routing": s["routing"], "seconds": round(time.time() - t0, 1)}
    except Exception as e:
        return name, {"ok": False, "error": f"{type(e).__name__}: {str(e)[:700]}", "trace": traceback.format_exc()[-600:], "seconds": round(time.time() - t0, 1)}


if __name__ == "__main__":
    name = sys.argv[1]
    args = [a for a in sys.argv[2:] if not a.startswith("--")]
    run_dir = os.path.abspath(args[0]) if args else tempfile.mkdtemp(prefix="ola_pll_")
    only = sys.argv[sys.argv.index("--only") + 1] if "--only" in sys.argv else None
    top, hier = H.load(name)
    blocks = H.default_partition(hier)
    assert not H.check_partition(hier, top["devices"], blocks)
    specs = H.make_blocks(top, hier, blocks, os.path.join(run_dir, "blocks"))
    json.dump(specs, open(os.path.join(run_dir, "blocks.json"), "w"), indent=1)
    todo = {k: v for k, v in specs.items() if not only or k == only}
    with ThreadPoolExecutor(8) as ex:
        res = dict(ex.map(lambda kv: block(kv[0], kv[1], run_dir), todo.items()))
    for k, r in res.items():
        print(f"{k:14s} {specs[k]['n_devices']:3d} dev x{len(specs[k]['instances'])}  " +
              (f"DRC {r['magic_drc']}/{r['klayout_drc']} {r['lvs'][:24]} size {r['size']} rules {r['routing']} {r['seconds']} s" if "lvs" in r else r["error"][:600]))
    json.dump(res, open(os.path.join(run_dir, "blocks_result.json"), "w"), indent=1)
    if "--blocks-only" in sys.argv or only or not all(r["ok"] for r in res.values()):
        sys.exit(0 if all(r["ok"] for r in res.values()) else 1)
    # ---------------------------------------------------------------- top level
    from ola import state as S, engine as E, assemble as A
    t0 = time.time()
    json.dump({k: v for k, v in top.items()}, open(os.path.join(run_dir, "top_design.json"), "w"))
    dtop = D.Design(name, os.path.join(run_dir, "top_design.json"))
    T = A.Top(dtop, specs)
    engines = {}
    for k, sp in specs.items():
        st = S.StateStore(sp["design_name"], os.path.join(run_dir, "blocks", k, "asm"))
        st.s = json.load(open(os.path.join(run_dir, "blocks", k, "layout_state.json")))
        engines[k] = E.Engine(D.Design(sp["design_name"], sp["design"]), st, os.path.join(run_dir, "blocks", k, "asm", "work"))
        T.load_block(k, st.s, engines[k])
    # floorplan: the engine's packing (blocks in the order of the designer's floorplan groups; stacks beside tall blocks), each
    # proposal trial-routed with fitted channels; the smallest one that routes completely is taken
    order = sorted(T.blocks, key=lambda b: (T.blocks[b]["tag"] or "Z", b))
    n_trial = [0]

    def mk():
        n_trial[0] += 1
        st_ = S.StateStore(name, os.path.join(run_dir, "top_trial"))
        return E.Engine(dtop, st_, os.path.join(run_dir, "top_trial", "work"))
    best = None
    for c in T.pack(order)[:3]:
        T.fit(c["rows"], A.GAP, mk)
        m = T.metrics()
        bad = len(T.trial["failed"]) + len(T.trial["still_open_nets"])
        print(f"  proposal: {m['bbox_um']} = {m['area_um2']} um2, utilization {m['utilization']}, wire {T.trial['wire_um']}, unrouted {bad}", flush=True)
        if best is None or (bad, m["area_um2"]) < best[0]:
            best = ((bad, m["area_um2"]), T.spec())
    T.arrange(**best[1])
    rows = T.rows
    store = S.StateStore(name, os.path.join(run_dir, "top"))
    eng = E.Engine(dtop, store, os.path.join(run_dir, "top", "work"))
    T.assemble(store)
    diff = T.verify(eng, engines)
    print("top: rows", rows, "\n  ", {k: v for k, v in T.metrics().items() if k in ("bbox_um", "area_um2", "aspect_w_over_h", "utilization")},
          "geometry differences:", diff[:3] or "none")
    rep = T.route(eng)
    print("  routed", len(rep["routed"]), "failed", rep["failed"][:3], "open", rep["still_open_nets"][:8], "pins missing", rep["pins_missing"])
    from ola import tools as TL
    tb = TL.Toolbox(dtop, store, eng, os.path.join(run_dir, "top"))
    tb.stage, tb.top_level = "routing", True
    wire = lambda: round(sum(max(w["rect"][2] - w["rect"][0], w["rect"][3] - w["rect"][1]) for w in store.s["wires"]), 1)
    w0 = wire()
    tr = tb.trim_wires()                                  # the pin columns of the blocks, cut back to where the top level uses them
    print("  trim_wires:", {k: v for k, v in tr.items() if k not in ("largest", "by_net_um")}, "wire", w0, "->", wire(), "um")
    json.dump(store.s, open(os.path.join(run_dir, "top", "layout_state.json"), "w"))
    drc = eng.drc_magic("all")
    print("  Magic DRC", drc["count"], [(v["rule_id"], v["count"], v["locations_um"][:1]) for v in drc["violations"][:6]])
    lv = eng.lvs()
    print("  LVS", lv["result"], lv.get("devices_layout_vs_schematic"), lv.get("nets_layout_vs_schematic"), (lv.get("netgen_messages") or [])[:4],
          "open", list(lv["open_nets"])[:5], "shorts", lv["shorts"][:2])
    kd = eng.drc_klayout()
    print("  KLayout DRC", kd["count"], [(v.get("rule_id"), v.get("count")) for v in kd["violations"][:6]], f"  top level {round(time.time() - t0, 1)} s")
    eng.render_gds(os.path.join(run_dir, "top", f"{name}.png"))
