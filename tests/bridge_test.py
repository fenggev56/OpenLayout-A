"""Side-by-side components: a column in the right channel must reach the left component by a met4 jumper."""
import json, os, shutil, sys
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from ola import design as D, state as S, engine as E, tools as TL
# the run folder must be absolute (the engine and KLayout are started in other folders); default: runs/_scripted/bridge_test
rd = os.path.abspath(sys.argv[1] if len(sys.argv) > 1 else os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "runs", "_scripted", "bridge_test"))
shutil.rmtree(rd, ignore_errors=True); os.makedirs(rd)
d = D.Design("dp_n_abba"); st = S.StateStore(d.name, rd); st.s["gen"] = 4      # this script places columns by hand on the rows of generation 4
eng_dummy = None; eng = E.Engine(d, st, rd + "/work"); tb = TL.Toolbox(d, st, eng, rd)
tb.stage = "floorplan"
def c(t, **a):
    r = tb.call("worker", t, a)
    assert r["ok"], (t, a, r)
    return r
for n, devs, pat in (("DP", ["XM1", "XM2"], "common_centroid"), ("TAIL", ["XMT", "XMB"], "center_ref")):
    c("create_component", name=n, devices=devs); c("make_array", component=n, pattern=pat, n_rows=1, dummies=True); c("add_tap", component=n)
r = c("arrange", rows=[["DP", "TAIL"]], gap=0.3)
print("arrange", r["layout"], r["rules"]["hard_failures"])
tb.stage = "routing"
state = c("get_layout_state")
print("gaps", state["routing"]["gaps_between_components"])
xr, top = state["layout_bbox_um"][2], state["layout_bbox_um"][3]
rank = {"differential_pair": 0, "bias": 1, "signal": 2, "clock": 2, "supply": 3}
for i, net in enumerate(sorted(d.nets, key=lambda n: rank[d.net_type(n)])):
    info = c("get_net_info", net=net)
    ys = [t["y"] for t in info["terminals"]]
    x = round(xr + 0.6 + 0.9 * i, 3)
    r = tb.call("worker", "route", {"net": net, "layer": "met3", "path": [[x, min(ys)], [x, top if info["is_pin"] else max(ys)]]})
    if not r["ok"]:                                   # refused (would connect to nothing): use the left channel instead
        print(net, "REFUSED on the right:", r["error"][:160])
        x = round(-0.6 - 0.9 * i, 3)
        r = c("route", net=net, layer="met3", path=[[x, min(ys)], [x, top if info["is_pin"] else max(ys)]])
    print(net, "connected", r["status"]["connected"], "bridged", [b["terminal"] for b in r.get("bridged_terminals", [])], "blocked", r.get("blocked"))
    if info["is_pin"]:
        c("add_pin", net=net, layer="met3", x=x, y=top - 0.1)
drc = c("run_drc", scope="all", tool="both")
print("DRC", drc["magic"]["count"], drc["klayout"]["count"], json.dumps(drc["magic"]["violations"])[:600], json.dumps(drc["klayout"]["violations"])[:600])
print("LVS", c("run_lvs")["result"])
rt = c("check_rules", stage="routing")
print(rt["summary"])
tb.stage = "verification"; print(c("render", scope="all")["image"])
