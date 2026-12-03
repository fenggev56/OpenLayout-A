#!/usr/bin/env bash
# The report of the runs of 2026-12-01 06:52 on deepseek-flash with thinking ON (THINK=1 scripts/eval_fp_candidates_job.sh
# areaopt_think; cells ldo_leung2004 and opamp_miller; same switches as the thinking-off pair of 11-30 23:06, engine of 12-01
# with the side band in the wire pull-in). References: the thinking-off pair of 11-30 23:06, and the last earlier thinking-on
# run of each design (older flow: opamp_miller 11-27 20:48, ldo_leung2004 11-29 21:13).
# Writes eval_think.*, steps_think_<design>.html and section 6 of index.html in results/debug/Area_routing_opti/.
cd /home/USER/Analog_layout/OpenLayout-A
OUT=$PWD/results/debug/Area_routing_opti; mkdir -p $OUT
rd() { grep -h -o "run dir .*" $1 | head -1 | awk '{print $3}'; }
python3 scripts/eval_compare_pdf.py --tsv logs/areaopt_think/runs.tsv --out $OUT/eval_think \
 --prev ldo_leung2004=runs/ldo_leung2004/20261130_230650 --prev opamp_miller=runs/opamp_miller/20261130_230650 \
 --base ldo_leung2004=runs/ldo_leung2004/20261129_211308 --base opamp_miller=runs/opamp_miller/20261127_204844 \
 --labels "thinking on (12-01 06:52)|thinking off (11-30 23:06)|earlier thinking-on run, older flow (opamp_miller 11-27, ldo_leung2004 11-29)" \
 --title "deepseek-flash with thinking on: compaction, wire pull-in and the optimisation round (2026-12-01)" \
 --what "Same designs, same switches and the same flow as the thinking-off pair of 11-30 23:06 (compaction after the placement, wires pulled in by the engine, one optimisation round, one area round, no target round); the agents now think before they answer. The engine of 12-01 also takes a costly band of wires beside the components inside, which the thinking-off runs did not have. The third set is the last earlier thinking-on run of each design, made with an older flow." "$@"
for d in ldo_leung2004 opamp_miller; do
  r=$(rd logs/areaopt_think/$d.log)
  [ -d "$r" ] && python3 scripts/trace_html.py $r --out $OUT/steps_think_$d.html > /dev/null 2>&1 && echo "record $OUT/steps_think_$d.html"
done
python3 scripts/area_routing_summary.py
