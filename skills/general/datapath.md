# Skill: place along the datapath, keep every net short

A net is short when the things it joins are neighbours. Follow the signal from the input to the output and place in that order;
then no net has to cross the layout. A long net costs capacitance, picks up noise and needs area for its wire. Area that is won
by pulling two connected parts apart is lost again in the routing.

## floorplan

1. `flow_order` gives the components in datapath order (input side first; components that share most nets are neighbours) and the
   nets between each pair. Use this order for the stack / the rows of `arrange`.
2. Pins: an input pin leaves on the side where the datapath starts, an output pin where it ends; supply pins anywhere.
3. `get_metrics('floorplan')` gives `longest_nets_um`: the nets with the largest spread between the components they join. For each
   of the top three ask: can the components it joins become neighbours? Move one, measure again.
4. Passive components have no fixed place: put each next to the transistor component it connects to, and choose its shape
   (`shape_options`) so that it fits there.
5. Never trade a short net for a small gain in area: compare arrangements by BOTH numbers (`get_cost` shows them together).
- A loose floorplan is one call away from a compact one. When `check_rules('floorplan')` reports FP-04 (compact) or the picture shows
  empty corners, do not move boxes one at a time: `arrange_options` searches the shapes of the components (one row or two) and their
  arrangement together and lists the smallest floorplans that pass the hard rules, the current one among them;
  `arrange_options(apply=1)` puts the best in place. It builds what a layout engineer draws: the matched components stacked on one
  vertical axis, partners of equal size mirrored left and right at the same height, the rest filling a column.

## routing

- Route in datapath order within each class: the critical nets (matched, sensitive, bias) first, they get the columns nearest
  to the devices.
- A net with a detour (routed length above 1.5 x the span of its terminals) is routed again on a nearer column.
- Do not run a long wire to save a column: one more column beside the devices is cheaper than a wire across the block.

## top_floorplan

- The order of the blocks IS the datapath: REF -> PFD -> CP -> LF -> VCO -> buffers -> divider -> back to the PFD, a ring.
  Give `pack_blocks` that order. Blocks that follow each other become neighbours, side by side or one above the other.
- Look at the longest routed nets of the trial (`get_metrics`): each joins two blocks that stand too far apart. Move one of them.
- A smaller outline with much longer wires is not better (rule TF-07).

## top_routing

- Nets between neighbouring blocks are single wires over the blocks; they need no track. Only nets between rows take tracks:
  give the critical ones the lowest tracks.
