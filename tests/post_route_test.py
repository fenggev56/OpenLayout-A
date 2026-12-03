#!/usr/bin/env python3
"""Post-route stage and the partition rule for dominant passive arrays, without a model.

  python tests/post_route_test.py [<finished pll run dir>]

1. Every PLL design has a testbench; the open-loop bench on the schematic gives the design's output frequency and divider ratio.
2. With a finished run: the extracted netlist under the same bench, the comparison, rules PS-01..03, the report table.
3. The default partition has no block dominated by one passive array (HA-07); taking the array out keeps the partition valid.
4. RT-18 (wire capacitance of switching nets) is measured on a block built by the scripted policy; the nets of a ring
   oscillator are found as feedback-loop nets and have the tighter limit.
5. The schematic the layout is compared with has drain / source areas. A capacitor dummy is a shorted capacitor: it is
   no load on the common net, the block is DRC- and LVS-clean with it, and the post-route stage lists no dummy that
   loads a net (PS-04).
"""
import json, os, shutil, sys
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from ola import pllsim as PS, hier as H, checks as K, design as D, scripted as SF, config as C

bad = 0


def ok(cond, what, info=""):
    global bad
    bad += 0 if cond else 1
    print(("ok  " if cond else "FAIL"), what, str(info)[:300], flush=True)


root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
out = os.path.join(root, "runs", "_scripted", "post_route_test")
shutil.rmtree(out, ignore_errors=True)
plls = sorted(d for d in os.listdir(C.DESIGNS_DIR) if d.startswith("pll_"))
for n in plls:
    tb = PS.testbench({"name": n})
    ok(tb is not None and tb["control"] and tb["out"]["pin"], f"{n} has a testbench", tb and {"control": [c["pin"] for c in tb["control"]], "out": tb["out"]})
ok(PS.available(), "ngspice and the SKY130 models are there", PS.NGSPICE)

name = "pll_schober2016"
tb = PS.testbench({"name": name})
sv = PS.schematic_view(name, os.path.join(out, "sim"))
fets = [l for l in open(sv) if "fet_01v8" in l]
ok(fets and all(" ad=" in l and " pd=" in l for l in fets), "the schematic view has drain / source areas on every transistor", len(fets))
r = PS.simulate({"name": name}, {"sch": sv}, os.path.join(out, "sim"))["sch"]
ok("error" not in r and r.get("f_out_Hz"), "schematic oscillates under the bench", {k: r.get(k) for k in ("f_out_Hz", "divide_ratio", "power_W", "runtime_s")})
ok(abs(r["f_out_Hz"] / tb["out"]["f_Hz"] - 1) < 0.03, "its frequency at the lock voltage is within 3 % of the design frequency", round(r["f_out_Hz"] / 1e6, 1))
ok(abs(r.get("divide_ratio", 0) - tb["div"]["N"]) < 0.05, "the divider output is the output divided by N", r.get("divide_ratio"))
ok(r.get("kvco_VC_Hz_per_V", 0) > 0, "the tuning slope is measured", r.get("kvco_VC_Hz_per_V"))

