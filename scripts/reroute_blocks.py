#!/usr/bin/env python3
"""Re-route the blocks of a finished PLL run with the current auto-router (columns near each net's own tracks, also over
resistors and unmatched devices), keeping the placement and the ORDER in which the block's nets were routed.

  scripts/reroute_blocks.py <pll run dir> [--jobs 6]

A block's new routing is adopted only if it is complete, DRC clean in Magic and KLayout, LVS clean, every pin still on a
full-height column, and shorter than before. The old state is kept as layout_state.before_reroute.json; reroute.json records
the numbers. No model is involved: this is a harness pass, and the run summary marks the blocks it changed.
"""
import copy, json, os, shutil, sys
from concurrent.futures import ThreadPoolExecutor
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from ola import design as D, state as S, engine as E, tools as TL

wire_len = lambda s: round(sum(max(w["rect"][2] - w["rect"][0], w["rect"][3] - w["rect"][1]) for w in s["wires"]), 1)


def one(run, k, sp):
    bd = os.path.join(run, "blocks", k)
    cur = os.path.join(bd, "layout_state.json")
    bak = os.path.join(bd, "layout_state.before_reroute.json")
    old = json.load(open(bak if os.path.exists(bak) else cur))
    order = list(dict.fromkeys(w["net"] for w in old["wires"]))
    d = D.Design(sp["design_name"], sp["design"])
    rd = os.path.join(bd, "reroute")
    shutil.rmtree(rd, ignore_errors=True)
    st = S.StateStore(d.name, rd)
    st.s = copy.deepcopy(old)
    st.s["wires"], st.s["vias"], st.s["pins"] = [], [], []
    st.s.pop("strap_n", None), st.s.pop("strap_nb", None)
    eng = E.Engine(d, st, os.path.join(rd, "work"))
    tb = TL.Toolbox(d, st, eng, rd)
    tb.stage = "routing"
    rec = {"block": k, "old_wire_um": wire_len(old), "order": order}
    try:
        r = tb.call("worker", "auto_route", {"nets": order})
        if r.get("still_open_nets") or r.get("failed"):
            r2 = tb.call("worker", "auto_route", {})
        con = eng.connectivity()
        opens = sorted(n for n, v in con.items() if not v["connected"])
        drc, lv, kd = eng.drc_magic("all"), eng.lvs(), eng.drc_klayout()
        acc = eng.pin_access()
        pins_ok = all(v and v["reaches_top"] and v["reaches_bottom"] for v in acc.values()) and not [p for p in d.pins if p not in {q["net"] for q in st.s["pins"]}]
        rec.update(new_wire_um=wire_len(st.s), open=opens, magic_drc=drc["count"], klayout_drc=kd["count"], lvs=lv["result"], pins_ok=pins_ok)
        rec["clean"] = not opens and drc["count"] == 0 and kd["count"] == 0 and bool(lv.get("match")) and pins_ok
        rec["adopted"] = bool(rec["clean"] and rec["new_wire_um"] < rec["old_wire_um"] - 0.5)
    except Exception as e:
        rec.update(error=repr(e)[:300], clean=False, adopted=False)
    if rec["adopted"]:
        if not os.path.exists(bak):
            shutil.copy(cur, bak)
        json.dump(st.s, open(cur, "w"))
    elif os.path.exists(bak):
        shutil.copy(bak, cur)
    json.dump(rec, open(os.path.join(bd, "reroute.json"), "w"), indent=1)
    return rec


if __name__ == "__main__":
    run = os.path.abspath(sys.argv[1])
    jobs = int(sys.argv[sys.argv.index("--jobs") + 1]) if "--jobs" in sys.argv else 6
    specs = json.load(open(os.path.join(run, "blocks.json")))
    with ThreadPoolExecutor(jobs) as ex:
        res = list(ex.map(lambda kv: one(run, kv[0], kv[1]), specs.items()))
    for r in res:
        print(f"{r['block']:14s} {r['old_wire_um']:9.1f} -> {r.get('new_wire_um', float('nan')):9.1f} um  " +
              ("ADOPTED" if r["adopted"] else "kept old: " + ("not clean " + str({k: r.get(k) for k in ('open', 'magic_drc', 'klayout_drc', 'lvs', 'pins_ok', 'error') if r.get(k) not in (None, [], 0, True, 'Circuits match uniquely.')}) if not r["clean"] else "not shorter")))
    a = [r for r in res if r["adopted"]]
    print(f"adopted {len(a)} of {len(res)} blocks; block wire {sum(r['old_wire_um'] for r in res):.0f} -> "
          f"{sum(r['new_wire_um'] if r['adopted'] else r['old_wire_um'] for r in res):.0f} um")
