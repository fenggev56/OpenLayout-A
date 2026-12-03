<!-- applies to: comparator, comp, cmp, strongarm, latch, quantiser, quantizer, slicer -->
# Skill pack comparators: clocked comparators (StrongARM, double tail and other regenerative latches) and continuous ones

A regenerative latch decides from the difference between its two halves at the moment the clock fires. Whatever the layout makes
unequal between the halves becomes input offset; whatever it adds to the internal nodes becomes delay and energy. Measured on
this project's layouts of a StrongARM latch (target 2 mV of offset): unequal dummies on the latch nodes 5 to 17 mV, 0.7 fF more
clock coupling on one latch node 8 mV, 0.4 to 0.7 fF more wire on one of the two input-pair drains 3 to 6 mV; with the halves
equal the devices alone gave under 1 mV.

## floorplan

- ONE vertical axis, exactly: every matched group (input pair, NMOS latch pair, PMOS latch pair, the reset switches of each node
  pair) and every device that joins the two halves (an equalising switch) is centred on it, one above the other. In a design
  with matched net pairs rule FP-08 asks for this to 0.02 um, because the router draws the two nets of every pair as mirror
  images about that axis: a component 0.3 um off it sees its two nets 0.6 um nearer to one column than to the other, and a
  matched component in a second column beside the stack cannot be mirrored at all (measured: such floorplans left more than
  20 mV of offset whatever the routing did). `arrange_options(apply=1)` builds the stack; `align(components, axis='x')` puts
  components on one axis. The stack is tall and narrow, and that is allowed here (FP-05 down to 0.15, FP-04 from 0.4).
- A component without matched devices (the tail, a bias generator) may stand on the axis too or beside the stack; two components
  of the same size may stand left and right of the axis as mirror partners (the two output inverters).
- The clocked tail device sits directly under the input pair, on the axis: its drain is the common source of the pair, and a
  tail net that runs across the block is a long clocked-current wire beside the sensitive nodes.
- The output inverters are loads on the latch nodes: one on each side, at the same distance from the axis.
- The regeneration nodes and the first-stage outputs carry only a few fF, so every um of riser and track on them costs delay
  and energy. Keep the default style (tracks='over', supply='ring') on the input pair, both latch pairs, the reset switches and
  the output inverters: their nodes then have no risers at all. Do not give a latch component supply='track' or ring_gap='wide'.
  The two via cuts of the default (vias='double') make the tracks over the diffusion twice as wide: measured here 0.5 % more
  delay and 0.6 % more energy. Where the delay target is missed by little, `set_style(vias='single')` on the latch pairs and the
  reset switches takes that back; the tail device and the inverters keep two cuts (they carry the current).

## placement

- Every matched pair is drawn as a MIRROR IMAGE: `make_array(component, pattern='mirror')` gives `A A B B` (one finger each:
  `A B`), and the engine then orients the fingers so that the strips left of the middle are the mirror of those right of it. Both
  nets of the pair get the same diffusion strips, the same end strips and the same dummy gates (PL-11) by construction. With
  two rows the upper one is reversed (`A A B B` over `B B A A`): one common centroid as well.
- `A B B A` in ONE row is not a mirror image: one net carries both dummies and the unshared diffusion, the other the shared strip.
  On a StrongARM whose devices have one to three fingers that alone gave 19.6 mV of offset with every wire capacitor left out;
  with mirror rows 0.001 mV. `make_array` therefore takes the mirror rows by itself when the pattern you ask for leaves a pair
  unequal (its answer says so under `rows_taken`). Explicit `rows=[...]` are taken as given: check PL-11 afterwards.
- A device that is its own mirror image (the clocked tail, an equalising switch between the two halves) stands on the axis.
- Rule PL-01 (common centroid) accepts a mirror row: up to 2 um between the two centroids, and for two devices with an odd
  finger count the distance of two neighbouring units (two one-finger devices that cannot share a diffusion stand 1 um apart,
  and that passes). Do not rewrite a mirror row as `A B B A` to bring `centroid_dx_um` to 0: the answer of `make_array` marks a
  mirror row with `mirror_row`, and rows written by hand that leave the two nets unequal come back with a warning that names
  the pattern to take. More fingers than fit in 2 um: `make_array(component, pattern='mirror', n_rows=2)`.
- Do not rotate one component of a stack (`place(component, orient='R180')` or `'MY'`) to "balance" it: each net of a pair
  should have its terminals on the SAME side of the axis in every component. A latch component turned against its neighbours
  makes the two nets cross between them, the two crossings need the same piece of metal 4, and the router leaves that pair
  unmirrored (seen: 0.25 fF of difference between an input and the tail-side nodes). The engine turns components back before
  routing where that removes a crossing (`keep_sides` in the run record); a cross-coupled circuit keeps the crossings it needs.
