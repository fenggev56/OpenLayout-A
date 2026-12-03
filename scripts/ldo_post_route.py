#!/usr/bin/env python3
"""Parasitic extraction and post-route simulation of every finished LDO layout, whoever drew it, with ONE recipe.

  source env.sh; $OLA_PY scripts/ldo_post_route.py [--jobs 12] [--only <text>] [--list]
  $OLA_PY scripts/ldo_post_route.py --one <id>          (one layout; what the main call starts per layout)

Layouts taken:
  * OpenLayout-A runs  runs/ldo_*/<stamp>  whose sign-off is clean (Magic DRC 0, KLayout DRC 0, LVS match): the layout is
    the one
    the run signed off, <run>/signoff/<design>.mag with its device cells - nothing of the run folder is changed
  * the layouts of the two Claude flows  ../claude_results/{non-skills,skills-baseline}/ldo/<design>/<design>.mag

Per layout: Magic extraction with the engine's recipe (ola.engine.magic_extract: flat, all capacitors, `extresist simplify
off` on every net), netgen LVS of the extracted netlist, and the LDO bench of the evaluation set
(eval_set/tools/ldo_testbench/bench.py) on the schematic, the C netlist and the R+C netlist. Reference data (test conditions,
reference performance) is read here and in ola/postsim.py only; no agent sees it.

Output: results/debug/ldo_post_route/layouts/<design>/<id>/{extracted_*.spice, result.json, layout.png, sim/}; the page is
written by scripts/ldo_post_route_report.py."""
import argparse, glob, json, os, re, shutil, subprocess, sys, time
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
from ola import config as C

OUT = os.path.join(ROOT, "results", "debug", "ldo_post_route")
OTHER = os.path.join(os.path.dirname(ROOT), "claude_results")
WORK = os.path.join(C.RUNS_DIR, "_scripted", "ldo_post_route")
DESIGNS = ("ldo_leung2004", "ldo_rinconmora1998", "ldo_yan2008")
FLOWS = {"non-skills": "Claude (scripted flow, no skills)", "skills-baseline": "Claude (scripted flow, skills baseline)"}


def drawn_by(model, thinking):
    m = (model or "").lower()
    if "qwen" in m:
        return "Qwen" + m.split("qwen")[1].split("-nothink")[0].replace("-9b", "-9B") + (" (thinking on)" if thinking else " (thinking off)")
    if "deepseek" in m:
        return "DeepSeek (thinking on)" if thinking else "DeepSeek (thinking off)"
    return model or "?"


def layouts():
    """Every finished LDO layout: [{id, design, by, kind, source, ...}], and the runs left out with the reason."""
    L, left = [], []
    for d in DESIGNS:
        for rd in sorted(glob.glob(os.path.join(C.RUNS_DIR, d, "*"))):
            rp = os.path.join(rd, "run_record.json")
            stamp = os.path.basename(rd)
            if not os.path.exists(rp):
                continue
            try:
                rec = json.load(open(rp))
            except Exception:
                left.append({"design": d, "run": stamp, "why": "the record cannot be read"})
                continue
            so = rec.get("signoff") or {}
            cfg = rec.get("config") or {}
            try:
                cfg = {**json.load(open(os.path.join(rd, "config.json"))), **cfg}
            except Exception:
                pass
            by = drawn_by(rec.get("model"), cfg.get("thinking"))
            dm, dk = (so.get("drc_magic") or {}).get("count"), (so.get("drc_klayout") or {}).get("count")
            lv = (so.get("lvs") or {}).get("result")
            if dm is None and lv is None:
                left.append({"design": d, "run": stamp, "by": by, "why": "the run did not reach a sign-off"})
                continue
            if dm or dk or not (so.get("lvs") or {}).get("match") or not os.path.exists(os.path.join(rd, "signoff", "layout_state.json")):
                left.append({"design": d, "run": stamp, "by": by, "why": f"not clean: Magic DRC {dm}, KLayout DRC {dk}, LVS {lv}"})
                continue
            m = so.get("metrics") or {}
            fp = m.get("floorplan") or {}
            L.append({"id": f"{d}__ola_{stamp}", "design": d, "by": by, "kind": "openlayout", "source": os.path.relpath(rd, ROOT), "stamp": stamp,
                      "model": rec.get("model"), "thinking": bool(cfg.get("thinking")), "model_free": bool(cfg.get("model_free_fallback") or cfg.get("strategies")),
                      "tokens": (rec.get("stats") or {}).get("tokens_total"), "wall_clock_s": rec.get("wall_clock_s"),
                      "resumed_from": (rec.get("resumed_from") or {}).get("run_dir") if isinstance(rec.get("resumed_from"), dict) else None,
                      "run_had_postsim": "views" in (so.get("postsim") or {}), "area_um2": fp.get("area_um2") or fp.get("bbox_area_um2")})
        for flow, by in FLOWS.items():
            mag = os.path.join(OTHER, flow, "ldo", d, d + ".mag")
            if os.path.exists(mag):
                res = {}
                try:
                    res = json.load(open(os.path.join(os.path.dirname(mag), "result.json")))
                except Exception:
                    pass
                L.append({"id": f"{d}__claude_{flow}", "design": d, "by": by, "kind": "claude", "source": os.path.relpath(os.path.dirname(mag), os.path.dirname(ROOT)),
                          "stamp": time.strftime("%Y%m%d_%H%M%S", time.localtime(os.path.getmtime(mag))), "flow": flow,
                          "area_um2": res.get("area_um2"), "own_drc": [res.get("drc_magic"), res.get("klayout_drc")], "own_lvs": res.get("lvs")})
    return L, left