if len(sys.argv) > 1:
    run = os.path.abspath(sys.argv[1])
    rec = json.load(open(os.path.join(run, "run_record.json")))
    nm = rec["design"]
    d = D.Design(nm, os.path.join(run, "top_design.json"))
    sim = PS.post_route(nm, os.path.join(run, "signoff", "extracted_pex.spice"), os.path.join(out, "post"), D=d,
                        sch=r if nm == name else None)
    v = sim["views"]
    ok("error" not in v["pex"] and v["pex"].get("f_out_Hz"), "the extracted layout oscillates under the same bench", round(v["pex"]["f_out_Hz"] / 1e6, 1))
    ok(v["pex"]["f_out_Hz"] < v["sch"]["f_out_Hz"], "wire capacitance makes it slower than the schematic", sim["compare"]["pex"]["change_pct"].get("f_out_Hz"))
    rules = PS.rules(sim)
    ok({x["id"] for x in rules} >= {"PS-01", "PS-03"}, "rules PS-01 and PS-03 are measured", [(x["id"], x["status"]) for x in rules])
    ok(sim["most_wire_capacitance_fF"] and all(b["net"] in d.nets for b in sim["most_wire_capacitance_fF"]), "the nets with most wire capacitance are named",
       [(b["net"], b["C_fF"]) for b in sim["most_wire_capacitance_fF"][:4]])
    t = PS.table(sim)
    ok(any("f_out_Hz" in l for l in t), "the report table has the output frequency", [l for l in t if "f_out_Hz" in l])
    bd = sim.get("breakdown") or {}
    ok(bd.get("f_out_Hz", {}).get("devices_only") and bd["f_out_Hz"]["devices_only"] >= v["pex"]["f_out_Hz"],
       "breakdown: without wire capacitance the extracted devices are at least as fast as the full layout", bd.get("change_pct_vs_schematic"))
    ok("PS-04" in {x["id"] for x in rules}, "PS-04 (dummies that load a net) is judged", [(x["id"], x["status"], x["measured"].get("count")) for x in rules if x["id"] == "PS-04"])
    ok(any("Where the change" in l for l in t), "the report says where the change comes from", [l[:160] for l in t if "Where the change" in l])
    q = PS.post_route(nm, os.path.join(run, "signoff", "extracted_pex.spice"), os.path.join(out, "quick"), D=d, sch=v["sch"], quick=True)
    ok(abs(q["views"]["pex"]["f_out_Hz"] / v["pex"]["f_out_Hz"] - 1) < 0.02, "the short run (lock point only) gives the same frequency",
       [round(q["views"]["pex"]["f_out_Hz"] / 1e6, 1), q["seconds"]])
    ok(not [x for x in PS.rules(q) if x["id"] == "PS-02"], "the short run does not judge the divider")

for n in plls:
    top, hier = H.load(n)
    part = H.default_partition(hier)
    dom = {b["name"]: H.dominant_passive(top["devices"], b["devices"] + [x for r_ in b["roots"] for x in H._all_devices(H._find(hier["tree"], r_.split(".")))])
           for b in part}
    ok(not H.check_partition(hier, top["devices"], part) and not any(dom.values()), f"{n}: default partition valid, no block dominated by one passive array",
       [b["name"] for b in part if b["devices"]])
top, hier = H.load(name)
whole = {"name": "LF", "roots": ["LF"], "devices": [], "tag": "F6"}
ds = H._all_devices(H._find(hier["tree"], ["LF"]))
big = H.dominant_passive(top["devices"], ds)
ok(big == "XLF_CZ", "the 9-unit capacitor dominates the loop filter", big)
two = H.take_out(hier, whole, [big])
ok([b["devices"] for b in two] == [["XLF_CZ"], ["XLF_CL", "XLF_RZ"]], "taking it out leaves the small capacitor and the resistor together", [(b["name"], b["devices"]) for b in two])

specs = H.make_blocks(top, hier, H.default_partition(hier), os.path.join(out, "blocks"))
k = next(k for k, sp in specs.items() if sp["n_devices"] >= 10 and sp["n_devices"] <= 20)
summ, t_ = SF.run(specs[k]["design_name"], os.path.join(out, "blk", k), verbose=False, design=D.Design(specs[k]["design_name"], specs[k]["design"]))
ex = t_.eng.extract(rc=False)
res, tot = K.wire_load(t_.eng, ex)
ok(res["id"] == "RT-18" and tot > 0 and res["measured"]["largest"], f"RT-18 on block {k}: wire against device capacitance of the switching nets",
   {"status": res["status"], "total_fF": tot, "largest": res["measured"]["largest"][:2]})
ok(any(x["id"] == "RT-18" for x in t_.rule_results("routing")), "RT-18 is part of the routing rule check")

