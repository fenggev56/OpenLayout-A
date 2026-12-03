# Skill: the shape of resistors and capacitors is yours to choose

Resistors and MIM capacitors are the flexible pieces of a layout. Their value is fixed by the number of units and the unit size;
their OUTLINE is not: the same units can stand in one long row, in a square, or in rows of unequal length (an L, a T, a
staircase). Unless they are matched they are also insensitive: it does not matter where they stand or what shape they have.
So: place the transistors first, then give every passive component the shape that fills the area that is left and keeps its
wires short. Do not accept the first shape `make_array` gives.

What the design rules fix (extracted from the SKY130A rule deck and the array generators by `scripts/extract_skills.py`):

<!-- RULES:BEGIN -->
| Device | Rule | Value (um) | What it means for the shape |
|---|---|---|---|
| MIM capacitor | capm.1 | 1.0 | min capm width |
| MIM capacitor | capm.2a | 0.84 | min capm spacing |
| MIM capacitor | capm.2b | 1.2 | min spacing between met3 bottom plates |
| MIM capacitor | capm.3 | 0.14 | min met3 enclosure of capm |
| MIM capacitor | capm.6 | 20.0 | max capm length/width ratio |
| MIM capacitor | capm.11 | 0.5 | min capm spacing to unrelated met3 / met2 |
| poly resistor | rpm.1a | 1.27 | min. rpm width : 1.27um |
| poly resistor | rpm.2 | 0.84 | min. rpm spacing : 0.84um |
| poly resistor | rpm.3 | 0.2 | min. rpm enclosure of poly resistor : 0.2um |
| poly resistor | rpm.7 | 0.2 | min. rpm spacing poly: 0.2um |

- Unit capacitor w x w in an array: pitch in x = w + 1.60 um; row pitch = w + 2.25 + 0.50 x (bottom-plate nets in the row) um; array width = C x w + (C - 1) x 1.60 + 0.40 um.
- Resistor row: width = 1.2 + (n - 1) x 0.83 for n stripes (dummies count); height = stripe length L + contact pads + one met2 track per net below and above (about L + 3).
- Tap ring: a p+ tap ring adds about 1.1 um on every side.
<!-- RULES:END -->

## floorplan

- A long resistor arrives FOLDED: a resistor of more than 30 um is a chain of equal stripes of about 8 um in series (the
  notes say which: "XR1 (245.5 um) is the chain R1 of 33 stripes of 7.465 um"). The chain is one component with one token
  (R1) that appears once per stripe. Its outline is yours: `shape_options('R_ARR')` lists the row counts that divide the
  stripe count (33 stripes: 1, 3 or 11 rows), `make_array(n_rows=...)` sets it. A 245 um resistor is then 28 x 10 um in one
  row or 10 x 30 um in three, instead of a column 393 um tall that decides the height of the whole layout.
- Resistors of one type are folded with the same unit stripe where their lengths allow, so a ratio of resistors is a ratio of
  stripe counts (33 : 33 : 3 : 14): put the chains of one ratio into ONE component and interdigitate them, dummy stripe at
  both ends.

1. `shape_options(component)` lists every shape the component can take, with its REAL size: number of rows, units per row, with
   or without dummies, rectangle or rows of unequal length. Give `target_w` and / or `target_h` (the size of the gap you want to
   fill, or the width of the component it should stand on) and the list is sorted by how well each shape fits.
2. Apply the one you chose with the `apply` it shows, e.g. `make_array(component, n_rows=3, dummies=false)`, or with
   `uneven=true` for rows of unequal length.
3. Rules of thumb:
   - A small capacitor and a resistor beside a large array: give them the HEIGHT of the array (stand beside it) or line them up
     in one row with the WIDTH of the array (stand on top of it). A small part that is neither leaves an empty corner.
   - An unmatched capacitor or resistor needs no dummies and no dummy ring: `dummies=false`.
   - A unit count that does not divide (7, 10, 11, 13 units): rows of unequal length (4 + 3, 4 + 3 + 3) instead of padding the
     grid with dummy units or making one thin row.
   - A resistor chain in 1 row is wide and low; in k rows it is 1/k as wide and k times as high. Choose k for the gap.
   - Matched passives (a resistor divider, a capacitor DAC, ratioed capacitors) are NOT free: keep the common-centroid pattern
     and the dummies, and change only the number of rows.
4. After reshaping: `arrange` again and compare utilization and the wire-length estimate with the arrangement before.

## placement

- The box is fixed now. `shape_options(component)` marks the shapes that still fit the box; a shape that fills it better is
  an improvement, one that does not fit is refused.
- Matched: common centroid, a dummy unit at both ends of every row (a dummy ring around a 2-D capacitor grid). Unmatched: none.
- A single resistor stripe always needs a dummy stripe on each side (implant width, rpm.1a).

## top_floorplan

- A block that holds a capacitor array and small parts is rarely a full rectangle. `get_blocks` shows the empty rectangles inside
  its box (`free_areas_inside_um`); small blocks are nested there: "LF(CP DIV3)".
- Capacitor blocks are insensitive to position: they go where they make the outline compact, not where the signal flow would
  put them, as long as the net on their plates stays short.