def netgen(lay, sch, top, wd):
    rpt = os.path.join(wd, "lvs.txt")
    r = subprocess.run(["netgen", "-batch", "lvs", f"{lay} {top}", f"{sch} {top}", C.NETGEN_SETUP, rpt], cwd=wd, capture_output=True, text=True,
                       stdin=subprocess.DEVNULL)
    txt = (open(rpt).read() if os.path.exists(rpt) else "") + r.stdout
    res = re.findall(r"(Circuits match uniquely\.|Netlists do not match\.|Netlists match[^\n]*|Top level cell failed pin matching\.)", txt)
    result = res[-1] if res else "LVS ERROR (no result from netgen)"
    if any("failed pin matching" in x for x in res):
        result = "Top level cell failed pin matching."
    elif any("do not match" in x for x in res):
        result = "Netlists do not match."
    return result


def outline(W, top):
    """Width, height of the cell `top` (um), measured by Magic on the .mag in W: the same measure for every flow."""
    from ola.flow import maglib
    _, log = maglib.run_magic(f"load {top}\nselect top cell\nbox", W, "outline")
    m = re.search(r"microns:\s*([-\d.]+)\s*x\s*([-\d.]+)", log)
    return [round(float(m.group(1)), 3), round(float(m.group(2)), 3)] if m else None


def netlist_numbers(f):
    """What a netlist holds: devices, capacitors with their sum, resistors."""
    n = {"devices": 0, "capacitors": 0, "C_total_fF": 0.0, "resistors": 0}
    unit = {"f": 1.0, "p": 1e3, "a": 1e-3, "n": 1e6, "u": 1e9}
    for l in open(f):
        t = l.split()
        if not t:
            continue
        k = t[0][0].upper()
        if k == "X" or k == "M":
            n["devices"] += 1
        elif k == "R":
            n["resistors"] += 1
        elif k == "C" and len(t) >= 4:
            n["capacitors"] += 1
            m = re.match(r"([-+0-9.eE]+)([a-zA-Z]?)", t[3])
            if m:
                try:
                    v = float(m.group(1))
                    n["C_total_fF"] += v * unit.get(m.group(2).lower(), 1e15 if not m.group(2) else 1.0)
                except ValueError:
                    pass
    n["C_total_fF"] = round(n["C_total_fF"], 2)
    return n


def same_devices(a, b):
    """True when two netlists hold the same devices and the same capacitors (any order; Magic numbers the capacitors in an order
    that changes from run to run, so a capacitor counts by its two nodes and its value)."""
    def key(f):
        out = []
        for l in open(f):
            t = l.split()
            if t and t[0][0].upper() == "C" and len(t) >= 4:
                out.append("C " + " ".join(sorted(t[1:3])) + " " + t[3])
            elif t and t[0][0].upper() in ("X", "M"):
                out.append(" ".join(t))
        return sorted(out)
    try:
        return key(a) == key(b)
    except Exception:
        return None


