#!/usr/bin/env bash
# Evaluate a hosted model with an OpenAI-compatible chat-completions API on the amplifier cells and the three PLLs (agents only).
#   scripts/eval_api_job.sh <model id> <api base> <key file> [million tokens per process=40]
# CELLS="comp_strongarm" / PLLS="pll_shi2007" choose other designs (default: the amplifiers and the three PLLs).
# OLA_NO_THINKING=1 runs with thinking off; give that mode its own name with OLA_MODEL_LABEL (e.g. deepseek-flash-nothink):
# the runs are recorded and the logs and result files are named under the label. CELL_ARGS are extra run.py options.
# The key is read from the key file by ola/config.api_key(); it is never passed on a command line or written to a run folder or log.
HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"; cd "$HERE/.."; source env.sh
M=$1; BASE=$2; export OLA_API_KEY_FILE=$3; CAP=${4:-40}; L=${OLA_MODEL_LABEL:-$M}
API="--provider openai-chat --model $M --api-base $BASE --token-budget $CAP"
say() { echo "== $(date '+%F %T') $*"; }
AMPS=${CELLS:-$(ls designs | grep -E "^(ota|opamp|comp_)" | sort | tr '\n' ' ')}
PLLS=${PLLS:-pll_schober2016 pll_shi2007 pll_williams2004}
say "amplifiers: $AMPS"
# CELLS=none: no cell run (the PLLs only, e.g. to resume them: PLL_ARGS="--resume", PLL_TAG=_rerun for the log names).
# WAIT_FOR=<pid> holds the evaluation back until that process (a cell run started earlier) has ended.
if [ "$AMPS" = none ]; then AMPS=""; PA=""; else
$OLA_PY -u run.py $AMPS $API --parallel 5 ${CELL_ARGS:-} > logs/eval_${L}_amps.log 2>&1 &
PA=$!
fi
export OLA_CONSTRAINTS=$PWD/constraints_pll
PP=()
for d in $PLLS; do
  $OLA_PY -u run_pll.py $d $API --block-minutes 90 --block-debug-rounds 0 --debug-rounds 0 --area-rounds 1 ${PLL_ARGS:-} > logs/eval_${L}_$d${PLL_TAG:-}.log 2>&1 &
  PP+=($!)
done
[ -n "$PA" ] && { wait $PA; say "amplifiers: $(grep -c 'done:' logs/eval_${L}_amps.log) of $(echo $AMPS | wc -w) reached sign-off"; }
wait "${PP[@]}"; unset OLA_CONSTRAINTS
[ -n "${WAIT_FOR:-}" ] && while kill -0 $WAIT_FOR 2>/dev/null; do sleep 20; done
say "PLLs: $(cat logs/eval_${L}_pll_*${PLL_TAG:-}.log | grep -c 'done:') of $(echo $PLLS | wc -w) reached sign-off"
grep -h "input tokens" logs/eval_${L}_amps.log logs/eval_${L}_pll_*.log 2>/dev/null
export OLA_EVAL_MODEL=$L
(flock 9; $OLA_PY evaluate.py > logs/eval_${L}_evaluate.log 2>&1; echo "== evaluate.py exit $?"; cp results/EVALUATION.md results/EVALUATION_$L.md
 $OLA_PY scripts/score_layout_eval.py > logs/eval_${L}_layout_eval.log 2>&1; echo "== score_layout_eval exit $?"; cp results/layout_eval/summary.md results/layout_eval_summary_$L.md) 9> logs/.evaluate.lock
$OLA_PY scripts/pll_summary.py --model "$L" > logs/eval_${L}_pll_summary.log 2>&1; say "pll_summary exit $?"
RUNS=$($OLA_PY - <<PY
import glob, json, os
out = []
for d in "$PLLS".split():
    for r in sorted(glob.glob(f"runs/{d}/*"), reverse=True):
        try:
            rec = json.load(open(r + "/run_record.json"))
        except Exception:
            continue
        if rec.get("model") == "$L" and os.path.exists(r + "/signoff/signoff.json"):
            out.append(r.replace("runs/", "", 1)); break
print(" ".join(out))
PY
)
[ -n "$RUNS" ] && { $OLA_PY scripts/eval_labels.py $RUNS > logs/eval_${L}_labels.log 2>&1; cp results/PLL_label_eval.md results/PLL_label_eval_$L.md; say "eval_labels exit $?"; }
say "ALL DONE"
