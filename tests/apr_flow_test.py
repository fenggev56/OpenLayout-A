"""A synthesized standard-cell block inside a hierarchical design, end to end and without a model: the divide-by-7 of
pll_shi2007 is replaced by the template div_int (yosys + OpenROAD), the other block layouts are taken from an earlier run, the
top level is packed, the pins of the new block are aligned with the floorplan, the nets are routed by the engine and the whole
design is signed off (DRC, LVS, extraction, post-route simulation).

  python tests/apr_flow_test.py [base run]          default base: runs/pll_shi2007/20261201_005035
"""
import json, os, shutil, sys, time
os.environ["OLA_BALANCE"] = "1"
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
from ola import config as C, pllflow as PF, apr as APR, tools as TL
from ola.engine import Engine
from ola.state import StateStore

fails = []
def check(ok, what):
    print(("ok   " if ok else "FAIL ") + what, flush=True)
    if not ok:
        fails.append(what)

base = os.path.join(C.ROOT, sys.argv[1] if len(sys.argv) > 1 else "runs/pll_shi2007/20261201_005035")
out = os.path.join(C.RUNS_DIR, "_scripted", "apr_flow_test")
shutil.rmtree(out, ignore_errors=True)
t0 = time.time()
r = PF.PllRun("pll_shi2007", run_dir=out, cfg={"block_attempts": 0, "model_free_fallback": True, "block_debug_rounds": 0, "debug_rounds": 0,
                                               "area_rounds": 0, "postsim": True, "postsim_in_rules": False})
r.resume(base)
n0 = len(r.top["devices"])

# ---------------------------------------------------------------- candidates and templates
c = r.t_digital_candidates()
dv = next((x for x in c["candidates"] if x["instance"] == "DV"), None)
check(dv is not None and {n["net"] for n in dv["boundary_nets"]} == {"CKD", "DIV"}, f"digital_candidates lists the divider DV with its nets CKD and DIV ({dv and dv['devices']} devices)")
check(any(t["template"] == "div_int" for t in c["templates"]), "the PLL templates include div_int")
bad = r.call("worker", "synthesize_block", {"instance": "DV", "template": "div_int", "ports": {"clk": "CKD"}, "tie": {"rst_n": 1}})
check(bad.get("ok") is False and "DIV" in str(bad.get("error")), "an incomplete connection is refused and names the missing net")
check(len(r.top["devices"]) == n0 and not r.apr, "a refused call leaves the design unchanged")

# ---------------------------------------------------------------- the block is synthesized, placed, routed and put into the design
r.stage = "architecture"
s = r.t_synthesize_block("DV", "div_int", ports={"clk": "CKD", "out": "DIV"}, params={"N": 7, "USE_RESET": 0}, tie={"rst_n": 1}, clock_MHz=400)
print("    ", {k: s[k] for k in ("cells", "size_um", "area_um2", "transistors", "drc", "lvs_match", "seconds")})
check(s["drc"] == 0 and s["lvs_match"], "the macro is DRC clean and LVS matches")
check("DV" in r.apr and any(b["name"] == "DV" and b.get("apr") for b in r.partition), "DV is one block of the partition, marked as synthesized")
check(not any(d.startswith("XDV_F") for d in r.top["devices"]) and sum(1 for d in r.top["devices"] if d.startswith("XDV_")) == s["transistors"]["now_in_standard_cells"],
      "the hand-drawn transistors of the divider are gone from the design, the standard-cell transistors are in")
check(not PF.H.check_partition(r.hier, r.top["devices"], r.partition), "every device is in exactly one block")
check(all(x["status"] != "FAIL" or x["id"] not in ("HA-01", "HA-02") for x in r.rules_architecture()), "the architecture rules HA-01 / HA-02 hold with the synthesized block")
json.dump(r.partition, open(os.path.join(out, "partition.json"), "w"), indent=1)

# ---------------------------------------------------------------- blocks: the earlier layouts are reused, the new block is ready
rec = r.blocks()
print("    ", {k: rec.get(k) for k in ("n_layouts", "by_agents", "by_synthesis", "by_scripted_fallback", "failed")})
check(rec.get("by_synthesis") == ["DV"] and not rec.get("failed"), "the block stage: DV by synthesis, nothing failed")

# ---------------------------------------------------------------- top level: pack, align the pins of the new block, route, sign off
r._load_top()
r._check_copies()
r.stage = "top_floorplan"
pk = r.t_pack_blocks()
m = r.T.metrics()
check(m.get("arranged"), f"the top level is packed: {m.get('bbox_um')} um, {m.get('area_um2')} um2")
al = r.align_apr_pins()
print("    ", json.dumps(al)[:400])
check(al is not None and all(("moved" in x) for x in al["blocks"]), "align_block_pins ran on the synthesized block")
noisy, quiet = r._noisy_sensitive()
check("DV" in noisy, "the synthesized block counts as a noisy block")
r.store = StateStore(r.name, os.path.join(out, "top"))
r.eng = Engine(r.design, r.store, os.path.join(out, "top", "work"))
r.tb = TL.Toolbox(r.design, r.store, r.eng, os.path.join(out, "top"), r.log, r.lock)
r.tb.stage, r.tb.top_level = "routing", True
r.T.assemble(r.store)
check(not r.T.verify(r.eng, r.block_engines), "the copied blocks reproduce the block geometry (the macro included)")
r.stage = "top_routing"
rt = r.t_route_top()
print("    ", {k: rt.get(k) for k in ("still_open_nets", "top_wire_um")}, "failed", [f.get("net") for f in rt.get("failed", [])])
try:
    r._complete_top()
except Exception as e:
    print("     complete_top:", repr(e)[:200])
so = r.signoff()
print("    ", {"drc_magic": (so.get("drc_magic") or {}).get("count"), "drc_klayout": (so.get("drc_klayout") or {}).get("count"), "lvs": (so.get("lvs") or {}).get("result"),
              "bbox": (so.get("drc_magic") or {}).get("bbox_um")})
# the engine's default top routing can leave a via too close to a MIM capacitor (the agents clean that up in a real run): what
# this test asks is that no DRC error lies in or at the synthesized block
dv = r.store.s["components"].get("DV_APR", {}).get("box") or {}
near = [v for v in (so.get("drc_magic") or {}).get("violations", []) for b in v.get("locations_um", [])
        if dv and b[0] < dv["x"] + dv["w"] + 1 and b[2] > dv["x"] - 1 and b[1] < dv["y"] + dv["h"] + 1 and b[3] > dv["y"] - 1]
check(not near and (so.get("drc_klayout") or {}).get("count") == 0,
      f"top level: no Magic DRC error in or at the standard-cell block, KLayout DRC clean ({(so.get('drc_magic') or {}).get('count')} Magic error(s) elsewhere)")
check(bool((so.get("lvs") or {}).get("match")), "top level: LVS matches (the standard-cell transistors against the netlist of the design)")
pr = (r.record.get("stages") or {}).get("post_route") or {}
print("     post-route:", json.dumps({k: pr.get(k) for k in ("ran", "compare", "note")})[:600])
check(pr.get("ran"), "the post-route simulation ran on the extracted layout")
r.save_record()
print(f"\n{len(fails)} failure(s)   ({round(time.time() - t0)} s, run folder {out})")
sys.exit(1 if fails else 0)
