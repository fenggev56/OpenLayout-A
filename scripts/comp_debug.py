#!/usr/bin/env python3
"""Why the StrongARM comparator fails after layout: the extracted netlist is simulated again with single causes removed.

  $OLA_PY scripts/comp_debug.py <run folder of a comp_strongarm run> [--out runs/_triage/comp_strongarm/<tag>]

Variants of <run>/signoff/extracted_pex.spice (same testbench as the sign-off simulation, ola/postsim.py):
  as_is              the extracted netlist
  no_wire_C          all parasitic capacitors removed (devices and dummies as extracted)
  no_dummies         dummy transistors removed (gate tied off), capacitors kept
  devices_only       no capacitors, no dummies: the schematic with the layout's own diffusion areas
  dummies_balanced   only the dummies that one side of a matched pair has and the other side has not are removed
  C_balanced         the capacitors of each matched pair of nets made equal (to ground and to every other net), dummies kept
  both_balanced      dummies_balanced + C_balanced
"""
import argparse, collections, json, os, re, sys
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
from ola import config as C, postsim as PS

PAIRS = [("XP", "XN"), ("P", "Q"), ("INP", "INN"), ("OUTP", "OUTN")]
MIRROR = {a: b for a, b in PAIRS} | {b: a for a, b in PAIRS}


def parse(path):
    head, dev, cap, tail = [], [], [], []
    for l in open(path).read().splitlines():
        t = l.split()
        if t and re.match(r"^[XM]\d", t[0], re.I):
            dev.append(t)
        elif t and t[0][0] in "Cc" and len(t) >= 4:
            cap.append([t[0], t[1], t[2], float(t[3].lower().replace("ff", "e-15").replace("f", "e-15")) if not re.match(r"^[\d.eE+-]+$", t[3]) else float(t[3])])
        elif dev or cap:
            tail.append(l)
        else:
            head.append(l)
    return head, dev, cap, tail


def is_dummy(t):
    d, g, s, b, model = t[1], t[2], t[3], t[4], t[5]
    return (g == "VSS" and "nfet" in model) or (g == "VDD" and "pfet" in model)


def dummy_load(dev):
    """{net: Counter of (model, w) dummy diffusions on that net}."""
    out = collections.defaultdict(collections.Counter)
    for t in dev:
        if is_dummy(t):
            w = next(x for x in t if x.lower().startswith("w="))
            for n in {t[1], t[3]} - {"VSS", "VDD"}:
                out[n][(t[5].split("__")[-1], w)] += 1
    return out


def balanced_dummies(dev):
    """Drop, per matched pair, the dummies one side has in excess of the other."""
    load, drop = dummy_load(dev), set()
    for a, b in PAIRS:
        for key in set(load[a]) | set(load[b]):
            for hi, lo in ((a, b), (b, a)):
                extra = load[hi][key] - load[lo][key]
                for i, t in enumerate(dev):
                    if extra <= 0:
                        break
                    w = next(x for x in t if x.lower().startswith("w="))
                    if i not in drop and is_dummy(t) and hi in (t[1], t[3]) and (t[5].split("__")[-1], w) == key:
                        drop.add(i)
                        extra -= 1
    return [t for i, t in enumerate(dev) if i not in drop], [" ".join(dev[i][:6]) for i in sorted(drop)]


def balanced_caps(cap, pairs=None):
    """Every capacitor of a pair net gets the mean of itself and its mirror image (net names swapped within each pair)."""
    MIRROR = {a: b for a, b in (pairs or PAIRS)} | {b: a for a, b in (pairs or PAIRS)}
    val = collections.defaultdict(float)
    for _, a, b, v in cap:
        val[frozenset((a, b))] += v
    out, seen = [], set()
    for k in list(val):
        if k in seen or len(k) < 2:
            continue
        a, b = tuple(k)
        km = frozenset((MIRROR.get(a, a), MIRROR.get(b, b)))
        m = (val[k] + val.get(km, 0.0)) / 2 if km != k else val[k]
        for kk in {k, km}:
            if len(kk) == 2:
                x, y = tuple(kk)
                out.append([f"Cb{len(out)}", x, y, m])
                seen.add(kk)
    return out


