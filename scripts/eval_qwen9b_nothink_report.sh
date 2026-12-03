#!/usr/bin/env bash
# The report of the Qwen3.5-9B evaluation with thinking off of 2026-11-30 19:43 (scripts/eval_sets_job.sh qwen9b_nothink_cmp_amp
# "0 1 3 4 5" cmp amp): the comparator and the four amplifiers, against the runs of the same model and mode of 2026-11-28.
# Post-route simulation for runs without one, PDFs, table and HTML in results/debug/, one step-by-step record per run.
cd /home/USER/Analog_layout/OpenLayout-A; source env.sh
TAG=qwen9b_nothink_cmp_amp; OUT=$PWD/results/debug/eval_$TAG
$OLA_PY scripts/postsim_missing.py --tsv logs/eval_sets_${TAG}_runs.tsv > logs/eval_sets_${TAG}_postsim.log 2>&1
T=logs/eval_sets_${TAG}_compare.tsv; printf "design\tkind\tlog\tstarted\n" > $T
for f in logs/eval_sets_${TAG}_81*.log; do
  d=$(grep -m1 -o "^\[[a-z0-9_]*\] run dir" $f | sed 's/^\[\(.*\)\] run dir/\1/'); [ -n "$d" ] && printf "%s\tcell\t%s\t2026-11-30 19:43\n" $d $f >> $T
done
P=
for p in comp_strongarm=20261128_041743 opamp_miller=20261128_081209 ota_5t=20261128_081209 ota_folded=20261128_102920 ota_telescopic=20261128_102920; do
  P="$P --prev ${p%%=*}=runs/${p%%=*}/${p##*=}"; done
python3 scripts/eval_compare_pdf.py --tsv $T --out $OUT $P "$@" \
 --labels "Qwen3.5-9B, thinking off, 2026-11-30|same model and mode, 2026-11-28" \
 --title "Qwen3.5-9B, thinking off: the comparator and the four amplifiers (2026-11-30), against the runs of 2026-11-28" \
 --what "New runs (2026-11-30 19:43): one vLLM server per design, agents only, balance rounds on, 5 review rounds, one target round and one area round after sign-off. Since the earlier runs the flow got: three floorplan workers per round with an early end of the round, the stop when a round changes nothing, the generators of generation 3, structure pictures, the supply path of a pass device and the check of ring nets. Second set: the runs of the same model with thinking off of 2026-11-28."
mkdir -p $OUT
tail -n +2 logs/eval_sets_${TAG}_runs.tsv | while IFS=$'\t' read d rd rest; do
  [ -d "$rd" ] && python3 scripts/trace_html.py $rd --out $OUT/${d}_steps.html > /dev/null 2>&1 && echo "record $OUT/${d}_steps.html"
done
