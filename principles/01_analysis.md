# Stage 1 principles: analysis (before any placement)

Source: `Test_data/principles.md`, section "I. Before placement" and the general notes. IDs are cited by the reviewer.
`[check]` marks a rule that a tool measures (`check_rules`); the others are guidance.

| ID | Principle | Checkable form |
|---|---|---|
| AN-01 | Understand the device types in the circuit and their structure. Check whether devices sit at different potentials (different body / well nets). | `[check]` every device is listed with its type and body net; devices with different body nets are named as separate wells |
| AN-02 | Read the design rules and remember the common ones (diffusion, poly, taps, metals, vias). Query, do not guess. | `[check]` at least one `get_drc_rule` or `get_layer_info` call was made in this stage |
| AN-03 | Read the notes on the schematic: matching, current requirements, shielding, sensitive signals. | `[check]` every matched group of the design notes appears in the analysis |
| AN-04 | Check where the block sits at the top level and plan the pin locations in advance (inputs on one side, outputs on the other, supplies top and bottom). | `[check]` every pin has a planned side (left / right / top / bottom) |
| AN-05 | Treat each net according to what it carries. Voltage nets (bias, references, high-impedance nodes) must be short; current nets are less critical but need width. | `[check]` every net has a type: supply, bias, differential_pair, sensitive, clock or signal |
| AN-06 | Priority: active-device matching first, then capacitors and resistors. | `[check]` the component plan lists matched groups first |
| AN-07 | Confirm the grid: every coordinate is a multiple of 0.005 um. | enforced by the tools (all coordinates are snapped) |
| AN-08 | Know how LVS recognises devices: one finger is one device of W x L; dummies become devices too and are added to the LVS netlist automatically. | guidance |
