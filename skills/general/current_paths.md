# Skill: nets that carry current

Most nets of an analog cell carry microamps and are judged by capacitance and matching. A net that carries the LOAD current
(the input and the output of a pass device, an output stage, a power switch: tens of mA and more) is judged by resistance, and
a thin wire fails it by orders of magnitude without any DRC or LVS error. Measured on an LDO (200 mA, 1,353 pass fingers in 11
rows): with one met3 column of 1 um per net the pin-to-device path was 4.1 ohm on the output and 3.5 ohm on the input, and the
regulator left regulation at 2.6 mA; with straps 0.17 and 0.20 ohm, and it regulates to the full 200 mA with a load regulation
within 9 % of the schematic. The task lists these nets with their current: it is measured by a simulation of the schematic
at its largest load, not guessed. The ground of a regulator whose load returns outside the cell carries only the quiescent
current (0.06 mA measured where a model had stated 100 mA): it is not a current net, and neither is the gate of the pass device.

Numbers to keep in mind: met3 / met4 are about 0.047 ohm per square, met2 0.125, met5 0.029. 100 um of a 1 um wire is 4.7 ohm;
at 200 mA that is 0.94 V. A via2 or via3 cut carries about 0.3 mA; one 5 x 5 um overlap holds over a hundred cuts.

## floorplan

- A transistor array with a load-current net is drawn 9.2 um taller at the top and at the bottom than its rows: that room is
  for the two trunks of its current straps and must stay free. The arrangement tools keep it free by themselves (it is part
  of the component's box); do not squeeze another component into it.
- The component that senses a current net (the feedback divider on the output, the compensation capacitor) stands on the side
  of the array where that net's trunk and pin will be, a few um from it: its sense wire then is short. The output net is
  strapped first and takes the side that faces these components.
- The shape of the array decides what its straps can reach (rule FP-18, hard). The stripes run along the HEIGHT of the rows and
  draw current all along; the trunk runs along the WIDTH and is fed in its middle. A tall narrow array has few, long stripes;
  a wide flat one has a long trunk. Measured on 598 fingers of 8 um at 100 mA: 13 rows (31 x 147 um) 0.10 ohm of straps per
  net, 2 rows (190 x 39 um) 0.05 ohm. `shape_options(component)` gives `current_path_ohm` for every row count: choose by it,
  not by area, and before anything else is placed.
- Such an array is never drawn in the grid build (`set_style(build='grid')`): that build has pin pads of 1.2 um and no room
  for straps (measured: 31.6 ohm from the supply pin to a 10 mA pass device; it left regulation at 6.6 mA). The engine keeps
  the array build for it whatever the style says.

## routing

- FIRST the current nets: `strap_net(net, component)` for the output net, then for the input net (or just `auto_route`, which
  does both before any column). Each call draws wide stripes on met3 + met4 across the rows, via arrays to every track of the
  net, a trunk along one side, and the pin on the trunk. The two nets get opposite sides and their stripes alternate.
- Then the other components on a strapped net: `sense_wire(net, component)` (or `auto_route`) gives them a thin wire of their
  own that joins the trunk AT THE PIN. A divider that taps the strap anywhere else regulates that point; the pin is lower by
  the drop in between (measured: 24 to 27 mV at 200 mA when the tap was at the far end of the trunk, 0.1 mV at the pin).
- `check_rules('routing')` measures it: RT-24 (hard) is the drop from the pin to the devices at the stated current (limit
  50 mV) and the sense error (limit 10 mV); RT-25 (soft) is the metal width at the pin and the via cuts against the current.
  `get_parasitics(net)` gives the same resistance for one net.
- If RT-24 still fails with straps: more stripes (`stripes=`), wider ones (`width=`), a wider trunk (`trunk=`); a stripe that
  was blocked is listed with what blocked it. `clear_routes(net)` keeps the straps; `clear_routes(net, straps=true)` removes them.
- Never route a current net with `route` at the default width, and never let a column pick up the tracks of the strapped device.
- Never take the straps out (`clear_routes(net, straps=true)`) to get a thin wire of another net through: route that wire
  around the array or on met2 below the stripes. Seen: the output straps removed for a 1 um supply wire to the amplifier, the
  output left on a 0.4 um wire, 40.8 ohm, out of regulation. The engine now puts missing straps back before the layout is
  judged; a thin wire that crosses their place costs the stripes it blocks.

## debug

- Symptom: a metric is fine with extracted C and lost (or not measurable) with R+C, on a design with a load current. Look at
  `load_current_paths` in the evidence or `check_rules('routing')` RT-24: `pin_to_all_devices_ohm` times the current is the
  voltage the path eats. Above a few tens of mV the regulator loses headroom (dropout rises by that voltage), above the
  headroom it stops regulating. Owner: routing, instruction `strap_net` for both nets, output first.
- Symptom: load regulation or the DC output at full load is worse, dropout is not. Look at `sense_terminals.error_mV`: the
  divider taps the output strap away from the pin. Owner: routing, `delete_route` of the wire that joins the divider to the
  strap, then `sense_wire(net, divider)`.
- Symptom: straps are blocked (`strap_net` lists what stood in the way) or the trunk has no room. Owner: floorplan: the array
  needs its 9.2 um above and below free, and the sensing components on the trunk side.
- What routing cannot remove: the diffusion contacts of the device itself (585 ohm per p+ contact, 185 ohm per n+ in this
  process: about 400 / total width in um for a PMOS, 130 / total width for an NMOS, per net; 0.09 ohm on a 4,800 um PMOS)
  and the spreading of the current from the pin into the trunk. `Engine.current_path_estimate` lists it as `contacts_ohm`. Expect 0.15 to 0.2 ohm per net on a 60 x 90 um array, i.e. dropout
  about 60 to 70 mV above the schematic at 200 mA.
