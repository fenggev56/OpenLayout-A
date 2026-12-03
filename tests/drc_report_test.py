"""DRC reporting: plant two real violations behind the engine's back and check that run_drc names them
(rule id, rule text, value, layer, location) in both Magic and KLayout."""
import json, os, shutil, sys, tempfile
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import scripted_flow

rd = sys.argv[1] if len(sys.argv) > 1 else tempfile.mkdtemp()
shutil.rmtree(rd, ignore_errors=True)
s, tb = scripted_flow.run("cm_n_1to1", rd, verbose=False)
assert s["magic_drc"] == 0 and s["klayout_drc"] == 0
bb = tb.eng.layout_bbox()
x, y = bb[2] + 2.0, 1.0
# met3 wires 0.10 um apart (rule: 0.30) and a met3 sliver 0.20 um wide (rule: 0.30), written straight into the state
tb.s["wires"] += [
    {"id": "BAD.0", "route": "BAD", "net": "IN", "layer": "met3", "rect": [x, y, x + 0.4, y + 3.0], "kind": "wire"},
    {"id": "BAD.1", "route": "BAD", "net": "OUT", "layer": "met3", "rect": [x + 0.5, y, x + 0.9, y + 3.0], "kind": "wire"},
    {"id": "BAD.2", "route": "BAD", "net": "OUT", "layer": "met3", "rect": [x + 2.0, y, x + 2.2, y + 3.0], "kind": "wire"}]
tb.store.version += 1
tb.stage = "routing"
r = tb.call("worker", "run_drc", {"scope": "all", "tool": "both"})
for tool in ("magic", "klayout"):
    print(tool, "count", r[tool]["count"])
    for v in r[tool]["violations"]:
        print("   ", json.dumps(v))
ids = {v["rule_id"] for t in ("magic", "klayout") for v in r[t]["violations"]}
assert r["magic"]["count"] > 0 and r["klayout"]["count"] > 0, "violations not detected"
assert any("3.2" in i for i in ids) and any("3.1" in i for i in ids), ids
print("shorts found by the connectivity check:", tb.eng.shorts())
print("OK")
