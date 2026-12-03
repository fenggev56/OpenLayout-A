#!/usr/bin/env bash
# Wait for free GPUs, serve a local model with vLLM, run every design with the agents (cells, then the PLLs), evaluate, stop the servers.
#   nohup setsid scripts/eval_model_job.sh <model folder> <served name> [gpus per server=2] [max servers=3] > logs/eval_<name>.out 2>&1 &
# Model-free parts stay off (no rule-based floorplan completion, no fallback router, no scripted policy, no strategies).
# Waiting: every 5 minutes; starts when at least <gpus per server> GPUs hold under 500 MiB in two checks in a row; gives up after 24 h.
# Starts with one server; while cells are queued, a further server joins whenever <gpus per server> more GPUs become free.
# STAGES="cells plls eval" (default) chooses what to run, e.g. STAGES="cells eval" for the cells only.
# OLA_NO_THINKING=1 runs every agent with thinking off (run.py and run_pll.py read it); serve the model under its own name then,
# e.g. qwen3.5-9b-nothink, so the records and result files of the two modes stay apart.
# PLL_ARGS (default "--block-minutes 90") are extra run_pll.py options, e.g. PLL_ARGS="--block-minutes 120 --resume" to take over
# the blocks this model finished in its latest earlier run; PLL_TAG is added to the PLL log's name.
HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"; cd "$HERE/.."
export OLA_MODEL_PATH="$1" OLA_MODEL_NAME="$2"; PER=${3:-2}; MAXS=${4:-3}; STAGES=" ${STAGES:-cells plls eval} "
source env.sh
has() { case "$STAGES" in *" $1 "*) return 0;; esac; return 1; }
VLLM=/home/USER/miniforge3/envs/vllm_serve/bin
export LD_LIBRARY_PATH=/home/USER/miniforge3/envs/vllm_serve/lib:${LD_LIBRARY_PATH:-} PATH=$VLLM:$PATH
say() { echo "== $(date '+%F %T') $*"; }
# GPUS="0 3" limits the job to these GPUs (two copies of the job, e.g. thinking on and off, then never take the same one)
freegpus() { nvidia-smi --query-gpu=index,memory.used --format=csv,noheader,nounits | awk -F', ' '$2<500{print $1}' | while read g; do
  case " ${GPUS:-$g} " in *" $g "*) echo $g;; esac; done; }
