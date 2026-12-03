#!/usr/bin/env python3
"""The evaluation set is the source of the designs (since 2026-11-28): links and index.

  python3 scripts/eval_set_tool.py link     designs/<name> -> <eval set>/<group>/.../<name>/agent_input for every design of the
                                            set (a design folder that is still a real folder is first compared with the set:
                                            identical -> replaced by the link; different -> left alone and reported), and
                                            <eval set>/tools/<level>/<category>/<name> -> the design's reference/ for the cells
                                            (the path the scoring and post-layout code reads)
  python3 scripts/eval_set_tool.py check    every link resolves, every design loads, nothing of reference/ is readable as an agent
  python3 scripts/eval_set_tool.py add <name> <group>[/<subfolder>]
                                            move designs/<name> (a real folder, e.g. just imported) into the set and link it
  python3 scripts/eval_set_tool.py index    rewrite index.json / index.csv / README.md of the set from what is in it
                                            (the same as scripts/build_eval_set.py, which no longer copies once the links exist)
"""
import filecmp, json, os, shutil, subprocess, sys
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
from ola import config as C

EV = C.EVAL_SET


def index():
    return json.load(open(os.path.join(EV, "index.json")))


def same(a, b):
    c = filecmp.dircmp(a, b, ignore=["__pycache__"])            # a = designs/<name>, b = the set: the set may hold more (the labels)
    if c.left_only or c.diff_files or c.funny_files:
        return False
    return all(same(os.path.join(a, d), os.path.join(b, d)) for d in c.common_dirs)


def link():
    done, kept, tools = 0, [], 0
    for r in index():
        src = os.path.join(EV, r["path"], "agent_input")
        dst = os.path.join(C.DESIGNS_DIR, r["design"])
        if os.path.islink(dst):
            if os.path.realpath(dst) != os.path.realpath(src):
                os.remove(dst)
                os.symlink(src, dst)
        elif os.path.isdir(dst):
            if not same(dst, src):
                kept.append(r["design"])
                continue
            shutil.rmtree(dst)
            os.symlink(src, dst)
            done += 1
        else:
            os.symlink(src, dst)
            done += 1
        ref = os.path.join(EV, r["path"], "reference")
        if r["level"] in ("device-level", "medium-hard-level") and os.path.isdir(ref):
            t = os.path.join(EV, "tools", r["level"], r["category"], r["design"])
            os.makedirs(os.path.dirname(t), exist_ok=True)
            if not os.path.islink(t):
                os.symlink(os.path.relpath(ref, os.path.dirname(t)), t)
                tools += 1
    print(f"designs linked: {done} new; reference links made: {tools}; left as real folders because they differ from the set: {kept or 'none'}")
    return not kept


def check():
    from ola import design as D
    bad = []
    for r in index():
        p = os.path.join(C.DESIGNS_DIR, r["design"])
        if not os.path.islink(p) or not os.path.exists(os.path.join(p, "design.json")):
            bad.append(f"{r['design']}: designs/{r['design']} is not a link into the set")
            continue
        try:
            d = D.Design(r["design"])
            assert d.devices
        except Exception as e:
            bad.append(f"{r['design']}: does not load ({type(e).__name__}: {e})")
        ref = os.path.join(EV, r["path"], "reference")
        if os.path.isdir(ref):
            f = next((os.path.join(dp, x) for dp, _, fs in os.walk(ref) for x in fs), None)
            for probe in [f] + ([os.path.join(C.TEST_DATA, r["level"], r["category"], r["design"], os.path.relpath(f, ref))] if f and r["level"] in ("device-level", "medium-hard-level") else []):
                try:
                    D.guard_path(probe)
                    bad.append(f"{r['design']}: reference data is readable as an agent: {probe}")
                except PermissionError:
                    pass
            if r["level"] in ("device-level", "medium-hard-level") and not os.path.exists(os.path.join(C.TEST_DATA, r["level"], r["category"], r["design"])):
                bad.append(f"{r['design']}: no reference link under tools/")
    for lvl in ("device-level", "medium-hard-level"):
        if not os.path.exists(os.path.join(C.TEST_DATA, lvl, "flow", "sim.py")):
            bad.append(f"no reference flow for {lvl} under {C.TEST_DATA}")
    for b in bad:
        print("PROBLEM", b)
    print(f"{len(index())} designs, {len(bad)} problems; TEST_DATA = {C.TEST_DATA}")
    return not bad


def add(name, group):
    src = os.path.join(C.DESIGNS_DIR, name)
    if os.path.islink(src) or not os.path.isdir(src):
        sys.exit(f"designs/{name} must be a real folder")
    dst = os.path.join(EV, group, name, "agent_input")
    if os.path.exists(dst):
        sys.exit(f"{dst} exists already")
    os.makedirs(os.path.dirname(dst))
    shutil.move(src, dst)
    os.symlink(dst, src)
    print(f"designs/{name} -> {dst}; now: python3 scripts/eval_set_tool.py index")


if __name__ == "__main__":
    a = sys.argv[1:]
    if not a or a[0] not in ("link", "check", "add", "index"):
        sys.exit(__doc__)
    if a[0] == "link":
        sys.exit(0 if link() else 1)
    if a[0] == "check":
        sys.exit(0 if check() else 1)
    if a[0] == "add":
        add(a[1], a[2])
    if a[0] == "index":
        sys.exit(subprocess.call([sys.executable, os.path.join(ROOT, "scripts", "build_eval_set.py"), "--index-only"]))
