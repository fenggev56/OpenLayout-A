#!/usr/bin/env bash
# The report of the third cell evaluation of 2026-11-30 (scripts/eval_fp_candidates_job.sh rtstop): a stage ends when a round
# changes nothing and a layout that was put back is not reviewed or simulated again, against the runs of the same morning without
# that rule and the runs of 2026-11-29 23:34 (three floorplan workers, every round waited for). PDFs, table, HTML in results/debug/.
cd /home/USER/Analog_layout/OpenLayout-A
P= ; B=
for d in comp_strongarm ldo_yan2008 ldo_leung2004; do P="$P --prev $d=runs/$d/20261130_080030"; done
P="$P --prev ldo_rinconmora1998=runs/ldo_rinconmora1998/20261130_084949"
for d in comp_strongarm ldo_yan2008 ldo_leung2004 ldo_rinconmora1998; do B="$B --base $d=runs/$d/20261129_233427"; done
python3 scripts/eval_compare_pdf.py --tsv logs/rtstop/runs.tsv --out $PWD/results/debug/eval_rt_stop $P $B "$@" \
 --labels "stop when unchanged|fast floorplan only|3 workers, all waited" \
 --title "deepseek-flash, thinking off: a stage ends when a round changes nothing, vs the two earlier sets" \
 --what "New runs (2026-11-30 10:00): in every stage loop a round that leaves the layout, or the failing hard rules and their measured values, as they were ends the stage; a layout that was put back is not measured, reviewed or simulated a second time. Second set (2026-11-30 08:00): the floorplan stage that does not wait for every worker, routing rounds as before. Third set (2026-11-29 23:34): three floorplan workers, every round waits for all. Same switches otherwise: balance on, at most 5 review rounds, no debugger rounds."
