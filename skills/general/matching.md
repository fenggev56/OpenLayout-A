# Skill: matching is the devices AND the nets

Two devices match only if everything about them is the same: size, orientation, neighbours, and the wires on their terminals.
A common-centroid pair with unequal wires is not matched: the difference in wire resistance and capacitance appears directly
as offset, skew or gain error. So a matched group is finished only when its NETS are matched too.

A matched net pair is two nets with the same kind of connections: INP / INN, OUTP / OUTN, UP / DN, REF / FB, the two outputs of a
mirror. `get_requirements` and `list_nets` name them.

## floorplan

- All devices of a matched group in ONE component; matched components on one symmetry axis.
- What connects to BOTH nets of a pair (the tail, the load, the next stage) stands ON the axis, so both wires have the same way.
- The two pins of a pair leave on the same side, mirrored about the axis.
- Nothing noisy (clock, switching output) beside one half only.

## placement

- How good a match needs which pattern. Two halves side by side (A A B B) only where the match is loose (an active load) or where
  the wire, not the device, decides (a fast clocked or RF stage: then both halves and their wires are exact copies). A
  differential pair: two rows, A B A B over B A B A, so every finger has the other device on all sides; the number of fingers
  per device is a multiple of 4. A mirror or bias row: the reference (diode) device in the MIDDLE, the outputs around it in
  mirror order by ratio (C B B A B B C), the supply on one side and all outputs leaving on the other. Bipolars 1 : N: the single
  device in the centre, the N around it, dummies as the outer ring. Resistors: ONE unit value, every resistor a series or
  parallel set of units, interdigitated (A1 B3 A2 B2 A3 B1).
- The edges of a row change the devices beside them: the end of a diffusion (stress), the last poly line (spacing), the well edge
  (implant dose). So matched fingers share ONE diffusion, every row ends in a dummy, and every matched finger has the same
  distance to the well and ring edge: rows of equal length, two rows as a mirrored pair (the default style). For a PMOS pair
  that needs the last bit of precision `set_style(ring_gap='wide')` moves the well edge away from all of it.
- Common centroid (A B B A) or interdigitated, a dummy unit at both ends of every row, all units in the same orientation.
- Equal numbers of source / drain strips on the two matched nets, so both see the same diffusion capacitance.
- The centroid offsets must be 0 in x and in y; check them in the answer of `make_array`.
- Two nets that must match need the same load from the rows, not only the same wire (PL-11). A dummy at a row end shares its
  diffusion with the last finger, so that finger's net carries the dummy's gate overlap. In one row `A B B A` both end fingers are A
  and the two B fingers share one strip: A's net carries two strips and two dummy gates, B's net one strip and none. Rows that load
  both nets alike: `DUM A B DUM B A DUM` (a dummy in the middle), two rows `A B` / `B A`, or `A A B B` when the centroid rule allows
  it. `make_array(component, rows=[[...]])` takes explicit rows; `check_rules('placement', component)` reports the load of each net.

## routing

For every matched net pair, in this order:
1. Same pattern: the two columns side by side (neighbouring x), between the same kind of connections, the same layers, the same
   number of vias. If one net needs a second column or a met4 jumper, give the other one the same. Do not make two nets equal
   by running a column on past its last connection: such an end is cut off (`trim_wires`, rule RT-23). Of a pair that was equal
   only through dead ends, the engine keeps just the piece the pair needs, and only inside the layout outline.
2. Same surroundings: no other signal beside one of them only; a supply column next to both is a shield for both.
3. `match_length(net_a, net_b)`: the engine makes the total wire lengths equal (rule RT-05, hard).
4. `extract`, then `check_rules`: the extracted capacitance of the two nets differs by 5 % at most (RT-07). If it is more, the
   nets are routed differently somewhere: look at both with `get_net_info`, route the worse one again like the other.
5. Same pattern, same length and still a difference (more neighbours, more diffusion on one side):
   `match_capacitance(net_a, net_b)` lengthens the lighter net in two measured steps until the capacitances agree.
- Never route one net of a pair over a device and the other one not; never lengthen one by hand without checking the other.
- Equal totals are not equal nets. A matched pair must also couple equally to what swings beside it: a clocked wire beside one
  net of a pair injects charge into that net at every edge (RT-21, hard against clocked nets, a warning against other signal
  nets). Route a pair mirror-symmetric about clocked wires, or keep them away from both nets. `get_parasitics(net)` lists what a
  net couples to.
- When a symmetric circuit shows an offset or a wrong decision after layout, look for what differs between its two halves
  (dummies, diffusion, coupling, capacitance to each supply) before looking at how large the parasitics are.

## top_floorplan

- The blocks on the two nets of a pair (the two halves of a PFD and the charge pump; a VCO stage and the next one) stand at
  EQUAL distance from the block they both drive: side by side with it, or one on each side of it.
- A pair of clock nets (REF / FB, UP / DN) between rows is as long as the farther block makes it: put both blocks in one sub-row.

## top_routing

- The two nets of a pair are routed one right after the other and the same way: both over the blocks, or both on neighbouring
  tracks of the same channel (next to each other in the order).
- `get_metrics` lists the matched pairs with their routed lengths. A pair that differs by more than 10 %: `clear_top_routes`
  of both, route both again together; a remaining small difference is closed with `match_length(net_a, net_b)`.
- Equal length is not equal capacitance: `check_rules` (TR-11) compares the EXTRACTED capacitance of each pair, wires inside the
  blocks included. `match_capacitance(net_a, net_b)` lengthens the lighter net until they agree; use it last, after the pattern
  and the lengths are right.
