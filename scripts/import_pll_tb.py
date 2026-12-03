#!/usr/bin/env python3
"""Testbench records of the PLL designs -> designs/pll_<name>/testbench.json (read by ola/pllsim.py).

  scripts/import_pll_tb.py [schober2016 shi2007 williams2004] [--variant base]

A record says how the PLL is operated and measured: supply and bias sources, the lock voltage of each control pin, the
output pin and its frequency, the divider ratio. The numbers come from the PLL dataset (perf.json of the variant: operating
point, simulated lock voltages; the ideal bias sources its testbenches use). Nothing in it describes a layout.
"""
import argparse, json, os, sys
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from ola import config as C

SRC = os.path.join(C.SOURCE_DATA, "pll_layout_opt", "dataset_building", "pll", "pll_variants")


def schober2016(p):
    op = p["operating_point"]
    return {"vdd": op["vdd_V"], "ground": ["VSS"],
            "sources": [{"pin": "VDD", "kind": "v", "value": op["vdd_V"], "supply": True}],
            "ref": {"pin": "REF", "f_Hz": op["fref_Hz"]},
            "control": [{"pin": "VC", "lock_V": round(p["vco"]["vc_lock"], 4), "step_V": 0.1}],
            "out": {"pin": "CKV", "f_Hz": op["fout_Hz"]}, "div": {"pin": "FB", "N": op["N"]},
            "kick": [["A0", "B0"]]}


def shi2007(p):
    op = p["operating_point"]
    vdd = op["vdd"]
    return {"vdd": vdd, "ground": ["VSS"],
            "sources": [{"pin": "VDD", "kind": "v", "value": vdd, "supply": True},
                        {"pin": "ICP", "kind": "i", "from": "VDD", "value": p["cp"]["icp_source_uA"] * 1e-6},
                        {"pin": "IB", "kind": "i", "from": "VDD", "value": 10e-6},
                        {"pin": "VREF", "kind": "v", "value": 1.35},
                        {"pin": "NRESET", "kind": "pwl", "points": [0, 0, "0.3n", 0, "0.35n", vdd]}],
            "ref": {"pin": "REF", "f_Hz": op["fref"]},
            "control": [{"pin": "VLF", "lock_V": round(p["vco"]["vctl_lock_V"], 4), "step_V": 0.05}],
            "out": {"pin": "OUT", "f_Hz": op["fout"]}, "settle_s": 60e-9,
            "kick": [["VCO_OP", "VCO_ON"]]}


def williams2004(p):
    op, b = p["operating_point"], p["bias_sources"]
    vdd = op["vdd"]
    return {"vdd": vdd, "ground": ["VSS"],
            "sources": [{"pin": "VDD", "kind": "v", "value": vdd, "supply": True},
                        {"pin": "VREG", "kind": "v", "value": b["vreg_V"], "supply": True},
                        {"pin": "VREF", "kind": "v", "value": b["vref_V"]},
                        {"pin": "VN1", "kind": "v", "value": b["vn1_V"]},
                        {"pin": "VBG", "kind": "i", "from": "VDD", "value": b["ibg_A"]}],
            "ref": {"pin": "REF", "f_Hz": op["fref"]},
            "control": [{"pin": "VC", "lock_V": round(p["vco"]["vc_lock_V"], 4), "step_V": 0.03},
                        {"pin": "VF", "lock_V": round(p["vco"]["vf_lock_V"], 4), "step_V": 0.2}],
            "out": {"pin": "OUT", "f_Hz": op["fout"]}, "settle_s": 20e-9,
            "kick": [["VCO_O1", "VCO_O2"]]}


MAKE = {"schober2016": schober2016, "shi2007": shi2007, "williams2004": williams2004}

if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("names", nargs="*", default=sorted(MAKE))
    ap.add_argument("--variant", default="base")
    a = ap.parse_args()
    for n in a.names:
        p = json.load(open(os.path.join(SRC, n, a.variant, "perf.json")))
        for k in ("vco",):                                  # some records keep nested results as text
            if isinstance(p.get(k), str):
                p[k] = eval(p[k], {"nan": float("nan"), "inf": float("inf")})
        tb = MAKE[n](p)
        tb["bench"] = "open loop: control pins held at lock (and lock -/+ step), reference input low; measured on pins"
        tb["source"] = f"PLL dataset, {n}/{a.variant}/perf.json and the ideal bias sources of its testbenches"
        dst = os.path.join(C.DESIGNS_DIR, f"pll_{n}" if a.variant == "base" else f"pll_{n}_{a.variant}", "testbench.json")
        json.dump(tb, open(dst, "w"), indent=1)
        print(dst, {c["pin"]: c["lock_V"] for c in tb["control"]}, tb["out"])
