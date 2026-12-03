# Learned from finished designs: what a large parasitic is (pll)

Written by `scripts/distill_parasitics.py` on 2026-11-26 16:53 from 7 layouts taken apart netlist by netlist, 6 sign-off layouts, 10 block measurements and 3 debugger lessons. Do not edit: run the script again. Numbers: `knowledge/parasitics.json`.

- A feedback loop (ring oscillator, the first divider) loses  k r / (1 + k r)  of its speed, r = wire capacitance / device capacitance on a stage output. Measured k = 1.35 (median of 7 layouts; above 1 because coupling between nets of the loop counts more than once).
- So on a stage output: r = 0.039 costs 5 %, r = 0.082 costs 10 % (the limit of RT-19 for one block), r = 0.185 costs 20 % (the limit of PS-01 for the whole design). A wire capacitance is LARGE when it is more than about a tenth of the capacitance of the devices on the net; on a quiet net (bias, loop filter) capacitance to ground is not large at any value, only coupling is.
- Routed wire in these layouts carries 0.197 fF/um (median over nets; one net in ten is above 0.292 fF/um), 47 % of it coupling to other signals.
- In wire length: a stage output with 20 fF of devices may carry 1.6 fF = 8 um of wire for RT-19; with 100 fF of devices 8.2 fF = 42 um.

| Layout | wire / device on the stage outputs | lost to wire capacitance | k | coupling share |
|---|---|---|---|---|
| `runs/pll_schober2016/20261126_014940` | 0.83 | 56.5 % | 1.57 | 0.58 |
| `runs/pll_schober2016/20261126_064208` | 0.553 | 45.8 % | 1.53 | 0.56 |
| `runs/pll_schober2016/20261126_065851` | 0.73 | 51.2 % | 1.44 | 0.59 |
| `runs/pll_shi2007/20261125_230829` | 0.3 | 28.9 % | 1.35 | 0.36 |
| `runs/pll_shi2007/20261125_231318` | 0.164 | 16.5 % | 1.2 | 0.27 |
| `runs/pll_williams2004/20261125_230829` | 0.105 | 10.3 % | 1.1 | 0.1 |
| `runs/pll_williams2004/20261125_231318` | 0.21 | 20.3 % | 1.21 | 0.26 |

Wire resistance: what the R+C netlist lost beyond the C netlist, and the supply path that explains it (a supply path may drop about 2 % of the supply: R <= 0.02 x V / I).

| Layout | extra loss with R (points) | supply | current | pin to devices | drop | resistance for a 2 % drop |
|---|---|---|---|---|---|---|
| `runs/_resignoff/pll_schober2016/20261126_014940` | -3.5 | VDD 1.8 V | 0.335 mA | 239.3 Ohm | 4.5 % | 107.4 Ohm |
| `runs/_resignoff/pll_schober2016/20261126_065851` | -3.7 | VDD 1.8 V | 0.335 mA | 239.0 Ohm | 4.5 % | 107.4 Ohm |
| `runs/_resignoff/pll_shi2007/20261125_230829` | -3.6 | VDD 1.8 V | 0.61 mA | 163.9 Ohm | 5.6 % | 59.0 Ohm |
| `runs/_resignoff/pll_shi2007/20261125_231318` | -4.3 | VDD 1.8 V | 0.61 mA | 159.7 Ohm | 5.4 % | 59.0 Ohm |
| `runs/_resignoff/pll_williams2004/20261125_230829` | -13.7 | VDD 1.8 V | 0.382 mA | 193.0 Ohm | 4.1 % | 94.3 Ohm |
| `runs/_resignoff/pll_williams2004/20261125_230829` | -13.7 | VREG 1.6 V | 4.288 mA | 68.7 Ohm | 18.4 % | 7.5 Ohm |
| `runs/_resignoff/pll_williams2004/20261125_231318` | -24.9 | VDD 1.8 V | 0.382 mA | 239.0 Ohm | 5.1 % | 94.3 Ohm |
| `runs/_resignoff/pll_williams2004/20261125_231318` | -24.9 | VREG 1.6 V | 4.288 mA | 98.7 Ohm | 26.5 % | 7.5 Ohm |

What the debugger's tickets achieved so far: coupling: tried 3, kept 2, median gain 8.85 points; detour: tried 3, kept 2, median gain 8.85 points; placement: tried 3, kept 2, median gain 8.85 points; supply_resistance: tried 2, kept 2, median gain 8.85 points.

Fixes that were measured and kept (design, block, what was done, this block's cost before and after):
- pll_schober2016, `F1_VCO`: reopened by its team with the ticket (placement, detour, coupling, supply_resistance); -54.39 % -> -45.87 % (gpt-6.2-sol)
- pll_schober2016, `F1_VCO`: strategy stages_one_row_stacked (no model); -54.39 % -> -45.23 % (none (strategy))

## floorplan

- Budget before placing anything: for each net of a feedback loop, device capacitance x 0.082 / 0.197 fF/um is the wire length it may have. The box around the pins of that net must have a half perimeter below that length, or no routing can meet RT-19.

## routing

- `get_parasitics` gives wire_over_device per net. On a feedback-loop net: above 0.082 this net alone costs the block its RT-19 limit, above 0.185 it costs the whole design its PS-01 limit.
- A supply path: resistance from pin to devices x the block's current must stay under 2 % of the supply voltage (the table above shows what the finished layouts did).

## top_routing

- A net between two blocks that is part of a feedback loop has the same budget as inside a block: wire_over_device under 0.185.
