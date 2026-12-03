#!/usr/bin/env bash
# Evaluation of the synthesized digital blocks (2026-12-01): one PLL and one ADC of the evaluation set, thinking off.
#   scripts/eval_digital_job.sh deepseek                      hosted deepseek-flash
#   scripts/eval_digital_job.sh qwen "0 1 3 4 5 7"            local Qwen3.5-9B, one vLLM server per GPU
# Each run resumes the last clean run of the design (BASE_<design> below) with --digital: the partition and the block layouts of
# that run are kept, the agents decide which sub-circuits become synthesized standard-cell blocks (yosys + OpenROAD), only what
# changes is laid out again, then the top level (floorplan, pin alignment of the synthesized blocks, routing, sign-off, post-route
# simulation) is done by the model under test. adc_prefasi2009 has only a deepseek-flash run to resume from, so the Qwen run of
# the ADC reuses analog blocks drawn by deepseek-flash agents.
# Logs: logs/digital_<model>/<design>.log, runs.tsv. The key is read from its file by ola/config.api_key(); it is never on a
# command line, in a log or in a run folder.
HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"; cd "$HERE/.."
WHO=${1:-deepseek}; GPUS=($2)
DESIGNS=(${DESIGNS:-pll_shi2007 adc_prefasi2009})
declare -A BASE
if [ "$WHO" = deepseek ]; then
  BASE[pll_shi2007]=${BASE_PLL:-runs/pll_shi2007/20261201_005035}; BASE[adc_prefasi2009]=${BASE_ADC:-runs/adc_prefasi2009/20261129_075553}
else
  BASE[pll_shi2007]=${BASE_PLL:-runs/pll_shi2007/20261201_054937}; BASE[adc_prefasi2009]=${BASE_ADC:-runs/adc_prefasi2009/20261129_075553}
fi
TAG=${TAG:-digital_$WHO}; mkdir -p logs/$TAG
ARGS="--block-minutes 90 --block-debug-rounds 0 --debug-rounds 0 --area-rounds 1 --digital ${RUN_ARGS:-}"
say() { echo "== $(date '+%F %T') $*"; }
printf "design\tkind\tlog\tstarted\n" > logs/$TAG/runs.tsv
WP=()
if [ "$WHO" = deepseek ]; then
  source env.sh
  export OLA_API_KEY_FILE=${KEY:-$HOME/.config/openlayout-a/deepseek.key} OLA_NO_THINKING=1 OLA_MODEL_LABEL=deepseek-flash-nothink OLA_BALANCE=1 OLA_TRACE=1
  API="--provider openai-chat --model ${MODEL:-deepseek-flash} --api-base ${BASE_URL:-https://api.deepseek.com}"
  for d in "${DESIGNS[@]}"; do
    CN=""; [ -f constraints_pll/$d.spice ] && CN=$PWD/constraints_pll
    OLA_CONSTRAINTS=$CN $OLA_PY -u run_pll.py $d $API --token-budget ${CAP:-100} $ARGS --resume ${BASE[$d]} > logs/$TAG/$d.log 2>&1 &
    WP+=($!); printf "%s\thier\tlogs/%s/%s.log\t%s\n" $d $TAG $d "$(date '+%F %T')" >> logs/$TAG/runs.tsv
    say "$d started (resumes ${BASE[$d]})"
  done
  wait "${WP[@]}"
else
  export OLA_MODEL_NAME=${OLA_MODEL_NAME:-qwen3.5-9b-nothink}
  source env.sh
  export OLA_BALANCE=1 OLA_TRACE=1 OLA_NO_THINKING=1 NCCL_P2P_DISABLE=1
  VLLM=/home/USER/miniforge3/envs/vllm_serve/bin
  export LD_LIBRARY_PATH=/home/USER/miniforge3/envs/vllm_serve/lib:${LD_LIBRARY_PATH:-} PATH=$VLLM:$PATH
  PIDS=(); PORTS=(); PORT0=${PORT0:-8181}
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
  [ "${#UP[@]}" -ge "${#DESIGNS[@]}" ] || { say "not enough servers"; exit 1; }
  per=$(( ${#UP[@]} / ${#DESIGNS[@]} ))
  for i in "${!DESIGNS[@]}"; do
    d=${DESIGNS[$i]}; mine=("${UP[@]:$((i * per)):$per}")
    CN=""; [ -f constraints_pll/$d.spice ] && CN=$PWD/constraints_pll
    OLA_CONSTRAINTS=$CN $OLA_PY -u run_pll.py $d --servers "$(IFS=,; echo "${mine[*]}")" $ARGS --model-free --resume ${BASE[$d]} > logs/$TAG/$d.log 2>&1 &
    WP+=($!); printf "%s\thier\tlogs/%s/%s.log\t%s\n" $d $TAG $d "$(date '+%F %T')" >> logs/$TAG/runs.tsv
    say "$d started on ports ${mine[*]} (resumes ${BASE[$d]})"
  done
  wait "${WP[@]}"
fi
say "ALL DONE"
grep -h "done:\|run dir\|resuming" logs/$TAG/*.log | cut -c1-300
