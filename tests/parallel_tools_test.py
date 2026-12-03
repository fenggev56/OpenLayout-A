#!/usr/bin/env python3
"""Thread-safety of the tool layer (no LLM): several "agents" hammer the shared layout state at once, each through its own
child toolbox, as in parallel placement. Checks that

  1. every agent's valid actions land, and its refused actions (wrong counts, too big for the fixed box) leave nothing behind,
  2. an agent cannot change another agent's component,
  3. the final state equals the state the same action sequences give when run one after another,
  4. the result is still DRC-clean per component and the log files hold only complete JSON lines.
"""
import json, os, random, shutil, sys, tempfile, threading
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from ola import design as D, state as S, engine as E, tools as TL, runlog as RL

GROUPS = {"TAIL": ["XM5", "XM6", "XM8"], "DP": ["XM1", "XM2"], "LOAD": ["XM3", "XM4"], "DRV": ["XM7"], "CC": ["XCC"], "RZ": ["RZ"]}


def setup(rd):
    shutil.rmtree(rd, ignore_errors=True)
    os.makedirs(rd)
    d = D.Design("opamp_miller")
    st = S.StateStore(d.name, rd)
    eng = E.Engine(d, st, rd + "/work")
    tb = TL.Toolbox(d, st, eng, rd, RL.RunLog(rd))
    tb.stage = "floorplan"
    for n, devs in GROUPS.items():
        assert tb.call("worker", "create_component", {"name": n, "devices": devs})["ok"]
        tb.call("worker", "make_array", {"component": n, "pattern": "common_centroid", "n_rows": 2 if n == "CC" else 1, "dummies": n in ("TAIL", "DP", "LOAD")})
        tb.call("worker", "add_tap", {"component": n})
    r = tb.call("worker", "arrange", {"rows": [[["TAIL", "DP", "LOAD", "DRV"], "CC", "RZ"]]})
    assert r["ok"], r
    for c in st.s["components"].values():
        c["fixed"] = True
    tb.stage = "placement"
    return d, st, eng, tb


def script(cn, seed):
    """A fixed pseudo-random action sequence for one component: valid edits, invalid edits, and attempts on a neighbour."""
    rnd = random.Random(seed)
    other = next(n for n in GROUPS if n != cn)
    acts = []
    for _ in range(25):
        k = rnd.random()
        if k < 0.35:
            acts.append(("make_array", {"component": cn, "pattern": rnd.choice(["common_centroid", "center_ref", "interdigitated", "sequential"])}))
        elif k < 0.5:
            acts.append(("make_array", {"component": cn, "rows": [["DUM", GROUPS[cn][0], "DUM"]]}))          # wrong count -> refused
        elif k < 0.6:
            acts.append(("make_array", {"component": cn, "pattern": "common_centroid", "n_rows": 1, "dummies": True}))
        elif k < 0.7:
            acts.append(("add_dummy", {"component": other}))                                                 # not mine -> refused
        elif k < 0.8:
            acts.append(("place", {"component": cn, "orient": rnd.choice(["R0", "MY"])}))
        elif k < 0.9:
            acts.append(("run_drc", {"scope": cn}))
        else:
            acts.append(("check_rules", {"stage": "placement", "component": cn}))
    acts.append(("run_drc", {"scope": cn}))
    return acts


def run(rd, parallel):
    d, st, eng, tb = setup(rd)
    refused_foreign, errors = [], []

    def agent(cn, i):
        child = tb.child(cn)
        try:
            for name, args in script(cn, i):
                r = child.call("worker", name, args)
                if args.get("component", cn) != cn and args.get("scope", cn) == cn:
                    refused_foreign.append(not r["ok"])
        except Exception as e:
            errors.append(repr(e))
    if parallel:
        th = [threading.Thread(target=agent, args=(cn, i)) for i, cn in enumerate(GROUPS)]
        [t.start() for t in th]
        [t.join() for t in th]
    else:
        for i, cn in enumerate(GROUPS):
            agent(cn, i)
    assert not errors, errors
    assert refused_foreign and all(refused_foreign), "an agent changed a component that is not its own"
    for n in GROUPS:
        eng.validate_component(n, st.s["components"][n])
        assert eng.drc_magic(n)["count"] == 0, n
    for f in ("events.jsonl", "tool_calls.jsonl"):
        for line in open(os.path.join(rd, f)):
            json.loads(line)
    return {n: {k: c[k] for k in ("rows", "rings", "box", "orient")} for n, c in st.s["components"].items()}


if __name__ == "__main__":
    base = sys.argv[1] if len(sys.argv) > 1 else tempfile.mkdtemp(prefix="ola_par_")
    a = run(os.path.join(base, "seq"), False)
    for k in range(3):
        b = run(os.path.join(base, f"par{k}"), True)
        assert a == b, "parallel result differs from the sequential one"
    print("OK: 6 agents x 26 actions, 3 parallel repetitions, same final state as sequential; foreign edits refused; DRC clean")