# two GPUs of this machine hang in peer-to-peer set-up: NCCL in its first all_reduce, and vLLM's own all-reduce during graph capture.
# Both are turned off (NCCL_P2P_DISABLE, --disable-custom-all-reduce); the GPUs then talk through host memory
export NCCL_P2P_DISABLE=1
PORT0=${PORT0:-8131}        # first server port; a second copy of this job (e.g. the cells while the PLLs still run) needs another one
# QUEUE=<file> joins the cell queue of a copy that is already running (one more server for it); WPS = cell workers per server
PIDS=(); USED=" "; Q=${QUEUE:-logs/eval_${OLA_MODEL_NAME}_queue_$PORT0.txt}; WPS=${WPS:-1}; UPF=logs/eval_${OLA_MODEL_NAME}_ports_$PORT0.txt; : > $UPF
# every server runs in its own session (setsid), so its engine and worker processes are stopped with it as one group
stop_server() { kill -TERM -- -$1 2>/dev/null; for i in 1 2 3 4 5 6; do pgrep -g $1 > /dev/null || return 0; sleep 2; done; kill -KILL -- -$1 2>/dev/null; }
cleanup() { for p in "${PIDS[@]}"; do stop_server $p; done; say "servers stopped"; }
trap cleanup EXIT
start_server() {            # start_server <gpu ids> <port>: returns 0 when the server answers (up to 25 minutes)
  say "starting a server on GPUs $1, port $2"
  CUDA_VISIBLE_DEVICES=$1 setsid $VLLM/vllm serve "$OLA_MODEL_PATH" --served-model-name "$OLA_MODEL_NAME" --host 127.0.0.1 --port $2 \
    --tensor-parallel-size $PER --disable-custom-all-reduce --max-model-len ${MAXLEN:-131072} --gpu-memory-utilization 0.92 --reasoning-parser qwen3 --enable-auto-tool-choice \
    --tool-call-parser qwen3_coder --limit-mm-per-prompt '{"image": 8}' --seed 0 > logs/vllm_${OLA_MODEL_NAME}_$2.log 2>&1 &
  local pid=$!; PIDS+=($pid)
  for i in $(seq 1 150); do
    curl -s -m 5 http://127.0.0.1:$2/v1/models > /dev/null && { echo $2 >> $UPF; say "server up on port $2"; return 0; }
    kill -0 $pid 2>/dev/null || break
    sleep 10
  done
  say "the server on port $2 did not come up (see logs/vllm_${OLA_MODEL_NAME}_$2.log)"; stop_server $pid; return 1
}
newgpus() { for g in $(freegpus); do case "$USED" in *" $g "*) ;; *) echo $g;; esac; done; }
cell_worker() {             # cell_worker <port>: takes three designs at a time from the queue until it is empty
  while :; do
    b=$(flock $Q.lock bash -c "head -3 $Q | paste -sd,; sed -i 1,3d $Q")
    [ -z "$b" ] && break
    scripts/run_batches.sh $1 "$b" >> logs/eval_${OLA_MODEL_NAME}_cells_$1.log 2>&1
  done
}
if has cells || has plls; then
say "waiting for $PER free GPUs to serve $OLA_MODEL_NAME from $OLA_MODEL_PATH"
ok=0
for i in $(seq 1 288); do
  n=$(freegpus | wc -l)
  if [ "$n" -ge "$PER" ]; then ok=$((ok+1)); else ok=0; fi
  [ "$ok" -ge 2 ] && break
  [ $((i % 12)) -eq 0 ] && say "still waiting: $n GPU(s) free"
  sleep 300
done
[ "$ok" -ge 2 ] || { say "no $PER free GPUs within 24 h: giving up"; exit 1; }
G=($(freegpus)); ids=$(IFS=,; echo "${G[*]:0:$PER}"); USED="$USED${ids//,/ } "; NSRV=1
start_server $ids $PORT0 || exit 1
if ! has cells; then        # no cell queue during which servers could join: start the others now, from the GPUs free at this moment
  while [ "$NSRV" -lt "$MAXS" ]; do
    N1=($(newgpus)); [ "${#N1[@]}" -ge "$PER" ] || break
    ids=$(IFS=,; echo "${N1[*]:0:$PER}"); USED="$USED${ids//,/ } "; port=$((PORT0+NSRV)); NSRV=$((NSRV+1))
    start_server $ids $port
  done
fi
fi
[ -d results/_before_$OLA_MODEL_NAME ] || { mkdir -p results/_before_$OLA_MODEL_NAME; cp results/*.md results/*.json results/*.csv results/layout_eval/summary.* results/_before_$OLA_MODEL_NAME/ 2>/dev/null; }
# ---- cells: a queue, three designs at a time per server; more servers (up to $MAXS) join when further GPUs become free
NCELLS=$(ls designs | grep -v "^pll_\|^_" | wc -l)
if has cells && [ -z "${QUEUE:-}" ]; then python3 -c "
import json, glob, os
lv = '${CELL_LEVELS:-device-level medium-hard-level}'.split()      # CELL_LEVELS='device-level medium-hard-level ldo bandgap cmp' adds the new flat designs (cmp: the ten dataset comparators)
print('\n'.join(sorted(os.path.basename(os.path.dirname(p)) for p in glob.glob('designs/*/design.json') if json.load(open(p)).get('level') in lv)))" > $Q; rm -f logs/eval_${OLA_MODEL_NAME}_cells_*.log; fi
if has cells; then
WP=(); for w in $(seq 1 $WPS); do cell_worker $PORT0 & WP+=($!); done
while [ -s $Q ] && [ "$NSRV" -lt "$MAXS" ]; do
  sleep 300
  N1=($(newgpus)); [ "${#N1[@]}" -ge "$PER" ] || continue
  sleep 120
  N2=" $(newgpus | tr '\n' ' ')"; pick=()
  for g in "${N1[@]}"; do case "$N2" in *" $g "*) pick+=($g);; esac; done
  [ "${#pick[@]}" -ge "$PER" ] || continue
  ids=$(IFS=,; echo "${pick[*]:0:$PER}"); USED="$USED${ids//,/ } "; port=$((PORT0+NSRV)); NSRV=$((NSRV+1))
  start_server $ids $port && for w in $(seq 1 $WPS); do cell_worker $port & WP+=($!); done
