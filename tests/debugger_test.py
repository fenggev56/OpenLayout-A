#!/usr/bin/env python3
"""The debugger, the module-level simulation, the parasitic tools and the skill packs, without a model.

  python tests/debugger_test.py <finished pll run dir>      (e.g. runs/pll_schober2016/20261126_065851)

1. Skill packs: every design gets the general skills; a PLL block gets the PLL pack and the file of its own kind.
2. Parasitics of an extracted netlist: capacitance to ground and coupling add up, partners are named, wire resistance is solved.
3. Module-level simulation: the oscillator block extracted inside the schematic of the whole PLL; a block the bench does not
   exercise is reported, not simulated. Rules RT-19 and RT-20 and the tools get_parasitics / read_file on that block.
4. Triage: the block gets a ticket with causes, an owner stage and an instruction; the whole design's tickets put the block that
   costs most first, and a dummy that loads a net becomes a tool ticket that stops the round.
5. The flow: a resumed run measures every block, reopens the one over the limit (here with the scripted policy standing in for
   the agents), keeps the new layout only when its gap is smaller, and writes the ticket and a lesson.
"""
import json, os, shutil, sys
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from ola import config as C, design as D, engine as E, tools as TL, prompts as PR, parasitics as P, pllsim as PS, checks as K, debug as DBG
from ola import pllflow as PF, scripted as SF
from ola.state import StateStore
from ola.runlog import RunLog

bad = 0


def ok(cond, what, info=""):
    global bad
    bad += 0 if cond else 1
    print(("ok  " if cond else "FAIL"), what, str(info)[:260], flush=True)


run = os.path.abspath(sys.argv[1] if len(sys.argv) > 1 else os.path.join(C.RUNS_DIR, "pll_schober2016", "20261126_065851"))
name = json.load(open(os.path.join(run, "run_record.json")))["design"]
out = os.path.join(C.RUNS_DIR, "_scripted", "debugger_test")
shutil.rmtree(out, ignore_errors=True)
os.makedirs(out)
B = json.load(open(os.path.join(run, "blocks.json")))
tb = PS.testbench({"name": name})
osc = next(k for k, sp in B.items() if {n for i in sp["instances"] for n in i["netmap"].values()} & {x for p in tb["kick"] for x in p})
idle = next(k for k, sp in B.items() if not {n for i in sp["instances"] for n in i["netmap"].values()} & PS.bench_nets(tb))
dz = lambda k: D.Design(B[k]["design_name"], B[k]["design"])
state = lambda k: json.load(open(os.path.join(run, "blocks", k, "layout_state.json")))

# 1. skill packs
top = D.Design(name)
ok(PR.packs_for(top) == ["pll"], "the PLL gets the PLL pack", PR.packs_for(top))
fo = [os.path.basename(f) for _, f in PR.pack_files(dz(osc))]
ok("vco.md" in fo and "pll.md" in fo and "charge_pump_loop_filter.md" not in fo, f"block {osc} gets pll.md and vco.md, not the charge-pump file", fo)
g0, g1 = PR.skills("floorplan"), PR.skills("floorplan", design=dz(osc))
ok(g1.startswith(g0[:200]) and len(g1) > len(g0) and "STAGE BY STAGE" in g0 and "ring order" in g1, "pack text is added after the general skills", [len(g0), len(g1)])
ok(all(os.path.isdir(os.path.join(C.ROOT, "skills", p)) for p in ("general", "pll", "amp", "adc", "ldo", "learned")), "the pack folders exist")
amp = next((n for n in sorted(os.listdir(C.DESIGNS_DIR)) if n.startswith("ota")), None)
ok(amp and PR.packs_for(D.Design(amp)) == ["amp"], "an OTA gets the amplifier pack", amp)

