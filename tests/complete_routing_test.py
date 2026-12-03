"""complete_routing: what the bus router and the hand routing leave undone is finished by the engine without a model.

  python tests/complete_routing_test.py

The fixtures are layouts of blocks as model runs of 2026-11-28 left them (tests/fixtures/complete_routing): every one was DRC
clean and electrically right or nearly so, and was thrown away because of pin labels, pin columns or one net in two pieces."""
import json, os, shutil, sys

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
from ola import config as C
from ola import maze
from ola import tools as TL
from ola.design import Design
from ola.engine import Engine
from ola.state import StateStore

FIX = os.path.join(os.path.dirname(os.path.abspath(__file__)), "fixtures", "complete_routing")
fails = []


def check(ok, msg):
    print(("ok  " if ok else "FAIL") + " " + msg)
    if not ok:
        fails.append(msg)


def load(tag):
    out = os.path.join(C.RUNS_DIR, "_scripted", "complete_routing_test", tag)
    shutil.rmtree(out, ignore_errors=True)
    os.makedirs(out)
    shutil.copy(os.path.join(FIX, tag + ".design.json"), os.path.join(out, "design.json"))      # designs are read from run folders only
    d = Design(json.load(open(os.path.join(out, "design.json")))["name"], os.path.join(out, "design.json"))
    st = StateStore(d.name, out)
    st.s = json.load(open(os.path.join(FIX, tag + ".state.json")))
    eng = Engine(d, st, os.path.join(out, "work"))
    tb = TL.Toolbox(d, st, eng, out)
    tb.stage = "routing"
    return d, st, eng, tb


def verdict(eng):
    acc = eng.pin_access()
    return (eng.drc_magic("all"), eng.drc_klayout()["count"], eng.lvs(),
            all(v and v["reaches_top"] and v["reaches_bottom"] for v in acc.values()))


# 1. pins whose column does not span the block
d, st, eng, tb = load("short_columns")
g = tb.routing_gaps()
check(len(g["short_columns"]) == 4 and not g["open"], f"fixture: 4 pins without a full-height column ({g['short_columns']})")
n0 = len(st.s["wires"])
r = tb.call(TL.WORKER, "complete_routing", {})
dm, kl, lv, pins = verdict(eng)
check(r.get("ok") and len(r["pin_columns"]) == 4 and not r["failed"], f"complete_routing gives each its column ({[c['column'] for c in r['pin_columns']]})")
check(dm["count"] == 0 and kl == 0 and lv.get("match") and pins, "the block is DRC clean (Magic, KLayout), LVS matches, every pin reaches both edges")
check(all(w in st.s["wires"] for w in json.load(open(os.path.join(FIX, "short_columns.state.json")))["wires"]), f"wires are only added ({n0} -> {len(st.s['wires'])})")
check(tb.call(TL.WORKER, "complete_routing", {}).get("nothing_to_do"), "a second call finds nothing to do")
check(tb.call(TL.REVIEWER, "complete_routing", {}).get("ok") is False, "the reviewer cannot call it (it changes the layout)")
r17 = next(x for x in tb.rule_results("routing") if x["id"] == "RT-17")
check(r17["status"] == "PASS", "rule RT-17 passes afterwards")

# 2. pins behind another component: the bus router said 'would connect to nothing' and the pin got no label
d, st, eng, tb = load("boxed_in_pins")
g = tb.routing_gaps()
check(len(g["unlabelled"]) == 3, f"fixture: 3 pins without a label ({g['unlabelled']})")
r = tb.complete_routing()
dm, kl, lv, pins = verdict(eng)
check(len(r["pin_columns"]) == 3 and not r["pins_missing"], "each gets a new column, joined to its terminal by the path router, and its label")
check(dm["count"] == 0 and kl == 0 and lv.get("match") and pins, "DRC clean, LVS matches (before: 'Top level cell failed pin matching')")

# 3. one net in pieces: closed where a path exists, reported where none does, layout never worse
d, st, eng, tb = load("open_nets")
g = tb.routing_gaps()
d0 = eng.drc_magic("all")["count"]
r = tb.complete_routing()
closed = [c["net"] for c in r["closed"] if c["connected"]]
check(len(g["open"]) == 4 and len(closed) >= 2, f"fixture: 4 open nets; {closed} closed by a path on {sorted({l for c in r['closed'] for p in c['paths'] for l in p['layers']})}")
check(sorted(r["still_open_nets"]) == sorted(set(g["open"]) - set(closed)) and all(f.get("why") for f in r["failed"]),
      f"the rest is reported with the reason ({[(f['net'], f['why'][:50]) for f in r['failed']][:2]})")
