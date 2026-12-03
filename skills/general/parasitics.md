# Skill: wire capacitance is what the layout does to the circuit

A layout that passes DRC and LVS is the right circuit, but not yet the same circuit: every wire adds capacitance to its net.
On a net that switches (a clock, an oscillator stage, a divider node, a logic signal) the stage that drives it must charge that
capacitance every cycle, so it gets slower. The post-route simulation measures exactly this: the extracted layout against the
schematic under the same bench.

How much: a loop (ring oscillator, divider, latch) slows down by about wire / (wire + device) on its nodes. Measured on a 1.35 GHz
ring with about 23 fF of device load per stage output: 14 to 20 fF of wire on each stage output (70 to 110 um of wire) cost half
of the frequency. For a loss under 20 % the wire on a ring node must stay under a quarter of the device load, here about 5 fF,
which is 25 to 30 um of wire in dense routing (0.08 fF/um for a wire alone, about 0.18 fF/um between neighbours). Coupling to
another net of the ring counts about double.

What counts, in this order:
1. Which nets: the nets that switch at the highest frequency (oscillator nodes, their buffers, the first divider). Quiet nets
   (bias, a loop-filter control voltage) lose nothing from capacitance to ground; for them coupling to a clock is what matters.
2. Placement decides most of it: devices that share a switching net are neighbours, so its wire is a few um.
3. Then routing: the track nearest to the pins, one column rather than several, minimum width (a wide wire has more capacitance
   and these nets carry no DC current), no long parallel run next to another wire.

## floorplan

- One component far larger than the rest decides the outline. Give it its shape before arranging anything (`shape_options`,
  then `make_array(n_rows=...)`): rows near a square, or a strip as long as the rest of the layout is wide. Arranging small
  components around a 250 um strip only moves the empty area around.

- A ring oscillator, a divider or any chain of logic stages is laid out STAGE BY STAGE: the N and P devices of one stage are
  two small components directly above each other, and the stages follow each other in signal order. Do not collect all N
  devices of the ring in one component and all P devices in another: then every stage output has to run across the whole block
  (tens of um of wire on a node that has a few fF of device load). Only devices that must MATCH share a component.
- Components that share a switching net (clock or signal class) stand next to each other, also when another order would save a
  little area. `get_metrics('floorplan')` lists `longest_nets_um`: a clock or signal net in that list is the first thing to fix.
- Small coupling or load capacitors on a switching node sit right at that node, not in a capacitor corner of the block.
- Dummy capacitor units (`DUM` in a capacitor row) are shorted capacitors on the common (top-plate) net: each adds only its plate's
  stray capacitance (about 0.8 fF for a 1.4 um unit). That is nothing on a loop-filter node, and too much on a ring node with a
  few fF of device load: no dummies on capacitors that hang on an oscillator node unless the designer asks for them.
- The STYLE of a transistor component is part of its parasitics (`set_style`; sizes under "styles" in `shape_options`). The
  default (tracks='over', supply='ring') has no risers: each source / drain net is a metal-2 track over the diffusion, joined to
  its strips by a via, and the supply strips end in the tap ring beside them. Measured on this project's StrongARM comparator
  against one track row per net below the row: 21 % less capacitance on the signal nets, 33 % less area.
- `set_style(component, build='grid')` draws a transistor component another way: rows on a 0.46 um grid with shared diffusion and
  a tap strip between them, and every net of the component wired INSIDE it on metal 1 / metal 2, over the devices. Put the rows
  that belong together in ONE component (a pair above its tail and bias devices; a mirror with its cascodes), the row on the
  supply next to its rail, and use two-finger units with the sources outside (`A A B B B B A A`). Its tap ring is the outer
  tap strips closed at both sides. Measured on this project's cells against the default build, both with their rings, same
  checks and testbenches: an NMOS input pair with its tail has the same area and loses 7 % of its unity-gain frequency instead
  of 11 %; the PMOS pair is 14 % smaller, the telescopic OTA 19 %, the 5-transistor OTA 7 %. What it costs: the wires inside
  are 0.2 um wide and the source columns of a pair are shared unequally, so wire resistance alone gives 30 to 140 uV of
  systematic offset on a pair (default build: under 1 uV) and 0.2 to 0.3 % on a mirror ratio (default: 0.1 %). Current
  mirrors and cascode mirrors come out 9 to 32 % LARGER, and a StrongARM comparator built this way had 13 mV of input offset
  (default build: 2 mV). So:
  'grid' for input pairs and small amplifiers where node capacitance counts; the default for mirrors, cascode mirrors,
  latches, and wherever an offset in the microvolt range or a current ratio is the target. `shape_options` lists the real
  size of both.