- A box that must grow in this stage (`resize_box` for an array with more dummies) stays centred on the axis; the engine also
  puts the stack back on its axis before routing (`keep_axis` in the run record). A component moved off the axis afterwards
  shows as `components_off_the_mirror_axis` in the answer of `auto_route`: repair that before any wire.

## routing

- Start with ONE `auto_route()` over all nets while the components stand on one axis (`align`, `arrange` with one component per
  row or mirrored neighbours). In a design with matched net pairs it draws the columns as mirror images about that axis: the two
  nets of a pair at the same distance left and right, a net that is its own mirror image (clock, tail, supply) as twin columns
  on both sides, the supply columns between the sensitive ones and the clock. Its answer lists `mirrored_pairs` and
  `not_mirrored`: a pair in `not_mirrored` is the first thing to repair (clear_routes of both nets, free the mirror place, route
  again). Columns added one net at a time on one side undo this.
- Every net that is NOT one of a pair is its own mirror image and is drawn that way: the clock, the tail nets, bias nets and
  the supplies stand on the axis or as a column with a twin at the mirror place. `auto_route` does it (first the axis, then a
  place whose mirror place is free). The three ways to undo it, all seen on a double-tail comparator that then decided 12 of
  17 right with every pair mirrored: (1) a single net drawn with `route` beside one half (the two tail nets: 0.7 fF more to one
  output); (2) `auto_route(..., side='right')` or `symmetric=false` for the clock (0.33 fF to one input, 0.02 fF to the other);
  (3) a wide supply wire on met4 over the column of ONE output (1.9 fF). A tail net is switched by the clock and swings from
  rail to rail: rule RT-21 counts it as an aggressor like the clock itself. With the same placement and the same pair columns,
  these nets drawn again by `auto_route(nets=[...])`: 1.2 mV of offset, and 0.001 mV after `null_offset`, every decision right
  at three corners. The engine repeats this by itself before sign-off (`mirror_routes` in the sign-off record) and keeps it
  only when the halves then differ less; do not rely on it: a net it cannot mirror stays as you drew it.
- `match_length` equalises wire LENGTH, which is not what a latch reads: on mirrored columns it adds a stub to one half and
  makes the capacitance unequal again. For pairs that are already mirror images use `null_offset` (against the bench) or
  `match_coupling` (against the extraction), not `match_length`.
- What decides a latch comparator is what the two REGENERATION nodes couple to, above all the clock. Measured on a StrongARM
  with 4 fF of device capacitance on each latch node: 0.1 fF more clock coupling on one node is 3.5 to 4 mV of offset; the same
  0.1 fF as a difference to ground is 0.06 mV; a difference on the input-pair drains 0.2 mV. So RT-21 on the latch nodes has
  to be met to hundredths of a fF, far below its general limit, and equal total capacitance (RT-07, `match_capacitance`) alone
  changes nothing.
- When the pairs are mirror images and a few mV of offset are left, `null_offset()` cancels them. It first measures, on copies
  of the extracted netlist, how much the offset moves per fF of extra coupling between each pair and each single net that has
  a column (clock, tail, bias, supplies), and its answer lists that under `offset_scan_per_fF`. Then both nets of the pair that
  answers most get the same finger to that net's column (under it on metal 2, or over it on metal 4 where metal 2 is full), and
  the leg of one finger is sized against the offset the bench measures. The engine does this by itself before sign-off; calling
  it during the routing stage shows the result earlier. It needs the offset to be measurable (inside the bench's search range,
  +-20 mV here): a layout with unequal rows or one-sided columns must be made alike first.
- The offset trim cancels one imbalance with another, and that only holds while both weigh the same. A node INSIDE a
  transistor stack (between an input device and its cascode: nothing ties it to a supply, no clock phase resets it) keeps what
  the last cycle left, so a pair that couples unequally to such a node has an error that depends on history. Seen on
  `comp_cascode_double_tail`: the first-stage outputs coupled 0.142 fF and 0.026 fF to the nodes under the cascode; the
  steady-state offset was trimmed to -0.004 mV, yet the FIRST decision after start-up turned over at -2.1 mV and the held-input
  check lost it (9 of 10, no corner passed). Make the pair equal THERE: `match_coupling(net_a, net_b, aggressor=<that node>)`
  compares net_a with the node and net_b with the node's partner and sizes two fingers. The engine does it before the trim
  (`auto_equalise`, rule RT-21 `equalise_unreset_above_fF` 0.03 fF); with it the same layout decides the first period at
  +0.06 mV and passes every corner. A cross-coupled stage always crosses its gate wires over the other half: keep the two
  crossings the same length and at the same distance from the other half's columns.
