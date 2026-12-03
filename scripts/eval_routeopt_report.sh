#!/usr/bin/env bash
# The report of the routing change of 2026-12-01 (a net may run over its own matched component with equal cover, clocked
# against sensitive nets, long nets routed again): the runs of scripts/eval_fp_candidates_job.sh routeopt (deepseek-flash,
# thinking off) and scripts/eval_qwen9b_newsystem_job.sh with TAG=qwen9b_routeopt (Qwen3.5-9B, thinking off) on
# comp_strongarm, ldo_leung2004 and pll_shi2007, each against the last run of the same model before the change.
# Writes eval_routeopt_deepseek.*, eval_routeopt_qwen9b.*, steps_routeopt_<model>_<design>.html, layout_*_routeopt.png and
# section 7 of index.html in results/debug/Area_routing_opti/.   Arguments: which parts are finished: deepseek and / or qwen
cd /home/USER/Analog_layout/OpenLayout-A
OUT=$PWD/results/debug/Area_routing_opti; mkdir -p $OUT
rd() { grep -h -o "run dir .*" $1 | head -1 | awk '{print $3}'; }
WHAT="Runs after the routing change of 2026-12-01: a matched component's own nets may run over it when they cover the matched devices equally (the two nets of a matched pair as a pair of columns), a net of another component never does (RT-06 in its new form), clocked / noisy columns keep away from sensitive ones, and after the routing loop the engine routes long nets again by the shortest path. The reference is the last run of the same model on the same design before the change; floorplans differ from run to run, so areas are comparable only roughly."
for part in "$@"; do
  if [ "$part" = deepseek ]; then
    python3 scripts/eval_compare_pdf.py --tsv logs/routeopt/runs.tsv --out $OUT/eval_routeopt_deepseek \
     --prev comp_strongarm=runs/comp_strongarm/20261130_115624 --prev ldo_leung2004=runs/ldo_leung2004/20261130_230650 --prev pll_shi2007=runs/pll_shi2007/20261201_005035 \
     --labels "new routing (12-01 10:50)|before the change (comp_strongarm 11-30 11:56, ldo_leung2004 11-30 23:06, pll_shi2007 12-01 00:50)" \
     --title "deepseek-flash, thinking off: routing over a component's own devices, long nets routed again (2026-12-01)" --what "$WHAT"
    T=routeopt; M=deepseek
  else
    python3 scripts/eval_compare_pdf.py --tsv logs/qwen9b_routeopt/runs.tsv --out $OUT/eval_routeopt_qwen9b \
     --prev comp_strongarm=runs/comp_strongarm/20261130_194316 --prev ldo_leung2004=runs/ldo_leung2004/20261201_014554 --prev pll_shi2007=runs/pll_shi2007/20261201_054937 \
     --labels "new routing (12-01 10:33)|before the change (comp_strongarm 11-30 19:43, ldo_leung2004 12-01 01:45, pll_shi2007 12-01 05:49)" \
     --title "Qwen3.5-9B, thinking off: routing over a component's own devices, long nets routed again (2026-12-01)" --what "$WHAT"
    T=qwen9b_routeopt; M=qwen9b
  fi
  for d in comp_strongarm ldo_leung2004 pll_shi2007; do
    r=$(rd logs/$T/$d.log)
    [ -f "$r/run_record.json" ] || continue
    python3 scripts/trace_html.py $r --out $OUT/steps_routeopt_${M}_$d.html > /dev/null 2>&1 && echo "record $OUT/steps_routeopt_${M}_$d.html"
    [ -f $r/signoff/$d.png ] && cp $r/signoff/$d.png $OUT/layout_${d}_${M}_routeopt.png
  done
done
python3 scripts/area_routing_summary.py
