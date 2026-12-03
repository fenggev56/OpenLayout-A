"""The OpenLayout-A workflow: analyze -> floorplan -> placement (per component) -> routing -> sign-off.

Each of floorplan / placement / routing is a review loop of at most `MAX_REVIEW_ROUNDS` rounds:
    worker episode  ->  deterministic hard-rule gate  ->  reviewer episode (numbers + picture)  ->  PASS / FAIL
A round passes only if the reviewer says PASS *and* the hard-rule gate passes. When the limit is reached the
remaining issues are logged, the best snapshot of the loop is restored, and the flow continues.
"""
import json, os, shutil, threading, time
from concurrent.futures import ThreadPoolExecutor

from . import refine as RF
from . import checks as K
from . import config as C
from . import metrics as M
from . import prompts as PR
from . import tools as TL
from .design import Design
from .engine import Engine
from .llm import LLM, run_episode
from .runlog import RunLog
from .state import StateStore, failing_signature, layout_signature

NET_TYPES = {"supply", "bias", "differential_pair", "sensitive", "clock", "signal"}
SIDES = {"left", "right", "top", "bottom"}


class Run:
    def __init__(self, design_name, run_dir=None, cfg=None, design=None):
        self.cfg = {"worker_temperature": 0.3, "reviewer_temperature": 0.6, "thinking": True, "max_rounds": C.MAX_REVIEW_ROUNDS,
                    "steps": {"analysis": 24, "floorplan": 50, "placement": 26, "routing": 80, "review": 16},
                    # after the floorplan is approved, components are placed by this many worker / reviewer pairs at once
                    "parallel_placement": 4,
                    # refinement rounds per stage AFTER it passes: the worker lowers a measured cost (area, wire length, mismatch of
                    # matched nets); a round is kept only if the hard rules still pass and the cost fell. 0 = none.
                    "refine": {"floorplan": 0, "placement": 0, "routing": 0}, "refine_steps": None, "refine_patience": 1,
                    # with the balance switch: a review loop stops after this many rounds in a row that improve nothing
                    "stall_rounds": 2 if C.BALANCE else 0,
                    # a round after which the layout is one that was reviewed before (the worker's changes were put back), or after
                    # which the same hard rules fail with the same measured values, ends its stage; such a layout is not reviewed
                    # (and simulated) a second time. Every stage loop, cells and the top level of a hierarchy (pllflow._loop)
                    "stop_unchanged": C.STOP_UNCHANGED,
                    # compaction_rounds: after the placement, rounds in which the worker moves single components and reshapes the
                    # resistors and capacitors while a measured move makes the outline smaller (Run.compaction). routing_move_rounds:
                    # after the routing loop, rounds in which components of nets that are long because of the placement are moved
                    # and those nets routed again (Run.routing_moves). A round is kept only if it measures better; 0 = off
                    "compaction_rounds": C.COMPACTION_ROUNDS, "routing_move_rounds": C.ROUTING_MOVE_ROUNDS,
                    # the floorplan stage: this many workers make a floorplan at the same time (each in its own process), the best
                    # one is reviewed; a floorplan that does not pass is improved by as many workers again, at most
                    # floorplan_optimize times (floorplan_candidates). 1 = one worker per round (the loop of the other stages)
                    # floorplan_optimize_steps: share of the floorplan step budget a worker gets in a round that improves an existing
                    # floorplan. Measured 2026-11-30 on 31 floorplan stages: in those rounds 64 of 123 workers ran into the step limit
                    # or went in circles (a block whose floorplan failed all four rounds spent 20 M tokens there), while every worker
                    # whose floorplan then passed the review had used at most 0.68 of the budget
                    "floorplan_candidates": C.FP_CANDIDATES, "floorplan_optimize": C.FP_OPTIMIZE, "floorplan_optimize_steps": 0.7,
                    # a floorplan round does not wait for all its workers (floorplan_candidates):
                    #   floorplan_first_pass   the first floorplan that meets all hard rules is taken, the other workers are stopped
                    #   floorplan_straggler    when all workers but one are done, the last one gets until this many times the
                    #                          time the round has taken so far (at least 20 s more); 0 = wait for it
                    #   floorplan_stop_no_gain an improvement round after which as many hard rules fail as before is the last one
                    "floorplan_first_pass": C.FP_FIRST_PASS, "floorplan_straggler": C.FP_STRAGGLER, "floorplan_stop_no_gain": C.FP_STOP_NO_GAIN,
                    "max_tokens": 3000, **(cfg or {})}
        self.cfg["refine"] = {"floorplan": 0, "placement": 0, "routing": 0, **(self.cfg.get("refine") or {})}
        self.design = design or Design(design_name)
        ts = time.strftime("%Y%m%d_%H%M%S")
        self.run_dir = run_dir or C.new_run_dir(design_name)
        os.makedirs(self.run_dir, exist_ok=True)
        self.log = RunLog(self.run_dir)
        self.store = StateStore(design_name, self.run_dir)
        if self.cfg.get("start_state"):                      # a floorplan candidate (ola.fpcand): the layout state it starts from,
            self.store.restore(self.cfg["start_state"])      # before the engine reads the folding plan of the resistors from it
        self.eng = Engine(self.design, self.store, os.path.join(self.run_dir, "work"),
                          fold=self.design.d.get("level") != "pll_block")   # blocks of a hierarchy: not yet (the top level would have to fold alike)
        self.tb = TL.Toolbox(self.design, self.store, self.eng, self.run_dir, self.log)
        # the answers of the arrangement search, shared by this run and the workers of its floorplan rounds
        self.tb.arrange_cache = self.cfg.get("arrange_cache") or os.path.join(self.run_dir, "arrange_cache")
        self.worker = LLM(self.cfg.get("api_base") or C.API_BASE, temperature=self.cfg["worker_temperature"], thinking=self.cfg["thinking"], max_tokens=self.cfg["max_tokens"])
        self.reviewer = LLM(self.cfg.get("review_api_base") or self.cfg.get("api_base") or C.REVIEW_API_BASE, temperature=self.cfg["reviewer_temperature"], thinking=self.cfg["thinking"],
                            max_tokens=self.cfg["max_tokens"])
        # optional time budget (seconds): when it is used up the agents stop where they are and the run goes to sign-off
        self.deadline = time.time() + float(self.cfg["time_limit_s"]) if self.cfg.get("time_limit_s") else None
        # the debugger agent (performance after layout): the same model, with its own thinking switch (cfg["debugger_thinking"],
        # OLA_DEBUGGER_THINKING=1 / 0; default: as the other agents)
        dth = self.cfg.get("debugger_thinking")
        if dth is None and os.environ.get("OLA_DEBUGGER_THINKING") in ("0", "1"):
            dth = os.environ["OLA_DEBUGGER_THINKING"] == "1"
        self.cfg["debugger_thinking"] = self.cfg["thinking"] if dth is None else bool(dth)
        self.debugger = LLM(self.cfg.get("review_api_base") or self.cfg.get("api_base") or C.REVIEW_API_BASE, temperature=self.cfg["reviewer_temperature"],
                            thinking=self.cfg["debugger_thinking"], max_tokens=max(self.cfg["max_tokens"], 4000))
        self.worker.deadline = self.reviewer.deadline = self.deadline
        self._debug_bases = [self.run_dir]                   # run folders whose snapshots a debugger round starts from, newest first
        self._rec_lock = threading.Lock()
        self.record = {"design": design_name, "run_dir": self.run_dir, "config": self.cfg, "model": C.model_label(), "provider": C.PROVIDER,
                       "reasoning_effort": C.REASONING_EFFORT if C.PROVIDER != "local" else None, "stages": {},
                       "fallbacks": [], "started": ts}
        json.dump(self.cfg, open(os.path.join(self.run_dir, "config.json"), "w"), indent=1)

    # ------------------------------------------------------------------ helpers
    def ticket_text(self, stage):
        """A debugger ticket (cfg["ticket"] = {"text", "stages"}) heads the worker's task in the stages it concerns."""
        t = self.cfg.get("ticket")
        return (t["text"] + "\n") if t and stage in t.get("stages", ("floorplan", "placement", "routing")) else ""

    def with_images(self, stage, text):
        """The task of a stage with the pictures that came with the design (C.IMAGE_STAGES, by default analysis and floorplan): the
        labelled schematic of a cell, or the block diagram and sheet of a hierarchical design's cell. Text alone when there are none."""
        imgs = self.design.images if stage in C.IMAGE_STAGES else []
        if not imgs:
            return text
        # the sheets of the cell(s) first (devices and wires), then ONE picture of the structure of the whole design it belongs to
        # (the architecture drawing, else the block diagram); without sheets the structure pictures alone
        sheets = [i for i in imgs if i["kind"] == "schematic"][:2]
        whole = [i for k_ in ("architecture", "block_diagram", "paper_figure") for i in imgs if i["kind"] == k_]
        imgs = sheets + whole[:1 if sheets else 2]
        note = ["", "", "## Pictures that came with the design (attached)", ""]
        for i in imgs:
            note.append(f"- **{i.get('title')}**. {i.get('how_to_read', '')}"
                        + (f" THIS block (instances {i.get('block_instances')}) is in the box(es): {i['this_block_is_in']}." if i.get("this_block_is_in") else ""))
        note.append("")
        note.append("Use the pictures for the structure: which devices form a group and must match, where dummies and guard rings are asked "
                    "for, which nets are matched, sensitive or noisy, and how the signal flows. The netlist (`read_schematic`) stays "
                    "authoritative for sizes and connections. `view_schematic` shows a picture again in a later stage."
                    + (" In the picture of the whole design, find this block and follow its pins: a pin whose net goes to a sensitive node "
                       "or closes a loop deserves the short, shielded route inside the block too, and the side a neighbour stands on is the "
                       "side for the pins that lead to it." if any(i["kind"] in ("architecture", "block_diagram") for i in imgs) and sheets else ""))
        return [{"type": "text", "text": text + "\n".join(note)}] + [{"type": "image_path", "path": i["path"]} for i in imgs]

    def set_stage(self, stage, component=None):
        self.tb.stage = stage
        self.tb.current_component = component
        self.store.s["stage"] = stage
        self.log.event("stage", stage=stage, component=component)
        self.log.md(f"\n\n# Stage: {stage}" + (f" ({component})" if component else "") + "\n")

    def gate(self, stage, component=None, tb=None):
        tb = tb or self.tb
        with tb.lock:
            if stage == "routing":                                 # the layout that is judged: what the engine can finish by itself is
                self.complete(tb)                                  # finished (open nets, pin labels, pin columns), and no wire runs on
                self.trim(tb)                                      # past its last connection
            res = tb.rule_results(stage, component)
        return res, K.summarise(res)

    def complete(self, tb=None):
        """Toolbox.complete_routing: open nets joined by the last-resort router, missing pin labels, the full-height pin columns
        of a block. Only when something is missing, and only once per layout version that it could not finish. Never fails the run."""
        tb = tb or self.tb
        try:
            gaps0 = tb.routing_gaps() if tb.s.get("wires") else {}
            unstrapped = tb.current_straps_missing() if tb.s.get("wires") else []
            if not tb.s.get("wires") or not (any(gaps0.values()) or unstrapped):
                return None
            key = json.dumps([tb.s["wires"], tb.s["pins"]], sort_keys=True, default=str)
            if getattr(tb, "_complete_tried", None) == hash(key):
                return None
            keep = tb._routing_state() if unstrapped else None
            r = tb.complete_routing()
            if unstrapped:
                # a load-current net on thin wires got its straps back (complete_routing: strap_current_nets, then the rest of the
                # net again). Kept unless a net that was closed is open now
                n0 = sum(len(v) for v in gaps0.values())
                n1 = sum(len(v) for v in tb.routing_gaps().values())
                back = n1 > n0
                if back:
                    tb._put_routing_state(keep)
                    self.store.version += 1
                self.log.event("current_straps_restored", nets=sorted({n for n, _ in unstrapped}), kept=not back, open_nets_and_missing_pins=[n0, n1],
                               straps=[{k: x.get(k) for k in ("net", "component", "stripes", "failed") if x.get(k) is not None} for x in r.get("current_straps") or []])
                if back:
                    r = {"closed": [], "pins_labelled": [], "pin_columns": [], "failed": [{"net": n, "why": "its current straps could not be put back without opening a net"} for n, _ in unstrapped]}
            tb._complete_tried = hash(json.dumps([tb.s["wires"], tb.s["pins"]], sort_keys=True, default=str))
        except Exception as e:
            self.log.event("complete_routing_error", error=repr(e)[:300])
            return None
        if r.get("closed") or r.get("pins_labelled") or r.get("pin_columns") or r.get("failed"):
            rec = {"closed": [c["net"] for c in r["closed"]], "pins_labelled": [c["net"] for c in r["pins_labelled"]],
                   "pin_columns": [c["net"] for c in r["pin_columns"]], "failed": [f["net"] for f in r["failed"]],
                   "taken_back_for_drc": r.get("taken_back_for_drc"), "seconds": r.get("seconds")}
            self.log.event("complete_routing", **rec)
            self.record.setdefault("completed_by_engine", []).append(rec)
        return r

    def trim(self, tb=None):
        """Cut the wires of the complete nets back to their last connection (Toolbox.trim_wires). Never fails the run."""
        tb = tb or self.tb
        try:
            r = tb.trim_wires()
        except Exception as e:
            self.log.event("trim_wires_error", error=repr(e)[:300])
            return None
        if r.get("trimmed_um") or r.get("taken_back") or r.get("tuning_stubs_removed"):
            self.log.event("trim_wires", **{k: v for k, v in r.items() if k != "largest"})
            self.record.setdefault("trimmed", []).append({k: v for k, v in r.items() if k in ("trimmed_um", "wires_shortened", "wires_removed", "vias_removed", "taken_back")})
        return r

    def save_record(self):
        with self._rec_lock:
            self._save_record()

    def _save_record(self):
        self.record["stats"] = self.log.stats()
        json.dump(self.record, open(os.path.join(self.run_dir, "run_record.json"), "w"), indent=1, default=str)

    # ------------------------------------------------------------------ stage 1
    def analyze(self):
        self.set_stage("analysis")
        D = self.design
        mc = self.tb.measure_currents()                         # before anything is drawn: the trunk room of a device depends on it
        if mc:
            self.log.event("currents_measured", **{k: mc.get(k) for k in ("condition", "error") if mc.get(k)},
                           nets={n: v for n, v in (mc.get("nets") or {}).items() if v >= 0.1}, devices={n: v for n, v in (mc.get("devices") or {}).items() if v >= 0.1})
        rejected = {"n": 0}

        def submit(args):
            errs = []
            groups = args.get("device_groups") or []
            seen = {}
            for g in groups:
                toks = []
                for d in g.get("devices", []):
                    t = D.token_of(str(d))
                    if t is None:
                        errs.append(f"AN-01: unknown device '{d}' in group {g.get('name')}")
                    elif t not in toks:
                        toks.append(t)
                        seen.setdefault(t, []).append(g.get("name"))
                g["_tokens"] = toks
                kinds = {D.units[t]["type"] for t in toks}
                if len(kinds) > 1:
                    errs.append(f"AN-01: group {g.get('name')} mixes device types {sorted(kinds)} (NMOS, PMOS, resistors, capacitors and PNPs "
                                "each need their own group); split it")
            miss = [d for d in D.units if d not in seen]
            if miss:
                errs.append(f"AN-01: devices not in any group: {miss}")
            dup = {d: v for d, v in seen.items() if len(v) > 1}
            if dup:
                errs.append(f"AN-01: devices in more than one group: {dup}")
            for a, b in D.matched_pairs():
                if seen.get(a, [None])[0] != seen.get(b, [0])[0]:
                    errs.append(f"AN-03: matched devices {a} and {b} (design notes) must be in the same group")
                else:
                    g = next((g for g in groups if a in g.get("_tokens", [])), None)
                    if g is not None and not g.get("matched"):
                        errs.append(f"AN-03: group {g.get('name')} holds the matched pair {a}/{b}; set matched=true")
            for g in groups:
                g.pop("_tokens", None)
            bodies = {u["body"] for u in D.units.values() if u["body"]}
            wells = {w.get("body_net") for w in args.get("wells") or []}
            if bodies - wells:
                errs.append(f"AN-01: wells must list every body net; missing {sorted(bodies - wells)}")
            nc = args.get("net_classes") or {}
            if [n for n in D.nets if n not in nc]:
                errs.append(f"AN-05: nets without a class: {[n for n in D.nets if n not in nc]}")
            bad = {n: c for n, c in nc.items() if c not in NET_TYPES}
            if bad:
                errs.append(f"AN-05: invalid net class {bad}; allowed: {sorted(NET_TYPES)}")
            for n in D.notes["supply_nets"]:
                if nc.get(n) and nc[n] != "supply":
                    errs.append(f"AN-05: {n} is a supply net")
            pp = args.get("pin_plan") or {}
            if [p for p in D.pins if p not in pp]:
                errs.append(f"AN-04: pins without a planned side: {[p for p in D.pins if p not in pp]}")
            if {p: s for p, s in pp.items() if str(s).lower() not in SIDES}:
                errs.append(f"AN-04: pin sides must be one of {sorted(SIDES)}")
            cur = args.get("net_currents_mA")
            if cur is not None:
                if not isinstance(cur, dict) or [n for n in cur if n not in D.nets]:
                    errs.append(f"AN-07: net_currents_mA must be {{net: mA}} with nets of this design; unknown: {[n for n in (cur if isinstance(cur, dict) else []) if n not in D.nets]}")
            if not any(c["tool"] in ("get_drc_rule", "get_layer_info", "list_layers") and c["stage"] == "analysis" for c in self.tb.calls):
                errs.append("AN-02: you have not looked up any design rule yet (get_layer_info / get_drc_rule)")
            names = [g.get("name") for g in groups]
            if sorted(args.get("placement_order") or []) != sorted(names):
                errs.append(f"AN-06: placement_order must list exactly the group names {names}")
            if errs and rejected["n"] < 3:
                rejected["n"] += 1
                return False, {"ok": False, "accepted": False, "errors": errs, "note": "fix these and call submit_analysis again"}
            return True, {"ok": True, "accepted": True, "remaining_errors": errs}
        out, _ = run_episode(self.worker, self.log, self.tb, TL.WORKER, "analysis", "r1", PR.worker_system("analysis", "submit_analysis", design=self.design),
                             self.with_images("analysis", PR.analysis_task(D)), TL.openai_tools(TL.WORKER, "analysis", [PR.SUBMIT_ANALYSIS]), {"submit_analysis": submit},
                             max_steps=self.cfg["steps"]["analysis"])
        a = out["final"]
        self.store.s["analysis"] = a
        errs = (out.get("final_feedback") or {}).get("remaining_errors", ["no analysis submitted"]) if a else ["no analysis submitted"]
        self.record["stages"]["analysis"] = {"submitted": bool(a), "rejections": rejected["n"], "remaining_errors": errs, "steps": out["steps"]}
        self.store.snapshot("analysis_done")
        self.save_record()

    # ------------------------------------------------------------------ review loop
    def review(self, stage, rnd, scope, worker_summary, summary, tb=None, log=None):
        tb, log = tb or self.tb, log or self.log
        ids = set(PR.rule_ids(stage))
        st = {"rejected": 0, "first_verdict": None}
        rev_mark = len(tb.calls)
        try:                                             # rules measured as not applicable or as passing cannot carry a FAIL verdict
            measured = {r["id"]: r["status"] for r in self.gate(stage, scope, tb)[0]}
        except Exception:
            measured = {}

        def submit(args):
            v = str(args.get("verdict", "")).upper()
            issues = args.get("issues") or []
            if st["first_verdict"] is None:
                st["first_verdict"] = v
            errs = []
            if v not in ("PASS", "FAIL"):
                errs.append("verdict must be PASS or FAIL")
            for i, it in enumerate(issues):
                if it.get("rule_id") not in ids:
                    errs.append(f"issue {i + 1}: rule_id '{it.get('rule_id')}' is not a principle of this stage. Allowed: {sorted(ids)}")
                if not str(it.get("measured", "")).strip() or not str(it.get("fix", "")).strip():
                    errs.append(f"issue {i + 1}: give the measured value and a concrete fix")
            if not any(c["role"] == TL.REVIEWER and c["tool"] == "check_rules" for c in tb.calls[rev_mark:]):
                errs.append("you have not measured anything: call check_rules for this stage first")
            if v == "PASS" and summary["hard_failures"]:
                errs.append(f"hard rules fail in the measurements: {summary['hard_failures']}. A layout with a failing hard rule cannot PASS; "
                            "report each of them as a major issue with its measured value")
            if v == "FAIL" and not issues:
                errs.append("a FAIL verdict needs at least one issue")
            if v == "PASS" and any(it.get("severity") == "major" for it in issues):
                errs.append("a PASS verdict cannot contain major issues; either the verdict is FAIL or the issue is minor")
            if v == "FAIL" and issues and not any(it.get("severity") == "major" for it in issues) and not summary["hard_failures"]:
                errs.append("a FAIL verdict needs at least one major issue. Every hard rule passes here. If one of your findings is serious enough "
                            "to block this stage (for example it breaks a requirement of the design), mark it major and say why; otherwise the "
                            "verdict is PASS and the findings stay as minor issues")
            if v == "FAIL" and not summary["hard_failures"]:
                wrong = [it for it in issues if it.get("severity") == "major" and measured.get(it.get("rule_id")) in ("N/A", "PASS")]
                if wrong and len(wrong) == len([it for it in issues if it.get("severity") == "major"]):
                    errs.append("your major issues cite rules that check_rules measured as " +
                                ", ".join(f"{it['rule_id']}: {measured[it['rule_id']]}" for it in wrong) +
                                ". N/A means the rule does not apply here (for example dummies are required only around MATCHED devices; an "
                                "unmatched capacitor or resistor needs none). A rule that passes or does not apply cannot fail the stage: "
                                "the verdict is PASS, or name a different, real problem")
            if errs and st["rejected"] < 2:
                st["rejected"] += 1
                return False, {"ok": False, "accepted": False, "errors": errs}
            return True, {"ok": True, "accepted": True, "format_errors": errs}
        out, _ = run_episode(self.reviewer, log, tb, TL.REVIEWER, stage, f"{scope or 'all'}_r{rnd}", PR.reviewer_system(stage, design=self.design),
                             self.with_images(stage, self.ticket_text(stage).replace("why this block is laid out again", "the worker was given this; judge the layout against it")
                                              + PR.review_task(self.design, stage, rnd, scope, worker_summary)),
                             TL.openai_tools(TL.REVIEWER, stage, [PR.SUBMIT_REVIEW]), {"submit_review": submit},
                             max_steps=self.cfg["steps"]["review"],
                             # a review that ends without a verdict fails the stage whatever the layout is like (2 of 4 floorplan
                             # reviews, 2026-11-30): the reviewer is told when a quarter of its calls is left, and again before the last two
                             wrap_up=(int(self.cfg["steps"]["review"]) * 3 // 4, int(self.cfg["steps"]["review"]) - 2))
        rv = out["final"] or {"verdict": "FAIL", "summary": "the reviewer did not submit a verdict within its step budget", "issues": []}
        rv["verdict"] = str(rv.get("verdict", "FAIL")).upper()
        rv["issues"] = [it for it in (rv.get("issues") or []) if it.get("rule_id") in ids]
        rv["first_verdict"] = st["first_verdict"]
        rv["submitted"] = bool(out["final"])
        rv["format_rejections"] = st["rejected"]
        log.event("review", stage=stage, scope=scope, round=rnd, verdict=rv["verdict"], first_verdict=st["first_verdict"],
                       issues=len(rv["issues"]))
        log.md(f"\n**REVIEW {stage} {scope or ''} round {rnd}: {rv['verdict']}** - {rv.get('summary', '')}\n\n" +
                    "\n".join(f"- [{it['rule_id']}] ({it.get('severity')}) {it.get('object')}: {it.get('problem')} Measured: {it.get('measured')}. Fix: {it.get('fix')}"
                              for it in rv["issues"]) + "\n")
        return rv

    def loop(self, stage, task_fn, scope=None, tb=None, log=None):
        """One review loop. With `tb` / `log` of a child toolbox it can run next to other loops (parallel placement):
        snapshots and rollbacks then concern only this loop's component."""
        own = tb is not None
        tb, log = tb or self.tb, log or self.log
        rounds, feedback, best, stalled = [], None, None, 0
        passed = False
        seen, fail_before, ended_by, last = {}, None, None, None       # layout signature -> (round, its review); the failing rules of the round before
        for rnd in range(1, self.cfg["max_rounds"] + 1):
            if self.deadline and time.time() > self.deadline and rounds:
                log.event("time_budget", stage=stage, scope=scope, rounds_done=len(rounds))
                ended_by = "time_budget"
                break
            with tb.lock:
                self.store.snapshot(f"{stage}_{scope or 'all'}_r{rnd}_start")
            fin = {"n": 0}

            def finish(args, _fin=fin):
                res, summ = self.gate(stage, scope, tb)
                _fin["n"] += 1
                if summ["hard_failures"] and _fin["n"] < 2:
                    bad = [{k: r.get(k) for k in ("id", "rule", "measured", "threshold", "object", "fix")} for r in res if r["status"] == "FAIL"]
                    return False, {"ok": False, "accepted": False, "hard_rules_failing": bad,
                                   "note": "fix them, then call finish_stage again. If you cannot fix one, call finish_stage again and explain why."}
                return True, {"ok": True, "accepted": True, "gate": summ["gate"], "hard_failures": summ["hard_failures"]}
            t0 = time.time()
            tb.new_episode()
            try:
                out, _ = run_episode(self.worker, log, tb, TL.WORKER, stage, f"{scope or 'all'}_r{rnd}", PR.worker_system(stage, design=self.design),
                                     self.with_images(stage, self.ticket_text(stage) + task_fn(feedback, rnd)), TL.openai_tools(TL.WORKER, stage, [PR.FINISH]), {"finish_stage": finish},
                                     max_steps=self.cfg["steps"][stage])
            except Exception as e:                               # never lose the run: keep the state, log, go on
                log.event("worker_error", stage=stage, error=repr(e), traceback=__import__("traceback").format_exc()[-1500:])
                out = {"final": None, "steps": 0, "ended": f"error: {e!r}"}
            if stage == "routing" and out.get("ended") != "finish_stage":      # stopped by the step limit or for going in circles:
                back = tb.restore_best_routing()                               # do not keep a state worse than the episode's best
                if back:
                    log.event("routing_restored_to_best", round=rnd, **back)
                    out["restored_to_best"] = back
            with tb.lock:
                put_back = last is not None and layout_signature(self.store.s, scope if own else None) == last[0]
            if put_back and self.cfg.get("stop_unchanged", True):              # the layout the round before left, already measured:
                res, summ = last[1], last[2]                                   # no second extraction and simulation of it
            else:
                res, summ = self.gate(stage, scope, tb)
            if stage == "routing" and summ["hard_failures"] and not put_back:  # worse than a layout this episode had checked: that one back
                back = tb.restore_best_checked(len(summ["hard_failures"]))
                if back:
                    log.event("routing_restored_to_checked", round=rnd, **back)
                    out["restored_to_checked"] = back
                    res, summ = self.gate(stage, scope, tb)
            with tb.lock:
                snap = self.store.snapshot(f"{stage}_{scope or 'all'}_r{rnd}_worker")
            # targets the layout still misses count between the hard failures and the warnings: a round that brings four missed
            # targets down to one is progress even though RT-16 fails in both
            miss = sum(len((r.get("measured") or {}).get("targets_failed") or []) for r in res if r.get("id") == "RT-16" and isinstance(r.get("measured"), dict))
            score = (len(summ["hard_failures"]), miss, len(summ["soft_warnings"]))
            stalled = 0 if (best is None or score < best[0]) else stalled + 1
            if best is None or score < best[0]:
                best = (score, snap, rnd)
            # did the round change anything? The layout as it is judged (after what was put back and what the engine finished)
            with tb.lock:
                sig = layout_signature(self.store.s, scope if own else None)
            fails = failing_signature(res)
            last = (sig, res, summ)
            same_layout = sig in seen
            unchanged = bool(self.cfg.get("stop_unchanged", True)) and rnd > 1 and \
                (same_layout or (bool(summ["hard_failures"]) and fails == fail_before))
            fail_before = fails
            if unchanged:
                k0, rv0 = seen[sig] if same_layout else (rounds[-1]["round"], rounds[-1]["review"])
                rv = {**rv0, "reused_from_round": rv0.get("reused_from_round") or k0,
                      "note": (f"the layout is the one of round {k0} again (the changes of this round were put back): not reviewed a second time"
                               if same_layout else "the same hard rules fail with the same measured values as after the round before: not reviewed again")}
                log.md(f"\n**{stage} {scope or ''} round {rnd}: nothing changed** - {rv['note']}. The stage ends here.\n")
            else:
                rv = self.review(stage, rnd, scope, (out.get("final") or {}).get("summary"), summ, tb, log)
                seen[sig] = (rnd, rv)
            passed = rv["verdict"] == "PASS" and summ["gate"] == "PASS"
            rounds.append({"round": rnd, "worker_steps": out["steps"], "worker_ended": out["ended"], "worker_seconds": round(time.time() - t0, 1),
                           **({"restored_to_best": out["restored_to_best"]} if out.get("restored_to_best") else {}),
                           **({"nothing_changed": "layout" if same_layout else "failing rules and their values", "reviewed": False} if unchanged else {}),
                           "round_seconds": round(time.time() - t0, 1),
                           "gate": summ, "review": rv,
                           "reviewer_agrees_with_gate": (rv["first_verdict"] == "PASS") == (summ["gate"] == "PASS") if rv["first_verdict"] else None,
                           "passed": passed})
            log.event("round", stage=stage, scope=scope, round=rnd, passed=passed, gate=summ["gate"], verdict=rv["verdict"])
            self.save_record()
            if passed:
                break
            if unchanged:
                ended_by = "nothing_changed"
                log.event("stalled", stage=stage, scope=scope, rounds_done=len(rounds), best_round=best[2],
                          why="the round changed nothing: " + ("the layout was put back" if same_layout else "the same hard rules fail with the same values"))
                break
            if self.cfg.get("stall_rounds") and stalled >= int(self.cfg["stall_rounds"]):
                # two rounds in a row without fewer hard failures, missed targets or warnings: more rounds of the same stage will
                # not help (the cause is elsewhere, e.g. in the placement); the best round is kept and the flow goes on
                log.event("stalled", stage=stage, scope=scope, rounds_done=len(rounds), best_round=best[2])
                ended_by = "stalled"
                break
            feedback = [dict(it) for it in rv["issues"]]
            cited = {(it.get("rule_id"), str(it.get("object"))) for it in feedback}
            for r in res:                                        # hard failures the reviewer did not mention
                if r["status"] == "FAIL" and not any(c[0] == r["id"] for c in cited):
                    feedback.append({"rule_id": r["id"], "object": r.get("object", stage), "problem": f"hard rule fails: {r['rule']}.",
                                     "measured": json.dumps(r["measured"])[:400], "fix": r.get("fix", ""), "severity": "major", "source": "gate"})
        remaining = []
        if not passed:
            with tb.lock:
                same = last is not None and layout_signature(self.store.s, scope if own else None) == last[0]
            res, summ = (last[1], last[2]) if same else self.gate(stage, scope, tb)      # nothing was changed since the round's gate
            now = (len(summ["hard_failures"]),
                   sum(len((r.get("measured") or {}).get("targets_failed") or []) for r in res if r.get("id") == "RT-16" and isinstance(r.get("measured"), dict)),
                   len(summ["soft_warnings"]))
            if best and now > best[0]:
                with tb.lock:
                    if own and scope:                        # other components may have changed meanwhile: put back only this one
                        self.store.restore_component(best[1], scope)
                    else:
                        self.store.restore(best[1])
                log.event("rollback", stage=stage, scope=scope, to_round=best[2], snapshot=best[1])
                res, summ = self.gate(stage, scope, tb)
            remaining = [{k: r.get(k) for k in ("id", "status", "rule", "measured", "threshold", "object")} for r in res if r["status"] in ("FAIL", "WARN")]
            log.event("limit_reached", stage=stage, scope=scope, remaining=[r["id"] for r in remaining])
        return {"passed": passed, "rounds": rounds, "n_rounds": len(rounds), "remaining_issues": remaining,
                "ended_by": "passed" if passed else (ended_by or "rounds_used_up"),
                "rolled_back_to_round": best[2] if (not passed and best and best[2] != len(rounds)) else None}

    def refine(self, stage, scope=None, tb=None, log=None):
        """Refinement rounds of one stage (budget cfg["refine"][stage]). Each round: the worker sees the cost, its parts and the
        largest losses and changes the layout; the round is kept if no hard rule fails and the cost fell by 0.5 % or more,
        otherwise the snapshot from before the round is restored. Stops after cfg["refine_patience"] rounds without a gain."""
        n = int(self.cfg["refine"].get(stage, 0) or 0)
        out = {"budget": n, "rounds": [], "how": RF.explain(stage)}
        if n <= 0:
            return out
        own = tb is not None
        tb, log = tb or self.tb, log or self.log
        res, summ = self.gate(stage, scope, tb)
        if summ["hard_failures"]:
            out["skipped"] = f"hard rules fail ({summ['hard_failures']}): nothing to refine"
            return out
        with tb.lock:
            c = RF.cost(tb, stage, scope)
        base = dict(c["raw"])
        tb.cost_base = {**getattr(tb, "cost_base", {}), (stage, scope): base}
        out["start"] = {"cost": RF.score(base, base, stage), "parts": base}
        if out["start"]["cost"] <= 0:
            out["skipped"] = "the cost is already 0: nothing to gain"
            return out
        steps = int(self.cfg.get("refine_steps") or max(12, self.cfg["steps"][stage] // 2))
        misses = 0
        for k in range(1, n + 1):
            if self.deadline and time.time() > self.deadline:
                out["stopped"] = "time budget"
                break
            with tb.lock:
                snap = self.store.snapshot(f"{stage}_{scope or 'all'}_refine{k}_start")
                cb = RF.cost(tb, stage, scope)
            before = RF.score(cb["raw"], base, stage)
            t0 = time.time()
            log.md(f"\n\n## Refinement {stage} {scope or ''} round {k} of {n}: cost {before}\n")
            try:
                ep, _ = run_episode(self.worker, log, tb, TL.WORKER, stage, f"{scope or 'all'}_refine{k}", PR.worker_system(stage, refine=True, design=self.design),
                                    PR.refine_task(self.design.name, stage, k, n, before, cb, RF.explain(stage), scope),
                                    TL.openai_tools(TL.WORKER, stage, [PR.FINISH]),
                                    {"finish_stage": lambda a: (True, {"ok": True, "accepted": True, "note": "the harness now measures the cost"})},
                                    max_steps=steps)
            except Exception as e:
                log.event("worker_error", stage=stage, error=repr(e), traceback=__import__("traceback").format_exc()[-1500:])
                ep = {"steps": 0, "ended": f"error: {e!r}"}
            res, summ = self.gate(stage, scope, tb)
            with tb.lock:
                ca = RF.cost(tb, stage, scope)
            after = RF.score(ca["raw"], base, stage) if ca["raw"] else 1e9
            keep = not summ["hard_failures"] and before > 0 and after <= before * (1 - RF.MIN_GAIN)
            if not keep:
                with tb.lock:
                    if own and scope:
                        self.store.restore_component(snap, scope)
                    else:
                        self.store.restore(snap)
            out["rounds"].append({"round": k, "cost_before": before, "cost_after": after, "parts_before": cb["raw"], "parts_after": ca["raw"],
                                  "hard_failures_after": summ["hard_failures"], "kept": keep, "worker_steps": ep.get("steps"),
                                  "worker_ended": ep.get("ended"), "seconds": round(time.time() - t0, 1)})
            log.event("refine", stage=stage, scope=scope, round=k, cost_before=before, cost_after=after, kept=keep)
            log.md(f"\n**REFINEMENT {stage} {scope or ''} round {k}: cost {before} -> {after}: {'kept' if keep else 'put back'}**\n")
            misses = 0 if keep else misses + 1
            if misses >= int(self.cfg.get("refine_patience", 1)):
                break
        with tb.lock:
            cf = RF.cost(tb, stage, scope)
        out["end"] = {"cost": RF.score(cf["raw"], base, stage), "parts": cf["raw"]}
        out["kept_rounds"] = sum(1 for r in out["rounds"] if r["kept"])
        return out

    # ------------------------------------------------------------------ stages 2-4
    def floorplan(self):
        self.set_stage("floorplan")
        r = None
        if int(self.cfg.get("floorplan_candidates") or 1) > 1:
            try:
                r = self.floorplan_candidates()
            except Exception as e:                           # never lose the run: the loop with one worker per round takes over
                self.log.event("floorplan_candidates_error", error=repr(e)[:400], traceback=__import__("traceback").format_exc()[-1500:])
        if r is None:
            r = self.loop("floorplan", lambda fb, rnd: PR.floorplan_task(self.design, self.store.s, fb, rnd))
        r["refinement"] = self.refine("floorplan")
        self._complete_floorplan()
        for c in self.store.s["components"].values():
            c["fixed"] = True
        self.store.s["floorplan_approved"] = r["passed"]
        r["metrics"] = M.floorplan(self.eng)
        r["arrangements_tried"] = len(self.tb.arrangements) + sum(c.get("arrangements") or 0 for x in r["rounds"] for c in x.get("candidates", []))
        self.record["stages"]["floorplan"] = r
        self.store.snapshot("floorplan_done")
        self.save_record()

    # ------------------------------------------------------------------ floorplan candidates
    # hard floorplan rules that measure a number against a limit (utilization, aspect ratio, symmetry error). The other hard
    # rules say whether the floorplan is one at all (every device placed, no overlap, labels followed, ...)
    FP_QUALITY = ("FP-04", "FP-05", "FP-08")

    @staticmethod
    def _fp_key(c, base):
        """How good a candidate floorplan is, smaller is better:
            devices without a component and components without a box,
            hard rules failing that make it no floorplan at all (all but FP_QUALITY),
            0 when no hard rule fails, else 1,
            warnings (when no hard rule fails),
            the cost of refine.py (area with the routing channel + half the wire estimate, relative to `base`), 1.5 times as
            much for every failing rule of FP_QUALITY.
        Floorplans that fail a quality rule are ranked by that weighted cost and not by the number of failing rules: a symmetric
        floorplan of 126,000 um2 (16 % used) was taken before an asymmetric one of 47,000 um2 because one rule fewer failed, and
        the router then needed 23 minutes (ldo_rinconmora1998, 2026-11-30)."""
        raw = c.get("cost_raw") or {}
        cost = RF.score(raw, base, "floorplan") if (raw and base) else 1e9
        hard = c["gate"]["hard_failures"]
        nq = sum(1 for x in hard if x in Run.FP_QUALITY)
        return (int(c.get("incomplete", 10 ** 6)), len(hard) - nq, int(bool(hard)), 0 if hard else len(c["gate"]["soft_warnings"]),
                round(cost * 1.5 ** nq, 4) if cost < 1e9 else cost)

    def candidate_episode(self, spec):
        """One candidate of a floorplan round, in a process of its own (ola.fpcand): the worker's episode on the state this run was
        started with (cfg["start_state"]), then the rule gate and the cost. -> the record the parent run ranks the candidates by."""
        stage, rnd, k, n = "floorplan", spec["round"], spec["k"], spec["n"]
        self.set_stage(stage)
        tb, log = self.tb, self.log
        fin = {"n": 0}

        def finish(args):
            res, summ = self.gate(stage, None, tb)
            fin["n"] += 1
            if summ["hard_failures"] and fin["n"] < 2:
                bad = [{x: r.get(x) for x in ("id", "rule", "measured", "threshold", "object", "fix")} for r in res if r["status"] == "FAIL"]
                return False, {"ok": False, "accepted": False, "hard_rules_failing": bad,
                               "note": "fix them, then call finish_stage again. If you cannot fix one, call finish_stage again and explain why."}
            return True, {"ok": True, "accepted": True, "gate": summ["gate"], "hard_failures": summ["hard_failures"]}
        t0 = time.time()
        tb.new_episode()
        task = self.ticket_text(stage) + PR.floorplan_task(self.design, self.store.s, spec.get("feedback"), rnd) \
            + PR.floorplan_direction(k, n, bool(spec.get("optimise")))
        try:
            out, _ = run_episode(self.worker, log, tb, TL.WORKER, stage, f"all_r{rnd}_c{k}", PR.worker_system(stage, design=self.design),
                                 self.with_images(stage, task), TL.openai_tools(TL.WORKER, stage, [PR.FINISH]), {"finish_stage": finish},
                                 max_steps=max(12, int(self.cfg["steps"][stage] * float(self.cfg.get("floorplan_optimize_steps", 0.7))))
                                 if spec.get("optimise") else self.cfg["steps"][stage])
        except Exception as e:
            log.event("worker_error", stage=stage, error=repr(e), traceback=__import__("traceback").format_exc()[-1500:])
            out = {"final": None, "steps": 0, "ended": f"error: {e!r}"}
        res, summ = self.gate(stage, None, tb)
        m = M.floorplan(self.eng)
        try:
            raw = RF.cost(tb, stage)["raw"]
        except Exception:
            raw = {}
        state = os.path.join(self.run_dir, "state.json")
        json.dump(self.store.s, open(state, "w"))
        from . import llm as LM
        return {"round": rnd, "k": k, "steps": out["steps"], "ended": out["ended"], "summary": (out.get("final") or {}).get("summary"),
                "seconds": round(time.time() - t0, 1), "gate": summ,
                "failing": [{x: r.get(x) for x in ("id", "rule", "measured", "threshold", "object", "fix")} for r in res if r["status"] == "FAIL"],
                "cost_raw": raw, "incomplete": len(m["unassigned_devices"]) + len(m["components_without_box"]) + (0 if self.store.s["components"] else 10 ** 6),
                "metrics": {x: m.get(x) for x in ("width_um", "height_um", "area_um2", "utilization", "aspect_ratio")},
                "components": len(self.store.s["components"]), "arrangements": len(tb.arrangements), "state": state,
                "tokens": log.tokens, "tool_counts": log.tool_counts, "llm": LM.status(), "arrange_search": dict(tb.arrange_stats)}

    @staticmethod
    def _stopped_candidate(d, rnd, k, why, seconds):
        """The record of a worker that was stopped before it finished: no floorplan, but what it spent (from its call logs),
        so that the tokens of a stopped worker count in the run like those of any other."""
        tok, tools, st = {}, {}, {"calls": 0, "input": 0, "cached": 0, "output": 0, "reasoning": 0}
        for name in ("llm_calls.jsonl", "tool_calls.jsonl"):
            try:
                lines = open(os.path.join(d, name)).read().splitlines()
            except OSError:
                continue
            for line in lines:
                try:
                    e = json.loads(line)
                except Exception:
                    continue
                role = e.get("role", "worker")
                if name.startswith("tool"):
                    tools[f"{role}:{e.get('tool')}"] = tools.get(f"{role}:{e.get('tool')}", 0) + 1
                    continue
                u = e.get("usage") or {}
                t = tok.setdefault(role, {"prompt": 0, "completion": 0, "calls": 0, "seconds": 0.0, "cached_tokens": 0})
                t["prompt"] += u.get("prompt_tokens") or 0
                t["completion"] += u.get("completion_tokens") or 0
                t["cached_tokens"] += u.get("cached_tokens") or 0
                t["calls"] += 1
                t["seconds"] = round(t["seconds"] + (e.get("seconds") or 0), 2)
                st["calls"] += 1
                st["input"] += u.get("prompt_tokens") or 0
                st["cached"] += u.get("cached_tokens") or 0
                st["output"] += u.get("completion_tokens") or 0
        return {"round": rnd, "k": k, "stopped_early": why, "seconds": seconds, "steps": st["calls"], "ended": "stopped by the round",
                "tokens": tok, "tool_counts": tools, "llm": st}

    def _run_candidates(self, rnd, start, feedback, optimise, accept=None):
        """Start the workers of one floorplan round, each as a process of its own on a copy of the layout state `start`
        (python -m ola.fpcand <spec>), and wait for them. -> their records, in the order of their number.

        The round does not always wait for every worker (their times differ by a factor of two to eight):
          * `accept(record)` true for a finished worker (a floorplan that meets all hard rules and can be taken): the round ends
            there, the workers still running are stopped (cfg["floorplan_first_pass"]);
          * all workers but one are done and none was accepted: the last one gets until cfg["floorplan_straggler"] times the
            time the round has taken so far, at least 20 s more.
        A stopped worker has no floorplan; its tokens and calls are counted from its logs (_stopped_candidate)."""
        import signal, subprocess, sys, threading
        from . import llm as LM
        n = int(self.cfg["floorplan_candidates"])
        first_pass, strag = bool(self.cfg.get("floorplan_first_pass", True)) and accept is not None, float(self.cfg.get("floorplan_straggler") or 0)
        ctl = {"lock": threading.Lock(), "t0": time.time(), "done": 0, "stop_at": None, "why": None}

        def finished(c):
            with ctl["lock"]:
                ctl["done"] += 1
                if ctl["stop_at"] is not None and ctl["why"].startswith("worker"):
                    return
                now = time.time()
                ok = False
                if first_pass and c.get("gate"):
                    try:
                        ok = bool(accept(c))
                    except Exception:
                        ok = False
                if ok:
                    ctl["stop_at"], ctl["why"] = now, f"worker {c['k']} had a floorplan that meets all hard rules after {now - ctl['t0']:.0f} s: the round ended there"
                elif strag > 0 and n >= 3 and ctl["done"] == n - 1 and ctl["stop_at"] is None:
                    el = now - ctl["t0"]
                    ctl["stop_at"] = ctl["t0"] + max(el * strag, el + float(self.cfg.get("floorplan_straggler_min_s", 20.0)))
                    ctl["why"] = f"the other {n - 1} workers were done after {el:.0f} s; this one was given until {ctl['stop_at'] - ctl['t0']:.0f} s"
        left = (LM.BUDGET["limit"] - LM.BUDGET["used"]) if LM.BUDGET["limit"] is not None else None
        t_left = (self.deadline - time.time()) if self.deadline else None
        cfg = {k: v for k, v in self.cfg.items() if k not in ("start_state",)}

        def one(k):
            d = os.path.join(self.run_dir, "floorplan_candidates", f"r{rnd}_c{k}")
            shutil.rmtree(d, ignore_errors=True)
            os.makedirs(d)
            spec = {"design_name": self.design.name, "design_path": os.path.join(self.design.d["_dir"], "design.json"), "dir": d,
                    "round": rnd, "k": k, "n": n, "optimise": optimise, "feedback": feedback,
                    "token_budget": (max(left, 0) / n) if left is not None else None,
                    "cfg": {**cfg, "start_state": start, "floorplan_candidates": 1, "arrange_cache": self.tb.arrange_cache,
                            "worker_temperature": round(min(1.0, float(self.cfg["worker_temperature"]) + 0.15 * (k - 1)), 2),
                            "time_limit_s": max(60.0, t_left) if t_left is not None else None}}
            json.dump(spec, open(os.path.join(d, "spec.json"), "w"), indent=1, default=str)
            t0 = time.time()
            with open(os.path.join(d, "process.log"), "w") as lf:
                p = subprocess.Popen((getattr(self, "candidate_cmd", None) or [sys.executable, "-m", "ola.fpcand"]) + [os.path.join(d, "spec.json")], cwd=C.ROOT, env=C.child_env(),
                                     stdout=lf, stderr=subprocess.STDOUT, start_new_session=True)
                stopped = None
                while True:
                    try:
                        p.wait(timeout=0.5)
                        break
                    except subprocess.TimeoutExpired:
                        now = time.time()
                        if now - t0 > C.FP_CANDIDATE_SECONDS:
                            stopped = f"the time limit of a worker ({C.FP_CANDIDATE_SECONDS:g} s)"
                        elif ctl["stop_at"] is not None and now >= ctl["stop_at"]:
                            stopped = ctl["why"]
                        if stopped:
                            try:
                                os.killpg(p.pid, signal.SIGKILL)
                            except Exception:
                                pass
                            p.wait()
                            break
            rp = os.path.join(d, "result.json")
            c = None
            if os.path.exists(rp):
                try:
                    c = json.load(open(rp))                     # also when it finished just as it was stopped
                except Exception:
                    c = None
            if c is None and stopped:
                c = self._stopped_candidate(d, rnd, k, stopped, round(time.time() - t0, 1))
            elif c is None:
                tail = open(os.path.join(d, "process.log")).read()[-600:]
                c = {"round": rnd, "k": k, "error": f"the candidate's process ended without a result (exit code {p.returncode}): {tail}", "seconds": round(time.time() - t0, 1)}
            c["dir"] = os.path.relpath(d, self.run_dir)
            if not stopped:
                finished(c)
            # what the candidate spent counts in this run: tokens per role, tool calls, the process's token budget, the event list
            with self._rec_lock:
                for role, u in (c.get("tokens") or {}).items():
                    tot = self.log.tokens.setdefault(role, {"prompt": 0, "completion": 0, "calls": 0, "seconds": 0.0})
                    for x, v in u.items():
                        tot[x] = round(tot.get(x, 0) + v, 2) if x == "seconds" else tot.get(x, 0) + v
                for x, v in (c.get("tool_counts") or {}).items():
                    self.log.tool_counts[x] = self.log.tool_counts.get(x, 0) + v
                st = c.get("llm") or {}
                with LM._LOCK:
                    for x in ("calls", "input", "cached", "output", "reasoning"):
                        LM.BUDGET[x] += st.get(x) or 0
                    LM.BUDGET["used"] += (st.get("input") or 0) + (st.get("output") or 0)
                if st.get("fatal_error") and not LM.FATAL:
                    LM.FATAL = st["fatal_error"]
            try:                                             # its episode and calls become part of this run's own logs
                from . import fpcand as FC

                def number():
                    with self.log._lock:
                        root = getattr(self.log, "_parent", self.log)
                        root.n_episode += 1
                        return f"{root.n_episode:03d}"
                with self.log._lock:
                    FC.merge_logs(self.run_dir, d, f"r{rnd}_c{k}", round(t0 - self.log.t0, 2), number)
            except Exception as e:
                self.log.event("candidate_logs_not_merged", round=rnd, k=k, error=repr(e)[:200])
            return c
        with ThreadPoolExecutor(n) as ex:
            return list(ex.map(one, range(1, n + 1)))

    def floorplan_candidates(self):
        """The floorplan stage with several workers at once (cfg["floorplan_candidates"], each a process of its own so that their
        arrangement searches run side by side):
            round 1                 every worker makes a floorplan in a different way (prompts.FP_DIRECTIONS); the best one by the
                                    rules and the cost is put in place and reviewed (one review per round, of the best only)
            rounds 2 .. 1 + R       only when the best one does not pass (R = cfg["floorplan_optimize"]): every worker starts from
                                    that best floorplan with the findings of the review and of the rule gate
        The record has the shape of `loop`'s, with the candidates of every round. None when no candidate process gave a result
        (the caller then runs the loop with one worker)."""
        stage, tb, log = "floorplan", self.tb, self.log
        n, R = int(self.cfg["floorplan_candidates"]), int(self.cfg.get("floorplan_optimize", 3))
        rounds, feedback, best, base, rv, passed, stalled, hard_before, ended_by = [], None, None, None, None, False, 0, None, None
        search = {"searched": 0, "reused": 0, "waited": 0, "seconds_searching": 0.0, "seconds_saved": 0.0}
        changed = lambda c: best is None or json.load(open(c["state"]))["components"] != json.load(open(best["state"]))["components"]
        # a changed floorplan takes the place of the best one (reviewed, not passed) when it is better by the rules, or equal by
        # the rules and at most 10 % costlier: the findings of a review are often not what the rules measure
        better = lambda k1, k0: tuple(k1[:4]) < tuple(k0[:4]) or (tuple(k1[:4]) == tuple(k0[:4]) and k1[4] <= 1.10 * k0[4])

        def accept(c):
            """A worker's floorplan that ends the round at once: complete, no hard rule failing, and it can be taken."""
            if c.get("incomplete") or c["gate"]["hard_failures"] or not (c.get("state") and os.path.exists(c["state"])):
                return False
            return best is None or (changed(c) and better(self._fp_key(c, base), best["key"]))
        show = lambda c: {x: c.get(x) for x in ("k", "dir", "steps", "ended", "seconds", "incomplete", "components", "arrangements", "metrics", "cost_raw", "summary", "error", "stopped_early", "arrange_search")} \
            | ({"hard_failures": c["gate"]["hard_failures"], "soft_warnings": c["gate"]["soft_warnings"]} if c.get("gate") else {})
        for rnd in range(1, R + 2):
            if self.deadline and time.time() > self.deadline and rounds:
                log.event("time_budget", stage=stage, rounds_done=len(rounds))
                break
            with tb.lock:
                start = self.store.snapshot(f"{stage}_all_r{rnd}_start")
            t0 = time.time()
            log.md(f"\n\n## Floorplan round {rnd}: {n} workers at once, " + ("each in a different way" if rnd == 1 else "each improving the best floorplan so far") + "\n")
            cands = self._run_candidates(rnd, start, feedback, rnd > 1, accept)
            for c in cands:
                for x, v in (c.get("arrange_search") or {}).items():
                    search[x] = round(search[x] + v, 1)
            good = [c for c in cands if c.get("gate") and c.get("state") and os.path.exists(c["state"])]
            if not good and best is None:
                log.event("floorplan_candidates_none", round=rnd, errors=[str(c.get("error"))[:200] for c in cands])
                return None
            if base is None:
                base = next((dict(c["cost_raw"]) for c in sorted(good, key=lambda c: self._fp_key(c, None)) if c.get("cost_raw")), None)
            for c in good:
                c["key"] = list(self._fp_key(c, base))
            # a worker that hands back the floorplan it was given has made nothing new
            fresh = [c for c in good if changed(c)]
            win = min(fresh, key=lambda c: c["key"]) if fresh else None
            took = False
            if win is not None and best is None:
                took = True
            elif win is not None:
                took = better(win["key"], best["key"])
            if took:
                best, stalled = win, 0
                with tb.lock:
                    self.store.restore(best["state"])
            else:
                stalled += 1
            res, summ = self.gate(stage, None, tb)
            with tb.lock:
                self.store.snapshot(f"{stage}_all_r{rnd}_worker")
            line = lambda c: (f"| {c['k']} | {c.get('steps')} | {c.get('seconds')} | " + (f"{c['error'][:80]} | | | | |" if c.get("error") else
                              f"stopped: {c['stopped_early']} | | | | |" if not c.get("gate") else
                              f"{len(c['gate']['hard_failures'])} {c['gate']['hard_failures']} | {len(c['gate']['soft_warnings'])} | "
                              f"{(c.get('metrics') or {}).get('width_um')} x {(c.get('metrics') or {}).get('height_um')} | {(c.get('cost_raw') or {}).get('area_um2')} | "
                              f"{(c.get('key') or [None] * 5)[4]} |") + (" **taken**" if (took and c is win) else ""))
            log.md("| worker | steps | seconds | hard rules failing | warnings | outline um | area with channel um2 | cost | |\n|---|---|---|---|---|---|---|---|---|\n"
                   + "\n".join(line(c) for c in cands) + f"\n\nEach worker's transcript: `floorplan_candidates/r{rnd}_c<k>/transcript.md`.\n")
            log.event("floorplan_candidates", round=rnd, taken=best["k"] if took else None, keys={c["k"]: c.get("key") for c in cands},
                      seconds=round(time.time() - t0, 1), stopped_early={c["k"]: c["stopped_early"] for c in cands if c.get("stopped_early")})
            # an improvement round after which as many hard rules fail as before: no worker could mend them, the stage ends here
            hard_now = len(summ["hard_failures"])
            no_gain = bool(self.cfg.get("floorplan_stop_no_gain", True)) and rnd > 1 and hard_now > 0 and hard_before is not None and hard_now >= hard_before
            hard_before = hard_now
            if no_gain and rv is not None:
                rv = {**rv, "reused_from_round": rv.get("reused_from_round") or (rounds[-1]["round"] if rounds else None),
                      "note": "not reviewed again: the hard rules still fail and the stage ends with this round"}
                log.md(f"\nRound {rnd} removed no hard-rule failure ({summ['hard_failures']} still fail): the floorplan stage ends here.\n")
            elif took or rv is None:
                rv = self.review(stage, rnd, None, best.get("summary"), summ, tb, log)
            else:
                rv = {**rv, "reused_from_round": rounds[-1]["round"] if rounds else None}
                log.md(f"\nNo worker of round {rnd} made a floorplan that is better than the one in place: the review of that one stands.\n")
            passed = rv["verdict"] == "PASS" and summ["gate"] == "PASS"
            rounds.append({"round": rnd, "worker_steps": (win or best).get("steps"), "worker_ended": (win or best).get("ended"),
                           "worker_seconds": round(max([c.get("seconds") or 0 for c in cands] + [0]), 1),
                           "sum_of_candidate_seconds": round(sum(c.get("seconds") or 0 for c in cands), 1), "round_seconds": round(time.time() - t0, 1),
                           "candidates": [show(c) for c in cands], "taken": best["k"] if took else None, "gate": summ, "review": rv,
                           "workers_stopped_early": sum(1 for c in cands if c.get("stopped_early")),
                           "reviewer_agrees_with_gate": (rv["first_verdict"] == "PASS") == (summ["gate"] == "PASS") if rv.get("first_verdict") else None,
                           "passed": passed})
            log.event("round", stage=stage, scope=None, round=rnd, passed=passed, gate=summ["gate"], verdict=rv["verdict"])
            self.save_record()
            if passed:
                break
            if no_gain:
                ended_by = "no_hard_rule_removed"
                log.event("stalled", stage=stage, rounds_done=len(rounds), best_round=best["round"], why="an improvement round removed no hard-rule failure")
                break
            if stalled >= 2:                                     # two rounds in a row in which no worker made anything better. (One such
                ended_by = "stalled"                             # round is not the end: of 19 measured 2026-11-30, one was followed by a
                log.event("stalled", stage=stage, rounds_done=len(rounds), best_round=best["round"])    # floorplan that passed)
                break
            feedback = [dict(it) for it in rv["issues"]]
            for r in res:                                        # hard failures the reviewer did not mention
                if r["status"] == "FAIL" and not any(it.get("rule_id") == r["id"] for it in feedback):
                    feedback.append({"rule_id": r["id"], "object": r.get("object", stage), "problem": f"hard rule fails: {r['rule']}.",
                                     "measured": json.dumps(r["measured"])[:400], "fix": r.get("fix", ""), "severity": "major", "source": "gate"})
        remaining, guard = [], None
        if not passed and best is not None:
            guard = self._fp_search_guard(best, base, better)
        if not passed:
            res, summ = self.gate(stage, None, tb)
            remaining = [{k: r.get(k) for k in ("id", "status", "rule", "measured", "threshold", "object")} for r in res if r["status"] in ("FAIL", "WARN")]
            log.event("limit_reached", stage=stage, scope=None, remaining=[r["id"] for r in remaining])
        return {"passed": passed, "rounds": rounds, "n_rounds": len(rounds), "remaining_issues": remaining, "rolled_back_to_round": None,
                "workers_per_round": n, "optimise_rounds_allowed": R,
                "ended_by": "passed" if passed else (ended_by or "rounds_used_up"), "arrangement_search": search, "search_guard": guard,
                "workers_stopped_early": sum(x["workers_stopped_early"] for x in rounds),
                "taken_from": {"round": best["round"], "worker": best["k"]} if best else None,
                "wall_clock_s": round(sum(x["round_seconds"] for x in rounds), 1),
                "sum_of_candidate_seconds": round(sum(x["sum_of_candidate_seconds"] for x in rounds), 1)}

    def _fp_search_guard(self, best, base, better):
        """The floorplan stage ends without a pass and hard rules still fail: the floorplan that goes on to placement must not
        be worse than what the arrangement search finds from the same components by itself (a few seconds). Its best option is
        put in place, measured like a candidate, and kept only when it is better by the ranking of the candidates."""
        stage, tb, log = "floorplan", self.tb, self.log
        res, summ = self.gate(stage, None, tb)
        if not summ["hard_failures"] or len(self.store.s["components"]) < 2:
            return None
        t0 = time.time()
        out = {"taken": False}
        with tb.lock:
            snap = self.store.snapshot(f"{stage}_all_before_search_guard")
            m0 = M.floorplan(self.eng)
            out["before"] = {"hard_failures": summ["hard_failures"], **{x: m0.get(x) for x in ("width_um", "height_um", "area_um2", "utilization")}}
            pick = None                                          # (key, option number, gate summary, metrics)
            try:
                n_opt = len(tb.t_arrange_options(max_options=6)["options"])
                for k in range(1, n_opt + 1):                    # the tool lists its options by the NUMBER of failing rules first:
                    self.store.restore(snap)                     # every one is measured with the ranking of the candidates
                    r = tb.t_arrange_options(max_options=6, apply=k)
                    if "note_on_apply" in r:                     # the floorplan as it is
                        continue
                    res1, summ1 = self.gate(stage, None, tb)
                    m1 = M.floorplan(self.eng)
                    k1 = self._fp_key({"gate": summ1, "cost_raw": RF.cost(tb, stage)["raw"],
                                       "incomplete": len(m1["unassigned_devices"]) + len(m1["components_without_box"])}, base)
                    if pick is None or tuple(k1) < tuple(pick[0]):
                        pick = (k1, k, summ1, m1)
                if pick is not None:
                    k1, k, summ1, m1 = pick
                    out["after"] = {"option": k, "hard_failures": summ1["hard_failures"], **{x: m1.get(x) for x in ("width_um", "height_um", "area_um2", "utilization")}}
                    out["keys"] = {"before": list(best["key"]), "after": list(k1)}
                    out["taken"] = bool(tuple(k1[:4]) < tuple(best["key"][:4]) or (tuple(k1[:4]) == tuple(best["key"][:4]) and k1[4] <= 0.9 * best["key"][4]))
                self.store.restore(snap)
                if out["taken"]:
                    tb.t_arrange_options(max_options=6, apply=pick[1])
            except Exception as e:
                out["error"], out["taken"] = repr(e)[:300], False
            if not out["taken"]:
                self.store.restore(snap)
            else:
                self.store.snapshot(f"{stage}_all_search_guard")
        out["seconds"] = round(time.time() - t0, 1)
        log.event("floorplan_search_guard", **{k: v for k, v in out.items() if k != "keys"})
        if out["taken"]:
            b, a = out["before"], out["after"]
            log.md(f"\nThe stage ends without a pass. The arrangement search finds a better floorplan from the same components "
                   f"({b['width_um']} x {b['height_um']} um, failing {b['hard_failures']} -> {a['width_um']} x {a['height_um']} um, failing {a['hard_failures']}): it is put in place.\n")
        return out

    def _complete_floorplan(self):
        """Fallback so the flow can continue: unassigned devices and unplaced components are completed by a fixed rule.
        Every use is recorded in the report."""
        s, D = self.store.s, self.design
        m = M.floorplan(self.eng)
        if (m["unassigned_devices"] or m["components_without_box"]) and not self.cfg.get("model_free_fallback"):
            # completing a floorplan by rule is a model-free step: off unless asked for (run.py / run_pll.py --model-free)
            why = f"the agents left the floorplan incomplete (unassigned devices {m['unassigned_devices'][:6]}, components without a box {m['components_without_box'][:6]})"
            self.record["fallbacks"].append(why + "; the rule-based completion is off")
            self.save_record()
            raise RuntimeError(why)
        if m["unassigned_devices"]:
            groups = {}
            for d in m["unassigned_devices"]:
                u = D.units[d]
                groups.setdefault((u["type"], tuple(u["size"]), u["body"], u.get("top")), []).append(d)
            for i, devs in enumerate(groups.values()):
                name = f"AUTO{i}"
                self.tb.stage = "floorplan"
                self.tb.call("worker", "create_component", {"name": name, "devices": devs})
                self.tb.call("worker", "make_array", {"component": name, "pattern": "common_centroid", "dummies": True})
                if D.units[devs[0]]["type"] != "pnp":
                    self.tb.call("worker", "add_tap", {"component": name})
                self.record["fallbacks"].append(f"floorplan: devices {devs} were unassigned; created component {name} by rule")
        for n, c in s["components"].items():
            if not c.get("box"):
                bb = [x["box"] for x in s["components"].values() if x.get("box")]
                y = max((b["y"] + b["h"] for b in bb), default=0.0) + (1.3 if bb else 0.0)
                self.tb.call("worker", "set_box", {"component": n, "x": 0.0, "y": round(y, 2)})
                self.record["fallbacks"].append(f"floorplan: component {n} had no box; stacked on top by rule")

    def placement(self):
        self.set_stage("placement")
        s, D = self.store.s, self.design
        matched = D.matched_devices()

        def prio(n):
            c = s["components"][n]
            from .design import terminals
            sens = any(D.nets[net]["sensitive"] for d in c["devices"] for x in D.units[d]["members"] for net in terminals(D.devices[x]).values())
            return (not any(d in matched for d in c["devices"]), not sens, n)
        order = sorted(s["components"], key=prio)
        par = max(1, min(int(self.cfg.get("parallel_placement", 1)), len(order)))
        out = {"order": order, "parallel_workers": par, "components": {}}
        t_stage = time.time()
        self.log.md(f"\nPlacing {len(order)} components with {par} worker / reviewer pair(s) at a time, matched and sensitive first: {order}. "
                    "Each component has its own transcript: " + ", ".join(f"`transcript_{cn}.md`" for cn in order) + "\n")

        def one(cn):
            """Worker + reviewer loop of one component. Its box is fixed and it can only change its own component, so the loops
            of different components do not depend on each other."""
            t0 = time.time()
            tb = self.tb.child(cn)
            tb.parallel = par > 1
            tb.log.event("stage", stage="placement", component=cn)
            tb.log.md(f"\n\n# Stage: placement ({cn})\n")
            try:
                r = self.loop("placement", lambda fb, rnd: PR.placement_task(self.design, self.store.s, cn, fb, rnd, parallel=par > 1),
                              scope=cn, tb=tb, log=tb.log)
            except Exception as e:                           # one failing agent must not stop the others
                tb.log.event("placement_error", component=cn, error=repr(e))
                r = {"passed": False, "rounds": [], "n_rounds": 0, "remaining_issues": [{"id": "error", "status": "FAIL", "rule": repr(e)}],
                     "rolled_back_to_round": None}
            try:
                r["refinement"] = self.refine("placement", scope=cn, tb=tb, log=tb.log)
            except Exception as e:
                tb.log.event("refine_error", component=cn, error=repr(e))
            with tb.lock:
                r["metrics"] = M.component(self.eng, cn)
                s["placement_done"].append(cn)
                self.store.snapshot(f"placement_{cn}_done")
            r["seconds"] = round(time.time() - t0, 1)
            r["started_s"], r["finished_s"] = round(t0 - t_stage, 1), round(time.time() - t_stage, 1)
            with self._rec_lock:
                out["components"][cn] = r
                self.record["stages"]["placement"] = out
                self._save_record()
            return cn
        if par == 1:
            for cn in order:
                self.tb.current_component = cn
                one(cn)
        else:
            with ThreadPoolExecutor(par) as ex:              # submitted in priority order: the first `par` start at once
                list(ex.map(one, order))
        self.set_stage("placement", None)
        out["components"] = {cn: out["components"][cn] for cn in order if cn in out["components"]}
        out["passed"] = all(v["passed"] for v in out["components"].values())
        out["n_rounds"] = sum(v["n_rounds"] for v in out["components"].values())
        out["wall_clock_s"] = round(time.time() - t_stage, 1)
        out["sum_of_component_seconds"] = round(sum(v["seconds"] for v in out["components"].values()), 1)
        out["speedup_vs_one_at_a_time"] = round(out["sum_of_component_seconds"] / max(out["wall_clock_s"], 1e-9), 2)
        self.record["stages"]["placement"] = out
        self.save_record()

    def compaction(self):
        """Between placement and routing: every component has its real layout; put together as planned they may leave room. While
        the engine finds a move of a single component that makes the outline at least 2 % smaller (ola/compact.py), a worker gets
        a round: it moves components and reshapes the resistors and capacitors (the flexible pieces), with the measured moves in
        its task. A round is kept only if the outline is at least 1 % smaller (or equal with 5 % less estimated wire) and no hard
        floorplan rule fails that passed before, nor a hard placement rule of a reshaped component; otherwise the layout is put
        back. Ends when no move is left, when a round is not kept, or after cfg["compaction_rounds"] rounds."""
        from . import compact as CP
        n = int(self.cfg.get("compaction_rounds", 0) or 0)
        out = {"budget": n, "rounds": []}
        tb, eng = self.tb, self.eng                              # the state is always read as self.store.s: a tool call that is
        # refused, and every restore, puts ANOTHER object there, so a name bound to it here would go stale
        if n <= 0 or len(self.store.s["components"]) < 2 or any(not c.get("box") for c in self.store.s["components"].values()) or self.store.s.get("wires"):
            return out                                               # nothing to move, or a run that goes on from a routed layout
        self.set_stage("compaction")
        show = ("width_um", "height_um", "area_um2", "utilization", "wirelength_estimate_um")
        fpm = lambda: {k: M.floorplan(eng).get(k) for k in show}
        hard = lambda: set(K.summarise(tb.rule_results("floorplan"))["hard_failures"])
        with tb.lock:
            tight = CP.tighten(tb)
            out["boxes_shrunk_to_content"] = tight
            out["start"] = {**fpm(), "hard_rules_failing": sorted(hard())}
        steps = int(self.cfg["steps"].get("compaction", 18))
        for rnd in range(1, n + 1):
            if self.deadline and time.time() > self.deadline:
                out["ended"] = "time budget"
                break
            t0 = time.time()
            try:
                with tb.lock:
                    found = tb.t_move_options("area", max_options=4)
            except Exception as e:
                out["ended"] = f"the move search failed: {e!r}"[:300]
                break
            wire = None
            try:                                                 # nets whose components stand far apart: moves that bring them together
                with tb.lock:
                    m0 = M.floorplan(eng)
                    sp = CP.net_spreads(tb)
                    far = [x for x, v in sorted(sp.items(), key=lambda kv: -kv[1][0]) if v[0] > 0.25 * (m0["width_um"] + m0["height_um"])][:3]
                    if far:
                        wire = tb.t_move_options("wire", nets=far, max_options=3)
            except Exception as e:
                self.log.event("compaction_wire_search_error", error=repr(e)[:300])
            search_s = round(time.time() - t0, 1)
            if not found["options"] and not (wire and wire["options"]):
                out["ended"] = "no move of a single component makes the outline at least 2 % smaller or the far-spanning nets 10 % shorter"
                break
            with tb.lock:
                snap = self.store.snapshot(f"compaction_all_r{rnd}_start")
                before, f0 = fpm(), hard()
                flex = [c for c in self.store.s["components"] if CP.flexible(tb, c)]
                p0 = {c: {x["id"] for x in tb.rule_results("placement", c) if x["status"] == "FAIL"} for c in flex}
                rows0 = {c: json.dumps(self.store.s["components"][c]["rows"]) for c in self.store.s["components"]}
                sig0 = layout_signature(self.store.s)
            self.log.md(f"\n\n## Compaction round {rnd} of {n}: outline {before['width_um']} x {before['height_um']} um, {before['area_um2']} um2, "
                        f"{len(found['options'])} measured move option(s) for the area, {len((wire or {}).get('options', []))} for far-spanning nets\n")
            tb.new_episode()
            try:
                ep, _ = run_episode(self.worker, self.log, tb, TL.WORKER, "compaction", f"all_r{rnd}", PR.worker_system("floorplan", design=self.design),
                                    self.ticket_text("compaction") + PR.compaction_task(self.design, self.store.s, rnd, n, found, tight if rnd == 1 else None, wire),
                                    TL.openai_tools(TL.WORKER, "compaction", [PR.FINISH]),
                                    {"finish_stage": lambda a: (True, {"ok": True, "accepted": True, "note": "the harness now measures the outline"})},
                                    max_steps=steps)
            except Exception as e:
                self.log.event("worker_error", stage="compaction", error=repr(e), traceback=__import__("traceback").format_exc()[-1500:])
                ep = {"steps": 0, "ended": f"error: {e!r}"}
            with tb.lock:
                bad = None
                try:
                    tb._to_origin()
                    after, f1 = fpm(), hard()
                    changed = [c for c in self.store.s["components"] if json.dumps(self.store.s["components"][c]["rows"]) != rows0.get(c)]
                    pnew = {c: sorted({x["id"] for x in tb.rule_results("placement", c) if x["status"] == "FAIL"} - p0.get(c, set())) for c in changed}
                    pnew = {c: v for c, v in pnew.items() if v}
                    same = layout_signature(self.store.s) == sig0
                except Exception as e:                                # a state the engine cannot measure is not kept
                    bad, after, f1, changed, pnew, same = repr(e)[:200], dict(before), set(f0), [], {}, False
                gain = 1 - (after["area_um2"] or 1e9) / before["area_um2"]
                shorter = (after["wirelength_estimate_um"] or 0) <= 0.95 * (before["wirelength_estimate_um"] or 0)
                keep = not bad and not same and not (f1 - f0) and not pnew and (gain >= 0.01 or (gain >= -0.001 and shorter))
                if not keep and not same:
                    self.store.restore(snap)
            rec = {"round": rnd, "options_offered": [{k: o[k] for k in ("option", "moves", "area_um2", "area_change_pct", "wirelength_estimate_um")} for o in found["options"]],
                   "wire_options_offered": [{k: o.get(k) for k in ("option", "moves", "area_um2", "area_change_pct", "wirelength_estimate_um", "named_nets_estimate_um")}
                                            for o in (wire or {}).get("options", [])], "far_spanning_nets": (wire or {}).get("nets"),
                   "search_seconds": search_s, "before": before, "after": after, "area_change_pct": round(-100 * gain, 1),
                   "reshaped": changed, "new_hard_failures": sorted(f1 - f0), "new_placement_failures": pnew, "kept": keep, "nothing_changed": same,
                   "worker_steps": ep.get("steps"), "worker_ended": ep.get("ended"), "seconds": round(time.time() - t0, 1)}
            if bad:
                rec["error"] = bad
            out["rounds"].append(rec)
            self.log.event("compaction", round=rnd, area_before=before["area_um2"], area_after=after["area_um2"], kept=keep, nothing_changed=same)
            self.log.md(f"\n**COMPACTION round {rnd}: {before['area_um2']} -> {after['area_um2']} um2 ({rec['area_change_pct']} %), estimated wire "
                        f"{before['wirelength_estimate_um']} -> {after['wirelength_estimate_um']} um: "
                        f"{'kept' if keep else ('nothing was changed' if same else 'put back')}**\n")
            self.record["stages"]["compaction"] = out
            self.save_record()
            if not keep:
                out["ended"] = "the worker changed nothing" if same else "a round was not kept"
                break
        else:
            out["ended"] = "all rounds used"
        with tb.lock:
            out["end"] = {**fpm(), "hard_rules_failing": sorted(hard())}
        if out["start"]["area_um2"]:
            out["area_change_pct"] = round(100 * (out["end"]["area_um2"] / out["start"]["area_um2"] - 1), 1)
        out["kept_rounds"] = sum(1 for r in out["rounds"] if r["kept"])
        self.record["stages"]["compaction"] = out
        self.store.snapshot("compaction_done")
        self.save_record()
        return out

    def routing_moves(self):
        """The optimisation round after the routing loop. Three measured causes open it: (1) a net is long because its components
        stand apart, and the engine finds a move that brings them together; (2) a move of a single component makes the outline
        smaller; (3) wires outside the outline of the components add a tenth or more to it (a detour around everything, a
        column outside the channel: compact.outside_wires names the nets). The worker then gets a round
        in which it may move components (move_options / move_component: the wires of the touched nets are removed) and routes
        those nets again. Kept only if connectivity, LVS, DRC and pins still pass and no more hard rules fail than before, and
        the long nets are 10 % shorter, or all wire 3 % shorter, or the routed outline 2 % smaller, with outline and wire
        otherwise no worse than 2 % / 3 %; else the routed layout from before the round is put back."""
        from . import compact as CP
        n = int(self.cfg.get("routing_move_rounds", 0) or 0)
        out = {"budget": n, "rounds": []}
        tb, eng = self.tb, self.eng                              # the state is always read as self.store.s: a tool call that is
        # refused, and every restore, puts ANOTHER object there, so a name bound to it here would go stale
        if n <= 0 or not self.store.s.get("wires") or len(self.store.s["components"]) < 2:
            return out

        def measure():
            res, summ = self.gate("routing")
            with tb.lock:
                m = M.routing(eng)
                sc = tb.routing_score()
            fin = m.get("final") or {}
            r20 = next((x for x in res if x.get("id") == "RT-20"), None) or {}
            return {"wire_um": round(sum(v["total_length_um"] for v in m["nets"].values()), 1), "area_um2": fin.get("area_um2"),
                    "outline_um": [fin.get("width_um"), fin.get("height_um")], "hard_rules_failing": sorted(set(summ["hard_failures"])),
                    "open_nets": sc[0], "pins_missing": sc[1], "net_um": {k: v["total_length_um"] for k, v in m["nets"].items()},
                    "supply_ohm": {n: v.get("max") for n, v in ((r20.get("measured") or {}).get("pin_to_devices_ohm") or {}).items()}
                                  if isinstance(r20.get("measured"), dict) else {},
                    "net_R_est": {k: v["wire_R_ohm_est"] for k, v in m["nets"].items()}, "net_w": {k: v["min_width_um"] for k, v in m["nets"].items()}}
        brief = lambda m_: {k: v for k, v in m_.items() if k not in ("net_um", "net_R_est", "net_w")}
        def no_worse(before, after):
            """Connectivity, LVS, DRC, pins and stray wire ends must not start to fail; of the other hard rules (matched nets, metal
            over matched devices, current paths) no MORE may fail than before: nets that are routed again can trade one for another."""
            new_fail = sorted(set(after["hard_rules_failing"]) - set(before["hard_rules_failing"]))
            must = [x for x in new_fail if x in ("RT-01", "RT-02", "RT-03", "RT-04", "RT-17", "RT-23")]
            return not must and len(after["hard_rules_failing"]) <= len(before["hard_rules_failing"]) \
                and after["open_nets"] <= before["open_nets"] and after["pins_missing"] <= before["pins_missing"], new_fail
        # ---- first what the engine does by itself: detours below and above the components, and a costly band beside them, are taken inside (Toolbox.pull_in_wires),
        # kept only if the layout then measures no worse and smaller; a second try leaves the matched pairs alone
        try:
            with tb.lock:
                ow0 = CP.outside_wires(tb, min_share=0.0)
            if any(x["side"] in ("bottom", "top") or x["area_share_pct"] >= CP.SIDE_SHARE for x in ow0["sides"]):
                t0 = time.time()
                before = measure()
                pairs = self.design.matched_net_pairs()
                rec = {"before": brief(before), "tries": []}
                for skip in ((), tuple(sorted({x for p_ in pairs for x in p_}))):
                    with tb.lock:
                        snap = self.store.snapshot("routing_pull_in_start")
                        pulled = tb.pull_in_wires(skip=skip)
                        nets_in = [x["net"] for x in pulled["pulled_in"]]
                        for a_, b_ in pairs:                     # a pair that was routed again: equal lengths again
                            if a_ in nets_in or b_ in nets_in:
                                tb.call(TL.WORKER, "match_length", {"net_a": a_, "net_b": b_})
                    if not nets_in:
                        rec["tries"].append({"left_matched_pairs_alone": bool(skip), "pulled_in": [], "left_outside": pulled["left_outside"]})
                        break
                    after = measure()
                    ok, new_fail = no_worse(before, after)
                    ok = ok and (after["area_um2"] or 1e9) <= (before["area_um2"] or 0) and after["wire_um"] <= 1.03 * before["wire_um"]
                    rec["tries"].append({"left_matched_pairs_alone": bool(skip), "pulled_in": pulled["pulled_in"], "left_outside": pulled["left_outside"],
                                         "after": brief(after), "new_hard_failures": new_fail, "kept": ok})
                    if ok:
                        break
                    with tb.lock:
                        self.store.restore(snap)
                        tb._complete_tried = None
                    if not skip and not any(x in nets_in for p_ in pairs for x in p_):
                        break                                    # no matched net was among them: the second try would be the same
                rec["kept"] = bool(rec["tries"] and rec["tries"][-1].get("kept"))
                rec["seconds"] = round(time.time() - t0, 1)
                out["wires_pulled_in_by_the_engine"] = rec
                self.log.event("pull_in_wires", kept=rec["kept"], nets=[x["net"] for t_ in rec["tries"][-1:] for x in t_["pulled_in"]],
                               area=[before["area_um2"], (rec["tries"][-1].get("after") or before)["area_um2"]] if rec["tries"] else None)
                if rec["tries"]:
                    last = rec["tries"][-1]
                    self.log.md(f"\n\n## Routing: wires outside the components taken inside by the engine\n\n"
                                f"Nets {[x['net'] for x in last['pulled_in']]}: routed outline {before['area_um2']} -> {(last.get('after') or before)['area_um2']} um2, "
                                f"wire {before['wire_um']} -> {(last.get('after') or before)['wire_um']} um: **{'kept' if rec['kept'] else 'put back'}**\n")
        except Exception as e:
            self.log.event("pull_in_wires_error", error=repr(e)[:400], traceback=__import__("traceback").format_exc()[-1200:])
        # ---- then the nets that are much longer than the span of their terminals (Toolbox.shorten_nets): taken out one by one and
        # joined again by the shortest free path, which may run over resistors, capacitors (met2), unmatched devices and the net's
        # own matched component (equal cover, RT-06). Kept only if the layout measures no worse and the wire is shorter; a second
        # try leaves the matched pairs alone.
        try:
            with tb.lock:
                ln0 = tb.long_nets() if C.SHORTEN_NETS else []
            if ln0 and not (self.deadline and time.time() > self.deadline):
                t0 = time.time()
                before = measure()
                pairs = self.design.matched_net_pairs()
                rec = {"long_nets": ln0, "before": brief(before), "tries": []}
                for skip in ((), tuple(sorted({x for p_ in pairs for x in p_}))):
                    with tb.lock:
                        snap = self.store.snapshot("routing_shorten_start")
                        short = tb.shorten_nets(skip=skip)
                        nets_in = [x["net"] for x in short["shortened"]]
                        for a_, b_ in pairs:                     # a pair that was routed again: equal lengths again
                            if a_ in nets_in or b_ in nets_in:
                                tb.call(TL.WORKER, "match_length", {"net_a": a_, "net_b": b_})
                        if nets_in:
                            tb.call(TL.WORKER, "trim_wires", {})
                    if not nets_in:
                        rec["tries"].append({"left_matched_pairs_alone": bool(skip), "shortened": [], "left_as_it_was": short["left_as_it_was"]})
                        break
                    after = measure()
                    ok, new_fail = no_worse(before, after)
                    ok = ok and (after["area_um2"] or 1e9) <= (before["area_um2"] or 0) + 0.05 and after["wire_um"] < before["wire_um"]
                    rec["tries"].append({"left_matched_pairs_alone": bool(skip), "shortened": short["shortened"], "left_as_it_was": short["left_as_it_was"],
                                         "after": brief(after), "new_hard_failures": new_fail, "kept": ok})
                    if ok:
                        break
                    with tb.lock:
                        self.store.restore(snap)
                        tb._complete_tried = None
                    if not skip and not any(x in nets_in for p_ in pairs for x in p_):
                        break                                    # no matched net was among them: the second try would be the same
                rec["kept"] = bool(rec["tries"] and rec["tries"][-1].get("kept"))
                rec["seconds"] = round(time.time() - t0, 1)
                out["nets_shortened_by_the_engine"] = rec
                last = rec["tries"][-1] if rec["tries"] else {}
                self.log.event("shorten_nets", kept=rec["kept"], nets=[x["net"] for x in last.get("shortened", [])],
                               wire=[before["wire_um"], (last.get("after") or before)["wire_um"]])
                if last.get("shortened"):
                    self.log.md(f"\n\n## Routing: long nets routed again by the shortest path (engine)\n\n"
                                + "; ".join(f"{x['net']} {x['length_um'][0]} -> {x['length_um'][1]} um" + (" (over its own matched component)" if x.get("over_its_own_matched_component") else "")
                                            for x in last["shortened"])
                                + f". All wire {before['wire_um']} -> {(last.get('after') or before)['wire_um']} um, routed outline {before['area_um2']} -> "
                                  f"{(last.get('after') or before)['area_um2']} um2: **{'kept' if rec['kept'] else 'put back'}**\n")
        except Exception as e:
            self.log.event("shorten_nets_error", error=repr(e)[:400], traceback=__import__("traceback").format_exc()[-1200:])
        # ---- then the width of resistive supply nets (Toolbox.widen_net). A supply or ground that reaches its devices through
        # more than the RT-20 limit (measured on the R+C netlist when there is one, else the estimate from the wire geometry)
        # is redrawn wider on the same centre lines, where its neighbours leave room. Kept only if the layout measures no worse,
        # the outline is not larger and that resistance is at least 15 % lower.
        try:
            before = measure()
            lim = float(K.rules()["RT-20"]["max_ohm"])
            sup = [n_ for n_ in self.design.nets if self.design.net_type(n_) == "supply"]
            strapped = {w_["net"] for w_ in self.store.s["wires"] if w_.get("strap")}
            ohm = lambda m_, n_: m_["supply_ohm"].get(n_) if m_["supply_ohm"].get(n_) is not None else m_["net_R_est"].get(n_)
            thin = [n_ for n_ in sup if n_ not in strapped and (ohm(before, n_) or 0) > lim and (before["net_w"].get(n_) or 9) < 2.0]
            if thin and C.WIDEN_NETS and not (self.deadline and time.time() > self.deadline):
                t0 = time.time()
                rec = {"limit_ohm": lim, "before": brief(before), "nets": []}
                for n_ in sorted(thin, key=lambda v: -(ohm(before, v) or 0)):
                    w0 = before["net_w"].get(n_) or 0.4
                    wn = round(min(2.0, max(w0 + 0.2, w0 * min(4.0, (ohm(before, n_) or lim) / lim))) / 0.05) * 0.05
                    with tb.lock:
                        snap = self.store.snapshot("routing_widen_start")
                        r_ = tb.widen_net(n_, wn)
                    one = {"net": n_, "ohm_before": ohm(before, n_), "width_um": [w0, wn], "widened_routes": len(r_["widened"]),
                           "kept_as_they_were": r_["kept_as_it_was"][:4], "put_back": r_.get("put_back")}
                    if r_["widened"]:
                        after = measure()
                        ok, new_fail = no_worse(before, after)
                        ok = ok and (after["area_um2"] or 1e9) <= (before["area_um2"] or 0) + 0.05 and (ohm(after, n_) or 1e9) <= 0.85 * (ohm(before, n_) or 0)
                        one.update(ohm_after=ohm(after, n_), new_hard_failures=new_fail, kept=ok)
                        if ok:
                            before = after
                        else:
                            with tb.lock:
                                self.store.restore(snap)
                                tb._complete_tried = None
                                (self.store.s.get("net_widths") or {}).pop(n_, None)
                    else:
                        one["kept"] = False
                    rec["nets"].append(one)
                rec["kept"] = any(x_.get("kept") for x_ in rec["nets"])
                rec["seconds"] = round(time.time() - t0, 1)
                out["supply_nets_widened_by_the_engine"] = rec
                self.log.event("widen_nets", kept=rec["kept"], nets=[(x_["net"], x_["width_um"], x_.get("ohm_before"), x_.get("ohm_after"), x_.get("kept")) for x_ in rec["nets"]])
                self.log.md("\n\n## Routing: resistive supply nets widened by the engine\n\n"
                            + "; ".join(f"{x_['net']} {x_['width_um'][0]} -> {x_['width_um'][1]} um, {x_.get('ohm_before')} -> {x_.get('ohm_after')} ohm: "
                                        f"**{'kept' if x_.get('kept') else 'put back'}**" for x_ in rec["nets"]) + "\n")
        except Exception as e:
            self.log.event("widen_nets_error", error=repr(e)[:400], traceback=__import__("traceback").format_exc()[-1200:])
        steps = int(self.cfg["steps"].get("routing_moves", max(24, self.cfg["steps"]["routing"] // 3)))
        for rnd in range(1, n + 1):
            if self.deadline and time.time() > self.deadline:
                out["ended"] = "time budget"
                break
            t0 = time.time()
            tb.moves_allowed = True
            try:                                                 # the search first: without a move on offer the round costs nothing
                with tb.lock:
                    ln = CP.long_nets(tb)
                    w = tb.t_move_options("wire", nets=[r["net"] for r in ln], max_options=3) if ln else {"options": []}
                    a = tb.t_move_options("area", max_options=3)
            except Exception as e:
                tb.moves_allowed = False
                out["ended"] = f"the move search failed: {e!r}"[:300]
                break
            try:                                                 # wires that make the routed outline larger than the components' outline
                with tb.lock:
                    ow = CP.outside_wires(tb)
            except Exception as e:
                self.log.event("outside_wires_error", error=repr(e)[:300])
                ow = {"sides": []}
            if ow.get("growth_pct", 0) < float(self.cfg.get("routing_growth_pct", 10.0)):
                ow = {**ow, "sides": []}                         # routing kept within a tenth of the components' outline: not a cause
            if not w["options"] and not a["options"] and not ow["sides"]:
                tb.moves_allowed = False
                out["long_nets"] = ln
                out["routed_outline_vs_components_pct"] = ow.get("growth_pct")
                out["ended"] = ("no net is long because of the placement" if not ln else "no move brings the components of the long nets together") \
                    + ", no move makes the outline smaller, and the wires add less than a tenth to the outline of the components"
                break
            before = measure()
            with tb.lock:
                snap = self.store.snapshot(f"routing_moves_r{rnd}_start")
                sig0 = layout_signature(self.store.s)
            self.log.md(f"\n\n## Routing, optimisation round {rnd} of {n}: long nets {[r['net'] for r in ln]}, "
                        f"{len(w['options'])} wire option(s), {len(a['options'])} area option(s); wires outside the components on "
                        f"{[x['side'] for x in ow['sides']]} (+{ow.get('growth_pct')} % outline)\n")
            tb.new_episode()
            try:
                ep, _ = run_episode(self.worker, self.log, tb, TL.WORKER, "routing", f"moves_r{rnd}", PR.worker_system("routing", design=self.design),
                                    PR.routing_moves_task(self.design, self.store.s, rnd, ln, w["options"], a["options"], before, ow),
                                    TL.openai_tools(TL.WORKER, "routing", [PR.FINISH], moves=True),
                                    {"finish_stage": lambda a_: (True, {"ok": True, "accepted": True, "note": "the harness now measures the layout"})},
                                    max_steps=steps)
            except Exception as e:
                self.log.event("worker_error", stage="routing", error=repr(e), traceback=__import__("traceback").format_exc()[-1500:])
                ep = {"steps": 0, "ended": f"error: {e!r}"}
            finally:
                tb.moves_allowed = False
            pulled = None
            if ow["sides"] and any(x["side"] in ("bottom", "top") for x in ow["sides"]):
                # what the engine can finish by itself is finished (as complete_routing and trim_wires at every gate): detours below
                # and above the components that the worker left are taken inside, each net only if it joins again
                try:
                    with tb.lock:
                        pulled = tb.pull_in_wires()
                    if pulled["pulled_in"]:
                        self.log.event("pull_in_wires", nets=[x["net"] for x in pulled["pulled_in"]], outline=[pulled["outline_before_um2"], pulled["outline_after_um2"]])
                except Exception as e:
                    self.log.event("pull_in_wires_error", error=repr(e)[:300])
            same = layout_signature(self.store.s) == sig0
            after = before if same else measure()
            named = [r["net"] for r in ln]
            lb, la = sum(before["net_um"].get(x, 0) for x in named), sum(after["net_um"].get(x, 0) for x in named)
            ab, aa = before["area_um2"] or 0, after["area_um2"] or 1e9
            ok_, new_fail = no_worse(before, after)
            better = (lb > 0 and la <= 0.9 * lb) or after["wire_um"] <= 0.97 * before["wire_um"] or aa <= 0.98 * ab
            keep = (not same and ok_
                    and aa <= 1.02 * ab and after["wire_um"] <= 1.03 * before["wire_um"] and better)
            if not keep and not same:
                with tb.lock:
                    self.store.restore(snap)
                    tb._complete_tried = None
            cut = lambda d: {k: v for k, v in d.items() if k != "net_um"}
            rec = {"round": rnd, "long_nets": ln, "wire_options": len(w["options"]), "area_options": len(a["options"]),
                   "wires_outside_the_components": {k: ow.get(k) for k in ("routed_um2", "components_um2", "growth_pct", "sides")} if ow["sides"] else None,
                   "before": cut(before), "after": cut(after),
                   "long_nets_um": [round(lb, 1), round(la, 1)], "new_hard_failures": new_fail, "kept": keep, "nothing_changed": same,
                   "pulled_in_by_the_engine_after_the_worker": [x["net"] for x in (pulled or {}).get("pulled_in", [])],
                   "moved": sorted({c["component"] for c in self.store.s.get("floorplan_changes", []) if c.get("stage") == "routing"}) if keep else [],
                   "worker_steps": ep.get("steps"), "worker_ended": ep.get("ended"), "seconds": round(time.time() - t0, 1)}
            out["rounds"].append(rec)
            self.log.event("routing_moves", round=rnd, wire_before=before["wire_um"], wire_after=after["wire_um"], area_before=ab, area_after=aa, kept=keep,
                           nothing_changed=same)
            self.log.md(f"\n**ROUTING MOVES round {rnd}: wire {before['wire_um']} -> {after['wire_um']} um, long nets {round(lb, 1)} -> {round(la, 1)} um, "
                        f"outline {ab} -> {aa} um2: {'kept' if keep else ('nothing was changed' if same else 'put back')}**\n")
            if not keep:
                out["ended"] = "the worker moved nothing" if same else "a round was not kept"
                break
        else:
            out["ended"] = "all rounds used"
        out["kept_rounds"] = sum(1 for r in out["rounds"] if r["kept"])
        return out

    def routing(self):
        self.set_stage("routing")
        try:
            ax = self.tb.keep_axis()                             # matched nets: the mirror axis of the floorplan, exact again
        except Exception as e:
            ax = None
            self.log.event("keep_axis_error", error=repr(e)[:300])
        if ax:
            self.log.event("keep_axis", **ax)
            self.record.setdefault("completed_by_engine", []).append({"step": "keep_axis", **ax})
        try:
            sd = self.tb.keep_sides()                            # and each net of a pair on one side in every component
        except Exception as e:
            sd = None
            self.log.event("keep_sides_error", error=repr(e)[:300])
        if sd:
            self.log.event("keep_sides", **sd)
            self.record.setdefault("completed_by_engine", []).append({"step": "keep_sides", **sd})
        r = self.loop("routing", lambda fb, rnd: PR.routing_task(self.design, self.store.s, fb, rnd))
        try:
            r["placement_moves"] = self.routing_moves()
        except Exception as e:
            self.log.event("routing_moves_error", error=repr(e)[:400])
            r["placement_moves"] = {"error": repr(e)[:300]}
        r["refinement"] = self.refine("routing")
        r["metrics"] = M.routing(self.eng)
        self.record["stages"]["routing"] = r
        self.store.snapshot("routing_done")
        self.save_record()

    # ------------------------------------------------------------------ stage 5
    def signoff(self):
        self.set_stage("verification")
        out_dir = os.path.join(self.run_dir, "signoff")
        os.makedirs(out_dir, exist_ok=True)
        eng, name = self.eng, self.design.name
        so = {}
        try:
            self.complete()                                        # after the refinement and any restored state: once more, then measure
            self.trim()
            try:                                                   # wires at a DRC error: their nets through the bus router once more
                d_ = eng.drc_magic("all")
                if d_["count"] and self.store.s.get("wires"):
                    rr = self.tb.reroute_at_errors(d_)
                    if rr["rerouted"]:
                        self.log.event("rerouted_at_drc_errors", **rr)
                        self.record.setdefault("completed_by_engine", []).append({"rerouted_at_drc_errors": rr})
                        self.trim()
            except Exception as e:
                self.log.event("reroute_at_errors_error", error=repr(e)[:300])
            try:                                                   # the agents' layout by itself, before the engine's steps below
                b0 = self.tb.bench_now() if (C.MIRROR_REROUTE or C.NULL_OFFSET) else None
                if b0:
                    so["before_engine_steps"] = b0
                    self.log.event("before_engine_steps", **{k: v for k, v in b0.items() if k.startswith(("correct", "corners", "held", "offset"))})
            except Exception as e:
                self.log.event("before_engine_steps_error", error=repr(e)[:300])
            try:                                                   # single nets beside one half of a matched pair: mirrored
                mr = self.tb.auto_mirror_routes()
                if mr:
                    so["mirror_routes"] = mr
                    self.log.event("mirror_routes", **{k: v for k, v in mr.items() if k not in ("largest_before", "largest_after")})
                    if mr.get("kept"):
                        self.record.setdefault("completed_by_engine", []).append({"mirror_routes": {k: mr[k] for k in ("before_fF", "after_fF", "steps")}})
                        self.log.md(f"\n- engine before sign-off: the two halves of the matched pairs differed by {mr['before_fF']} fF in what they "
                                    f"couple to, {mr['after_fF']} fF after "
                                    + "; ".join(f"{s_['step']} ({', '.join(s_['nets'])})" for s_ in mr["steps"] if "worst_fF" in s_))
                        self.trim()
            except Exception as e:
                self.log.event("mirror_routes_error", error=repr(e)[:300])
            try:                                                   # a pair that couples unequally to a net nothing resets: made equal there
                eq = self.tb.auto_equalise()
                if eq:
                    so["equalise"] = eq
                    self.log.event("equalise", **eq)
                    if eq.get("kept"):
                        self.record.setdefault("completed_by_engine", []).append({"equalise": eq["rows"]})
                        self.log.md("\n- engine before sign-off: coupling to the nets nothing resets made equal: "
                                    + "; ".join(f"{r_['nets'][0]} / {r_['nets'][1]} to {r_['to']} {r_['before_fF']} -> {r_['after_fF']} fF"
                                                for r_ in eq["rows"] if "after_fF" in r_))
            except Exception as e:
                self.log.event("equalise_error", error=repr(e)[:300])
            try:                                                   # the systematic offset that is left: cancelled against the bench
                nb = self.tb.auto_null_offset()
                if nb:
                    so["null_offset"] = nb
                    self.log.event("null_offset", **{k: v for k, v in nb.items() if k != "steps"})
                    if nb.get("pair"):
                        self.record.setdefault("completed_by_engine", []).append({"null_offset": {k: v for k, v in nb.items() if k != "steps"}})
                        self.log.md(f"\n- engine before sign-off: {nb['metric']} {nb['before']} -> {nb['after']} by a coupling finger on "
                                    f"{nb['pair']} under {nb['aggressor']} (legs {nb['legs_um']} um)")
            except Exception as e:
                self.log.event("null_offset_error", error=repr(e)[:300])
            moved = eng.normalise_origin()
            if moved:
                so["origin_shift_um"] = moved
                self.log.event("normalise_origin", shift=moved)
            so["lvs"] = eng.lvs()
            so["drc_magic"] = eng.drc_magic("all")
            so["drc_klayout"] = eng.drc_klayout()
            if so["lvs"].get("result") != "not run":
                so["extract"] = eng.extract(rc=True)
            gds, top, W = eng.write_gds("all")
            shutil.copy(gds, os.path.join(out_dir, f"{name}.gds"))
            shutil.copy(os.path.join(W, f"{top}.mag"), os.path.join(out_dir, f"{name}.mag"))
            eng.render_gds(os.path.join(out_dir, f"{name}.png"), "all")
            from .render import render_floorplan
            render_floorplan(eng, os.path.join(out_dir, f"{name}_floorplan.png"))
            open(os.path.join(out_dir, "schematic_lvs.spice"), "w").write(eng.lvs_netlist())
            for k, f in (so.get("extract", {}).get("files") or {}).items():
                shutil.copy(f, os.path.join(out_dir, f"extracted_{k}.spice"))
            if so["lvs"].get("report") and os.path.exists(so["lvs"]["report"]):
                shutil.copy(so["lvs"]["report"], os.path.join(out_dir, "lvs.txt"))
            kl = os.path.join(W, "drc_kl.lyrdb")
            if os.path.exists(kl):
                shutil.copy(kl, os.path.join(out_dir, "drc_klayout.lyrdb"))
        except Exception as e:
            so["error"] = repr(e)
            self.log.event("signoff_error", error=repr(e))
        try:                                                 # post-layout simulation: schematic, extracted C, extracted R+C
            from . import postsim
            if so.get("lvs", {}).get("match") and postsim.available() and postsim.testbench(self.design.d)[0] is not None:
                views = {"sch": os.path.join(self.design.d["_dir"], "schematic.spice"), "pex": os.path.join(out_dir, "extracted_pex.spice"),
                         "rc": os.path.join(out_dir, "extracted_rc.spice")}
                res = postsim.simulate(self.design.d, views, os.path.join(out_dir, "sim"))
                so["postsim"] = {"views": res, "targets": {v: postsim.targets(self.design.d, r) for v, r in res.items() if "error" not in r}}
        except Exception as e:
            so["postsim"] = {"error": repr(e)}
        so["metrics"] = {"floorplan": M.floorplan(eng), "routing": M.routing(eng),
                         "components": {n: M.component(eng, n) for n in self.store.s["components"]}}
        placement = {"fingers": [f for g in eng.placed_all().values() for f in g["fingers"]],
                     "components": {n: {"bbox": list(g["bbox"]), "rings": g["rings"], "diff_boxes": [list(b) for b in g["diff_boxes"]]}
                                    for n, g in eng.placed_all().items()}}
        json.dump(placement, open(os.path.join(out_dir, "placement.json"), "w"), indent=1)
        rules = {}
        try:
            rules["floorplan"] = K.floorplan(eng)
            rules["placement"] = [r for n in self.store.s["components"] for r in K.placement(eng, n, eng.drc_magic(n))]
            rules["routing"] = K.routing(eng, so.get("drc_magic"), so.get("lvs"), so.get("extract"))
        except Exception as e:
            rules["error"] = repr(e)
        so["rules"] = rules
        files = [f"{name}.gds", f"{name}.mag", f"{name}.png", "lvs.txt"]
        so["verification"] = {
            "VF-01": bool(so.get("lvs", {}).get("match")),
            "VF-02": so.get("drc_magic", {}).get("count") == 0,
            "VF-03": so.get("drc_klayout", {}).get("count") == 0,
            "VF-05": "extract" in so,
            "VF-07": "views" in so.get("postsim", {}),
            "VF-06": all(os.path.exists(os.path.join(out_dir, f)) for f in files)}
        so["clean"] = all(so["verification"][k] for k in ("VF-01", "VF-02", "VF-03"))
        try:                                                # targets the schematic meets and the layout loses: part of the verdict
            from . import debug as DBG
            lost = DBG.lost_targets(so)
            tg = ((so.get("postsim") or {}).get("targets") or {}).get("sch") or []
            so["targets"] = {"checked": len(tg), "lost_after_layout": lost, "met": (not lost) if tg else None}
        except Exception as e:
            so["targets"] = {"error": repr(e)}
        so["passed"] = bool(so["clean"]) and so["targets"].get("met") is not False
        json.dump(so, open(os.path.join(out_dir, "signoff.json"), "w"), indent=1, default=str)
        json.dump(self.store.s, open(os.path.join(out_dir, "layout_state.json"), "w"), indent=1)
        self.record["stages"]["signoff"] = {k: so.get(k) for k in ("verification", "clean", "passed", "targets", "error") if k in so}
        ps = so.get("postsim")                              # the post-route stage: parasitic extraction + simulation against the schematic
        ex = so.get("extract") or {}
        self.record["stages"]["post_route"] = {
            "ran": bool(ps and "views" in ps), "extracted": {"C": "pex" in (ex.get("files") or {}), "RC": "rc" in (ex.get("files") or {})},
            "views": (ps or {}).get("views"), "targets": (ps or {}).get("targets"),
            "note": None if ps else "no testbench for this design (blocks of a hierarchical design are simulated as part of the whole)"}
        self.record["signoff"] = so
        self.store.snapshot("signoff")
        self.save_record()
        try:                                                # one line for whoever watches the run (ola/progress.py)
            tg = so.get("targets") or {}
            self.log.event("progress", text=f"sign-off: Magic DRC {so.get('drc_magic', {}).get('count')}, KLayout DRC {so.get('drc_klayout', {}).get('count')}, "
                           f"LVS {'match' if so.get('lvs', {}).get('match') else 'NO match'}"
                           + (f"; post-layout simulation: {tg.get('checked')} targets checked, lost after layout: {tg.get('lost_after_layout') or 'none'}" if tg.get("checked")
                              else ("; post-layout simulation ran" if "views" in (so.get("postsim") or {}) else "; no post-layout simulation")))
        except Exception:
            pass
        return so

    def _debug_round(self, kind, n, ticket, before, measure, better):
        """One debugger round of a cell, the same for every kind of ticket: the ticket heads the task, the stage that owns the cause
        is done again by the agents in <run>/<kind>_round_<n> (from the floorplan, the placement or the routing on), and the new
        sign-off replaces the old one only if `better(before, after)` says so. Returns the round's record."""
        from . import debug as DBG
        rnd = {"round": n, "ticket": ticket["id"], "owner_stage": ticket["owner"]["stage"], "causes": [c["cause"] for c in ticket["causes"]], "before": before}
        json.dump(ticket, open(os.path.join(self.run_dir, f"ticket_{kind}_{n}.json"), "w"), indent=1, default=str)
        self.log.md(f"\n\n# Debugger, {kind} round {n}\n\n{DBG.cell_text(ticket)}\n")
        self.log.event("progress", text=f"debugger, {kind} round {n}: the agents do the {ticket['owner']['stage']} stage again ({', '.join(str(c['cause']) for c in ticket['causes'])[:140]})")
        sub = os.path.join(self.run_dir, f"{kind}_round_{n}")
        shutil.rmtree(sub, ignore_errors=True)
        stage = ticket["owner"]["stage"]
        cfg = {**self.cfg, "target_rounds": 0, "area_rounds": 0,
               "ticket": {"text": DBG.cell_text(ticket), "stages": ("floorplan", "placement", "compaction", "routing")}}
        ok, child = False, None
        try:
            child = Run(self.design.name, run_dir=sub, cfg=cfg, design=self.design)
            # a compaction ticket keeps the placement: the child starts from the placed layout, compacts with the ticket and routes
            fn = {"floorplan": child.resume_before_floorplan, "placement": child.resume_after_floorplan}.get(stage, child.resume_after_placement)
            err = None
            if stage == "routing":                           # a routing ticket names a few nets: start from the finished layout that
                try:                                         # was kept last, with every wire in place, not from an empty one
                    child.resume_from_signoff(self._debug_bases[0])
                    child.cfg["ticket"]["text"] += ("\nYou start from the FINISHED previous layout: every net is routed and DRC / LVS are clean. Change only "
                                                    "what the ticket names: `clear_routes(net)` for those nets (or `delete_route`), then route them as "
                                                    "instructed (`auto_route(nets=[...])` routes just those). Do NOT clear all nets. Check with "
                                                    "check_rules('routing') and get_parasitics, and finish; if a change makes things worse, undo it.\n")
                    rnd["started_from"] = "the finished layout (every wire in place)"
                except RuntimeError as e:
                    err = e
            if stage != "routing" or err is not None:
                err = None
                for base in self._debug_bases:               # the layout that was kept last; a stage it took over unchanged has its
                    try:                                     # snapshot in the run before it
                        fn(base)
                        err = None
                        break
                    except RuntimeError as e:
                        err = e
            if err is not None:
                raise err
            child.run()
            so2 = child.record.get("signoff") or {}
            after = measure(so2)
            rnd.update(after=after, clean_after=bool(so2.get("clean")), seconds=child.record.get("wall_clock_s"))
            ok = bool(so2.get("clean")) and better(before, after)
        except Exception as e:
            rnd["error"] = repr(e)[:300]
        try:
            DBG.lesson(self.design.name, ticket, before, rnd.get("after"), ok)
        except Exception:
            pass
        if not ok:
            rnd["result"] = "not better (or not clean): the earlier sign-off stays"
            self.log.event("progress", text=f"debugger, {kind} round {n}: {rnd.get('error') or rnd['result']}")
            return rnd
        keep = os.path.join(self.run_dir, f"signoff_before_{kind}_round_{n}")
        shutil.rmtree(keep, ignore_errors=True)
        shutil.move(os.path.join(self.run_dir, "signoff"), keep)
        shutil.copytree(os.path.join(sub, "signoff"), os.path.join(self.run_dir, "signoff"))
        self.store.s = json.loads(json.dumps(child.store.s))
        self.store.snapshot(f"{kind}_round_{n}_adopted")
        for k in ("floorplan", "placement", "routing", "signoff", "post_route"):
            if child.record["stages"].get(k) is not None and k not in (getattr(child, "_skip", ()) or ()):
                if self.record["stages"].get(k) is not None:        # the first pass stays readable (scripts/trace_html.py shows it)
                    self.record.setdefault("stages_first_pass", {}).setdefault(k, self.record["stages"][k])
                self.record["stages"][k] = child.record["stages"][k]
        self.record["signoff"] = child.record["signoff"]
        self._debug_bases.insert(0, sub)
        rnd["result"] = "adopted"
        self.log.event("progress", text=f"debugger, {kind} round {n}: the new layout is better and replaces the earlier one")
        return rnd

    def diagnose(self, n, so, earlier=None):
        """The debugger agent on the finished layout: it reads the degraded metrics and the measured parasitics, digs with the
        reviewer's read-only tools, and submits a diagnosis. -> a performance ticket (ola/debug.py), or the rule-based one when
        the agent gave none."""
        from . import debug as DBG
        D, tb = self.design, self.tb
        cur = tb.net_currents()
        ev = DBG.evidence(D, so, self.eng, cur)
        mark = len(tb.calls)
        st = {"rejected": 0}

        def submit(args):
            errs = []
            if args.get("owner_stage") not in ("floorplan", "placement", "routing"):
                errs.append("owner_stage must be floorplan, placement or routing")
            causes = args.get("causes") or []
            if not causes:
                errs.append("give at least one cause")
            for i, c in enumerate(causes):
                if not str(c.get("evidence", "")).strip() or not any(ch.isdigit() for ch in str(c.get("evidence", ""))):
                    errs.append(f"cause {i + 1}: the evidence must hold the measured numbers")
                bad = [x for x in (c.get("nets") or []) if x not in D.nets]
                if bad:
                    errs.append(f"cause {i + 1}: unknown nets {bad}; nets of this design: {sorted(D.nets)[:40]}")
                badc = [x for x in (c.get("components") or []) if x not in self.store.s["components"]]
                if badc:
                    errs.append(f"cause {i + 1}: unknown components {badc}; components: {sorted(self.store.s['components'])}")
                if not (c.get("nets") or c.get("components")):
                    errs.append(f"cause {i + 1}: name the nets or the components it is about")
            if not [x for x in (args.get("instructions") or []) if str(x).strip()]:
                errs.append("give at least one instruction the worker can carry out with its tools")
            if not any(c["role"] == TL.DEBUGGER and c["tool"] in ("get_parasitics", "check_rules", "simulate", "get_net_info", "extract") for c in tb.calls[mark:]):
                errs.append("you have not measured anything yet: call get_parasitics, check_rules('routing') or simulate on the nets you name")
            if errs and st["rejected"] < 2:
                st["rejected"] += 1
                return False, {"ok": False, "accepted": False, "errors": errs}
            return True, {"ok": True, "accepted": True, "format_errors": errs}
        keep_stage = tb.stage
        tb.stage = "verification"
        self.log.md(f"\n\n# Debugger, round {n}: diagnosis\n")
        try:
            out, _ = run_episode(self.debugger, self.log, tb, TL.DEBUGGER, "debug", f"r{n}", PR.debugger_system(design=D),
                                 PR.debug_task(D, ev, n, earlier), TL.openai_tools(TL.REVIEWER, "verification", [PR.SUBMIT_DIAGNOSIS]),
                                 {"submit_diagnosis": submit}, max_steps=int(self.cfg["steps"].get("debug", 24)),
                                 wrap_up=(int(self.cfg["steps"].get("debug", 24)) // 2, int(self.cfg["steps"].get("debug", 24)) * 3 // 4,
                                          int(self.cfg["steps"].get("debug", 24)) - 3))
        except Exception as e:
            out = {"final": None, "error": repr(e)[:300], "steps": 0}
        finally:
            tb.stage = keep_stage
        dg = out.get("final")
        deg = ev["degraded_metrics"]
        info = {"submitted": bool(dg), "steps": out.get("steps"), "ended": out.get("ended"), "rejections": st["rejected"],
                "thinking": bool(self.cfg["debugger_thinking"]), "error": out.get("error")}
        if not dg:
            t = DBG.perf_ticket_fallback(D, so, cur)
            if t:
                t["agent"] = info
            return t
        return {"id": f"perf-{int(time.time())}", "owner": {"level": "cell", "block": None, "stage": dg["owner_stage"]},
                "by": f"debugger agent, thinking {'on' if self.cfg['debugger_thinking'] else 'off'}", "summary": dg.get("summary"),
                "causes": [{"cause": c.get("cause"), "what": "explains " + ", ".join(c.get("metrics") or []), "evidence": c.get("evidence"),
                            "nets": c.get("nets") or [], "components": c.get("components") or []} for c in dg["causes"]],
                "instruction": [str(x) for x in dg["instructions"] if str(x).strip()],
                "evidence": {"degraded": deg, "targets_lost_after_layout": DBG.lost_targets(so)},
                "expected_gain": dg.get("expected_gain"), "target": "every simulated metric within 20 % of the schematic, every target met",
                "agent": info}

    def debug_targets(self):
        """The performance loop of a cell (the debugger): the layout is clean but its post-layout simulation is worse than the
        schematic (a metric more than 20 % worse with extracted C or R+C, a target lost, or a metric that cannot be measured any
        more). The debugger agent finds the cause in the parasitics and names the stage that owns it; that stage and the ones
        after it are done again with the ticket. A round is kept only if the layout is clean and loses less; the next round
        starts from the layout that was kept. Rounds: cfg["target_rounds"]."""
        from . import debug as DBG
        out = self.record["stages"].setdefault("target_debug", {"rounds": []})
        out["debugger_thinking"] = bool(self.cfg["debugger_thinking"])

        def meas(so_):
            deg = DBG.degraded(so_)
            return {"degraded": [x["metric"] for x in deg], "miss": DBG.perf_miss(deg), "lost": [x["metric"] for x in DBG.lost_targets(so_)],
                    "simulated": "views" in (so_.get("postsim") or {})}
        # A round is kept when the layout loses less performance (the sum of what is over the limits, by a tenth at least) or
        # loses fewer targets at no more loss, and NEVER when it loses a target the layout met before the round. Seen
        # 2026-12-02: a StrongARM met all three targets after layout (17 of 17 decisions at three corners) with its delay 2.3
        # times the schematic's; the round's layout was faster, decided 11 of 17, and its sum was smaller.
        better = lambda b, a: a["simulated"] and set(a["lost"]) <= set(b["lost"]) and (
            a["miss"] < 0.9 * b["miss"] or (len(a["lost"]) < len(b["lost"]) and a["miss"] <= b["miss"]))
        for n in range(1, int(self.cfg.get("target_rounds", 1)) + 1):
            so = self.record.get("signoff") or {}
            if not so.get("clean"):
                out["ended"] = "the sign-off is not clean"
                break
            if "views" not in (so.get("postsim") or {}):
                out["ended"] = "no post-layout simulation for this design"
                break
            if not DBG.degraded(so):
                out["ended"] = "the layout performs within 20 % of the schematic and keeps every target" if out["rounds"] else "no target is lost after layout"
                break
            earlier = [{k: r.get(k) for k in ("round", "owner_stage", "causes", "before", "after", "result")} for r in out["rounds"]]
            t0 = time.time()
            t = self.diagnose(n, so, earlier)
            if not t:
                out["ended"] = "no ticket could be written"
                break
            rnd = self._debug_round("target", n, t, meas(so), meas, better)
            rnd["diagnosis"] = {"by": t.get("by"), "summary": t.get("summary"), "instruction": t.get("instruction"), "agent": t.get("agent"),
                                "seconds": round(time.time() - t0 - float(rnd.get("seconds") or 0), 1)}
            out["rounds"].append(rnd)
            self.save_record()
            if rnd["result"] != "adopted" and n >= 2:        # a first round that did not help is followed by one more diagnosis
                out["ended"] = rnd["result"]
                break
        else:
            out["ended"] = out.get("ended") or "all debug rounds used"
        self.record["stages"]["performance"] = meas(self.record.get("signoff") or {})
        self.save_record()
        return out

    def debug_area(self):
        """The area round of a cell (the same loop the top level of a PLL has): the layout is clean but leaves much of its routed
        outline empty. The ticket says whether the component boxes are loose or the routing left the floorplan, and the owning
        stage is done again. Adopted only if the new layout is clean, at least 3 % smaller and loses no more targets."""
        from . import debug as DBG
        out = self.record["stages"].setdefault("area_debug", {"rounds": []})
        fin = lambda so_: (((so_.get("metrics") or {}).get("routing") or {}).get("final") or {})
        meas = lambda so_: {"area_um2": fin(so_).get("area_um2"), "share_occupied": fin(so_).get("utilization"), "targets_lost": len(DBG.lost_targets(so_)),
                            "performance_miss": DBG.perf_miss(DBG.degraded(so_))}
        for n in range(1, int(self.cfg.get("area_rounds", 1)) + 1):
            so = self.record.get("signoff") or {}
            moves = None
            if so.get("clean") and int(self.cfg.get("compaction_rounds", 0) or 0) > 0:
                try:                                             # room that single moves can still use (the boxes, wires aside)
                    from . import compact as CP
                    with self.tb.lock:
                        moves = [o for o in CP.Search(self.tb).options("area", max_options=2)[0]
                                 if o["after"]["area_um2"] <= 0.95 * o["before"]["area_um2"]] or None
                except Exception as e:
                    self.log.event("area_moves_error", error=repr(e)[:300])
            t = DBG.cell_area_ticket(self.design, so, float(self.cfg.get("min_final_utilization", 0.6)), moves) if so.get("clean") else None
            if not t:
                out["ended"] = "the sign-off is not clean" if not so.get("clean") else "the routed outline is filled well enough"
                break
            rnd = self._debug_round("area", n, t, meas(so), meas,
                                    lambda b, a: bool(a["area_um2"]) and a["area_um2"] < 0.97 * b["area_um2"] and a["targets_lost"] <= b["targets_lost"]
                                    and a["performance_miss"] <= b["performance_miss"] + 0.5)
            out["rounds"].append(rnd)
            self.save_record()
            if rnd["result"] != "adopted":
                out["ended"] = rnd["result"]
                break
        self.save_record()
        return out

    def resume_before_floorplan(self, old_run_dir):
        """Start from another run's analysis only: the floorplan, the placement and the routing run again (an area ticket whose cause
        is the floorplan itself)."""
        old = json.load(open(os.path.join(old_run_dir, "run_record.json")))
        self.record["stages"]["analysis"] = old["stages"].get("analysis")
        self.store.s["analysis"] = (old["stages"].get("analysis") or {}).get("analysis") or self.store.s.get("analysis")
        import glob
        snap = sorted(glob.glob(os.path.join(old_run_dir, "snapshots", "*floorplan_all_r1_start.json")))
        if snap:                                             # the state right after the analysis, before any component existed
            self.store.restore(snap[0])
        self.record["resumed_from"] = {"run_dir": old_run_dir, "stages_taken_over": ["analysis"]}
        self._skip = ("analysis",)

    def resume_after_floorplan(self, old_run_dir):
        """Start from another run's approved floorplan (its `*_floorplan_done.json` snapshot): analysis and floorplan are
        taken over as they are, placement and routing run again. Used when later stages are repeated with changed rules."""
        import glob
        snap = sorted(glob.glob(os.path.join(old_run_dir, "snapshots", "*_floorplan_done.json")))
        if not snap:
            raise RuntimeError(f"no floorplan_done snapshot in {old_run_dir}")
        self.store.restore(snap[-1])
        self.store.s["placement_done"] = []
        old = json.load(open(os.path.join(old_run_dir, "run_record.json")))
        for k in ("analysis", "floorplan"):
            self.record["stages"][k] = old["stages"].get(k)
        self.record["resumed_from"] = {"run_dir": old_run_dir, "snapshot": snap[-1], "stages_taken_over": ["analysis", "floorplan"],
                                       "seconds_spent_there": sum(x.get("worker_seconds", 0) for x in old["stages"].get("floorplan", {}).get("rounds", []))}
        self._skip = ("analysis", "floorplan")

    def resume_after_placement(self, old_run_dir):
        """Start from another run's finished placement (its first `routing_all_r1_start` snapshot): analysis, floorplan and
        placement are taken over as they are; only routing and sign-off run. Used when a block's routing is retried with better
        routing tools, so its approved floorplan and placement are not thrown away."""
        import glob
        snap = sorted(glob.glob(os.path.join(old_run_dir, "snapshots", "*_routing_all_r1_start.json")))
        if not snap:
            raise RuntimeError(f"no routing start snapshot in {old_run_dir}")
        self.store.restore(snap[0])
        s = self.store.s
        s["wires"], s["vias"], s["pins"] = [], [], []
        s.pop("strap_n", None)
        s.pop("strap_nb", None)
        old = json.load(open(os.path.join(old_run_dir, "run_record.json"))) if os.path.exists(os.path.join(old_run_dir, "run_record.json")) else {"stages": {}}
        for k in ("analysis", "floorplan", "placement"):
            self.record["stages"][k] = old["stages"].get(k)
        self.record["resumed_from"] = {"run_dir": old_run_dir, "snapshot": snap[0], "stages_taken_over": ["analysis", "floorplan", "placement"]}
        self._skip = ("analysis", "floorplan", "placement")

    def resume_from_signoff(self, old_run_dir):
        """Go on from the FINISHED layout of another run (its sign-off state, every wire in place): analysis, floorplan and
        placement are taken over, and the routing stage starts with the complete routing. For a debugger round whose ticket
        names a few nets: the worker changes those, the rest of a clean layout is not routed again."""
        f = os.path.join(old_run_dir, "signoff", "layout_state.json")
        if not os.path.exists(f):
            raise RuntimeError(f"no sign-off layout in {old_run_dir}")
        self.store.s = json.load(open(f))
        self.store.version += 1
        rp = os.path.join(old_run_dir, "run_record.json")
        old = json.load(open(rp)) if os.path.exists(rp) else {"stages": {}}
        for k in ("analysis", "floorplan", "placement"):
            self.record["stages"][k] = (old.get("stages") or {}).get(k)
        self.record["resumed_from"] = {"run_dir": old_run_dir, "snapshot": f, "stages_taken_over": ["analysis", "floorplan", "placement"],
                                       "routing": "continued from the finished layout of the earlier run"}
        self._skip = ("analysis", "floorplan", "placement", "compaction")

    def resume_in_routing(self, old_run_dir):
        """Go on with the routing of a run that stopped with nets open or rules failing: its analysis, floorplan and placement are
        taken over, and the routing starts from the wires that run had drawn (its last `*_routing_all_r<n>_worker` snapshot) instead of
        from an empty layout."""
        import glob
        snap = sorted(glob.glob(os.path.join(old_run_dir, "snapshots", "*_routing_all_r*_worker.json")))
        if not snap:
            raise RuntimeError(f"no routing snapshot in {old_run_dir}")
        self.store.restore(snap[-1])
        old = json.load(open(os.path.join(old_run_dir, "run_record.json")))
        for k in ("analysis", "floorplan", "placement"):
            self.record["stages"][k] = old["stages"].get(k)
        self.record["resumed_from"] = {"run_dir": old_run_dir, "snapshot": snap[-1], "stages_taken_over": ["analysis", "floorplan", "placement"],
                                       "routing": "continued from the wires of the earlier run"}
        self._skip = ("analysis", "floorplan", "placement")

    def run_debug_only(self, old_run_dir):
        """The debugger's rounds on the finished layout of another run: its stages, its sign-off folder and its layout are taken
        over as they are (that run is not touched), then the performance loop and the area loop run here. Used to compare two
        debuggers on the same starting layout."""
        t0 = time.time()
        old_run_dir = os.path.abspath(old_run_dir)
        old = json.load(open(os.path.join(old_run_dir, "run_record.json")))
        so_dir = os.path.join(self.run_dir, "signoff")
        shutil.rmtree(so_dir, ignore_errors=True)
        shutil.copytree(os.path.join(old_run_dir, "signoff"), so_dir)
        self.store.s = json.load(open(os.path.join(so_dir, "layout_state.json")))
        self.store.version += 1
        so = json.loads(json.dumps(old.get("signoff") or {}).replace(old_run_dir, self.run_dir))     # the file paths now point here
        if "views" not in (so.get("postsim") or {}):          # a run from before the bench existed: simulate its layout now
            from . import postsim
            if (so.get("lvs") or {}).get("match") and postsim.available() and postsim.testbench(self.design.d)[0] is not None:
                views = {"sch": os.path.join(C.DESIGNS_DIR, self.design.name, "schematic.spice"),
                         "pex": os.path.join(so_dir, "extracted_pex.spice"), "rc": os.path.join(so_dir, "extracted_rc.spice")}
                res = postsim.simulate(self.design.d, views, os.path.join(so_dir, "sim"))
                so["postsim"] = {"views": res, "targets": {v: postsim.targets(self.design.d, r) for v, r in res.items() if "error" not in r}}
        for k in ("analysis", "floorplan", "placement", "routing", "signoff", "post_route"):
            if (old.get("stages") or {}).get(k) is not None:
                self.record["stages"][k] = old["stages"][k]
        self.record["signoff"] = so
        self.record["resumed_from"] = {"run_dir": old_run_dir, "stages_taken_over": ["analysis", "floorplan", "placement", "routing", "signoff"],
                                       "what": "only the debugger's rounds were run here"}
        self._debug_bases = [old_run_dir]
        self.tb.stage = "verification"
        from . import debug as DBG
        self.record["stages"]["performance_before_debug"] = {"degraded": [x["metric"] for x in DBG.degraded(so)], "miss": DBG.perf_miss(DBG.degraded(so))}
        self.store.snapshot("taken_over")
        self.save_record()
        try:
            for rounds, fn in ((self.cfg.get("target_rounds", 1), self.debug_targets), (self.cfg.get("area_rounds", 1), self.debug_area)):
                if int(rounds) > 0:
                    try:
                        fn()
                    except Exception as e:
                        self.log.event("debug_round_error", kind=fn.__name__, error=repr(e)[:400])
        finally:
            self.record["wall_clock_s"] = round(time.time() - t0, 1)
            self.save_record()
            from . import report
            try:
                report.write(self.run_dir)
            except Exception as e:
                self.log.event("report_error", error=repr(e)[:300])
        return self.record

    def run(self):
        t0 = time.time()
        skip = getattr(self, "_skip", ())
        try:
            self.log.event("progress", text=f"run starts: {len(self.design.devices)} devices" + (f"; stages taken over from an earlier run: {', '.join(skip)}" if skip else ""))
        except Exception:
            pass
        try:
            if "analysis" not in skip:
                self.analyze()
            if "floorplan" not in skip:
                self.floorplan()
            if "placement" not in skip:
                self.placement()
            if "compaction" not in skip:
                try:
                    self.compaction()
                except Exception as e:                           # the step only improves: an error in it must not stop the run
                    self.log.event("compaction_error", error=repr(e)[:400], traceback=__import__("traceback").format_exc()[-1500:])
            self.routing()
        finally:
            so = self.signoff()
            if C.BALANCE and not self.cfg.get("ticket") and not self.design.d.get("block"):
                for rounds, fn in ((self.cfg.get("target_rounds", 1), self.debug_targets), (self.cfg.get("area_rounds", 1), self.debug_area)):
                    if int(rounds) > 0:
                        try:
                            fn()
                        except Exception as e:
                            self.log.event("debug_round_error", kind=fn.__name__, error=repr(e)[:400])
            self.record["wall_clock_s"] = round(time.time() - t0, 1)
            self.save_record()
            from . import report
            try:
                report.write(self.run_dir)
            except Exception as e:                               # the report is a summary: an error in it must not undo a finished layout
                self.log.event("report_error", error=repr(e)[:300])
            try:
                st_, so_ = self.log.stats(), (self.record.get("signoff") or {})
                self.log.event("run_done", text=f"{'DRC and LVS clean' if so_.get('clean') else 'NOT clean'}, {time.time() - t0:.0f} s, {st_['llm_calls']} model calls, "
                               f"{st_['tokens_total'] / 1e6:.1f} M tokens; files in {self.run_dir}")
            except Exception:
                pass
        return self.record
