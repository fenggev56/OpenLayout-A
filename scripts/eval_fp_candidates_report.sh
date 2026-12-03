#!/usr/bin/env bash
# The comparison report of the evaluation started by scripts/eval_fp_candidates_job.sh (2026-11-30): PDFs, table, HTML in results/debug/.
cd /home/USER/Analog_layout/OpenLayout-A
python3 scripts/eval_compare_pdf.py --tsv logs/fpcand/runs.tsv --out $PWD/results/debug/eval_fp_candidates \
 --new pll_williams2004=runs/pll_williams2004/20261130_000405 --new pll_shi2007=runs/pll_shi2007/20261130_012152 \
 --prev comp_strongarm=runs/comp_strongarm/20261129_175135 --prev ldo_yan2008=runs/ldo_yan2008/20261129_175135 --prev ldo_leung2004=runs/ldo_leung2004/20261129_175135 \
 --prev ldo_rinconmora1998=runs/ldo_rinconmora1998/20261129_175135 --prev pll_shi2007=runs/pll_shi2007/20261128_133718 --prev pll_schober2016=runs/pll_schober2016/20261128_144415 \
 --prev pll_williams2004=runs/pll_williams2004/20261127_124918 \
 --title "deepseek-flash, thinking off: 3 floorplan workers at once + structure pictures, vs the earlier runs" \
 --what "New runs: the floorplan stage of every cell and block makes 3 floorplans at once (each worker a process of its own), reviews the best one and improves it in up to 3 further rounds; blocks of a hierarchical design also get the picture of the whole design's structure. Same switches as the earlier runs otherwise (balance on, no debugger rounds). Earlier runs: comparator and LDOs 2026-11-29 17:51 (one floorplan worker per round); PLLs 2026-11-28 (pll_williams2004: 2026-11-27 with thinking ON, the only finished DeepSeek run of that design). Run time and tokens of a resumed run are summed over its parts. pll_shi2007: the run from scratch with a 300 M token cap (a first run hit its 150 M cap, and its resumed continuation took 4 of 12 blocks from the 2026-11-28 run, so it is not shown)."
