# SKY130A key design rules (cheat sheet)

All values in um. Snap every coordinate to the 0.005 um grid. Anything not listed: call `get_drc_rule` / `get_layer_info`.

## Front-end layers (devices)

| Rule | Value | Meaning |
|---|---|---|
| poly.1a | 0.15 | min poly width (min gate length) |
| poly.2 | 0.21 | min poly spacing |
| poly.4 | 0.075 | min poly (on field) spacing to diff |
| poly.6 | 0.3 | min gate spacing to tap |
| poly.7 | 0.25 | min diff extension past gate (source/drain length) |
| poly.8 | 0.13 | min poly extension past gate (endcap) |
| difftap.1 | 0.15 | min diff / tap width |
| difftap.3 | 0.27 | min diff/tap spacing |
| difftap.8 | 0.18 | min nwell enclosure of p+ diff |
| difftap.9 | 0.34 | min n+ diff spacing to nwell |
| difftap.10 | 0.18 | min nwell enclosure of n+ tap |
| difftap.11 | 0.13 | min p+ tap spacing to nwell |
| nwell.1 | 0.84 | min nwell width |
| nwell.2a | 1.27 | min nwell spacing (merge if closer) |
| licon.1 | 0.17 | licon size (exactly 0.17 x 0.17) |
| licon.2 | 0.17 | min licon spacing |
| licon.5 | 0.04 | min diff enclosure of licon |
| licon.8 | 0.05 | min poly enclosure of licon |
| licon.11 | 0.055 | min licon spacing to gate |
| licon.14 | 0.19 | min poly-licon spacing to diff/tap |
| npc.1 | 0.27 | min npc width (needed around poly contacts) |
| licon.15 | 0.1 | min npc enclosure of poly-licon |

## Back-end layers (routing)

| Layer | Min width | Min space | Wide-metal space (>3 um) | Min area (um2) | Sheet R (ohm/sq) | Use in this flow |
|---|---|---|---|---|---|---|
| li1 | 0.17 | 0.17 | - | 0.0561 | 12.8 | device-internal only (source/drain and gate contacts); ~100x the resistance of metal; not a routing layer |
| met1 | 0.14 | 0.14 | 0.28 | 0.083 | 0.125 | device-internal only: vertical stubs from the contacts to the met2 tracks, and the tap/guard rings |
| met2 | 0.14 | 0.14 | 0.28 | 0.0676 | 0.125 | routing layer. Inside every component the generator draws one HORIZONTAL met2 track per net per row band (these tracks are the component's terminals). Default wire width 0.30, track pitch 0.50 |
| met3 | 0.3 | 0.3 | 0.4 | 0.24 | 0.047 | routing layer, normally VERTICAL columns/trunks that tie the met2 tracks of one net together (via2). Default width 0.40, column pitch 0.80 |
| met4 | 0.3 | 0.3 | 0.4 | 0.24 | 0.047 | routing layer, normally HORIZONTAL trunks that join met3 columns (via3). Default width 0.40, pitch 0.80 |
| met5 | 1.6 | 1.6 | - | 4 | 0.0285 | not used by the route action (min width 1.6 um): top-level power only |

## Contacts and vias

| Cut | Connects | Size | Min space | Bottom enclosure | Top enclosure |
|---|---|---|---|---|---|
| licon | diff/poly -> li1 | 0.17 | 0.17 | diff 0.04 / poly 0.05 | li 0.08 (2 opposite edges) |
| mcon | li1 -> met1 | 0.17 | 0.19 | must be covered by li | met1 0.06 (2 adjacent edges) |
| via | met1 -> met2 | 0.15 | 0.17 | met1 0.055 (0.085 on 2 adjacent edges) | met2 0.055 (0.085 on 2 adjacent edges) |
| via2 | met2 -> met3 | 0.2 | 0.2 | met2 0.04 | met3 0.065 (0.085 on 2 adjacent edges) |
| via3 | met3 -> met4 | 0.2 | 0.2 | met3 0.06 (0.09 on 2 adjacent edges) | met4 0.065 |
| via4 | met4 -> met5 | 0.8 | 0.8 | met4 0.19 | met5 0.31 |

## MiM capacitor (capm)

- capm.1: min capm width 1
- capm.2a: min capm spacing 0.84
- capm.2b: min spacing between met3 bottom plates 1.2
- capm.3: min met3 enclosure of capm 0.14
- capm.6: max capm length/width ratio 20
- capm.11: min capm spacing to unrelated met3 / met2 0.5

## Component spacing used by the placer

- two n-wells at different potential, or not merged: >= 1.27 (nwell.2a)
- n+ diffusion to an n-well: >= 0.34 (difftap.9); tap ring to tap ring: >= 0.27 (difftap.3)
