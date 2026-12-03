#!/usr/bin/env python3
"""The top-floorplan tools of the agent flow on the blocks of a finished PLL run, without a model: pack_blocks, arrange_blocks
with a stack, the rules, get_metrics, render, then assembly and route_top with sign-off checks.

  python tests/top_tools_test.py <finished pll run dir>
"""
import json, os, shutil, sys
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from ola import pllflow as P, checks as K, config as C

run = os.path.abspath(sys.argv[1] if len(sys.argv) > 1 and not sys.argv[1].startswith("-") else os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "runs", "pll_schober2016", "20261129_233427"))        # default: the newest clean run of this PLL
name = json.load(open(os.path.join(run, "run_record.json")))["design"]
out = os.path.join(C.RUNS_DIR, "_scripted", "tools_" + name)
shutil.rmtree(out, ignore_errors=True)
r = P.PllRun(name, run_dir=out, cfg={"block_attempts": 0, "block_debug_rounds": 0, "debug_rounds": 0})
r.resume(run)
b = r.blocks()                                                    # every block is taken over from the finished run: no model call
assert not b.get("failed"), b.get("failed")
r._load_top()
r.stage = "top_floorplan"
W = "worker"
fails = []


def check(what, cond, info=""):
    print(("ok   " if cond else "FAIL ") + what, info, flush=True)
    if not cond:
        fails.append(what)


res = r.call(W, "pack_blocks", {})
check("pack_blocks returns proposals", res.get("ok") and len(res["proposals_tried"]) >= 1, json.dumps(res.get("proposals_tried", res))[:600])
rows0, more = res["in_place_now"], [c["rows"] for c in res.get("further_proposals_not_tried", [])]
res = r.call(W, "arrange_blocks", {"rows": [[b_ for row in r.T.flat_rows() for b_ in row]]})          # one long row: must break the rules
m = res["metrics"]
check("one long row is measured", res.get("ok"), f"area {m['area_um2']} utilization {m['utilization']} aspect {m['aspect_w_over_h']}")
summ = K.summarise(r.rules_top_floorplan(record=False))
check("one long row fails a hard rule", bool(summ["hard_failures"]), str(summ["hard_failures"]))
res = r.call(W, "arrange_blocks", {"rows": [["NO_SUCH_BLOCK"]]})
check("an unknown block is refused", not res.get("ok"), res.get("error", "")[:120])
for rows in more:                                                  # rule TF-07 wants three arrangements tried: a design whose packer
    if len(getattr(r, "tried", [])) >= 3:                          # finds no nested proposal has tried only two by now
        break
    r.call(W, "arrange_blocks", {"rows": rows})
res = r.call(W, "arrange_blocks", {"rows": rows0})
m = res["metrics"]
check("the packed arrangement is accepted again", res.get("ok") and not m["trial_route"]["failed"],
      f"area {m['area_um2']} utilization {m['utilization']} wire {m['trial_route']['wire_um']}")
best = res.get("shortest_wire_among_the_compact_ones")
if isinstance(best, dict):                                         # rule TF-07 (hard): among the compact arrangements the shortest wires win
    res = r.call(W, "arrange_blocks", {"rows": best["rows"]})
    m = res["metrics"]
    print("     TF-07: taking the compact arrangement with the shortest wires:", m["area_um2"], "um2,", m["trial_route"]["wire_um"], "um")
rules = r.rules_top_floorplan()
summ = K.summarise(rules)
if "TF-07" in summ["hard_failures"]:                               # one of the further proposals was smaller: take what the rule names
    t7 = next(x for x in rules if x["id"] == "TF-07")["measured"]
    pick = t7["shortest_wire_among_the_compact_ones"] if isinstance(t7.get("shortest_wire_among_the_compact_ones"), dict) else t7.get("smallest_area_tried")
    if isinstance(pick, dict) and t7["arrangements_tried"] >= 3:
        m = r.call(W, "arrange_blocks", {"rows": pick["rows"]})["metrics"]
        rules = r.rules_top_floorplan()
        summ = K.summarise(rules)
