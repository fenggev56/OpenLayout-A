# Skill pack amplifiers (OTA, op-amp, comparator, differential pair)

Offset comes from mismatch of the input pair and of the mirror that loads it; speed and stability come from the capacitance on the
high-impedance nodes (first-stage output, cascode nodes); noise and supply rejection come from what couples onto the inputs.

## floorplan

- Input pair: one component, common-centroid (ABBA / BAAB rows) or interdigitated, dummies at both ends, its own ring. The load
  mirror and the tail mirror likewise, each in one component.
- Signal flows in one direction (inputs on one side, output on the other); the two half-circuits are mirror images about the
  centre line, so every differential net has an equal partner.
- The classic order of a differential stage, in one stack: supply rail, loads, the input pair, tail source, ground rail (upside
  down for a PMOS input pair). Every component is centred on the same vertical axis, so the left and right half are mirror
  images and each supply meets both halves alike.
- A compensation capacitor stands next to the node it compensates, with its bottom plate (the plate with the larger stray
  capacitance) on the low-impedance side, normally the output.

- A component that carries a large supply current (the output stage, a wide tail source with many fingers) may keep its own
  supply track: `set_style(supply='track')` gives the supply a met2 track tied to the ring at both ends, instead of met1 risers
  into the ring only. Small bias devices and input pairs stay on the default (tracks='over', supply='ring'), the smallest.

## placement

- Devices that match have the same orientation and the same neighbours; current flows in the same direction in both.
- The two outputs of a differential pair must carry the same load from the row itself: in one row `A B B A` net A has two strips
  beside dummies and net B one shared strip (PL-11). Two rows `A B B A` / `B A A B`, or a dummy in the middle, load both alike.

## routing

- The two inputs, and the two first-stage outputs, are matched pairs: same layer, length and neighbours (`match_length`); nothing
  switching runs beside or over them.
- High-impedance nodes are short and narrow: their capacitance to ground moves the second pole, their coupling to the output
  makes feedback that was not designed. `get_parasitics` shows both.
- Tail and mirror sources carry current: wide wires and more than one via; the same wire resistance in both halves.
- A pair in an amplifier is disturbed by what swings beside one of its nets: the output beside one input is feedback that the
  other input does not get. `check_rules('routing')` lists the couplings of the two nets of each pair side by side (RT-21, a warning
  when the design has no clocked net); bring the largest difference down by routing the pair as mirror images.

## debug

- An amplifier bench gives gain, unity-gain frequency, phase margin, slew rate, offset and power. Gain and power hardly move
  with layout; UGF and phase margin move with the wire capacitance on the output and on the mirror node, offset with what
  differs between the two halves.
- UGF or phase margin lost with C: `get_parasitics` on the output, the mirror gate and the cascode nodes; a net that drives
  a gate slows down by wire / (wire + device). Routing (shorter column, no long parallel run) unless the load capacitor or
  the second stage stands far from the first (floorplan).
- Offset: RT-05 / RT-07 on the pair's drains, RT-21 against the output, PL-11 in the pair and the mirror.