check(eng.drc_magic("all")["count"] <= d0 and not eng.shorts(), "no new DRC error and no short")
p = [x for x in maze.islands(eng, closed[0]) if x["terms"]]
check(len(p) == 1, f"net {closed[0]} is one piece now")

# 4. Magic's own minimum-length resistor cell
d, st, eng, tb = load("min_length_resistor")
dm = eng.drc_magic("all")
check(dm["count"] == 0 and dm.get("waived") and dm["waived"][0]["count"] == 3, f"3 boxes on l = 0.50 um stripes are listed as waived, not counted ({dm.get('waived', [{}])[0].get('reason')})")
C.WAIVE_MIN_RES = False
check(eng.drc_magic("all")["count"] == 3, "OLA_WAIVE_MIN_RES=0 counts them again")
C.WAIVE_MIN_RES = True
check(eng.drc_klayout()["count"] == 0 and eng.lvs().get("match"), "KLayout accepts the cell; LVS matches")

# 5. a net with no path at all: the wires that stand on its terminal are taken out, it is routed first, they are routed again
d, st, eng, tb = load("no_path")
g = tb.routing_gaps()
con0 = {n for n, c in eng.connectivity().items() if c["connected"]}
r = tb.complete_routing()
rip = [c for c in r["closed"] if c.get("ripped_up_and_rerouted")]
dm, kl, lv, pins = verdict(eng)
check(g["open"] == ["BL_N2"] and len(rip) == 1, f"fixture: BL_N2 open, no path; closed after taking out {rip and rip[0]['ripped_up_and_rerouted']}")
check(con0 <= {n for n, c in eng.connectivity().items() if c["connected"]}, "every net that was complete is complete again")
check(dm["count"] == 0 and kl == 0 and lv.get("match") and pins, "DRC clean, LVS matches (before: 'Netlists do not match')")

# 6. a column over its own capacitor plate 0.31 um beside the plate's tab (met3.3c): refused now, and the old one is re-routed
d, st, eng, tb = load("column_beside_tab")
dm = eng.drc_magic("all")
w = next(x for x in st.s["wires"] if x["net"] == "B2N" and x["layer"] == "met3" and any(abs(x["rect"][0] - b[0]) < 0.01 for v in dm["violations"] for b in v["locations_um"]))
x_ = (w["rect"][0] + w["rect"][2]) / 2
keep = json.dumps(st.s["wires"])
eng.clear_routes("B2N")
cf = eng.conflicts("met3", tuple(w["rect"]), "B2N")
check(dm["count"] == 2 and any(c["type"] == "notch" and c["need"] == 0.4 for c in cf), f"fixture: 2 x met3.3c; that column (x = {x_:.2f}) now conflicts with the tab (gap {cf and cf[0]['gap']}, need 0.4)")
st.s["wires"] = json.loads(keep)
d, st, eng, tb = load("column_beside_tab")
rr = tb.reroute_at_errors()
dm, kl, lv, pins = verdict(eng)
check(rr["rerouted"] == ["B2N"] and rr["after"] == 0, f"reroute_at_errors routes B2N again: {rr['before']} -> {rr['after']} errors")
check(dm["count"] == 0 and kl == 0 and lv.get("match") and pins, "DRC clean, LVS matches, pins reach both edges")

# 7. the spacing check from buckets gives the answers of the full scan
import random
d, st, eng, tb = load("short_columns")
sh, bb = eng.tagged(), eng.layout_bbox()
random.seed(1)
diff = n_hit = 0
for _ in range(1500):
    L = random.choice(["met2", "met3", "met4"])
    x, y = random.uniform(bb[0] - 3, bb[2] + 3), random.uniform(bb[1] - 3, bb[3] + 3)
    w, h = random.choice([(0.4, random.uniform(0.4, 60)), (random.uniform(0.4, 40), 0.4), (0.3, 0.3), (5, 5)])
    net = random.choice(sorted(d.nets))
    a, b = eng.conflicts(L, (x, y, x + w, y + h), net, sh), eng.conflicts(L, (x, y, x + w, y + h), net, list(sh))
    n_hit += bool(a)
    diff += a != b
check(diff == 0 and n_hit > 300, f"Engine.conflicts: indexed and full scan agree on 1500 random wires ({n_hit} with conflicts, {len(sh)} shapes)")
st.checkpoint()
keep = json.dumps(st.s, sort_keys=True)
st.s["wires"][0]["rect"][0] += 1.0
st.s["wires"].pop()
st.rollback_last()
check(json.dumps(st.s, sort_keys=True) == keep, "checkpoint / rollback_last put a changed layout back exactly")

print(f"{len(fails)} failure(s)")
sys.exit(1 if fails else 0)
