#!/usr/bin/env python3
"""What the pin-column rule costs or saves on one block of a hierarchical run, without a model.

  source env.sh; OLA_SHORT_PINS=1|0 $OLA_PY scripts/block_pin_columns_check.py <run> <block> [--state <layout state>] --tag <name> [--no-sim]

The block's placement is kept; its wires are removed and drawn again by auto_route in the order the nets were first routed
(then complete_routing for what stayed open). Reported: DRC, LVS, pin access (RT-17), wire length and extracted wire
capacitance per pin net and per loop net, and the block's result in the module bench (the block extracted alone inside the
schematic of the whole design, debug.measure_block). Output: results/debug/adc_redo_cmp/<tag>.json and the state <tag>_state.json."""
import argparse, copy, json, os, shutil, sys
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from ola import config as C, design as D, state as S, engine as E, tools as TL, debug as DBG, checks as K

ap = argparse.ArgumentParser()
ap.add_argument("run"); ap.add_argument("block"); ap.add_argument("--state"); ap.add_argument("--tag", required=True)
ap.add_argument("--no-sim", action="store_true"); ap.add_argument("--keep-wires", action="store_true", help="measure the layout as it is")
ap.add_argument("--finish", action="store_true", help="then the engine's sign-off steps for matched pairs: mirror re-route, equalise, offset trim against the block's own bench")
a = ap.parse_args()
run = os.path.abspath(a.run)
out = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "results", "debug", "adc_redo_cmp")
os.makedirs(out, exist_ok=True)
specs = json.load(open(os.path.join(run, "blocks.json")))
sp = specs[a.block]
top = json.load(open(os.path.join(run, "run_record.json")))["design"]
old = json.load(open(a.state or os.path.join(run, "blocks", a.block, "layout_state.json")))
d = D.Design(sp["design_name"], sp["design"])
wd = os.path.join(C.RUNS_DIR, "_scripted", "pin_columns_" + a.tag)
shutil.rmtree(wd, ignore_errors=True)
st = S.StateStore(d.name, wd)
st.s = copy.deepcopy(old)
length = lambda s, n: round(sum(max(w["rect"][2] - w["rect"][0], w["rect"][3] - w["rect"][1]) for w in s["wires"] if w["net"] == n), 1)
order = list(dict.fromkeys(w["net"] for w in old["wires"]))
eng = E.Engine(d, st, os.path.join(wd, "work"))
tb = TL.Toolbox(d, st, eng, wd)
tb.stage = "routing"
rec = {"run": os.path.relpath(run, os.path.dirname(C.RUNS_DIR)), "block": a.block, "short_pins_switch": C.SHORT_PINS, "kept_wires": a.keep_wires}
if not a.keep_wires:
    st.s["wires"], st.s["vias"], st.s["pins"] = [], [], []
    for k in ("strap_n", "strap_nb", "pin_tracks"):
        st.s.pop(k, None)
    r = tb.call("worker", "auto_route", {"nets": order})
    if r.get("still_open_nets") or r.get("failed"):
        tb.call("worker", "auto_route", {})
    rec["auto_route"] = {"failed": r.get("failed"), "short_pin_columns": [q["net"] for q in r.get("routed", []) if q.get("short_pin_column")]}
    g = tb.routing_gaps()
    if g["open"] or g["unlabelled"] or g["short_columns"]:
        c = tb.complete_routing()
        rec["complete_routing"] = {k: c.get(k) for k in ("closed", "failed", "still_open", "pin_columns") if c.get(k)}
    tb.call("worker", "trim_wires", {})
if a.finish:
    import time
    C.BALANCE = True
    tb.stage = "verification"
    t0 = time.time()
    fin = {"own_bench": tb.own_bench() is not None}
    b0 = tb.bench_now()
    fin["before"] = b0
    asym = tb.pair_asymmetry()
    fin["halves_differ_fF_before"] = asym and {"worst": asym["worst_fF"], "largest": asym["rows"][:6]}
    mr = tb.auto_mirror_routes()
    fin["mirror_routes"] = mr and {k: mr.get(k) for k in ("before_fF", "after_fF", "kept", "steps")}
    if mr and mr.get("kept"):
        tb.call("worker", "trim_wires", {})
    fin["equalise"] = tb.auto_equalise()
    fin["null_offset"] = tb.auto_null_offset()
    g = tb.routing_gaps()
    if g["open"] or g["unlabelled"] or g["short_columns"]:
        c = tb.complete_routing()
        fin["complete_routing_after"] = {k: c.get(k) for k in ("closed", "failed", "still_open", "pin_columns") if c.get(k)}
    fin["after"] = tb.bench_now()
    a2 = tb.pair_asymmetry()
    fin["halves_differ_fF_after"] = a2 and {"worst": a2["worst_fF"], "largest": a2["rows"][:6]}
    fin["seconds"] = round(time.time() - t0)
    rec["finish"] = fin
con = eng.connectivity()
acc = eng.pin_access()
bb = eng.comp_bbox()
rec.update(open_nets=sorted(n for n, v in con.items() if not v["connected"]), drc_magic=eng.drc_magic("all")["count"], lvs=eng.lvs().get("result"),
           block_height_um=round(bb[3] - bb[1], 2),
           pins={n: (v and {"column_um": round(v["y1"] - v["y0"], 2), "full": bool(v["reaches_bottom"] and v["reaches_top"]), "short_allowed": v["short_allowed"],
                            "escape_up": v["escape_up"], "escape_down": v["escape_down"], "ok": v["ok"]}) for n, v in acc.items()},
           RT17=next((r_["status"] for r_ in K.routing(eng) if r_["id"] == "RT-17"), None) if hasattr(K, "routing") else None)
ex = eng.extract(rc=False)
loops = sorted(K.all_loop_nets(d))
rec["wire"] = {n: {"um": length(st.s, n), "C_fF": ex["net_C_fF"].get(n), "before_um": length(old, n)} for n in sorted(set(d.pins) | set(loops)) if d.net_type(n) != "supply"}
rec["wire_um_total"] = [round(sum(max(w["rect"][2] - w["rect"][0], w["rect"][3] - w["rect"][1]) for w in s_["wires"]), 1) for s_ in (old, st.s)]
json.dump(st.s, open(os.path.join(out, a.tag + "_state.json"), "w"))
if not a.no_sim and not rec["open_nets"] and str(rec["lvs"]).startswith("Circuits match"):
    m = DBG.measure_block(top, sp, d, copy.deepcopy(st.s), os.path.join(wd, "measure"), run)
    ms = m.get("module_sim") or {}
    rec["module_sim"] = {k: ms.get(k) for k in ms if k not in ("views",)}
    rec["gap"] = DBG.gap(m)
json.dump(rec, open(os.path.join(out, a.tag + ".json"), "w"), indent=1, default=str)
print(a.tag, "| open", rec["open_nets"], "| DRC", rec["drc_magic"], "| LVS", rec["lvs"], "| pins not ok", [n for n, v in rec["pins"].items() if not v or not v["ok"]],
      "| short", [n for n, v in rec["pins"].items() if v and not v["full"]], "| gap", rec.get("gap"))
for n, v in rec["wire"].items():
    print("   ", n, v)
