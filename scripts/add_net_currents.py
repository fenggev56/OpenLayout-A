#!/usr/bin/env python3
"""Write the load currents of a design into its notes: notes["net_currents_mA"] = {net: mA}.

  $OLA_PY scripts/add_net_currents.py [<design> ...]        (default: every LDO of the evaluation set)

For an LDO the requirement states the load range; its upper end flows through the input and the output of the pass device
(the two nets on its source and drain). The numbers come from the test conditions of the sized design
(eval_set/ldo/<name>/reference/paper_design/perf.json: testbench.imax, testbench.pass), which is the same current the requirement
text gives the agents in words. Rule RT-24 / RT-25 and the tool strap_net read the note. scripts/import_sky130_designs.py calls
`currents_for` so a re-import keeps it. Another kind of design gets its currents the same way: one entry per net above 1 mA."""
import json, os, sys
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
from ola import config as C


def currents_for(name, devices):
    """{net: mA} for a design, or {} when nothing is known about its currents."""
    f = os.path.join(C.EVAL_SET, "ldo", name, "reference", "paper_design", "perf.json")
    if not os.path.exists(f):
        return {}
    tb = json.load(open(f)).get("testbench") or {}
    imax, dev = tb.get("imax"), tb.get("pass")
    # the pass device: the widest transistor with its drain or source on the output pin (the reference's "pass" entry names the
    # device its loop is opened at, which in one design is the buffer in front of it)
    wide = lambda x: float(x.get("w") or x.get("W") or 0) * float(x.get("m") or 1)
    on_out = [x for x in devices.values() if "VOUT" in (x.get("D"), x.get("S")) and x.get("G")]
    d = max(on_out, key=wide) if on_out else (devices.get("X" + str(dev)) or devices.get(str(dev)))
    if not imax or not d:
        return {}
    return {d[k]: round(float(imax) * 1e3, 3) for k in ("S", "D") if d.get(k)}


def main():
    names = sys.argv[1:] or sorted(os.listdir(os.path.join(C.EVAL_SET, "ldo")))
    for n in names:
        p = os.path.realpath(os.path.join(C.DESIGNS_DIR, n, "design.json"))
        if not os.path.exists(p):
            print(n, "no design.json")
            continue
        d = json.load(open(p))
        cur = currents_for(n, d["devices"])
        if not cur:
            print(n, "no load current known")
            continue
        d.setdefault("notes", {})["net_currents_mA"] = cur
        json.dump(d, open(p, "w"), indent=1)
        print(n, cur)


if __name__ == "__main__":
    main()
