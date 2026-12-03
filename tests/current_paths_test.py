#!/usr/bin/env python3
"""Nets that carry load current: trunk room in the floorplan, straps, sense wires, rule RT-24, and the performance triage of
the debugger. Without a model, on the LDO of the evaluation set with a 200 mA pass device of 1,353 fingers.

  python tests/current_paths_test.py           (about 2 minutes: Magic DRC, LVS, R+C extraction)

Fixtures (tests/fixtures/current_paths): the floorplan a model run of 2026-11-29 left after its first worker episode, and the
post-layout simulation of that run's finished layout, which had the pass device on two met3 columns of 1 um."""
import json, os, shutil, sys

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
from ola import config as C
from ola import debug as DBG
from ola import parasitics as P
from ola import tools as TL
from ola.design import Design
from ola.engine import Engine, TRUNK_HALO
from ola.state import StateStore

FIX = os.path.join(os.path.dirname(os.path.abspath(__file__)), "fixtures", "current_paths")
fails = []


def check(ok, msg, info=""):
    print(("ok   " if ok else "FAIL ") + msg, info, flush=True)
    if not ok:
        fails.append(msg)


name = "ldo_yan2008"
out = os.path.join(C.RUNS_DIR, "_scripted", "current_paths_test")
shutil.rmtree(out, ignore_errors=True)
d = Design(name)
st = StateStore(name, out)
eng = Engine(d, st, os.path.join(out, "work"), fold=True)
tb = TL.Toolbox(d, st, eng, out)
st.s.update(json.load(open(os.path.join(FIX, "ldo_yan2008_floorplan.json"))))

# ---- the design says which nets carry current; the pass device keeps room for its trunks
cur = tb.net_currents()
check(cur.get("VDD") == 200.0 and cur.get("VOUT") == 200.0, "the design's notes give the load-current nets", cur)
g = eng.gen("MP")
check(bool(g.get("halo")) and g["halo"]["top"] == TRUNK_HALO and sorted(g["halo"]["for_the_current_nets"]) == ["VDD", "VOUT"],
      "the pass device is drawn with trunk room above and below", g.get("halo"))
check(not eng.gen("DP1").get("halo"), "a component without a current net has none")
tb.stage = "floorplan"
r = tb.call("worker", "arrange_options", {"apply": 1})
mp = st.s["components"]["MP"]["box"]
over = [n for n, c in st.s["components"].items() if n != "MP" and c["box"]["x"] < mp["x"] + mp["w"] and c["box"]["x"] + c["box"]["w"] > mp["x"]
        and c["box"]["y"] < mp["y"] + mp["h"] and c["box"]["y"] + c["box"]["h"] > mp["y"]]
check(r.get("ok") and not over, "the arrangement keeps the trunk room free", over)

# ---- routing: auto_route straps the current nets first, the rest of each net joins the trunk at the pin
tb.stage = "routing"
r = tb.call("worker", "auto_route", {})
cs = {x["net"]: x for x in r.get("current_straps", [])}
check(set(cs) == {"VDD", "VOUT"} and all(x.get("stripes", 0) >= 3 and x.get("trunk_layers") == ["met3", "met4"] for x in cs.values()),
      "auto_route straps both current nets: stripes and a trunk on met3 + met4", cs)
check(cs.get("VOUT", {}).get("side") != cs.get("VDD", {}).get("side"), "the two nets take opposite sides", {n: x.get("side") for n, x in cs.items()})
tb.call("worker", "complete_routing", {})
tb.call("worker", "trim_wires", {})
con = eng.connectivity()
check(not [n for n, v in con.items() if not v["connected"]], "every net is connected", [n for n, v in con.items() if not v["connected"]])
pins = {p["net"]: p for p in st.s["pins"]}
on_trunk = lambda n: any(w.get("strap") and w["net"] == n and w["rect"][0] <= pins[n]["x"] <= w["rect"][2] and w["rect"][1] <= pins[n]["y"] <= w["rect"][3]
                         and (w["rect"][2] - w["rect"][0]) > (w["rect"][3] - w["rect"][1]) for w in st.s["wires"])
check(all(n in pins and on_trunk(n) for n in ("VDD", "VOUT")), "the pins of the current nets stand on their trunks")
trunk = lambda n: next(w["rect"] for w in st.s["wires"] if w.get("strap") and w["net"] == n and (w["rect"][2] - w["rect"][0]) > (w["rect"][3] - w["rect"][1]))
check(all(abs(pins[n]["x"] - (trunk(n)[0] + trunk(n)[2]) / 2) <= 1.0 for n in ("VDD", "VOUT")), "each at the middle of its trunk (the current runs half the trunk at most)",
      {n: (pins[n]["x"], trunk(n)[0], trunk(n)[2]) for n in ("VDD", "VOUT")})
# every row of the pass device has tracks of BOTH current nets (the ring net is not run straight into the ring there), two each
from ola.flow.arraygen import FILL_TRACKS
gm = eng.gen("MP")
ring_net = st.s["components"]["MP"]["rings"][0]["net"]
n_rows = len(st.s["components"]["MP"]["rows"])
per = {n: sum(1 for b in gm["bars"] if b["net"] == n and b.get("kind") == "sd") for n in ("VDD", "VOUT")}
check(ring_net in per and all(v == FILL_TRACKS * n_rows for v in per.values()),
      f"the pass device ({n_rows} rows, ring on {ring_net}): {FILL_TRACKS} tracks of each current net in every row, also of the ring's net", per)
