#!/usr/bin/env bash
# The layout gallery and the step-by-step records of the 2026-11-28 Qwen3.5-9B evaluation (thinking on and off) -> results/debug
cd "$(dirname "${BASH_SOURCE[0]}")/.."
DESIGNS=$(python3 -c "
import json, glob, os
print(' '.join(sorted(os.path.basename(os.path.dirname(p)) for p in glob.glob('designs/*/design.json') if json.load(open(p)).get('level') in ('device-level', 'medium-hard-level', 'pll'))))")
python3 scripts/layout_gallery_html.py --designs $DESIGNS --models "qwen3.5-9b=thinking on" "qwen3.5-9b-nothink=thinking off" --since 20261128_0106 \
  --out results/debug/eval_9b_gen2_layouts.html --records eval_9b_gen2 --make-records \
  --title "Finished layouts: Qwen3.5-9B with the compact generators, thinking on and off (2026-11-28)" \
  --note "Agents only (no rule-based completion, no fallback router), balance rounds on."
