# Digital macro flow (sky130_fd_sc_hd, yosys + OpenROAD + Magic + netgen)

Verilog module -> standard-cell macro for the analog hierarchy. `ola/digital.py` runs exactly these files
(`build()` writes `config.tcl` + `run.tcl` into `<out>/logs/aN_uXX/` and copies the scripts to `flow/` there).
By hand: `python ola/digital.py build --verilog a.v --top name --out dir [--aspect 3] [--size W H] [--pin-x clk=4.6]`.

## What the macro looks like
- Outline (0,0)-(W,H): W = 1.84 + sites x 0.46 um, H = 1.36 + rows x 2.72 um (margin 0.92 / 0.68 um around the rows).
- EVERY pin is a met3 column over the full height: signals 0.40 um wide, the two supplies 0.60 um.
  Centre x on a met2 track (0.23 + k x 0.46 um), 0.92 um or more from one column to the next.
  Default: ground at the left edge, power at the right edge; `pin_order` / `pin_x` move any column.
- li1, met1, met2, met3 only. met1 rails run over the whole width; rail -> supply column by a via stack.
- Cells: logic, tap cells (each row), fill cells. No decap, no diode; conb_1 only for a constant output.

## Stages
| file | does | check in the log |
|---|---|---|
| `synth.ys` | yosys: flatten, `dfflibmap`, `abc -D period`, tie wrapper for `tie_high/low` | no `$`-cells left, cell count / area |
| `floorplan.tcl` | read-in, die + rows through odb, taps, supply columns + via stacks, pin columns | `OLA taps`, `OLA supply_stacks` = rails |
| `place.tcl` | `global_placement`, `repair_design`, `detailed_placement` | `check_placement` clean |
| `cts.tcl` | clock tree when > 10 flip-flops, `repair_timing` setup / hold | no DPL error after the buffers |
| `route.tcl` | `global_route` + `detailed_route` on met1 / met2 only; via2 up onto the pin columns | `OLA route_violations 0` |
| `finish.tcl` | fill cells, antenna report, slack, DEF / Verilog, `instances.txt` | `worst slack`, `OLA cells` |
| `magic_export.tcl` | DEF -> `<top>.mag` (PDK mag cells) + GDS; bus pins renamed `d[3]` -> `d_3` | `OLA exported` |
| `magic_drc.tcl` | `drc(full)` on the cell and on the flattened cell | both counts 0 |
| `magic_extract.tcl` | flatten, `extract all`, `ext2spice lvs` | `OLA extracted` |
netgen then compares the extracted transistors with `<top>.spice`: every instance of `instances.txt` expanded with the
library's own `.subckt` (devices verbatim, n-bulk = ground, p-bulk = power). KLayout's `sky130A_mr.drc` runs for information.

## Why it is built this way (keep when editing)
- **Rows through odb, not `initialize_floorplan`**: that command snaps the core's lower edge to a multiple of 2.72 um.
- **Routing layers met1-met2, pin column ON a met2 track**: the pin is one layer above the top routing layer, so the
  router drops a via2 on the track under the column, at the middle of its height (the pin's centre; the cells of a
  pin are placed around that point). No met3 besides the columns: `obstructions.met3` is empty. Tried and dropped: (1) met3 as routing layer:
  the global router does not see that the columns cut met3 and plans runs that cannot be built; planar access leaves a
  0.095 um notch beside a column on a track. (2) columns between tracks with met2 as top layer: the via goes to the
  column's centre point, off track, and met2 spacing errors stay. Horizontal wires have met1 only: flat shapes need a
  lower utilization (the build steps down by itself).
- **Pin = the whole column** (`dbBPin` box 0..H) and supply column = special wire, both made BEFORE placement: the
  router treats them as pin / obstruction, other nets keep 0.3 um away.
- **Taps by hand**: one per row at the left end, rows over 13 um one at each end and at most 26 um apart. Magic counts
  LU.2 / LU.3 (diffusion further than 15 um from a tap) as DRC errors; `tapcell -distance` staggers taps over two rows.
- **Via stack on each rail**: 2 x `M1M2_PR_MR` side by side, met2 pad 0.60 x 0.80, 2 x `M2M3_PR` above each other.
  `M1M2_PR` / `_R` have a 0.32 um wide pad that sticks out of a column at the outline.
- **No `repair_antennas`, no decap, no `tapcell` endcaps**: every cell with devices must be in the LVS netlist.
- **dont_use**: `drc_exclude.cells` of the PDK (Magic flags them), `lpflow_*`, probes. `no_synth.cells` is NOT applied
  (it removes all `_1` sizes: +25 % area).

## Usual failures and fixes
| symptom | cause / fix |
|---|---|
| `DPL-0036` detailed placement failed | a cell wider than a row piece, or utilization too high: next lower utilization (automatic), fewer rows |
| `GRT-0116` congestion | one-row or very flat macro, pins too dense: lower utilization (automatic) or a taller shape |
| `detailed routing left N violation(s)`, N stuck | met1 / met2 full: lower utilization; N on met2 at mid-height of a column: column not on a met2 track |
| Magic `LU.2` / `LU.3` | a row piece further than 15 um from a tap: tap rule in `floorplan.tcl` |
| LVS: nets differ on the supplies | a rail without via stack (`OLA supply_stacks` != rows + 1), or a row without tap (floating well) |
| LVS: device count differs | a cell with devices that is not in `instances.txt` (decap, diode), or missing in the library spice |
| LVS: pins differ | a bus pin kept its brackets: `magic.def` must carry the SPICE names |
| `pin columns need a width of ...` | `size` too narrow: W >= 2.30 + (signal pins - 1) x 0.92 um with the supplies at the edges |
| `pin_placement: shifted: ...` | two `pin_x` wishes nearer than 0.92 um, or nearer than 1.15 um to an edge with a supply column |
| setup slack negative | the logic is slower than `period_ns`: larger period, or let `repair_timing` work (not with `keep_netlist`) |

## Notes for the caller
- `keep_netlist=True` + `netlist=<netlist_synth of an earlier build>`: no resizing, no buffers, no clock tree; two
  builds that differ only in size / pins have identical transistors. Without it `repair_design` and CTS may add or
  resize cells differently when the pins move.
- Neighbours keep their own spacing: columns touch the top / bottom outline, rails the left / right one, nwell is
  0.73 um (sides) and 0.49 um (top / bottom) inside. `macro.json` `keep_clear` has the numbers.
- `isolation_ring=True`: `magic_export.tcl` paints a 0.43 um p-tap + li1 ring along the outline (which is 1.84 um
  wider and 2.04 um higher for it) and ties it to every ground rail; 1.08 um or more between the ring and the wells.
- KLayout `npc.2` between two abutting library cells can show up in larger macros (seen: 1 in 440 cells); Magic is clean.
- `OLA_DIGITAL_THREADS` (default 4) sets the threads of OpenROAD and KLayout; `OLA_DIGITAL_FLOW` another script folder.
