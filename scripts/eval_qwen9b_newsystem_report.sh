#!/usr/bin/env bash
# The report of the runs of 2026-12-01 on Qwen3.5-9B (thinking off) with compaction, wire pull-in, the optimisation round and
# the block reshape: scripts/eval_qwen9b_newsystem_job.sh (cells opamp_miller, ldo_leung2004; pll_shi2007, whose first run
# stopped with two blocks unfinished and was resumed with --model-free --block-attempts 1, tag qwen9b_newsystem_pll).
# References: opamp_miller = the Qwen3.5-9B run of 11-30 19:43 (flow without the steps) and the deepseek-flash run of 23:06;
# ldo_leung2004 = the deepseek-flash run of 23:06 (no earlier Qwen run); pll_shi2007 = the deepseek-flash block-reshape run.
# Writes eval_qwen9b_cells.*, eval_qwen9b_pll.*, steps_qwen9b_*.html and section 5 of index.html in results/debug/Area_routing_opti/.
cd /home/USER/Analog_layout/OpenLayout-A
OUT=$PWD/results/debug/Area_routing_opti; mkdir -p $OUT
rd() { grep -h -o "run dir .*" $1 | head -1 | awk '{print $3}'; }
head -3 logs/qwen9b_newsystem/runs.tsv > logs/qwen9b_newsystem/cells.tsv
python3 scripts/eval_compare_pdf.py --tsv logs/qwen9b_newsystem/cells.tsv --out $OUT/eval_qwen9b_cells \
 --prev opamp_miller=runs/opamp_miller/20261130_194317 --prev ldo_leung2004=runs/ldo_leung2004/20261130_230650 \
 --base opamp_miller=runs/opamp_miller/20261130_230650 \
 --labels "Qwen3.5-9B, new steps (12-01 01:45)|reference run: opamp_miller = Qwen3.5-9B without the steps (11-30 19:43), ldo_leung2004 = deepseek-flash with the steps (11-30 23:06)|deepseek-flash with the steps (11-30 23:06)" \
 --title "Qwen3.5-9B, thinking off: the flow with compaction, wire pull-in and the optimisation round (2026-12-01)" \
 --what "Local model on one GPU per design. New runs: compaction after the placement, the engine pulls outside wires in after routing, one optimisation round with moves. opamp_miller is compared with the Qwen3.5-9B run of the evening before (flow without these steps) and with the deepseek-flash run of the same flow; ldo_leung2004 has no earlier Qwen3.5-9B run, so its reference is the deepseek-flash run of the same flow. The Qwen runs also had one target round and one area round after sign-off (the deepseek-flash runs had these switched off), which is most of the run time of ldo_leung2004."
PLL=$(rd logs/qwen9b_newsystem_pll/pll_shi2007.log)
if [ -f "$PLL/run_record.json" ] && grep -q "done:" logs/qwen9b_newsystem_pll/pll_shi2007.log; then
  python3 scripts/eval_compare_pdf.py --tsv logs/qwen9b_newsystem_pll/runs.tsv --out $OUT/eval_qwen9b_pll \
   --prev pll_shi2007=runs/pll_shi2007/20261201_005035 \
   --labels "Qwen3.5-9B with block reshape (12-01 05:49, resumed from its run of 01:45)|deepseek-flash with block reshape (12-01 00:50)" \
   --title "pll_shi2007 on Qwen3.5-9B, thinking off: top level with the block reshape (2026-12-01)" \
   --what "The Qwen3.5-9B run of 01:45 finished 8 of 10 block layouts in two 90-minute attempts each and stopped. The resumed run reuses those eight; the two others were finished by the engine without a model (CP on the placement of Qwen's own attempt, F1_VCO_VI on the placement of the deepseek-flash run of 11-30 14:09). The top level is Qwen's: floorplan with block_shapes / reshape_block, routing, sign-off, post-route simulation, one area round."
  python3 scripts/trace_html.py $PLL --out $OUT/steps_qwen9b_pll_shi2007.html > /dev/null 2>&1 && echo "record $OUT/steps_qwen9b_pll_shi2007.html"
fi
for d in opamp_miller ldo_leung2004; do
  r=$(rd logs/qwen9b_newsystem/$d.log)
  [ -f $OUT/steps_qwen9b_$d.html ] || { python3 scripts/trace_html.py $r --out $OUT/steps_qwen9b_$d.html > /dev/null 2>&1 && echo "record $OUT/steps_qwen9b_$d.html"; }
done
python3 scripts/area_routing_summary.py
