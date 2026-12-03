#!/usr/bin/env python3
"""The skills layer without a model: shape options of passive components, a capacitor array with rows of unequal length
(drawn, DRC and LVS), the datapath order, the cost of each stage, and that every stage prompt carries its skills.

  python tests/skills_tools_test.py
"""
import json, os, shutil, sys
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from ola import config as C, design as D, state as S, engine as E, tools as TL, prompts as PR, refine as RF, scripted as SF

fails = []


def check(what, cond, info=""):
    print(("ok   " if cond else "FAIL ") + what, str(info)[:260], flush=True)
    if not cond:
        fails.append(what)


out = os.path.join(C.RUNS_DIR, "_scripted", "skills_test")
shutil.rmtree(out, ignore_errors=True)
# ---- prompts carry the skills
for st, word in (("floorplan", "shape_options"), ("placement", "common centroid"), ("routing", "match_length"), ("top_floorplan", "pack_blocks"),
                 ("top_routing", "match_length")):
    txt = PR.skills(st)
    check(f"{st}: skills are in the worker prompt", word.lower() in txt.lower() and "Skill:" in txt, f"{len(txt)} chars")
check("passive rule table is extracted", "capm.2a" in PR.skills("floorplan") and "rpm.1a" in PR.skills("floorplan"))

# ---- opamp_miller: an unmatched capacitor of 8 units and a resistor
d = D.Design("opamp_miller")
st = S.StateStore(d.name, os.path.join(out, "opamp"))
eng = E.Engine(d, st, os.path.join(out, "opamp", "work"))
tb = TL.Toolbox(d, st, eng, os.path.join(out, "opamp"))
tb.stage = "floorplan"
W = "worker"
r = tb.call(W, "create_component", {"name": "CC", "devices": ["XCC"]})
check("capacitor component", r.get("ok"), r.get("size_um"))
r = tb.call(W, "shape_options", {"component": "CC"})
opts = r.get("options", [])
check("shape_options lists several shapes", r.get("ok") and len(opts) >= 4 and not r["matched"], [(o["units_per_row"], o["size_um"]) for o in opts[:6]])
check("an uneven shape is offered (8 units in 3 rows)", any(o["outline"] != "rectangle" for o in opts), [o["apply"] for o in opts if o["outline"] != "rectangle"][:2])
r2 = tb.call(W, "shape_options", {"component": "CC", "target_w": 30, "target_h": 20})
check("a target sorts the shapes by fit", r2.get("ok") and r2["options"][0].get("misfit") is not None and
      r2["options"][0]["misfit"] <= r2["options"][-1]["misfit"], [(o["size_um"], o["misfit"]) for o in r2["options"][:3]])
r = tb.call(W, "make_array", {"component": "CC", "n_rows": 3, "uneven": True})
check("uneven array: 8 units as 3 + 3 + 2", r.get("ok") and [len(x) for x in st.s["components"]["CC"]["rows"]] == [3, 3, 2], r.get("size_um") or r.get("error"))
r = tb.call(W, "add_tap", {"component": "CC"})
tb.call(W, "set_box", {"component": "CC", "x": 0, "y": 0})
drc = eng.drc_magic("CC")
check("the L-shaped array is DRC clean", drc["count"] == 0, [(v["rule_id"], v["count"]) for v in drc["violations"][:4]])
rects = eng.outline_rects("CC")
bb = eng.placed("CC")["bbox"]
check("its real outline is smaller than its box", sum((x[2] - x[0]) * (x[3] - x[1]) for x in rects[:3]) < (bb[2] - bb[0]) * (bb[3] - bb[1]), len(rects))
r = tb.call(W, "create_component", {"name": "RZ", "devices": ["RZ"]})
r = tb.call(W, "shape_options", {"component": "RZ"})
check("resistor shapes", r.get("ok") and len(r["options"]) >= 1, [(o["units_per_row"], o["size_um"], o["dummy_units"]) for o in r.get("options", [])[:4]])

# ---- the whole design with the fixed policy, then the cost of each stage
shutil.rmtree(os.path.join(out, "full"), ignore_errors=True)
_, tb2 = SF.run("opamp_miller", os.path.join(out, "full"), verbose=False)
tb2.stage = "floorplan"
r = tb2.call(W, "flow_order", {})
check("flow_order", r.get("ok") and len(r["datapath_order"]) == len(tb2.s["components"]), r.get("datapath_order"))
r = tb2.call(W, "get_cost", {})
check("floorplan cost", r.get("ok") and r["cost"] is not None and "area_um2" in r["parts"], {k: r.get(k) for k in ("cost", "parts")})
check("floorplan losses are named", isinstance(r.get("largest_losses"), list), [l["what"][:70] for l in r.get("largest_losses", [])[:3]])
tb2.stage, tb2.current_component = "placement", next(iter(tb2.s["components"]))
r = tb2.call(W, "get_cost", {})
check("placement cost", r.get("ok") and "centroid_offset_um" in r["parts"], r.get("parts"))
tb2.stage, tb2.current_component = "routing", None
r = tb2.call(W, "get_cost", {})
check("routing cost", r.get("ok") and r["parts"].get("wire_um", 0) > 0, r.get("parts"))
check("routing losses are named", len(r.get("largest_losses", [])) >= 1, [l["what"][:70] for l in r.get("largest_losses", [])[:3]])

pairs = tb2.eng.extract(rc=False).get("matched_nets", [])
if pairs:
    a, b = pairs[0]["nets"]
    r = tb2.call(W, "match_capacitance", {"net_a": a, "net_b": b})
    after = (r.get("after") or r).get("diff_pct")
    check("match_capacitance does not make a matched pair worse", r.get("ok") and after is not None and after <= pairs[0]["diff_pct"] + 0.3,
          {k: r.get(k) for k in ("before", "after", "measured_fF_per_um", "already_matched", "error")})
    check("the layout is still DRC and LVS clean after it", tb2.eng.lvs().get("match") and tb2.eng.drc_magic("all")["count"] == 0)

# ---- a design whose capacitor is laid out uneven, end to end: LVS must still match
d3 = D.Design("opamp_miller")
_, tb3 = SF.run("opamp_miller", os.path.join(out, "uneven"), verbose=False, design=d3, uneven_caps=True)
eng3 = tb3.eng
lv, dr = eng3.lvs(), eng3.drc_magic("all")
rows = [[len(r) for r in c["rows"]] for c in tb3.s["components"].values() if d3.units[c["devices"][0]]["type"] == "cap"]
check("whole design with an uneven capacitor array: DRC and LVS clean", lv.get("match") and dr["count"] == 0 and any(len(set(r)) > 1 for r in rows),
      f"rows {rows}, DRC {dr['count']}, LVS {lv.get('result')}")
print(f"{len(fails)} failure(s)")
sys.exit(1 if fails else 0)