# 5. the oscillator block: loop nets, and capacitor dummies that are no load
kv = next((k for k, sp in specs.items() if "VCO" in k.upper()), None)
if kv:
    dv = D.Design(specs[kv]["design_name"], specs[kv]["design"])
    lp = K.loop_nets(dv)
    ok({"A0", "B0", "VCO_A1", "VCO_B2"} <= lp and "VC" not in lp and "VDD" not in lp, "the ring nodes are found as feedback-loop nets", sorted(lp)[:8])
    from ola import engine as E, state as S
    caps = [u for u, x in dv.devices.items() if x["type"] == "cap"]
    pair = [u for u in caps if dv.devices[u]["TOP"] == dv.devices[caps[0]]["TOP"]][:2]
    com = dv.devices[pair[0]]["TOP"]
    res_ = {}
    for tag, rows in (("with_dummies", [["DUM"] + pair + ["DUM"]]), ("without", [pair])):
        st = S.StateStore(dv.name, os.path.join(out, "capdummy", tag))
        st.s["components"] = {"CAPS": {"devices": pair, "rows": rows, "rings": [{"type": "p", "net": "VSS"}], "box": {"x": 0, "y": 0, "w": 1, "h": 1},
                                       "fixed": True, "orient": "R0", "offset": None}}
        eng = E.Engine(dv, st, os.path.join(out, "capdummy", tag, "work"))
        w_, h_ = eng.size("CAPS")
        st.s["components"]["CAPS"]["box"].update(w=w_, h=h_)
        g = eng.gen("CAPS")
        W_, top_, files = eng.extract_run(pex=True)
        cl = [l.split()[1:3] for l in open(files["pex"]) if "cap_mim" in l]
        res_[tag] = {"drc": [eng.drc_magic()["count"], eng.drc_klayout()["count"]], "dummies": [x["nets"] for x in g["dummies"]], "caps": cl,
                     "C": E.net_caps(files["pex"])[0].get(com, 0.0)}
    a_, b_ = res_["with_dummies"], res_["without"]
    ok(a_["drc"] == [0, 0], "a capacitor row with dummies is DRC-clean (Magic, KLayout)", a_["drc"])
    ok(len(a_["dummies"]) == 2 and all(n == [com, com] for n in a_["dummies"]), "each dummy has both plates on the common net", a_["dummies"])
    ok(sum(1 for c_ in a_["caps"] if c_[0] == c_[1]) == 2 and not [c_ for c_ in a_["caps"] if c_[0] != c_[1] and "VSS" in c_],
       "extraction: the dummies are shorted capacitors, none from the common net to ground", a_["caps"])
    ok(a_["C"] - b_["C"] < 3.0, "two dummies add less than 3 fF of wire capacitance to the common net (a live dummy was a full unit each)",
       [round(a_["C"], 2), round(b_["C"], 2)])
    # a made-up extracted netlist: the schematic's devices plus three dummies, one of them live
    fake = os.path.join(out, "fake_extracted.spice")
    sch_lines = [l for l in open(os.path.join(C.DESIGNS_DIR, name, "schematic.spice")) if l.startswith("X")]
    open(fake, "w").write("".join(sch_lines) + "XD1 VCO_A1 VSS sky130_fd_pr__cap_mim_m3_1 l=1.42 w=1.42\n"
                          "XD2 VCO_A1 VCO_A1 sky130_fd_pr__cap_mim_m3_1 l=1.42 w=1.42\nXD3 VCO_A1 VSS VSS VSS sky130_fd_pr__nfet_01v8 w=1 l=0.15\n")
    add = PS.added_devices(os.path.join(C.DESIGNS_DIR, name, "schematic.spice"), fake, {"VSS", "VDD", "VC", "0"})
    ok(len(add) == 3 and [x["loads"] for x in add] == [["VCO_A1"], [], []],
       "added_devices: a dummy capacitor to ground is a load, a shorted one and an off transistor are not", [(x["line"][:30], x["loads"]) for x in add])
print(f"{bad} failure(s)")
sys.exit(1 if bad else 0)
