#!/usr/bin/env python3
"""Sign off a finished PLL run again with today's engine: no model, no new placement or routing.

  $OLA_PY scripts/pll_resignoff.py <run folder> [--out <folder>] [--rc off|quick|full] [--refresh]

The top-level layout state of the run (signoff/layout_state.json: every component and every wire) is drawn again (capacitor
dummies as plates without the capacitor layer: the repair of layouts made before 2026-11-26, see Engine._gen_cap), checked
(Magic DRC, KLayout DRC, LVS), extracted and put through the post-route simulation. Use it after a change to a device
generator or to the extraction, to see what the change does to a layout that already exists. The run folder is not
touched: results go to runs/_resignoff/<design>/<run name>/ (or --out).
--refresh: no layout work and no simulation; the dummy list, the rules and the table are made again from the saved results.
"""
import argparse, json, os, shutil, sys, time
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from ola import config as C, design as D, engine as E, pllsim as PS
from ola.state import StateStore


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("run"); ap.add_argument("--out"); ap.add_argument("--rc", default="quick", choices=["off", "quick", "full"])
    ap.add_argument("--refresh", action="store_true")
    ap.add_argument("--trim", action="store_true", help="cut every wire back to its last connection first (trim_wires: what the flow does at the "
                                                        "end of top routing since 2026-11-28); results go to <run name>_trim")
    a = ap.parse_args()
    run = os.path.abspath(a.run.rstrip("/"))
    name = json.load(open(os.path.join(run, "run_record.json")))["design"]
    out = os.path.abspath(a.out or os.path.join(C.RUNS_DIR, "_resignoff", name, os.path.basename(run) + ("_trim" if a.trim else "")))
    os.makedirs(os.path.join(out, "signoff"), exist_ok=True)
    if a.refresh:
        so = json.load(open(os.path.join(out, "signoff", "signoff.json")))
        d = D.Design(name, os.path.join(out, "top_design.json"))
        sim, tb = so["postsim"], PS.testbench({"name": name})
        held = {x["pin"] for x in tb["sources"]} | {c["pin"] for c in tb["control"]} | set(tb["ground"]) | {"VSUBS", "0"}
        held |= {n for n in d.nets if d.net_type(n) in ("supply", "bias")}
        add = PS.added_devices(os.path.join(C.DESIGNS_DIR, name, "schematic.spice"), os.path.join(out, "signoff", "extracted_pex.spice"), held)
        live = [x for x in add if x["loads"]]
        rcf = os.path.join(out, "signoff", "extracted_rc.spice")
        if "error" in sim["views"].get("rc", {}) and os.path.exists(rcf):       # a failed R+C view is simulated again
            sim["notes"] = [n for n in sim.get("notes", []) if not n.startswith("rc view")]
            sim = so["postsim"] = PS.add_view(sim, name, "rc", rcf, os.path.join(out, "sim"), quick=a.rc == "quick")
        bd = sim.setdefault("breakdown", {})
        bd.update(devices_added_by_the_layout=len(add), added_devices_that_load_a_net=[{"device": x["line"][:90], "loads": x["loads"]} for x in live])
        if not live:
            bd["nets_loaded_by_added_devices"] = {}
            for k in ("f_out_Hz", "change_pct_vs_schematic"):
                bd[k] = {v: x for v, x in (bd.get(k) or {}).items() if not v.endswith("without_them")}
        so["rules_post_route"] = PS.rules(sim)
        json.dump(so, open(os.path.join(out, "signoff", "signoff.json"), "w"), indent=1, default=str)
        print("\n".join(PS.table(sim)))
        for r in so["rules_post_route"]:
            print(f"  {r['id']} {r['status']}")
        return
    shutil.copy(os.path.join(run, "top_design.json"), os.path.join(out, "top_design.json"))
    d = D.Design(name, os.path.join(out, "top_design.json"))
    st = StateStore(name, os.path.join(out, "top"))
    st.s = json.load(open(os.path.join(run, "signoff", "layout_state.json")))
    if os.path.basename(run)[:8] < "20261126":                 # only layouts made before the capacitor-dummy change need the repair
        for c in st.s["components"].values():                  # routed around the old capacitor dummies: same metal, no capacitor layer
            if any("DUM" in r for r in c.get("rows", [])):
                c["dummy_metal"] = True
    eng = E.Engine(d, st, os.path.join(out, "top", "work"))
    t0 = time.time()
    so = {"from_run": os.path.relpath(run, C.ROOT) if hasattr(C, "ROOT") else run}
    if a.trim:
        from ola import tools as TL
        box = TL.Toolbox(d, st, eng, os.path.join(out, "top"))
        box.stage, box.top_level = "routing", True
        wire = lambda: round(sum(max(w["rect"][2] - w["rect"][0], w["rect"][3] - w["rect"][1]) for w in st.s["wires"]), 1)
        w0 = wire()
        t = box.trim_wires()
        so["trim"] = {**{k: v for k, v in t.items() if k != "largest"}, "wire_um": [w0, wire()]}
        json.dump(st.s, open(os.path.join(out, "signoff", "layout_state.json"), "w"))
        print(f"trim_wires: {t.get('trimmed_um')} um of dead ends removed, wire {w0} -> {wire()} um, "
              f"matched pairs kept equal: {[(k['kept_on'], k['um']) for k in t.get('matched_pairs_kept_equal', []) if 'um' in k]}")
    so["shorts"] = eng.shorts()
    so["drc_magic"] = eng.drc_magic("all")
    so["lvs"] = eng.lvs()
    so["drc_klayout"] = eng.drc_klayout()
    bb = eng.layout_bbox()
    so["size"] = {"w_um": round(bb[2] - bb[0], 2), "h_um": round(bb[3] - bb[1], 2), "area_um2": round((bb[2] - bb[0]) * (bb[3] - bb[1]), 1)}
    W, top, files = eng.extract_run(rc=a.rc != "off", pex=True)
    for k, f in files.items():
        shutil.copy(f, os.path.join(out, "signoff", f"extracted_{k}.spice"))
    so["clean"] = so["drc_magic"]["count"] == 0 and so["drc_klayout"]["count"] == 0 and "match" in str(so["lvs"].get("result", "")).lower() and not so["shorts"]
    print(f"Magic DRC {so['drc_magic']['count']}, KLayout DRC {so['drc_klayout']['count']}, LVS {so['lvs'].get('result')}, shorts {len(so['shorts'])}, "
          f"{so['size']['w_um']} x {so['size']['h_um']} um, {time.time() - t0:.0f} s")
    sim = PS.post_route(name, os.path.join(out, "signoff", "extracted_pex.spice"), os.path.join(out, "sim"), D=d)
    if sim and "rc" in files:
        sim = PS.add_view(sim, name, "rc", os.path.join(out, "signoff", "extracted_rc.spice"), os.path.join(out, "sim"), quick=a.rc == "quick")
    if sim:
        so["postsim"] = sim
        so["rules_post_route"] = PS.rules(sim)
        print("\n".join(PS.table(sim)))
        for r in so["rules_post_route"]:
            print(f"  {r['id']} {r['status']}")
    json.dump(so, open(os.path.join(out, "signoff", "signoff.json"), "w"), indent=1, default=str)
    json.dump(st.s, open(os.path.join(out, "signoff", "layout_state.json"), "w"))
    try:
        eng.render_gds(os.path.join(out, "signoff", f"{name}.png"), "all", maxpx=2400)
        gds, _, _ = eng.write_gds("all")
        shutil.copy(gds, os.path.join(out, "signoff", f"{name}.gds"))
    except Exception as e:
        print("render:", e)
    print("wrote", os.path.join(out, "signoff", "signoff.json"))


if __name__ == "__main__":
    main()
