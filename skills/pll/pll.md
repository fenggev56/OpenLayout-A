# Skill pack PLL: what each part of a PLL needs from its layout

A PLL has one fast analog loop (oscillator), fast logic (dividers, phase detector), and slow sensitive nodes (charge-pump output,
loop filter, control voltage). The fast parts lose speed to every fF of wire; the slow nodes lose accuracy to every edge that
couples onto them. The layout is judged twice: each block alone inside the schematic of the whole PLL (RT-19), then the whole
PLL (PS-01).

## floorplan

- Find out which kind of block this is before grouping devices: an oscillator and a divider are laid out stage by stage in signal
  order; a charge pump and a loop filter are laid out for matching and quiet nodes.
- The supply of an oscillator carries its whole current: plan a wide, short path from the supply pin to every stage (RT-20).

## routing

- After the block is LVS-clean, `check_rules('routing')` simulates it inside the PLL (RT-19). When RT-19 warns, `get_parasitics`
  names the nets; fix the nets of the feedback loop first, capacitance before resistance.

## top_floorplan

- Oscillator, its output buffer and the first divider stand together: the net between them is the fastest between blocks.
- The loop filter and the control voltage are quiet: no divider or buffer between them and the oscillator's control input, and
  the reference and feedback inputs of the phase detector enter from the side away from the oscillator output.

## top_routing

- The control voltage and the charge-pump output cross no clock; when a crossing cannot be avoided it is at a right angle on a
  layer two levels away.
- `simulate` gives the gap of the whole PLL; a net inside one block is that block's wiring and is reported to the debugger, not
  rerouted here.
