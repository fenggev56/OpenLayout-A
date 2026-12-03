#!/usr/bin/env bash
# The debugger agent compared with thinking on and off, on the SAME finished layouts (every other agent as the layouts were made).
#   scripts/debug_flow_eval.sh <tag> <base run dir> [<base run dir> ...]
# For every base run two runs are started side by side: run.py <design> --debug-from <base> --debugger-thinking on | off
# (the debugger's rounds only: diagnosis by the debugger agent, the owning stage done again, kept only if it loses less).
# Environment: the model back end as for the base runs (OLA_API_KEY_FILE, API="--provider ... --model ... --api-base ..."),
# OLA_NO_THINKING=1 for the other agents, ROUNDS (default 2) debugger rounds, CAP (default 60) million tokens per process.
# Logs: logs/debug_flow/<tag>_<design>_<on|off>.log; the list of runs: logs/debug_flow/<tag>_runs.tsv (design, variant, base, log).
HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"; cd "$HERE/.."; source env.sh
TAG=$1; shift
export OLA_BALANCE=1 OLA_TRACE=1
API=${API:---provider openai-chat --model deepseek-flash --api-base https://api.deepseek.com}
mkdir -p logs/debug_flow
TSV=logs/debug_flow/${TAG}_runs.tsv
[ -f $TSV ] || printf "design\tvariant\tbase\tlog\n" > $TSV
PIDS=()
for base in "$@"; do
  d=$(basename "$(dirname "$base")")
  for v in off on; do
    log=logs/debug_flow/${TAG}_${d}_${v}.log
    $OLA_PY -u run.py $d $API --token-budget ${CAP:-60} --parallel 5 --trace --debug-from "$base" --debugger-thinking $v \
        --target-rounds ${ROUNDS:-2} --area-rounds 0 > $log 2>&1 &
    PIDS+=($!)
    printf "%s\t%s\t%s\t%s\n" "$d" "$v" "$base" "$log" >> $TSV
    sleep 3                                   # two runs of one design must not get the same time stamp as their folder name
  done
done
echo "== $(date '+%F %T') started ${#PIDS[@]} debugger runs: ${PIDS[*]}"
wait "${PIDS[@]}"
echo "== $(date '+%F %T') ALL DONE"
grep -h "done:\|budget_used_up" logs/debug_flow/${TAG}_*_o*.log | cut -c1-300
