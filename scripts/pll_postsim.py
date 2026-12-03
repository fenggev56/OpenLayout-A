#!/usr/bin/env python3
"""The post-route stage on PLL runs that are already finished (no model): the extracted netlist in <run>/signoff/ is simulated
against the schematic, and the result is added to signoff.json, run_record.json (stages.post_route) and signoff/postsim.json.

  scripts/pll_postsim.py <run dir> [<run dir> ...] [--rc off|quick|full] [--again]

--rc: the R+C netlist too (default quick = lock point only). --again: simulate again even when signoff/postsim.json exists.
"""
import json, os, sys
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from ola import design as D, pllsim as PS


def one(run):
    run = os.path.abspath(run)
    rec = json.load(open(os.path.join(run, "run_record.json")))
    name, so_dir = rec["design"], os.path.join(run, "signoff")
    pex = os.path.join(so_dir, "extracted_pex.spice")
    if not rec.get("signoff", {}).get("lvs", {}).get("match") or not os.path.exists(pex):
        print(f"{run}: not LVS clean or no extracted netlist: skipped")
        return None
    d = D.Design(name, os.path.join(run, "top_design.json"))
    home = {}
    for sp in json.load(open(os.path.join(run, "blocks.json"))).values():
        for ins in sp["instances"]:
            for f in set(ins["netmap"].values()):
                home.setdefault(f, []).append(ins["name"])
    old = os.path.join(so_dir, "postsim.json")
    sim = json.load(open(old)) if os.path.exists(old) and "--again" not in sys.argv else PS.post_route(name, pex, os.path.join(so_dir, "sim"), D=d, home=home)
    if sim is None:
        print(f"{run}: no testbench for {name}")
        return None
    if RC != "off" and "rc" not in sim["views"]:            # the R+C netlist: extracted from the sign-off layout state
        from ola import state as S, engine as E
        st_ = S.StateStore(name, os.path.join(so_dir, "sim", "rc_extract"))
        st_.s = json.load(open(os.path.join(so_dir, "layout_state.json")))
        eng = E.Engine(d, st_, os.path.join(so_dir, "sim", "rc_extract", "work"))
        _, _, files = eng.extract_run(rc=True, pex=False)
        if "rc" in files:
            import shutil
            shutil.copy(files["rc"], os.path.join(so_dir, "extracted_rc.spice"))
            sim = PS.add_view(sim, name, "rc", os.path.join(so_dir, "extracted_rc.spice"), os.path.join(so_dir, "sim"), quick=RC == "quick")
        else:
            print(f"  no R+C netlist: {eng.rc_error}")
    rules = PS.rules(sim)
    json.dump(sim, open(os.path.join(so_dir, "postsim.json"), "w"), indent=1)
    st = {"ran": True, "views": sim["views"], "compare": sim["compare"], "most_wire_capacitance_fF": sim["most_wire_capacitance_fF"],
          "rules": [{k: r.get(k) for k in ("id", "status", "severity", "threshold")} for r in rules],
          "passed": not [r for r in rules if r["status"] in ("FAIL", "WARN")], "seconds": sim["seconds"], "added_after_the_run": True}
    rec["stages"]["post_route"] = st
    rec["signoff"]["postsim"] = sim
    rec["signoff"].setdefault("rules", {})["post_route"] = rules
    json.dump(rec, open(os.path.join(run, "run_record.json"), "w"), indent=1, default=str)
    sf = os.path.join(so_dir, "signoff.json")
    so = json.load(open(sf))
    so["postsim"] = sim
    so.setdefault("rules", {})["post_route"] = rules
    json.dump(so, open(sf, "w"), indent=1, default=str)
    v = sim["views"]
    if "rc" in v:
        print(f"  R+C view: {v['rc'].get('f_out_Hz') and round(v['rc']['f_out_Hz'] / 1e6, 1)} MHz ({sim['compare'].get('rc', {}).get('change_pct', {}).get('f_out_Hz')} %)"
              + (f" error {v['rc'].get('error')}" if 'error' in v['rc'] else ""))
    c = sim["compare"].get("pex", {}).get("change_pct", {})
    print(f"{os.path.relpath(run)}: f_out schematic {v['sch'].get('f_out_Hz', 0) / 1e6:.1f} MHz, post-layout {(v['pex'].get('f_out_Hz') or 0) / 1e6:.1f} MHz "
          f"({c.get('f_out_Hz')} %), power {c.get('power_W')} %, divide ratio {sim['compare'].get('pex', {}).get('divide_ratio')}, "
          f"rules {[(r['id'], r['status']) for r in rules]}, {sim['seconds']} s", flush=True)
    return sim


RC = "quick"

if __name__ == "__main__":
    if "--rc" in sys.argv:
        RC = sys.argv[sys.argv.index("--rc") + 1]
    for r in [a for a in sys.argv[1:] if os.path.isdir(a)]:
        one(r)
