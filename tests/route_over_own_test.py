"""What a wire may run over (2026-12-01), without a model: a matched component's own nets with equal cover, never a net of
another component; the class of a net; the automatic router on the same placement with the freedom on and off; the step that
routes long nets again.

  python tests/route_over_own_test.py
State: the signed-off layout of runs/comp_strongarm/20261130_194316 (a clocked comparator: every pair is matched)."""
import json, os, shutil, sys
os.environ["OLA_BALANCE"] = "1"
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
from ola import config as C, workflow as W, tools as TL, metrics as M, checks as K
from ola.engine import overlap

fails = []
def check(ok, what):
    print(("ok   " if ok else "FAIL ") + what)
    if not ok:
        fails.append(what)

base = os.path.join(C.ROOT, "runs/comp_strongarm/20261130_194316")
def load(tag):
    out = os.path.join(C.RUNS_DIR, "_scripted", f"route_over_own_test_{tag}")
    shutil.rmtree(out, ignore_errors=True)
    r = W.Run("comp_strongarm", run_dir=out, cfg={"routing_move_rounds": 1, "compaction_rounds": 0, "target_rounds": 0, "area_rounds": 0})
    r.resume_from_signoff(base)
    r.set_stage("routing")
    return r

r = load("a")
eng, tb = r.eng, r.tb
call = lambda name, **a: tb.call(TL.WORKER, name, a)
wire = lambda: round(sum(v["total_length_um"] for v in M.routing(eng)["nets"].values()), 1)

# ---------------------------------------------------------------- which nets belong to which component, classes, keep-outs
latch = next(c for c in eng.s["components"] if set(eng.s["components"][c]["devices"]) == {"XM3", "XM4"})
check({"XP", "XN"} <= eng.comp_nets(latch) and "CLK" not in eng.comp_nets(latch), "comp_nets: XP and XN belong to the latch pair, CLK does not")
check(eng.net_class("CLK") == "aggressor" and eng.net_class("XP") == "sensitive" and eng.net_class("VDD") is None, "net_class: clock, matched net, supply")
ko_all, ko_xp, ko_clk = eng.keepouts(), eng.keepouts(net="XP"), eng.keepouts(net="CLK")
lb = eng._ko[1][latch]
check(all(b in ko_all for b in lb) and not any(b in ko_xp for b in lb) and all(b in ko_clk for b in lb),
      "keepouts: the latch pair is open to its own net XP and closed to CLK")
C.ROUTE_OVER_OWN = False
check(len(eng.keepouts(net="XP")) == len(ko_all), "switch off: a net may cross no matched component at all")
C.ROUTE_OVER_OWN = True

# ---------------------------------------------------------------- RT-06: a foreign wire fails, an own wire needs equal cover
call("clear_routes", straps=True)
box = lb[0]
g = eng.placed(latch)
fx = sorted(f["x"] for f in g["fingers"] if not f.get("dummy"))
y0, y1 = box[1] + 0.3, box[3] - 0.3
m0 = M.routing(eng)
check(m0["metal_over_matched_area_um2"] == 0 and not m0["unequal_cover_of_matched_devices"], "no wire: nothing over matched devices")
keep = tb._routing_state()
eng.route("XP", "met3", [[fx[0], y0], [fx[0], y1]], 0.4, extend=False)
m1 = M.routing(eng)
check(m1["metal_over_matched_area_um2"] == 0 and m1["own_metal_over_matched_area_um2"] > 0 and len(m1["unequal_cover_of_matched_devices"]) == 1,
      f"one column of XP over one device of its own pair: own metal, unequal cover {m1['unequal_cover_of_matched_devices'][:1]}")
rt6 = next(x for x in K.routing(eng) if x["id"] == "RT-06")
check(rt6["status"] == "FAIL", "RT-06 fails on unequal cover")
dev0 = next(f["dev"] for f in g["fingers"] if not f.get("dummy") and abs(f["x"] - fx[0]) < 1e-6)
x_other = min((f["x"] for f in g["fingers"] if not f.get("dummy") and f["dev"] != dev0), key=lambda v: abs(v - fx[0]))
eng.route("XN", "met3", [[x_other, y0], [x_other, y1]], 0.4, extend=False)      # the same cover over the other device of the pair
m2 = M.routing(eng)
check(not m2["unequal_cover_of_matched_devices"] and m2["own_metal_over_matched_area_um2"] > m1["own_metal_over_matched_area_um2"],
      "a second column over the other device makes the cover equal")
check(next(x for x in K.routing(eng) if x["id"] == "RT-06")["status"] != "FAIL", "RT-06 passes with the pair of columns")
tb._put_routing_state(keep)
eng.route("CLK", "met3", [[fx[0], y0], [fx[0], y1]], 0.4, extend=False)
m3 = M.routing(eng)
check(m3["metal_over_matched_area_um2"] > 0 and next(x for x in K.routing(eng) if x["id"] == "RT-06")["status"] == "FAIL",
      "a column of CLK over the latch pair: metal of another net, RT-06 fails")
tb._put_routing_state(keep)
info = eng.route("CLK", "met3", [[fx[0], y0], [fx[0], y1]], 0.4, extend=False)
tb._crossing_notes("CLK", info)
check(any("does not belong" in w for w in info.get("warnings", [])), "the route tool says so at once")
tb._put_routing_state(keep)
info = eng.route("XP", "met3", [[fx[0], y0], [fx[0], y1]], 0.4, extend=False)
tb._crossing_notes("XP", info)
check(any("more than the other" in w for w in info.get("warnings", [])), "and when an own net covers the pair unequally")
tb._put_routing_state(keep)

