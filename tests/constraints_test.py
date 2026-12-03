#!/usr/bin/env python3
"""Constraints from outside and model-written labels, without a model.

  python tests/constraints_test.py

1. A constraint file (matching group, net class, matched nets, descriptions) changes the design the flow works on: the group is a
   matching group, the nets carry their class, the texts are part of the requirement; unknown names are reported.
2. The existing rules then enforce it: two devices an outside label declares matched, put into two components, fail FP-02.
3. In a hierarchical design the labels of a cell reach every instance of it and the blocks cut from the design.
4. The labelling model's answer is parsed and scored against the designer's labels; a broken answer is not valid.
"""
import json, os, shutil, sys, tempfile
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from ola import config as C, constraints as CN, design as D, engine as E, tools as TL, hier as H, labeler as LB
from ola.state import StateStore
from ola.runlog import RunLog

bad = 0


def ok(cond, what, info=""):
    global bad
    bad += 0 if cond else 1
    print(("ok  " if cond else "FAIL"), what, str(info)[:240], flush=True)


tmp = tempfile.mkdtemp(dir=C.RUNS_DIR)
os.environ["OLA_CONSTRAINTS"] = tmp
a = b = None
for name in sorted(x for x in os.listdir(C.DESIGNS_DIR) if os.path.exists(os.path.join(C.DESIGNS_DIR, x, "design.json")) and not x.startswith(("pll_", "_"))):
    d0 = json.load(open(os.path.join(C.DESIGNS_DIR, name, "design.json")))
    taken = {x for m in d0["notes"]["matching"] for x in m["devices"]}
    fets = [(n, v) for n, v in d0["devices"].items() if v["type"] in ("nfet", "pfet") and n not in taken and v.get("m", 1) == 1]
    a, b = next(((x, y) for x, vx in fets for y, vy in fets if x < y and (vx["type"], vx["w"], vx["l"], vx.get("B")) == (vy["type"], vy["w"], vy["l"], vy.get("B"))), (None, None))
    if a and any(r.get("type") == "signal" and not r.get("sensitive") for r in d0["nets"].values()):
        break
net = next(n for n, r in d0["nets"].items() if r.get("type") == "signal" and not r.get("sensitive"))
cons = {"design": name, "source": "test engineer", "description": "keep the input stage symmetric",
        "cells": {"top": {"description": "five-transistor OTA", "groups": [{"tag": "T1", "kind": "matched_pair", "devices": [a, b, "NOPE"], "matching": "interdigitated", "dummies": "both ends",
                                                                             "protection": "own guard ring", "description": "declared matched from outside"}],
                          "nets": [{"net": net, "class": "sensitive", "rule": "shield it"}, {"net": "NO_NET", "class": "clock"}]}}}
if a is None:
    print("no free pair of equal devices in", name, "- part 1 and 2 skipped")
