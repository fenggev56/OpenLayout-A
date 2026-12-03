#!/usr/bin/env bash
# The report of the evaluation of the compaction step and the routing optimisation round of 2026-11-30 (deepseek-flash, thinking
# off; scripts/eval_fp_candidates_job.sh areaopt3, cells ldo_leung2004 and opamp_miller, started 23:06), against runs without the
# two steps: ldo_leung2004 of 12:21 the same day, opamp_miller of 22:24 with the steps switched off
# (OLA_COMPACTION_ROUNDS=0 OLA_ROUTING_MOVE_ROUNDS=0). A second comparison: ldo_leung2004 laid out again from the loose
# floorplan of the 12:21 run (--resume-floorplan), so both runs start from the same floorplan.
# PDFs, tables, HTML and one step-by-step record per run in results/debug/Area_routing_opti/.
cd /home/USER/Analog_layout/OpenLayout-A
OUT=$PWD/results/debug/Area_routing_opti; mkdir -p $OUT
rd() { grep -h -o "run dir .*" $1 | head -1 | awk '{print $3}'; }
BASE_OPAMP=$(rd logs/areaopt_base/opamp_miller.log)
python3 scripts/eval_compare_pdf.py --tsv logs/areaopt3/runs.tsv --out $OUT/eval_area_routing \
 --prev ldo_leung2004=runs/ldo_leung2004/20261130_122118 --prev opamp_miller=$BASE_OPAMP \
 --base ldo_leung2004=runs/ldo_leung2004/20261130_224522 --base opamp_miller=runs/opamp_miller/20261130_224522 "$@" \
 --labels "final version of the two steps (23:06)|without the two steps|earlier version (22:45)" \
 --title "deepseek-flash, thinking off: compaction after placement and an optimisation round after routing (2026-11-30)" \
 --what "New runs (23:06): after the placement a compaction step moves single components into free room, reshapes resistor and capacitor components and changes slots in a row while a measured move makes the outline at least 2 % smaller or far-spanning nets 10 % shorter; after the routing loop the engine takes wires that lie outside the components back inside (each net only if it joins again), and one optimisation round lets the worker move the components of nets that are long because of the placement and route the remaining outside wires inside; the area round after sign-off uses the same moves. Every round is kept only if it measures better. Second set: the same flow without the two steps (ldo_leung2004: the run of 12:21, no area round; opamp_miller: a run of 22:24 with the steps switched off). Third set: the runs of 22:45 with an earlier version of the steps (without the engine's pull-in of outside wires and without the nearest-free-place answer of a refused move). Same switches otherwise: balance on, 5 review rounds, no target round, one area round."
python3 scripts/eval_compare_pdf.py --tsv logs/areaopt_resume/runs.tsv --out $OUT/eval_same_floorplan \
 --prev ldo_leung2004=runs/ldo_leung2004/20261130_122118 \
 --labels "from the 12:21 floorplan, with the two steps|the 12:21 run itself" \
 --title "ldo_leung2004 from the same loose floorplan: with and without compaction (deepseek-flash, thinking off, 2026-11-30)" \
 --what "The run of 12:21 ended with a floorplan that leaves a band below the pass device empty (61 % occupied). The new run (22:35) takes analysis and floorplan from it (--resume-floorplan), places the components again, then runs the compaction step and the routing with its optimisation round. Both layouts therefore start from the same floorplan."
for t in areaopt3 areaopt_resume areaopt_base; do
  for f in logs/$t/*.log; do
    d=$(basename $f .log); r=$(rd $f)
    [ -d "$r" ] && python3 scripts/trace_html.py $r --out $OUT/steps_${t}_${d}.html > /dev/null 2>&1 && echo "record $OUT/steps_${t}_${d}.html"
  done
done
