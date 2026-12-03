#!/usr/bin/env python3
"""Top-level routing of an existing PLL run, old scheme against new, on the same blocks and rows (no model needed).

  python tests/top_route_compare.py <finished pll run dir> [out dir under runs/]

Old: one trunk above every row, nets between rows through the spine at the right side. New: met5 trunks over the blocks,
one shared channel for neighbouring rows, risers at the nearest free place, rows shifted towards the blocks they connect to.
Prints wire length, DRC and LVS of both.
"""
import json, os, shutil, sys
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from ola import design as D, state as S, engine as E, assemble as A


def build(run, out, new, rows=None):
    rec = json.load(open(os.path.join(run, "run_record.json")))
    specs = json.load(open(os.path.join(run, "blocks.json")))
    d = D.Design(rec["design"], os.path.join(run, "top_design.json"))
    T = A.Top(d, specs)
    for k, sp in specs.items():
        st = S.StateStore(sp["design_name"], os.path.join(out, "blk", k))
        st.s = json.load(open(os.path.join(run, "blocks", k, "layout_state.json")))
        T.load_block(k, st.s, E.Engine(D.Design(sp["design_name"], sp["design"]), st, os.path.join(out, "blk", k, "work")))
    rows = rows or rec["stages"]["top_floorplan"]["rows"]
    T.arrange(rows)
    if not new and T.has_stacks():
        return {"skipped": "the trunk-and-spine scheme exists only for plain rows; this floorplan has stacks", "per_net": {}}
    if not new:                                           # the old placement: every row starts at x = 0
        y = {b: T.pos[b][1] for b in T.pos}
        for row in T.flat_rows():
            x = 0.0
            for b in row:
                T.pos[b] = (round(x, 3), y[b])
                x += T.blocks[b]["w"] + A.GAP
    store = S.StateStore(rec["design"], out)
    eng = E.Engine(d, store, os.path.join(out, "work"))
    T.assemble(store)
    order = [n for ch in (rec["stages"]["top_routing"].get("tracks") or []) for n in ch]
    order = list(dict.fromkeys(order))
    rep = T.route(eng, order=order) if new else T._spine_route(eng, None, order, None)
    drc, lv, kd = eng.drc_magic("all"), eng.lvs(), eng.drc_klayout()
    ln = sum(max(w["rect"][2] - w["rect"][0], w["rect"][3] - w["rect"][1]) for w in store.s["wires"] if not w.get("block"))
    bb = eng.layout_bbox()
    per = {}
    for w in store.s["wires"]:
        if not w.get("block"):
            per[w["net"]] = round(per.get(w["net"], 0) + max(w["rect"][2] - w["rect"][0], w["rect"][3] - w["rect"][1]), 1)
    how = {}
    for r in rep["routed"]:
        h = r.get("how", "trunks and spine")[:28]
        how[h] = how.get(h, 0) + 1
    eng.render_gds(os.path.join(out, "layout.png"), "all", maxpx=2000)
    return {"top_wire_um": round(ln), "failed": rep["failed"], "open": rep["still_open_nets"], "drc": [drc["count"], kd["count"]],
            "drc_rules": [(v["rule_id"], v["count"]) for v in drc["violations"][:4]], "lvs": lv["result"], "how": how,
            "bbox": [round(bb[2] - bb[0], 1), round(bb[3] - bb[1], 1)], "per_net": per}


if __name__ == "__main__":
    run = os.path.abspath(sys.argv[1])
    base = os.path.abspath(sys.argv[2]) if len(sys.argv) > 2 else os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "runs", "_scripted", "cmp_" + os.path.basename(os.path.dirname(run)))
    res = {}
    for tag, new in (("old", False), ("new", True)):
        out = os.path.join(base, tag)
        shutil.rmtree(out, ignore_errors=True)
        res[tag] = build(run, out, new)
        print(tag, {k: v for k, v in res[tag].items() if k != "per_net"}, flush=True)
    o, n = res["old"]["per_net"], res["new"]["per_net"]
    print("per net (old -> new um):", {k: (o.get(k), n.get(k)) for k in sorted(o, key=lambda k: -o[k])[:14]})
    json.dump(res, open(os.path.join(base, "compare.json"), "w"), indent=1)
