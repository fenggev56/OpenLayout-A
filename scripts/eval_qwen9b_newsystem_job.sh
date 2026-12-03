#!/usr/bin/env bash
# The flow with compaction, the routing optimisation round and the block reshape (2026-12-01) on the local model, thinking off:
# opamp_miller and ldo_leung2004 (cell flow, a server each) and pll_shi2007 (hierarchical flow, the other servers).
#   nohup setsid scripts/eval_qwen9b_newsystem_job.sh "<gpus, e.g. 0 1 3 4 5 7>" > logs/qwen9b_newsystem.out 2>&1 &
# One vLLM server per GPU. Agents only, balance on, a trace of every run. The servers are stopped when everything is done.
HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"; cd "$HERE/.."
export OLA_MODEL_NAME=${OLA_MODEL_NAME:-qwen3.5-9b-nothink}
source env.sh
GPUS=($1); TAG=${TAG:-qwen9b_newsystem}; PORT0=${PORT0:-8161}
CELLS=(${CELLS-opamp_miller ldo_leung2004}); PLL=${PLL:-pll_shi2007}
export OLA_BALANCE=1 OLA_TRACE=1 OLA_NO_THINKING=1 NCCL_P2P_DISABLE=1
VLLM=/home/USER/miniforge3/envs/vllm_serve/bin
export LD_LIBRARY_PATH=/home/USER/miniforge3/envs/vllm_serve/lib:${LD_LIBRARY_PATH:-} PATH=$VLLM:$PATH
say() { echo "== $(date '+%F %T') $*"; }
mkdir -p logs/$TAG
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
[ "${#UP[@]}" -gt "${#CELLS[@]}" ] || { say "not enough servers"; exit 1; }
printf "design\tkind\tlog\tstarted\n" > logs/$TAG/runs.tsv
WP=()
for i in "${!CELLS[@]}"; do
  d=${CELLS[$i]}; p=${UP[$i]}
  OLA_API_BASE=http://127.0.0.1:$p/v1 OLA_REVIEW_API_BASE=http://127.0.0.1:$p/v1 $OLA_PY -u run.py $d > logs/$TAG/$d.log 2>&1 &
  WP+=($!); printf "%s\tcell\tlogs/%s/%s.log\t%s\n" $d $TAG $d "$(date '+%F %T')" >> logs/$TAG/runs.tsv
  say "$d started on port $p"
done
REST=("${UP[@]:${#CELLS[@]}}")
if [ -n "$PLL" ]; then
  OLA_CONSTRAINTS=$PWD/constraints_pll $OLA_PY -u run_pll.py $PLL --servers "$(IFS=,; echo "${REST[*]}")" --block-minutes 90 --block-debug-rounds 0 --debug-rounds 0 --area-rounds 1 \
    ${PLL_ARGS:-} > logs/$TAG/$PLL.log 2>&1 &
  WP+=($!); printf "%s\thier\tlogs/%s/%s.log\t%s\n" $PLL $TAG $PLL "$(date '+%F %T')" >> logs/$TAG/runs.tsv
  say "$PLL started on ports ${REST[*]}"
fi
wait "${WP[@]}"
say "ALL DONE"
grep -h "done:\|run dir" logs/$TAG/*.log | cut -c1-300
