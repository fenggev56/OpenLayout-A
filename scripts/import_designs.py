#!/usr/bin/env python3
"""Import benchmark designs into designs/<name>/ (sanitised: schematic, sizing, requirement, notes only).

  python scripts/import_designs.py [name ...]     default: every MOS-only designed block we can lay out

This is the ONLY code that reads the reference flow's design tables (for the matching notes). It runs
offline, before any agent run; agents never import it.
"""
import importlib.util, os, sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(HERE))
from ola import config as C
from ola import design as D


def table(level):
    p = os.path.join(C.TEST_DATA, level, "flow", "designs.py")
    spec = importlib.util.spec_from_file_location(f"ref_designs_{level.replace('-', '_')}", p)
    m = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(m)
    return m.D


def main():
    want = set(sys.argv[1:])
    for level in ("device-level", "medium-hard-level"):
        for d in table(level):
            if want and d["name"] not in want:
                continue
            src = os.path.join(C.TEST_DATA, level, d["category"], d["name"])
            if not os.path.exists(os.path.join(src, "schematic.spice")):
                continue
            out = D.import_design(level, d["category"], d["name"], d.get("match", []),
                                  extra={"cascode_nodes": d.get("cascode_nodes", [])})
            kinds = sorted({x["type"] for x in out["devices"].values()})
            print(f"{d['name']:18s} {level:18s} devices {len(out['devices']):3d} {kinds}  title: {out['title']}")


if __name__ == "__main__":
    main()
