#!/usr/bin/env python3
"""What the debugger learned, per circuit type and kind: skills/learned/<pack>_<category>.md, read by designs of that pack whose
category or name fits (the pll pack's own file, learned/pll.md, is written by scripts/distill_parasitics.py).

  python3 scripts/distill_lessons.py            (needs only the standard library; run with $OLA_PY or python3)

Sources: skills/learned/lessons.jsonl (every ticket of a debugger round: design, owner stage, causes, what was measured before
and after, adopted or not) and runs/_triage/<design>/<run>/comp_debug.json (a failing layout simulated again with one cause
removed at a time, scripts/comp_debug.py). A lesson goes to the packs of its design (skills/packs.json) and to the section of
the stage that owned the ticket, so an agent reads it in that stage of the next design of the same type."""
import glob, json, os, sys, time
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
from ola import prompts as PR
from ola.design import Design

STAGE = {"floorplan": "floorplan", "placement": "placement", "routing": "routing", "top_floorplan": "top_floorplan", "top_routing": "top_routing"}


def packs(name):
    try:
        return PR.packs_for(Design(name))
    except Exception:
        return []


def kind_of(name):
    """(category of the design, the words a design must carry to get its lessons)."""
    try:
        d = json.load(open(os.path.join(ROOT, "designs", name, "design.json")))
        cat = str(d.get("category") or name).lower()
    except Exception:
        cat = name.lower()
    return cat, sorted({cat, name.lower()})


def main():
    by, src, words = {}, {}, {}                              # (pack, category) -> stage -> [lines]
    L = [json.loads(l) for l in open(os.path.join(ROOT, "skills", "learned", "lessons.jsonl")) if l.strip()]
    for x in L:
        st = STAGE.get((x.get("owner") or {}).get("stage"))
        if not st:
            continue
        cat, ws = kind_of(x["design"])
        for pk in packs(x["design"])[:1]:           # the first pack of the design: one copy of a lesson is enough
            if pk == "pll":
                continue
            b, a = x.get("before") or {}, x.get("after") or {}
            by.setdefault((pk, cat), {}).setdefault(st, []).append(
                f"- Debugger round on `{x['design']}` ({x.get('model')}, {x.get('time')}): causes named {', '.join(x['causes'])}. Before: "
                f"{json.dumps(b)[:140]}; after the stage was done again: {json.dumps(a)[:140]}. "
                f"{'Adopted.' if x.get('accepted') else 'Not adopted (not better, or not clean).'}")
            src.setdefault((pk, cat), set()).add("lessons.jsonl")
            words.setdefault((pk, cat), set()).update(ws)
    tri = sorted(glob.glob(os.path.join(ROOT, "runs", "_triage", "*", "*", "comp_debug.json")))
    for f in tri:
        j = json.load(open(f))
        name = os.path.basename(os.path.dirname(os.path.dirname(f)))
        R = j.get("results") or {}
        off = lambda k: (R.get(k) or {}).get("offset_mV")
        if off("as_is") is None or off("dummies_balanced") is None:
            continue
        d0 = abs(off("dummies_balanced"))
        gain = lambda k: None if off(k) is None else round(d0 - abs(off(k)), 1)
        pl = f"unequal dummies and diffusion on matched nets made {abs(off('as_is')) - d0:+.1f} mV of it"
        rt = "; ".join(f"{lab} {g:+.1f} mV" for lab, g in (("unequal capacitors on the latch nodes", gain("bal_dummies+C_XP_XN")),
                                                            ("of which unequal clock coupling", gain("bal_dummies+only_CLK_to_XP_XN")),
                                                            ("unequal capacitors on the input-pair drains", gain("bal_dummies+C_P_Q"))) if g is not None)
        head = (f"- `{name}` laid out by {j.get('model')} (`runs/{name}/{os.path.basename(os.path.dirname(f))}`): offset {off('as_is')} mV as extracted, "
                f"{off('both_balanced')} mV with dummies and pair capacitors made equal, {off('devices_only')} mV for the devices alone")
        cat, ws = kind_of(name)
        for pk in packs(name)[:1]:
            if pk == "pll":
                continue
            by.setdefault((pk, cat), {}).setdefault("placement", []).append(f"{head}; {pl}.")
            if rt:
                by.setdefault((pk, cat), {}).setdefault("routing", []).append(f"{head}; in the wires: {rt}.")
            src.setdefault((pk, cat), set()).add("runs/_triage/*/comp_debug.json")
            words.setdefault((pk, cat), set()).update(ws)
    for f in glob.glob(os.path.join(ROOT, "skills", "learned", "*.md")):          # files of an earlier run of this script
        if "scripts/distill_lessons.py" in open(f).read(600):
            os.remove(f)
    for (pk, cat), secs in sorted(by.items()):
        T = [f"<!-- applies to: {', '.join(sorted(words[(pk, cat)]))} -->",
             f"# Learned from finished designs and debugger rounds ({pk}: {cat})", "",
             f"Written by `scripts/distill_lessons.py` on {time.strftime('%Y-%m-%d %H:%M')} from {', '.join(sorted(src[(pk, cat)]))}. Do not edit: run the script again. "
             "Each line is one measurement on one layout (one run), not a general law: it says what was found to matter on a circuit of this kind.", ""]
        for st in ("floorplan", "placement", "routing", "top_floorplan", "top_routing"):
            if secs.get(st):
                T += [f"## {st}", ""] + secs[st][-4:] + [""]
        fn = f"{pk}_{cat}.md"
        open(os.path.join(ROOT, "skills", "learned", fn), "w").write("\n".join(T))
        print(fn, {st: len(v) for st, v in secs.items()})


if __name__ == "__main__":
    main()