else:
    json.dump(cons, open(os.path.join(tmp, name + ".json"), "w"))
    d = D.Design(name)
    rep = d.d["constraints"]
    ok(rep["groups"] == 1 and any(set(m["devices"]) == {a, b} and m["source"] == "external constraints" for m in d.notes["matching"]), "the outside group is a matching group", rep)
    ok(d.d["nets"][net]["sensitive"] and "shield it" in d.d["nets"][net].get("designer_rule", ""), "the net carries its class and rule", net)
    ok(any("NOPE" in x for x in rep["unknown_devices"]) and any("NO_NET" in x for x in rep["unknown_nets"]), "unknown device and net names are reported", [rep["unknown_devices"], rep["unknown_nets"]])
    req = d.d["requirement"]["text"] if isinstance(d.d["requirement"], dict) else d.d["requirement"]
    ok("Constraints given from outside (test engineer)" in req and "declared matched from outside" in req, "the texts are part of the requirement the agents read")
    wd = os.path.join(tmp, "run")
    st = StateStore(name, wd)
    tb = TL.Toolbox(d, st, E.Engine(d, st, os.path.join(wd, "work")), wd, RunLog(wd))
    tb.stage = "floorplan"
    tb.call("worker", "create_component", {"name": "CA", "devices": [a]})
    tb.call("worker", "create_component", {"name": "CB", "devices": [b]})
    r = {x["id"]: x for x in tb.call("worker", "check_rules", {"stage": "floorplan"})["results"]}
    ok(r["FP-02"]["status"] == "FAIL", "rule FP-02 fails when the outside-matched devices are split over two components", r["FP-02"]["measured"])
    fp17 = lambda: next(x for x in tb.call("worker", "check_rules", {"stage": "floorplan"})["results"] if x["id"] == "FP-17")
    probs = lambda: [q[:60] for m in fp17()["measured"]["not_followed"] for q in m["problems"]]
    ok(r["FP-17"]["status"] == "FAIL" and any("ONE component" in q for q in probs()), "FP-17: a labelled group split over two components is not followed", probs())
    tb.call("worker", "delete_component", {"name": "CA"})
    tb.call("worker", "delete_component", {"name": "CB"})
    tb.call("worker", "create_component", {"name": "PAIR", "devices": [a, b]})
    tb.call("worker", "make_array", {"component": "PAIR", "pattern": "interdigitated", "dummies": False})
    ok(len(probs()) == 2, "FP-17: in one component, the dummies and the guard ring the label asks for are still missing", probs())
    tb.call("worker", "make_array", {"component": "PAIR", "pattern": "interdigitated", "dummies": True})
    ok(len(probs()) == 1 and "guard ring" in probs()[0], "FP-17: with dummies at both ends only the guard ring is missing", probs())
    tb.call("worker", "add_tap", {"component": "PAIR"})
    ok(fp17()["status"] == "PASS", "FP-17 passes when the group is one component with dummies and a ring", st.s["components"]["PAIR"]["rows"])
# 2b. pattern, single devices, mixed N / P groups and shielding: the check itself, on small made-up layouts
from ola import checks as K


class FakeD:
    def __init__(self, groups):
        self.notes = {"outside_groups": groups}
        self.devices = {n: {"type": t, "G": g, "D": "x", "S": "y"} for n, t, g in (("A", "nfet", "in"), ("B", "nfet", "in"), ("P", "pfet", "in"), ("Q", "nfet", "CK"), ("S", "nfet", "q"))}
        self.units = self.devices
        self.nets = {"in": {}, "CK": {}, "x": {}, "y": {}, "q": {}}

    def net_type(self, n):
        return "clock" if n == "CK" else "signal"


class FakeE:
    def __init__(self, groups, comps):
        self.design, self.s = FakeD(groups), {"components": comps}


G = lambda **k: {"tag": "T", "kind": "k", "devices": ["A", "B"], "match": True, "dummies": False, "ring": False, "pattern": None, "shield": False, "text": "", **k}
C1 = lambda rows, **k: {"devices": sorted({t for r in rows for t in r if t != "DUM"}), "rows": rows, "rings": [], "box": None, **k}
chk = lambda g, comps: [q for m in K.outside_labels(FakeE([g], comps))["not_followed"] for q in m["problems"]]
ok(chk(G(pattern="common_centroid"), {"M": C1([["A", "B", "B", "A"]])}) == [] and "common centroid" in chk(G(pattern="common_centroid"), {"M": C1([["A", "A", "B", "B"]])})[0],
   "pattern: ABBA is a common centroid, AABB is not", chk(G(pattern="common_centroid"), {"M": C1([["A", "A", "B", "B"]])}))
ok(chk(G(pattern="interdigitated"), {"M": C1([["A", "B", "A", "B"]])}) == [] and "interdigitated" in chk(G(pattern="interdigitated"), {"M": C1([["A", "A", "B", "B"]])})[0],
   "pattern: ABAB is interdigitated, AABB is not")
one = G(devices=["S"], match=False, dummies=True, ring=True)
ok(len(chk(one, {"M": C1([["S"]])})) == 2 and chk(one, {"M": C1([["DUM", "S", "DUM"]], rings=[{"type": "p"}])}) == [],
   "a single labelled device: its dummies and its ring are checked", chk(one, {"M": C1([["S"]])}))
