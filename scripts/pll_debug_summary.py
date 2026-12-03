#!/usr/bin/env python3
"""Table of where the post-layout frequency loss of every PLL layout comes from -> results/PLL_postroute_debug.md, .json

  $OLA_PY scripts/pll_debug_summary.py [<run> ...]

Reads, per run: signoff/pex_debug/pex_debug.json (scripts/pll_pex_debug.py), the extracted netlist (dummies that load a net),
and the repaired layout in runs/_resignoff/<design>/<run name>/ (scripts/pll_resignoff.py) when there is one.
"""
import collections, json, os, sys
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
from ola import config as C, pllsim as PS

RUNS = ["pll_schober2016/20261126_014940", "pll_schober2016/20261126_065851", "pll_schober2016/20261126_064208",
        "pll_shi2007/20261125_231318", "pll_shi2007/20261125_230829", "pll_williams2004/20261125_231318", "pll_williams2004/20261125_230829"]


def one(run):
    run = os.path.join(C.RUNS_DIR, run) if not os.path.isabs(run) and not os.path.exists(run) else os.path.abspath(run)
    rec = json.load(open(os.path.join(run, "run_record.json")))
    name = rec["design"]
    model = (rec.get("llm") or {}).get("model") or rec.get("model") or json.load(open(os.path.join(run, "config.json"))).get("model", "?")
    tb = PS.testbench({"name": name})
    D = json.load(open(os.path.join(C.DESIGNS_DIR, name, "design.json")))
    held = {x["pin"] for x in tb["sources"]} | {c["pin"] for c in tb["control"]} | set(tb["ground"]) | {"VSUBS", "0"}
    held |= {n for n, r in D["nets"].items() if r.get("type") in ("supply", "bias")}
    add = PS.added_devices(os.path.join(C.DESIGNS_DIR, name, "schematic.spice"), os.path.join(run, "signoff", "extracted_pex.spice"), held)
    live = collections.Counter(n for a in add for n in a["loads"])
    out = {"design": name, "model": model, "run": os.path.relpath(run, ROOT), "dummies": len(add), "dummies_that_load_a_net": sum(1 for a in add if a["loads"]),
           "nets_loaded": dict(live)}
    f = os.path.join(run, "signoff", "pex_debug", "pex_debug.json")
    if os.path.exists(f):
        d = json.load(open(f))
        out["f_MHz"] = {k: (round(v / 1e6, 1) if v else None) for k, v in d["f_out_Hz"].items()}
        out["oscillator_block"] = d["oscillator_block"]
        st = [n for n in d["nets"] if n["stage_output"]]
        out["stage_outputs_wire_fF"] = [min(n["wire_fF"] for n in st), max(n["wire_fF"] for n in st)] if st else None
        out["stage_outputs_device_fF"] = [min(n["device_fF"] for n in st), max(n["device_fF"] for n in st)] if st and st[0].get("device_fF") else None
    r = os.path.join(C.RUNS_DIR, "_resignoff", name, os.path.basename(run), "signoff", "signoff.json")
    if os.path.exists(r):
        so = json.load(open(r))
        v = so["postsim"]["views"]
        out["repaired"] = {"folder": os.path.relpath(os.path.dirname(os.path.dirname(r)), ROOT),
                           "magic_drc": so["drc_magic"]["count"], "klayout_drc": so["drc_klayout"]["count"], "lvs": so["lvs"].get("result"),
                           "size": so["size"], "f_MHz": {k: (round(x["f_out_Hz"] / 1e6, 1) if x.get("f_out_Hz") else None) for k, x in v.items()},
                           "note": {k: x.get("note") or x.get("error") for k, x in v.items() if x.get("note") or x.get("error")},
                           "i_supply_mA": {k: {a: round(b * 1e3, 3) for a, b in x.items() if a.startswith("i_")} for k, x in v.items()},
                           "devices_only_change_pct": (so["postsim"].get("breakdown") or {}).get("change_pct_vs_schematic", {}).get("devices_only"),
                           "dummies_that_load_a_net": len((so["postsim"].get("breakdown") or {}).get("added_devices_that_load_a_net") or []),
                           "rules": {x["id"]: x["status"] for x in so.get("rules_post_route", [])}}
    return out


