# Principles for a hierarchical design (a PLL): architecture, top-level floorplan, top-level routing

A design of 150-300 transistors is not laid out flat. It is cut into blocks, each block is laid out by its own team (stages 1-4
of the block flow), and the top level only places finished blocks and wires their pins. `[check]` rules are measured by
`check_rules`; **hard** rules must pass.

## Architecture (which devices form a block)

| ID | Sev. | Principle | Checkable form |
|---|---|---|---|
| HA-01 | hard | Every device belongs to exactly one block. | `[check]` devices in no block = 0, in two blocks = 0 |
| HA-02 | hard | A block is small enough for one team: one function, one review. | `[check]` devices per block <= 45 |
| HA-03 | soft | A sub-circuit that is used several times (divider flip-flops, delay stages, the two halves of a PFD) is laid out ONCE and instantiated: identical layout is the best matching there is. | `[check]` instances that reuse a layout are reported; merging identical cells into one flat block loses this |
| HA-04 | soft | Large passive arrays (loop-filter capacitors and resistor) are their own block: they are placed last and no active device sits inside them. | `[check]` blocks that mix MIM arrays above 2000 um2 with transistors are reported |
| HA-05 | soft | Follow the function: devices of one stage stay together (a VCO stage with its buffer, a charge pump with its bias); tiny cells (single inverters, buffers) join the block they drive or are driven by. | `[check]` blocks of 4 devices or fewer are reported |
| HA-06 | info | Keep noisy digital (dividers, clock buffers) and quiet analog (charge pump, loop filter, VCO control) in different blocks, so the floorplan can separate them. | reviewer judges |
| HA-07 | hard | One passive array that takes most of a block is a block of its own, apart from the small passives beside it (a 9-unit loop-filter capacitor apart from the 1-unit capacitor and the resistor). Together they make a box with a large empty corner, because the array sets one side of the box and the small parts cannot fill the other; apart, the array is a full rectangle and the small parts go wherever the floorplan has room. | `[check]` no block in which one capacitor or resistor array is >= 60 % of the estimated area (and >= 2000 um2) while other devices share the block |

## Top-level floorplan (rows, and stacks of sub-rows beside tall blocks)

Blocks differ in height by a factor of ten (a loop-filter capacitor array against a flip-flop). Rows alone then leave most of the
outline empty: every row is as high as its tallest block. So a row holds columns, and a column may be a STACK: low blocks in
several sub-rows, one above the other, filling the height of the tall block beside them. Every arrangement is trial-routed and each
channel is shrunk to the tracks in use, so area and wire length are measured, not estimated. Outlines are rectilinear, not boxes:
the empty rectangles inside the box of a block are found from its real geometry, and small blocks are nested there.

| ID | Sev. | Principle | Checkable form |
|---|---|---|---|
| TF-01 | hard | Every block instance is placed exactly once. | `[check]` enforced by `arrange_blocks` |
| TF-02 | hard | The outline is close to a rectangle that can be used as a macro. | `[check]` aspect ratio W/H between 0.5 and 2.0 |
| TF-03 | hard | Compact: little empty area. Low blocks are stacked beside tall ones; the sub-rows of a stack are equally wide; blocks of similar height share a sub-row; no row is much narrower than the others. | `[check]` utilization = block area / outline area >= 0.60; or, for a design whose wires need the area (many nets between many blocks), block area + routing channels fitted to the tracks in use >= 0.80 of the outline. The largest empty areas are listed with their cause |
| TF-04 | soft | Sensitive nets (VCO control, charge-pump output, bias) are short: the blocks they join sit beside each other, where a net is a single wire across the blocks. | `[check]` no sensitive net between rows; estimated length of each sensitive net <= 0.5 x (W + H) |
| TF-05 | soft | Follow the signal flow as a ring: REF -> PFD -> CP -> LF -> VCO -> buffers -> divider -> PFD, so the clocks never pass the charge pump and loop filter. Blocks that follow each other are neighbours: side by side, or one above the other. | `[check]` share of signal nets between rows <= 0.5; reviewer judges the order |
| TF-06 | soft | Noisy blocks (dividers, clock buffers, output drivers) are not direct neighbours of the loop filter and charge pump. | `[check]` pairs (noisy block, block with sensitive pins) closer than 5 um are reported |
| TF-07 | hard | Compare arrangements by measurement and keep the best: at least three are tried; the final one is within 10 % of the smallest area tried, and within 25 % of the shortest routed wire among those compact ones. | `[check]` arrangements tried >= 3; area / smallest area <= 1.10; routed wire / shortest wire of the compact ones <= 1.25 |
| TF-08 | hard | The floorplan can be routed: the trial route connects every net between blocks. | `[check]` nets the trial route could not connect = 0 |
| TF-09 | soft | The box of a block is not its outline. A block with a large and a small part (capacitor array + resistor) leaves empty rectangles inside its box; small blocks are nested there, best those that share nets with it, so the outlines interlock. | `[check]` unused free areas above 150 um2 inside block boxes in which some block would fit = 0 |