mix = G(devices=["A", "P"], match=False, ring=True)
ok(len(chk(mix, {"N": C1([["A"]]), "PP": C1([["P"]], rings=[{"type": "n"}])})) == 1 and chk(mix, {"N": C1([["A"]], rings=[{"type": "p"}]), "PP": C1([["P"]], rings=[{"type": "n"}])}) == [],
   "a group of N and P devices: each of its components needs the ring, and the two types may be two components")
class CapD(FakeD):
    def __init__(self, groups):
        super().__init__(groups)
        self.devices = {"C1": {"type": "cap"}, "C2": {"type": "cap"}, "C3": {"type": "cap"}}
        self.units = {"C1": {"type": "cap", "top": "n1", "size": [1, 1]}, "C2": {"type": "cap", "top": "n1", "size": [1, 1]}, "C3": {"type": "cap", "top": "n2", "size": [1, 1]}}
e_ = FakeE([G(devices=["C1", "C2", "C3"])], {"K1": C1([["C1", "C2"]]), "K2": C1([["C3"]])})
e_.design = CapD(e_.design.notes["outside_groups"])
ok(K.outside_labels(e_)["not_followed"] == [], "capacitors on different top-plate nets cannot be one component: a label over both is followed by one component per net")
sh = G(devices=["S"], match=False, shield=True)
near = {"M": C1([["S"]], rings=[{"type": "p"}], box={"x": 0, "y": 0, "w": 2, "h": 2}), "CLK": C1([["Q"]], box={"x": 2.5, "y": 0, "w": 2, "h": 2})}
far = {"M": near["M"], "CLK": C1([["Q"]], box={"x": 6, "y": 0, "w": 2, "h": 2})}
ok("shielding" in chk(sh, near)[0] and chk(sh, far) == [], "shielding: a clocked component closer than 2 um is reported, further away it is not", chk(sh, near))
# 3. hierarchical design
pll = "pll_shi2007"
json.dump({"design": pll, "source": "test", "cells": {"ota_p": {"groups": [{"tag": "T2", "kind": "matched_pair", "devices": ["MT", "M1"], "match": False, "routing": "keep MT close"}],
                                                               "nets": [{"net": "INP", "class": "sensitive", "matched_with": "INN", "rule": "pair"}]}}}, open(os.path.join(tmp, pll + ".json"), "w"))
topd, hier = H.load(pll)
rep = topd["constraints"]
ok(rep["net_pairs"] >= 2 and not rep["unknown_nets"], "a cell's net pair reaches every instance of the cell (local names mapped through the ports)", [rep, topd["notes"]["matched_net_pairs"][-2:]])
req = topd["requirement"]["text"] if isinstance(topd["requirement"], dict) else topd["requirement"]
ok("keep MT close" in req, "the cell's texts are in the requirement of the whole design")
# 3b. a labelled netlist as the input: labels in comment lines
sp = os.path.join(tmp, "labelled.spice")
open(sp, "w").write("""* my labels
.subckt ota_p VDD VSS INP INN OUT VB
* The input pair sets the offset of the charge pump.
* [DP1 DIFF PAIR] M1 M2
*    MATCHING: common centroid ABBA
*    DUMMIES: one finger at both ends
*    PROTECTION: own n-well, guard ring
*    NOTE: offset is a current error
* [CM1 CURRENT MIRROR] M3, M4
*    DUMMIES: none
* [GUARD RING] around M1 M2: own n-well tied to NT. keeps the tail quiet
* [NET INP] sensitive, matched with INN: shielded
XM1 ND INP NT NT sky130_fd_pr__pfet_01v8_lvt w=2 l=1
.ends
""")
cn = CN.from_netlist(sp)["cells"]["ota_p"]
g1 = cn["groups"][0]
ok([g["kind"] for g in cn["groups"]] == ["diff_pair", "current_mirror"] and g1["devices"] == ["M1", "M2"] and "ABBA" in g1["matching"] and "offset" in g1["description"],
   "a labelled netlist is read: groups with kind, devices, matching and note", g1)