check("hard floorplan rules pass on it", not summ["hard_failures"], f"hard {summ['hard_failures']} soft {summ['soft_warnings']}")
check("the empty areas are listed", len(m["largest_empty_areas"]) >= 1, json.dumps(m["largest_empty_areas"][:2])[:300])
res = r.call(W, "get_cost", {})
check("floorplan cost", res.get("ok") and res["cost"] is not None and "area_um2" in res["parts"], {k: res.get(k) for k in ("cost", "parts")})
check("floorplan losses are named", len(res.get("largest_losses", [])) >= 1, [l["what"][:60] for l in res.get("largest_losses", [])[:3]])
res = r.call(W, "render", {})
check("render", res.get("ok") and os.path.exists(res["image"]), res.get("image", ""))
print("floorplan:", json.dumps(r.T.rows))
# ---- routing stage, as the flow does it
from ola.state import StateStore
from ola.engine import Engine
from ola import tools as TL
r.stage = "top_routing"
r.store = StateStore(name, os.path.join(out, "top"))
r.eng = Engine(r.design, r.store, os.path.join(out, "top", "work"))
r.tb = TL.Toolbox(r.design, r.store, r.eng, os.path.join(out, "top"), r.log, r.lock)
r.tb.stage = "routing"
r.tb.top_level = True
r.T.assemble(r.store)
check("copied blocks reproduce the block geometry", not r.T.verify(r.eng, r.block_engines))
res = r.call(W, "get_top_nets", {})
order = list(reversed(res["default_order_lowest_track_first"]))            # another order than the trial route used
res = r.call(W, "route_top", {"order": order})
check("route_top with another track order", res.get("ok") and not res["failed"] and not res["still_open_nets"],
      f"failed {[(f['net'], f['reason'][:100]) for f in res.get('failed', [])]} open {res.get('still_open_nets')} wire {res.get('top_wire_um')}")
if res.get("still_open_nets"):
    r.call(W, "clear_top_routes", {})
    res = r.call(W, "route_top", {})
    check("route_top in the default order", not res["failed"] and not res["still_open_nets"], str(res["still_open_nets"]))
rules = r.rules_top_routing()
summ = K.summarise(rules)
check("hard routing rules pass", not summ["hard_failures"], f"hard {summ['hard_failures']} soft {summ['soft_warnings']}")
res = r.call(W, "get_cost", {})
check("routing cost with matched-net terms", res.get("ok") and "matched_C_diff_pct" in res["parts"], res.get("parts"))
t11 = next((x for x in rules if x["id"] == "TR-11"), None)
check("TR-11 measures the extracted capacitance of matched pairs", t11 is not None and isinstance(t11["measured"], list),
      [(p["nets"], p["diff_pct"]) for p in (t11 or {}).get("measured", [])][:4])
worst = max((t11 or {}).get("measured", []) or [None], key=lambda p: p["diff_pct"] if p else -1)
if worst and worst["diff_pct"] > 3:
    res = r.call(W, "match_length", {"net_a": worst["nets"][0], "net_b": worst["nets"][1]})
    res = r.call(W, "match_capacitance", {"net_a": worst["nets"][0], "net_b": worst["nets"][1]})
    print("     match_capacitance on", worst["nets"], "->", {k: res.get(k) for k in ("before", "after", "measured_fF_per_um", "error")})
    check("after trimming: still no open net, DRC clean", not K.summarise(r.rules_top_routing())["hard_failures"], K.summarise(r.rules_top_routing())["hard_failures"])
kd = r.eng.drc_klayout()
bb = r.eng.layout_bbox()
check("KLayout DRC clean", kd["count"] == 0, str(kd["count"]))
old = json.load(open(os.path.join(run, "run_record.json")))["signoff"]["size"]["area_um2"]
area = (bb[2] - bb[0]) * (bb[3] - bb[1])
print(f"area {area:.0f} um2 = {area / old * 100:.0f} % of the finished run ({old:.0f})")
r.eng.render_gds(os.path.join(out, "layout.png"), "all", maxpx=2000)
print(os.path.join(out, "layout.png"))
print(f"{len(fails)} failure(s)")
sys.exit(1 if fails else 0)
