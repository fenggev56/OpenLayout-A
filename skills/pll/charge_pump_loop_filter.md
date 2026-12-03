<!-- applies to: cp, charge, pump, lf, filter -->
# Skill pack PLL, charge pump and loop filter

The charge pump turns a time difference into charge on the loop filter. Mismatch between its up and down currents becomes a
static phase error and reference spurs; anything that couples onto the filter node or the control voltage modulates the oscillator.

## floorplan

- The up and down current sources and their switches are matched groups: each pair in one component, common-centroid or
  interdigitated, dummies at the ends, same orientation.
- The switches sit between the current sources and the output node, so the output node is short and sees only the switch drains.
- A large filter capacitor is a block of its own; the small capacitor and the resistor of the filter stand next to the control
  node they belong to.

## routing

- The output node and the control voltage: short, shielded by distance from every clock and from the up / down signals, no
  parallel run beside them. Their capacitance to ground does no harm (it adds to the filter); coupling does.
- Up and down signals (and their complements) are a matched pair: equal length, equal layers, side by side.
