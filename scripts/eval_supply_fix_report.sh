#!/usr/bin/env bash
# The report of the fourth cell evaluation of 2026-11-30 (scripts/eval_fp_candidates_job.sh supplyfix): the supply path of a pass
# device (a track of the ring's net in every row, two tracks per current net, the pin at the middle of the trunk) against the
# runs of 10:05 (before it) and of 08:00. PDFs, table, HTML in results/debug/.
cd /home/USER/Analog_layout/OpenLayout-A
P= ; B=
P="--prev comp_strongarm=runs/comp_strongarm/20261130_100541"
for d in ldo_yan2008 ldo_leung2004 ldo_rinconmora1998; do P="$P --prev $d=runs/$d/20261130_100536"; done
for d in comp_strongarm ldo_yan2008 ldo_leung2004; do B="$B --base $d=runs/$d/20261130_080030"; done
B="$B --base ldo_rinconmora1998=runs/ldo_rinconmora1998/20261130_084949"
python3 scripts/eval_compare_pdf.py --tsv logs/supplyfix/runs.tsv --out $PWD/results/debug/eval_supply_fix $P $B "$@" \
 --labels "supply path fixed|before the fix (10:05)|earlier (08:00)" \
 --title "deepseek-flash, thinking off: the supply path of the pass device fixed, vs the two earlier sets of the day" \
 --what "New runs (2026-11-30 11:56): a transistor array that carries a load current keeps a track of the ring's net in EVERY row (the bottom row of the pass device of ldo_leung2004 was fed through its guard ring alone), two tracks per current net over the fingers, and the pin of a strapped net at the middle of its trunk. Second set (10:05): the same flow before that change. Third set (08:00): before the rule that ends a stage when a round changes nothing. Same switches: balance on, at most 5 review rounds, no debugger rounds."
