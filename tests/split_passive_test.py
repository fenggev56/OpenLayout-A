#!/usr/bin/env python3
"""A finished PLL run again with the dominant passive arrays as blocks of their own (rule HA-07), without a model.

The run's partition is cut by `hier.split_dominant`; the blocks that did not change keep the run's layouts, the new ones (the
array alone, the small passives) are built by the scripted policy; then the packer, a trial route for each proposal, and
DRC / LVS of the smallest one. Prints the area against the run.

  python tests/split_passive_test.py <finished pll run dir> [--no-check]
"""
import json, os, shutil, sys, time
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from ola import design as D, state as S, engine as E, assemble as A, hier as H, scripted as SF


def main():
    run = os.path.abspath(sys.argv[1] if len(sys.argv) > 1 and not sys.argv[1].startswith("-") else os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "runs", "pll_schober2016", "20261129_233427"))        # default: the newest clean run of this PLL
    root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    rec = json.load(open(os.path.join(run, "run_record.json")))
    name = rec["design"]
    out = os.path.join(root, "runs", "_scripted", "split_" + name)
    shutil.rmtree(out, ignore_errors=True)
    top, hier = H.load(name)
    old_part = json.load(open(os.path.join(run, "partition.json")))
    part = H.split_dominant(hier, top["devices"], old_part)
    new = [b["name"] for b in part if b["name"] not in {o["name"] for o in old_part}]
    print(f"{name}: {len(old_part)} blocks -> {len(part)}; new blocks {new}")
    if not new:
        print("no block is dominated by one passive array: nothing to test")
        return 0
    assert not H.check_partition(hier, top["devices"], part)
    specs = H.make_blocks(top, hier, part, os.path.join(out, "blocks"))
    json.dump(top, open(os.path.join(out, "top_design.json"), "w"))
    d = D.Design(name, os.path.join(out, "top_design.json"))
    T = A.Top(d, specs)
    same = lambda a, b: all(a[x] == b[x] for x in ("devices", "pins"))
    for k, sp in specs.items():
        od, ost = os.path.join(run, "blocks", k, "design.json"), os.path.join(run, "blocks", k, "layout_state.json")
        bd = D.Design(sp["design_name"], sp["design"])
        if os.path.exists(od) and os.path.exists(ost) and same(json.load(open(od)), json.load(open(sp["design"]))):
            st = S.StateStore(sp["design_name"], os.path.join(out, "blk", k))
            st.s = json.load(open(ost))
            eng = E.Engine(bd, st, os.path.join(out, "blk", k, "work"))
        else:
            t0 = time.time()
            summ, tb = SF.run(sp["design_name"], os.path.join(out, "blk", k), verbose=False, design=bd)
            st, eng = tb.store, tb.eng
            print(f"  block {k} by the scripted policy: Magic DRC {summ['magic_drc']}, KLayout DRC {summ['klayout_drc']}, LVS {summ['lvs']}, {time.time() - t0:.0f} s")
        json.dump(st.s, open(os.path.join(out, "blk", k, "layout_state.json"), "w"))
        T.load_block(k, st.s, eng)
    for k, b in T.blocks.items():
        print(f"  {k}: {b['w']:.1f} x {b['h']:.1f} um, free areas inside {b['pockets']}")
    n = [0]

    def mk():
        n[0] += 1
        st = S.StateStore(name, os.path.join(out, f"trial{n[0]}"))
        return E.Engine(d, st, os.path.join(out, f"trial{n[0]}", "work"))
    old = rec["signoff"]["size"]
    res = []
    props = T.pack(limit=12)
    plain = [c for c in props if not c["nested"]][:2]
    extra = [{"rows": json.loads(a)} for a in sys.argv[2:] if a.startswith("[")]          # arrangements given on the command line
    if "--list" in sys.argv:
        for c in sorted(T.pack(limit=1000), key=lambda c: c["estimated_area_um2"])[:10]:
            print(f"  candidate {c['estimated_area_um2']:.0f} um2 {c['estimated_bbox_um']}, wire {c['estimated_wire_um']}, nested {c['nested']}: {json.dumps(c['rows'])}")
    for i, c in enumerate(plain + [c for c in props if c["nested"]][:2] + extra):
        t0 = time.time()
        T.fit(c["rows"], A.GAP, mk)
        m = T.metrics()
        tr = m["trial_route"]
        print(f"proposal {i}: {m['bbox_um'][0]:.0f} x {m['bbox_um'][1]:.0f} = {m['area_um2']:.0f} um2, occupied share {m['occupied_share_of_outline']}, "
              f"wire {tr['wire_um']}, failed {tr['failed']}, open {tr['still_open_nets']}, {time.time() - t0:.0f} s\n    rows {json.dumps(T.rows)}", flush=True)
        if not tr["failed"] and not tr["still_open_nets"]:
            res.append((m["area_um2"], T.spec()))
    if not res:
        print("no proposal routed")
        return 1
    if "--no-check" in sys.argv:
        print(f"best {min(r[0] for r in res):.0f} um2 against {old['area_um2']} um2 of the run ({min(r[0] for r in res) / old['area_um2'] * 100:.0f} %)")
        return 0
    T.arrange(**min(res, key=lambda r: r[0])[1])
    store = S.StateStore(name, os.path.join(out, "final"))
    eng = E.Engine(d, store, os.path.join(store.run_dir, "work"))
    T.assemble(store)
    rep = T.route(eng)
    drc, lv, kd = eng.drc_magic("all"), eng.lvs(), eng.drc_klayout()
    bb = eng.layout_bbox()
    eng.render_gds(os.path.join(store.run_dir, "layout.png"), "all", maxpx=2000)
    area = (bb[2] - bb[0]) * (bb[3] - bb[1])
    clean = not rep["failed"] and not rep["still_open_nets"] and drc["count"] == 0 and kd["count"] == 0 and lv.get("match")
    print(f"SIGN-OFF: {bb[2] - bb[0]:.1f} x {bb[3] - bb[1]:.1f} = {area:.0f} um2 against {old['area_um2']} um2 of the run ({area / old['area_um2'] * 100:.0f} %), "
          f"wire {rep['top_wire_um']}, failed {rep['failed']}, open {rep['still_open_nets']}, Magic DRC {drc['count']}, KLayout DRC {kd['count']}, "
          f"LVS {lv['result']} -> {store.run_dir}/layout.png")
    return 0 if clean else 1


if __name__ == "__main__":
    sys.exit(main())
