#!/usr/bin/env python3
"""Let the model label the schematic of a design: groups to match, dummies, protection, net classes and matched nets, with reasons.

  $OLA_PY scripts/label_schematic.py pll_shi2007 [...] [--servers 8111 | --provider openai --model ...] [--install]

Per design: runs/_labels/<design>/<model>/labels.json (the format of ola/constraints.py) and scores.json (agreement with the
designer's notes, which the model does not see).
--install copies labels.json to designs/<design>/constraints.json: from then on every run of the design obeys these labels.
Draw them: python3 scripts/layout_guide.py <design> --labels runs/_labels/<design>/<model>/labels.json
"""
import argparse, json, os, shutil, sys
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
from ola import config as C, llm as LM, labeler as LB

ap = argparse.ArgumentParser()
ap.add_argument("designs", nargs="+")
ap.add_argument("--servers", default="8111")
ap.add_argument("--install", action="store_true")
ap.add_argument("--no-thinking", action="store_true")
LM.add_cli(ap)
a = ap.parse_args()
base = C.API_BASE if LM.apply_cli(a) else f"http://127.0.0.1:{a.servers.split(',')[0]}/v1"
llm = LM.LLM(base, temperature=0.2, thinking=not a.no_thinking, max_tokens=6000 if not a.no_thinking else 2500)
avg = lambda v: round(sum(v) / len(v), 2) if v else None
for name in a.designs:
    out = os.path.join(C.RUNS_DIR, "_labels", name, C.MODEL_NAME.replace("/", "_"))
    print(f"[{name}] model {C.MODEL_NAME}", flush=True)
    cons, rows = LB.label_design(name, llm, out, log=lambda s: print(s, flush=True))
    ok = [r for r in rows if r.get("valid")]
    print(f"[{name}] {len(ok)}/{len(rows)} cells with valid labels; mean over cells that have designer's labels: grouping {avg([r['grouping'] for r in ok if r.get('grouping') is not None])}, "
          f"kind {avg([r['kind'] for r in ok if r.get('kind') is not None])}, nets {avg([r['nets'] for r in ok if r.get('nets') is not None])}, "
          f"net class {avg([r['net_class'] for r in ok if r.get('net_class') is not None])}; devices labelled {avg([r['devices_labelled'] for r in ok])} -> {out}/labels.json", flush=True)
    if a.install:
        shutil.copy(os.path.join(out, "labels.json"), os.path.join(C.DESIGNS_DIR, name, "constraints.json"))
        print(f"[{name}] installed as designs/{name}/constraints.json", flush=True)
print("llm:", json.dumps(LM.status()))