## Top-level routing (over the blocks, channels between the rows)

Pins that share a height range (one sub-row, or a sub-row and the tall block beside it) are joined by ONE met5 wire across the
blocks; met5 is the only layer that is free above capacitors. Sub-rows of a stack and neighbouring rows are joined by a met4 trunk in
the channel between them; channels further apart by a met3 riser at the nearest free place. Short connections are made first. Wires may cross capacitors, resistors and unmatched devices. They never cross
matched devices, and a clock never crosses a component that carries a sensitive net.

| ID | Sev. | Principle | Checkable form |
|---|---|---|---|
| TR-01 | hard | Every net is one piece and nothing is shorted. | `[check]` open nets = 0, shorts = 0, floating wires = 0 |
| TR-02 | hard | The whole layout matches the flat schematic. | `[check]` netgen LVS: circuits match uniquely |
| TR-03 | hard | DRC clean. | `[check]` Magic DRC violations = 0 |
| TR-04 | hard | Every pin of the design has a label on its net. | `[check]` unlabelled pins = 0 |
| TR-05 | soft | Supply trunks are wide. | `[check]` width of every supply trunk >= 1.0 um |
| TR-06 | soft | In a channel, a sensitive net is not on the track next to a clock: put a supply or a bias net between them (a shield). | `[check]` adjacent track pairs (sensitive, clock) = 0 |
| TR-07 | soft | The two nets of a matched pair (UP / DN, REF / FB) have equal routed length between blocks. | `[check]` length difference of each matched pair <= 10 % |
| TR-08 | soft | Critical nets get the lowest tracks (nearest to the blocks): the pin columns up to the trunk are then shortest. | `[check]` mean track position of sensitive nets below that of clocks |
| TR-09 | hard | No top-level wire runs over matched devices (differential pairs, current mirrors). Over capacitors, resistors and other devices it may. | `[check]` area of top-level metal over the active area of matched components = 0 |
| TR-10 | info | Short wires: the total wire length between blocks is reported, with the longest nets. A long net usually means its blocks stand far apart: that is fixed in the floorplan, not here. | `[check]` reported |
| TR-11 | soft | Matching is the devices AND the nets: the two nets of a matched pair have the same extracted capacitance, not only the same length. | `[check]` extracted capacitance difference of each matched pair <= 10 % (`match_length`, then `match_capacitance`) |
| PS-01 | soft | Post-route: the extracted layout runs the same bench as the schematic. With the control voltage held at its lock value, the output frequency of the layout stays close to the schematic's; the loss is the wire capacitance on the oscillator nodes, its buffers and the first divider. | `[check]` post-route simulation (ngspice, `ola/pllsim.py`): change of the output frequency within 20 %; the switching nets with the most wire capacitance are listed with the blocks they lie in |
| PS-02 | soft | The dividers still divide after layout: a divider that is too slow for the clock it gets swallows edges. | `[check]` divider output frequency = output frequency / N as in the schematic (when the divider output is a pin) |
| PS-03 | soft | The supply power of the layout is close to the schematic's. | `[check]` change within 25 % |
| PS-04 | soft | No dummy device is a real load on a net: a dummy capacitor or resistor has all terminals on one net, a dummy transistor has its gate on its body net. LVS cannot see such a load, because the reference netlist lists the dummies. | `[check]` extracted devices that the schematic does not have |