def main():
    rows = [one(r) for r in (sys.argv[1:] or RUNS)]
    pc = lambda f, ref: "-" if not (f and ref) else f"{(f / ref - 1) * 100:+.0f} %"
    L = ["# Where the post-layout frequency loss of the PLL layouts comes from", "",
         "Output frequency at the lock control voltage (open-loop bench of `ola/pllsim.py`), MHz. Every column is one netlist under the "
         "same bench; the percentage is the change against the schematic with drain / source areas. "
         "Made by `scripts/pll_pex_debug.py`, `scripts/pll_resignoff.py` and `scripts/pll_debug_summary.py`.", "",
         "## The layouts as the runs made them", "",
         "| Design | Model | Run | Schematic, no areas | Schematic with areas | Extracted devices, no wire C | The same without the live dummies | Wire C, without the live dummies | Full extracted (C) | Live dummies (nets) |",
         "|---|---|---|---|---|---|---|---|---|---|"]
    for r in rows:
        f = r.get("f_MHz") or {}
        ref = f.get("sch_areas")
        cell = lambda k: "-" if not f.get(k) else f"{f[k]} ({pc(f[k], ref)})"
        nets = ", ".join(f"{n} x{k}" for n, k in sorted(r["nets_loaded"].items()))
        L.append(f"| {r['design']} | {r['model']} | `{r['run']}` | {f.get('sch', '-')} | {ref or '-'} | {cell('dev_only')} | {cell('dev_no_added')} | "
                 f"{cell('full_no_added')} | {cell('full')} | {r['dummies_that_load_a_net']} ({nets}) |")
    L += ["", "## Wire capacitance on the oscillator's stage outputs", "",
          "| Design | Model | Run | Wire C per stage output (fF) | Device C per stage output (fF, rule RT-18's estimate) | Oscillator wire C halved | Quartered |",
          "|---|---|---|---|---|---|---|"]
    for r in rows:
        f = r.get("f_MHz") or {}
        ref = f.get("sch_areas")
        rng = lambda v: "-" if not v else f"{v[0]:.0f} .. {v[1]:.0f}"
        cell = lambda k: "not run" if not f.get(k) else f"{f[k]} ({pc(f[k], ref)})"
        L.append(f"| {r['design']} | {r['model']} | `{os.path.basename(r['run'])}` | {rng(r.get('stage_outputs_wire_fF'))} | "
                 f"{rng(r.get('stage_outputs_device_fF'))} | {cell('osc_wire_x0.5')} | {cell('osc_wire_x0.25')} |")
    L += ["", "## The same layouts with the capacitor dummies repaired (no model call, same placement and wires)", "",
          "| Design | Model | Folder | Magic / KLayout DRC | LVS | Schematic | Extracted C | Extracted R+C | Extracted devices alone | Live dummies | PS-01 / PS-04 |",
          "|---|---|---|---|---|---|---|---|---|---|---|"]
    for r in rows:
        x = r.get("repaired")
        if not x:
            continue
        f = x["f_MHz"]
        ref = f.get("sch")
        cell = lambda k: (x["note"].get(k, "-")[:60] if not f.get(k) else f"{f[k]} ({pc(f[k], ref)})" + (" *" if x["note"].get(k) else ""))
        L.append(f"| {r['design']} | {r['model']} | `{x['folder']}` | {x['magic_drc']} / {x['klayout_drc']} | {x['lvs']} | {ref} | {cell('pex')} | {cell('rc')} | "
                 f"{x['devices_only_change_pct']} % | {x['dummies_that_load_a_net']} | {x['rules'].get('PS-01', '-')} / {x['rules'].get('PS-04', '-')} |")
    if any(x.get("note") and (r["repaired"]["f_MHz"].get(k)) for r in rows if r.get("repaired") for k, x in [("rc", {"note": r["repaired"]["note"].get("rc")})]):
        L += ["", "\\* started from zero with a supply ramp: from the DC operating point the simulator found, this netlist did not oscillate."]
    os.makedirs(os.path.join(ROOT, "results"), exist_ok=True)
    open(os.path.join(ROOT, "results", "PLL_postroute_debug.md"), "w").write("\n".join(L) + "\n")
    json.dump(rows, open(os.path.join(ROOT, "results", "pll_postroute_debug.json"), "w"), indent=1)
    print("\n".join(L))


if __name__ == "__main__":
    main()
