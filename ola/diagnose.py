"""The debugger agent on one block of a hierarchical design.

A hierarchical design (PLL, ADC, DAC) is debugged from the inside out: every finished block is extracted and simulated alone
inside the schematic of the whole design (debug.measure_block); a block that alone costs more than RT-19 allows gets a ticket
and is laid out again; only then the top level is looked at (debug.top_tickets). The ticket of a block used to be written by
rule alone (debug.block_ticket). Here the debugger agent reads that measurement and the rule's triage, digs in the block's
parasitics with read-only tools on the block's layout, and submits a diagnosis; the ticket then carries the agent's causes,
owner stage and instructions (the rule's findings stay in it as evidence). The cell flow has the same agent in
ola/workflow.py (Run.diagnose).

  block_diagnosis(llm, design, state, meas, ticket, wd, block, tag) -> ticket (the rule's ticket unchanged when the agent gave
                                                                        no diagnosis or anything went wrong)
"""
import json, os, time

from . import prompts as PR
from . import tools as TL
from .engine import Engine
from .llm import run_episode
from .runlog import RunLog
from .state import StateStore


def block_diagnosis(llm, design, state, meas, ticket, wd, block, tag="b1", max_steps=20):
    from . import debug as DBG
    if not ticket:
        return ticket
    try:
        os.makedirs(wd, exist_ok=True)
        st = StateStore(design.name, wd)
        st.s = json.loads(json.dumps(state))
        eng = Engine(design, st, os.path.join(wd, "work"))
        log = RunLog(wd)
        tb = TL.Toolbox(design, st, eng, wd, log)
        tb.stage = "verification"
        ms = (meas or {}).get("module_sim") or {}
        hk = ms.get("headline") or "f_out_Hz"              # output frequency (PLL) or the performance index (ADC), see ola/hiersim.py
        by = {v: c.get(hk) for v, c in (ms.get("change_pct") or {}).items()}
        lim = (ticket.get("evidence") or {}).get("limit_pct")
        deg = [{"metric": "the bench result of the whole design with ONLY this block extracted (every other block schematic)",
                "schematic": "0 % change", "extracted_C": f"{by.get('pex')} %", "extracted_RC": f"{by.get('rc')} %",
                "why": f"this block alone changes it by {DBG.gap(meas)} %; rule RT-19 allows {lim} %"}]
        for w in ((ms.get("worse") or {}).get(ms.get("view")) or [])[:8]:      # a bench with several metrics: the real values
            deg.append({"metric": w["metric"], "schematic": w["schematic"], "post_layout_this_block_extracted": w["post_layout"],
                        "why": f"{w['ratio']} x its allowed change ({w['allowed']})" + (f"; {w['what']}" if w.get("what") else "")})
        ev = {"degraded_metrics": deg,
              "what_kind_of_parasitic": {"change_with_capacitors_only_pct": by.get("pex"), "change_with_resistors_and_capacitors_pct": by.get("rc"),
                                         "reading": "most of the change with capacitors only: wire capacitance or coupling on the nets of the "
                                                    "block's loop or signal path; a further change with R+C: resistance (supply paths, long thin wires)"},
              "nets_of_the_block": (meas.get("nets") or [])[:10], "supply_paths_pin_to_device_ohm": meas.get("supply_paths"),
              "wire_load_RT-18": meas.get("RT-18"), "size_um": meas.get("size_um"),
              "triage_by_rule": {"owner_stage": ticket["owner"]["stage"], "causes": [{"cause": c.get("cause"), "what": c.get("what")} for c in ticket["causes"]],
                                 "instruction": ticket["instruction"]}}
        mark, stt = len(tb.calls), {"rejected": 0}

        def submit(args):
            errs = []
            if args.get("owner_stage") not in ("floorplan", "placement", "routing"):
                errs.append("owner_stage must be floorplan, placement or routing")
            causes = args.get("causes") or []
            if not causes:
                errs.append("give at least one cause")
            for i, c in enumerate(causes):
                if not any(ch.isdigit() for ch in str(c.get("evidence", ""))):
                    errs.append(f"cause {i + 1}: the evidence must hold the measured numbers")
                bad = [x for x in (c.get("nets") or []) if x not in design.nets]
                if bad:
                    errs.append(f"cause {i + 1}: unknown nets {bad}; nets of this block: {sorted(design.nets)[:40]}")
                badc = [x for x in (c.get("components") or []) if x not in st.s["components"]]
                if badc:
                    errs.append(f"cause {i + 1}: unknown components {badc}; components: {sorted(st.s['components'])}")
                if not (c.get("nets") or c.get("components")):
                    errs.append(f"cause {i + 1}: name the nets or the components it is about")
            if not [x for x in (args.get("instructions") or []) if str(x).strip()]:
                errs.append("give at least one instruction the worker can carry out with its tools")
            if not any(c["role"] == TL.DEBUGGER and c["tool"] in ("get_parasitics", "check_rules", "simulate", "get_net_info", "extract") for c in tb.calls[mark:]):
                errs.append("you have not measured anything yet: call get_parasitics or get_net_info on the nets you name")
            if errs and stt["rejected"] < 2:
                stt["rejected"] += 1
                return False, {"ok": False, "accepted": False, "errors": errs}
            return True, {"ok": True, "accepted": True, "format_errors": errs}
        scope = (f"This is the block **{block}** of a larger design. The whole design is debugged from the inside out: this block first, alone; "
                 "the wires between the blocks are looked at afterwards. The measurement is the bench of the whole design with only this block's "
                 "layout extracted. The block is laid out again with your ticket; `simulate` here would run that whole bench again (slow): "
                 "use get_parasitics, get_net_info and check_rules.")
        out, _ = run_episode(llm, log, tb, TL.DEBUGGER, "debug", tag, PR.debugger_system(design=design), PR.debug_task(design, ev, 1, None, scope=scope),
                             TL.openai_tools(TL.REVIEWER, "verification", [PR.SUBMIT_DIAGNOSIS]), {"submit_diagnosis": submit},
                             max_steps=max_steps, wrap_up=(max_steps // 2, max_steps * 3 // 4, max_steps - 3))
        dg = out.get("final")
        info = {"submitted": bool(dg), "steps": out.get("steps"), "ended": out.get("ended"), "rejections": stt["rejected"],
                "thinking": bool(getattr(llm, "thinking", None)), "folder": wd}
        if not dg:
            return {**ticket, "agent": info}
        stage = "floorplan" if dg["owner_stage"] in ("floorplan", "placement") else "routing"      # a block is reopened at one of these two
        causes = [{"cause": c.get("cause"), "what": f"{c.get('evidence')} (explains {', '.join(c.get('metrics') or []) or 'the change'})",
                   "nets": [{"net": n} for n in (c.get("nets") or [])] + [{"component": x} for x in (c.get("components") or [])]} for c in dg["causes"]]
        return {**ticket, "id": f"{block}-agent-{int(time.time())}", "owner": {**ticket["owner"], "stage": stage},
                "by": f"debugger agent, thinking {'on' if getattr(llm, 'thinking', None) else 'off'}", "summary": dg.get("summary"),
                "causes": causes + [{**c, "cause": c.get("cause"), "what": "(found by the rules) " + str(c.get("what"))} for c in ticket["causes"]
                                     if c.get("cause") not in ("unexplained",)],
                "instruction": [str(x) for x in dg["instructions"] if str(x).strip()],
                "instruction_by_rule": ticket["instruction"], "expected_gain": dg.get("expected_gain") or ticket.get("expected_gain"), "agent": info}
    except Exception as e:
        return {**ticket, "agent": {"submitted": False, "error": repr(e)[:300]}}
