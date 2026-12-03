"""One floorplan candidate, as a process of its own:  python -m ola.fpcand <spec.json>

The floorplan stage of a cell (workflow.Run.floorplan_candidates) starts several workers at the same time. The arrangement
search of the floorplan tools is plain Python, so workers in threads of one process would wait for each other; each candidate
therefore is a small run of its own, in <run>/floorplan_candidates/r<round>_c<k>/, with its own layout state, engine, toolbox
and log (transcript.md, llm_calls.jsonl, tool_calls.jsonl, episodes/ as in any run folder). It does one worker episode on the
state the parent gives it and writes

    state.json     the layout state it ended with
    result.json    steps, the rule gate, the cost, the outline, tokens (the parent ranks the candidates by it and adds the tokens
                   to its own count)
"""
import json, os, sys, traceback


def merge_logs(run_dir, cand_dir, tag, offset, number):
    """Make a candidate's work part of its parent run's own logs, so that everything that reads a run folder (the step-by-step
    page of scripts/trace_html.py, the token and time statistics) sees the candidates like any other episode:
        episodes/<n>_floorplan_worker_<tag>.json    the candidate's episode; `number()` gives <n> (a string that sorts in place)
        llm_calls.jsonl, tool_calls.jsonl           its calls, on the parent's clock (`offset` seconds), marked with scope = tag
        events.jsonl                                its llm and tool events, likewise
    Nothing is removed from the candidate's folder. Returns the number of episodes merged."""
    import glob
    n = 0
    for f in sorted(glob.glob(os.path.join(cand_dir, "episodes", "*.json"))):
        ep = json.load(open(f))
        ep["candidate"] = {"folder": os.path.relpath(cand_dir, run_dir), "tag": tag}
        json.dump(ep, open(os.path.join(run_dir, "episodes", f"{number()}_{ep.get('stage', 'floorplan')}_{ep.get('role', 'worker')}_{ep.get('tag', tag)}.json"), "w"), indent=1, default=str)
        n += 1
    for name, keep in (("llm_calls.jsonl", None), ("tool_calls.jsonl", None), ("events.jsonl", ("llm", "tool"))):
        src = os.path.join(cand_dir, name)
        if not os.path.exists(src):
            continue
        out = []
        for line in open(src):
            try:
                e = json.loads(line)
            except Exception:
                continue
            if keep and e.get("event") not in keep:
                continue
            out.append(json.dumps({**e, "t": round(e.get("t", 0) + offset, 2), "scope": tag}, default=str))
        if out:
            with open(os.path.join(run_dir, name), "a") as f_:
                f_.write("\n".join(out) + "\n")
    return n


def main(spec_path):
    spec = json.load(open(spec_path))
    import threading, time
    parent = os.getppid()

    def watch():                                             # the run that started this worker is gone (stopped, crashed): end too
        while True:
            time.sleep(2.0)
            if os.getppid() != parent:
                os._exit(3)
    threading.Thread(target=watch, daemon=True).start()
    from . import llm as LM
    from .design import Design
    from .workflow import Run
    if spec.get("token_budget") is not None:
        LM.set_budget(max(1.0, spec["token_budget"]))
    try:
        d = Design(spec["design_name"], spec["design_path"])
        run = Run(spec["design_name"], spec["dir"], spec["cfg"], design=d)
        res = run.candidate_episode(spec)
    except Exception as e:
        res = {"round": spec.get("round"), "k": spec.get("k"), "error": repr(e)[:400], "traceback": traceback.format_exc()[-2000:]}
    json.dump(res, open(os.path.join(spec["dir"], "result.json"), "w"), indent=1, default=str)


if __name__ == "__main__":
    main(sys.argv[1])
