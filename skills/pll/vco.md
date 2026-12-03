<!-- applies to: vco, oscillator, ring, cco, stage, delay, cbinv -->
# Skill pack PLL, oscillator block

A ring oscillator runs at 1 / (2 N t_stage), and t_stage grows with everything on a stage output: the gates of the next stage, the
junctions, the wire, and capacitors the designer put there. Wire on a stage output slows the ring by wire / (wire + device).
`learned/pll.md` has the measured budget.

## floorplan

- Build the stages with `make_stages(stages=[{name, devices}, ...])`: each stage becomes one cell (N rows below P rows, an N and a P
  device with the same gate on one shared poly line, well and taps included), or two components to stack when no cell can be
  drawn. The cells stand side by side in ring order, 0.4 um apart. Gates then need no wire, and the nodes inside a stage about 10 um.
- What is left on a ring node after that is its way to the coupling or load capacitors: they stand directly beside the stage
  whose node they hang on, not in a column at the end of the row.
- One stage is one group standing in one column: its N devices directly below its P devices, the stage output leaving on the side
  where the next stage begins. Stages follow each other in ring order, and the last stage ends next to the first (two rows, the
  ring folded) so the closing wire is as short as the others.
- Do not collect "all N devices" and "all P devices" of the ring in two components at opposite edges: every stage output then
  crosses the block.
- Coupling or load capacitors of a stage output sit against that stage. No dummy units on them unless the designer asks.
- Two coupled rings are placed mirror-symmetric about one axis, so that paired nodes get equal wire.
- The output buffer stands at the tap it reads; its output, not a ring node, runs to the pin.

## placement

- Inside a stage the output drain is shared between its N and P devices by abutment or one short strap; the stage's inner nodes
  (between stacked devices) need no routing track at all when the devices abut.

## routing

- Call `route_stages()` first: it wires every stage made with make_stages (one minimum-width strap per net between two neighbouring
  stages, met4 links to the capacitors and buffers) and lists what it could not join. Then `auto_route()` for supplies, the control
  voltage and the pins. Do not route a ring node by hand before route_stages has run.
- Order: ring nodes first, on the tracks nearest to their pins, at minimum width; then the buffers; supplies and the control
  voltage last, around the ring.
- A ring node never runs beside another ring node for more than a few um (coupling counts double) and never under a supply strap
  for its whole length.
- Supply and control wires of the stages are wide (the supply carries current; the control line must not drop voltage between
  stages), with more than one via where layers change.
