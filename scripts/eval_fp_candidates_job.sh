#!/usr/bin/env bash
# Evaluation of the flow with floorplan candidates and architecture pictures (2026-11-29) on a hosted model, thinking off:
# the comparator, the three LDOs (cell flow) and the three PLLs (hierarchical flow), every design a process of its own.
#   scripts/eval_fp_candidates_job.sh [tag=fpcand]
# Same switches as the runs it is compared with (cells: runs <design>/20261129_175135; PLLs: the deepseek-flash-nothink runs of
# 2026-11-28): balance on, 5 review rounds for a cell, no debugger rounds, PLL blocks 90 minutes at most.
# Environment: CELLS / PLLS (lists, "none" = skip), CAP_CELL / CAP_PLL (million tokens per process), MODEL, BASE, KEY (key file).
# The key is read by ola/config.api_key() from the key file; it is never on a command line, in a log or in a run folder.
HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"; cd "$HERE/.."; source env.sh
TAG=${1:-fpcand}
# THINK=1: the agents think before they answer (the model's default reasoning); the run is then recorded as deepseek-flash.
if [ "${THINK:-0}" = 1 ]; then export OLA_NO_THINKING=0 OLA_MODEL_LABEL=${LABEL:-deepseek-flash}; else export OLA_NO_THINKING=1 OLA_MODEL_LABEL=${LABEL:-deepseek-flash-nothink}; fi
export OLA_API_KEY_FILE=${KEY:-$HOME/.config/openlayout-a/deepseek.key} OLA_BALANCE=1
API="--provider openai-chat --model ${MODEL:-deepseek-flash} --api-base ${BASE:-https://api.deepseek.com}"
CELLS=${CELLS:-comp_strongarm ldo_yan2008 ldo_leung2004 ldo_rinconmora1998}
PLLS=${PLLS:-pll_schober2016 pll_shi2007 pll_williams2004}
mkdir -p logs/$TAG
TSV=logs/$TAG/runs.tsv; [ -f $TSV ] || printf "design\tkind\tlog\tstarted\n" > $TSV
PIDS=()
if [ "$CELLS" != none ]; then for d in $CELLS; do
  OLA_TRACE=1 $OLA_PY -u run.py $d $API --token-budget ${CAP_CELL:-60} --parallel 5 --rounds 5 --trace --target-rounds 0 --area-rounds 0 ${CELL_ARGS:-} > logs/$TAG/$d.log 2>&1 &
  PIDS+=($!); printf "%s\tcell\tlogs/%s/%s.log\t%s\n" $d $TAG $d "$(date '+%F %T')" >> $TSV
done; fi
if [ "$PLLS" != none ]; then for d in $PLLS; do
  OLA_CONSTRAINTS=$PWD/constraints_pll $OLA_PY -u run_pll.py $d $API --token-budget ${CAP_PLL:-150} --block-minutes 90 --block-debug-rounds 0 --debug-rounds 0 --area-rounds 1 ${PLL_ARGS:-} > logs/$TAG/$d.log 2>&1 &
  PIDS+=($!); printf "%s\thier\tlogs/%s/%s.log\t%s\n" $d $TAG $d "$(date '+%F %T')" >> $TSV
done; fi
echo "== $(date '+%F %T') started ${#PIDS[@]} runs: ${PIDS[*]}"
wait "${PIDS[@]}"
echo "== $(date '+%F %T') ALL DONE"
grep -h "done:\|budget_used_up\|run dir" logs/$TAG/*.log | cut -c1-320