def one(lid):
    from ola import postsim as PS, engine as E, debug as DBG
    L = {x["id"]: x for x in layouts()[0]}[lid]
    d = L["design"]
    od = os.path.join(OUT, "layouts", d, lid.split("__")[1])
    wd = os.path.join(WORK, lid)
    shutil.rmtree(wd, ignore_errors=True)
    os.makedirs(wd)
    os.makedirs(od, exist_ok=True)
    out = dict(L, started=time.strftime("%Y-%m-%d %H:%M:%S"))
    t0 = time.time()
    if L["kind"] == "openlayout":
        rd = os.path.join(ROOT, L["source"])
        so = os.path.join(rd, "signoff")
        W = os.path.join(wd, "extract")
        os.makedirs(W)
        # the layout the run signed off: its own .mag (a rebuild from layout_state.json with today's engine does not give the
        # layouts of before 2026-11-30 again) and the device cells it uses, from the run's work folder
        shutil.copy(os.path.join(so, d + ".mag"), os.path.join(W, d + ".mag"))
        cells = sorted({l.split()[1] for l in open(os.path.join(so, d + ".mag")) if l.startswith("use ")})
        for c in cells:
            found = sorted(glob.glob(os.path.join(rd, "work", "*", c + ".mag")), key=os.path.getmtime)
            if not found:
                raise RuntimeError(f"the run folder has no layout of the device cell {c}")
            shutil.copy(found[-1], os.path.join(W, c + ".mag"))
        out["device_cells"] = len(cells)
        files, out["rc_error"], _ = E.magic_extract(W, d, rc=True, pex=True)
        out["lvs"] = netgen(files["lvs"], os.path.join(so, "schematic_lvs.spice"), d, W)
        out["lvs_against"] = "the run's schematic_lvs.spice"
        st = json.load(open(os.path.join(so, "layout_state.json")))
        out["generation"] = st.get("gen")
        fp = ((json.load(open(os.path.join(rd, "run_record.json"))).get("signoff") or {}).get("metrics") or {}).get("floorplan") or {}
        out["bbox_um"] = fp.get("bbox_um") or fp.get("bbox")
        old = os.path.join(so, "extracted_pex.spice")
        out["C_netlist_same_as_the_runs_own"] = same_devices(files["pex"], old) if os.path.exists(old) else None
        png = os.path.join(rd, "signoff", d + ".png")
    else:
        src = os.path.join(os.path.dirname(ROOT), L["source"])
        W = os.path.join(wd, "extract")
        os.makedirs(W)
        shutil.copy(os.path.join(src, d + ".mag"), os.path.join(W, d + ".mag"))
        files, out["rc_error"], _ = E.magic_extract(W, d, rc=True, pex=True)
        out["lvs"] = netgen(files["lvs"], os.path.join(src, "schematic_lvs.spice"), d, W)
        out["lvs_against"] = "the flow's own schematic_lvs.spice (the schematic plus its layout dummies)"
        try:
            bb = json.load(open(os.path.join(OTHER, L["flow"], "summary.json")))
            bb = next(r["bbox_um"] for r in bb if r["design"] == d)
            out["bbox_um"] = [round(bb[2] - bb[0], 3), round(bb[3] - bb[1], 3)]
        except Exception:
            pass
        png = os.path.join(src, d + ".png")
    try:
        own = out.get("bbox_um")
        out["bbox_um"] = outline(W, d) or own
        out["area_um2"] = round(out["bbox_um"][0] * out["bbox_um"][1], 1)
    except Exception as e:
        out["outline_error"] = repr(e)[:200]
    out["extract_s"] = round(time.time() - t0, 1)
    views = {}
    for k, f in files.items():
        shutil.copy(f, os.path.join(od, f"extracted_{k}.spice"))
        out.setdefault("netlists", {})[k] = netlist_numbers(f)
        if k in ("pex", "rc"):
            views[k] = os.path.join(od, f"extracted_{k}.spice")
    if os.path.exists(png):
        shutil.copy(png, os.path.join(od, "layout.png"))
    json.dump(out, open(os.path.join(od, "result.json"), "w"), indent=1, default=str)
    design = json.load(open(os.path.join(C.DESIGNS_DIR, d, "design.json")))
    design["_dir"] = os.path.join(C.DESIGNS_DIR, d)
    t1 = time.time()
    if out["lvs"] == "Circuits match uniquely.":
        res = PS.simulate(design, views, os.path.join(od, "sim"))
    else:
        res = {"error": "not simulated: the extracted netlist does not match the schematic"}
    out["views"] = res
    out["sim_s"] = round(time.time() - t1, 1)
    out["finished"] = time.strftime("%Y-%m-%d %H:%M:%S")
    json.dump(out, open(os.path.join(od, "result.json"), "w"), indent=1, default=str)
    shutil.rmtree(wd, ignore_errors=True)
    return out