- `scripts/cmp_first_cycle.py <design> <netlist> [--pairs]` shows, per clock period, the input at which the decision turns
  over, and with `--pairs` which pair's wire capacitance causes a first-period shift. Use it when the held-input check loses
  one decision while the offset is near zero.
- How strongly a comparator answers differs by topology, so read the scan instead of assuming. Measured here: a StrongARM,
  latch nodes to the clock 35 to 40 mV per fF and to ground 0.6 mV per fF; a Lewis-Gray latch (inputs working as resistors),
  OUTPUT pair to the clock 220 mV per fF and to a supply 66 mV per fF, the internal pairs 26 to 34 mV per fF. On the second
  one 0.06 fF of difference in clock coupling plus 0.2 fF to a supply, with every pair a mirror image, was 17.8 mV; the trim
  (1.3 um of leg on one output towards the supply column) took it to 0.08 mV and all 17 decisions were right at three corners
  on both extracted netlists. No construction reaches a hundredth of a fF; the mirror image brings the offset into the range
  the trim can measure, and the trim does the rest. `match_coupling(net_a, net_b)` equalises one
  coupling by extraction alone (no simulation); use it for a pair that is not on the regeneration loop.
- The latch nodes and the input-pair drains set delay and energy: keep them short (the inverters and the reset switches next to
  the latch), on one layer, with no wire of theirs running the height of the block.
- Place the seven pins before refining anything: a layout without its pins fails LVS however good the wires are.

## debug

- A comparator bench gives the delay at 1, 10 and 100 mV of input, the energy per decision, the offset and how many of six
  decisions at small input are right. All of them move with extracted C already; wire resistance adds little.
- The ticket's "measured cause" comes from the bench run again on the extracted netlist with parts of the wire capacitance changed:
  ALL of it left out and still wrong -> the devices as drawn differ (rows, dummies: placement, pattern 'mirror', PL-11);
  the same amount made EQUAL on the two halves and every decision is right again -> the wires of a pair differ (routing: mirror
  columns, then `null_offset`); a group of nets left out gives it back -> those nets carry too much wire (floorplan). On the
  comparators of this set the first two were the whole story for wrong decisions; the amount of wire only costs delay.
- `get_parasitics` and RT-21 show the coupling of each pair to the clocked nets and the nets they switch. When all of those are
  equal and decisions are still wrong, compare what each net of the pair couples to among ALL nets, the supplies included: a
  difference of 1 fF or more to VDD or VSS on the output pair was part of a 17 mV offset here. The sign-off record lists the
  largest differences under `mirror_routes.largest_before` / `largest_after`.
- Decisions wrong at +-1 mV and right at +-10 mV, the held-input check 5 of 10: an offset between 1 and 10 mV. Decisions wrong
  at +-10 mV too, the offset "not measurable": more than the bench's search range, the halves differ grossly.
- Delay at 1 mV huge (tens of ns instead of hundreds of ps) and wrong decisions: an OFFSET larger than the input, not a slow
  latch. Look for what differs between the two halves: RT-21 (the clock couples more into one latch or input-pair net; 0.7 fF
  of difference measured 8 mV), RT-07 (unequal wire capacitance on the latch nodes: 10 mV measured), PL-11 (unequal dummies
  or diffusion: 5 to 17 mV measured). Owner: placement for PL-11, else routing, the pair as mirror images about the clock.
- Delay at 100 mV and energy up by a factor of two with the offset small: wire capacitance on the latch and tail nodes
  (RT-18, `wire_over_device`). Owner: routing when the latch devices are neighbours, floorplan when they are not.
- EVERY decision the same whatever the input (the output never changes, a converter around it stops): the latch does not finish
  its RESET before the next clock edge, so it starts each decision already tilted towards its last one. Measured on a latch for an
  816 MHz clock with 1 um reset switches: its devices stood in five components in two columns, the two latch nodes carried 90 um
  and 18 fF of wire each (their devices 25 fF), the nodes below them 50 to 110 um; after half a period the reset node was at 1.5 V
  instead of 1.8 V. With the wire capacitance of those seven nets left out the same netlist decided 8 of 8 right; with a quarter
  of it, still wrong at 30 mV. So: the cross-coupled pairs, the reset switches, the clocked devices under them and the devices
  that tie the two halves go into ONE component or components that touch, and their nets are straps between neighbours. The
  ticket's cause `wire_capacitance_measured` names the nets when the debugger has measured this. Owner: floorplan.
