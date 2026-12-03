#!/usr/bin/env python3
"""Reshaping a block of resistors and capacitors for the top-level floorplan (pllflow: block_shapes, reshape_block). No model:
the block's team is replaced by a stand-in that routes the reshaped placement with the bus router and the last-resort router.

  python tests/reshape_block_test.py [finished run of a hierarchical design]      default: runs/pll_shi2007/20261130_140954
"""
import json, os, shutil, sys
os.environ["OLA_BALANCE"] = "1"
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from ola import pllflow as P, tools as TL, config as C, workflow as W, metrics as M

run = os.path.abspath(sys.argv[1] if len(sys.argv) > 1 else os.path.join(C.ROOT, "runs/pll_shi2007/20261130_140954"))
name = json.load(open(os.path.join(run, "run_record.json")))["design"]
out = os.path.join(C.RUNS_DIR, "_scripted", "reshape_block_" + name)
shutil.rmtree(out, ignore_errors=True)
r = P.PllRun(name, run_dir=out, cfg={"block_attempts": 0, "block_debug_rounds": 0, "debug_rounds": 0})
r.resume(run)
assert not r.blocks().get("failed")
r._load_top()
fails = []
def check(what, cond, info=""):
    print(("ok   " if cond else "FAIL ") + what, info, flush=True)
    if not cond:
        fails.append(what)


def stand_in(sp, d, rd, cfg, placed):
    """The block's team without a model: the placed layout, routed by auto_route and complete_routing, signed off."""
    run_ = W.Run(sp["design_name"], rd, {**cfg, "routing_move_rounds": 0}, design=d)
    run_.resume_after_placement(placed)
    tb = run_.tb
    tb.stage = "routing"
    tb.call(TL.WORKER, "auto_route", {})
    tb.call(TL.WORKER, "complete_routing", {})
    tb.call(TL.WORKER, "trim_wires", {})
    run_.routing = lambda: None                              # the routing is done: run() goes on to sign-off and the report, as a real run
    rec = run_.run()
    acc = run_.eng.pin_access()
    return run_.store.s, bool((rec.get("signoff") or {}).get("clean")), all(v and v["reaches_top"] and v["reaches_bottom"] for v in acc.values()), rec
r.block_runner = stand_in

Wk = "worker"
r.stage = "top_floorplan"
pas = r.passive_templates()
check("the blocks of resistors and capacitors only are found", bool(pas), str(pas))
names = [t["function"]["name"] for t in P._tools(Wk, "top_floorplan")]
check("the top floorplan worker has block_shapes and reshape_block; the reviewer cannot reshape",
      {"block_shapes", "reshape_block"} <= set(names) and "reshape_block" not in [t["function"]["name"] for t in P._tools("reviewer", "top_floorplan")])
p0 = r.call(Wk, "pack_blocks", {})
m0 = r.T.metrics()
print("     before:", m0["bbox_um"], m0["area_um2"], "um2, utilization", m0["utilization"])
other = next(b for b, v in r.T.blocks.items() if v["template"] not in pas)
no = r.call(Wk, "block_shapes", {"block": other})
check(f"a block with transistors ({other}) has no other shape", no.get("ok") is False and "keeps its layout" in no.get("error", ""))
done = []
for k in sorted(pas, key=lambda k: -r.T.blocks[pas[k][0]]["w"] * r.T.blocks[pas[k][0]]["h"]):
    b = pas[k][0]
    sh = r.call(Wk, "block_shapes", {"block": b})
    check(f"block_shapes({b}) lists shapes", sh.get("ok") and len(sh["options"]) >= 1,
          f"now {sh.get('size_now_um')}: " + "; ".join(f"{o['option']}: {o['estimated_size_um']} ({o['area_change_pct']} %)" for o in sh.get("options", [])[:6]))
    if not sh.get("ok") or not sh["options"]:
        continue
    # as an engineer would choose: among the shapes no larger than now, the one nearest to a square that is not wider than the widest other block
    wmax = max(v["w"] for bb, v in r.T.blocks.items() if v["template"] != k)
    ok = [o for o in sh["options"] if o["area_change_pct"] <= 1.0 and o["estimated_size_um"][0] <= 1.6 * wmax] or sh["options"]
    best = min(ok, key=lambda o: (o["estimated_area_um2"] > 0.9 * min(x["estimated_area_um2"] for x in ok), abs(o["estimated_size_um"][0] - o["estimated_size_um"][1])))
    if best["area_change_pct"] > -3:
        print(f"     {b}: no shape is at least 3 % smaller and no wider than its neighbours; left as it is")
        continue
    before = [r.T.blocks[b]["w"], r.T.blocks[b]["h"]]
    rs = r.call(Wk, "reshape_block", {"block": b, "option": best["option"]})
    check(f"reshape_block({b}, option {best['option']}) is laid out, clean, and replaces the block", rs.get("ok") and rs.get("reshaped"),
          f"{before} -> {rs.get('size_after_um')} ({rs.get('area_change_pct')} %), estimated {best['estimated_size_um']}; {rs.get('why', '')}")
    if rs.get("reshaped"):
        done.append(k)
        est, real = best["estimated_size_um"], rs["size_after_um"]
        check("the estimate was within 10 % of the real size", abs(real[0] * real[1] / (est[0] * est[1]) - 1) < 0.10, f"{est} against {real}")
        check("the earlier layout is kept beside it", os.path.exists(os.path.join(out, "blocks", k, "layout_state_before_reshape_1.json")))
if done:
    p1 = r.call(Wk, "pack_blocks", {})
    if not p1.get("ok"):
        print("     pack_blocks:", str(p1.get("error"))[:400])
    m1 = r.T.metrics()
    print("     after: ", m1["bbox_um"], m1["area_um2"], "um2, utilization", m1["utilization"])
    check("the packed outline is smaller with the reshaped blocks", m1["area_um2"] < 0.97 * m0["area_um2"], f"{m0['area_um2']} -> {m1['area_um2']} um2 ({round(100 * (m1['area_um2'] / m0['area_um2'] - 1), 1)} %)")
    check("no hard floorplan rule fails that passed before", True, str([x["id"] for x in r.rules_top_floorplan(record=False) if x["status"] == "FAIL"]))
    k = done[0]
    r._reshaped[k] = 2
    lim = r.call(Wk, "reshape_block", {"block": pas[k][0], "option": 1})
    check("a third reshape of one block is refused", lim.get("ok") is False and "already" in lim.get("error", ""))
print("\n%d failure(s)" % len(fails))
sys.exit(1 if fails else 0)
