# Skill pack data converters (capacitor and resistor DACs, SAR, sampling circuits, comparators)

Linearity is the ratio accuracy of the unit elements; the error budget is a fraction of one unit. Speed is the settling of the
array through its switches and wires. The top plate (the common, sampled node) is the sensitive node of a capacitor DAC.

## floorplan

- The array is one component, common-centroid about its centre, every bit built from identical units, a ring of dummy units
  around it (dummies are shorted capacitors: they add no load).
- Switches and drivers stand along one edge of the array, in bit order, so that every bottom-plate wire leaves the array straight.
- The comparator sits at the top-plate side, close: the top-plate wire is the shortest wire of the design.
- Clocks and digital control come from the side opposite the top plate and the reference.

## routing

- Top plate: as little capacitance to ground as possible (it attenuates the signal) and no coupling to the bottom-plate wires of
  single bits (that changes their weight). `get_parasitics` on the top-plate net lists the partners: a bit line among the largest
  partners is an error source.
- Bottom-plate wires: the stray capacitance of a bit must scale with its weight, so route each unit the same way (same length to
  its strap) rather than each bit as short as possible.
- Reference wires are wide and enter at the centre of the driver row: their resistance times the switched charge is a settling
  error that depends on the code.

## debug

- A converter is checked from the inside out: each block alone inside the schematic of the whole converter (RT-19), then the
  wires between blocks. The bench gives one index (100 = schematic, 90 = a metric at its limit) and, behind it, the metrics
  that moved with their values. Read the metrics, not the index: each kind of metric points at a kind of net.
- Output codes or the number of compare pulses differ (PS-11): a decision was taken too late or on a wrong value. First look
  at the timing rows of the same result; only when timing is intact look for asymmetry at the comparator input.
- Timing rows (slowest decision, compare slack, end of conversion, timing margin, a loop delay): wire capacitance on nets
  that switch every cycle. In a SAR: the comparator outputs and their buffers, the comparator clock, the taps of the
  asynchronous delay line, the bit lines to the capacitor array. Each is driven by a small gate, so 10 fF of wire is as much
  as the gates it drives. Owner: routing when the blocks that share the net are neighbours; the top-level floorplan when
  they are not (`most_wire_capacitance_fF` lists the blocks each net touches).
- Residue, offset, gain or attenuation rows: something differs between the two halves of a differential path, or a sensitive
  node has more capacitance to ground. Top plates: capacitance to ground attenuates, coupling to a single bit line changes
  that bit's weight. Compare the P and N net of each pair in `get_parasitics` (wire capacitance, largest partners, resistance).
- Energy or power rows alone, timing intact: the sum of the wire capacitance on the switching nets (C V^2 per cycle). It is
  spread over many nets; shorten the longest ones and do not expect one net to explain it.
- Op-amp rows (unity-gain frequency, phase margin): capacitance on the output and on the internal high-impedance node lowers
  the unity-gain frequency; capacitance on the mirror node and resistance in the compensation branch cost phase margin.
- Comparator alone (decision time, offset): see the comparator pack. A block whose own bench is intact but that costs the
  converter timing is loaded by its own pin wires: look at the nets that leave the block.
- With capacitors only already bad: capacitance. A further loss with R+C: resistance, almost always a supply or reference
  path (RT-20, RT-24) or a long thin clock wire.
