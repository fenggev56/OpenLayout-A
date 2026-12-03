"""Balance of matched nets (2026-11-27): dummies against supply diffusion, PL-11, RT-21, lost targets and the cell ticket.

  OLA_BALANCE=1 python tests/balance_test.py [run folder of a finished comp_strongarm run made before the switch]
The stored layout is the one whose comparator has 19 mV of offset after layout (results/comp_strongarm_debug.md).
"""
import copy, glob, json, os, shutil, sys
os.environ["OLA_BALANCE"] = "1"
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
from ola import config as C, design as D, state as S, engine as E, metrics as M, checks as K, debug as DBG
from ola.flow import arraygen as ag

run = sys.argv[1] if len(sys.argv) > 1 else "runs/comp_strongarm/20261126_221719"
fails = []
def check(ok, what):
    print(("ok   " if ok else "FAIL ") + what)
    if not ok:
        fails.append(what)

# ---- 1. orientation of a row
devs = {"M3": {"D": "XN", "G": "XP", "S": "P"}, "M4": {"D": "XP", "G": "XN", "S": "Q"},
        "M5": {"D": "XN", "G": "XP", "S": "VDD"}, "M6": {"D": "XP", "G": "XN", "S": "VDD"}}
ends = lambda toks, q: [x for x in (lambda n: (n[1][0], n[-2][1]))(ag.orient_row(toks, devs, "DUM", q)[0])]
check(ends(["DUM", "M3", "M3", "M4", "M4", "DUM"], None) == ["XN", "XP"], "without the switch the row keeps its earlier orientation (dummies on the drains XN, XP)")
check(ends(["DUM", "M3", "M3", "M4", "M4", "DUM"], {"VDD", "VSS"}) == ["P", "Q"], "with it, dummies sit on the sources P, Q rather than on the latch nodes")
check(ends(["DUM", "M5", "M5", "M6", "M6", "DUM"], {"VDD", "VSS"}) == ["VDD", "VDD"], "and on the supply where a device has one")
n0, b0 = ag.orient_row(["DUM", "M5", "M6", "M6", "M5", "DUM"], devs, "DUM", {"VDD", "VSS"})
check(b0 == [], "the number of diffusion breaks still comes first (A B B A keeps its shared strips)")

# ---- 2. the stored layout under the new rules
d = D.Design("comp_strongarm")
out = os.path.join(C.RUNS_DIR, "_scripted", "balance_test")
shutil.rmtree(out, ignore_errors=True)
os.makedirs(out)
st = S.StateStore(d.name, out)
st.s = json.load(open(os.path.join(run, "signoff", "layout_state.json")))
eng = E.Engine(d, st, os.path.join(out, "work"))
pl = {cn: K.strip_balance(eng, cn) for cn in st.s["components"]}
bad = sorted(cn for cn, r in pl.items() if r and r["status"] == "FAIL")
check(len(bad) >= 2, f"PL-11 fails in the components that load XN / XP and P / Q unequally: {bad}")
check(all(r["severity"] == "hard" for r in pl.values() if r), "PL-11 is a hard rule")
ex = {"files": {"pex": os.path.join(run, "signoff", "extracted_pex.spice")}}
r21 = K.aggressor_balance(eng, ex)
check(r21 and r21["status"] == "FAIL" and any(x["to"] == "CLK" for x in r21["measured"]), f"RT-21 fails on the unequal clock coupling: {json.dumps(r21['measured'])[:150]}")
with_rule = [r for cn in st.s["components"] for r in K.placement(eng, cn, {"count": 0, "violations": []}) if r["id"] == "PL-11"]
check(len(with_rule) == sum(1 for r in pl.values() if r), "K.placement reports PL-11 for every component that holds a matched pair")

# ---- 3. balanced rows pass, and are legal
s1 = copy.deepcopy(st.s)
s1["dummy_strips"] = "quiet"
s1["wires"], s1["vias"], s1["pins"] = [], [], []
lp = next(cn for cn, c in s1["components"].items() if {"XM5", "XM6"} <= set(c["devices"]))
ln = next(cn for cn, c in s1["components"].items() if {"XM3", "XM4"} <= set(c["devices"]))
for label, rows in (("a dummy in the middle", {lp: [["DUM", "XM5", "XM6", "DUM", "XM6", "XM5", "DUM"]], ln: [["DUM", "XM3", "XM4", "DUM", "XM4", "XM3", "DUM"]]}),
                    ("two rows A B / B A and A A B B", {lp: [["DUM", "XM5", "XM6", "DUM"], ["DUM", "XM6", "XM5", "DUM"]], ln: [["DUM", "XM3", "XM3", "XM4", "XM4", "DUM"]]})):
    s2 = copy.deepcopy(s1)
    for cn, r in rows.items():
        s2["components"][cn]["rows"] = r
    st.s = s2
    e2 = E.Engine(d, st, os.path.join(out, "work_" + label.split()[0] + str(len(label))))
    res = {cn: (K.strip_balance(e2, cn)["status"], e2.drc_magic(cn)["count"]) for cn in rows}
    check(all(v == ("PASS", 0) for v in res.values()), f"{label}: PL-11 passes and the components are DRC-clean {res}")

# ---- 4. lost targets and the ticket
so = json.load(open(os.path.join(run, "signoff", "signoff.json")))
lost = DBG.lost_targets(so)
check(len(lost) == 5 and DBG.target_miss(lost) > 5, f"the stored sign-off loses {len(lost)} targets the schematic meets (miss {DBG.target_miss(lost)})")
st.s = json.load(open(os.path.join(run, "signoff", "layout_state.json")))
so["rules"] = {"placement": [r for cn in st.s["components"] for r in K.placement(eng, cn, {"count": 0, "violations": []})],
               "routing": [r for r in [r21] if r]}
t = DBG.cell_ticket(d, so)
check(t and t["owner"]["stage"] == "placement" and {"unequal_dummies_or_diffusion", "unequal_coupling_to_a_clocked_net", "unequal_capacitors"} <= {c["cause"] for c in t["causes"]},
      f"the ticket goes to the placement and names the three causes: {[c['cause'] for c in t['causes']] if t else None}")
txt = DBG.cell_text(t)
check("offset" in txt and "DUM A B DUM B A DUM" in txt and "CLK" in txt, "its text shows the lost targets, the unequal clock coupling and the row patterns that fix it")
ok_so = {"postsim": {"targets": {"sch": [{"metric": "a", "target": ">= 1", "value": 2, "pass": True}], "pex": [{"metric": "a", "target": ">= 1", "value": 2, "pass": True}]}}}
check(DBG.cell_ticket(d, ok_so) is None, "no ticket when the layout loses no target")

# ---- 5. off by default: nothing changes for a run started without the switch
C.BALANCE = False
check(S.new_state("x")["dummy_strips"] == "as_before", "without the switch a new layout keeps the earlier orientation")
check(not [r for cn in st.s["components"] for r in K.placement(eng, cn, {"count": 0, "violations": []}) if r["id"] == "PL-11"], "and PL-11 is not checked")
C.BALANCE = True
check(S.new_state("x")["dummy_strips"] == "quiet", "with it, a new layout is oriented for quiet dummies")
shutil.rmtree(out, ignore_errors=True)
print(f"{len(fails)} failure(s)")
sys.exit(1 if fails else 0)
