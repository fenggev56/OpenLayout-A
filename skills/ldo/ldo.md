# Skill pack regulators and references (LDO, bandgap, bias generators)

A regulator is a power path (input, pass device, output) with a small control loop around it. The power path is judged by
resistance, the loop by what it senses and by its compensation node; a reference is judged by matching.

## floorplan

- The pass device is the largest component: many fingers, input and output on opposite sides, standing at the output pin. Input,
  output and ground are the widest wires of the design and decide where everything else goes.
- Shape the pass device FIRST, as rows near a square: 400 fingers in one to four rows are a strip of 90 to 250 um beside a
  control loop of 20 um, and the floorplan can then never be compact (measured: utilization 0.05 to 0.34, FP-04 and FP-05 fail
  in every round). `shape_options` lists the row counts that divide the finger count, e.g. 399 fingers as 7 rows of 57
  (38 x 58 um). The same holds for a mirror of long devices in a reference (160 fingers of L = 20 um: 10 rows, not 2).
  Among the row counts choose by `current_path_ohm` in `shape_options` (rule FP-18): the straps run along the height of the
  rows, the trunk along the width, so both a tall narrow and a wide flat pass device cost dropout (13 rows of 46 fingers of
  8 um: +10 mV per net at 100 mA against the 2-row shape). Never the grid build for the pass device.
- Variants of one topology keep the grouping and the arrangement, not the geometry: the same pass device is 8,010 fingers of
  0.53 um in one sizing and 577 fingers of 8 um in another. Decide the shape from the numbers of THIS sizing.
- The error amplifier and the reference stand away from the pass device (it heats and switches current), with the feedback divider
  between them and the output.
- A decoupling capacitor on the regulated output stands BETWEEN the pass device and the load it feeds, on the way of the
  current, not beside it.
- Bias generator: the reference device of a mirror bank stands in the middle of its row and the outputs around it in mirror order;
  branches of equal current are identical copies with identical wires.
- Bandgap: the bipolar array is one common-centroid component with dummies; the two resistors that set the ratio are one
  interdigitated chain of identical units.
- A tall array carries its own taps: every diffusion must be within 15 um of a tap of its body (latch-up, LU.2 / LU.3). The
  generator lays a tap bar between row groups of an array taller than 29 um, so seven or eleven rows of a pass device are
  clean; what you must not do is stack several components of the same well into one tall column without a ring between them.

## routing

- The load-current nets are the input and the output (measured on the schematic, listed in the task), not ground and not
  the pass gate. Power path FIRST: `strap_net(output net, pass device)`, then `strap_net(input net, pass device)` (or
  `auto_route`, which does both): stripes on met3 + met4 across the rows, via arrays to every track, a trunk and the pin on one side each. Rule
  RT-24 measures the drop from the pin to the fingers at the load current (limit 50 mV) and fails a pass device on thin
  columns (measured: 4 ohm, out of regulation at 2.6 mA of 200 mA).
- The feedback divider senses the output at the pin, with its own thin wire (Kelvin connection), not somewhere along the power
  strap: `sense_wire(output net, divider)`; the compensation capacitor on the output likewise. The quiet supply branch of the
  amplifier leaves the input trunk at the pin the same way (supply star). The ground of the reference and of the divider is
  its own wire to the ground pin.
- The gate of the pass device and the compensation node are high impedance: short, away from the output strap that swings with
  the load.

## debug

- An LDO bench gives: output at no load and full load, quiescent current, load and line regulation, dropout, PSRR at three
  frequencies, the load step, and `load_in_regulation_mA` (the largest load at which the output is within 5 %).
- `in_regulation_at_full_load` = 0 or full-load numbers missing with R+C only: the power path is too resistive (RT-24:
  `pin_to_all_devices_ohm` x load current against the headroom VIN - VOUT - dropout). Routing: straps on both nets.
- Dropout up by tens of mV with everything else fine: the sum of the two path drops (measured on five layouts of one topology
  at 100 mA: 0.26 to 0.33 ohm on the input, 0.19 to 0.32 ohm on the output, dropout +38 to +64 mV). Where it sits on a tall
  narrow array of 598 wide fingers: a third in the stripes (the shape: floorplan, FP-18), a quarter in the device's own
  diffusion contacts (nothing removes it), the rest in tracks and vias. Owner floorplan when `current_path_ohm` of another
  row count is clearly lower, else routing (more or wider stripes).
- A view with no numbers at all and an error "no physical operating point": the solver, not the layout (seen: -340 V at the
  output of an extracted netlist). The bench is run again with a 100 G ohm leak on every node, then with 10 G ohm, by itself;
  a view that was measured that way carries `solver_rerun_with_rshunt_1e11` (or `_1e10`).
- Load regulation or VOUT at full load worse, dropout as expected: the divider's tap (RT-24 sense error). Routing: `sense_wire`.
- Undershoot or settling of the load step worse with C already: wire capacitance on the pass gate or on the compensation node
  (`get_parasitics` on these nets; the gate net of the pass device is the slowest node of the loop). Floorplan when the
  drivers of the gate stand at the far side of the pass device, else routing.
- PSRR worse: a net referred to the supply (the pass gate, the mirror gates) shielded with ground or running over a ground
  plate, or the amplifier supply taken from the power trunk instead of from the pin.
