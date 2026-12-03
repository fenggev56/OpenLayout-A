"""The benchmark's placement scorer (Test_data/layout_eval) as a programmatic check of matching, protection (dummies, guard
rings), symmetry and separation, for the reviewer agent and for evaluation.

Only the scorer's CODE is run (score.py: it reduces a GDS to a placement and computes its metrics). What must match, which
pairs are symmetric and which nets are critical is told to it in a spec built here from the design's own notes and from the
labels given from outside (constraints.py). The benchmark's own specs, reference placements and results are never read, and the
scorer's automatic spec lookup is bypassed by always passing --spec.
"""
import json, os, re, subprocess, sys

from . import config as C

LE = os.path.join(C.TEST_DATA, "layout_eval")
strip = lambda n: n[1:] if n[:1] in "Xx" else n


def available():
    return os.path.exists(os.path.join(LE, "score.py"))


def spec(D):
    """The scorer's constraints from a Design: matched groups (designer's notes and outside labels), mirror pairs, net classes,
    the devices a label asks to shield."""
    groups = []
    for ds in [m["devices"] for m in D.notes.get("matching", [])] + [g["devices"] for g in D.notes.get("outside_groups", []) if g.get("match")]:
        g = sorted({strip(x) for x in ds if x in D.devices})
        if len(g) >= 2 and len({D.devices["X" + x if "X" + x in D.devices else x]["type"] for x in g}) == 1:
            groups.append(g)
    merged = []
    for g in sorted(groups, key=len, reverse=True):         # a pair inside a larger group is the larger group
        if not any(set(g) <= set(m) for m in merged):
            merged.append(g)
    cls = {"critical": [], "clock": [], "bias": [], "supply": []}
    for n, r in D.nets.items():
        t = D.net_type(n)
        cls["critical" if r.get("sensitive") else t if t in cls else "signal"].append(n) if (r.get("sensitive") or t in cls) else None
    # mirror pairs about one common axis make sense inside a cell or a block; a whole hierarchical design has no single axis
    whole = D.d.get("level") == "pll"
    sp = {"matched": merged, "symmetry": {"pairs": [] if whole else [g for g in merged if len(g) == 2], "self": []}, "nets": {k: v for k, v in cls.items() if v},
          "_source": "labels of this design: its notes and the labels given from outside (ola/layout_eval.py)"}
    sens = sorted({strip(x) for g in D.notes.get("outside_groups", []) if g.get("shield") for x in g["devices"]})
    if sens:
        sp["sensitive"] = sens
    return sp


def score(gds, top, schematic, sp, out, timeout=1800):
    """Run the scorer on a GDS. -> {"overall", "groups", "matching", "protection", ...} or {"error"}."""
    os.makedirs(out, exist_ok=True)
    spf = os.path.join(out, "spec.json")
    json.dump(sp, open(spf, "w"), indent=1)
    sch = os.path.join(out, "schematic_scoring.spice")       # our dummies carry the DUM tag the scorer recognises
    open(sch, "w").write("\n".join(re.sub(r"^X([RCQ]?)D_", r"X\1DUM_", l) for l in open(schematic).read().splitlines()) + "\n")
    try:
        r = subprocess.run([sys.executable, os.path.join(LE, "score.py"), "--gds", gds, "--top", top, "--schematic", sch, "--spec", spf, "-o", out],
                           capture_output=True, text=True, cwd=LE, timeout=timeout, stdin=subprocess.DEVNULL)
    except subprocess.TimeoutExpired:
        return {"error": f"the scorer did not finish in {timeout} s"}
    ev = os.path.join(out, "eval.json")
    big = os.path.join(out, "_extract", "extract.lvsdb")
    if os.path.exists(big):
        os.remove(big)
    if r.returncode or not os.path.exists(ev):
        return {"error": (r.stdout + r.stderr)[-500:]}
    e = json.load(open(ev))
    m = e["metrics"]
    val = lambda k: {"score": m[k].get("score"), "value": m[k].get("value"), "unit": m[k].get("unit")} if k in m else None
    mg = sorted((m.get("1_matching", {}).get("detail", {}).get("groups") or []), key=lambda g: g.get("score", 100))
    pd = m.get("2_protection", {}).get("detail", {})
    return {"overall": e.get("overall"), "groups": e.get("groups"), "extraction": e.get("source", "").rsplit("(", 1)[-1].rstrip(")"),
            "matching": {"score": (val("1_matching") or {}).get("score"), "matched_groups": len(mg),
                         "worst_groups": [{k: g.get(k) for k in ("group", "score", "centroid_offset_um", "gradient", "environment")} for g in mg[:6]]},
            "protection": {"score": (val("2_protection") or {}).get("score"), **{k: (v if not isinstance(v, (list, dict)) else (v if len(str(v)) < 300 else str(v)[:300])) for k, v in pd.items()}},
            "symmetry": val("6_symmetry"), "sensitive_noisy_separation": val("13_separation") or next((val(k) for k in m if k.startswith("13_")), None),
            "orientation": next((val(k) for k in m if k.startswith("16_")), None), "wells": next((val(k) for k in m if k.startswith("17_")), None)}
