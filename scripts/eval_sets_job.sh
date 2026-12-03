#!/usr/bin/env bash
# Serve the local model (env.sh: Qwen3.5-9B) on several GPUs, one server per GPU, and run the designs of some groups of the
# evaluation set with the agents; every server works on WPS designs at a time, taken one by one from a common queue.
#   nohup setsid scripts/eval_sets_job.sh <tag> "<gpus, e.g. 0 1 2 3 4 5 6 7>" <group> [<group> ...] > logs/eval_sets_<tag>.out 2>&1 &
#   groups: folders of $OLA_EVAL_SET (cmp, device_level, bandgap, amp, ldo, ...). The longest designs (comparator, bandgaps) go first.
# Agents only, balance rounds on, a trace of every run (OLA_BALANCE=1, OLA_TRACE=1); OLA_NO_THINKING=1 for thinking off.
# Per design the log line "[<design>] done: ..." and <run>/run_record.json ("wall_clock_s") hold result and run time;
# logs/eval_sets_<tag>_runs.tsv lists design, run folder, start, end and seconds as the job saw them.
HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"; cd "$HERE/.."; source env.sh
TAG=$1; GPUS=($2); shift 2; GROUPS_=("$@"); PORT0=${PORT0:-8141}; WPS=${WPS:-2}
export OLA_BALANCE=1 OLA_TRACE=1 NCCL_P2P_DISABLE=1
VLLM=/home/USER/miniforge3/envs/vllm_serve/bin
export LD_LIBRARY_PATH=/home/USER/miniforge3/envs/vllm_serve/lib:${LD_LIBRARY_PATH:-} PATH=$VLLM:$PATH
say() { echo "== $(date '+%F %T') $*"; }
Q=logs/eval_sets_${TAG}_queue.txt; TSV=logs/eval_sets_${TAG}_runs.tsv
python3 - "${GROUPS_[@]}" > $Q <<'PY'
import glob, os, sys
ev = os.environ["OLA_EVAL_SET"]
names = []
for g in sys.argv[1:]:
    for p in sorted(glob.glob(os.path.join(ev, g, "**", "agent_input", "design.json"), recursive=True)):
        n = os.path.basename(os.path.dirname(os.path.dirname(p)))
        if os.path.isdir(os.path.join("designs", n)) and n not in names:
            names.append(n)
first = [n for n in names if n.startswith(("comp_", "bgr_", "ota_", "opamp_", "ldo_"))]
print("\n".join(first + [n for n in names if n not in first]))
PY
say "$(wc -l < $Q) designs of ${GROUPS_[*]} queued; model $OLA_MODEL_NAME; GPUs ${GPUS[*]}; $WPS designs at a time per server"
printf "design\trun\tstart\tend\tseconds\n" > $TSV
PIDS=(); PORTS=()
stop_server() { kill -TERM -- -$1 2>/dev/null; for i in 1 2 3 4 5 6; do pgrep -g $1 > /dev/null || return 0; sleep 2; done; kill -KILL -- -$1 2>/dev/null; }
cleanup() { for p in "${PIDS[@]}"; do stop_server $p; done; say "servers stopped"; }
trap cleanup EXIT
k=0
for g in "${GPUS[@]}"; do
  port=$((PORT0 + k)); k=$((k + 1))
  CUDA_VISIBLE_DEVICES=$g setsid $VLLM/vllm serve "$OLA_MODEL_PATH" --served-model-name "$OLA_MODEL_NAME" --host 127.0.0.1 --port $port \
    --tensor-parallel-size 1 --max-model-len ${MAXLEN:-262144} --gpu-memory-utilization 0.92 --reasoning-parser qwen3 --enable-auto-tool-choice \
    --tool-call-parser qwen3_coder --limit-mm-per-prompt '{"image": 8}' --seed 0 > logs/vllm_${OLA_MODEL_NAME}_$port.log 2>&1 &
  PIDS+=($!); PORTS+=($port)
done
UP=()
for port in "${PORTS[@]}"; do
  for i in $(seq 1 150); do curl -s -m 5 http://127.0.0.1:$port/v1/models > /dev/null && { UP+=($port); break; }; sleep 10; done
done
say "servers up on ports ${UP[*]} (${#UP[@]} of ${#PORTS[@]})"
[ "${#UP[@]}" -gt 0 ] || { say "no server came up"; exit 1; }
worker() {                  # worker <port>: one design at a time from the queue
  while :; do
    d=$(flock $Q.lock bash -c "head -1 $Q; sed -i 1d $Q")
    [ -z "$d" ] && break
    t0=$(date +%s); s0=$(date '+%F %T')
    OLA_API_BASE=http://127.0.0.1:$1/v1 OLA_REVIEW_API_BASE=http://127.0.0.1:$1/v1 $OLA_PY run.py $d >> logs/eval_sets_${TAG}_$1.log 2>&1
    t1=$(date +%s)
    rd=$(grep -h "\[$d\] run dir" logs/eval_sets_${TAG}_$1.log | tail -1 | awk '{print $NF}')
    flock $TSV.lock bash -c "printf '%s\t%s\t%s\t%s\t%s\n' '$d' '$rd' '$s0' '$(date '+%F %T')' '$((t1 - t0))' >> $TSV"
    say "$d finished on port $1 after $((t1 - t0)) s: $(grep -h "\[$d\] done:" logs/eval_sets_${TAG}_$1.log | tail -1 | cut -c1-160)"
  done
}
WP=()
for port in "${UP[@]}"; do for w in $(seq 1 $WPS); do worker $port & WP+=($!); sleep 1; done; done
wait "${WP[@]}"
say "ALL DONE: $(grep -h 'done:' logs/eval_sets_${TAG}_*.log | wc -l) runs reached sign-off"