- A component of two rows is drawn as the classic mirrored pair (rows='mirrored', the default): the upper row upside down, the
  gates of both rows in ONE channel between them, both source / drain sides at the tap ring. A gate net that the fingers above
  each other share (a mirror, a load, a cascode row) is then one track for both rows, already joined; both rows send the ring's
  net straight into the ring; both rows stand at the same distance from the ring and the well edge. Measured on this project's
  36 two-row components: 7 % less area and a sixth fewer tracks to route. rows='stacked' (every row upright with its own gate
  tracks) only when a row must be reached from above and below separately.
- No single via in a current path. vias='double' (the default) makes a track over the diffusion 0.6 um wide with two cuts on
  every strip where the finger width holds it (0.64 um for one net, 1.44 um for two); the router fills the overlap of two wires
  with as many cuts as fit, two from 0.8 um of width. So a wire that carries current (supply, tail, mirror output, power path) is
  routed 0.8 um wide or more, never at the 0.3 um of a signal wire; a gate or a high-impedance node stays narrow.
- Every over-the-diffusion track runs the whole row, so all fingers of a matched group carry the same metal: matching is kept.
  Choose tracks='one_per_net' only for a component over whose devices no metal is wanted at all (it costs a track row and a
  riser per net). tracks='packed' is a 'one_per_net' with one row less where two nets stand apart; a packed row is reached from
  its own side only.

## placement

- Inside a component, the devices of one stage stay together: the output of a stage and the gates it drives are neighbours.

## routing

- A wire ends at its last connection. A column that runs on past its last via, pin or track connects nothing: every um of it is
  about 0.15 fF on the net for no purpose, it occupies a track that another net could use, and when it sticks out of the device
  area it makes the whole layout larger (measured on a comparator: 55 um of dead ends in 470 um of wire, and one of them alone
  made the layout 20 % taller). `trim_wires()` removes them; rule RT-23 (hard) fails on any dead end longer than 0.5 um.

- `check_rules('routing')` measures RT-18 on the extracted layout: for every clock / signal net the wire capacitance against the
  capacitance of its own devices. A net with more wire than device capacitance is listed with both numbers; a net of a feedback
  loop (ring oscillator, divider, latch) is listed above a quarter, with `slower_by_about_pct`, and `feedback_loop_nets` gives the
  expected loss of the whole loop. Route those nets first (they get the nearest tracks) and again (`clear_routes(net)`, then
  `route`) when they are listed. A route more than about 1.5 times as long as the box around the net's pins is a detour: redo it.
- A block of a larger design is simulated when it is LVS-clean (RT-19): the bench of the whole design with this block extracted and
  the others as schematic. `simulate` gives that result on request; `get_parasitics` gives, per net, the capacitance to ground,
  the coupling with its partners, and the wire resistance; `read_file('extracted', grep='<net>')` shows the extracted netlist itself.
- Supply wires carry the block's current: RT-20 measures the resistance from the supply pin to the devices. Widen them
  (`route(..., width=1.0)`), keep the pin column near the devices that draw the current.
- The cost of a refinement round counts the total wire capacitance of the switching nets (`switching_wire_C_fF`) as much as the
  total wire length: shortening a clock net by 10 um is worth more than shortening a supply wire by 10 um.

## top_floorplan

- The oscillator, its buffers and the first divider are neighbours: the net between them is the fastest net between blocks.

## top_routing

- `simulate` runs the post-route simulation of the whole PLL (extraction + schematic and layout under the same bench) and lists
  the switching nets with the most wire capacitance, with the block each lies in. Rule PS-01 compares the output frequency at
  the same control voltage. The result also says where the change comes from: the extracted devices alone (no wire capacitance),
  and any dummy that is a real load on a net (PS-04). A net that touches two blocks is yours: route it early, over the blocks where the pins face each other.
  A net inside one block was wired by that block's team and cannot be changed here; say so in your summary instead of rerouting.