ok(CN.wants(g1["dummies"]) and CN.wants(g1["protection"], ("ring", "well")) and not CN.wants(cn["groups"][1]["dummies"]), "its DUMMIES / PROTECTION lines say what is asked for (and 'none' asks for nothing)")
ok(cn["nets"][0] == {"net": "INP", "class": "sensitive", "matched_with": "INN", "rule": "shielded"} and cn["guard_rings"][0]["around"] == ["M1", "M2"] and "offset of the charge pump" in cn["description"],
   "nets, guard rings and plain sentences are read too", cn["nets"][0])
big = os.path.join(C.ROOT, "results", "layout_guide", pll + "_annotated.spice")
if os.path.exists(big):
    shutil.copy(big, os.path.join(tmp, pll + ".spice"))
    os.remove(os.path.join(tmp, pll + ".json"))
    t2, _ = H.load(pll)
    rp = t2["constraints"]
    ok(rp["groups"] > 20 and rp["net_pairs"] >= 0 and "labelled netlist" in rp["source"], "the labelled netlist written by scripts/layout_guide.py is accepted as the constraints of the design",
       {k: (v if not isinstance(v, list) else len(v)) for k, v in rp.items()})
# 4. the labelling model's answer
hj = json.load(open(os.path.join(C.DESIGNS_DIR, pll, "hier.json")))
ans = 'Here it is:\n{"description": "OTA", "groups": [{"tag": "DP1", "kind": "diff_pair", "devices": ["M1", "M2"], "match": true, "matching": "ABBA"}, {"tag": "CM", "kind": "current_mirror", "devices": ["M3", "M4"]}, ' \
      '{"tag": "T", "kind": "current_source", "devices": ["MT"]}], "nets": [{"net": "INP", "class": "sensitive", "matched_with": "INN"}, {"net": "INN", "class": "sensitive"}]}'
lab = LB.parse(ans)
sc = LB.score(lab, LB.reference(hj, "ota_p"), hj["cells"]["ota_p"])
ok(lab and sc["valid"] and sc["grouping"] == 1.0 and sc["kind"] == 1.0 and sc["devices_labelled"] == 1.0, "a correct answer is parsed and scores 1.0 on grouping and kind", sc)
ok(LB.parse("no json here") is None and LB.score(None, None, hj["cells"]["ota_p"]) == {"valid": False}, "a broken answer is not valid")
ok("M1: pfet_01v8_lvt" in LB.cell_text(pll, hj, "ota_p") and "DP1" not in LB.cell_text(pll, hj, "ota_p") and "Offset" not in LB.cell_text(pll, hj, "ota_p"),
   "the model is shown the netlist of the cell, not the designer's labels")
# 5. the reviewer's programmatic check: the placement scorer on a routed layout, with this design's own matched groups
from ola import scripted as SF, layout_eval as LEV
os.environ.pop("OLA_CONSTRAINTS", None)
if LEV.available():
    summ, tbx = SF.run("cm_n_1to1", os.path.join(tmp, "score_run"), verbose=False)
    tbx.stage = "verification"
    sc = tbx.call("reviewer", "score_layout", {})
    ok(not sc.get("error") and isinstance((sc.get("groups") or {}).get("Matching"), (int, float)) and sc["matching"]["matched_groups"] >= 1 and sc["protection"].get("score") is not None,
       "score_layout: the reviewer gets matching and protection scores of the routed layout", {"groups": sc.get("groups"), "error": str(sc.get("error"))[:200]})
    ok(json.load(open(os.path.join(tmp, "score_run", "score", f"v{tbx.store.version}", "spec.json")))["_source"].startswith("labels of this design"),
       "the scorer was given a spec made from this design's own labels")
    w = tbx.call("worker", "score_layout", {})
    ok(isinstance(w, dict) and w.get("error"), "score_layout is a reviewer tool: the worker cannot call it", str(w.get("error"))[:80])
shutil.rmtree(tmp, ignore_errors=True)
print(f"{bad} failure(s)")
sys.exit(1 if bad else 0)
