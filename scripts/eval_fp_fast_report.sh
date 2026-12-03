#!/usr/bin/env bash
# The report of the second floorplan-stage evaluation of 2026-11-30 (scripts/eval_fp_candidates_job.sh fpfast2, cells only): the
# floorplan stage with three workers that no longer waits for all of them, against the same stage waiting for all (2026-11-29
# 23:34) and the stage with one worker per round (2026-11-29 17:51). PDFs, table, HTML in results/debug/.
cd /home/USER/Analog_layout/OpenLayout-A
P= ; B=
for d in comp_strongarm ldo_yan2008 ldo_leung2004 ldo_rinconmora1998; do P="$P --prev $d=runs/$d/20261129_233427"; B="$B --base $d=runs/$d/20261129_175135"; done
python3 scripts/eval_compare_pdf.py --tsv logs/fpfast2/runs.tsv --out $PWD/results/debug/eval_fp_fast $P $B --new ldo_rinconmora1998=runs/ldo_rinconmora1998/20261130_084949 \
 --labels "3 workers + early stop|3 workers, all waited for|1 worker per round" \
 --title "deepseek-flash, thinking off: floorplan stage that does not wait for every worker, vs waiting for all three, vs one worker" \
 --what "New runs (2026-11-30 08:00): a floorplan round ends on the first floorplan that meets all hard rules; the last worker still running gets 1.3 times the time of the others; an improvement round that removes no hard-rule failure is the last one; the arrangement search answers from a memo and a store shared by the workers (0.3 to 3 s instead of 12 to 240 s); the reviewer is reminded to give its verdict before its calls run out. Second set: three workers per round, every round waits for all of them, up to three improvement rounds (2026-11-29 23:34). Third set: one worker per round (2026-11-29 17:51). Same switches otherwise: balance on, 5 review rounds, no debugger rounds."