def write(path, head, dev, cap, tail):
    open(path, "w").write("\n".join(head + [" ".join(t) for t in dev] + [f"{n} {a} {b} {v:.6g}" for n, a, b, v in cap] + tail) + "\n")
    return path


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("run")
    ap.add_argument("--out", default=None)
    ap.add_argument("--netlist", default="extracted_pex.spice")
    ap.add_argument("--quick", action="store_true", help="only the variants that separate the causes")
    a = ap.parse_args()
    rec = json.load(open(os.path.join(a.run, "run_record.json")))
    design = json.load(open(os.path.join(C.DESIGNS_DIR, rec["design"], "design.json")))
    out = a.out or os.path.join(C.RUNS_DIR, "_triage", rec["design"], os.path.basename(os.path.abspath(a.run)))
    os.makedirs(out, exist_ok=True)
    head, dev, cap, tail = parse(os.path.join(a.run, "signoff", a.netlist))
    real = [t for t in dev if not is_dummy(t)]
    bal, dropped = balanced_dummies(dev)
    V = {"as_is": (dev, cap), "no_wire_C": (dev, []), "no_dummies": (real, cap), "devices_only": (real, []),
         "dummies_balanced": (bal, cap), "C_balanced": (dev, balanced_caps(cap)), "both_balanced": (bal, balanced_caps(cap))}
    for x, y in PAIRS:                                        # one pair of nets at a time, with the dummies already balanced
        V[f"bal_dummies+C_{x}_{y}"] = (bal, balanced_caps(cap, [(x, y)]))
    def only(cap_, keys):                                     # equalise just the named capacitors (and their mirror images)
        val = collections.defaultdict(float)
        for _, x, y, v in cap_:
            val[frozenset((x, y))] += v
        for k1, k2 in keys:
            m_ = (val[frozenset(k1)] + val[frozenset(k2)]) / 2
            val[frozenset(k1)] = val[frozenset(k2)] = m_
        return [[f"Co{i}", *sorted(k), v] for i, (k, v) in enumerate(val.items()) if len(k) == 2]
    V["bal_dummies+only_CLK_to_XP_XN"] = (bal, only(cap, [(("CLK", "XN"), ("CLK", "XP"))]))
    V["bal_dummies+only_PQ_to_XP_XN"] = (bal, only(cap, [(("Q", "XP"), ("P", "XN")), (("P", "XP"), ("Q", "XN"))]))
    V["bal_dummies+only_supply_to_XP_XN"] = (bal, only(cap, [(("VSS", "XP"), ("VSS", "XN")), (("VDD", "XP"), ("VDD", "XN"))]))
    if getattr(a, "quick", False):
        V = {k: v for k, v in V.items() if k in ("as_is", "devices_only", "dummies_balanced", "C_balanced", "both_balanced", "bal_dummies+C_XP_XN", "bal_dummies+C_P_Q") or "only_" in k}
    V["bal_dummies+C_except_P_Q"] = (bal, balanced_caps(cap, [p_ for p_ in PAIRS if p_ != ("P", "Q")]))
    V["bal_dummies+C_except_XP_XN"] = (bal, balanced_caps(cap, [p_ for p_ in PAIRS if p_ != ("XP", "XN")]))
    views = {k: write(os.path.join(out, k + ".spice"), head, d, c, tail) for k, (d, c) in V.items()}
    views = {"sch": os.path.join(C.DESIGNS_DIR, rec["design"], "schematic.spice"), **views}
    res = PS.simulate(design, views, os.path.join(out, "sim"))
    load = dummy_load(dev)
    capsum = collections.defaultdict(float)
    for _, x, y, v in cap:
        capsum[x] += v
        capsum[y] += v
    val = collections.defaultdict(float)
    for _, x, y, v in cap:
        val[frozenset((x, y))] += v
    asym = []
    for k, v in val.items():
        if len(k) == 2:
            x, y = tuple(k)
            km = frozenset((MIRROR.get(x, x), MIRROR.get(y, y)))
            if km != k and (v - val.get(km, 0.0)) > 0:
                asym.append((round((v - val.get(km, 0.0)) * 1e15, 3), "~".join(sorted(k)), round(v * 1e15, 3), "~".join(sorted(km)), round(val.get(km, 0.0) * 1e15, 3)))
    asym.sort(reverse=True)
    rep = {"run": a.run, "model": rec.get("model"), "devices": len(real), "dummies": len(dev) - len(real),
           "dummy_diffusions_on_pair_nets": {f"{x}/{y}": {x: {f"{k[0]} {k[1]}": n for k, n in load[x].items()}, y: {f"{k[0]} {k[1]}": n for k, n in load[y].items()}} for x, y in PAIRS},
           "dummies_removed_to_balance": dropped,
           "wire_C_fF_on_pair_nets": {f"{x}/{y}": [round(capsum[x] * 1e15, 2), round(capsum[y] * 1e15, 2)] for x, y in PAIRS},
           "largest_capacitor_imbalances_fF": [{"difference": d_, "capacitor": n1, "fF": v1, "mirror": n2, "mirror_fF": v2} for d_, n1, v1, n2, v2 in asym[:14]],
           "results": res}
    json.dump(rep, open(os.path.join(out, "comp_debug.json"), "w"), indent=1)
    print(json.dumps({k: rep[k] for k in ("dummy_diffusions_on_pair_nets", "dummies_removed_to_balance", "wire_C_fF_on_pair_nets")}, indent=1))
    print("largest capacitor imbalances (fF):")
    for d_, n1, v1, n2, v2 in asym[:12]:
        print(f"   {n1:<12}{v1:>8}   against {n2:<12}{v2:>8}   difference {d_}")
    print(f"{'variant':<30}{'offset mV':>10}{'correct/6':>10}{'delay 1mV ps':>14}{'delay 100mV ps':>15}{'energy fJ':>10}")
    for k, r in res.items():
        print(f"{k:<30}{r.get('offset_mV', r.get('error', '-'))!s:>10}{r.get('correct_of_6', '-')!s:>10}{r.get('delay_1mV_ps', '-')!s:>14}{r.get('delay_100mV_ps', '-')!s:>15}{r.get('e_fJ', '-')!s:>10}")


if __name__ == "__main__":
    main()