# 2 + 3. the oscillator block: tools, rules, module simulation
wd = os.path.join(out, "blk")
st = StateStore(dz(osc).name, wd)
st.s = state(osc)
eng = E.Engine(dz(osc), st, os.path.join(wd, "work"))
t = TL.Toolbox(dz(osc), st, eng, wd, RunLog(wd))
t.stage = "verification"
bs = t.block_spec()
ok(bs and bs[0] == name and bs[2] == run, "a block finds the design it belongs to", bs and bs[0])
gp = t.t_get_parasitics()
n0 = gp["nets"][0]
ok(abs(n0["to_ground_fF"] + n0["coupling_fF"] - n0["wire_C_fF"]) < 0.05 and n0["largest_coupling"], "get_parasitics: to ground + coupling = wire C, partners named",
   {k: n0[k] for k in ("net", "wire_C_fF", "to_ground_fF", "coupling_fF")})
ok(any("wire_only_ohm" in (n.get("resistance") or {}) for n in gp["nets"]) and gp.get("supply_paths"), "get_parasitics: wire resistance and supply paths", gp.get("supply_paths"))
rf = t.t_read_file("extracted", grep=r"^C\d+ ", lines=3)
ok(rf["lines_matching"] > 50 and rf["text"].count("\n") == 2, "read_file reads the extracted netlist with a filter", {k: rf[k] for k in ("lines_in_file", "lines_matching")})
try:
    t.t_read_file(os.path.join(os.path.dirname(C.ROOT), "Test_data", "x.txt"))
    ok(False, "read_file refuses a path outside the run and design folders")
except Exception as e:
    ok("only files of this run" in str(e), "read_file refuses a path outside the run and design folders", str(e)[:80])
res = {r["id"]: r for r in t.rule_results("routing")}
if res.get("RT-23", {}).get("status") == "FAIL":                    # a run made before the dead-end rule: trim, as the flow does now,
    t.trim_wires()                                                  # or the module-level rules (clean layouts only) never run
    res = {r["id"]: r for r in t.rule_results("routing")}
ok("RT-19" in res and res["RT-19"]["measured"].get("change_pct") is not None, "RT-19: the block extracted inside the schematic of the whole PLL",
   {k: res["RT-19"]["measured"].get(k) for k in ("view", "change_pct", "change_pct_all_views")} if "RT-19" in res else list(res))
ok("RT-20" in res and res["RT-20"]["measured"].get("pin_to_devices_ohm"), "RT-20: supply path resistance", res.get("RT-20", {}).get("measured", {}).get("pin_to_devices_ohm"))
sm = t.t_simulate()
ok(sm.get("exercised") and sm.get("critical_nets", {}).get("nets"), "simulate on a block returns the module result and the critical nets", sm.get("f_out_change_pct"))

# 4. triage
m_osc = DBG.measure_block(name, B[osc], dz(osc), state(osc), os.path.join(out, "m", osc), out)
m_idle = DBG.measure_block(name, B[idle], dz(idle), state(idle), os.path.join(out, "m", idle), out)
ok(m_idle["module_sim"]["exercised"] is False and DBG.block_ticket(idle, dz(idle), m_idle) is None, f"block {idle} is not exercised by the bench: no simulation, no ticket")
tk = DBG.block_ticket(osc, dz(osc), m_osc)
gap0 = DBG.gap(m_osc)
ok(tk and tk["owner"]["block"] == osc and tk["owner"]["stage"] in ("floorplan", "routing") and tk["causes"] and tk["instruction"],
   f"block {osc} gets a ticket", tk and {"gap": gap0, "stage": tk["owner"]["stage"], "causes": [c["cause"] for c in tk["causes"]]})
txt = DBG.text(tk)
ok("Debugger ticket" in txt and "What to do differently" in txt and len(txt) < 6000, "the ticket reads as a task text", len(txt))
sim = {"views": {"pex": {"f_out_Hz": 6.6e8}}, "compare": {"pex": {"change_pct": {"f_out_Hz": gap0 - 12.0}}},
       "most_wire_capacitance_fF": [{"net": "CKV", "C_fF": 20.0, "blocks": ["A", "B"]}], "breakdown": {"added_devices_that_load_a_net": []}}
