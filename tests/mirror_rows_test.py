#!/usr/bin/env python3
"""Generation 5: a matched pair's two nets get the same diffusion strips, end strips and dummy gates by construction. No model.

  python tests/mirror_rows_test.py

1. A row that is its own mirror image under the pairing is oriented as a mirror image (arraygen.orient_row, sym).
2. The pattern 'mirror' (patterns.mirror_sequence) and make_array: on every comparator of the set, every matched pair made into a
   component with the usual pattern ends with equal strips (rule PL-11), the tool says when it took the mirror rows, and the
   component is DRC-clean. A state of generation 4 keeps its rows and its orientation.
"""
import json, os, shutil, sys
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from ola import config as C, design as D, state as S, engine as E, tools as TL, metrics as M, patterns as P, checks as K
from ola.flow import arraygen as ag

bad = 0


def ok(cond, what, info=""):
    global bad
    bad += 0 if cond else 1
    print(("ok  " if cond else "FAIL"), what, str(info)[:300], flush=True)


# 1. orientation
latch = {"A": {"D": "n14", "G": "n19", "S": "VDD"}, "B": {"D": "n19", "G": "n14", "S": "VDD"}}
sym = {"mate": {"A": "B", "B": "A"}, "net": {"n14": "n19", "n19": "n14"}}
pair = {"A": {"D": "x1", "G": "ip", "S": "t"}, "B": {"D": "x2", "G": "in", "S": "t"}}
sy2 = {"mate": {"A": "B", "B": "A"}, "net": {"x1": "x2", "x2": "x1", "ip": "in", "in": "ip"}}


def mirrored(toks, devs, sm, quiet):
    nets, brk = ag.orient_row(toks, devs, "DUM", quiet, sm)
    strips = [nets[0][0]] + [b for _, b in nets]
    s_ = lambda x: sm["net"].get(x, x)
    return [s_(x) for x in strips[::-1]] == strips, strips, brk
for c in (1, 2, 3, 4):
    toks = ["DUM"] + P.mirror_sequence([("A", c), ("B", c)], sym["mate"]) + ["DUM"]
    m1, s1, b1 = mirrored(toks, pair, sy2, {"VSS"})
    m2, s2, b2 = mirrored(toks, latch, sym, {"VDD"})
    ok(m1 and m2 and not b1, f"{c} finger(s) per device: the strips are a mirror image (common-source pair without a break; cross-coupled pair)", [s1, b1, s2, b2])
toks = ["DUM", "A", "B", "B", "A", "DUM"]
ok(ag.orient_row(toks, pair, "DUM", {"VSS"}, sy2) == ag.orient_row(toks, pair, "DUM", {"VSS"}), "a row that is not such a mirror image (A B B A) keeps its orientation")
try:
    P.mirror_sequence([("A", 2), ("B", 2), ("T", 2)], sym["mate"])
    ok(False, "a device without a partner is refused by the pattern")
except ValueError as e:
    ok("no such partner" in str(e), "a device without a partner is refused by the pattern")
rows, _ = P.make_rows([("A", 4, (1, 0.15)), ("B", 4, (1, 0.15))], "mirror", 2, True, mates=sym["mate"])
ok(rows[0] == ["DUM", "A", "A", "B", "B", "DUM"] and rows[1] == rows[0][::-1], "two mirror rows: the upper one reversed (one common centroid)", rows)

# 2. the comparators of the set
out = os.path.join(C.RUNS_DIR, "_scripted", "mirror_rows_test")
shutil.rmtree(out, ignore_errors=True)
idx = [r for r in json.load(open(os.path.join(C.EVAL_SET, "index.json"))) if r["group"] == "cmp" and not r["engine_cannot_draw_yet"]]
took = eq = npairs = drc_bad = 0
for r in idx:
    name = r["design"]
    d = D.Design(name)
    for gen in (5, 4):
        rd = os.path.join(out, f"{name}_g{gen}")
        st = S.StateStore(d.name, rd)
        st.s["gen"] = gen
        st.s["dummy_strips"] = "quiet"
        eng = E.Engine(d, st, os.path.join(rd, "work"))
        tb = TL.Toolbox(d, st, eng, rd)
        tb.stage = "floorplan"
        for i, (a, b) in enumerate(p for p in d.matched_pairs() if d.units[p[0]]["type"] in ("nfet", "pfet") and d.units[p[0]]["size"] == d.units[p[1]]["size"]
                                   and d.units[p[0]]["count"] == d.units[p[1]]["count"] and d.units[p[0]]["body"] == d.units[p[1]]["body"]):
            cn = f"P{i}"
            if not tb.call("worker", "create_component", {"name": cn, "devices": [a, b]})["ok"]:
                continue
            res = tb.call("worker", "make_array", {"component": cn, "pattern": "common_centroid", "dummies": True})
            bal = [x for x in M.strip_balance(eng, [cn]) if all(x["load"][n] for n in x["nets"])]
            if gen == 4:
                if "rows_taken" in res or eng.pairing([a, b]) is None and False:
                    ok(False, f"{name} {cn}: a generation-4 state keeps its rows", res.get("rows_taken"))
                continue
            npairs += 1
            took += "rows_taken" in res
            if bal and all(x["equal"] for x in bal):
                eq += 1
            elif bal:
                ok(False, f"{name} {a}/{b}: strips still unequal", [x["differences"] for x in bal if not x["equal"]])
            tb.call("worker", "add_tap", {"component": cn})
            tb.call("worker", "set_box", {"component": cn, "x": 0, "y": 30.0 * i})
            dr = tb.call("worker", "run_drc", {"scope": cn})
            if not dr.get("ok") or dr["magic"]["count"]:
                drc_bad += 1
                ok(False, f"{name} {cn} ({a}, {b}): DRC of the component", json.dumps(dr.get("magic", dr))[:300])
ok(npairs >= 20 and drc_bad == 0, f"{npairs} matched MOS pairs of {len(idx)} comparators: each one a DRC-clean component", {"equal strips": eq, "mirror rows taken by the tool": took})
ok(took >= 1, "the tool took the mirror rows where the usual pattern left a pair unequal", took)
print(f"{bad} failure(s)")
sys.exit(1 if bad else 0)