def schematic(d):
    """The schematic of a design on the bench: once per design."""
    from ola import postsim as PS
    od = os.path.join(OUT, "layouts", d, "schematic")
    f = os.path.join(od, "result.json")
    if os.path.exists(f):
        return
    os.makedirs(od, exist_ok=True)
    design = json.load(open(os.path.join(C.DESIGNS_DIR, d, "design.json")))
    design["_dir"] = os.path.join(C.DESIGNS_DIR, d)
    res = PS.simulate(design, {"sch": os.path.join(C.DESIGNS_DIR, d, "schematic.spice")}, os.path.join(od, "sim"))
    json.dump({"design": d, "views": res}, open(f, "w"), indent=1, default=str)


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--jobs", type=int, default=12)
    ap.add_argument("--only", default="")
    ap.add_argument("--one")
    ap.add_argument("--schematic")
    ap.add_argument("--list", action="store_true")
    ap.add_argument("--again", action="store_true", help="also the layouts that have a finished result")
    a = ap.parse_args()
    if a.one:
        r = one(a.one)
        print(a.one, "LVS", r["lvs"], "| views", {k: ("error: " + v["error"][:80] if "error" in v else "ok") for k, v in r["views"].items()} if "error" not in r["views"] else r["views"],
              f"| {r['extract_s']} s + {r['sim_s']} s", flush=True)
        sys.exit(0)
    if a.schematic:
        schematic(a.schematic)
        sys.exit(0)
    L, left = layouts()
    os.makedirs(OUT, exist_ok=True)
    json.dump({"layouts": L, "left_out": left}, open(os.path.join(OUT, "layouts.json"), "w"), indent=1, default=str)
    if a.list:
        for x in L:
            print(x["id"], "|", x["by"], "|", x["source"])
        print(len(L), "layouts;", len(left), "runs left out")
        sys.exit(0)
    from concurrent.futures import ThreadPoolExecutor
    todo = []
    for x in L:
        if a.only and a.only not in x["id"]:
            continue
        f = os.path.join(OUT, "layouts", x["design"], x["id"].split("__")[1], "result.json")
        if not a.again and os.path.exists(f) and "finished" in json.load(open(f)):
            continue
        todo.append(x["id"])
    os.makedirs(os.path.join(OUT, "logs"), exist_ok=True)
    print(len(todo), "layouts to do,", a.jobs, "at a time", flush=True)

    def start(cmd, log):
        t0 = time.time()
        with open(log, "w") as fh:
            r = subprocess.run([sys.executable, "-u", os.path.abspath(__file__)] + cmd, stdout=fh, stderr=subprocess.STDOUT, stdin=subprocess.DEVNULL, cwd=ROOT)
        last = (open(log).read().strip().splitlines() or [""])[-1]
        print(f"[{time.strftime('%H:%M:%S')}] {' '.join(cmd)} exit {r.returncode} ({round(time.time() - t0)} s) {last[:200]}", flush=True)
    with ThreadPoolExecutor(a.jobs) as ex:
        fs = [ex.submit(start, ["--schematic", d], os.path.join(OUT, "logs", f"{d}__schematic.log")) for d in DESIGNS]
        fs += [ex.submit(start, ["--one", i], os.path.join(OUT, "logs", i + ".log")) for i in todo]
        for f in fs:
            f.result()
    print("ALL DONE", flush=True)
