# Skill: debugging a layout that lost performance

A layout can be DRC- and LVS-clean and still not do its job. The post-layout simulation says what was lost; the extracted
parasitics say why; the cause belongs to one stage, which is then done again. The order is always the same: metric, view,
net, wire, owner.

## debug

- Which view loses the metric tells the kind of parasitic. Lost already with extracted C: capacitance (too much wire on a net
  of the signal path or of a feedback loop; unequal capacitance or unequal coupling on the two nets of a matched pair). Lost
  only with R+C: resistance (a thin or long wire or a single via in a path that carries current; a sense point on such a path;
  a long poly gate or a thin gate strap on a fast node).
- From metric to net:
  - speed, delay, bandwidth, UGF, phase margin: the nets a stage drives. `get_parasitics` gives `wire_over_device`; a loop net
    slows down by about wire / (wire + device). Rule RT-18 lists them. Owner: routing when the components are neighbours and
    the wire is long anyway; floorplan when the components of the net stand far apart (`longest_nets_um`).
  - offset, a wrong decision at small input, gain error of a mirror: the two nets of a matched pair differ. Check RT-05 / RT-07
    (length, capacitance), RT-21 (coupling to a clocked or swinging net), PL-11 (one net has more dummy gates or diffusion).
    A total that agrees can hide parts that differ (one net more to VSS, the other more to the clock): look at the couplings
    one by one. Owner: placement for PL-11, routing for the wires.
  - supply current, dropout, load or line regulation, an output that collapses under load: resistance in a current path, see
    the skill on nets that carry current (RT-24).
  - PSRR, noise, kickback: coupling between a noisy or supply-referred net and a sensitive one (RT-22), or a shield tied to
    the wrong rail.
- Size of the effect before the ticket: say how much of the loss a cause explains (the measured fF or ohm against the device
  capacitance or the allowed drop). Two or three causes that explain most of it are a ticket; ten are not.
- Owner = the EARLIEST stage that must change. Asking the routing to fix what the floorplan caused costs a round and changes
  nothing.
- Instructions name tools and objects: `strap_net('VOUT', 'MP')`, `make_array('DP', rows=[[...]])`, "N1 and N2 on met3 as
  mirror images about x = ...". An instruction the worker cannot type is not an instruction.
- A hierarchical design (PLL, ADC, DAC) is debugged from the inside out: first every block alone (its parasitics, its own
  bench or the bench of the whole design with only this block extracted), then the top level (the wires between the blocks).
  A block that is fine alone is not reopened for a top-level loss.
- A round is kept only if the measured loss got smaller. When it did not, the next diagnosis must not repeat the same instruction.
