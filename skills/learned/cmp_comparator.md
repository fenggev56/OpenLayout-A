<!-- applies to: comparator, comp, cmp, strongarm, latch -->
# Learned from finished designs and debugger rounds (cmp: comparator)

Written by `scripts/distill_lessons.py` on 2026-11-27 22:05 from lessons.jsonl, runs/_triage/*/comp_debug.json. Do not edit: run the script again. Each line is one measurement on one layout (one run), not a general law: it says what was found to matter on a circuit of this kind.

## placement

- `comp_strongarm` laid out by qwen3.5-9b (`runs/comp_strongarm/20261126_221719`): offset 19.15 mV as extracted, 0.35 mV with dummies and pair capacitors made equal, 0.75 mV for the devices alone; unequal dummies and diffusion on matched nets made +5.5 mV of it.
- `comp_strongarm` laid out by deepseek-flash (`runs/comp_strongarm/20261127_075632`): offset 25.55 mV as extracted, 0.45 mV with dummies and pair capacitors made equal, 0.75 mV for the devices alone; unequal dummies and diffusion on matched nets made +17.4 mV of it.
- `comp_strongarm` laid out by deepseek-flash (`runs/comp_strongarm/20261127_141439_from_20261127_132642`): offset -3.15 mV as extracted, -0.05 mV with dummies and pair capacitors made equal, 0.05 mV for the devices alone; unequal dummies and diffusion on matched nets made +0.0 mV of it.

## routing

- Debugger round on `comp_strongarm` (deepseek-flash, 2026-11-27 16:58): causes named unequal_capacitors. Before: {"targets_lost": ["correct_of_6", "delay_10mV_ps", "delay_1mV_ps", "e_fJ"], "miss": 10.869}; after the stage was done again: {"targets_lost": [], "miss": 0.0}. Not adopted (not better, or not clean).
- `comp_strongarm` laid out by qwen3.5-9b (`runs/comp_strongarm/20261126_221719`): offset 19.15 mV as extracted, 0.35 mV with dummies and pair capacitors made equal, 0.75 mV for the devices alone; in the wires: unequal capacitors on the latch nodes +10.7 mV; of which unequal clock coupling +7.7 mV; unequal capacitors on the input-pair drains +2.6 mV.
- `comp_strongarm` laid out by deepseek-flash (`runs/comp_strongarm/20261127_075632`): offset 25.55 mV as extracted, 0.45 mV with dummies and pair capacitors made equal, 0.75 mV for the devices alone; in the wires: unequal capacitors on the latch nodes +2.1 mV; of which unequal clock coupling +1.9 mV; unequal capacitors on the input-pair drains +5.7 mV.
- `comp_strongarm` laid out by deepseek-flash (`runs/comp_strongarm/20261127_141439_from_20261127_132642`): offset -3.15 mV as extracted, -0.05 mV with dummies and pair capacitors made equal, 0.05 mV for the devices alone; in the wires: unequal capacitors on the latch nodes +0.7 mV; of which unequal clock coupling +0.0 mV; unequal capacitors on the input-pair drains +2.4 mV.
