#!/usr/bin/env python3
"""Top level of an existing PLL run again, without a model: the run's own rows, then the packer's proposals (stacks beside
tall blocks), each with channels fitted by a trial route, then DRC / LVS of the best one.

  python tests/top_pack_test.py <finished pll run dir> [--all] [--no-check]      (--all: sign off every proposal)
"""
import json, os, shutil, sys, time
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from ola import design as D, state as S, engine as E, assemble as A


def load(run, out):
    rec = json.load(open(os.path.join(run, "run_record.json")))
    specs = json.load(open(os.path.join(run, "blocks.json")))
    d = D.Design(rec["design"], os.path.join(run, "top_design.json"))
    T = A.Top(d, specs)
    for k, sp in specs.items():
        st = S.StateStore(sp["design_name"], os.path.join(out, "blk", k))
        st.s = json.load(open(os.path.join(run, "blocks", k, "layout_state.json")))
        T.load_block(k, st.s, E.Engine(D.Design(sp["design_name"], sp["design"]), st, os.path.join(out, "blk", k, "work")))
    return rec, d, T


def main():
    run = os.path.abspath(sys.argv[1] if len(sys.argv) > 1 and not sys.argv[1].startswith("-") else os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "runs", "pll_schober2016", "20261129_233427"))        # default: the newest clean run of this PLL
    root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    out = os.path.join(root, "runs", "_scripted", "pack_" + os.path.basename(os.path.dirname(run)))
    shutil.rmtree(out, ignore_errors=True)
    rec, d, T = load(run, out)
    n = [0]

    def mk():
        n[0] += 1
        st = S.StateStore(rec["design"], os.path.join(out, f"trial{n[0]}"))
        return E.Engine(d, st, os.path.join(out, f"trial{n[0]}", "work"))

    def show(tag, rows):
        t0 = time.time()
        T.fit(rows, A.GAP, mk)
        m = T.metrics()
        print(f"{tag}: {m['bbox_um'][0]:.0f} x {m['bbox_um'][1]:.0f} = {m['area_um2']:.0f} um2 (roomy channels {m['trial_route']['area_um2_with_a_track_for_every_net']:.0f}), "
              f"utilization {m['utilization']}, wire {m['trial_route']['wire_um']}, failed {m['trial_route']['failed']}, "
              f"open {m['trial_route']['still_open_nets']}, {time.time() - t0:.0f} s\n    rows {json.dumps(T.rows)}\n    how {m['trial_route']['how']}", flush=True)
        return m, T.spec()

    old = rec["signoff"]["size"]
    print(f"run as it is: {old['w_um']} x {old['h_um']} = {old['area_um2']} um2, blocks {sum(v['w'] * v['h'] for v in T.blocks.values()):.0f} um2")
    res = [("rows of the run",) + show("rows of the run", rec["stages"]["top_floorplan"]["rows"])]
    order = [b for row in A.Top._norm(rec["stages"]["top_floorplan"]["rows"]) for c in row for sub in c for b in sub]
    props = T.pack(order, limit=12)                          # as pack_blocks does: the best without nesting, then nested ones
    plain = next((c for c in props if not c["nested"]), None)
    for i, c in enumerate(([plain] if plain else []) + [c for c in props if c["nested"]][:3]):
        print(f"proposal {i}: estimated {c['estimated_area_um2']:.0f} um2, aspect {c['aspect_w_over_h']}, wire {c['estimated_wire_um']}, nested blocks {c['nested']}")
        res.append((f"proposal {i}",) + show(f"proposal {i}", c["rows"]))
    ok = [r for r in res if not r[1]["trial_route"]["failed"] and not r[1]["trial_route"]["still_open_nets"]]
    todo = ok if "--all" in sys.argv else [min(ok, key=lambda r: r[1]["area_um2"])] if ok else []
    bad = 0 if ok else 1
    for tag, m, spec in ([] if "--no-check" in sys.argv else todo):
        T.arrange(**spec)
        store = S.StateStore(rec["design"], os.path.join(out, "final_" + tag.replace(" ", "_")))
        eng = E.Engine(d, store, os.path.join(store.run_dir, "work"))
        T.assemble(store)
        rep = T.route(eng)
        drc, lv, kd = eng.drc_magic("all"), eng.lvs(), eng.drc_klayout()
        bb = eng.layout_bbox()
        eng.render_gds(os.path.join(store.run_dir, "layout.png"), "all", maxpx=2000)
        clean = not rep["failed"] and not rep["still_open_nets"] and drc["count"] == 0 and kd["count"] == 0 and lv.get("match")
        bad += 0 if clean else 1
        print(f"SIGN-OFF {tag}: {bb[2] - bb[0]:.1f} x {bb[3] - bb[1]:.1f} = {(bb[2] - bb[0]) * (bb[3] - bb[1]):.0f} um2 ({(bb[2] - bb[0]) * (bb[3] - bb[1]) / old['area_um2'] * 100:.0f} % of the run), "
              f"wire {rep['top_wire_um']}, failed {rep['failed']}, open {rep['still_open_nets']}, Magic DRC {drc['count']} "
              f"{[(v['rule_id'], v['count']) for v in drc['violations'][:4]]}, KLayout DRC {kd['count']}, LVS {lv['result']} -> {store.run_dir}/layout.png", flush=True)
    sys.exit(1 if bad else 0)


if __name__ == "__main__":
    main()