tt = DBG.top_tickets(name, {osc: m_osc, idle: m_idle}, sim, designs={osc: dz(osc), idle: dz(idle)})
ok([x["owner"]["level"] for x in tt] == ["block", "top"] and tt[0]["owner"]["block"] == osc, "whole design: the block ticket first, then the wires between blocks",
   [(x["owner"]["level"], x["owner"]["block"]) for x in tt])
sim["breakdown"]["added_devices_that_load_a_net"] = [{"device": "X1 A VSS cap", "loads": ["A"]}]
tt = DBG.top_tickets(name, {osc: m_osc}, sim, designs={osc: dz(osc)})
ok(tt[0]["owner"]["level"] == "tool", "a dummy that loads a net is a tool ticket, ahead of everything else", tt[0]["causes"][0]["cause"])

# 5. the flow, the scripted policy standing in for the agents
DBG.LESSONS = os.path.join(out, "lessons.jsonl")
r = PF.PllRun(name, run_dir=os.path.join(out, "run"), cfg={"block_debug_rounds": 1, "debug_rounds": 0, "block_parallel": 6})
r.resume(run)
seen = {}


def scripted(sp, d, rd, cfg, placed):
    seen["ticket"] = cfg.get("ticket")
    summ, tb_ = SF.run(sp["design_name"], rd, verbose=False, design=d)
    acc = tb_.eng.pin_access()
    return tb_.store.s, summ["magic_drc"] == 0 and summ["klayout_drc"] == 0 and "match" in str(summ["lvs"]).lower(), \
        all(v and v["reaches_top"] and v["reaches_bottom"] for v in acc.values()), {"wall_clock_s": 0, "stats": {}}


r.block_runner = scripted
rec = r.blocks()
br = rec["blocks"]
ok(all("module" in v for v in br.values()), "every block was measured when it was finished", {k: v["module"].get("f_out_change_pct") for k, v in br.items()})
db = br[osc].get("debug") or []
ok(len(db) == 1 and db[0].get("gap_before_pct") is not None and "accepted" in db[0], f"block {osc} was reopened once with a ticket",
   db and {k: db[0].get(k) for k in ("reopened_at", "causes", "clean", "gap_before_pct", "gap_after_pct", "accepted", "error")})
ok(seen.get("ticket") and "Debugger ticket" in seen["ticket"]["text"], "the ticket was part of the block's task", seen.get("ticket", {}).get("stages"))
ok(all(not (v.get("debug")) for k, v in br.items() if k != osc), "no other block was reopened")
a = db[0]
ok(a["accepted"] == (a.get("clean") and a.get("pins_reachable") and a.get("gap_after_pct") is not None and abs(a["gap_after_pct"]) < abs(a["gap_before_pct"]) - 2.0),
   "the new layout is kept only when it is clean and its gap is smaller by more than 2 points", [a.get("gap_before_pct"), a.get("gap_after_pct"), a["accepted"]])
ok(os.path.exists(os.path.join(r.run_dir, "blocks", osc, "ticket_b1.json")) and os.path.exists(DBG.LESSONS), "ticket file and lesson are written")
les = [json.loads(l) for l in open(DBG.LESSONS)]
ok(les and les[-1]["owner"]["block"] == osc and "before" in les[-1] and "accepted" in les[-1], "the lesson has cause, before, after and the verdict", les[-1].get("causes"))
used = DBG.gap(r.block_meas[osc])
ok((used == a.get("gap_after_pct")) == bool(a["accepted"]) or used == a.get("gap_before_pct"), "the measurement kept is that of the layout kept", used)
print(f"{bad} failure(s)")
sys.exit(1 if bad else 0)
