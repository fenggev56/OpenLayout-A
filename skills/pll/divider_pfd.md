<!-- applies to: div, pfd, dff, phase, prescaler, ls, shift, buf, tspc, dv, dbuf, count -->
# Skill pack PLL, dividers and phase detector

Fast logic. The first divider runs at the oscillator frequency: its internal nodes are a feedback loop that must settle within one
oscillator period, so they have the same wire budget as a ring node. Later dividers are slower by their ratio and tolerate more.

## floorplan

- One latch or gate is one compact group; the groups follow the signal from clock input to output. The clock enters at the stage
  that uses it first and does not run the length of the block.
- The two flip-flops of a phase detector are the same layout twice, mirror images, with the reset gate between them.

## routing

- The clock and the nodes inside the first divider first, at minimum width. A divider that divides wrongly after layout (PS-02)
  has a slow internal node: `get_parasitics` on the nets of that stage.
- Reference and feedback paths into the phase detector are a matched pair: same length and layers, otherwise the PLL locks with a
  phase offset.