# a ring on the wrong net is refused: a p+ ring taps the substrate, the n+ ring of a PMOS component its n-well
from ola.engine import EngineError
mp = st.s["components"]["MP"]
def refused(rings):
    try:
        eng.validate_component("MP", {**mp, "rings": rings})
        return None
    except EngineError as e:
        return str(e)
inner = [r_ for r_ in mp["rings"] if r_["type"] == "n"]
e1 = refused(inner + [{"type": "p", "net": "VDD"}])
check(bool(e1) and "substrate" in e1 and "VSS" in e1, "a p+ ring on VDD around the pass device is refused, and the message names the substrate net", e1)
check(refused(inner + [{"type": "p", "net": "VSS"}]) is None and refused(mp["rings"]) is None, "the same ring on VSS, and the rings as they are, are accepted")
check(bool(refused([{"type": "n", "net": "VOUT"}])), "an n+ ring of a PMOS component on a net that is not its body is refused")
small = eng.gen("DP1")
check(len({(b["net"], round(b["rect"][1], 2)) for b in small["bars"] if b.get("kind") == "sd"}) <= 2 * len(st.s["components"]["DP1"]["rows"]) + 1,
      "a component without a load current is drawn as before (one track per net)", sorted({(b["net"], round(b["rect"][1], 2)) for b in small["bars"] if b.get("kind") == "sd"}))
n_strap = sum(1 for w in st.s["wires"] if w.get("strap"))
eng.clear_routes("VOUT")
check(sum(1 for w in st.s["wires"] if w.get("strap")) == n_strap, "a router that takes a net out keeps its straps")
tb.call("worker", "auto_route", {})
tb.call("worker", "complete_routing", {})
tb.call("worker", "trim_wires", {})
dr = eng.drc_magic("all")
check(dr["count"] == 0, "Magic DRC clean", [(v["rule_id"], v["count"]) for v in dr.get("violations", [])][:4])
lv = eng.lvs()
check(bool(lv.get("match")), "LVS match", lv.get("result"))
res = {x["id"]: x for x in tb.rule_results("routing")}
m = (res.get("RT-24") or {}).get("measured", {}).get("nets", {})
check((res.get("RT-24") or {}).get("status") == "PASS", "RT-24 passes: drop from the pin to the devices and sense error within the limits",
      {n: (v.get("drop_mV"), (v.get("sense_terminals") or {}).get("error_mV")) for n, v in m.items()})
check(all(0 < v.get("pin_to_all_devices_ohm", 9) < 0.3 for v in m.values()), "both paths under 0.3 ohm (thin columns: 3.5 and 4.1 ohm)",
      {n: v.get("pin_to_all_devices_ohm") for n, v in m.items()})

# ---- the same nets on thin wires fail the rule
eng.clear_routes("VOUT", straps=True)
eng.clear_routes("VDD", straps=True)
keep = tb.strap_current_nets
tb.strap_current_nets = lambda nets=None: []                 # as before the straps existed
try:
    tb.call("worker", "auto_route", {})
    tb.call("worker", "complete_routing", {})
    res2 = {x["id"]: x for x in tb.rule_results("routing")}
finally:
    tb.strap_current_nets = keep
m2 = (res2.get("RT-24") or {}).get("measured", {}).get("nets", {})
check((res2.get("RT-24") or {}).get("status") in ("FAIL", "INFO") and (res2["RT-24"]["status"] == "INFO" or all(v.get("drop_mV", 0) > 50 for v in m2.values())),
      "on thin columns RT-24 fails", {n: v.get("drop_mV") for n, v in m2.items()})

# ---- the debugger's triage of a post-layout simulation
so = json.load(open(os.path.join(FIX, "ldo_yan2008_thin_wires_signoff.json")))
deg = DBG.degraded(so)
names = [x["metric"] for x in deg]
check("load_in_regulation_mA" in names and "vout_imax_V" in names, "a layout out of regulation with R+C is degraded: the lost load range and the metrics that cannot be measured", names[:6])
check(all(x.get("worse_pct_C", 0) <= 20 for x in deg if x.get("extracted_C") is not None and "worse_pct_C" in x) and DBG.perf_miss(deg) > 20,
      "the loss is in the R+C view only, and large", DBG.perf_miss(deg))
check(DBG._worse_pct("psrr_1kHz_imax_dB", -53.1, -48.4) > 20 and DBG._worse_pct("offset_mV", 0.05, -9.0) > 20 and DBG._worse_pct("ugf_Hz", 1e6, 0.7e6) > 20
      and DBG._worse_pct("delay_ps", 100.0, 110.0) < 20 and DBG._worse_pct("gain_dB", 60.0, 59.5) < 20,
      "worse-by-percent knows which way each metric is better (dB as ratios, offsets by size)")
t = DBG.perf_ticket_fallback(d, so, cur)
check(t is not None and "degraded" in t["evidence"] and "Debugger ticket" in DBG.cell_text(t), "a ticket is written from it without a model", t and t["owner"])

print(f"{len(fails)} failure(s)")
sys.exit(1 if fails else 0)
