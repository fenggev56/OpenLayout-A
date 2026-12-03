"""Engine smoke test without any LLM: cm_n_1to1 as one component, routed with three met3 columns."""
import json, os, sys, tempfile
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from ola import design as D, state as S, engine as E, patterns as P

run = sys.argv[1] if len(sys.argv) > 1 else tempfile.mkdtemp()
d = D.Design("cm_n_1to1")
st = S.StateStore(d.name, run)
eng = E.Engine(d, st, os.path.join(run, "work"))
rows, warns = P.make_rows([(n, d.devices[n]["m"], (d.devices[n]["w"], d.devices[n]["l"])) for n in ("XMA", "XMB")], "ABBA", 1, True)
print("rows", rows, warns)
st.s["components"]["CM"] = {"devices": ["XMA", "XMB"], "rows": rows, "rings": [{"type": "p", "net": "VSS"}], "box": None}
w, h = eng.size("CM")
print("size", w, h)
st.s["components"]["CM"]["box"] = {"x": 0, "y": 0, "w": w, "h": h}
st.version += 1
for t in eng.terminals():
    print("  term", t["id"], t["net"], t["rect"], t["group"])
print("drc comp", json.dumps(eng.drc_magic("CM"))[:600])
x = w + 0.6
for i, net in enumerate(["VSS", "IN", "OUT"]):
    ts = eng.terminals(net)
    ys = [(t["rect"][1] + t["rect"][3]) / 2 for t in ts]
    info = eng.route(net, "met3", [[x + 0.8 * i, min(ys)], [x + 0.8 * i, h]])
    print(net, json.dumps(info)[:500])
    eng.add_pin(net, "met3", x + 0.8 * i, h - 0.2)
print("conn", json.dumps(eng.connectivity()))
try:
    eng.route("OUT", "met3", [[x + 0.8, 0], [x + 0.8, 3]])
except E.EngineError as e:
    print("EXPECTED REJECT:", e)
print("drc", json.dumps(eng.drc_magic("all"))[:900])
print("lvs", json.dumps(eng.lvs())[:900])
print("kl", json.dumps(eng.drc_klayout())[:900])
ex = eng.extract()
print("extract", json.dumps({k: v for k, v in ex.items() if k != "files"})[:900])
print(eng.render_gds(os.path.join(run, "cm.png")))