done
wait "${WP[@]}"
fi
UP=($(cat $UPF 2>/dev/null))
has cells && say "cells done: $(grep -h 'done:' logs/eval_${OLA_MODEL_NAME}_cells_*.log | wc -l) of $NCELLS runs reached sign-off; servers on ports ${UP[*]}"
if has plls; then
# ---- the three PLLs, with the schematic labels as constraints
export OLA_CONSTRAINTS=$PWD/constraints_pll
$OLA_PY -u run_pll.py pll_schober2016 pll_shi2007 pll_williams2004 --servers "$(IFS=,; echo "${UP[*]}")" ${PLL_ARGS:---block-minutes 90} \
  --block-debug-rounds 0 --debug-rounds 0 --area-rounds 1 > logs/eval_${OLA_MODEL_NAME}_plls${PLL_TAG:-}.log 2>&1
unset OLA_CONSTRAINTS
say "PLLs: $(grep -c 'done:' logs/eval_${OLA_MODEL_NAME}_plls${PLL_TAG:-}.log) of 3 reached sign-off"
fi
# ---- evaluation of this model's runs only (the latest finished run of every design by this model)
if has eval; then
export OLA_EVAL_MODEL=$OLA_MODEL_NAME
(flock 9
$OLA_PY evaluate.py > logs/eval_${OLA_MODEL_NAME}_evaluate.log 2>&1; say "evaluate.py exit $?"; cp results/EVALUATION.md results/EVALUATION_$OLA_MODEL_NAME.md
$OLA_PY scripts/score_layout_eval.py > logs/eval_${OLA_MODEL_NAME}_layout_eval.log 2>&1; say "score_layout_eval exit $?"; cp results/layout_eval/summary.md results/layout_eval_summary_$OLA_MODEL_NAME.md
) 9> logs/.evaluate.lock
$OLA_PY scripts/pll_summary.py --model "$OLA_MODEL_NAME" > logs/eval_${OLA_MODEL_NAME}_pll_summary.log 2>&1; say "pll_summary exit $?"
RUNS=$($OLA_PY - <<PY
import glob, json, os
out = []
for d in ("pll_schober2016", "pll_shi2007", "pll_williams2004"):
    for r in sorted(glob.glob(f"runs/{d}/*"), reverse=True):
        try:
            rec = json.load(open(r + "/run_record.json"))
        except Exception:
            continue
        if rec.get("model") == "$OLA_MODEL_NAME" and os.path.exists(r + "/signoff/signoff.json"):
            out.append(r.replace("runs/", "", 1)); break
print(" ".join(out))
PY
)
[ -n "$RUNS" ] && { $OLA_PY scripts/eval_labels.py $RUNS > logs/eval_${OLA_MODEL_NAME}_labels.log 2>&1; cp results/PLL_label_eval.md results/PLL_label_eval_$OLA_MODEL_NAME.md; say "eval_labels exit $?"; }
fi
say "ALL DONE"