# ---------------------------------------------------------------- the automatic router on the same placement, off and on
res = {}
for on in (False, True):
    C.ROUTE_OVER_OWN = on
    call("clear_routes", straps=True)
    a = call("auto_route")
    call("complete_routing")
    for x, y in r.design.matched_net_pairs():
        call("match_length", net_a=x, net_b=y)
    call("trim_wires")
    m = M.routing(eng)
    res[on] = {"wire": wire(), "open": m["open_nets"], "foreign": m["metal_over_matched_area_um2"], "own": m["own_metal_over_matched_area_um2"],
               "unequal": m["unequal_cover_of_matched_devices"], "drc": eng.drc_magic("all")["count"]}
    print("   ", "on " if on else "off", res[on])
C.ROUTE_OVER_OWN = True
check(not res[True]["open"] and res[True]["drc"] == 0, "new router: every net connected, DRC clean")
check(res[True]["foreign"] == 0 and not res[True]["unequal"], "new router: no metal of other nets over matched devices, own cover equal (RT-06 met)")
check(res[False]["foreign"] > 0 or res[False]["unequal"], "the router before it broke RT-06 on this placement (metal of other nets, or unequal cover)")
check(res[True]["wire"] < res[False]["wire"], f"new router: less wire on the same placement ({res[False]['wire']} -> {res[True]['wire']} um)")

# ---------------------------------------------------------------- long nets routed again: kept or put back, never left open
ln = tb.long_nets()
check(isinstance(ln, list) and all(x["length_um"] >= 1.3 * x["span_um"] for x in ln), f"long_nets: {[(x['net'], x['detour_ratio']) for x in ln]}")
w0 = wire()
m_before = M.routing(eng)
out = call("shorten_nets")
m = M.routing(eng)
check(not m["open_nets"] and eng.drc_magic("all")["count"] == 0, "shorten_nets leaves every net connected and DRC clean")
check(wire() <= w0 + 0.01 and all(x["length_um"][1] <= 0.9 * x["length_um"][0] for x in out["shortened"]),
      f"what it kept is a tenth shorter: {out['shortened']}; left: {[(x['net'], x['why'][:40]) for x in out['left_as_it_was']]}")
check(m["metal_over_matched_area_um2"] == 0 and not m["unequal_cover_of_matched_devices"], "RT-06 still met after it")
edge = lambda mm: {p["net"] for p in mm["pins"] if p["layer"] != "met2" and p["distance_to_edge_um"] <= 1.0}
check(edge(m_before) <= edge(m), f"no pin was taken away from the edge of the layout ({sorted(edge(m_before) - edge(m))})")
names = [t["function"]["name"] for t in TL.openai_tools(TL.WORKER, "routing")]
check("shorten_nets" in names and "pull_in_wires" in names, "the routing worker has shorten_nets")

# ---------------------------------------------------------------- the width of a net: kept by the engine's routers, changed by widen_net
net = next(n for n in ("OUTP", "CLK", "VDD") if len({w["route"] for w in eng.s["wires"] if w["net"] == n and w["kind"] == "wire"}) >= 1)
col = max((w for w in eng.s["wires"] if w["net"] == net and w["layer"] == "met3" and w["kind"] == "wire"), key=lambda w: w["rect"][3] - w["rect"][1])
check(eng.net_width(net) is None, f"{net}: no width remembered for a net routed with the defaults")
r0 = call("widen_net", net=net, width=0.7)
m = M.routing(eng)
check(not m["open_nets"] and eng.drc_magic("all")["count"] == 0, f"widen_net({net}, 0.7): still connected, DRC clean ({len(r0.get('widened', []))} route(s) widened, "
      f"{len(r0.get('kept_as_it_was', []))} kept)")
if r0.get("widened"):
    check(abs((eng.net_width(net) or 0) - 0.7) < 1e-6, "the new width is remembered in the layout state")
    wide = [w for w in eng.s["wires"] if w["net"] == net and w["kind"] == "wire" and w["layer"] in ("met3", "met4")]
    check(any(min(w["rect"][2] - w["rect"][0], w["rect"][3] - w["rect"][1]) > 0.69 for w in wide), "its wires are 0.7 um wide")
    check(r0["wire_R_ohm_est"][1] < r0["wire_R_ohm_est"][0], f"its wire resistance went down ({r0['wire_R_ohm_est']})")
    for rid in sorted({w["route"] for w in eng.s["wires"] if w["net"] == net and not w.get("strap")}):      # the engine routes it again
        try:
            eng.delete_route(rid)
        except Exception:
            pass
    tb._complete_tried = None
    call("complete_routing", net=net)
    again = [w for w in eng.s["wires"] if w["net"] == net and w["kind"] == "wire" and w["layer"] in ("met3", "met4")]
    check(eng.connectivity(net)["connected"] and again and all(min(w["rect"][2] - w["rect"][0], w["rect"][3] - w["rect"][1]) > 0.69 for w in again),
          "routed again by the engine: connected, and every new met3 / met4 wire has the remembered width")
    check(eng.drc_magic("all")["count"] == 0, "DRC clean with the wide wires of the path router")
bad = call("widen_net", net=net, width=5.0)
check(bad.get("ok") is False, "a width above 2 um is refused (that is strap_net)")
check("widen_net" in [t["function"]["name"] for t in TL.openai_tools(TL.WORKER, "routing")], "the routing worker has widen_net")

print(f"\n{len(fails)} failure(s)")
sys.exit(1 if fails else 0)
