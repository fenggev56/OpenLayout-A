#!/usr/bin/env bash
# The comparators of the evaluation set with the agents (cell flow, balance on, the debugger's target rounds, a trace of every run).
#   nohup setsid scripts/eval_cmp_job.sh deepseek            > logs/cmp_eval/<tag>_deepseek.out 2>&1 &     hosted, thinking off, a process per design
#   nohup setsid scripts/eval_cmp_job.sh qwen "<gpus: 0 1 3>" > logs/cmp_eval/<tag>_qwen.out 2>&1 &        local Qwen3.5-9B, thinking off, a server per GPU
# DESIGNS (default: every comp_* the engine can draw), TAG (default cmp_eval), ROUNDS (target rounds, default 2), CAP (million tokens
# per process, default 40), PER_SERVER (designs at the same time on one local server, default 3), PORT0 (default 8171).
# The list of runs: logs/<TAG>/<model>_runs.tsv (design, log). The local servers are stopped when everything is done.
HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"; cd "$HERE/.."
MODE=$1; TAG=${TAG:-cmp_eval}
[ "$MODE" = qwen ] && export OLA_MODEL_NAME=${OLA_MODEL_NAME:-qwen3.5-9b-nothink}
source env.sh
export OLA_BALANCE=1 OLA_TRACE=1 OLA_NO_THINKING=1
say() { echo "== $(date '+%F %T') $*"; }
mkdir -p logs/$TAG
DESIGNS=(${DESIGNS:-$($OLA_PY - <<'PY'
import json, os, sys
sys.path.insert(0, ".")
from ola import config as C
print(" ".join(r["design"] for r in json.load(open(os.path.join(C.EVAL_SET, "index.json"))) if r["group"] == "cmp" and not r["engine_cannot_draw_yet"]))
PY
)})
ARGS="--parallel 5 --trace --target-rounds ${ROUNDS:-2} --area-rounds 0 ${CELL_ARGS:-}"
WP=()
if [ "$MODE" = deepseek ]; then
  export OLA_API_KEY_FILE=$HOME/.config/openlayout-a/deepseek.key OLA_MODEL_LABEL=deepseek-flash-nothink
  printf "design\tlog\n" > logs/$TAG/deepseek_runs.tsv
  for d in "${DESIGNS[@]}"; do
    $OLA_PY -u run.py $d --provider openai-chat --model deepseek-flash --api-base https://api.deepseek.com --token-budget ${CAP:-40} $ARGS > logs/$TAG/deepseek_$d.log 2>&1 &
    WP+=($!); printf "%s\tlogs/%s/deepseek_%s.log\n" $d $TAG $d >> logs/$TAG/deepseek_runs.tsv
    sleep 2
  done
  say "deepseek: ${#DESIGNS[@]} designs started: ${DESIGNS[*]}"
  wait "${WP[@]}"
  say "ALL DONE"
  grep -h "done:\|budget_used_up" logs/$TAG/deepseek_*.log | cut -c1-300
  exit 0
fi
GPUS=($2); PORT0=${PORT0:-8171}; PER=${PER_SERVER:-3}
export NCCL_P2P_DISABLE=1
VLLM=/home/USER/miniforge3/envs/vllm_serve/bin
export LD_LIBRARY_PATH=/home/USER/miniforge3/envs/vllm_serve/lib:${LD_LIBRARY_PATH:-} PATH=$VLLM:$PATH
PIDS=(); PORTS=()
stop_server() { kill -TERM -- -$1 2>/dev/null; for i in 1 2 3 4 5 6; do pgrep -g $1 > /dev/null || return 0; sleep 2; done; kill -KILL -- -$1 2>/dev/null; }
cleanup() { for p in "${PIDS[@]}"; do stop_server $p; done; say "servers stopped"; }
trap cleanup EXIT
k=0
for g in "${GPUS[@]}"; do
  port=$((PORT0 + k)); k=$((k + 1))
  CUDA_VISIBLE_DEVICES=$g setsid $VLLM/vllm serve "$OLA_MODEL_PATH" --served-model-name "$OLA_MODEL_NAME" --host 127.0.0.1 --port $port \
    --tensor-parallel-size 1 --max-model-len ${MAXLEN:-262144} --gpu-memory-utilization 0.92 --reasoning-parser qwen3 --enable-auto-tool-choice \
    --tool-call-parser qwen3_coder --limit-mm-per-prompt '{"image": 8}' --seed 0 > logs/$TAG/vllm_$port.log 2>&1 &
  PIDS+=($!); PORTS+=($port)
done
UP=()
for port in "${PORTS[@]}"; do
  for i in $(seq 1 150); do curl -s -m 5 http://127.0.0.1:$port/v1/models > /dev/null && { UP+=($port); break; }; sleep 10; done
done
say "servers up on ports ${UP[*]} (${#UP[@]} of ${#PORTS[@]})"
[ "${#UP[@]}" -gt 0 ] || { say "no server came up"; exit 1; }
printf "design\tlog\n" > logs/$TAG/qwen_runs.tsv
# every server takes its share of the designs, PER at the same time, the rest after them
for i in "${!UP[@]}"; do
  p=${UP[$i]}; mine=()
  for j in "${!DESIGNS[@]}"; do [ $((j % ${#UP[@]})) -eq $i ] && mine+=("${DESIGNS[$j]}"); done
  (
    while [ "${#mine[@]}" -gt 0 ]; do
      now=("${mine[@]:0:$PER}"); mine=("${mine[@]:$PER}"); bp=()
      for d in "${now[@]}"; do
        OLA_API_BASE=http://127.0.0.1:$p/v1 OLA_REVIEW_API_BASE=http://127.0.0.1:$p/v1 $OLA_PY -u run.py $d $ARGS > logs/$TAG/qwen_$d.log 2>&1 &
        bp+=($!); printf "%s\tlogs/%s/qwen_%s.log\n" $d $TAG $d >> logs/$TAG/qwen_runs.tsv
        sleep 2
      done
      wait "${bp[@]}"
    done
  ) &
  WP+=($!)
  say "port $p: ${mine[*]}"
done
wait "${WP[@]}"
say "ALL DONE"
grep -h "done:" logs/$TAG/qwen_*.log | cut -c1-300
