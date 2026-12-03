# OpenLayout-A

A two-agent system for analog layout in SKY130A. A **worker** agent builds the layout and a **review** agent judges it.
Both run on Qwen3.5-9B (vision-language, served by vLLM) and both work only through tools: they query the design and the
rules, act through parameterised layout actions, and verify with Magic, netgen and KLayout.

Built from `instr/OpenLayout-A_spec.md`. Results of the test runs are in [`results/EVALUATION.md`](results/EVALUATION.md).

## Results

Final agent runs, one per design, Qwen3.5-9B for both agents. Full tables, including the simulated numbers:
[`results/EVALUATION.md`](results/EVALUATION.md); layouts: `results/layouts/`.

<!-- RESULTS:BEGIN -->
| Design | Devices | DRC Magic / KLayout | LVS | Area (um2) | Reference area | Area / ref. | Post-layout sim | Targets met (ours) | Targets met (reference) | Review rounds | Minutes |
|---|---|---|---|---|---|---|---|---|---|---|---|
| `bjt_2to16_3x6` | pnp | 0 / 0 | match | 2093.28 | 932.14 | 2.246 | C only | n/a | n/a | 3 | 13.8 |
| `bjt_3x3` | pnp | 0 / 0 | match | 1335.0 | 486.97 | 2.741 | C only | n/a | n/a | 3 | 7.4 |
| `bjt_5x5_dummy` | pnp | 0 / 0 | match | 1327.5 | 1316.25 | 1.009 | C only | n/a | n/a | 3 | 7.0 |
| `cap_1248_1d` | cap | 0 / 0 | match | 1843.54 | 912.52 | 2.02 | C and R+C | n/a | n/a | 3 | 16.8 |
| `cap_1248_2d` | cap | 0 / 0 | match | 2078.83 | 1868.66 | 1.112 | C and R+C | n/a | n/a | 4 | 13.7 |
| `cap_1248_seq` | cap | 0 / 0 | match | 1661.51 | 912.52 | 1.821 | C and R+C | n/a | n/a | 3 | 10.4 |
| `cc_2x2` | nfet | 0 / 0 | match | 108.01 | 132.6 | 0.815 | C and R+C | n/a | n/a | 3 | 20.3 |
| `cc_4x4` | nfet | 0 / 0 | match | 200.33 | 288.94 | 0.693 | C and R+C | n/a | n/a | 3 | 14.0 |
| `cc_aabb_1d` | nfet | 0 / 0 | match | 82.37 | 85.55 | 0.963 | C and R+C | n/a | n/a | 3 | 13.3 |
| `cc_abab_1d` | nfet | 0 / 0 | match | 94.97 | 89.78 | 1.058 | C and R+C | n/a | n/a | 3 | 13.2 |
| `cc_abba_1d` | nfet | 0 / 0 | match | 109.89 | 85.55 | 1.285 | C and R+C | n/a | n/a | 4 | 18.9 |
| `ccm_n_1to1` | nfet | 0 / 0 | match | 362.39 | 245.21 | 1.478 | C and R+C | n/a | n/a | 4 | 14.7 |
| `ccm_n_1to1_split` | nfet | 0 / 0 | match | 344.94 | 279.28 | 1.235 | C and R+C | n/a | n/a | 4 | 11.2 |
| `ccm_n_lv_1to2` | nfet | 0 / 0 | match | 344.61 | 206.68 | 1.667 | C and R+C | n/a | n/a | 4 | 20.3 |
| `ccm_p_lv_1to1` | pfet | 0 / 0 | match | 485.41 | 347.1 | 1.398 | C and R+C | n/a | n/a | 4 | 20.1 |
| `cm_n_1to1` | nfet | 0 / 0 | match | 183.32 | 128.0 | 1.432 | C and R+C | n/a | n/a | 3 | 13.9 |
| `cm_n_1to4` | nfet | 0 / 0 | match | 191.22 | 155.45 | 1.23 | C and R+C | n/a | n/a | 3 | 17.1 |
| `cm_n_1to4_naive` | nfet | 0 / 0 | match | 200.74 | 146.99 | 1.366 | C and R+C | n/a | n/a | 3 | 17.2 |
| `cm_p_1to2to4` | pfet | 0 / 0 | match | 352.18 | 353.66 | 0.996 | C and R+C | n/a | n/a | 3 | 16.6 |
| `dp_n_aabb` | nfet | 0 / 0 | match | 252.6 | 209.5 | 1.206 | C and R+C | n/a | n/a | 4 | 15.8 |
| `dp_n_abba` | nfet | 0 / 0 | match | 250.65 | 209.5 | 1.196 | C and R+C | n/a | n/a | 4 | 13.8 |
| `dp_n_cc2d` | nfet | 0 / 0 | match | 256.45 | 277.25 | 0.925 | C and R+C | n/a | n/a | 4 | 13.8 |
| `dp_p_abba` | pfet | 0 / 0 | match | 356.1 | 290.54 | 1.226 | C and R+C | n/a | n/a | 4 | 13.9 |
| `gr_n_double` | nfet | 0 / 0 | match | 136.11 | 130.32 | 1.044 | C and R+C | n/a | n/a | 3 | 15.3 |
| `gr_n_single` | nfet | 0 / 0 | match | 77.28 | 73.68 | 1.049 | C and R+C | n/a | n/a | 3 | 12.4 |
| `gr_p_double` | pfet | 0 / 0 | match | 133.52 | 123.94 | 1.077 | C and R+C | n/a | n/a | 3 | 11.1 |
| `res_div_1to1` | res | 0 / 0 | match | 295.53 | 263.24 | 1.123 | C and R+C | n/a | n/a | 3 | 10.9 |
| `res_ladder8_opt` | res | 0 / 0 | match | 482.49 | 356.21 | 1.355 | C and R+C | n/a | n/a | 4 | 13.7 |
| `res_ladder8_seq` | res | 0 / 0 | match | 479.61 | 356.21 | 1.346 | C and R+C | n/a | n/a | 4 | 13.8 |
| `comp_strongarm` | nfet, pfet | 0 / 0 | match | 1447.32 | 650.94 | 2.223 | C and R+C | 0/5 | 1/5 | 20 | 139.2 |
| `dac_rstring3` | nfet, pfet, res | 0 / 0 | match | 1545.76 | 1635.96 | 0.945 | C and R+C | 6/6 | 6/6 | 5 | 22.2 |
| `opamp_miller` | cap, nfet, pfet, res | 0 / 0 | match | 2801.59 | 2539.85 | 1.103 | C and R+C | 7/7 | 7/7 | 11 | 67.1 |
| `ota_5t` | nfet, pfet | 0 / 0 | match | 565.65 | 440.12 | 1.285 | C and R+C | 7/7 | 7/7 | 5 | 17.0 |
| `ota_folded` | nfet, pfet | 0 / 0 | match | 1454.46 | 1280.18 | 1.136 | C and R+C | 7/7 | 7/7 | 12 | 71.3 |
| `ota_telescopic` | nfet, pfet | 0 / 0 | match | 1196.87 | 1122.52 | 1.066 | C and R+C | 7/7 | 7/7 | 8 | 34.8 |
<!-- RESULTS:END -->

"Targets met" counts the numeric requirement targets after layout (R+C extraction where available); device-level cells have
no targets in a common numeric form, so the evaluation lists their simulated values instead.

- **All 35 imported designs are DRC-clean in both tools and LVS-clean.** 27 of them were run for the first time on 2026-11-24
  with no tuning on them; 26 finished at the first attempt. `res_ladder8_seq` was run twice: the first run exposed an engine bug
  (a resistor component with a single stripe could never pass DRC), which was fixed before the second run.
- **Review loops:** 30 designs passed every review in the first round. `cc_abba_1d` and `ota_telescopic` needed two routing rounds.
  `ota_folded` and `comp_strongarm` reached the five-round limit in the floorplan (aspect ratio, FP-05) and went on with their best
  attempt; `opamp_miller` needed four floorplan rounds.
- **Post-layout performance:** five of the six medium-hard blocks meet all their targets after layout with C and with R+C extraction,
  as the reference layouts do. **The StrongARM comparator does not: 0 of 5 targets** (37 mV offset, 4 of 6 decisions correct; the
  reference layout meets 1 of 5). Its floorplan is a single column of ten components, 14.7 x 98 um, and five routing rounds did
  not repair the long, unequal wires that follows from. The system has no way back from routing to the floorplan.
- **The 2-D capacitor array misses its requirement.** Post-layout ratio errors are about -2 % to -3 % (requirement 0.5 %, reference
  layout 0.01 %): the C0 column runs beside the common-plate column and adds about 0.8 fF to the unit capacitor. The agents did
  not see this, because device-level requirements are not parsed into numeric targets and rule RT-16 only reports there.
- **Area** is 0.69 to 1.67 times the reference for 30 designs. Five are about twice the reference or more: the comparator (2.2) and four
  arrays that the worker surrounded with a full ring of dummy units (`bjt_3x3` 2.7, `bjt_2to16_3x6` 2.2, `cap_1248_1d` 2.0,
  `cap_1248_seq` 1.8).
- **Matched-net capacitance** is not controlled yet and varies from run to run. On the op-amp inputs, two runs on the same
  floorplan gave 2.4 % and 21 % (reference 8.9 %).
- These are single runs. The tools, prompts and rule thresholds were adjusted while running the first eight designs
  (`runs/_superseded/README.md` lists every earlier run and why it was replaced); the other 27 were not used for tuning.

### Placement scores (`Test_data/layout_eval`)

`scripts/score_layout_eval.py` scores every layout with the benchmark's placement scorer (17 metrics, 0 to 100, routing ignored)
and scores the reference layout with the same code and spec. The model judgement (metric 18) is left out on both sides.
Full table: `results/layout_eval/summary.md`; per design: `results/layout_eval/<design>/eval.md`.

| Set | Designs | Mean overall, ours | Mean overall, reference | Ours higher by more than 1 | Within 1 | Ours lower by more than 1 |
|---|---|---|---|---|---|---|
| All | 35 | 80.5 | 75.9 | 18 | 9 | 8 |
| Good references | 27 | 80.4 | 79.4 | 11 | 9 | 7 |
| Deliberately weak references | 8 | 80.9 | 64.0 | 7 | 0 | 1 |

- **Read the first row with care.** Eight reference layouts are weak on purpose (AABB, ABAB, sequential, naive mirror, split
  cascode, no dummy ring): they are the low end of the benchmark's comparison pairs. The agents see the netlist only, so they draw
  the same common-centroid layout for both members of a pair and beat the weak one easily. Against the 27 good references the
  agents are level: 80.4 against 79.4.
- **Where the agents are better:** symmetry (82 against 48 on the 15 good-reference designs that have a symmetry score). The generated reference
  blocks put each matched pair on its own axis; the agents' floorplans share one axis.
- **Where they are worse:** the 8-resistor ladder (66 against 84 for `res_ladder8_opt`, and against 75 even for the sequential
  reference: the floorplan split the ladder into two components, U1 with U8 and the other six in netlist order, so the tap
  error is 1.3 um against 0.2 um), `cap_1248_2d` (36 against 48: the termination capacitor CT went into a separate component
  22 um from the array), `opamp_miller` (73 against 82), `cm_p_1to2to4` and `ccm_n_lv_1to2` (5 to 6 points).
- **What the score does not see:** the comparator scores 77 against the reference's 58, although it fails all its post-layout
  targets. The scorer ignores routing, and area has a weight of 0.5, so a 15 x 98 um column costs little.

The tool layer alone (a fixed, non-LLM policy through the same tools, `tests/regress_all.py`) builds all 35 imported designs
DRC- and LVS-clean: `results/scripted_all.json`.

## Hierarchical designs: PLLs

Three complete PLLs from `Test_data/pll_layout_opt/dataset_building/pll` (`schober2016`, `shi2007`, `williams2004`; 153 to 193
transistors, hierarchical netlists, loop-filter capacitors up to 150 pF) are laid out by a hierarchical version of the flow. One
agent team cannot lay out 150 transistors flat (the flat scripted policy gives a 186 x 443 um strip), so the work is split the
way a layout team splits it.

<!-- PLL:BEGIN -->
| Design | Devices | Magic / KLayout DRC | LVS (flat, whole PLL) | Area (um2) | W x H (um) | Device area (um2) | Block layouts (instances) | Blocks by agents | Agents' placement + default routing | Scripted fallback | Stage reviews passed (arch / floorplan / routing) | Minutes: block work summed / wall-clock of the final run |
|---|---|---|---|---|---|---|---|---|---|---|---|---|
| `pll_schober2016` | 153 | 0 / 0 | match [181, 181] | 32441.1 | 236.52 x 137.16 | 7993.3 | 6 (9) | 6 | none | none | yes/yes/yes | 146 / 14 |
| `pll_shi2007` | 193 | 0 / 0 | match [302, 302] | 90896.3 | 299.79 x 303.2 | 16016.1 | 12 (17) | 11 | none | CP | yes/yes/yes | 388 / 17 |
| `pll_williams2004` | 154 | 0 / 0 | match [229, 229] | 255966.9 | 688.12 x 371.98 | 102402.8 | 10 (12) | 8 | cp | VCO | yes/yes/yes | 267 / 14 |

- **All three PLLs are DRC-clean in Magic and KLayout and LVS-clean as whole flat designs** (netgen, the layout against the flat
  netlist plus the dummies; the device counts in the LVS column include dummies). Architecture, top floorplan and top routing
  passed their reviews in every final run, without a top-level fallback.
- **Who built the blocks:** 25 of the 28 block layouts are the agents' own from analysis to sign-off, all on their first attempt.
  `schober2016` is agent-built throughout. Three blocks are not:
  - `shi2007` charge pump (34 devices) and `williams2004` VCO (40 devices): scripted fallback. Their agents floorplanned many
    components side by side under wide capacitor arrays and could not finish the routing, also not in a routing-only retry
    with the improved auto-router.
  - `williams2004` charge pump: the agents' floorplan and placement with the default bus routing (their own routing left one
    net open).
- **Area** is 4.1, 5.7 and 2.5 times the bare device area (which counts only W x L, capacitor plates and resistor bodies). The
  same PLLs built entirely by the scripted policy with the first router (`tests/scripted_pll.py`) were 59,300 / 137,100 / 384,900 um2.
- **Time:** the block work is the sum over the attempts behind the final block layouts (blocks ran up to twelve at a time on
  seven GPUs); attempts that were thrown away while the harness was being fixed are not in it. The final runs reused finished
  blocks through `--resume`, which is why their own wall-clock is short for `shi2007` and `williams2004`. From the first agent
  run to the last result the three PLLs took about six hours of wall-clock, harness changes included.
- **Tokens:** 14 to 27 million per PLL in the block runs, under 1 million at the top level.
- **Weak points measured at sign-off (final runs):**
  - The clock pairs that should be equal at the PFD are not: REF / FB differ by 77 % in extracted capacitance on `schober2016`,
    REFI / DIV by 36 % on `williams2004`, DIV against its PFD node by 68 % on `shi2007`. Nothing equalises a pair at the top level.
  - The VCO control node of `schober2016` carries 120 fF of wiring on a 1 pF loop-filter capacitor; the loop-filter node of
    `shi2007` (VLF) is still a net between two rows, about 270 um long.
  - UP / DN are within 15.5 % (`schober2016`) and 2.7 % (`williams2004`).

### Routing optimisation (second pass)

The first PLL layouts had long wires: every net between blocks climbed to a channel above the tallest block of its row, nets
between rows went through a spine at the far right, and inside a block every net ran out to the side channel. Three changes:

1. **Between blocks, over the blocks.** A net whose blocks stand in one row is one met5 wire across them, at a height all its
   pin columns cover (via stack met3 - via3 - met4 - via4 - met5 at each column). met5 is the only layer free above the MIM
   capacitors. Supplies and nets with blocks in several rows get such a wire per row. Wires may cross capacitors, resistors and
   unmatched devices; they never cross matched devices (pairs, mirrors: rule TR-09, hard), and a clock never crosses a component
   that carries a sensitive net.
2. **Between rows, directly.** Neighbouring rows share one trunk in the channel between them (columns come up from below and
   down from above; a dogleg when two meet at the same x). Rows that are not neighbours are joined by a riser at the nearest
   free place. Rows are shifted sideways so connected pins stand above each other. The spine remains only as the last resort.
3. **Inside a block, near the devices.** `auto_route` puts a net's column where its own tracks are (between components, over
   resistors and unmatched devices) instead of always in the side channel. Columns stay out of matched devices and, in the
   final code, out of capacitor arrays: among the plates a met3 column ran into wide-metal and via spacing rules (found by the
   regression after the PLL runs; the re-routed blocks in the results were each checked by real DRC before being adopted). The finished blocks were re-routed this way by the
   harness with each agent team's net order (`scripts/reroute_blocks.py`); a new routing was adopted only when it was complete,
   DRC and LVS clean, and shorter (23 of 26 reused block layouts; 3 kept their old routing).

The agents then redid the top floorplan and top routing. New floorplan rules keep them from undoing the gain: outline aspect
0.5 to 2.0 and utilization at least 0.45 are hard, and the final arrangement must be within 10 % of the shortest estimated wire
among at least three tried (TF-07). The first attempt without them put all 17 blocks of `shi2007` in one 590 um row.

| PLL | Wire between blocks (um) | Wire inside blocks (um) | Area (um2) | Extracted C of some nets, before -> after (fF) |
|---|---|---|---|---|
| `schober2016` | 4,828 -> 2,158 | 5,874 -> 4,106 | 34,648 -> 32,441 | UP 82 -> 26, DN 76 -> 22, CKV 55 -> 34, VC 106 -> 120 |
| `shi2007` | 8,735 -> 3,869 | 18,166 -> 14,395 | 102,034 -> 90,896 | CLK 62 -> 18, DIV 88 -> 51, VBP 106 -> 63, VLF 398 -> 401 |
| `williams2004` | 13,886 -> 4,214 | 15,683 -> 10,887 | 300,957 -> 255,967 | DIV 137 -> 17, CK 171 -> 68, UPB 163 -> 47, VC 7,967 -> 7,945 |

All three are DRC clean in both tools and LVS clean after the change, and `tests/regress_all.py` still builds the 35 earlier
designs clean. What did not improve: the sensitive loop-filter nodes (their capacitance is the capacitor array itself and the
block positions), the matched clock pairs, and the empty area beside the large capacitor arrays (rows of very different
height). `tests/top_route_compare.py <run>` routes one finished run with the old and the new scheme side by side.

<!-- PLL:END -->

Per-design detail (blocks, attempts, rows, track order, extracted capacitance): `results/PLL.md`. Layouts: `results/layouts/pll_*.png`, `.gds`.

### Compact floorplans (third pass): stacks, fitted channels, a packing tool

The rows-only floorplan left about half of every PLL outline empty: a row is as high as its tallest block, and a loop-filter
capacitor array is ten times as high as a flip-flop. Measured on the three `gpt-6.2-sol` layouts, block area was 50-53 % of the
outline and the channels took another 14-16 % of the height.

| | Area before -> after (um2) | Block area / outline | Wire between blocks (um) |
|---|---|---|---|
| `schober2016` | 26,762 -> 16,984 (63 %) | 0.53 -> 0.84 | 1,425 -> 853 |
| `shi2007` | 64,343 -> 44,317 (69 %) | 0.51 -> 0.75 | 4,135 -> 2,985 |
| `williams2004` | 287,723 -> 161,436 (56 %) | 0.50 -> 0.89 | 2,551 -> 2,727 |

Same blocks before and after (the finished block layouts of the first `gpt-6.2-sol` runs were reused with `--resume`); only the top
floorplan and top routing were redone by the agents. All three are DRC-clean in Magic and KLayout and LVS-clean. One run per design.
Numbers and both sets of rows: `results/pll_compact_floorplan_before_after.json`; earlier pictures:
`results/layouts/gpt-6.2-sol/before_compact_floorplan/`.

What changed:

- **Stacks** (`ola/assemble.py`). A row holds columns; a column is one block or a stack of sub-rows. Low blocks fill the height of a
  tall block beside them. In tool calls and reports a stack is one string, sub-rows bottom to top: `[["DIV1 DIV2 / PFD CP", "LF"]]`.
- **Router for stacks.** Short connections first: (1) a met5 wire over the blocks for the pins of one sub-row and near neighbours,
  (2) sub-rows of one stack joined through the small channel between them, (3) a met5 wire from a sub-row to the tall block beside
  it, (4) channels between rows and risers. The channels to use are chosen like a spanning tree (cheapest connection first); a
  connection that cannot be drawn is left out of the next plan.
- **Channels as high as their tracks.** `Top.fit` routes an arrangement once with a track for every net, then shrinks each channel
  to the nets that used it (plus one spare track) and routes again. This alone took 6-12 % off the area of the old row floorplans.
  A net that later needs a track it did not use in the trial may take a free spare.
- **Every arrangement is measured, not estimated.** `arrange_blocks` runs that trial route: the agent gets the real outline, the
  routed wire length, the nets that could not be routed, and a list of the largest empty areas with their cause.
- **`pack_blocks(order)`.** The agent decides the ORDER of the blocks (signal flow, sensitive neighbours, noisy blocks at one end);
  the engine folds them into rows and stacks, tries the best two, and leaves the smallest routable one in place. Some proposals
  keep the order strictly, others sort the low blocks of a stack by height (denser) and keep the order only inside a sub-row.
- **Rules.** TF-03 utilization >= 0.60 (was 0.45), hard (since 2026-11-29 also met by blocks + fitted routing channels >= 0.80). TF-08 (new, hard): the trial route connects every net. TF-07: at least
  three arrangements tried; the final one within 10 % of the smallest area and within 25 % of the shortest wire among the compact ones.
- The engine caches placed component geometry (top routing of the largest PLL: 38 s -> 13 s per pass).

What it did not fix, or made worse:

- **Matched pairs got less equal in places.** REF / FB on `schober2016`: 4.6 % -> 22.8 % difference in extracted capacitance;
  REFI / DIV on `shi2007`: 21.6 % -> 55.4 %; UP / DN on `williams2004`: 3.5 % -> 15.8 %. Others improved (the VCO phases on
  `shi2007`: 12-18 % -> about 2 %). The packer does not know about pairs, and rule TR-07 is only a warning.
- **`williams2004` wire went up 7 %** while its area went down 44 %.
- **Empty area inside blocks is untouched.** Component boxes fill 39-91 % of a block outline; straps above and below a block and
  the columns at its sides are part of it. The loop-filter block of `schober2016` has empty area beside its small capacitor.
- **Block area is the limit now.** See the Qwen3.5-9B table below: its blocks are larger than those of `gpt-6.2-sol`, so the same
  floorplan flow ends at a larger outline.

**Qwen3.5-9B with the same flow** (its own finished blocks reused with `--resume --block-attempts 0`, one server; top floorplan and
top routing by the agents; all three DRC-clean in Magic and KLayout and LVS-clean; reviews passed in the first round):

| | Area before -> after (um2) | Block area / outline | Wire between blocks (um) | Sum of block areas, Qwen / GPT (um2) |
|---|---|---|---|---|
| `schober2016` | 32,441 -> 19,515 (60 %) | 0.50 -> 0.82 | 2,158 -> 700 | 16,072 / 14,224 |
| `shi2007` | 90,896 -> 82,070 (90 %) | 0.66 -> 0.73 | 3,869 -> 3,509 | 59,769 / 33,026 |
| `williams2004` | 255,967 -> 192,550 (75 %) | 0.67 -> 0.89 | 4,214 -> 2,373 | 171,662 / 142,893 |

- The final floorplan of each Qwen run is one of the engine's `pack_blocks` proposals for the order the agent gave; the
  arrangements the agent wrote itself were larger (for example 24,239-29,054 um2 against 19,647 on `schober2016`), and it went
  back to the packed one. With `gpt-6.2-sol` the agent's own edits improved on the proposals slightly.
- First attempt: Qwen wrote a stack as a malformed JSON text and repeated the failing call 15 times. A stack is therefore written
  as one string now (`"DIV1 DIV2 / PFD CP"`); the object form is still accepted, and a text that is not valid JSON gets an
  error that says so. That run is kept in `runs/_superseded/qwen_pack_stopped/`.
- `shi2007` gains little because Qwen's blocks there are 1.8 times the area of the `gpt-6.2-sol` blocks; the top level cannot
  recover that. Its `CP` block is still the scripted fallback, and on `williams2004` `cp` and `VCO` are fallbacks as before.
- Matched pairs: REF / FB on `schober2016` 77 % -> 57 %; REFI / DIV on `shi2007` 76 % -> 57 %; UP / DN on `shi2007` 2.4 % -> 21.6 %;
  REFI / DIV on `williams2004` 36 % -> 51 %. Numbers: `results/pll_compact_floorplan_before_after_qwen.json`; earlier pictures:
  `results/layouts/before_compact_floorplan/`.

```bash
$OLA_PY run_pll.py pll_schober2016 --provider openai --model gpt-6.2-sol --resume runs/pll_schober2016/<run with the blocks>
$OLA_PY tests/top_pack_test.py  runs/pll_schober2016/<run>     # packer + fitted channels + sign-off, no model
$OLA_PY tests/top_tools_test.py runs/pll_schober2016/<run>     # the agent's floorplan and routing tools, no model
```

### Rectilinear outlines (fourth pass): blocks nested in the free areas of others

Until here a block was its bounding box. A loop filter is not a box: a capacitor array with a resistor and a small capacitor beside
it leaves an empty corner, and a block built by the scripted fallback leaves much more. Measured with 2 um clearance, the free
rectangles inside block boxes were up to 20 x 27 um on the `gpt-6.2-sol` layouts and up to 42 x 89 um on the Qwen3.5-9B layouts
(the scripted `CP` of `shi2007`), 5 to 15 % of an outline.

| | `gpt-6.2-sol`: area (um2), wire between blocks (um), nested | Qwen3.5-9B: area (um2), wire between blocks (um), nested |
|---|---|---|
| `schober2016` | 16,984 -> 15,880 (94 %); 853 -> 862; `LF(CP)` | 19,515 -> 19,367 (99 %); 700 -> 636; none |
| `shi2007` | 44,317 -> 43,918 (99 %); 2,985 -> 2,978; none | 82,070 -> 70,283 (86 %); 3,509 -> 3,251; `CP(F4_PFD VCO_CCO_OPA)` |
| `williams2004` | 161,436 -> 150,898 (93 %); 2,727 -> 2,959; `LF(CP VCO_S3)` | 192,550 -> 192,393 (100 %); 2,373 -> 2,216; `LF(CP DV_F1 DV_F2 DV_F3 DV_T2)` |

Before = the compact floorplans of the pass above; same blocks (`--resume`), top floorplan and top routing by the agents. All six
are DRC-clean in Magic and KLayout and LVS-clean. One run per design and model. Numbers: `results/pll_rectilinear_before_after_*.json`;
pictures before: `results/layouts/before_rectilinear/` and `results/layouts/gpt-6.2-sol/before_rectilinear/`.

What changed (`ola/assemble.py`):

- **The real outline of a block.** `free_areas` rasterises every component, wire and via of a finished block (0.5 um grid, 2 um
  clearance) and returns the largest empty rectangles inside its box. `get_blocks` shows them as `free_areas_inside_um`.
- **Nesting.** `"LF(CP DIV3)"` in a row places CP and DIV3 in free areas inside the box of LF (best fit, lower-left corner; what is
  left of a rectangle stays free for the next block). `pack_blocks` proposes nestings itself (blocks that share nets with the host
  first), one proposal without nesting and up to three with, until one routes. A block that does not fit is refused with the sizes.
- **Routing of nested blocks.** A nested block is a lane of its own. It is joined by a wire over the blocks where its pins share a
  height with others; through the channels of its host where nothing of the host is in the way; else by a riser link: a met3 riser
  at the nearest free place and a short met4 (or met5) wire from each pin column to it.
- **met4 wires over the blocks.** A net between pins that share a height range now first tries a thin met4 wire where met4 is free
  all the way (not over capacitors, never over matched devices), and met5 only then. met5 has room for one wire per 3.2 um; met4
  for four. Without any nesting this shortened the wires on the same floorplans (`shi2007` on `gpt-6.2-sol`: 3,014 -> 2,581 um
  in the model-free test).
- **The channel planner chains risers** through a channel in between (two stacks on either side of a tall block), and a roomy
  row channel has a track for every net of its two rows.
- **Rules.** TF-09 (soft): free areas above 150 um2 inside block boxes in which a block would fit are reported. TF-07 is now hard:
  among the arrangements within 10 % of the smallest area, the final one must be within 25 % of the shortest routed wire.
  A resumed run starts with the floorplan of the earlier run as its first candidate.

What it showed:

- **The gain is small where the blocks are good.** On the `gpt-6.2-sol` blocks the free corners are small: 6-7 % on two designs,
  nothing on `shi2007` (no nested arrangement could be routed there; the agent kept the plain one). The large gain (14 %) is on
  Qwen's `shi2007`, whose `CP` block is the scripted fallback with two large empty areas.
- **Nesting costs wire.** A nested block often needs riser links. First Qwen run of `schober2016`: three dividers nested in LF,
  area -6 %, wire 700 -> 1,725 um, accepted because TF-07 was a warning. With TF-07 hard and the earlier floorplan as a
  candidate, the same model kept the earlier floorplan (area -1 %, wire -9 % from the met4 wires). The `gpt-6.2-sol` runs were
  made before that change; they satisfy the hard rule as measured (`williams2004`: area -7 %, wire +8 %).
- **Qwen nests without gain on `williams2004`:** five blocks inside LF, same area, because LF is not the tall block of its row.
- **Top routing review of `shi2007` on `gpt-6.2-sol` did not pass** in three rounds (the layout is clean; the reviewer kept
  failing soft points).
- **Matched pairs, examples:** REF / FB on `schober2016` (`gpt-6.2-sol`) 22.8 % -> 2.0 % (the agent equalised it by hand);
  REFI / DIV on `williams2004` (`gpt-6.2-sol`) 3.6 % -> 23.0 %; DIV / PFD_XD on Qwen's `shi2007` 45.6 % -> 73.0 %.
- **Not done:** reshaping a block itself. The empty corner of a loop filter exists because its team placed the small parts beside
  the array and its pin columns at the far side; a block team that is told the outline it should fill (top-down floorplan first)
  would remove the cause. Here the top level only works around it.

### Skills and refinement loops (fifth pass)

Three things the agents did not know well enough, and one thing the flow could not do:

1. **Passive devices are the flexible pieces.** A resistor chain or a capacitor array has a fixed value but no fixed outline, and
   unless it is matched it does not care where it stands.
2. **Placement follows the datapath**, so no net has to cross the layout.
3. **Matching is the devices AND the nets.** A common-centroid pair with unequal wires is not matched.
4. **A stage that passes is not yet good.** There was no way to spend more effort on a stage to make it better.

**Skills** (`skills/`, loaded into the worker and reviewer prompts of the stages they belong to, next to the principles):

| File | What it teaches | Stages |
|---|---|---|
| `passive_shapes.md` | what the rules fix for MIM capacitors and poly resistors and what stays free (rows, dummies, rows of unequal length); how to choose a shape that fills a gap | floorplan, placement, top floorplan |
| `datapath.md` | order components (blocks) along the signal; look at the nets with the largest spread; never trade a short net for a little area | floorplan, routing, top floorplan, top routing |
| `matching.md` | matched devices and matched NETS: same pattern, same layers, same vias, same neighbours, equal length, then compare extracted capacitance | all |
| `refinement.md` | how to use a refinement round: largest loss first, one change, measure, keep or undo | refinement rounds |

- The rule table in `passive_shapes.md` and `skills/passive_rules.json` are EXTRACTED, not typed: `scripts/extract_skills.py` reads the
  capm.* and rpm.* rules from the PDK rule table and the constants of the array generators (unit pitch, plate enclosure, ring gap)
  and derives the size formulas of an array.
- New tools that make the skills usable:
  - `shape_options(component, target_w, target_h)`: every shape a component can take with its real size (rows, dummies, rectangle or
    rows of unequal length), sorted by fit to a target; each with the `make_array` call that applies it.
  - `make_array(..., uneven=true)`: an unmatched capacitor array in rows of unequal length (8 units as 3 + 3 + 2: an L-shaped
    array) instead of padding a grid with dummies. The engine draws it (the met4 mesh follows the rows) and it is DRC / LVS clean;
    the corner it leaves counts as free area for nesting at the top level.
  - `flow_order`: the components in datapath order with the nets between neighbours.
  - `get_cost`: one number per stage with its parts and the largest losses, each with a way to reduce it.
  - `match_length` is now also available in top routing, and the two nets of a matched pair are routed one right after the other.
  - `match_capacitance(net_a, net_b)` (block routing and top routing): equal length is not equal capacitance. It lengthens a met3
    wire of the lighter net in two steps, measuring the fF per um after the first, until the EXTRACTED capacitances agree
    (model-free test: INN / INP of `opamp_miller` 3.5 % -> 1.5 %, still DRC / LVS clean). It refuses a pair that is more than
    35 % apart: such a pair was routed two different ways and has to be routed again.
  - Rule TR-11 (top routing, soft): extracted capacitance difference of each matched pair <= 10 %. Until now the top level
    compared only lengths, and extracted capacitance only at sign-off.
- Rule FP-12 is measured now: unmatched resistor / capacitor components that carry dummy units are reported. FP-10 reports the nets
  with the largest spread.

**Refinement loops** (`ola/refine.py`, `Run.refine`, `PllRun._refine`). After a stage passes its review loop it can get refinement
rounds. A round: the worker sees the cost, its parts and the largest losses; it changes the layout; the harness measures again and
KEEPS the round only if no hard rule fails and the cost fell by 0.5 % or more, otherwise it restores the snapshot from before the
round. No reviewer is called in a refinement round: the measured cost decides.

| Stage | Cost (lower is better) |
|---|---|
| floorplan | area with routing channel / start + 0.5 x estimated wire / start |
| placement (per component) | 2 x centroid offset (um) + 0.5 x bowl + 2 x unfilled share of the box + 0.5 x soft warnings |
| routing | wire / start + 0.06 x (matched-pair length difference % + extracted-capacitance difference %) + 0.1 x soft warnings |
| top floorplan | outline area / start + 0.5 x routed wire of the trial / start |
| top routing | wire between blocks / start + 0.03 x (matched-pair length difference % + extracted-capacitance difference %) + 0.1 x soft warnings |

```bash
$OLA_PY run.py opamp_miller --refine floorplan=2,placement=1,routing=2       # budgets per stage; "--refine 2" = two rounds everywhere
$OLA_PY run_pll.py pll_schober2016 --refine floorplan=1,placement=1,routing=1,top_floorplan=1,top_routing=2 [--refine-steps 20] [--refine-patience 1]
$OLA_PY scripts/extract_skills.py                                            # rebuild the passive rule table from the PDK rules
$OLA_PY tests/skills_tools_test.py                                           # skills in the prompts, shapes, L-shaped array DRC / LVS, costs
$OLA_PY tests/refine_loop_test.py                                            # keep / put back logic with a scripted worker
```

Default budgets are 0 (the flow is as before); the block budgets of `run_pll.py` are handed on to every block team.

**Measured, `gpt-6.2-sol`, one run each** (26 Nov 2026):

| | Without refinement | With refinement |
|---|---|---|
| `opamp_miller`: floorplan area (um2) / utilization | 2,372 / 0.63 | 1,900 / 0.76 |
| `opamp_miller`: floorplan refinement, area incl. channel | - | 2,767 -> 2,355 (2 rounds, both kept) |
| `opamp_miller`: routing refinement | - | wire 911 -> 878 um; matched-pair C difference 1.99 % -> 0.06 % (2 rounds, both kept) |
| `opamp_miller`: wall-clock / tokens | 740 s / 2.7 M | 1,515 s / 3.5 M |

**Measured, Qwen3.5-9B, `opamp_miller`, one run each** (the earlier run of 24 Nov without skills; the new one with skills and
`--refine floorplan=2,placement=1,routing=2`):

| | Earlier | Skills + refinement |
|---|---|---|
| Sign-off | clean | clean |
| Floorplan area (um2) / utilization | 2,366 / 0.63 | 2,026 / 0.74 |
| Estimated wire (um) / routed wire (um) | 170 / 1,899 | 145 / 1,408 |
| Compensation resistor | 2 stripes + 2 dummies | 2 stripes, no dummies |
| INN / INP extracted C difference | 21.1 % | 18.4 % |
| Wall-clock / tokens | 928 s / 1.1 M | 3,886 s / 7.5 M |

- The gain on Qwen comes from the skills and the new tools in the main loop (it called `shape_options` 7 times and `flow_order`
  5 times), not from refinement: its floorplan refinement round ran out of steps in the middle of a change (five hard rules
  failing) and its routing refinement round brought INN / INP from 18.4 % to 3.3 % and shortened the wire but left metal over
  matched devices (RT-06, hard). Both were put back, as they must be. One placement round was kept (the tail / load array:
  4.14 -> 1.68). Stubs of `match_length` and `match_capacitance` now avoid matched devices by themselves.
- It cost four times the wall-clock and almost seven times the tokens: Qwen made 92 `arrange` calls in the floorplan stage.

**Qwen3.5-9B, `pll_schober2016` from scratch** with skills and `--refine floorplan=1,placement=1,routing=1` for the blocks
(`runs/pll_schober2016/20261126_002640`, four servers):

- All 6 block layouts were built by their agent teams (the VCO on the second attempt), as in the earlier Qwen run. Block
  stage: 81 minutes wall-clock, 220 minutes of block work summed (earlier: 146 minutes summed, over several resumed runs).
- Sum of block areas: 16,076 -> 16,742 um2 (+4 %). The VCO (2,292 -> 1,589 um2) and the charge pump (630 -> 404 um2) are
  smaller; the loop filter is larger (122 x 96 -> 94 x 140 um): the team put the small capacitor and the resistor above the
  array this time.
- The agents used the new tools: `shape_options` 55 times, `flow_order` 13, `get_cost` 59.
- Top level with the final code (`20261126_014940`, blocks reused, `--refine top_floorplan=1,top_routing=2`): clean; floorplan and
  routing reviews passed in the first round. Against the earlier Qwen result: area 19,367 -> 19,782 um2 (+2 %, the blocks are
  4 % larger), wire between blocks 636 -> 654 um. Matched pairs, extracted capacitance difference: UP / DN 27.4 % -> 2.2 %
  (`match_length` at the top level), A0 / B0 18.1 % -> 10.2 %, REF / FB 61.2 % -> 53.6 %. REF / FB stays far apart: the two nets
  are routed differently (37 um against 116 um) and both matching tools refuse such a pair; it has to be routed again, which
  the agent did not do. Both top-level refinement rounds were put back (the floorplan one broke TF-07, the routing one raised
  the cost).
- **Refinement mostly did not hold on Qwen.** Block floorplan: 1 round of 6 kept; three broke a hard rule or ran out of steps
  in the middle of a change and were put back, two did not lower the cost. Block routing: 2 of 5 kept; three left a net open or a pin without its column
  and were put back. Placement: no gain (most components start at cost 0). The keep / put-back check is what makes these
  rounds safe to try, but on this model they cost time for little.

Both `gpt-6.2-sol` `opamp_miller` runs have the skills in their prompts; they differ in the refinement budget only, and they are two separate
runs with different floorplans, so their final numbers are not a controlled comparison (routed wire: 776 um without, 878 um with).

`pll_schober2016` on `gpt-6.2-sol`, three results:
A = the earlier result (`20261125_230829`);
B = from scratch with skills and `--refine floorplan=1,placement=1,routing=1,top_floorplan=1,top_routing=2` (`20261126_002257`);
C = the blocks of B, top level again with `--refine top_floorplan=2,top_routing=3` after the cost was changed to count extracted
capacitance (`20261126_011424`).

| | A: earlier | B: skills + refinement | C: top level again, capacitance in the cost |
|---|---|---|---|
| Sign-off | clean | clean; 6 of 6 blocks by agents, first attempt | clean |
| Area (um2) | 15,880 | 16,336 | 16,336 |
| Wire between blocks (um) | 862 | 689 | 1,149 |
| UP / DN: extracted C difference | 8.7 % | 1.1 % | 1.2 % |
| A0 / B0: extracted C difference | 9.4 % | 1.1 % | 1.1 % |
| REF / FB: extracted C difference | 2.0 % | 20.0 % | 6.7 % |
| Wall-clock / input tokens | 759 s / 7.3 M (first full run) | 1,009 s / 11.0 M | 515 s / 2.3 M (top level only) |

- **B, refinement rounds kept:** block floorplan 6 of 6 (cost -1 % to -10 %), block routing 6 of 6, top floorplan 1 of 1,
  top routing 2 of 2 (wire 790 -> 689 um, matched-pair length difference 8.7 % -> 0 %).
- **B, placement refinement brought nothing:** of 20 component rounds, 18 started with a cost of 0 (nothing to gain) and the
  other 2 found no gain. In that run a zero-cost round was still run and wrongly recorded as kept; such rounds are skipped now.
  On `opamp_miller` one of six components gained (the bias mirror: 3.29 -> 2.80).
- **B left REF / FB 20 % apart** although their wires between blocks were equally long: the cost saw only length. A first
  repeat of the top level showed the flaw in the cost: the agent trimmed REF with `match_capacitance` (46 % -> 14 %), the cost
  went UP because the trimmed nets were no longer equally long, and the agent undid it
  (`runs/_superseded/skills_dev/..._cost_bug_20261126_005912`). Since then length counts only for pairs whose capacitance has
  not been extracted, and the length rules (RT-05, TR-07) accept a pair whose extracted capacitance agrees.
- **C keeps the trim:** REF / FB 20.0 % -> 6.7 % (three refinement rounds kept, the last one the capacitance trim).
  **But its wire is 67 % longer than B's** (1,149 against 689 um): the worker's own routing in the review loop of that run was
  already 1,104 um before refinement began, and refinement measures against its own starting point. One run each; the
  spread between two runs of the same stage is larger than what a refinement round gains in wire.
- **Area did not improve** against A: the floorplan agents of B and C nested nothing (rule TF-09 warns), and B's blocks add up
  to 2 % more area.
- **The loop filter still has an empty corner** (two free areas of 25 x 33 um). Its small capacitor is one unit and its resistor
  three stripes: no shape of those fills a 95 um column beside the array. Reshaping helps where a passive has many units.
- `match_length` failed at the top level in B and C ("KeyError: 'met5'" / "'via4'": the routing metrics did not know the two
  top-level layers). Fixed afterwards and checked on the layout of C; the agents of B and C worked without it.

### Post-route simulation, and passive arrays split from their small parts (sixth pass)

Two questions about the `gpt-6.2-sol` layout of `pll_schober2016` (`runs/pll_schober2016/20261126_011424`, 16,336 um2): why does it
look wasteful, and what does the layout do to the circuit? The second one had never been measured for a PLL.

**Why that layout was wasteful.**

| Where the outline went (16,474 um2 at the floorplan stage) | um2 | Share |
|---|---|---|
| The 9-unit loop-filter capacitor (its box) | 8,654 | 53 % |
| The boxes of all other blocks, and of the small capacitor and the resistor | 3,487 | 21 % |
| Two empty pockets of 25 x 33 um inside the loop-filter box | 1,650 | 10 % |
| Three routing channels between the sub-rows | 1,112 | 7 % |
| Above the stack (it is 14 um lower than the capacitor) | 639 | 4 % |
| Spacing between blocks and components, sub-rows of unequal width | 932 | 6 % |

1. **The loop filter was one block: a 91 x 95 um capacitor array, a 24 x 25 um capacitor and a resistor.** The array sets the height
   of the box, the two small parts cannot fill the column beside it, and in that run the block team put the small capacitor at
   mid-height, which cut the free column into two pockets. Nesting other blocks there was tried four times by the floorplan agent
   and rejected each time: the stack beside the loop filter is as wide as its widest sub-row, so taking one block out of it did not
   make the outline narrower (between 0.04 % smaller and 3.5 % larger), and the wires got 16 to 89 % longer.
2. **The reported utilization hid it.** 0.881 is block boxes over outline, and the loop-filter box counted as full. The share of the
   outline that is really occupied was 0.785; the summary now shows that number.

**The fix: a dominant passive array is a block of its own** (rule HA-07, hard; `hier.split_dominant`, tool
`split_block(name, devices=[...])`). A block in which one capacitor or resistor array is at least 60 % of the estimated area (and
at least 2,000 um2) is cut in two at the architecture stage: the array, and the rest. The array is then a full rectangle with no
pocket, and the small parts are a small block that the floorplan places like any other. The default partition does it by itself
(`LF_CZ` + `LF_S` here; `LF_C2` + `LF_S` on `shi2007`; `LF_C1` + `LF_S` and `GM_C3` + `GM_OTA` on `williams2004`), the rule keeps
the architecture agent from merging them again. The scripted fallback no longer puts dummies around an unmatched capacitor and
places a block of passives side by side when that box is smaller.

**The post-route stage** (`ola/pllsim.py`, `PllRun.post_route`, on by default):

1. Parasitic extraction of the finished PLL: capacitance (Magic `ext2spice`, `signoff/extracted_pex.spice`) and resistance +
   capacitance (`extresist`, `signoff/extracted_rc.spice`).
2. The same ngspice bench on the schematic and on the extracted netlists. Open loop: supplies and bias sources as the design's
   `testbench.json` says, the reference input low, every control pin held by an ideal source at its lock voltage, and at lock
   -/+ a step for the tuning slope. Everything is measured on pins, so one deck serves all netlists: output frequency, tuning
   slope, divider ratio (when the divider output is a pin), supply power. One C-only pass takes 1 to 4 minutes; the R+C netlist is
   run at the lock point only by default (`--postsim-rc full` for the whole bench, `off` to skip it).
3. Rules PS-01 (output frequency within 20 % of the schematic), PS-02 (the dividers divide by the same ratio), PS-03 (power within
   25 %), all soft, with the switching nets that carry the most wire capacitance and the block each lies in.

Where the agents see it:

- `check_rules` of the top-routing stage runs a short version (lock point only, cached per layout) once the layout has no hard
  failure, so PS-01 is part of what the worker and the reviewer read; `simulate` gives the whole result on request.
- Block level: there is no bench for a single block, so the cause is measured instead. Rule RT-18 (soft) compares, on the extracted
  block, the wire capacitance of every clock / signal net with the capacitance of its own devices, and the total over these nets
  is part of the routing refinement cost with the same weight as wire length.
- Skill `skills/parasitics.md` (all stages): which nets matter, that placement decides most of it, and to lay out a ring or a
  divider stage by stage instead of collecting all N devices in one component and all P devices in another.

`designs/pll_<name>/testbench.json` is written by `scripts/import_pll_tb.py` from the PLL dataset (operating point, simulated
lock voltages, the ideal bias sources of its testbenches). It says how the circuit is operated, nothing about a layout. Check of
the bench on the schematics: 346.9 MHz and 575 MHz/V for `shi2007` (dataset 350 MHz, 579 MHz/V), 272.8 MHz, -690 and -15.5 MHz/V
for `williams2004` (270 MHz, -681, -15.3), 1,442 MHz for `schober2016` (design frequency 1,350 MHz: our flat schematic has no
drain / source areas, the dataset's has).

**What the post-route simulation shows for the layouts made so far** (`scripts/pll_postsim.py <run>` adds the stage to a finished
run; output frequency at the lock control voltage, change against the schematic):

| Design | Schematic | `gpt-6.2-sol`: extracted C | extracted R+C | Qwen3.5-9B: extracted C | extracted R+C |
|---|---|---|---|---|---|
| `pll_schober2016` | 1,442.1 MHz | 559.5 MHz (-61.2 %) | 512.8 MHz (-64.4 %) | 456.9 MHz (-68.3 %) | 425.7 MHz (-70.5 %) |
| `pll_shi2007` | 346.9 MHz | 111.7 MHz (-67.8 %) | 108.0 MHz (-68.9 %) | 287.9 MHz (-17.0 %) | no oscillation seen in the short R+C run |
| `pll_williams2004` | 272.8 MHz | 225.7 MHz (-17.3 %) | 190.3 MHz (-30.2 %) | 90.7 MHz (-66.8 %) | 62.2 MHz (-77.2 %) |

- **Every layout is DRC and LVS clean, and four of the six oscillate at 32 to 39 % of the schematic's frequency** (extracted C).
  The dividers still divide by 24 where that can be measured, and the power changes by 13 % at most.
- **The loss follows the wire capacitance on the ring nodes.** `schober2016`: 13 to 21 fF of wire on each ring node of
  minimum-size inverters. `shi2007` on GPT: the three ring stages are three blocks, so the ring nets are wires between blocks
  (41 to 63 fF each); on Qwen no ring net is among the seven heaviest nets. `williams2004`: 74 to 91 fF per ring node on GPT
  against 162 to 175 fF on Qwen.
- **The short R+C run of Qwen's `shi2007` layout shows no oscillation** (C only: 287.9 MHz). Whether that is the layout or the
  short run has not been looked into.
- Area was the only number the earlier passes looked at. By this measure the layouts that looked "ok" are not better than the one
  that looked bad.

**Runs on `gpt-6.2-sol`, `pll_schober2016`** (DRC 0 / 0 and LVS match in all; one run each):

| | Before (`011424`) | Same blocks, loop filter split (`065851`) | Everything again from scratch (`064208`) |
|---|---|---|---|
| Area, um2 | 16,336 | 15,494 (-5.2 %) | 16,658 (+2.0 %) |
| W x H, um | 171.5 x 95.3 | 163.7 x 94.7 | 109.6 x 152.1 |
| Share of the outline really occupied | 0.785 | 0.814 | 0.747 |
| Wire between blocks, um | 1,149 | 755 | 690 |
| Output frequency after layout (extracted C) | 559.5 MHz (-61.2 %) | 556.6 MHz (-61.4 %) | 613.5 MHz (-57.5 %) |
| The same with R+C | 512.8 MHz (-64.4 %) | 510.9 MHz (-64.6 %) | 559.7 MHz (-61.2 %) |
| Wire capacitance on the switching nets of the VCO block | 201 fF | 201 fF (same block) | 137 fF |
| UP / DN, A0 / B0, REF / FB: extracted C difference | 1.2 %, 1.1 %, 6.7 % | 1.2 %, 0.9 %, 55.0 % | 13.3 %, 17.4 %, 33.7 % |
| Wall-clock / input tokens | 515 s / 2.3 M (top level only) | 986 s / 2.8 M (two new blocks + top level) | 1,588 s / 14.2 M |

- **Same blocks, split loop filter: 5.2 % smaller, wires a third shorter than the run it started from, no pocket.** `--resume <run> --repartition` ran the
  architecture stage again and reused the five block layouts that did not change. The offline test without a model
  (`tests/split_passive_test.py`) had given 15,523 um2 for the same blocks.
- **From scratch the area did not fall.** Every block was drawn again and came out differently (the VCO 26 x 47 um instead of
  36 x 32), and the floorplan agent put the stack above the capacitor, 16 um wider than it. The spread between two runs of the
  same design (about 5 % in area) is as large as what the split gains.
- **REF / FB got worse in both new runs** (6.7 % -> 55 % and 34 %). REF touches one block only, so its wire is a pin column; FB runs
  from the last divider to the PFD. The matching tools refuse a pair that far apart, and neither run rerouted it. Rule TR-11
  reports it; it stays open.
- **The post-layout frequency moved from -61 % to -57 % in the from-scratch run**, where the VCO block was built with RT-18 in its
  rule check and its cost (137 fF of wire on its switching nets against 201). A separate rerun of the VCO block alone with the
  stage-by-stage skill (`scripts/run_block.py`, `runs/_blocks/pll_schober2016__F1_VCO/20261126_065742`) gave 136 fF, in a block
  that is 40 % larger (1,587 against 1,130 um2). PS-01 still warns in every run: 20 % is far away.
- **Cost of the stage:** the simulation inside the top-routing rule check ran on 9 layout versions in the from-scratch run and on
  4 in the same-blocks run (about half a minute each for this design, up to a few minutes for the larger PLLs); the R+C lock
  point at sign-off took 95 s.
  `--no-postsim-in-rules` keeps only the pass at the end.

What it does not do:

- **The bench is open loop.** Lock, reference spur, static phase offset, loop bandwidth and noise are not simulated: a closed-loop
  transient of the extracted PLL takes hours in ngspice. Frequency, tuning slope, divider ratio and power are what a layout
  changes first, and what a few minutes can measure.
- **No way back from the top level into a block.** PS-01 names the nets, and most of them lie inside one block (the VCO); the
  top-level agents cannot change them. RT-18 and its cost term work on the cause inside the block run, without a simulation.
- **The remaining white space is routing channels and unequal sub-rows** (about 2,600 um2 of the 15,559 um2 floorplan of the
  same-blocks run: 1,464 channels, 526 above the stack, 620 in sub-rows of unequal width). Every net
  between two sub-rows takes a track in the channel between them, the supplies included.
- **The 20 % limit of PS-01, the 60 % share of HA-07 and the device-capacitance estimate of RT-18 are mine**, like the other
  thresholds; RT-18's device capacitance is a rough formula (gate oxide, overlap, junction per um of width), good for ranking nets.
- `shi2007` and `williams2004` were not run again: their partitions change with HA-07 (the tables above are their earlier
  layouts, simulated afterwards).

Files: `ola/pllsim.py`, `scripts/import_pll_tb.py`, `scripts/pll_postsim.py`, `scripts/run_block.py`, `skills/parasitics.md`,
`tests/post_route_test.py` (22 checks, no model), `tests/split_passive_test.py`; rules HA-07, RT-18, PS-01..03 in
`principles/rules.json`. `tests/regress_all.py` still gives 35 of 35.

### Why the post-route frequency dropped: live dummy capacitors, an unfair reference, and long ring wires (seventh pass)

The sixth pass reported that four of six PLL layouts ran at 32 to 39 % of the schematic frequency and blamed wire capacitance.
That was only part of it. Every layout was taken apart netlist by netlist (`scripts/pll_pex_debug.py <run>`: the bench of
`ola/pllsim.py` on the schematic, on the extracted devices without any capacitor, on the wire capacitors of the oscillator only,
and so on). Full table: `results/PLL_postroute_debug.md`. Output frequency at the lock voltage, change against the schematic with
drain / source areas:

| Layout | Extracted devices, no wire C | The same without the live dummies | Wire C only (no live dummies) | Full extracted | Live dummy capacitors |
|---|---|---|---|---|---|
| `pll_schober2016`, Qwen | -38 % | +1 % | -56 % | -66 % | 4, on two ring nodes |
| `pll_schober2016`, `gpt-6.2-sol` (`065851`) | -37 % | 0 % | -51 % | -59 % | 4, on two ring nodes |
| `pll_shi2007`, Qwen | -1 % | 0 % | -16 % | -17 % | 4, none on the ring |
| `pll_shi2007`, `gpt-6.2-sol` | -64 % | 0 % | -29 % | -68 % | 14, two on each of six ring nodes |
| `pll_williams2004`, Qwen | -62 % | -2 % | -22 % | -65 % | 11, two on each of five ring nodes |
| `pll_williams2004`, `gpt-6.2-sol` | -4 % | 0 % | -10 % | -13 % | 1, not on the ring |

Three causes, in the order they were found:

1. **Dummy capacitors were real capacitors (a defect of the capacitor generator, `Engine._gen_cap`).** The top plates of a
   capacitor array are one met4 mesh, and a `DUM` unit had its top plate on that mesh and its bottom plate on ground: a full unit
   of capacitance from the common net to ground. LVS passed because the reference netlist lists the dummies the layout draws.
   Wherever an agent put dummies beside capacitors that hang on a ring node, the ring was loaded with one or two extra units per
   node. This alone separates the "good" from the "bad" layouts in the table: the four that lost 59 to 68 % are exactly the four
   with dummies on ring nodes. It also changed quiet nodes the open-loop bench cannot see (two extra units on the loop-filter
   node `LF_NZ` of both `shi2007` layouts, one on `VC1` of both `williams2004` layouts).
2. **The schematic reference had no drain / source areas** (`designs/<pll>/schematic.spice` carries W, L, m only), so it had no
   junction capacitance. For `pll_schober2016` that is 1,442 MHz against 1,349 MHz with areas (the design value is 1,350 MHz):
   6 points of the reported loss were never the layout's. `williams2004`: 272.8 against 260.3 MHz.
3. **Wire capacitance on the ring nodes** is what remains, and on `pll_schober2016` it is the larger part (-46 to -56 %).
   In the VCO block of run `065851` each ring net has 70 to 113 um of wire and 14 to 20 fF, on about 23 fF of device load.
   Two reasons, both measured on the saved block:
   - *Placement by device type.* All N devices of the ring are one component at the left edge, all P devices one at the right
     edge, capacitors and bypass devices between them: the pins of each ring net span a box of 26..29 x 9..25 um (half perimeter
     35 to 53 um).
   - *Detours.* The routed length is 1.6 to 2.3 times that half perimeter. In the stage-by-stage rerun of the sixth pass the pins
     were closer (28 to 40 um) but the routes were 81 to 188 um, 2.1 to 6.7 times the half perimeter, which is why that
     rerun gained nothing.
   Simulated with the oscillator's wire capacitors scaled (run `064208`): half the wire gives -29 %, a quarter gives -17 %. A
   ring node of this VCO can carry about 5 fF, 25 to 30 um of wire, before PS-01's 20 % is reached.

**Are the extracted parasitics right?** Checked three ways.
- *Capacitance per length.* Single 100 um wires extracted with the flow's Magic settings: 0.085 fF/um (met1, 0.14 um wide),
  0.081 (met2, 0.30), 0.087 (met3, 0.40), 0.077 (met4, 0.40); two met2 wires 0.3 um apart: 0.046 to substrate + 0.042 to each
  other. These are ordinary values for this process. The ring nets come to 0.18 fF/um because they run between other wires on
  three layers and include the device straps.
- *Devices.* With the wire capacitors removed (and the live dummies), every extracted netlist is within -3.6 .. +1 % of the
  schematic with areas: the extracted devices are the schematic's devices.
- *Resistance.* The R+C netlists (Magic `extresist`) lose a further 3 to 5 points on `schober2016` and `shi2007`, and 14 to 25
  points on `williams2004`. There the cause is the supply path, not the ring nodes: 69 Ohm (`gpt-6.2-sol`) and 99 Ohm (Qwen)
  from the `VREG` pin to the ring's source terminals, with 4.3 mA flowing in the schematic (0.24 V of 1.6 V lost in the R+C run). `VREG` is wired like a signal: 0.3 to 0.4 um
  wide in the Qwen layout, 0.3 to 1.0 um in the other. On `schober2016` the paths from the `VDD` and `VSS` pins to the oscillator are about 130 and 120 Ohm.
  Gate poly is extracted as one lumped resistor per finger (430 to 590 Ohm for W = 1..2 um, about 1.5 kOhm for W = 7.5..8 um),
  which is pessimistic by about a factor of three for a distributed gate.
- *One R+C netlist "did not oscillate"* (Qwen `shi2007`, noted as not investigated in the sixth pass). The netlist is intact (no
  net in pieces, same devices as the C netlist); ngspice's DC operating point was a state with 13 mA of supply current and both
  ring outputs at 1.65 V. Started from zero with a supply ramp the same netlist oscillates. The bench now does that by itself
  when a run from the DC point shows no oscillation, and says so in the table.

**What was changed.**
- `Engine._gen_cap`: a dummy unit is a shorted capacitor (its bottom plate is tied to its own top plate by a via3 on the plate
  tab), so it adds only the stray capacitance of its plate: 0.8 fF per dummy on a 1.42 um unit, measured, against one full
  unit before. The mesh and the way the router reaches it are unchanged. A layout made before this change keeps its metal
  exactly (its state has no `cap_dummies` key): its dummies are drawn as plates without the capacitor layer.
- `scripts/pll_resignoff.py <run>`: an existing run drawn again with today's engine, checked, extracted and simulated, without
  a model call. All six final layouts were repaired this way: same placement, same wires, same size, Magic and KLayout DRC 0,
  LVS match, no live dummy left (`runs/_resignoff/<design>/<run>/`).
- `ola/pllsim.py`: the schematic view gets drain / source areas (0.29 um of diffusion per side, the rule the `schober2016`
  netlist itself uses); the sign-off result has a breakdown (extracted devices without wire capacitance; the list of dummies
  that load a net) and rule **PS-04** (soft) for such dummies; a run that does not oscillate from the DC point is repeated with
  a supply ramp.
- Rule **RT-18** at block level: a net on a feedback loop through gates (ring oscillator, divider, latch; found from the netlist
  by `checks.loop_nets`) may carry wire capacitance of at most 0.25 x its device capacitance (other switching nets: 1.0 x as
  before), and the rule reports the expected loss, wire / (wire + device). On the old VCO block it says "slower by about 46 %";
  the simulation of the whole PLL says 51 %. The old limit of 1.0 let a ring lose half its frequency without a warning.
- `skills/parasitics.md`: the measured budget, no dummies on capacitors of an oscillator node, what a detour is.

**The six layouts after the repair** (same bench, schematic with areas; R+C is the lock point only):

| Layout | Schematic (MHz) | Extracted C | Extracted R+C | Before the repair (C, against the old reference) |
|---|---|---|---|---|
| `pll_schober2016`, Qwen | 1,349.4 | 589.1 (-56 %) | 541.7 (-60 %) | 456.9 (-68 %) |
| `pll_schober2016`, `gpt-6.2-sol` | 1,349.4 | 660.7 (-51 %) | 611.3 (-55 %) | 556.6 (-61 %) |
| `pll_shi2007`, Qwen | 348.8 | 287.9 (-17 %) | 272.8 (-22 %), started with a supply ramp | 287.9 (-17 %) |
| `pll_shi2007`, `gpt-6.2-sol` | 348.8 | 243.6 (-30 %) | 231.1 (-34 %) | 111.7 (-68 %) |
| `pll_williams2004`, Qwen | 260.3 | 203.2 (-22 %) | 138.5 (-47 %) | 90.7 (-67 %) |
| `pll_williams2004`, `gpt-6.2-sol` | 260.3 | 225.7 (-13 %) | 190.1 (-27 %) | 225.7 (-17 %) |

**Still open.**
- **`pll_schober2016` is still 51 to 56 % slow**, all of it wire capacitance inside the VCO block. Nothing in this pass shortens
  those wires: the rule and the skill now say what the budget is, but the block flow has not been run again, and the
  stage-by-stage attempt of the sixth pass shows that the router's detours undo a better placement. What is missing is a
  component that holds one ring stage (its N and P devices in one column, stages abutted in ring order) and a detour measure per
  net in the routing metrics.
- **Supply paths to the oscillators are too resistive** (69 to 130 Ohm from pin to ring; wires of 0.3 to 0.6 um). No rule
  measures the resistance of a supply path yet.
- **PS-01 still warns on all six layouts** when judged on the R+C view; on the C view alone two are within 20 %
  (`shi2007` by Qwen, `williams2004` by `gpt-6.2-sol`).
- The repaired layouts are the old layouts with one layer removed from their dummies: plates without a capacitor do not
  equalise the capacitor etch any more. New runs draw shorted dummies instead.
- The bench is still open loop. The extra units on the loop-filter nodes changed the loop dynamics of the unrepaired layouts,
  and no simulation here shows by how much.

Files: `scripts/pll_pex_debug.py`, `scripts/pll_resignoff.py`, `scripts/pll_debug_summary.py`, `results/PLL_postroute_debug.md`,
`tests/post_route_test.py` (32 checks, no model). `tests/regress_all.py`: 35 of 35.

### Module-level post-layout simulation, a debugger with tickets, and skill packs (eighth pass)

The seventh pass found the causes of the frequency loss by hand. This pass puts that work into the flow, in the order a designer
would do it:

1. **Parallel agents, one team per module** (as before).
2. **A finished module is extracted and simulated on its own.** A block has no testbench, but the whole design has: the block's
   extracted netlist (C, and R+C from Magic `extresist`) replaces its instances inside the schematic of the whole design, every
   other block stays schematic, and the bench of the whole design runs (`pllsim.module_sim`). What changes against the plain
   schematic is what this block's layout alone costs. Rule **RT-19** (soft): the output frequency stays within 10 %. A block that
   touches no net the bench starts or measures is reported as not exercised and judged by its parasitics.
3. **The module is debugged against that result.** Over the limit, the block gets a ticket and is laid out again with the ticket at
   the head of its task; the new layout is kept only when it is clean and its measured gap is smaller by more than 2 points.
4. **The whole layout is extracted, verified and simulated** (the post-route stage of the sixth pass), and the debugger runs once
   more on that result.

**Two kinds of parasitic capacitance, and resistance, per net** (`ola/parasitics.py`). An extracted netlist is read into, for every
net: capacitance to ground (substrate and the nets that do not move: it slows the net), coupling to other signals with the
partners named (it slows the net and carries their edges onto it), the capacitance of the net's own devices, and from the R+C
netlist the wire resistance between the devices that drive the net and what it loads (with and without the gate poly), and from a
supply pin to the devices it feeds. Critical nets come first: nets on a feedback loop (found from the netlist, for a block also
the loops of the whole design that pass through it), clocks, sensitive nets, matched pairs. Rule **RT-20** (soft): at most 25 Ohm
from a supply pin to any device on that supply.

**Tools for the agents** (routing stage of a block, top-level routing): `get_parasitics(net)` returns the above; `read_file`
reads a text file of the run folder or of the design's own input folder, with a filter (`read_file('extracted', grep='VCO_A1')`
shows every capacitor on that net in the extracted netlist). It refuses everything else: the reference data, the import audit,
other designs, any path that leaves the run folder by `..`, an absolute path or a link (`tests/test_sandbox.py`).
`simulate` on a block gives the module-level result.

**The debugger** (`ola/debug.py`) is read-only and rule-based: it measures and writes tickets; the flow acts on them.
- A ticket names the cause, the evidence, the owner (a block and the stage to reopen, the top level, or the tools), an instruction,
  and what fixing it is worth. Causes it tells apart: *placement* (the pins of a loop net are so far apart that even a straight
  route is too much wire), *detour* (routed more than 1.5 times the box around the pins), *coupling* (more than half of the wire
  capacitance is to other signals), *supply resistance* (the R+C view loses more than 3 points beyond the C view and a supply
  path is over RT-20), *wires between blocks* (the whole design loses more than its blocks explain), and *tool defect* (a dummy
  that loads a net, PS-04): then it stops, because no layout action helps.
- The block is reopened at the floorplan when placement is among the causes, else at the routing on its saved placement.
- After sign-off the same happens from the whole-design result (`--debug-rounds`, default 1): tickets, the block that costs most is
  reopened, the top level and the sign-off run again, and the earlier sign-off is restored when the new one is not better.
- Every ticket and its outcome is appended to `skills/learned/lessons.jsonl`.
- `scripts/pll_debug.py <run>` does the triage on any finished run without a model (`runs/_triage/<design>/<run>/triage.md`);
  with `--reopen` it starts a new run that takes over the blocks and reopens the ticketed one.

Triage of the three `gpt-6.2-sol` layouts (repaired dummies; R+C view):

| Design | Whole design | The block that costs most, alone | Ticket |
|---|---|---|---|
| `pll_schober2016` | -54.7 % | `F1_VCO` -54.4 % (C only -51.0 %) | reopen at the floorplan: placement, detour, coupling, supply resistance (126 / 116 Ohm) |
| `pll_shi2007` | -33.8 % | `dbuf` (one delay stage, used three times) -28.0 % (C only -22.9 %) | reopen at the routing: detour, coupling, supply resistance |
| `pll_williams2004` | -27.0 % | `vstage` (one ring stage, used five times) -17.4 % (C only -12.0 %) | reopen at the routing: detour, supply resistance; plus a top-level ticket for the wires between blocks |

In all three the oscillator's own block carries most or all of the loss; every other block the bench exercises changes the output
frequency by less than 2 % (the dividers by 0.1 % or less).

**Learning what "large" means** (`scripts/distill_parasitics.py`). From the seven layouts that were taken apart, the six repaired
sign-off layouts, the block measurements and the lessons, the script fits how a feedback loop loses speed to wire
(loss = k r / (1 + k r), r = wire / device capacitance on a stage output) and writes `knowledge/parasitics.json` and
`skills/learned/pll.md`. Today: k = 1.35, so r = 0.04 costs 5 %, r = 0.08 costs 10 %, r = 0.19 costs 20 %; routed wire carries
0.20 fF/um (median; one net in ten above 0.29), 47 % of it coupling. The debugger uses these numbers for its budgets;
`--apply` copies the suggested limit of RT-18 into `principles/rules.json` (not done: the limit stays at 0.25 until a person
decides). The supply table there shows why one resistance limit does not fit all: 2 % of the supply allows 107 Ohm at 0.3 mA
and 7.5 Ohm at 4.3 mA.

**Skill packs** (`skills/`, see `skills/README.md`). Skills are now grouped: `general/` for every design, one folder per circuit
type (`pll/`, `amp/`, `adc/`, `ldo/`, chosen by `packs.json` from the design's level, category and name), and `learned/`
written by the distill script. A file can be limited to a kind of block with a first line `<!-- applies to: vco, ring -->`
(the oscillator block of a PLL gets `pll/pll.md` and `pll/vco.md`; a charge pump gets the charge-pump file instead). The four
packs are starter text written for this pass, to be extended by people; an agent gets from each file only the section of its
stage.

**One live trial of the loop, with the local Qwen3.5-9B** (`scripts/pll_debug.py runs/pll_schober2016/20261126_014940 --reopen`,
one server, 60-minute block budget; run `runs/pll_schober2016/20261126_130704`). The loop did what it should; the model did not
produce a better block.

| Step | Result |
|---|---|
| Measure all six blocks of the earlier run | `F1_VCO` alone -59.3 % (C only -56.5 %); dividers and flip-flops 0.0 to 0.1 %; two blocks not exercised |
| Ticket | placement, detour, coupling; owner: `F1_VCO`, reopen at the floorplan |
| Reopened block (agents, ticket in the task) | DRC- and LVS-clean after 3,689 s and 9.4 M tokens; routing review failed three times, then the time budget ended |
| Measure the new block | alone -67.3 % (C only -65.2 %), 37.3 x 52.9 um against 36.2 x 43.9 um, wire on the loop nets 216 fF against 175 fF |
| Verdict | not kept: the earlier block stays; lesson written to `skills/learned/lessons.jsonl` |

Why it got worse: the floorplan did follow the ticket in part (the N and P devices of each ring are now one column each, ring A
beside ring B), but the two matched capacitor pairs were drawn as 5 x 3 arrays with 13 dummy units each, about 10 fF of stray
capacitance on two ring nodes, and the routes of the ring nets came out 110 to 228 um long (2.4 to 4.2 times the box around
their pins). Rule **FP-16** (soft) was added after this trial: dummy capacitor units on a net of a feedback loop may add at
most 0.05 x the device capacitance of that net. No run on the hosted API was made in this pass.

**Limits.**
- The module-level simulation uses the bench of the whole design, which is open loop: a charge pump, a loop filter or a phase
  detector is "not exercised". They are judged by RT-18 and RT-20 only.
- The debugger is rules, not a model. It cannot find a cause it has no measurement for; "unexplained" is one of its outputs.
- **A ticket is only as good as the team that gets it.** The one live trial shows the loop rejecting a worse layout, not the loop
  improving one. What the seventh pass named is still missing: a component that holds one ring stage, and a router that does not
  detour.
- RT-19's 10 %, RT-20's 25 Ohm and the 2-point margin for keeping a reopened block are my choices. The learned numbers come from
  three PLL designs.
- Only the PLL pack has been used in a run. The amplifier, converter and regulator packs are loaded for the matching cell designs
  but no run has measured what they change.
- A rule check of a block now costs an R+C extraction and up to two simulations of the whole design once the block is clean
  (70 to 110 s for the oscillator blocks of the three PLLs). `OLA_MODULE_SIM=0` switches it off.

Rules added: RT-19, RT-20, FP-16 (all soft). Files: `ola/parasitics.py`, `ola/debug.py`, `ola/pllsim.py` (`module_netlist`, `module_sim`), `scripts/pll_debug.py`,
`scripts/distill_parasitics.py`, `skills/`, `knowledge/parasitics.json`, `tests/debugger_test.py` (26 checks, no model). Flags of
`run_pll.py`: `--block-debug-rounds` (default 1), `--debug-rounds` (default 1).

### Ring stages as columns: `make_stages` and `route_stages` (ninth pass)

The eighth pass ended with the debugger's ticket being right and the block team unable to act on it: nothing in the tool set
built one ring stage as a unit, and hand routing detoured. This pass adds that unit, from the pieces that already pass DRC.

- **`make_stages(stages=[{name, devices}, ...])`** (floorplan stage). A stage (the N and P transistors of one inverter, delay
  cell or latch) becomes two components, `<stage>_N` and `<stage>_P`, one row per device size, tap rings, no dummies. They belong
  together: in `arrange` they are one vertical stack, N below P, and the stacks stand side by side in ring order.
- **`route_stages()`** (routing stage, called first). For every net that touches a stage: when two neighbouring stages share
  the net (a ring node: the drains of one, the gates of the next), ONE minimum-width met3 strap in the gap between them takes
  the tracks of both; a net inside one stage gets one strap over that stage; capacitor top plates are reached on met4, their
  bottom-plate tracks through a stub beside the capacitor (no met3 inside a capacitor component); the pieces are joined by met4
  links, nearest first, with other stub positions tried when a link is blocked. What it cannot join is listed for `auto_route`
  or `route`. Supplies and pins stay with `auto_route`.
- This is a stage built from two existing components and a router for them, **not a new device generator**: N and P keep their
  own tap rings, and the gates of N and P are joined by a strap, not by shared poly.

**Without a model** (`tests/stage_tools_test.py`, the oscillator block of `pll_schober2016`, ring A below ring B, capacitors
beside ring A; Magic and KLayout DRC 0, LVS match):

| | Block the agents laid out (`065851`) | Stages + `route_stages` + `auto_route` |
|---|---|---|
| Size (um) | 35.9 x 31.5 | 31.5 x 41.6 |
| Wire on the 12 nodes inside the stages (um) | 446 | 128 |
| Wire on the ring nets A0, A1, A2 (um) | 99, 70, 78 | 51, 40, 38 |
| Wire on the ring nets B0, B1, B2 (um) | 101, 75, 113 | 111, 86, 117 |
| Wire capacitance on all switching nets (fF) | 201 | 106 |
| This block alone, extracted C / R+C | -51.0 % / -54.4 % | -45.6 % / -48.6 % |

Six points better, and far from the 10 % of RT-19. Taking the block apart shows why: the extracted devices alone are at +0.3 %;
the capacitors on the six ring nets alone give -46 %. Ring A is down to 7 to 9 fF per node, ring B is still at 11 to 17 fF because
every B node also runs to the bottom plates of two coupling capacitors, and the two rings are coupled, so the slower one sets
the frequency. And 7 fF is the floor of this kind of stage: its N and P components are 19 um tall together, so a strap that
joins a ring node's four tracks is 13 um, the tracks have to be pulled 6 to 12 um to reach it, and each node goes to two
capacitors. A ring node here may carry about 4 fF for a 20 % loss.

**With the hosted model** (`gpt-6.2-sol`, one run: `scripts/pll_debug.py runs/pll_schober2016/20261126_065851 --reopen --top
--provider openai --model gpt-6.2-sol`; run `runs/pll_schober2016/20261126_151242`). The debugger measured the seven blocks,
wrote the ticket for `F1_VCO` (placement, detour, coupling, supply resistance), and the block team laid it out again with
`make_stages` (two rows of stage columns, capacitors between the rings), `route_stages`, `auto_route` and 54 routes of its own,
reading the extracted netlist and the per-net parasitics on the way (`read_file` 13 times, `get_parasitics` 11, `simulate` 6).

| | Before (`065851`, repaired dummies) | After (`151242`) |
|---|---|---|
| `F1_VCO` alone, extracted C / R+C | -51.0 % / -54.4 % | -42.4 % / -45.9 % (kept by the debugger) |
| `F1_VCO` size, wire C on its switching nets | 35.9 x 31.5 um, 201 fF | 25.4 x 52.8 um, 107 fF |
| Whole PLL, output frequency, extracted C | 660.7 MHz (-51.0 %) | 778.8 MHz (-42.3 %) |
| Whole PLL, extracted R+C | 611.3 MHz (-54.7 %) | 720.5 MHz (-46.6 %) |
| Whole PLL: DRC (Magic / KLayout), LVS | 0 / 0, match | 0 / 0, match |
| Area | 163.7 x 94.7 um = 15,494 um2 | 157.3 x 104.4 um = 16,426 um2 (+6 %) |
| Divide ratio after layout; dummies that load a net | 24; none | 24; none |

The run took 2,610 s and 13.5 M input tokens (8.6 M cached), 12.8 M of them in the reopened block: 19 components instead of 6
mean 19 placement teams. The block's own stage reviews did not pass (the reviewer still had findings when the rounds were used up);
it is DRC- and LVS-clean and was accepted on the measured gap. PS-01 still warns (20 % allowed), the REF / FB pair is still
55 % apart in wire capacitance, and the supply paths of the oscillator are still above 100 Ohm.

**What this says.** A stage built from two guard-ringed components cannot get a 1.35 GHz ring of 1 um devices within 20 %. That
needs one cell per stage in which the N and P gates share their poly and the drains share one short strap (a standard-cell
style generator in `ola/flow/arraygen.py`): a few um of wire per ring node instead of 40 (my estimate, not measured). That generator is not built.

Files: `ola/tools.py` (`t_make_stages`, `t_route_stages`), `skills/pll/vco.md`, `ola/debug.py` (the placement instruction of a
ticket names the two tools), `tests/stage_tools_test.py` (10 checks, no model).

### A stage cell with shared poly, and strategies: the improvement loop without a model (tenth pass)

Two things were asked for: the "true stage cell", and a mechanism that improves any design, not one fix for one design.

**The stage cell** (`Engine._stage_cell`, tool `make_stages`). A stage is now ONE component: its N devices in rows below its P
devices; where an N finger and a P finger stand at the same x on the same gate net, the poly of the N finger runs on into the
P finger, so the gate needs no wire and has one track; one n-well over the P rows with its own tap strip, a p+ ring around the
cell. Devices of several fingers stand finger by finger. For the rest of the engine the cell is an NMOS component, so every tool
works on it. Cells of all three PLLs are DRC-clean in Magic and KLayout and extract to the right devices: the 5-transistor ring
stage of `schober2016` (4.2 x 17.2 um, gate on shared poly), an 18-transistor divider (five gate nets on shared poly), the
delay stage of `shi2007` and the ring stage of `williams2004` (multi-finger, different channel lengths: one cell, no shared
poly). A stage that cannot be one cell falls back to two stacked components.

**Strategies** (`ola/strategies.py`): layout recipes as code, no language model. A strategy reads a block's netlist, finds its
stages (the instances that hold N and P transistors, in signal order: `stages_of`), builds them with `make_stages`, groups the
rest, arranges, routes with `route_stages` and `auto_route`, and returns the layout if it is DRC- and LVS-clean with reachable
pins. Five are registered: cells in one row, in two rows, around the other components, and the first two with stacked
components instead of cells. Adding one is a function that returns arrange rows.

**The loop** (in `PllRun._block_debug`, on by default; `scripts/pll_debug.py <run> --strategies` on a finished run):
1. a finished block is extracted and simulated inside the schematic of the whole design (RT-19);
2. over the limit, the debugger writes a ticket;
3. every strategy builds a candidate, each is measured the same way, and the best is taken if it beats the layout in place by
   more than 2 points (no tokens spent);
4. if the block is still over the limit, its team gets the ticket (agents, as in the eighth pass), again kept only if better;
5. every outcome goes to `skills/learned/lessons.jsonl`, and `scripts/distill_parasitics.py` writes the kept fixes and the fitted
   numbers into `skills/learned/<pack>.md`, which the next run reads.

**The same loop on the worst block of each `gpt-6.2-sol` layout, no model** (this block alone, R+C; every candidate that is
listed with a number is DRC 0 / 0 and LVS match):

| Design, block | Layout in place | One row, cells | Two rows, cells | One row, stacked | Two rows, stacked | Taken |
|---|---|---|---|---|---|---|
| `pll_schober2016`, `F1_VCO` (6 ring stages, 2 buffers, 6 capacitors) | -54.4 % | -50.5 % | LVS mismatch | -45.2 % | -49.7 % | one row, stacked |
| `pll_shi2007`, `dbuf` (one delay stage) | -28.0 % | -23.4 % | -23.4 % | -23.8 % | -23.8 % | one row, cells |
| `pll_williams2004`, `vstage` (one ring stage) | -17.4 % | -17.5 % | -17.5 % | -14.1 % | -14.1 % | one row, stacked |

All three got better without a model call; none is inside the 10 % of RT-19. The candidates that failed (an LVS mismatch, and one
DRC error in the recipe that puts the stages around the other components, not shown) were discarded by the loop, as they should be.

**What the cell did not do.** On `schober2016` the cell version is worse than the stacked one (-50.5 % against -45.2 %). The
gates no longer need wire and the nodes inside a stage are down to about 10 um, but the ring nodes are still 36 to 73 um, because
each one also runs to two coupling capacitors that the recipes put at the end of the row, and a row of cells is longer. The
estimate of the ninth pass ("a few um per ring node") left the capacitors out. The next recipe to write is one that puts each
capacitor against the stage it hangs on.

**Not done.** No hosted-API run in this pass: the whole-PLL result of `pll_schober2016` is still the ninth pass's (-46.6 %), and
the strategy layouts of the three blocks above have not been put through a top level and sign-off. `route_stages` still leaves
some nets for `auto_route`, which then routes them long.

Files: `ola/strategies.py`, `ola/engine.py` (`_stage_cell`), `ola/tools.py` (`make_stages`, `route_stages`), `scripts/pll_debug.py
--strategies`, `tests/stage_tools_test.py`.

### Labelled schematics and layout guides for the PLLs (`scripts/layout_guide.py`)

For people who draw the layout by hand: `python3 scripts/layout_guide.py` writes, per PLL, into `results/layout_guide/`
a labelled schematic (`<pll>_labelled_schematic.pdf`: page 1 the blocks with signal flow and placement notes, then one page per
cell with every transistor as a symbol, coloured and tagged by its group, e.g. DIFF PAIR, CURRENT MIRROR, RING STAGE, with
MATCH / DUMMIES / GUARD RING marks and the instructions below), the netlist with the same labels as comments
(`<pll>_annotated.spice`) and a guide in Markdown (`<pll>_layout_guide.md`). The groups, net classes and guard rings are the
designer's notes of `designs/<pll>/hier.json`; devices those notes leave out are labelled from the netlist (differential pair,
cross-coupled pair, mirror, inverter or stacked stage, current source, capacitors, resistors) and marked as such. What to do
with each kind of group (pattern, dummies, protection, routing) is one rule table in the script (`RULE`), to be edited.

### Labels and constraints from outside, followed by the agents (`ola/constraints.py`)

A layout engineer (or another tool) says which devices must match, where dummies go, what gets a guard ring, which nets are
matched or sensitive, and why. The agent system takes that as input and follows it.

- **Two ways to give it.** A JSON file (format at the top of `ola/constraints.py`), or the schematic netlist itself with labels
  in comment lines, the form `scripts/layout_guide.py` writes:
  `* [DP1 DIFF PAIR] M1 M2`, then `*    MATCHING: ...`, `*    DUMMIES: ...`, `*    PROTECTION: ...`, `*    ROUTING: ...`,
  `*    NOTE: ...`; `* [GUARD RING] around M1 M2: ...`; `* [NET INP] sensitive, matched with INN: ...`; any other comment line of
  a cell is kept as description. The file is `designs/<design>/constraints.json` (or `.spice`), or `$OLA_CONSTRAINTS` (a file, or a
  folder of `<design>.json` / `.spice`). Device and net names are those of the cell; the flow maps them onto every instance of the
  cell and into the blocks cut from the design.
- **What the agents get.** Every label and description is part of the requirement they read in every stage.
- **What is enforced, not just read.**
  - A labelled group that must match, or that asks for dummies or a ring, becomes a matching group: FP-02 (hard) fails when its
    devices are split over components, and the matching rules apply to it.
  - **FP-17 (hard, new):** each labelled group is exactly one component; where the label asks for dummies, every row has a dummy
    at both ends; where it asks for a guard ring or its own well, the component has a ring. A stage cannot finish while a label
    is not followed, and the rule names the group and what is missing.
  - A net pair "matched with" becomes a matched net pair (the existing matched-net rules and tools apply); a net labelled
    sensitive or clock gets that class, and its rule text is shown with the net.
  - Names that do not exist in the netlist are reported in the design record, not dropped.
- **FP-17 covers every labelled group**, whatever its size or mix (the labels travel into the blocks in each block's own
  device names):
  - *pattern*: a label that names a common centroid (or ABBA) fails when the centroids of the devices are more than a quarter
    finger pitch apart; one that names interdigitated (or ABAB) fails when two fingers of one device stand side by side. Devices
    of one finger each pass: neither pattern can be drawn with them.
  - *single devices and mixed N / P groups*: dummies and ring are checked on every component that holds a device of the group;
    the N and the P devices of a group may be two components, the devices of one type must be one.
  - *shielding / distance* ("shield", "away from", "isolate" in the protection text): the component needs a ring, and no component
    that carries a clock may stand closer than 2 um (`min_shield_gap_um`).
- **The reviewer checks it with numbers.** Tool `score_layout` (reviewer only; routing stage of a block or cell, and top-level
  routing) runs the benchmark's placement scorer on the routed layout: matching per group (centroid offset, gradient,
  surroundings), protection (matched fingers with a neighbour or dummy on both sides, guard rings), symmetry, sensitive-to-noisy
  separation, orientation, wells, each 0 to 100 with the worst groups named, plus the FP-17 count of labels followed. Only the
  scorer's code in `Test_data/layout_eval` is run, with a spec built from the design's own matched groups and the outside labels
  (`ola/layout_eval.py`); its own specs, reference placements and results are never read (`tests/test_sandbox.py` checks that).
- **Still text only:** routing instructions of a label ("drains symmetric", "equal length") beyond the matched-net pairs, and
  protection that is neither a ring nor a distance.

**The six PLL layouts against the labels** (`scripts/eval_labels.py`; labels: `results/layout_guide/<pll>_annotated.spice`,
the designer's groups with this project's rule per kind of group; layouts made before any label was given to the agents):

| Design | Model | Labelled groups followed (FP-17) | What the others miss | Matching | Protection | Noise / thermal | Process | Scorer overall |
|---|---|---|---|---|---|---|---|---|
| `pll_schober2016` | gpt-6.2-sol | 20 / 35 | dummies 17, one component 1 | 33.6 | 58.8 | 0.0 | 32.3 | 46.4 |
| `pll_shi2007` | gpt-6.2-sol | 48 / 68 | dummies 12, one component 6 | 39.4 | 72.8 | 37.9 | 30.2 | 54.6 |
| `pll_williams2004` | gpt-6.2-sol | 45 / 59 | dummies 5, one component 5, pattern 2 | 79.2 | 66.2 | 64.8 | 54.7 | 71.3 |
| `pll_schober2016` | Qwen3.5-9B | 22 / 35 | one component 9, dummies 5 | 33.5 | 61.8 | 0.0 | 33.0 | 47.9 |
| `pll_shi2007` | Qwen3.5-9B | 53 / 68 | one component 12, dummies 6 | 44.3 | 75.5 | 54.4 | 37.2 | 60.0 |
| `pll_williams2004` | Qwen3.5-9B | 48 / 59 | one component 6, pattern 4, dummies 1 | 75.9 | 61.2 | 46.7 | 57.8 | 67.2 |

Scores are the scorer's, 0 to 100, with the labelled groups as its matched groups; symmetry is not scored for a whole PLL
(there is no single axis). These layouts were drawn without the labels (table kept in `results/PLL_label_eval_before_labels.md`); the scorer's numbers on
a whole PLL have not been checked by hand.

**First run WITH the labels as constraints** (`OLA_CONSTRAINTS=constraints_pll`, `pll_schober2016`, gpt-6.2-sol, no debug rounds,
model-free parts off; run `runs/pll_schober2016/20261126_190853`, one run):

| | Without labels (`151242`) | With labels (`190853`) |
|---|---|---|
| Labelled groups followed (FP-17) | 20 / 35 | 35 / 35 |
| Scorer: matching / protection / process / overall | 33.6 / 58.8 / 32.3 / 46.4 | 39.2 / 64.8 / 51.0 / 50.2 |
| Blocks finished by the agents; DRC (Magic / KLayout); LVS | 7 / 7; 0 / 0; match | 6 / 6; 0 / 0; match |
| Post-layout output frequency, extracted C / R+C | -42.3 % / -46.6 % | -42.1 % / -46.8 % |
| Area | 16,426 um2 | 18,268 um2 (+11 %) |
| Input tokens; time | 13.5 M (block reopen + top only) | 29.8 M (18.3 M cached), the 30 M cap was reached at the end; 2,547 s |

A first attempt on all three PLLs (22 M cap each, `runs/pll_*/20261126_184551`) ended without a layout after about 66 M tokens:
FP-17 then asked for things the engine cannot draw (capacitors on different nodes in one component, dummies inside a stage
cell), block floorplans could not pass, and the budget ran out. The rule now asks "one component" only of devices that can
share one, and says how to get dummies where a stage cell has none.

**Model-free parts are off by default.** The layout strategies of the debugger and the fallbacks for a block the agents do not
finish (default router on their placement, scripted policy) only run with `run_pll.py --model-free`. Without it every layout of
a run is made by the agents, and a block they cannot finish stops the run with a message. `scripts/pll_debug.py <run>
--strategies` still runs the strategies on request.

A model can also write the labels (`scripts/label_schematic.py`, `ola/labeler.py`: per cell, from the netlist alone, in the same
format); that is optional and not part of a run. The drawn labels in `results/layout_guide/` come from the designer's notes
and a rule table, those in `results/layout_guide_model/qwen3.5-9b/` from Qwen3.5-9B.

Files: `ola/constraints.py`, `ola/layout_eval.py`, rule FP-17 in `ola/checks.py` (`outside_labels`), `scripts/eval_labels.py`,
`tests/constraints_test.py` (26 checks, no model).

### One set of loops and guards for every circuit type and level

Nothing below is written for one design. Each mechanism reads generic properties (matched devices and net pairs, clocked and
sensitive nets, pins, component sizes, the rule results) and exists at every level where its stage exists.

| Mechanism | Cell and block (`workflow.Run`) | Top level of a hierarchy (`pllflow.PllRun`) |
|---|---|---|
| Review loop: worker, rule gate, reviewer | yes | yes |
| Loop ends after two rounds that improve nothing (`stall_rounds`) | yes | yes |
| The same layout-changing call made again and again in one episode: named at the 4th, the episode ends at the 7th (`llm.run_episode`) | yes | yes |
| A tool that fails for an unexpected reason answers with an error instead of ending the stage | yes | yes |
| Routing: the best state of an episode (fewest open nets and missing pins) is put back when the episode ends worse; clearing a net 3 times is named, 5 times ends the episode | yes | yes |
| Floorplan search | `arrange_options` (shapes and arrangements, column floorplans about an axis; the floorplan in place competes) | `pack_blocks` (arrangements, each trial-routed) |
| Arranging by hand without progress: pointer to the search after 3 calls, end of the episode after 8 | yes | covered by the repeated-call guard |
| Debugger round for lost performance | target round (`debug_targets`): ticket names unequal dummies, coupling, capacitors | block and top tickets from the frequency gap (`debug`) |
| Debugger round for area | area round (`debug_area`): ticket says loose floorplan or routing outside it | area round (`debug_area`) |
| Pictures of the design in the task | labelled schematic | block diagram; cell sheets in the block runs |
| HTML record (`scripts/trace_html.py`) | one page | top-level page plus one page per block |

Rules by kind of net, not by circuit: PL-11 (every matched net pair inside a component), RT-21 (every matched net pair: hard
against clocked or noisy nets, a warning against other signal nets when the design has none), RT-22 (every design with a
clocked and a sensitive net, with or without a matched pair), RT-16 (every design with targets).

Know-how by circuit type is text, in the skill packs (`skills/README.md`): `skills/general/` for every design, `skills/pll`,
`amp`, `adc`, `ldo` by type (for example `skills/cmp/comparator.md` for clocked comparators), and `skills/learned/` written from
finished layouts and debugger rounds, per pack and kind of circuit (`scripts/distill_parasitics.py` for the PLL pack,
`scripts/distill_lessons.py` for the others, for example `learned/amp_comparator.md`). A lesson is read only in the stage that
owned it and only by designs of its kind.

The arrangement search on the floorplans of the 35 cells (9B runs, offline, one layout each): 19 have one component (nothing to
arrange), 10 come out as the agents had them, 4 improve (`opamp_miller` 3,163 to 2,107 um2 and two hard rules cleared,
`ota_folded` 1,077 to 710 um2, `dac_rstring3` 818 to 761 um2, `comp_strongarm` a failing aspect rule cleared), and on
`ota_telescopic` the search finds nothing as small as the agents' floorplan, which it then keeps.

### Pictures as design input (`scripts/prepare_images.py`, `Design.images`, tool `view_schematic`)

A layout engineer is handed more than a netlist. Every design now has `designs/<name>/images/` with an index `images.json`:

| Design | Picture | What it shows |
|---|---|---|
| cell (35 designs) | `schematic_labelled.png` | the benchmark's device-level sheet with every connection; a dashed box per device of a matched group (G1, G2 ...), thick wires for matched (magenta), sensitive (red) and noisy (orange) nets, and a notes panel (groups, dummies, nets, targets) |
| PLL (3 designs) | `top_block_diagram.png` | generated from `hier.json`, not a tool screenshot: one box per block (instance, cell, devices, role), one arrow per net from the driving block to the reading block, the feedback path dashed under the forward path, pins at the edges, blocks in columns in signal-flow order |
| PLL | `block_<cell>.png` | the labelled sheet of each cell as prepared in the test data (matched groups boxed, guard rings, critical nets thick, notes panel) |

`python3 scripts/prepare_images.py [design ...]` writes them (an import script: it reads `Test_data`; needs PIL, matplotlib,
rsvg-convert). The direction of an arrow comes from the cells themselves: a pin that reaches only gates is an input, one that
reaches a drain or source an output.

How the agents get them:

- The task of the **analysis** and **floorplan** stages carries the pictures as image input (worker and reviewer), with a line
  on how to read each (`Run.with_images`; `OLA_IMAGE_STAGES`, default `analysis,floorplan`, empty = off).
- `view_schematic(cell)` shows a picture again in any stage.
- PLL flow: the architecture and top-floorplan tasks carry the block diagram; every block run carries the sheets of the cells
  it is made of (`hier.block_images`), also for group blocks made of several cells.
- At most `OLA_MAX_IMAGES` (6) pictures go out per request: those of the task plus the latest renders (a vLLM server accepts 8).
- The same message format serves the hosted and the local back end. Checked with questions that only the picture answers
  (which devices are in box G3, which nets are magenta, colour and label of TAIL, the orange net): deepseek-flash and the local
  Qwen3.8-27B server both answered all four correctly (one request each).

### Area in the optimization loop (`debug.area_ticket`, `PllRun.debug_area`)

The loop that measures, writes a ticket, redoes and keeps only what is better now also watches area. When less than 85 % of the
outline is occupied by blocks (`debug_min_occupied`), the top-level floorplan gets an area ticket: the occupied share, the
largest empty areas the floorplan metrics list (where, how large, what would fill them) and the arrangement in place. The
floorplan, top routing and sign-off are done again by the agents; the result is kept only if it is clean, at least 2 % smaller
and not more than 1 point worse in output frequency, else the earlier sign-off is restored. It runs after sign-off
(`run_pll.py --area-rounds`, default 1) and, on `--resume`, the earlier run's area ticket heads the first floorplan task.

First use (gpt-6.2-sol, `pll_schober2016` with labels, blocks reused, only the top level redone; one run):

| | Before (`190853`) | With the area ticket (`213213`) |
|---|---|---|
| Arrangement | LF_CZ, CP_LF_S / PFD pair, F1_VCO / DIV1 DIV2 / DIV4 DIV3 | LF_CZ, F1_VCO / CP_LF_S, DIV1 DIV2 / DIV4 DIV3 / PFD pair |
| Floorplan outline, occupied share | 18,116 um2, 0.774 | 16,451 um2, 0.852 |
| Sign-off area | 168.6 x 108.3 um = 18,268 um2 | 167.1 x 105.0 um = 17,554 um2 (-3.9 %) |
| DRC (Magic / KLayout), LVS | 0 / 0, match | 0 / 0, match |
| Output frequency, extracted C / R+C | -42.1 % / -46.8 % | -42.1 % / -46.2 % |
| Cost | | 1.85 M input tokens, 1,185 s |

The floorplan promised 9 % less area; routing channels took more than half of that back. The ticket is now computed from the
sign-off outline (occupied 0.80 here), so the next run of this design would get another area round.

### How the hierarchical flow works (`ola/pllflow.py`, `ola/hier.py`, `ola/assemble.py`)

| Stage | Who | What | Checked by |
|---|---|---|---|
| A Architecture | 1 worker + 1 reviewer | cut the netlist tree into blocks of at most 45 devices; a sub-circuit used several times stays one block per instance, so ONE layout serves all | HA rules + reviewer |
| B Blocks | one full OpenLayout-A team per block layout, several blocks at a time, spread over the model servers | analyze, floorplan, placement (parallel), routing, sign-off of each block; pins must leave on full-height met3 columns (RT-17) | the block flow's own rules; DRC + LVS per block |
| C Top floorplan | 1 worker + 1 reviewer | order the finished blocks; rows and stacks of sub-rows (`pack_blocks`, `arrange_blocks`); every arrangement is trial-routed | TF rules + reviewer |
| D Top routing | 1 worker + 1 reviewer | choose the order of the nets on the channel tracks, route between blocks, fix leftovers, DRC + LVS of the whole PLL | TR rules + reviewer |
| E Sign-off | no LLM | Magic + KLayout DRC, netgen LVS of the flat PLL, extraction, GDS, PNG | - |

- **Import** (`scripts/import_pll.py`): the hierarchical netlist is flattened, devices wider than 8 um are split into equal
  fingers, and netgen confirms that the flat netlist equals the original one.
- **What the agents are given.** There is no reference layout for the PLLs. Each comes with the circuit designer's layout guide
  (`layout/annotations.json`), and the agents get its text: the role of every cell, which devices form a mirror / pair / switch
  group and why, the class and rule of each net, the floorplan groups and notes, and the general notes. That text contains
  advice in words (for example "two rows of three stages", "place the capacitors last"). The explicit per-group answers in the
  guide (`pattern`, `match`, `dummies`, `sizes`: finger orders, dummy counts, row arrangements) are withheld; choosing them is
  the agents' job. The starting partition also follows the guide's floorplan groups. So these runs test whether the agents can
  carry out a designer's guide on a large design, not whether they can derive the guide.
- **Reuse:** a block layout is a template. `dffc2l` (the two halves of a PFD), `div2` (three divider stages), `tspc_dff`,
  `dbuf` are each laid out once and instantiated several times, which is also the best matching between the copies.
- **Top level geometry:** blocks stand in rows; a row holds columns, and a column is one block or a stack of sub-rows (see
  "Compact floorplans" above). Pins that share a height range are joined by a met5 wire over the blocks; the rest goes through
  channels (met4 trunks, pin columns lengthened up or down to them) and met3 risers. The block layouts are
  copied into ONE flat layout state (renamed to flat net and device names), so the existing engine checks every top-level wire
  against every shape, and DRC / LVS run on the whole PLL. The copied components must regenerate exactly the block geometry;
  this is verified before routing.
- **Fallbacks, all reported:** a block whose agent run does not end clean (DRC, LVS, pins reachable) is run a second time; if
  it still fails, the scripted policy builds that block. The same holds at the top: nets the agents leave open are routed in the
  default order. `--resume` takes the partition and the clean blocks of an earlier run, so only the missing blocks are redone.

### What the PLLs needed beyond the block flow

| Problem seen | Change |
|---|---|
| Low-Vt transistors, 2 kOhm/sq poly resistors, single devices of 24 to 60 um width in the PLL netlists. | Engine: `nfet/pfet_01v8_lvt` rows, `res_xhigh_po_0p35` cells; the importer splits wide devices into fingers of at most 8 um. |
| A 40-device block (the VCO) made 19 components and used all its floorplan steps creating them. | Batch tools `create_components`, `setup_components`; the block prompt asks for few components (one per device type and size, as a standard cell has one NMOS and one PMOS row). The next run used 5. |
| A digital block has 20 to 30 nets; routing them one `route` call at a time does not fit the step budget. | `auto_route`: one met3 column per net in the side channel, in the order the agent gives (first = nearest to the devices), pins on full-height columns with labels. The agent decides the order and repairs leftovers. |
| With components side by side, tracks of the inner ones cannot reach the side channel; the agents cleared and retried for dozens of steps. | `auto_route` now gives such an island its own column in the nearest free channel and joins it to the main column with a met4 strap above the block (a met4 riser for a boxed-in capacitor plate). On the three stuck floorplans it was tried on: one fully routed and clean, one from 16 open nets to 2, one from 8 to 2 with 3 DRC errors left. `clear_routes()` without a net clears all in one call. |
| A capacitor-only block (150 pF between two signal nets) had no ground net: no ring, no dummies, the component could not be created. | Every block gets the ground net as a pin. |
| Two single-unit matched capacitors stacked vertically failed the centroid rule (limit was the horizontal pitch). | PL-01: for two odd-count devices the limit is the larger of the unit pitch and the row pitch. |
| Reviewers failed a placement three times on "dummies missing" for an unmatched 83-unit capacitor, although the rule was measured N/A. | A FAIL verdict whose major issues all cite rules measured PASS or N/A is sent back to the reviewer. |
| Matching notes paired capacitors with different top plates, which cannot share a component. | Notes are kept only between devices that can share a component (same body / top plate / substrate net). |
| Internal nodes of flip-flops were all marked sensitive (high-impedance drains). | With designer's notes present, they decide which nets are sensitive. |
| One column picking up tracks of two neighbouring components put vias and track extensions a few hundredths of a um apart (DRC errors the engine had not predicted). | The engine refuses a via closer than the cut spacing to another one, and checks new track extensions against each other. |
| A 40-device block needs 25 to 30 s per model call (20,000 to 40,000 prompt tokens); three floorplan rounds took over an hour. | `--block-minutes`: a time budget per block run. `--resume`: finished clean blocks of earlier runs are reused; a block that got through placement is retried from its routing only. |
| A block whose agents could not finish the routing lost its floorplan and placement to the scripted fallback. | Middle tier: the agents' floorplan and placement with the default bus routing, used when that is DRC / LVS clean (reported separately). |

Limits of the PLL results: no post-layout simulation of the loop (the dataset's closed-loop testbench takes up to an hour per
run and was not wired in), so quality is judged by rules and extracted capacitance only; block shapes are not co-optimised with
the top floorplan, so the outlines have empty area next to the large capacitor arrays; nets between rows detour through the
spine; supplies are plain trunks, not the separate quiet / noisy rails the designer's notes ask for; one run per design.

## Compact device generators and styles the model chooses (2026-11-28)

A transistor component used to spend most of its area on wiring: of the 4.39 x 6.78 um of a two-finger reset switch, the diffusion
was 7 %. Each net had its own metal-2 track row below (source / drain) or above (gate) the row, joined to its strips by metal-1
risers, and the tap ring stood 0.45 um away. Layouts started from now on (`"gen": 2` in the layout state) are drawn differently,
and each choice is open to the model per component through `set_style(component, tracks=, supply=, ring_gap=)`:

| Option | Values (default first) | What it does |
|---|---|---|
| `tracks` | `over` | Source / drain tracks lie on metal 2 **over the diffusion**, each along the whole row, so every finger carries the same metal. No risers and no track rows below. As many nets as the finger width holds (1 from 0.32 um, 2 from 0.82 um, 3 from 1.32 um); the others get a row below. |
| | `one_per_net` | Every net in its own row below / above the diffusion; nothing over the devices. |
| | `packed` | As `one_per_net`, but two nets whose strips stand apart share a row. Each is then reached from its own side only. |
| `supply` | `ring` | Source / drain strips and dummy gates on the tap ring's net run in metal 1 straight into the ring: no supply track, no dummy-gate track. |
| | `track` | The supply keeps a metal-2 track tied to the ring at both ends (large supply current). |
| `ring_gap` | `tight` | 0.30 um between the array and its tap ring (also resistor and capacitor components). |
| | `wide` | 0.45 um. |

`shape_options(component)` lists the real size of every style under `"styles"` before anything is changed; `get_metrics` reports the
style in use. A layout made earlier has no `"gen"` key and regenerates exactly as before (`set_style` is refused on it). When to
leave the default is circuit know-how and stands in the skill packs: `skills/general/parasitics.md` (all types),
`skills/cmp/comparator.md`, `skills/amp/amp.md`.

Measured with the fixed (model-free) policy, which places and routes every design the same way before and after:

| | Earlier geometry | `one_per_net`, supply into ring, tight ring | Default (`over`) |
|---|---|---|---|
| 35 cell designs, routed area in total | 17,693 um2 | 16,586 um2 | 15,255 um2 |
| Median change of the designs that hold transistors | | -16 % | -26 % (largest -38 %) |
| DRC- and LVS-clean | 35 of 35 | 35 of 35 | 35 of 35 |
| `comp_strongarm`: routed area | 793 um2 | 644 um2 | 528 um2 |
| `comp_strongarm`: capacitance on the signal nets, in total | 106.4 fF | 91.8 fF | 83.7 fF |
| `comp_strongarm`: delay at 10 mV / energy / offset, post-layout | 461 ps / 325 fJ / -4.25 mV | 431 ps / 303 fJ / -4.95 mV | 404 ps / 288 fJ / -1.95 mV |
| `opamp_miller`: routed area (the MIM capacitor dominates) | 2,890 um2 | 2,684 um2 | 2,486 um2 |
| `opamp_miller`: unity-gain bandwidth / phase margin, post-layout | 34.0 MHz / 84.4 deg | 34.0 MHz / 83.3 deg | 34.1 MHz / 83.1 deg |

Resistor and capacitor components gain only the tighter ring (1 to 6 % of the routed area); the bipolar array is unchanged (its
cells are fixed PDK cells that abut). Not done: one shared well and ring for neighbouring PMOS components (a floorplan feature).

- Pictures of every style of four components, to scale: `results/debug/generator_styles.html` (`scripts/generator_styles_html.py`).
- Tests: `tests/generator_styles_test.py` (every style of every transistor component under DRC; whole layouts in each non-default
  style under DRC and LVS; an earlier layout keeps its geometry), `tests/regress_all.py`, `tests/scripted_pll.py`.

## Mirrored row pairs and via rules, from a layout course (2026-11-28, generation 3)

Source: `instr/eetop_layout.pdf` (57 slides on analog layout: layout-dependent effects, matching patterns, block floorplans,
routing rules, reliability). Its title picture is the classic drawing of a differential pair: two rows of fingers mirrored about a
channel between them, the two gate nets in that channel, the supplies outside. Three things went from it into the engine, the rest
into the skill packs. Layouts started from now on carry `"gen": 3`; a layout of generation 2 keeps its geometry (checked on the
components of the saved 9B layouts).

| Option of `set_style` | Values (default first) | What it does |
|---|---|---|
| `rows` | `mirrored` | Rows are taken in pairs and the upper row of a pair is drawn upside down: the gates of both rows face ONE channel, both source / drain sides face the tap ring. A gate net that the fingers above each other share (mirror, load, cascode row, the dummies) has one track for both rows, already joined. Both rows send the ring's net straight into the ring. Both rows stand at the same distance from the ring and the well edge. |
| | `stacked` | Every row upright with its own gate tracks (generation 2). |
| `vias` | `double` | A track over the diffusion is 0.6 um wide and joined to every strip with two via1 cuts, where the finger width holds the tracks at that size (0.64 um for one net, 1.44 um for two). |
| | `single` | 0.3 um, one cut (generation 2). |

The router follows the same rule: where two wires of a net overlap, the via takes as many cuts as fit with its pads inside the
overlap (`Engine._auto_vias`; two from 0.8 um of width on met2 / met3 / met4), so a wide supply or current wire gets its cut
array by itself and a 0.4 um signal wire keeps one cut.

**The gate channel** (`Engine.channel_tracks`). A riser of the lower row comes up to its track, one of the upper row comes down;
two risers at the same x must not pass each other. Nets for which that never happens share a track. A pair in A B B A over
B A A B cannot (A would have to lie both below and above B), which is why the classic drawing twists its two tracks at every
device boundary. A twist needs about 1.1 um of free channel; at the 0.49 um finger pitch of a 0.15 um gate it does not fit. Such
nets keep a track per row instead, lower tracks first and upper tracks in the same net order (A, B, dummies, A, B), so each net is
once the track next to its fingers and once the far one: the balance the twist gives, without the crossing.

Measured (working copy, before any agent run):

| What | Generation 2 | Generation 3 |
|---|---|---|
| 36 two-row transistor components of the 9B-made layouts: area | 3,323 um2 | 3,078 um2 (-7 %) |
| the same: tracks the router has to connect | 380 | 318 (-16 %) |
| all 127 transistor components of those layouts: area | 7,026 um2 | 6,782 um2 (-3 %) |
| style variants under Magic DRC | | 0 violations |
| fixed policy, 35 cells (its transistor arrays have one row): DRC- and LVS-clean | 35 | 35 |
| the same: total area | 15,255 um2 | 15,212 um2 (4 designs 5 to 8 % smaller: the router reuses one column lane; 31 unchanged) |
| fixed policy with two-row transistor arrays (`OLA_SCRIPTED_MOS_ROWS=2`), the 25 transistor designs: clean | 25 | 25 |
| the same: total area | 8,730 um2 | 8,349 um2 (-4.4 %; 24 designs smaller, by up to 23 %; `ota_5t` +0.6 %) |
| fixed policy, 3 PLLs: clean, area | 3 | 3, unchanged |
| `ota_5t` after layout: unity-gain bandwidth, phase margin | 26.50 MHz, 85.7 deg | 26.47 MHz, 85.7 deg |
| `opamp_miller`: unity-gain bandwidth, phase margin | 34.07 MHz, 83.1 deg | 34.02 MHz, 83.0 deg |
| `comp_strongarm`: delay at 10 mV, energy, offset | 403.7 ps, 287.9 fJ, -1.95 mV | 405.7 ps, 289.6 fJ, -2.05 mV |
| two-row arrays, `ota_5t`: unity-gain bandwidth, phase margin | 26.26 MHz, 85.4 deg | 26.22 MHz, 85.5 deg |
| two-row arrays, `opamp_miller`: unity-gain bandwidth, phase margin | 33.79 MHz, 79.7 deg | 33.78 MHz, 79.8 deg |
| two-row arrays, `comp_strongarm`: offset, correct decisions of 6 | -26.7 mV, 4 | -22.8 mV, 4 |

The first three simulated layouts are the fixed policy's one-row layouts, so they show the two-cut tracks only. In two rows the
amplifiers are the same in both generations; the comparator is poor in both (the fixed policy's router does not balance a
two-row latch; its one-row layout has -2 mV), a little less so with mirrored rows.
So the mirrored rows save area and routing work where a component has two rows, and the two-cut tracks cost the comparator
0.5 % of delay (wider metal over the devices) for half the via resistance; `skills/cmp/comparator.md` tells the model where
`vias='single'` is the better choice. Pictures of every style: `results/debug/generator_styles.html`
(`python3 scripts/generator_styles_html.py`); test: `tests/generator_styles_test.py`.

Into the skill packs (the model reads them per stage): which matching pattern for which accuracy, the reference device of a
mirror bank in the middle, bipolars 1 : N around the single one, one unit resistor, the edge effects of a row (diffusion end,
last poly line, well edge) and what they ask of rows and dummies (`skills/general/matching.md`); mirrored rows, two cuts and
0.8 um current wires (`skills/general/parasitics.md`); the supply / load / pair / tail stack of a differential stage
(`skills/amp/amp.md`); decoupling capacitor between pass device and load, bias bank (`skills/ldo/ldo.md`).

Not taken over: the twist itself (above); 45-degree corners and tapered width changes (the engine draws Manhattan rectangles);
shield wires and supply meshes as generator features (rule RT-21 already measures unequal coupling onto a matched pair; a mesh
belongs to the top level); ESD and latch-up structures (no pads in these designs).

## No wire past its last connection (2026-11-28)

A routed wire that runs on past its last via, pin or device track connects nothing. It is load on its net (about 0.15 fF per
um of met3), it occupies a routing track, and when it sticks out of the device area it makes the whole layout larger. The
layouts had a lot of it, from three sources:

| Source | Example |
|---|---|
| A worker draws a column the full height "to be safe", or longer than needed so that two matched nets come out equally long | `comp_strongarm` by DeepSeek: both input columns ran 12 and 14 um past their last via; one column stuck 8.6 um out of the top of the layout and alone made it 20 % taller |
| A wire or via that is attached at one place only | the same layout: a 15 um supply wire that touched its net at one end |
| The pin columns of a PLL block run the full block height so that the top level can reach them from either side (RT-17); the top level then uses each at one place | `pll_shi2007`: 2,467 um of the 12,436 um of wire in the finished PLL |

What was added, for every circuit type and at every level (cell, PLL block, PLL top level):

- **`Engine.loose_ends()`** measures it. Per complete net: a wire or via attached at one place only leads nowhere (and so does
  what then hangs on it alone); every other wire is needed between its two outermost connections and no further.
  An open net is left alone: it is still being worked on.
- **`Engine.trim_wires()`** cuts every wire back and removes what leads nowhere, in passes until nothing is left. The piece
  that stays keeps the minimum metal area. A net that would lose its connection or its pin is put back as it was.
- **`trim_wires` (tool, routing stage)** does that and keeps the matched pairs in balance: two nets of a pair often owe their
  equal length to dead ends of different size, so the net that lost more keeps as much of its cut-off end as the pair needs
  to be as equal as before. A trim that would add a DRC error is taken back.
- **Rule RT-23 (hard)**: no wire more than 0.5 um past its last connection. `check_rules` lists the wires and names the tool.
- **The flows run it themselves**: the cell and block flow at every routing gate (so the layout that the rules and the
  reviewer judge is already trimmed) and once more before sign-off; the PLL flow once at the end of top routing, where the
  pin columns of all blocks are cut back to the place the top level uses them. Inside a block the pin columns stay full
  height, because the top level still has to choose its side. The fixed-policy flows (`ola/scripted.py`,
  `tests/scripted_pll.py`) do the same.
- **Prompts and skills** (`ola/prompts.py`, `skills/general/parasitics.md`, `skills/general/matching.md`,
  `principles/04_routing.md`) now say: a column runs from its lowest to its highest track and no further; two nets are not
  made equal by running one of them on.

The only dead-end metal left is the deliberate kind, a tuning stub on the lighter net of a matched pair. `OLA_TUNING_STUBS`
sets how much of that is allowed:

| `OLA_TUNING_STUBS` | Stubs of `match_length` / `match_capacitance` and the ends that `trim_wires` keeps for a pair | Cost |
|---|---|---|
| `inside` (default) | only inside the layout outline | a pair that could only be made equal by metal sticking out stays unequal and fails RT-05 until both nets are routed alike |
| `any` | also sticking out of the outline (the behaviour before this change) | area: on `cc_2x2` one 2.2 um stub makes the cell 38 % larger (35.8 -> 49.2 um2) |
| `off` | none: the two tools refuse and `trim_wires` removes every stub | pairs are matched by routing alone |

Measured on finished layouts (`scripts/trim_before_after_html.py`, page `results/debug/trim_wires_before_after.html`; every
layout DRC clean in Magic and KLayout and LVS clean after the trim):

| Layout | Dead-end wire | Routed wire | Area |
|---|---|---|---|
| `comp_strongarm`, DeepSeek thinking off | 55.2 um | 472.6 -> 423.2 um | 566.6 -> 449.8 um2 (-21 %) |
| `comp_strongarm`, Qwen3.5-9B thinking off | 7.8 um | 891.1 -> 888.9 um | 1020.1 (same) |
| `ota_5t`, Qwen3.5-9B | 3.4 um | 141.2 -> 137.8 um | 322.8 -> 317.6 um2 |
| `opamp_miller`, Qwen3.5-9B | 3.5 um | 837.5 -> 834.0 um | 1956.8 (same) |
| `pll_schober2016` top level, DeepSeek thinking off | 344 um | 4,309 -> 3,965 um (-8 %) | 16,385 -> 16,323 um2 |
| `pll_shi2007` top level, DeepSeek thinking off | 2,467 um | 12,436 -> 10,063 um (-19 %) | 56,477 -> 56,357 um2 |

On the DeepSeek comparator the two input nets go from 6.1 to 4.7 fF each; its post-layout numbers barely move (delay at
10 mV 415.7 -> 413.0 ps, energy 277.5 -> 275.0 fJ, offset -7.35 -> -7.55 mV), because its offset comes from the two internal
nodes `XP` / `XN`, which really differ by 7 um of wire. Before, a dead end hid that from rule RT-05; now the rule reports it.
On the PLLs (`scripts/pll_resignoff.py <run> --trim`, same layout with and without the trim): `pll_shi2007` loses less of its
output frequency after layout, 254.4 -> 269.7 MHz with R+C (-27.1 % -> -22.7 % against the schematic), because its VCO
output nets drop from 44 to 34.5 fF; `pll_schober2016` stays where it was (557.2 -> 558.3 MHz), its VCO nodes are inside
one block and had no dead ends.

Fixed policy with the trim: 35 of 35 cells and 3 of 3 PLLs DRC and LVS clean (`logs/regress_trim.log`,
`logs/scripted_pll_trim_*.log`); total cell area 15,212 -> 15,067 um2 (ends shorter than 0.2 um are left alone). Four small common-centroid cells (`cc_2x2`,
`cc_aabb_1d`, `cc_abab_1d`, `cc_abba_1d`) now fail RT-05 under the fixed policy: their two gate nets differ by 2.2 um and
the stub that used to equalise them would stick out of the cell (the default no longer allows it).
Test: `tests/trim_wires_test.py` (a cell, a PLL block, a PLL top level, the three stub settings).

## LDO, bandgap, DAC and ADC designs, and what their first evaluation taught (2026-11-28)

Twelve designs from `Test_data/sky130-analog-designs` (paper circuits re-designed in SKY130A) were added: three LDOs
(`ldo_*`), three bandgap references (`bgr_*`), three current-steering DACs (`dac_chin1994`, `dac_wu2008`,
`dac_deveugele2006`) and three ADCs (`adc_*`). LDOs and bandgaps are flat cells (`run.py`); DACs and ADCs are hierarchies
of 770 to 2,660 devices (`run_pll.py`, config `HIER_LEVELS`). They are not part of the standard cell queue of a model
evaluation (`CELL_LEVELS` in `scripts/eval_model_job.sh` adds them).

| Step | Script | What it does |
|---|---|---|
| Layout labels | `scripts/ann_tools.py list / canon / dump / check / guide` | The dataset's label format (`annotations.json`, schema `pll_layout_ann_v1`: matched groups, guard rings, a class and routing rule per net, floorplan). The ADCs came labelled; the labels of the LDOs, DACs and bandgaps were written on 2026-11-28 and are checked against the netlist by `check` |
| Import | `scripts/import_sky130_designs.py` | `designs/<name>/` (flat `design.json`, `hier.json`, schematic sheets); parallel resistor units become devices; the transistors of a labelled matched group get one finger width |
| Labels for the agents | `scripts/layout_guide.py <name>` | `results/layout_guide/<name>_annotated.spice`, copied to `designs/<name>/constraints.spice` |
| Organised copy | `scripts/build_eval_set.py --force` | `/home/USER/Analog_layout/eval_set` (`adc/`, `bandgap/`, `dac/`, `ldo/` next to the earlier groups) |

What the engine had to learn to draw them:

| Addition | Why | Where |
|---|---|---|
| 5 V transistors (`g5v0d10v5`) | bandgaps at 3.3 V: their own diffusion, contact and tap layers, 0.33 um well enclosure, 0.37 / 0.76 um to the taps, 2.0 um between wells | `ola/flow/arraygen.py`, `ola/engine.py` |
| Poly resistors of any PDK width, parallel units | a delta-sigma ADC uses 1.41 um stripes and resistors of six parallel units | `Engine.res_cell`, `_gen_res`, the importer |
| Folded resistors | a 245 um resistor drawn as one stripe made a bandgap 393 um tall. A flat cell's resistor longer than `OLA_RES_FOLD_UM` (30) becomes a chain of equal stripes of about `OLA_RES_SEG_UM` (8), one unit length per poly type, so a ratio of resistors is a ratio of stripe counts. The stripe length is corrected by the PDK model so that the chain has the resistance of the one stripe (0.35 um xhigh-poly only; other types: L / k). The plan is kept in the layout state (`folds`). Not yet inside blocks of a hierarchy | `design.fold_plan / apply_folds`, `Engine.__init__` |
| Tap bars in tall arrays (generation 4) | a pass device of 7 or 11 rows is further than 15 um from its tap ring: 70 and 594 latch-up errors (LU.3) in Magic. A tap bar is laid between row groups of an array taller than 29 um | `Engine._gen_mos`, `gen` |
| Row counts near a square | shape tools offered at most four rows, so 400 fingers stayed a 250 um strip (utilization 0.05 to 0.34) | `Toolbox._row_counts` |
| Pad for a pin no device uses | a DAC's spare supply pin had no metal for its label: LVS pin mismatch | `Engine.pad_unused_pins` |

What the flow had to learn (each seen in a DeepSeek run of 2026-11-28, thinking off):

- A labelled matching group can have more than two devices or mix sizes; several places assumed pairs (three runs crashed).
  `Design.matched_pairs` pairs neighbours of one size; labels of sub-cells now apply to every instance in a flat run.
- A tool that fails three times with the same internal error ends the episode and is logged as `engine_fault`
  (one tool had failed 60 times in a row while the agent kept calling it).
- Many small repeated cells were merged into one block of 154 or 406 devices; merged groups are now packed into blocks of at
  most 40 devices (`hier.default_partition`; the PLL partitions are unchanged).
- A cell with 10 or more nets or 100 or more fingers gets the bus-style routing task (`auto_route` first), like a block:
  hand-routing two LDOs ended with 107 and 184 refused route calls and open nets.
- `auto_route` tries a net it left open once more with its column on the other side; the zero-length-wire refusal says what
  to send instead; a conflict with a MIM capacitor names its box (it fills met3 and met4).
- The best routing an episode had checked is put back when the episode ends worse (`restore_best_checked`): a block that
  passed every hard rule after one `auto_route` was then redrawn by hand for 40 calls and ended unusable.
- Pin columns inside a block are never trimmed; block texts name the kind of design (DAC, ADC), and blocks of a DAC no
  longer get the PLL skill pack.
- The interdigitation check of outside labels accepts runs that the finger counts force (a 1 : 4 : 16 mirror).

DeepSeek flash, thinking off, three rounds on the flat designs while the fixes went in (page
`results/debug/eval_deepseek_new_designs.html`):

| Design | Round 1 | Round 2 | Round 3 |
|---|---|---|---|
| `ldo_leung2004` | clean, 11,121 um2, utilization 0.35 | LVS ok, 70 latch-up errors, 7,865 um2 | clean, 5,376 um2, 0.66 |
| `ldo_yan2008` | 10 nets open | LVS ok, 594 latch-up errors, 8,953 um2 | clean, 30,743 um2, 0.25 |
| `ldo_rinconmora1998` | 3 nets open | clean, 184,339 um2, 0.06 | clean, 27,008 um2, 0.41 |
| `bgr_B21` | clean, 856,610 um2, 0.05 | LVS ok, 192 latch-up errors, 151,329 um2 | clean, 73,668 um2, 0.63 |
| `bgr_B22` | not drawable | stopped in floorplan | clean, 55,970 um2, 0.62 |

Clean = Magic DRC 0, KLayout DRC 0, LVS match. Fixed policy: 40 of the 41 flat designs clean (`logs/regress_fold.log`), all 35
earlier cells with unchanged rule results; `dac_chin1994` (757 x 524 um) and `dac_wu2008` clean as whole hierarchies.

Open: `bgr_B16` needs a diffusion resistor (`res_generic_pd`) the engine cannot draw; these designs have no post-layout
testbench inside this project (their own are in the dataset); a top-level arrangement call takes 200 s and more at 85 block
instances; one design derives 9,671 matched pairs from 1,024 identical current sources.

## The evaluation set is the source of the designs (2026-11-28)

`/home/USER/Analog_layout/eval_set` (`OLA_EVAL_SET`) holds every design, sorted by kind of circuit: `device_level/`, `amp/`,
`cmp/`, `dac/`, `adc/`, `bandgap/`, `ldo/`, `pll/`. Per design: `agent_input/` (what the agents read), `reference/` (reference
layout and results: the answers), `layout_guide/`. `designs/<name>` in this project is a link to the design's `agent_input/`;
the scoring and post-layout code reaches `reference/`, the reference flows and the layout scorer through `eval_set/tools/`
(`OLA_TEST_DATA` now points there). The read guard lets an agent tool read nothing of the set outside `agent_input/`
(`tests/test_sandbox.py`). `Test_data/` is only the place the designs were imported from (`OLA_SOURCE_DATA`); no run reads it.

| Task | Command |
|---|---|
| Check the links, that every design loads and that no reference is readable | `scripts/eval_set_tool.py check` |
| Add a design that was imported into `designs/<name>/` | `scripts/eval_set_tool.py add <name> <group>` then `index` |
| Rewrite `index.json` / `index.csv` / `README.md` of the set | `scripts/eval_set_tool.py index` |

A design of the set carries its layout labels as `agent_input/constraints.spice`, so a PLL is now always run with its labels
(before, only when `OLA_CONSTRAINTS` named `constraints_pll/`). Backup of the earlier `designs/` folder:
`results/_before_gen3_merge/designs_before_eval_set_move_20261128.tgz`.

## What the engine finishes by itself: open nets, pin labels, pin columns (2026-11-29)

The first DeepSeek runs of the four large DAC / ADC designs stopped with ten blocks "without a layout" after two attempts each
(about 30 million tokens per block). Looking at the twenty rejected layouts:

| What the rejected layout lacked | Attempts | Whose problem |
|---|---|---|
| nothing electrical: DRC clean, LVS match, but 2 to 10 pins had a short met3 column (rule RT-17) | 4 | flow: the layout was thrown away for something the engine can draw |
| 2 or 3 pins without a label, because the bus router answered "a column would connect to nothing" (the pin's only terminal lies behind another component) | 2 | router: no way around an obstacle |
| 3 Magic errors on Magic's own resistor cell of the minimum length (0.50 um) | 2 | tool: the generator and the deck of Magic disagree |
| one to eight nets in two pieces | 9 | router and model |
| DRC errors of hand-drawn wires over capacitors | 3 | model |

Six changes, none specific to a circuit type:

- **A last-resort router (`ola/maze.py`).** A grid of 0.1 um over the layout; per layer (met2, met3, met4) the nodes where a wire keeps
  the spacing to every other net and leaves no notch beside its own; A* with a cost per step, corner and via. The path is drawn
  with `Engine.route(extend=False)`, which checks each wire again and places the vias; a path the engine refuses is banned and the
  search repeated. It never runs over matched devices unless nothing else is free, and never on met3 / met4 inside a capacitor array.
- **`complete_routing` (tool and flow step, `Toolbox.complete_routing`).** (1) the pieces of every open net are joined by that router,
  (2) pins without a label get one, (3) in a block every pin gets its full-height met3 column: its own column lengthened, or a new
  one in the nearest free track, joined to the net by the router. Wires are only added. Magic DRC runs before and after, and the
  nets whose new wires stand at a new error are taken back. The flow runs it at every routing gate and before sign-off (as it
  runs `trim_wires`), the fixed policy runs it when `auto_route` leaves something open, and the model can call it. A resumed
  hierarchical run first tries it on the attempts of the earlier run (`PllRun._complete_old_attempts`) before it spends a token.
- **A narrow DRC waiver (`Engine._waive_min_res`).** Magic draws a poly resistor of l = 0.50 um, the minimum of the PDK, with a body of
  0.34 um and then reports that body as narrower than 0.35 um. KLayout accepts the cell. Exactly these boxes (0.01 um thick, on a
  stripe of l < 0.505 um) are listed under `waived` in the DRC result and not counted. `OLA_WAIVE_MIN_RES=0` counts them again.

- **Rip-up for a net with no path (`Toolbox._rip_up`).** A terminal under the met3 columns of other nets at minimum pitch, with other
  tracks on both sides on met2, has no legal path. `complete_routing` then takes out the nets whose wires stand on that terminal
  (at most five, never a supply), routes the open net first and routes the others again (bus router, then path router). Kept only
  when every net that was complete is complete again, no pin lost its label or column, and Magic DRC is not worse.
- **Wires at a DRC error are routed again (`Toolbox.reroute_at_errors`, at sign-off).** One net at a time through the bus router;
  kept only when the error count goes down and nothing opens.
- **A spacing rule the engine did not know (`Engine.conflicts`).** Two thin features that hang on one large piece of metal need the
  wide spacing between them (met3.3c). The bus router put a column over a capacitor's own plate 0.31 um beside the plate's tab,
  in the same place in four attempts of one block (`sha_cmfb`): 2 Magic errors each time, with LVS matching. Refused now.

Result on the ten blocks, with no model call: all ten have an attempt that ends clean (Magic 0, KLayout 0, LVS match, every pin
reaches both edges), in 5 to 50 s each: five by pin columns and labels or the waiver (`clkbuf`, `pairb_netp_half`,
`pairb_netn_half`, `sha_net`, `F6_CTRL_PC10`), two by the routing gate of a new attempt in which the step ran (`segl2`,
`F2_PA_AMP_LNA`), two by rip-up (`segl5`, `F6_CTRL_DL_S10`), one by the re-route at its DRC errors (`sha_cmfb`). Not every
attempt can be finished: of four rejected layouts of `F6_CTRL_DL_S10`, for example, the engine finishes one.

`tests/complete_routing_test.py` (25 checks) runs six cases from saved layouts in `tests/fixtures/complete_routing/`.

**Top-level tools were slow, not the model.** In the DeepSeek run of `dac_wu2008` (15 block layouts, 67 instances) one
`arrange_blocks` call took 450 to 530 s and one `pack_blocks` call 1,600 to 2,600 s, so the first floorplan round alone lasted two
hours. A profile of one arrangement (trial route of 105 nets): 37 % in `copy.deepcopy` of the whole layout state for the undo
point before each of 1,328 wires, 54 % in `Engine.conflicts`, which compared every new wire with all 3,400 shapes, 58,000 times.
Now `StateStore.checkpoint` copies by a pickle round trip, and `Engine.conflicts` takes its candidates from 40 um buckets of
the layout's shape list (`Engine._near`; long trunks and large plates in one list per layer). The answers are the same (checked
on random wires in the test, and the trial route of that arrangement gives the same wire length and the same list of nets).

## The top level of large designs: what five 800 to 2,700 device runs showed (2026-11-29)

The first DeepSeek runs of the large DACs and ADCs (47 to 137 block instances) reached the top level with every block
built, and then lost hours there. Six causes, all in the engine or the flow, none in the model:

| What happened | Cause | Change |
|---|---|---|
| The same 1 to 12 nets were "unroutable" in every arrangement of three designs; the run stopped after the whole floorplan stage with "the copied blocks do not reproduce the block geometry" | A block draws the tracks of its transistors from the matched net pairs of ITS design. The top-level design does not know a pair that exists only inside a block, drew two tracks in the other order, and the copied block wires missed them | `Top.load_block` keeps each block's pairs; `hier.instantiate` writes them on every copied component (`net_pairs`), `Engine._gen_mos` uses them. `PllRun._check_copies` compares all copies with the block layouts BEFORE the first arrangement (seconds) |
| A run ended with "the agents left nets open" for 2 of 105 nets | The channel router had no way for them; the last-resort path router (`ola/maze.py`) was only used inside blocks | `PllRun._complete_top` at every top-routing gate and before the run gives up (`complete_routing`, with rip-up, DRC-checked); the worker can call `complete_routing` at the top; `Top._path_route` closes failed nets at the end of `route_top` and of every trial route (at most 24 nets, 8 minutes) |
| A stopped run could only be repeated from the floorplan on | Nothing took over a routed top level | `--resume`: `PllRun._adopt_top` takes the agents' top-level layout of the earlier run (the state with the fewest open nets, only if the blocks are still the same layouts), completes it and goes to sign-off. No model call. Recorded as `top_routing.built_by = "agents (run ...), finished by the engine without a model"` |
| The floorplan loop never passed and kept the worst arrangement | TF-03 asked for blocks >= 60 % of the outline, which a design with 100 nets between 67 blocks cannot reach (47 % at best: the wires need the area). And the "best round" was chosen by the number of failed rules only, so an arrangement with open nets beat a fully routed one | TF-03 also passes when blocks + routing channels fitted to the tracks in use fill >= 80 % (`min_used_with_channels`). `_round_key`: nets not connected first, then hard failures, warnings, area. After the loop a fully routed arrangement the agents tried replaces one with open nets |
| The same `arrange_blocks` call was sent up to eight times in a row, each a trial route of 3 to 11 minutes | No memory of what was tried | `_tried_before`: an arrangement that was trial-routed in this run is answered from the record, with the note that nothing new was routed. A resumed run starts from the best arrangement the earlier run tried, also when that run never finished its floorplan stage (`_old_arrangement`) |
| One `pack_blocks` of the 137-block design ran for more than 3.5 hours | The shape list and its index were built again after every wire and after every rollback (5,900 times per trial route); a spacing check of a long column measured the distance to all 540 shapes of its buckets; `net_blocks` was computed 200,000 times; one `pack_blocks` trial-routes up to four proposals | `Engine._bump`: a new wire or via is appended to the cached list and index. After `rollback_last` the list of that earlier version is taken again (`StateStore.restored`, `Engine._tag_hist`). `Engine.conflicts` first drops every shape farther away than the largest spacing along x or y (exact). Long wires are indexed by bucket (`BIG = 64`). `Top.net_blocks` is cached. `pack_blocks` stops trying further proposals after 25 minutes (`OLA_PACK_SECONDS`) and lists them |

Three more changes came from testing the path router on a whole top level:

- **A search window.** On a layout larger than 150 um square the path router no longer builds its 0.1 um grid over everything
  (20 million nodes per layer, again for every attempt; the search hit its node limit before it arrived). It searches the
  area around the two nearest shapes of the two pieces, grown by 20 um, then by 60 um (`maze._windows`). A net of
  `dac_deveugele2006` that the track router had not routed at all (33 pieces) is closed in 26 to 41 s.
- **Via pads next to their own net.** A via pad stands out up to 0.04 um past the shape it lands on. A wire of the same net
  that ended 0.30 um beside that shape was then 0.26 um from the pad (met3.2 / met2.2). The own-net clearance of the grid
  includes the pad now (`OWN_PAD`), and `Engine._fill_pad_notches` fills the gap between two vias of one net that sit on
  the same wire closer than the metal spacing (a top-level via 0.24 um above a via of the block on the same pin column).
- **Checked where it counts.** Trial routes use the path router unchecked (`Top._path_route`: they only ask whether an
  arrangement can be wired). The real `route_top` completes with `Toolbox.complete_routing`, which runs Magic before and
  after and takes back a net whose new wires stand at a new error.

The same arrangement of `dac_deveugele2006` (69 instances) routed again by the track router: Magic DRC 8 -> 0, in 84 s.

A standalone script that assembled blocks without `OLA_BALANCE=1` drew them differently (the dummy-strip option). `Top.assemble`
now takes `gen`, `dummy_strips` and `cap_dummies` from the block layouts, so a top level can never be drawn with other
options than its blocks.

Measured on `dac_wu2008` (67 instances, 105 nets between blocks): the layout of the stopped run, adopted and completed by
the engine, signs off clean (Magic DRC 0, KLayout DRC 0, LVS 1358 = 1358 devices, 496 nets) with no model call. One
arrangement with its two trial routes: 296 s -> 81 s with the same outline (103,531 um2) and wire length (33,006 um); it was
1178 s before 2026-11-29. The fixed-policy regression is unchanged (40 of 41 flat designs clean), and
`tests/top_copies_test.py` checks the block copies, the incremental shape list, the rollback and the spacing check.

## A second way to draw a MOS component: the grid build (2026-11-29)

A scripted flow next to this project (`claude_results/non-skills/flow`: a hand-written placement plan per design, rows on a
0.46 um grid, a grid router on metal 1 to 4) laid out the same 50 designs. Its basic cells were smaller than the ones of
this engine's fixed policy (pairs 1.2 to 1.7 times, mirrors 1.16 times, the comparator 1.56 times), so they were checked with
this project's own runs, and what held up was taken over.

**The check.** Both sets of layouts through the same Magic / KLayout / netgen runs and the same testbenches
(`results/debug/grid_build_adoption.html`, `scripts/grid_build_report.py`):

- Area and node capacitance: the other flow is better. Its NMOS pair loses 6.3 % of its unity-gain frequency, the array
  build 10.8 %.
- Matching under wire resistance: not better. Its R+C netlists were written with `extresist tolerance 0.01` and
  simplification on (9 resistors for the pair), so its offset after layout read 0. Extracted with this engine's settings
  (`extresist simplify off`, about 110 resistors) the same layout has 45 uV of systematic offset (PMOS pair 140 uV); the array
  build has 0.3 uV (0.9 uV). The cause is the row itself: in `A A B B B B A A` the source columns of A carry one and two
  fingers, those of B two and two. Numbers from two flows compare only when they were extracted the same way.

**What was taken over.** The row generator, the geometry core and the grid router, unchanged (`ola/grid/mos.py`, `geom.py`,
`router.py`), and `ola/grid/cell.py`, which drives them from what the agents decide for a component (its rows of tokens)
instead of a plan per design:

- `set_style(component, build='grid')` (`Engine.style`, key `build`; default `array`). Rows on the grid with shared diffusion,
  one poly bar per run of fingers on one gate net, a tap strip between the rows. Every net of the component is wired inside
  on metal 1 / metal 2. Each net shows one pin bar on metal 2 over a tap strip, which the rest of the engine uses like a
  track; the wires inside are known to it as connected shapes of the net.
- The component's tap ring is drawn: the strip below the bottom row and the one above the top row are closed at both sides
  (no height added, about 1 um of width), and a second ring goes around that (the p+ ring a PMOS-only cell needs for its
  ground pin). The other flow draws no rings at all, only the strips above and below each row; the first version here did
  the same while the layout state still said "ring", so rule PL-03 passed on a ring that was not there. Now what the state
  says is what is drawn; a component without a ring (`remove_guard_ring`) keeps the strips only.
- `shape_options` lists the grid build with its real size beside the other styles. A component the grid build cannot draw
  (a model without a grid row, no room for the pin bars, wiring that does not close) is drawn as an array, and
  `Engine.grid_notes` says why.
- Fixed policy: `OLA_BUILD=grid` makes ONE component of all MOS rows of one polarity and body, the rows on the supply next to
  their rail, in two-finger units with the sources outside where the unit counts allow a common centroid
  (`scripted._grid_groups`). When every net is joined inside, no column is drawn at all; the pins get their labels.
- `skills/general/parasitics.md` tells the agents when to choose it.

**Result, fixed policy, 25 cells with transistors, all three ways DRC and LVS clean** (array and grid build with tap rings,
the other flow without):

| | other flow (no rings) | array build | grid build |
|---|---|---|---|
| sum of the areas, um2 | 5,585 | 6,647 | 6,508 (-2.1 %) |
| NMOS pair with tail: area, unity-gain frequency, offset from wire R | 88 um2, -6.3 %, 45 uV | 106 um2, -10.8 %, 0.3 uV | 107 um2, -7.1 %, 29 uV |
| PMOS pair with tail | 92 um2, -4.8 %, 140 uV | 158 um2, -10.3 %, 0.9 uV | 137 um2, -6.7 %, 135 uV |
| matched pair, 1-D | 23 um2 | 36 um2 | 33 um2 |
| NMOS mirror 1:4: area, ratio error from wire R | 78 um2, 0.10 % | 90 um2, 0.08 % | 99 um2, 0.16 % |
| 5-transistor OTA / telescopic OTA | 236 / 546 um2 | 241 / 685 um2 | 223 / 554 um2 |
| folded-cascode OTA | 723 um2 | 689 um2 | 789 um2 |
| StrongARM comparator: area, input offset, correct decisions of 6 (C extracted) | 339 um2, -9.4 mV, 5 | 528 um2, -2.1 mV, 5 | 400 um2, 12.9 mV, 4 |

Much of the other flow's smaller area was the missing rings: with its ring the grid-built NMOS pair is as large as the
array-built one (without: 97 um2). What remains of the grid build is less capacitance on the nets inside (the pair loses
7 % of its unity-gain frequency instead of 11 %) and less area where rows of several devices stack in one component (the
PMOS pair 14 %, the telescopic OTA 19 %). It is worse for current mirrors and cascode mirrors (9 to 32 % larger, and the
ratio moves more), for the folded-cascode OTA, and for the comparator as this policy places it: its offset of 12.9 mV is
larger than the 10 mV test input, so one of the two 10 mV decisions is wrong as well (no layout of the three decides at
1 mV; the requirement is 2 mV). So it is an option,
not the default. `tests/grid_build_test.py` builds both pairs (ring, DRC, LVS, pin bars, the fallback). The default build is
untouched: the fixed-policy regression is unchanged, 40 of 41.

**A limit found the same day, on `ldo_yan2008`.** The size list of `shape_options` builds every style to give real sizes, and since the adoption that includes the grid build. Its router's time grows faster than the finger count (128 fingers 4 s, 256 fingers 22 s), so the one call on the LDO's pass device (1,353 fingers) took 1,003 s where the same call took 11 s before. The grid build now refuses a component of more than 128 fingers (`GRID_MAX_UNITS` in `ola/engine.py`; the reason is kept in `grid_notes` and the array build is used); the call is back at 11 s.

Not done: grid components inside the blocks of a hierarchical design (not tried yet; a block needs full-height pin columns),
a route between two grid components that does not cross one of them (rule RT-06 fails on the amplifiers), wider wires
inside for supply and tail nets, and an agent run that chooses the build by itself (only the fixed policy was run).

## A post-route bench for the LDOs, and what it found first (2026-11-29)

Until now an LDO run ended with DRC, LVS and extraction only: `ola/postsim.py` had no bench for the level `ldo`. It has one now
(`_ldo_tb`), on the test conditions of the sized reference design (`eval_set/ldo/<name>/reference/paper_design/perf.json`:
supply, reference voltage, bias current, load range, output capacitor and ESR, edge of the load step). Four ngspice runs per
netlist: no load (PSRR, load sweep, line regulation), a slow load ramp whose node voltages start the full-load run (a plain DC
solve at full load can land on a latched second solution, above all on an extracted netlist), full load (PSRR, line regulation,
dropout), and the load step. The loop gain is not measured (the loop cannot be opened inside an extracted netlist).

**Check of the bench.** The schematic of `ldo_yan2008` on this bench against the reference's own numbers: VOUT 1.2023 / 1.1975 V
(1.2023 / 1.1974), IQ 23.5 uA (23.8), load regulation 0.0243 mV/mA (0.0241), dropout 130 mV (131), PSRR at full load
-53.1 / -28.4 / -17.5 dB (-53.1 / -28.2 / -17.4), load step -48.4 / +4.3 mV (-46.9 / +4.2).

**First result** (`runs/ldo_yan2008/20261129_142914`, DeepSeek, thinking off, DRC 0 / 0, LVS match, 9,440 um2):

| | schematic | extracted C | extracted R+C |
|---|---|---|---|
| largest load in regulation (VOUT within 1 %) | 200 mA | 200 mA | **2.6 mA** |
| output resistance, 10 to 25 % of full load | 0.012 ohm | 0.012 ohm | **3.7 ohm** |
| load step 0 -> 200 mA, undershoot | 48.4 mV | 53.9 mV | - |
| PSRR at 100 kHz, full load | -28.4 dB | -28.0 dB | - |

With capacitors only the layout is as good as the schematic. With the wire resistance it does not work as a regulator: the
whole 200 mA goes through one metal 3 column of 1.0 um (131 um long on VOUT, 122 um on VDD), about 200 times the
1 mA per um the requirement states. No rule of the gate measures this: the routing rules know matched nets, coupling and
length, not current. The next section is what was built against it. The full-load numbers of a view that leaves
regulation are reported as missing (`in_regulation_at_full_load` = 0), not as numbers.

`scripts/postsim_missing.py <run>` adds the simulation to a run that finished before the bench existed. The bench itself now
lives in the evaluation set (`eval_set/tools/ldo_testbench/bench.py`, test conditions per design in
`eval_set/ldo/<name>/reference/testbench/tb.json`), next to the bandgap bench; `ola/postsim.py` loads it from there. All three
LDO schematics reproduce their reference numbers on it. Its load sweep is a slow transient ramp: a DC sweep of the load fell
onto a latched solution on the schematic of `ldo_leung2004`.

## Nets that carry load current: a rule, straps, a sense wire (2026-11-29)

What the first LDO simulation showed is a class of error, not one design's: a net that carries tens of mA drawn like a signal
net. Five pieces, each general (any design, any level; they act when a design names a current).

- **The current is data.** `notes.net_currents_mA` in `design.json` ({net: mA}; `scripts/add_net_currents.py` writes it for the
  LDOs from the load range the requirement states, the import calls it), or the analysis agent declares it
  (`submit_analysis(net_currents_mA=...)`). `Engine.net_currents()` merges the two.
- **Room in the floorplan.** A transistor array with a drain / source net of 10 mA or more is drawn 9.2 um taller above and
  below its rows (`TRUNK_HALO` in `ola/engine.py`; `gen()["halo"]`). The room is part of the component's size, so every
  arrangement tool keeps it free without a new rule.
- **Straps.** `strap_net(net, component[, side, stripes, width, trunk])`: stripes of 5 um on met3 and met4 across the rows on a
  common raster (two nets alternate), via arrays to every track (a wire of 2 um or more gets as many cuts as its overlaps
  hold; ordinary wires keep at most four), a trunk of 8 um in the reserved room, the pin on the trunk. The side defaults to
  the one that faces the net's other components, the next net takes the other side. Strap shapes are marked and survive
  every router that takes a net out (`clear_routes(net, straps=true)` removes them).
- **A sense wire.** `sense_wire(net, component)`: the other components on a strapped net (the feedback divider, the
  compensation capacitor, the amplifier's supply branch) get a thin wire of their own that joins the trunk at the pin
  (`ola/maze.py`: the straps are obstacles on the way, the pin spot is the only opening, and the engine's automatic vias onto
  the strap are switched off for this wire). `auto_route` does all of it by itself, first: straps for every current net that
  has none, a column for the rest of the net, the sense join; so does the completion router of the gate.
- **Rules.** RT-24 (hard): on the R+C netlist, the resistance from the pin to all drains / sources together
  (`parasitics.load_paths`: each finger draws in proportion to its width) times the stated current at most 50 mV, and the part
  of that drop a sense terminal sees at most 10 mV. RT-25 (soft): metal width at the pin and via cuts against the current.

Measured on `ldo_yan2008` (200 mA, 1,353 fingers in 11 rows, the layout of the run above re-routed without a model):

| | thin columns (the agents' run) | straps, tap at the far end | straps, sense wire at the pin |
|---|---|---|---|
| pin to devices, VDD / VOUT | 3.46 / 4.15 ohm | 0.20 / 0.15 ohm | 0.20 / 0.17 ohm |
| sense error at 200 mA | 815 mV | 24 to 27 mV | 0.1 mV |
| largest load in regulation (R+C) | 2.6 mA | 200 mA | 200 mA |
| load regulation (schematic 0.024 mV/mA) | - | 0.164 | 0.026 |
| dropout at 200 mA (schematic 130 mV) | - | 199 mV | 196 mV |

Three things that cost time and are now in the code: a stripe that stuck out past its trunk blocked the sense wire's way in;
the engine's rule "a wire is joined to its own net wherever the two cross" tied the sense wire to the strap along its whole
length; and a tap that lands under the strap's via array is extracted as a tap somewhere else, so the wire arrives on the
trunk's own layer and touches it at the pin. What routing cannot remove is each finger's contact strip (about 40 ohm per finger,
0.04 ohm for a thousand) and the trunk itself: 0.15 to 0.2 ohm per net, about 65 mV of dropout at 200 mA.
`tests/current_paths_test.py` (18 checks, no model). The fixed-policy regression is unchanged, 40 of 41; its three LDOs are
single-row strips and now fail RT-24, as they should.

## The debugger agent and the performance loop (2026-11-29)

Until now the debugger was triage by rule: a ticket when a target was lost, written from the rules that failed. Two changes.

**When it acts** (`debug.degraded`, rule PS-10): a metric of the post-layout simulation that is more than 20 % worse than the
schematic with extracted C or with R+C, a target the schematic meets and the layout loses, or a metric that can no longer be
measured. Which way a metric is better comes from its name (`debug.SENSE`), dB values are compared as ratios, offsets by
size. One number, the loss, compares two layouts (`debug.perf_miss`).

**Who diagnoses** (`Run.diagnose`): a debugger agent, a third role beside worker and reviewer with the reviewer's read-only
tools. Its task is the evidence (`debug.evidence`): the degraded metrics per view, which view loses them (C alone:
capacitance; only R+C: resistance), the parasitics of the critical nets, the load-current paths, the matched pairs, the rules
still failing. It must measure before it concludes and ends with `submit_diagnosis`: causes with their measured evidence, the
stage that owns them, instructions that name tools and nets. That is the ticket; the owning stage and the later ones are done
again, and the new layout is kept only if it is clean and loses less. A second round starts from the layout that was kept
and is told what the first tried. Without a diagnosis the rule-based ticket is used. Its know-how is the `## debug` section of
the skill files (`skills/general/debugging.md`, `current_paths.md`, and the LDO, comparator and amplifier packs).

- `run.py <design> --target-rounds 2 --debugger-thinking on|off`: the debugger's model has its own thinking switch.
- `run.py <design> --debug-from <run>`: only the debugger's rounds, on the finished layout of another run (which stays as it
  is); two debuggers can so be compared on the same layout. `scripts/debug_flow_eval.sh` starts both variants,
  `scripts/debug_flow_report.py` writes the comparison (`results/debug/debug_flow_add/`).
- Hierarchical designs keep their order: every block is extracted and simulated alone inside the schematic of the whole design
  first (`debug.measure_block`, a ticket per block), then the top level (`debug.top_tickets`). The same agent now writes the
  diagnosis of a block (`ola/diagnose.py`, called from `PllRun._block_debug` and from the debug round after sign-off): it gets
  the block's measurement and the rule's triage, digs in the block's parasitics, and its causes, owner stage and instructions
  go into the ticket (the rule's instructions stay beside them; without a diagnosis the rule's ticket is used).
  `run_pll.py --debugger-thinking on|off`. `tests/block_diagnosis_test.py` checks the plumbing with a scripted stand-in for the
  model on the VCO of a finished PLL run; it has NOT been run with a real model on a whole PLL yet. Top-level tickets are still
  written by rule only. ADCs have their benches since the same day (next section); DACs have none yet.

### The comparison: debugger thinking on and off, on the same four layouts (2026-11-29)

Four base layouts (DeepSeek, every agent without thinking, no debugger round), then on each the debugger's two rounds twice:
its model with thinking off and on (`scripts/debug_flow_eval.sh`; pages in `results/debug/debug_flow_add/`: `index.html`,
`summary.md`, one page per run with every step). "Loss" adds up how far each simulated metric is beyond the 20 % of PS-10
(per metric: percent worse / 20, at most 10; a lost target at least 2; a metric that cannot be measured any more 10).

| Design | Base: degraded metrics, loss | Debugger, thinking off | Debugger, thinking on |
|---|---|---|---|
| `comp_strongarm` | 7, 42.9 (offset 0.05 -> 8.8 mV, delay at 1 mV 219 ps -> 10.4 ns) | round 1 (routing) not kept, round 2 (floorplan) kept: 6, 41.3; 45 min, 41.4 M tokens | the same: 6, 41.3; 41 min, 33.1 M |
| `ldo_yan2008` (200 mA) | 7, 15.1 (PSRR, dropout, line regulation with R+C) | two routing rounds, none kept; 32 min, 30.4 M | two routing rounds, none kept; 39 min, 20.7 M |
| `ldo_leung2004` (100 mA) | 9, 80.6 (out of regulation with R+C) | round 1 (routing) kept: 9, 72.1; round 2 not kept; 39 min, 33.6 M | none kept; 39 min, 41.4 M |
| `ldo_rinconmora1998` (50 mA) | 18, 160 (out of regulation with R+C: 7 mA of 50) | none kept (round 2 not clean); 64 min, 42.2 M | none kept (round 1 not clean); 60 min, 44.7 M |

Every layout stayed DRC- and LVS-clean. What the runs say:

- **The diagnosis is right, with thinking and without.** All 16 diagnoses were submitted in 4 to 9 model calls with measured
  numbers and the true cause: on the comparator the unequal latch nets (XN 72 um of wire, XP 43 um, 20 % capacitance
  mismatch); on `ldo_rinconmora1998` "the 50 mA power path was never strapped: VDD pin to device 215 ohm"; on
  `ldo_leung2004` "0.76 + 0.28 ohm in series with the pass device eats the 200 mV headroom". Thinking changed the wording and
  once the owner stage (floorplan first on `ldo_rinconmora1998`: "the 740-finger pass device is ONE 486 um row"), not the
  hit rate, at about the same token cost. The table shows no measurable advantage of thinking for the debugger.
- **The repair is what failed.** Of 16 rounds 3 were kept; 11 ended clean and not better, 2 not clean. The workers understood the ticket and called the
  right tools, and the tools did not deliver. Three defects, all found by reading these runs, all repaired:
  1. A supply net that carries the load current also feeds small bias devices. The automatic strapping gave trunk room and
     straps to the first component that touched the net and then skipped the pass device, because "the net has straps".
     Now `Engine.current_carriers()` names the transistors a load current flows through (drain and source both on current
     nets), only their component keeps trunk room, and straps are checked per component.
  2. The stripe raster of `strap_net` was the span that ALL tracks of the component share. A two-finger sense device in the
     same row as the 740-finger pass device made that 2.25 um: one stripe. The workers tried it 60 times ("no free slot ...
     1 of 1 slots are taken"). Now the raster is taken from the long tracks of the current nets.
  3. A worker passed `width: 100000` (meaning nm) to `route`; the call was not refused but computed, 35 s, 146 s, then for
     two hours until the run was stopped. Widths above 30 um are refused at once, with the unit and the right tool in the
     answer (`engine.check_width`).
- **With the three repairs and no model**, the same base layout of `ldo_rinconmora1998` is re-strapped by the tools alone
  (`strap_current_nets`, `complete_routing`): VDD pin to device 215.3 -> 0.30 ohm, VOUT 9.1 -> 0.37 ohm, RT-24 and RT-25 pass,
  Magic and KLayout DRC 0, LVS match, 43,218 um2. With R+C the regulator is in regulation at the full 50 mA (before: 7.1 mA),
  loss 160 -> 26 (7 metrics still more than 20 % worse, PSRR above 100 kHz and line regulation among them; dropout 187 -> 207 mV).
- **Still open.** `ldo_leung2004`: strapped on both sides and still 0.78 ohm on VDD (RT-24 fails at 78 mV); the estimate of
  the stripes is 0.06 ohm, so the resistance is somewhere a tool does not show yet. The debugger needs a breakdown of a
  current path by layer and segment (where the voltage drops), which `get_parasitics` does not give. `ldo_yan2008`: no round
  helped; the two debuggers named three different causes for the same seven metrics, which is a sign that the evidence is
  not sharp enough there. The comparator: both floorplan rounds were kept but gained 4 % of the loss; the offset is still
  6 mV. The eight debugger runs have NOT been repeated with the repaired tools (about 290 M tokens the first time).

Tests: `tests/current_carriers_test.py` (17 checks: the carriers of the three LDOs, both nets strapped on the one-row pass
device with more than 20 stripes each, by the automatic call and by hand in either order, widths refused at once).

## ADC benches: every block alone, then the whole converter (2026-11-29)

The three ADCs had no post-route simulation: a run ended at "DRC 0, LVS match". Their own transistor-level benches are in the
dataset (`Test_data/sky130-analog-designs/adc/flow/designs/<d>/`: `sim_adc.py <variant> sch|post <task>` with tasks for the
whole converter and for single cells). They are now part of the evaluation set and of the hierarchical flow.

**In the evaluation set** (`eval_set/tools/adc_testbench/`, README there):
- `scripts/import_adc_bench.py` copies the benches and the libraries they import (186 files) and rewrites the paths of the
  machine they were written on; `bench.py` runs one task on the schematic or on extracted netlists and builds, once, the model
  library the benches include (it is not shipped).
- `eval_set/adc/<name>/reference/testbench/tb.json`: the task table of a design. Per metric: where it is in the result, which
  direction is better, how much it may change (the dataset's limits: decision time 30 %, comparator offset 0.5 LSB, SNDR 3 dB,
  unity-gain frequency 25 %, phase margin 10 degrees, power 15 %; else the 20 % of PS-10; output codes must not change).
- Quick tasks (minutes): `dc` + `comp` (SAR), `func` + `comp`, `amp`, `boot` (pipeline), `loop2` + `cmp`, `oa` (delta-sigma).
  The sine and static tasks take hours on an extracted netlist and run only on request (`OLA_ADC_TASKS=dc,sine_nyq`,
  `OLA_ADC_FULL=1`).
- Check: on the schematic every quick task gives the dataset's reference numbers here (SAR: codes 673 / 673, timing margin
  51.53 %, slowest decision 4.582 ns; comparator 5.565 ns at 1 mV; pipeline: codes, stage gains, op-amp loop 68.38 dB /
  285.6 MHz; delta-sigma: comparator 271.9 ps, Opamp1 52.32 dB / 431.7 MHz; its limit cycle 69.4 MHz against 70.7).
  Control for the extracted path: the FLAT schematic of OpenLayout-A handed in as if it were an extracted netlist gives the
  schematic's numbers to the last digit, so port order, substrate node and probe names are handled right.

**In the flow** (`ola/adcsim.py`, `ola/hiersim.py`): the ADC benches have the functions of the PLL bench (`post_route`,
`module_sim`, `rules`, `table`), and `hiersim.of(design)` picks the module, so sign-off, the block check, the debugger and
the report use one code path for PLLs and ADCs.
- One number for a view: `performance_index` = 100 - 10 x (the largest share of its allowed change any metric used). 100 is
  the schematic, 90 a metric at its limit, 0 a lost function (a changed code, a metric that cannot be measured, a bench that
  no longer runs). The flow compares its change with RT-19 (a block alone) as it compares the output frequency of a PLL; the
  agents and the tickets get the metrics behind it with their values (`metrics_that_moved`).
- A block: the quick task of the whole converter with only this block extracted (`pllsim.module_netlist`, C and R+C), plus the
  block's own bench when the block is the layout of a cell that has one (the comparator, an op-amp).
- Rules at sign-off: PS-11 (the converter still converts: same codes, same number of compare pulses) and PS-10 (no metric over
  its limit). `skills/adc/adc.md` got a `## debug` section: which kind of metric points at which kind of net.
- `scripts/adc_block_check.py <run>` does all of it on a finished run without a model and writes
  `results/debug/adc_bench/<design>_<run>.md / .html / .json`. `tests/adc_bench_test.py`: 43 checks without a simulation.

**What it found on the two ADC layouts we have** (both were reported clean on 2026-11-29; no model was called for this):

`adc_vanelzakker2010` (SAR, run `20261129_080006`, 749 x 569 um). The converter does not convert after layout:

| Whole converter | Schematic | Extracted C |
|---|---|---|
| Output code (two conversions) | 673 / 673 | 640 / 640 |
| Compare pulses per conversion | 10 | 3 |
| Compare slot / time between compares | 11 ns / 20 to 40 ns | 41 ns / 170 ns |
| Slowest comparator decision | 4.58 ns | 4.98 ns |
| Energy per conversion | 3.31 pJ | 6.77 pJ |

The asynchronous loop runs about four times slower, so only three of ten bits are resolved in the conversion time. Blocks
first: 9 of 21 block layouts are over the RT-19 limit alone. The capacitor array changes the code (673 -> 684) with its own
wiring; the comparator alone gives code 640 (its own bench: decision at 1 mV 5.57 -> 9.40 ns, energy per comparison
46 -> 80 fJ); four of the five delay-line groups each lose a compare pulse or the last bits; the step-charging
capacitors (`tank`), `steplogic` and the bit latches each add 18 to 30 % energy. 12 blocks are within their limit. Between blocks, the
heaviest signal nets are the two nets of the step-charging capacitors (1.1 pF of wire each) and the two top plates (0.6 pF each).

`adc_prefasi2009` (delta-sigma, run `20261129_075553`, 204,137 um2). On the extracted converter the bench does not run: the
quantiser output has no edges, so the loop does not idle in its limit cycle after layout (PS-11). Blocks first: 4 of 28 block
layouts are over the limit alone. The quantiser comparator `teq_comp` is the one that stops the loop: with only this block
extracted the bench finds no edges either, and in its own bench the extracted comparator makes no valid decision and has
14.6 mV of systematic offset (schematic: 272 ps at 1 mV, -0.6 uV). Three blocks of the feedback path (`cml_dinv`, `cml_dmux`,
`cml2cmos`) each lengthen the delay of the second DAC by 23 to 35 % (limit 15 %), a quarter to four tenths of a clock period. The op-amps, the
resistors and the capacitor banks are within their limits (index 98 to 100). I have not looked at the comparator's waveforms;
the three measurements agree, which is why I read it as a layout fault and not as a fault of the hand-over.

**Limits.** No agent has run a debug round on an ADC yet: the tickets above are written by the rules (the debugger agent is
wired in the same way as for PLL blocks), and the sign-off of a whole agent run has not been exercised with these benches,
only `adc_block_check.py` on finished runs. A whole SAR layout needs about 16 minutes per extracted view for the quick task; an
R+C view of the capacitor array did not finish in 35 minutes and was stopped (quick tasks now have a one-hour limit per
netlist; the C-only view is used then). Output codes are judged as "must not change" at one DC input, which also flags a
1 LSB shift. `adc_ryu2007` has no finished layout to measure. The three DACs have no bench.

## Structure pictures as input, and a floorplan stage with several workers at once (2026-11-30)

### Pictures that show the structure (`scripts/prepare_arch_images.py`, `tools.view_picture`, `PllRun._with_diagram`)

A picture of the top level helps a floorplan only when it shows which block is connected to which and how the signal flows.
The top sheet that came with the ADC and DAC schematics does not: block symbols side by side, every connection by net label.
It is no longer given to the agents. A hierarchical design now has, in `designs/<name>/images/`:

| Picture | Kind | Where it comes from | Designs |
|---|---|---|---|
| `architecture.png` | `architecture` | the dataset's own drawing (`reference/paper_design/arch.png`): one box per function block with device counts and supply domain, every net between blocks as a line, the symmetry axis, the loops, layout notes. `images.json` holds the table "box of the drawing -> block instances of the netlist" from `arch.json` | the 3 ADCs |
| `paper_<figure>.png` | `paper_figure` | the circuit and block-diagram figures of the paper (`paper_arch/`), the figure of the whole circuit first. Figures of measurements and tables are left out by name; the die photo (`paper_layout/`) is a layout and is never copied | the 3 ADCs (7 or 8 each) |
| `top_block_diagram.png` | `block_diagram` | drawn from `hier.json` (`prepare_images.block_diagram`): one box per block instance, one arrow per net from driver to reader, feedback dashed | ADCs, DACs, PLLs |
| `<cell>.png` / `block_<cell>.png` | `schematic` | the device-level sheet of a cell: every device and every wire | all |

Flat cells (comparator, amplifiers, LDOs, bandgaps) keep their one sheet: it already shows every wire.

How the agents get them:

- **Top level** (architecture and top-floorplan stages, worker and reviewer): up to three pictures with the task, the architecture
  drawing, the main paper figure and the block diagram, whichever exist, with the box-to-instance table in the text.
- **A block's team** (analysis and floorplan of every block): the sheet(s) of its cell and ONE picture of the whole design, with the
  line "this block (instances ...) is in the box(es) ...". Before, a block's team saw only its own sheet.
- `view_schematic(cell)` takes a cell name, `architecture`, `block_diagram` or the name of a paper figure, and lists what there is.
- Checked with one request to `deepseek-flash` (two pictures of `adc_prefasi2009`, questions only the pictures answer: what drives
  the quantiser and through which nets, what is inside the frame "loop 2", the technology in the title, the block between the
  flip-flop and the RC filter in the paper's figure): four of four correct.

Note on what this gives away: `arch.png` is titled "floorplan for layout", and its notes say where the paper's die photo puts the
blocks. It is a drawing of the architecture, not a layout, but it is a floorplan hint; layouts made with it are not comparable
with layouts made without it when they are scored against the reference layout.

### The floorplan stage: several workers at once (`Run.floorplan_candidates`, `ola/fpcand.py`)

Before: one worker per round, a review after every round, up to 5 rounds. Now (cells and every block of a hierarchical design):

1. **Round 1**: `floorplan_candidates` (3) workers make a floorplan at the same time, each told a different way of working
   (`prompts.FP_DIRECTIONS`: one stack on one axis; matched stack with the large unmatched blocks beside it; let `arrange_options`
   search; follow the signal flow) and with a slightly different temperature.
2. The best one is put in place: fewest devices left out, fewest hard rules failing, fewest warnings, then the cost of `refine.py`
   (area with routing channel + half the wire estimate). **One** review, of that one.
3. If it does not pass: the workers all start from that best floorplan with the findings of the review and of the rule gate
   (`prompts.FP_OPTIMIZE`), with 0.7 of the step budget. A changed floorplan replaces the one in place when it is better by the rules,
   or no worse by the rules and at most 10 % costlier (a review's findings are often not what the rules measure). At most
   `floorplan_optimize` (3) such rounds; two rounds in a row in which no worker makes anything better end the stage.

Each worker is a **process of its own** (`python -m ola.fpcand <spec>`, folder `<run>/floorplan_candidates/r<round>_c<k>/` with its own
state, engine, toolbox and transcript). Threads would not do: the arrangement search of the floorplan tools is plain Python (70 to
120 s per call on an LDO), and three searches in one process wait for each other. The parent adds each worker's tokens, tool
counts and budget use to its own, and copies its episode and calls into the run's own logs (`fpcand.merge_logs`), so the
step-by-step page (`scripts/trace_html.py`) and the statistics show the workers like any other episode.

`--fp-candidates N` / `--fp-optimize R` (`OLA_FP_CANDIDATES`, `OLA_FP_OPTIMIZE`); 1 candidate = the earlier loop. If no worker
process gives a result the stage falls back to that loop. `tests/floorplan_candidates_test.py` (15 checks, no model).

Not changed: the **top-level** floorplan of a hierarchical design. There the model's time is small and the time goes into trial
routes (plain Python, minutes each on a large design); `pack_blocks` already tries several arrangements per call and keeps the best.
On the three PLLs that stage took 1 to 3 minutes of 60 to 100.

### What it did on seven designs (`deepseek-flash`, thinking off; `results/debug/eval_fp_candidates.{pdf,md,html}`)

`scripts/eval_fp_candidates_job.sh` (the comparator, the three LDOs, the three PLLs; switches as in the runs they are compared
with), `scripts/eval_fp_candidates_report.sh` (one PDF per design: new layout and earlier layout, each with DRC / LVS, size, run
time and the simulation table; the table and an HTML page with both). All seven new layouts are DRC and LVS clean.

| Design | Area um2 (earlier) | Run time (earlier) | Floorplan stage: time, rounds, result (earlier) | Tokens (earlier) | Post-route simulation, extracted R+C (earlier) |
|---|---|---|---|---|---|
| `comp_strongarm` | 571.5 (442.9) | 0:29:50 (0:32:26) | 6:27, 4 rounds, not passed (16:02, 3 rounds, not passed) | 28.9 M (15.4 M) | offset -1.25 mV (8.75), delay at 10 mV 428 ps (431), 263 fJ (246); 4 targets lost (5) |
| `ldo_yan2008` | 10,063 (10,531) | 0:33:02 (0:36:33) | 6:22, 1 round, passed (11:29, 3 rounds, passed) | 23.4 M (19.0 M) | dropout 190.6 mV (195.6), PSRR 1 kHz -49.0 dB (-47.9), output resistance 30.7 mohm (14.4) |
| `ldo_leung2004` | 7,398 (7,767) | 0:23:28 (0:14:38) | 7:38, 4 rounds, passed (2:49, 3 rounds, not passed) | 29.4 M (12.2 M) | still broken by the supply path: line regulation 292 mV/V (254), PSRR 1 kHz +0.7 dB (+0.7) |
| `ldo_rinconmora1998` | 25,821 (42,937) | 0:58:02 (0:35:06) | 28:11, 4 rounds, not passed (16:02, 3 rounds, not passed) | 44.8 M (28.2 M) | in regulation to 50 mA (7.1 mA), dropout 235 mV (not measurable), PSRR 1 kHz -37.9 dB (not measurable) |
| `pll_schober2016` | 15,810 (16,405) | 1:30:15 (1:31:02) | 8 block runs, 5 passed (14 runs, 10 passed) | 138.8 M (120.9 M) | output frequency -57.1 % (-58.7 %) |
| `pll_shi2007` | 67,441 (56,506) | 1:27:44 (1:29:26) | 12 block runs, 8 passed (16 runs, 8 passed) | 191.5 M (128.1 M) | output frequency -25.0 % (-27.1 %) |
| `pll_williams2004` | 174,724 (177,004) | 0:59:54 (3:47:38, thinking on) | 11 block runs, 6 passed (19 runs, 14 passed) | 156.1 M (141.1 M) | output frequency -34.1 % (-21.9 %) |

Earlier runs: the cells of 2026-11-29 17:51, the PLLs of 2026-11-28 (thinking off); for `pll_williams2004` the only finished DeepSeek
run is one with thinking on (2026-11-27), so its time is not comparable. Times and tokens of a resumed run are summed over its parts.

What the numbers say:

- **The floorplan stage got shorter where the first round passes or the stage is short anyway, and longer where it cannot pass.**
  `ldo_yan2008`: one round instead of three (6:22 against 11:29). `comp_strongarm`: 6:27 against 16:02, not passed either way.
  `ldo_leung2004`: it now passes (round 4), which took 7:38 against 2:49 of three failed rounds. `ldo_rinconmora1998`: four rounds
  of 5 to 11 minutes each without passing (28:11 against 16:02); a round lasts as long as its slowest worker, and here the
  arrangement search dominates.
- **The whole run did not get shorter.** Without `pll_williams2004`, the six runs add up to 5:22 h against 4:59 h before. The
  floorplan is 19 to 49 % of a cell's run; routing with sign-off and simulation is the larger part (11 to 16 minutes per cell).
- **Tokens went up**: 613 M for the seven runs against 465 M (+32 %); cells +23 to +141 %. A floorplan that fails all four rounds
  costs twelve worker episodes instead of three (a block: about 20 M tokens in that stage alone). `pll_shi2007` used up a
  150 M cap in the block stage; its resumed continuation took 4 of its 12 blocks from the run of 2026-11-28 (a resumed run
  finishes failed blocks from the attempts of any earlier run), so the design was run again from scratch with a 300 M cap and
  that run is the one in the table. With the two superseded parts the evaluation used about 790 M tokens.
- **A floorplan that passes in the first round: 14 of 35 stages (4 cells, 31 block runs); by the last round: 21 of 35.** Of the
  14 that did not pass, 9 ended with a hard rule still failing (utilization FP-04, aspect ratio FP-05, labels FP-17, matched group
  in one component FP-02, symmetry FP-08), 5 on the reviewer alone. More workers do not help with a rule none of them can meet.
- **Layout quality**: areas are 1 to 40 % smaller on five designs and larger on two (comparator +29 %, `pll_shi2007` +19 %); `ldo_rinconmora1998` is
  smaller but 623 x 41 um (the aspect-ratio rule fails, as before). The post-route numbers move within the run-to-run spread,
  except `ldo_rinconmora1998`, which now regulates with the wire resistance in (the strap repairs of 2026-11-29, not this change).
  `ldo_leung2004` is as broken as before, and all three PLLs still lose more than 20 % of their output frequency.

Settings after this evaluation: workers of an improvement round get 0.7 of the step budget (in the first 31 stages 64 of 123 such
workers ran into the step limit or went in circles, while every worker whose floorplan then passed had used at most 0.68). The
runs in the table were made with the full budget in every round, except `pll_shi2007` (0.7).

Found on the way (1): a block component in the grid build was drawn with two pin bars exchanged when copied to the top level (the
bars are given out in the order of the net NAMES, and the pins have other names there). `pll_williams2004` stopped at the copy
check; the copy now carries the block's names (`net_alias`, `tests/grid_copy_names_test.py`) and the run was resumed.

Found on the way (2), open until the supply-path work of the same day (see "The supply path of a pass device" below, which
closes the `ldo_rinconmora1998` part): `tests/regress_all.py` (fixed policy, no model) gave 39 of 41. `bgr_B16` fails LVS on pin matching
(as in the agent runs). `ldo_rinconmora1998` ends with VDD in two pieces (the pass device on one side, everything else on the
other; the last-resort router reports "no free path on met2 / met3 / met4"). The fixed policy stacks everything in one column
with the 484 um pass device across the top; my reading, not yet confirmed by a picture, is that the output trunk of the straps
of 2026-11-29 along its lower edge leaves no layer to reach the supply strap on its far side. The agents' floorplan of this
design in the run above does not have that shape and is clean.

### Why three workers were not faster, and what was changed (2026-11-30, second pass)

The first evaluation above gave the same run time as before. Per round and worker (`tool_calls.jsonl`, `llm_calls.jsonl` of the
candidates) the reasons were:

1. **A worker is an episode of 20 to 50 model calls, and a round waited for the slowest of three.** In `ldo_rinconmora1998` round 1
   the three workers took 77 s, 180 s and 642 s. Three at once therefore took as long as one before, or longer (round 1 of the
   four cells: 87 / 356 / 184 / 645 s; the first worker of the one-worker runs: about 130 / 304 / 53 / 391 s).
2. **On the LDOs the time was the arrangement search, not the model**: 150 to 560 s per worker in `arrange_options`, and a worker
   that lists the options and then applies one ran the same search twice (240 s + 240 s in one case).
3. **Improvement rounds mostly cannot pass**: all 12 comparator floorplans failed the utilization rule, all 12 of
   `ldo_rinconmora1998` the aspect-ratio rule, and the stage spent four rounds on it where it had spent three.

What was changed (all of it for cells and for every block of a hierarchical design):

| Change | Where | Effect |
|---|---|---|
| The arrangement search keeps the geometry of a component and the clearance of a pair in a memo while the shapes of a set stay as they are (85 % of its time was building the cache key of `Engine.gen` 700,000 times) | `Engine.frozen()`, `Toolbox._arrange_search` | 8 to 16 times faster with the same answer: 11.7 -> 1.4 s (`ldo_leung2004`), 47 -> 3.0 s (`ldo_yan2008`), 75 to 240 -> 2.7 s (`ldo_rinconmora1998`, which no longer runs into the time limit) |
| One search per content: the answer is stored by a hash of the layout state without the boxes, in a folder shared by the workers of a run; a search another worker has under way is waited for | `Toolbox._arrange_cached`, `<run>/arrange_cache/` | listing the options and applying one is one search; 16 of 39 searches of the finished workers in the four runs below were answered from the store |
| A round ends on the first floorplan that meets all hard rules (and, in an improvement round, can take the place of the one in place); the workers still running are stopped | `Run._run_candidates`, `floorplan_first_pass` | `ldo_yan2008`: round 1 in 56 s instead of 356 s |
| When all workers but one are done, the last one gets 1.3 times the time the round has taken, at least 20 s more | `floorplan_straggler` | a round is no longer as long as its slowest worker |
| An improvement round after which as many hard rules fail as before is the last one; its floorplan is not reviewed again | `floorplan_stop_no_gain` | the stage ends after 2 rounds instead of 4 when no worker can mend a rule |
| The reviewer of a cell stage is told when a quarter of its calls is left and again before the last two | `Run.review` (`wrap_up`) | a review that ends without a verdict fails the stage whatever the layout is like: 2 of the first 4 floorplan reviews of the day were lost that way (15 % of the floorplan reviews of the PLL runs) |
| A worker process ends when the run that started it is gone | `ola/fpcand.py` | no orphan workers after a stopped run |

A stopped worker has no floorplan; its tokens and calls are counted from its logs. `OLA_FP_FIRST_PASS=0`, `OLA_FP_STRAGGLER=0`,
`OLA_FP_STOP_NO_GAIN=0` switch the three rules off.

**The first rerun showed what the stop rule costs when the ranking is coarse.** `ldo_rinconmora1998` ended its floorplan stage after
two rounds with a floorplan of 486 x 260 um (126,000 um2, 16 % used): in round 1 it had been taken before one of 486 x 96 um
because it failed two hard rules and not three (it was symmetric). With four rounds the earlier run had time to recover from such
a pick; with two it did not, and the router then took 23 minutes in two calls. Two repairs:

- **Ranking** (`Run._fp_key`): hard rules that make it no floorplan at all (a device left out, an overlap, labels not followed)
  still count first. Floorplans that fail only the rules with a measured limit (utilization FP-04, aspect ratio FP-05, symmetry
  FP-08) are ranked by cost, 1.5 times as much per failing rule, not by the number of failing rules.
- **Guard** (`Run._fp_search_guard`): when the stage ends without a pass, every option of the arrangement search on the components
  in place is measured with that ranking, and the best one replaces the floorplan in place if it is better (now a matter of
  seconds). On the loose comparator floorplan of `tests/arrange_options_test.py`: 680 -> 488 um2, and the symmetry rule passes.

`tests/floorplan_candidates_test.py` (29 checks: which worker ends a round, the straggler rule with stand-in processes, the stop
rule, the ranking), `tests/arrange_options_test.py` (memo and store give the same answer, another worker's toolbox reuses it, a
lock left by a stopped worker is taken over, the guard).

**Result on the four cells** (`deepseek-flash`, thinking off; `scripts/eval_fp_fast_report.sh` ->
`results/debug/eval_fp_fast.{pdf,md,html,json}` and one PDF per design with the three layouts). All four are DRC and LVS clean.
In brackets: three workers with every round waiting for all (2026-11-29 23:34) / one worker per round (2026-11-29 17:51).

| Design | Floorplan stage | Result of the stage | Run time | Area um2 | Tokens |
|---|---|---|---|---|---|
| `comp_strongarm` | 2:52 (6:27 / 16:02) | not passed, 2 rounds, FP-04 at 0.51 (not passed, 4 rounds / not passed, 3 rounds) | 0:28:50 (0:29:50 / 0:32:26) | 375.8 (571.5 / 442.9) | 26.8 M (28.9 / 15.4) |
| `ldo_yan2008` | 3:19 (6:22 / 11:29) | passed in round 2 (round 1 / round 3) | 0:32:32 (0:33:02 / 0:36:33) | 10,052 (10,063 / 10,531) | 23.4 M (23.4 / 19.0) |
| `ldo_leung2004` | 3:27 (7:38 / 2:49) | not passed, 2 rounds, FP-17 (passed in round 4 / not passed) | 0:23:56 (0:23:28 / 0:14:38) | 7,168 (7,398 / 7,767) | 25.3 M (29.4 / 12.2) |
| `ldo_rinconmora1998` | 3:56 (28:11 / 16:02) | not passed, 2 rounds, FP-05 and FP-08 (not passed, 4 rounds / not passed, 3 rounds) | 0:33:05 (0:58:02 / 0:35:06) | 31,170 (25,821 / 42,937) | 31.9 M (44.8 / 28.2) |
| **Sum** | **13:34 (48:37 / 46:22)** | | **1:58:23 (2:24:21 / 1:58:42)** | | **107.4 M (126.5 / 74.7)** |

`ldo_rinconmora1998` is the run with the repaired ranking (started 08:49); the other three ran one hour earlier without it. The
stopped first run of that design is `runs/ldo_rinconmora1998/20261130_080030` (no sign-off).

- **The floorplan stage takes 3 to 4 minutes on every cell**, 72 % less in sum than with three waiting workers and 71 % less than
  with one worker. Floorplan quality is the same on three designs (utilization 0.51 / 0.87 / 0.75 against 0.50 / 0.88 / 0.73);
  `ldo_rinconmora1998` is 30,300 um2 at the end of the stage (23,200 with four rounds, 37,800 with one worker).
- **The whole run is 18 % shorter than with three waiting workers and as long as with one worker.** The floorplan stage is now
  11 % of the run; routing with sign-off and simulation is 61 % (1:12:45 of 1:58:23; 56:15 and 44:20 in the two earlier sets).
  The routing review did not pass in any of the 12 runs, and the stage runs 3 to 5 rounds of 80 worker calls until it stalls
  (5 / 3 / 4 / 3 rounds here, 3 each before). Run time is decided there now, not in the floorplan.
- **The price of the stop rule**: `ldo_leung2004` passed its floorplan in round 4 yesterday and ends after round 2 today with the
  labels rule (FP-17) still failing. Its final layout is not worse for it (7,168 um2 against 7,398, same post-route result).
- **Tokens** fall by 15 % against three waiting workers and stay 44 % above one worker per round.
- **Post-route** (extracted R+C): comparator offset 3.15 mV (-1.25 / 8.75), five targets lost (4 / 5); `ldo_yan2008` dropout
  198.4 mV (190.6 / 195.6); `ldo_leung2004` as broken as before (line regulation 262 mV/V); `ldo_rinconmora1998` in regulation to
  50 mA, dropout 213.9 mV (235.1 / not measurable), PSRR at 1 kHz -41.6 dB (-37.9). Within the spread of these runs.

Not measured: the PLLs with these changes (their block floorplans use the same code).

### Where the routing stage loses its time: an analysis of the 12 cell runs above (2026-11-30, no new runs)

39 routing rounds in the 12 runs (comparator and three LDOs, three runs each). The stage is 173 minutes of their 381.

**The review never passes because the rule gate fails, not because of the reviewer.** The gate failed in all 39 rounds, always on
the same four hard rules; the reviewer agreed in every review that gave a verdict. Opens, shorts, LVS, DRC and pins passed in
every round. Over every stored run of these four designs the routing stage has passed 0 times in 48.

| Rule | Fails in | What is measured | Why it does not pass |
|---|---|---|---|
| RT-21, a matched pair couples equally to aggressors (0.15 fF) | 36 of 39 | 0.16 to 0.65 fF, 3.7 to 5.0 fF on `ldo_rinconmora1998` | passed only in one LDO run (0.07 fF); on the LDOs it is applied to pairs that are not symmetric (below) |
| RT-05, matched nets of equal length (5 %) | 31 of 39 | LDOs 6 to 139 %; comparator XP/XN 8 to 55 % | the LDO pairs come from the designer's labels, which ask for equal length "between the pair drains and the mirror drains"; the check compares the whole nets, and they have different fan-out (`ldo_yan2008` N1: 5 terminals, N2: 3). On the comparator, whose pairs are symmetric, it passes in 5 of 11 rounds |
| RT-06, no metal over matched devices (0 um2) | 31 of 39 | 0.2 to 20 um2; 3,683 um2 on `ldo_rinconmora1998` | most of it is drawn by the engine: crossings of `auto_route`, and the VOUT straps over the pass device that RT-24 asks for (the two rules contradict each other there) |
| RT-24, voltage drop on a load-current net (50 mV) | 13 of 39 | `ldo_leung2004` VDD 76 to 78 mV in every round of every run | already strapped by the engine; no round changes it. This one is real: it is the design whose post-route simulation is broken |

**Rounds after the first buy almost nothing.** In 10 of 12 runs the layout that goes on is the one of round 1. In 6 of the 9 LDO
runs every measured number is the same in every round. Two of 27 later rounds bettered the score: one for real (comparator, round 3:
RT-05 mended, XP/XN to CLK 0.63 -> 0.16 fF), one only by the count (`ldo_leung2004`: one warning fewer, while the pair went from
8 % to 54 % apart and the metal over matched devices from 6.7 to 19.9 um2; the score counts failing rules and does not look at
the numbers). Rounds 4 and 5 (two runs) changed nothing.

**What the later rounds do**: no worker episode of the 39 ended with `finish_stage` (33 used all 80 calls, 6 went in circles). In a
later round 51 of the 80 calls are `get_net_info`, 26 are `route`, and the rules are checked less than once per episode; the
episode ends worse than it began and the layout is put back (23 restores in 27 later rounds). The unchanged layout is then
reviewed again, with a new post-layout simulation.

| Share of the routing stage | Time | |
|---|---|---|
| rounds 2 and later | 58 % | 26 % of the whole run time and 31 % of all tokens of the 12 runs |
| rounds 3 and later | 32 % | 15 % of the run time, 18 % of the tokens |
| worker, model calls | 39 % | |
| reviewer's `simulate` (run in every review) | 18 % | |
| rule gates of the harness between the calls | 20 % | |
| reviewer, model calls | 9 % | |

What follows from it (the first is done, see the next section): (1) end the stage when a round leaves the failing rules and their numbers as they were,
and do not review or simulate a layout that was put back; (2) make the three rules passable or meaningful (RT-05 and RT-21 on the
segment the designer names or on symmetric pairs only; own load-current straps exempt from RT-06, and a router that keeps off
matched components); (3) rank rounds by the measured numbers.

### A stage ends when a round changes nothing (`Run.loop`, `PllRun._loop`, `stop_unchanged`; 2026-11-30)

The first of the three measures above, for every stage loop of a cell and for the top-level loops of a hierarchical design:

- after a round, the layout as it is judged gets a signature (`state.layout_signature`: components, wires, vias and pins by net,
  layer and place; no ids, no history) and the failing hard rules with their measured values another (`state.failing_signature`);
- a layout that was reviewed before (the worker's changes were put back) is not measured, reviewed or simulated a second time: the
  rule results and the review of that round stand;
- a round after which the layout is such a one, or after which the same hard rules fail with the same values, ends the stage
  (`ended_by: nothing_changed` in the record). A stage without a failing hard rule ends this way only when the layout itself is
  unchanged, so a layout changed after a reviewer's findings is still reviewed again.

`OLA_STOP_UNCHANGED=0` switches it off. `tests/loop_unchanged_test.py` (13 checks, stand-in worker, gate and reviewer). The top-level
loops of the hierarchical flow have the rule too (signatures: the partition, the block positions, the top-level routing); no
hierarchical design was run with it.

**Four cells again** (`deepseek-flash`, thinking off; `scripts/eval_rt_stop_report.sh` -> `results/debug/eval_rt_stop.{pdf,md,html,json}`,
one PDF per design with three layouts). All four DRC and LVS clean. In brackets: the runs of the same morning without the rule /
the runs of 2026-11-29 23:34.

| Design | Run time | Routing stage | Routing rounds, how it ended | Area um2 | Tokens |
|---|---|---|---|---|---|
| `comp_strongarm` | 0:18:10 (0:28:50 / 0:29:50) | 9:50 (19:52 / 16:28) | 2: round 2 put back (5 / 3 rounds) | 445.4 (375.8 / 571.5) | 14.9 M (26.8 / 28.9) |
| `ldo_yan2008` | 0:23:20 (0:32:32 / 0:33:02) | 9:19 (16:52 / 14:00) | 2: round 2 put back (3 / 3) | 10,138 (10,052 / 10,063) | 26.4 M (23.4 / 23.4) |
| `ldo_leung2004` | 0:24:21 (0:23:56 / 0:23:28) | 16:02 (16:23 / 10:55) | 4: rounds 2 and 3 changed the layout, round 4 put back (4 / 3) | 7,279 (7,168 / 7,398) | 25.9 M (25.3 / 29.4) |
| `ldo_rinconmora1998` | 0:20:51 (0:33:05 / 0:58:02) | 7:52 (19:39 / 14:52) | 2: round 2 put back (3 / 3) | 37,746 (31,170 / 25,821) | 26.2 M (31.9 / 44.8) |
| **Sum** | **1:26:43 (1:58:23 / 2:24:21)** | **43:03 (1:12:45 / 56:15)** | | | **93.3 M (107.4 / 126.5)** |

- **27 % less run time than the same morning, 40 % less than the evening before; routing 41 % shorter; tokens 13 % down.** Three of
  the four routing stages ended after the worker's episode of round 2 (116 to 145 s, its changes put back, no second review).
- **A round that does change the layout goes on as before**: `ldo_leung2004` ran four rounds (round 2 mended RT-05).
- **Placement**: five component loops (four of `ldo_rinconmora1998`, one of `ldo_yan2008`) ended the same way, not passed. Which
  designs pass the placement stage did not change (comparator and `ldo_leung2004` yes, the other two no, as in both earlier sets).
- **Quality**: within the spread of the earlier sets. Extracted R+C: comparator offset 2.15 mV (3.15 / -1.25), five targets lost
  (5 / 4); `ldo_yan2008` dropout 189.4 mV (198.4 / 190.6); `ldo_rinconmora1998` dropout 225.0 mV (213.9 / 235.1), PSRR at 1 kHz
  -39.7 dB (-41.6 / -37.9); `ldo_leung2004` as broken as before (line regulation 489 mV/V against 262 / 292). The floorplan stage
  passed on three designs this time (comparator for the first time in these sets); that is not this change.
- **What the rule can cost**: in the comparator run of the morning the round after a put-back round brought the one real gain
  of 27 later rounds. With the rule that run would have ended one round earlier. One run per design here; times vary by about
  five minutes from run to run.

### The supply path of a pass device: every row on a track, the pin at the middle of the trunk (2026-11-30)

`ldo_leung2004` lost its regulation at full load in every post-route simulation (line regulation 250 to 490 mV/V, supply rejection
at 1 kHz +0.7 dB), and RT-24 measured 76 to 90 mV on VDD in every round of every run. The R+C netlist, solved for 1 A through the
pin, showed where: a quarter of the source nodes of the pass device sat at 1.9 ohm, the rest at 0.3 ohm.

| Cause | What it was | Change | Effect on `ldo_leung2004` (saved layout, straps redrawn, no model) |
|---|---|---|---|
| The bottom row had no supply track | The pass device is three rows of 133 fingers. In the compact style the strips of the ring's net run straight into the tap ring in the bottom row, without a track. The ring's net is VDD, the source of the pass device: a third of the fingers had no track for the current straps to land on and were fed through the ring alone | A transistor array that carries a load current through the ring's net keeps a track of it in every row (`Engine._gen_mos`: `ring_hot`) | VDD 77.0 -> 26.5 mV at 100 mA; RT-24 passes; dropout 242 -> 205 mV; line regulation 292 -> 52 mV/V |
| One track and 254 via cuts per current net | 334 cuts are needed for 100 mA at 0.3 mA per cut (RT-25) | Two tracks per current net over the fingers (`MosArray` `fill`, `FILL_TRACKS`) | 24.7 / 28.1 mV (VDD / VOUT); 513 cuts, RT-25 passes; line regulation 31 mV/V. Every track the finger holds (four per net) gave only 23.8 / 26.9 mV for an R+C netlist of 7,200 resistors instead of 3,200 and a sign-off simulation of 759 s instead of 267 s: not taken |
| The pin at the end of the trunk | `strap_net` put the pin nearest to the net's other components, for VOUT at the end of a 77 um trunk | The pin of a strapped net stands at the middle of its trunk; the sense wire carries no current and goes there | 23.5 / 23.1 mV; dropout 196 mV; line regulation 10.8 mV/V; supply rejection at 1 kHz -9.2 dB; sense error 0.2 mV |

**What is left is not wiring.** Of the 23 mV per side, about 16 mV is the contact between the diffusion and its strip: 585 ohm per
cut on p+ in the extraction rules, 31 ohm per strip of a 6.7 um finger, 200 strips side by side. Supply and output together drop
47 mV, and the circuit has 49 mV between its dropout in the schematic (151 mV) and the 200 mV the bench leaves it at full load.
The layout now regulates there, with little loop gain left: -8 dB of supply rejection at full load against -49 dB in the
schematic. More than that needs a wider device or more headroom, which is the design's, not the layout's.

**Found on the way: a guard ring on the wrong net.** In the first run with these changes a floorplan worker added a p+ ring on VDD
around the pass device. A p+ ring taps the substrate; the layout came out with VDD and VSS as one net, LVS failed, and no wire
showed why (the engine's short check looks at wires). `Engine.validate_component` now refuses a p+ ring on a net that is not tied
to the substrate in the netlist, and an n+ ring of a PMOS component on a net other than its body, and names the net to use.
Checked against the last layout of 40 cell designs: 132 components accepted, only that one refused.

**Four cells again** (`scripts/eval_supply_fix_report.sh` -> `results/debug/eval_supply_fix.{pdf,md,html,json}`). All four DRC and
LVS clean (`ldo_leung2004` is the second run, with the ring check). In brackets: the runs of 10:05 the same day, before the change.

| Design | Drop VDD / VOUT (RT-24) | Dropout at full load | Line regulation at full load | Supply rejection, 1 kHz, full load | Area um2 |
|---|---|---|---|---|---|
| `ldo_leung2004` (100 mA) | 23.9 / 23.2 mV (90.5 / 44.0) | 196.1 mV (271.1) | 11.8 mV/V (488.5) | -8.4 dB (+0.7) | 8,954 (7,279) |
| `ldo_yan2008` (200 mA) | 28.5 / 29.3 mV (35.0 / 31.0) | 183.0 mV (189.4) | 1.88 mV/V (1.94) | -50.2 dB (-49.7) | 10,487 (10,138) |
| `ldo_rinconmora1998` (50 mA) | 13.8 / 12.1 mV (26.6 / 19.4) | 204.6 mV (225.0) | 5.3 mV/V (8.8) | -43.2 dB (-39.7) | 34,877 (37,746) |

- `ldo_leung2004`: load regulation 0.035 mV/mA (0.73), quiescent current at full load 16.8 uA (-769 uA: the old layout was out of
  regulation there), load-step overshoot 7.6 mV (25.1). RT-24 and RT-25 pass for the first time on this design.
- `ldo_yan2008`: the sense connection is 6.1 mV from the pin (4.4 before; the limit is 10), and load regulation is 0.056 mV/mA
  (0.047). The middle of the trunk is further from the divider than its end was.
- `comp_strongarm` has no net above 10 mA and is drawn as before; its run of this set is the worst of the day (offset 29 mV,
  4 of 6 decisions right, P and Q 46 % apart in length). Its routing differs from run to run by that much.
- **Run times of this set are not comparable**: other users' jobs put the machine at a load of 160 to 246 (14 in the morning),
  and the worker of `ldo_yan2008` answered 70 calls of its second routing round with 8,192 tokens each. Runs took 23 to 55 minutes.
- `tests/current_paths_test.py` (model-free, `ldo_yan2008` from a floorplan): tracks of both current nets in every row, pins at
  the middle of their trunks, RT-24 passes (28.9 / 29.3 mV, sense error 0.1 mV), DRC and LVS clean.
- **The fixed policy (no model) on the three LDOs**, where the pass device is one row across the whole layout. Before the
  change its supply was never strapped there: one row is the bottom row, so VDD had no track at all and reached the device
  through the ring, 23 ohm and 2.3 V at 100 mA, in a layout that was DRC and LVS clean (RT-24 failed). With the track the supply
  is strapped, its trunk on the far side of the device and the trunk of VOUT along the near side on met3 and met4; the supply
  of the small components then found no way to it ("no free path on met2 / met3 / met4", the message `ldo_rinconmora1998` had
  given since 2026-11-29). Under the other trunk only met2 is free, and the search does not join a track of its own net
  end-on. `Toolbox._join_track_of_strapped` does that as the last resort of a sense join: on met2 onto the nearest track of
  the net, where a stripe of the other net lies above. After it:

  | Fixed policy | DRC | LVS | Drop VDD / VOUT | Before |
  |---|---|---|---|---|
  | `ldo_leung2004` | 0 / 0 | match | 25.7 / 25.1 mV | clean, VDD not strapped: 2,334 mV |
  | `ldo_yan2008` | 0 / 0 | match | 43.7 / 43.8 mV at 200 mA | clean, RT-24 failing |
  | `ldo_rinconmora1998` | 0 / 0 | match | 12.4 / 11.9 mV | VDD open, LVS failing |

  A first attempt at this check ran while the machine was at a load of 240 and ended in router time limits; the table is from
  a rerun at a load of 33.

## After the placement: compaction, and an optimisation round after routing (2026-11-30)

Until now a component could not move once the floorplan stage was over. The floorplan arranges all components at once (rows
and stacks about one axis); the placement works inside fixed boxes; the routing takes the placement as frozen. Two things
followed: room that the floorplan left stayed empty (in `ldo_leung2004` of 12:21 the capacitor and the divider stood beside
the pass device with a band of 123 x 24 um below it almost empty: 8,699 um2, 61 % occupied), and a net that came out long
because its components stood apart stayed long. The area round after sign-off could only do a whole stage again.

**The search** (`ola/compact.py`). A move is one component to one new place. Places tried: against every side of every other
component at the required clearance (with room for the columns of shared nets when side by side) and aligned with its edges.
A resistor or capacitor component is also tried in other shapes: other row counts, and without its dummy units when it has
no matched devices (rule FP-12). For the wire goal a component can take another slot of the row it stands in. An option is a
chain of up to six moves found greedily; every step is measured with the floorplan rules and a step that makes a hard rule
fail that passed before is not taken (a reshaped component also against its placement rules). Two goals: `area` (the outline
at least 2 % smaller) and `wire` (named nets 10 % shorter, the outline no larger). 1.5 to 25 s per search.

**New tools.**

| Tool | Stage | What it does |
|---|---|---|
| `move_options(goal, nets, apply)` | compaction; routing rounds that allow moves | the measured options; `apply=n` puts one in place |
| `move_component(component, x, y)` | the same | one component to a new place; refused with the nearest free place when it would overlap; three identical refusals end the episode |
| `pull_in_wires(net)` | routing | wires outside the outline of the components: the routes are removed net by net and the net is joined again by the shortest free path; a net that does not join, adds a DRC error or does not make the outline smaller is put back |
| `make_array`, `shape_options`, `arrange`, `arrange_options`, `align` | now also compaction | `make_array` there only for resistor and capacitor components |

In a routed layout a move removes the wires of every net on the moved component and of wires that cross its new place; the
answer lists the nets to route again. Current straps stay, and a component under a strap never moves.

**The steps in the flow** (`ola/workflow.py`; both for every cell and every block of a hierarchical design).

1. `Run.compaction`, between placement and routing. Boxes larger than their content shrink to it. While the search has an
   option, a worker gets a round with the options in its task (at most `compaction_rounds` = 2). There is no reviewer: the
   round is kept if the outline is at least 1 % smaller, or no larger with 5 % less estimated wire, and no hard floorplan
   rule fails that passed before; else the layout is put back and the step ends.
2. `Run.routing_moves`, after the routing loop. First the engine pulls in the wires that lie below or above the components,
   and since 2026-12-01 also a band of wires beside them when it costs 5 % of the routed area or more (`compact.SIDE_SHARE`;
   columns beside the components are how this flow routes, but beside a tall outline they are the expensive side)
   (as it trims and completes at every gate), kept only if DRC, LVS, connectivity and pins are as clean as before, no more
   hard rules fail and the outline is not larger; a second try leaves the matched pairs alone. Then, when a net is long
   because of the placement and a move shortens it, or a move makes the outline smaller, or the wires still add a tenth to
   the outline, a worker gets one round (26 calls) with the move tools. Kept only if the routed outline is 2 % smaller, or
   the long nets 10 % shorter, or all wire 3 % shorter, with the same cleanliness test.
3. The area round after sign-off now writes a compaction ticket when single moves still make the outline 5 % smaller: the
   placement is kept, compaction and routing are done again.

`OLA_COMPACTION_ROUNDS=0` and `OLA_ROUTING_MOVE_ROUNDS=0` switch the steps off.

**Measured** (deepseek-flash, thinking off; all layouts DRC- and LVS-clean; pages in `results/debug/Area_routing_opti/`).

| Case | Without | With | Change |
|---|---|---|---|
| `ldo_leung2004` from the loose floorplan of 12:21 (`--resume-floorplan`), routed outline | 8,936 um2 | 6,834 um2 | -23.5 % |
| the same, routed wire | 4,137 um | 3,645 um | -11.9 % |
| `ldo_leung2004`, fresh run, routed outline | 7,226 to 8,936 um2 (four runs today) | 7,589 um2 | within the spread |
| the same, estimated wire in the compaction step | 539 um | 342 um | -37 % |
| `opamp_miller`, fresh run, routed outline | 1,935 um2 | 1,915 um2 | -1 % |
| the same, routed wire | 1,100 um | 876 um | -20 % (the optimisation round alone: 991 to 876) |
| wires pulled in on seven finished layouts, no model | | six smaller | area -1.1 to -11.8 %, wire up to -13.7 % |

What the runs showed. From a loose floorplan the compaction round takes a quarter of the area in 38 s. On a floorplan that
is already compact (the fresh runs: 76 to 80 % occupied) no single move gains much and the run-to-run spread of the floorplan
is larger than the step. The pull-in is the dependable part: loops of 40 to 60 um around the cell are replaced by about
10 um. The worker's own moves in a routed layout paid once in three rounds (one changed nothing, one left a net open and was
put back). The compacted LDO measures better in line regulation and supply rejection and worse in load regulation: the
search ranks by outline and estimated wire, not by performance.

Not done: a resistor or capacitor block reshaped to fit the top-level floorplan of a hierarchical design; the fixed-policy
regression over all designs with the steps on. Tests: `tests/compaction_test.py` (stored layouts: options, moves, rip-up,
routing clean after compaction), `tests/compaction_flow_test.py` (both flow steps with a stand-in worker);
`scripts/pull_in_eval.py` applies the engine step to finished runs.

### Top level: a block of resistors and capacitors in another shape (2026-12-01)

At the top level of a hierarchical design a block was a finished layout of fixed size. The largest blocks are usually the
passive ones (in `pll_shi2007` the two loop-filter blocks are 52 % of the block area), so their shape decides how well the
outline can be filled. Two tools for the top floorplan worker (`ola/pllflow.py`):

| Tool | What it does |
|---|---|
| `block_shapes(block, target_w, target_h)` | the other shapes of a block whose components are all resistors or capacitors: every combination of the shapes of its components (other row counts, an unmatched array without dummy units), side by side or stacked; never larger than now, never a strip of more than 4 : 1; smallest first, among them the best fit to the target |
| `reshape_block(block, option)` | the block's own team lays it out again in that shape: the components are put in the new shape and place, the agents route and sign off (the cell flow from its routing stage). Clean with every pin on a full-height column: the new layout replaces the block and the arrangement in place is fitted again. Otherwise the block stays. At most two per block and run (`reshape_per_block`) |

Blocks with transistors keep their layout. An area round that is rejected puts reshaped blocks back with the earlier
sign-off. In a cell the same thing is the compaction step above (`make_array` on resistor and capacitor components).

Measured on `pll_shi2007`, deepseek-flash, thinking off, resumed from the run of 2026-11-30 14:09 (block layouts reused):
the worker reshaped `LF_S` (a capacitor of 3 units inside 12 dummy units and its resistor) from 85 x 137 um to 85 x 28 um.
First sign-off: DRC 0 / 0, LVS match, 290.3 x 183.2 um = 53,195 um2 against 61,940 um2 (-14.1 %); output frequency against
the schematic -21.5 % (extracted C) and -25.5 % (R+C), against -24.9 % and -29.7 %. Four block re-layouts took 38 to 139 s
and 2.0 M tokens together. Without a model (`tests/reshape_block_test.py`: the block routed by the bus router) the packed
outline goes from 61,046 to 49,407 um2.

What the run showed: the first version listed shapes by fit to a target, and the worker asked for 100 x 100 um and made a
block larger; shapes that are larger than the block are no longer offered. The worker also reshaped `LF_C2` to its only
other shape (94 x 160 um, 0.6 % larger, inside the 2 % tolerance of the estimate) and back again: two block runs without a
gain. The floorplan review did not pass in three rounds; the flow went on with the arrangement in place.

### Routing: what a wire may run over, and long nets routed again (2026-12-01)

Until now no wire ran over a matched component, also not that component's own nets, and the rule (RT-06) counted any metal
there. Nets therefore left a differential pair or a latch to a column in a channel and came back. Three changes, the same for
every cell and every block (blocks are laid out by the cell flow):

| What | Where | Rule |
|---|---|---|
| A matched component's **own nets** may run over it | `Engine.keepouts(net=...)`, `auto_route`, the maze router (`maze.join`, keep-out level `"own"`), the met4 jumpers of `Engine.route` | RT-06 (hard), new form: 0 um2 of nets that do not belong to the component; its own nets cover the two devices of every matched pair equally (cover per finger within 10 %, `Engine.cover_balance`, `max_cover_diff_pct` in `principles/rules.json`) |
| The two nets of a matched pair go over their component as a **pair of columns** | `auto_route`: when one column alone covers one device more than the other, the other net's column is tried at the mirror place and then at the fingers nearest to it, and the pair is kept when the cover is equal (A B / A B A B: the mirror place; A B B A: the neighbouring finger) | RT-06, RT-05 |
| **Clocked / noisy nets against sensitive nets** (matched pairs, bias, nets the design marks sensitive) | `Engine.net_class`, `Engine.crossing_conflicts`: an aggressor column takes a place 1 um or more from sensitive columns and not along a sensitive track on the next layer when such a place exists; the `route` tool says at once when a wire breaks this or RT-06 | RT-10 (soft) now also counts a clocked / noisy wire that lies along metal of a sensitive net on another layer for more than 5 um; the measured coupling stays RT-21 / RT-22 |
| **Long nets routed again** | `Toolbox.shorten_nets` (tool for the routing worker, and an engine step of `Run.routing_moves` after the wires are pulled in): a net whose routed wire is 1.3 times the span of its terminals and 4 um longer is taken out and joined again by the shortest free path, first with its own matched component open to it | kept per net only if connected, a tenth shorter, pin kept, RT-06 met, no longer run along the other class, outline not larger, DRC no worse; the step as a whole under the keep test of the optimisation round |

Resistors, unmatched devices and (on met2, under the plates) capacitors could be crossed before and still can; the texts the
agents read now say so and say that it is usually the shortest way. Switches: `OLA_ROUTE_OVER_OWN=0`, `OLA_SHORTEN_NETS=0`.
`scripts/reroute_eval.py` routes the same placement with the engine alone, switches off and on, and signs both off: on the
placement of `comp_strongarm` (Qwen3.5-9B run of 11-30) the wire goes from 404 to 379 um and RT-05 and RT-06, which failed, pass.
Test: `tests/route_over_own_test.py`. Results: `results/debug/Area_routing_opti/index.html`, section 7.

### Wire width: kept when the engine routes a net again, and widened where resistance is the problem (2026-12-01)

- **Kept.** The width a net was routed with on purpose (`route(..., width)`, `auto_route(widths=...)`, supplies 0.6 um) is
  remembered in the layout state (`Engine.note_width` / `net_width`). The engine's own routers draw the net with it again:
  the path router (`maze.Grid`: `complete_routing`, `pull_in_wires`, `shorten_nets`), the pin columns and `auto_route`.
  Before, such pieces came back 0.30 / 0.40 um wide.
- **Changed.** `widen_net(net, width)` (routing worker; the debugger names it when a result is good with extracted C and bad
  with R+C) redraws every route of a net on its centre lines with another width, 0.3 to 2.0 um. A route with no room is
  routed again elsewhere with that width; what cannot be widened stays as it was, so the net is never open. Current straps
  (`strap_net`) are not touched.
- **By itself.** After the routing loop (`Run.routing_moves`) supply nets above the RT-20 limit (25 ohm from the pin to the
  devices, measured on the R+C netlist when there is one) are widened, kept only if that resistance drops by 15 %, the outline
  is not larger and no more hard rules fail. Switch: `OLA_WIDEN_NETS=0`.

### Digital parts as synthesized standard-cell blocks (2026-12-01)

A sub-circuit of a PLL, ADC or DAC that is plain synchronous logic need not be drawn transistor by transistor.
`skills/digital/README.md` holds the rule (what may be synthesized, what only at modest speed, what stays custom: PFD,
prescaler, comparators, asynchronous SAR logic, clock generators, retiming latches, switch drivers, the last high-speed mux).

| Piece | Where | What it does |
|---|---|---|
| Templates | `skills/digital/templates/*.v`, `tb/`, `index.json`, `check.sh` | 19 parameterised Verilog-2001 modules with self-checking testbenches: PLL (`div_int`, `div_prog`, `sdm_mash111`, `afc_cal`, `lock_detect`, `dlf_pi`), ADC (`pipe_dec`, `sar_logic`, `cic_decim`, `therm2bin`, `deser`, `cal_acc`), DAC (`therm_dec`, `dwa`, `dsm2_dig`, `nco`, `rstring_dec`), common (`spi_regs`, `sync_fifo`). `USE_RESET = 0` for a host without a reset net. A small model picks a template and sets parameters; it writes no Verilog |
| Synthesis, place and route | `ola/digital.py`, stage scripts in `skills/digital/flow/` (sky130 versions of the OpenROAD flow skills) | yosys to `sky130_fd_sc_hd`, OpenROAD floorplan / placement / clock tree / routing on met1 and met2, export through Magic, Magic DRC and netgen LVS against the cells expanded to transistors. `build(...)` returns a macro: every pin a full-height met3 column (`pin_x` / `pin_order` choose where), own supply columns, optional p-tap ring tied to its ground, no met4 / met5. `shapes()` lists the outlines it can take |
| Into the design | `ola/apr.py`, `PllRun.t_digital_candidates`, `t_synthesize_block` (architecture stage) | `digital_candidates` lists the sub-circuits that are technically plain logic (1.8 V minimum-length transistors, one supply pair, no matched or bias nets) with their boundary nets, the templates and the rule. `synthesize_block(instance, template, params, ports, tie, unused)` builds the macro and replaces the sub-circuit's transistors in the flat design by the transistors of the standard cells: LVS, extraction and the post-route simulation of the whole design then work as for any block. The block is ONE block of the partition, a noisy one for the floorplan rules |
| In the engine | `Engine._gen_macro` | a component of kind `macro`: a pre-built Magic cell with its pin columns as terminals and its metal as obstructions |
| Shape and pins follow the floorplan | `block_shapes` / `reshape_block`, `align_block_pins`, `PllRun.align_apr_pins` | a synthesized block is placed and routed again in another outline, or with its pin columns above / below the pins of the same nets on the neighbouring blocks (done once by the flow after the floorplan stage; kept only if clean and the top-level wire is not longer). The cells stay the same (`keep_netlist`), so the design's netlist does not change |

What it is not: a proof that the template does what the transistors did. The checks are the template's testbench and, after
layout, the bench of the whole design. `run_pll.py <design> --resume <run> --digital` keeps the partition and the block layouts
of an earlier run and only adds the digital decision. Tests: `tests/digital_flow_test.py` (the flow alone),
`tests/apr_flow_test.py` (a divider of `pll_shi2007` synthesized, put in, packed, pins aligned, routed and signed off, no model).

### What the first agent runs with synthesized blocks showed, and what was changed (2026-12-01)

Four runs (`pll_shi2007` and `adc_prefasi2009`, deepseek-flash and Qwen3.5-9B, thinking off; `results/add_digital_flow/`) each
resumed a finished run with a digital-only architecture round. The agents chose the right template in all four. The runs also
showed where a resumed hierarchical run loses time and tokens that have nothing to do with the change it was started for. None of
the fixes below knows the design or the circuit type; each has a test.

| What happened | Why | What is done now | Where, test |
|---|---|---|---|
| The R+C view of a design with a synthesized block "does not oscillate" (19 uA) | Magic extresist named the ground net after a node inside a standard cell and left `VSS` out of the port list: the bench had no ground | the R+C netlist gets the ports and net names of the C netlist of the same layout (the devices are the same, in the same order) | `ola/engine.py rc_ports`; `tests/rc_ports_test.py`. Finished runs: `scripts/rc_view_again.py <run>` |
| After `synthesize_block` succeeded, the worker called it 15 more times | the replaced sub-circuit is no longer in the hierarchy tree or the candidate list, so the reviewer took it for still hand-drawn and failed the round | `digital_candidates`, `get_hierarchy`, `get_partition` and `get_designer_notes` begin with what is synthesized and DONE; a repeated call is told so, a wrong instance name gets the list of names | `PllRun._apr_done`, `_apr_hint` |
| A reused block was simulated again in the bench of the whole design (25 blocks, 7 to 60 min each) | the result was kept in the run that made it, not with what it depends on | the module-level simulation is stored under `runs/_cache/module_sim/<design>/` with a key made of what it reads: the extracted C and R+C netlists (as sets of elements; capacitors to three digits), the block's connection, the schematic result, the bench record and scripts, the simulation code. Any run, resume, debugger round or reshape that arrives at the same netlists takes the result. `OLA_MEASURE_CACHE=0` switches it off | `ola/debug.py cached_module_sim`, `bench_fingerprint`; `tests/measure_cache_test.py`. Checked on a real block: second pass from the cache, same numbers as the run's own record |
| ... and two extractions of one layout did not give the same netlist | Magic writes the capacitors in another order each time; the correction of doubly counted node capacitance summed in file order (dust of 1e-6 fF came and went) | an exact sum, five digits, nothing below 1e-3 fF | `ola/engine.py rcfix` |
| A block was drawn again by its agents (31 min, 26.7 M tokens) although no device of it had changed | one of its nets no longer left the block (its only outside user had become a synthesized block), so the pin lists differed | a finished layout serves a block with the same devices and FEWER pins: the pin label is taken off, the dead end of its column trimmed, DRC, LVS and pin access checked (6 s on that block). A new pin still needs a new layout | `ola/pllflow.py block_reuse`, `PllRun._without_pins`; `tests/block_reuse_test.py` |
| The resumed run started its floorplan from nothing (52 min instead of 22) | the arrangement of the earlier run named blocks that no longer exist | the earlier arrangement is adapted: blocks that are gone are taken out, the new ones stand where the first of them stood | `PllRun._adapt_arrangement` |
| An area round spent 83 min on another shape for a 14 x 36 um resistor block in a 178,627 um2 layout (0.9 % smaller, not kept); another made the layout 23 % larger | nothing told the agent what a block shape does to the WHOLE layout | `block_shapes` lists `layout_area_change_pct_estimate` per option (all blocks packed again with the block in that size, no routing: 0.2 s for 12 blocks, 4 s for 37). In an area round `reshape_block` refuses an option that estimates less than half of what the round needs (`OLA_AREA_MIN_GAIN`, 2 %); `force=true` overrides | `PllRun._pack_estimate`, `_layout_gain`, `_reshape_worth`; `tests/area_estimate_test.py`: four real reshapes, the two that helped (-30 %, -13 %) are let through, the two that did not are refused |
| An area round would have accepted a smaller layout without any performance number | when the post-layout simulation gives no number the check was skipped, not failed | a bench that exists and gives no number on the layout ends the area rounds ("the function comes first"); `--area-blind` does them anyway, and every round records `performance_checked` | `PllRun.debug_area` |
| The pins of a synthesized block faced the first floorplan, not the last | pin alignment ran once, before top routing | it runs after every later floorplan too (debugger and area rounds) | `PllRun.align_apr_pins` call sites |

Measured in the four runs and still open: the synthesized deserializer of the ADC is a tenth of the hand-drawn area but the
converter draws about 0.56 mW more with it; the open-loop PLL bench does not exercise the divider at all, so its function is
checked only by the template's own testbench; the extracted ADC as a whole does not run in its bench with or without the
synthesized block (the comparator block alone stops it, known since 2026-11-29).

### A block over its limit: the cause is measured, not estimated (`debug.wire_c_ablation`, 2026-12-01)

A block ticket used to name the nets a rule of thumb suspected (wire against device capacitance, RT-18). Now the debugger
measures the cause before it writes the ticket. The block's module-level simulation is run again on the C-only netlist, each
time with the wire capacitance of one group of nets left out (`debug.without_wire_c`; the devices, their dummies and junctions
stay). The groups hold for any circuit (`debug.ablation_groups`): everything; each feedback loop inside the block
(`checks.loop_nets(groups=True)`: a latch, a cross-coupled pair, a ring); all loop nets, the loop of the whole design through
the block included; the signal nets with the most wire; the rest. The runs go in parallel and through the simulation cache.

| Verdict | Meaning | First line of the ticket |
|---|---|---|
| `wire_capacitance` | the smallest group whose wire, left out, brings the block inside RT-19 | cause `wire_capacitance_measured` with the nets, their wire and pin boxes; floorplan owns it when the pins are far apart |
| `not_wire_capacitance` | with ALL wire capacitance left out the block is still over the limit | cause `not_wire_capacitance`: look at dummies, devices, wire resistance; shorter wires will not help |
| `spread` | all wire out restores it, no single group does | cause `wire_capacitance_everywhere`: a compact floorplan first |

It runs once per measurement of a block that is over its limit and is about to get a ticket (`PllRun._ablate`, block rounds and
top rounds); `OLA_ABLATION=0` turns it off. Measured:

| Block | Before | All wire out | Groups | Verdict | Time |
|---|---|---|---|---|---|
| `pll_schober2016` VCO (ring) | -54.39 % | +0.33 % | loop nets +0.5 %; 6 heaviest -9.09 %; others -50.09 % | 6 nets | 30 s |
| `adc_prefasi2009` comparator | bench does not run (-100) | -2.75 | latch loop (7 nets) -25.27; SR-latch loop (4 nets) does not run; both loops (11 nets) -6.67; all loop nets (21) -2.88 | 11 nets | 457 s |

The comparator is why the whole converter gave no post-layout number: with the wire as drawn (90 um and 18 fF on each latch
node, 117 and 128 um on the outputs `Q` and `QB`, whose pin columns run the height of the block) the latch does not finish
its reset in half a clock period and repeats its last decision. Evidence and the picture: `scripts/adc_cmp_probe.py`,
`results/add_digital_flow/adc_tone_check/cmp_probe/`. The lesson is in `skills/cmp/comparator.md`. Test: `tests/ablation_test.py`
(`--real <run> <block>` for the whole measurement).

### A sine in, bits out: the functional check of an ADC layout (`scripts/adc_tone.py`, 2026-12-01)

The quick ADC task of the flow has no input signal (a zero-input record). `scripts/adc_tone.py run <design> <out> sch
<view>=<netlist> ...` runs the dataset's tone record on the schematic and on any netlist of the whole converter (a whole
extraction, or the schematic with one block extracted as the block measurement writes it) and KEEPS the waveforms;
`plot <out>` draws, per view, the input against the low-pass filtered output, a close-up of input, loop-filter output and bit
stream, the digital pins, and the output spectrum with SNDR and ENOB, and checks that the parallel output words carry the
quantiser's decisions. One adapter per bench driver (`scripts/adc_tone_drivers/`; `prefasi2009` so far).

### Ten more comparators in the evaluation set (`scripts/import_hf_comparators.py`, 2026-12-02)

The dataset `sky130-comparators` (ten topologies from textbooks and papers, sized in SKY130 for 1 mV resolution at tt, ss and ff;
schematic level, no layouts) is part of the evaluation set as `cmp/comp_*` (level `cmp`, 60 designs in all).

| Design | Topology | Devices | Note |
|---|---|---|---|
| `comp_lewis_gray` | Lewis-Gray dynamic comparator with reference inputs | 12 | |
| `comp_strongarm_wongyang` | StrongARM latch (Wong & Yang) | 12 | decision outputs are internal nets |
| `comp_double_tail` | conventional double-tail latch | 12 | |
| `comp_cascode_double_tail` | cascode cross-coupled double tail | 20 | |
| `comp_track_latch` | track-and-latch with sampling switches | 8 | |
| `comp_dynamic_bias` | dynamic bias with a tail capacitor | 15 | one MIM capacitor |
| `comp_three_stage` | three-stage dynamic comparator | 19 | |
| `comp_aib_strongarm` | inverter preamplifier + PMOS StrongARM | 30 | bias generator, 2 resistors |
| `comp_bipolar_latch` | bipolar track-and-latch (3.3 V) | 22 | NOT drawable yet: `npn_05v5_W1p00L1p00` |
| `comp_hysteresis` | continuous-time stage with hysteresis | 17 | no clock; bias generator |

What the import does per design:

- **Sizes on the grid.** The sizing run left W and L off the 5 nm grid (L = 0.15374 um); `design.json` and `schematic.spice` have them
  rounded, and `source.sizes_put_on_grid` lists every change. The schematic that every comparison uses is the rounded one.
- **Labels.** The dataset's layout labels (matched groups with matching, dummies and guard ring, net classes, symmetric net pairs,
  placement and routing notes) become `agent_input/constraints.json` (`ola/constraints.py`); a pair whose members differ in size is
  described but not made one matched array. The labels' `eval_spec` is the scorer's `layout_eval_spec.json`.
- **Pictures.** The dataset's schematic sheet (every wire) and its labelled sheet.
- **Bench.** `eval_set/tools/cmp_testbench/bench.py` (`ola/postsim.py`, level `cmp`) runs the design's own decks on any netlist of the
  cell: the decision test (17 decisions at +-50, +-10, +-1 mV) at tt, ss and ff, the offset search and the held-input check. The
  cell block of a deck is replaced by the netlist; an internal decision net is measured at the node of its name. Numbers:
  `correct_of_17`, `corners_correct_of_3`, `held_correct_of_10` (the three targets), `delay_ps`, `delay_ss_ps`, `power_uW`,
  `energy_fJ`, `tau_ps`, `kickback_fC`, `offset_mV`.

Checked (`tests/cmp_dataset_test.py`): all ten load with their labels and get the comparator skills; no reference file is readable
as an agent; on the rounded schematics every decision is right at the three corners and delay and power are within 10 % of the
dataset's stored values. The bench gives the same numbers as the dataset's own runner here; both differ from the stored values
by up to 6 % (ngspice-41 here, 42 there). `--layout` draws each design with the fixed policy and runs the decks on the extracted
netlists. A model evaluation takes these designs when `CELL_LEVELS` contains `cmp` (`scripts/eval_model_job.sh`).

### Comparators that still decide after layout (generation 5, 2026-12-02)

A latch comparator of this set has to resolve +-1 mV at three corners with no mismatch in the simulation, so its systematic
offset after layout must stay under about 0.3 mV. The first runs on the ten new comparators showed how far the flow was from
that: every layout DRC- and LVS-clean, and of the clocked comparators none right after layout (9 to 13 of 17 decisions), with
the agents (`deepseek-flash`, thinking off: 1 of 9 designs met its targets, the continuous-time one) and with the fixed policy
alike. What was measured, and what was changed:

| Finding (measured on the extracted netlists) | Change |
|---|---|
| With EVERY wire capacitor left out a StrongARM still had 19.6 mV of offset: in a row `A B B A`, or with an odd finger count, one net of a pair carries the dummies and the unshared diffusion | **Mirror rows.** Pattern `mirror` (`patterns.mirror_sequence`: `A A B B`, two rows: the upper one reversed); a row that is its own mirror image under a matched pair is ORIENTED as one (`arraygen._mirror_orient`, `Engine.pairing`); `make_array` takes the mirror rows by itself when the pattern asked for leaves a pair unequal (PL-11). Offset with all wire out: 0.001 mV |
| With the same AMOUNT of wire made equal on the two halves every decision was right again; delay stayed up (229 -> 663 ps). So wrong decisions come from the DIFFERENCE between the halves, the amount only costs speed | **Mirrored columns** in `auto_route` for a design with matched net pairs (`symmetric`, default on): the partner of a net takes the mirror image of its column about the components' axis and is routed right after it, the first net of a pair only takes a place whose mirror image is free, a net that is its own mirror image gets a twin column, supply columns are placed before clocked ones (between the sensitive columns and the clock, on both sides). The answer lists `mirrored_pairs` and `not_mirrored` |
| Inside a row the two nets of a pair lay on different track heights, one of them next to the clock's gate track | Partner nets that stand apart share ONE track height, below and over the diffusion (`MosArray._draw`), each over its own half; a cross-coupled pair keeps two gate tracks (they must pass each other) |
| What the offset answers to: 0.1 fF more clock coupling on one REGENERATION node is 3.5 to 4 mV; 0.1 fF to ground 0.06 mV; a difference on the input-pair drains 0.2 mV. Equal totals (`match_capacitance`) changed nothing | `match_coupling(net_a, net_b)`: the same met2 finger from both columns to the nearest clock column, the leg of the lighter net under that column sized from the extraction (to 0.01 fF) |
| Equal clock coupling alone moved the offset from -3.0 to +3.4 mV: it is a weighted sum of several small differences | `null_offset()`: the leg of one finger is sized against the offset the design's OWN bench measures on the extracted layout (secant steps, to 0.1 mV). The engine runs it before every sign-off (`Toolbox.auto_null_offset`; `OLA_NULL_OFFSET=0` turns it off) and takes it back when it adds a DRC error or breaks LVS |
| A trim that had to cancel 13 mV held at tt and failed at ss or ff; one that cancelled 3 mV held at all three corners | The trim is the last step, not a repair: it refuses when the bench cannot measure the offset, and the skills say to make the halves alike first |
| The debugger's tickets named suspects | **Measured cause for cells** (`debug.cell_wire_c_ablation`, in `debug.evidence`): the bench again with all wire capacitance out, with each feedback loop's wire out, and with the capacitor network made a mirror image of itself (`symmetrised_wire_c`). Verdicts `not_wire_capacitance` (placement: rows), `unequal_wire_capacitance` (routing: mirror, then trim), `wire_capacitance` (floorplan). The debugger agent gets it as its own section |
| A gate length of an odd number of 5 nm steps (0.155 um) left 5 nm slivers in every row | Contact centres are put on the grid (`arraygen`); no change for the sizes used before |

Model-free check (`tests/symmetric_route_test.py`): the Wong-Yang StrongARM as two components, one `auto_route`, `null_offset`:
offset -3.01 -> -0.12 mV, 17 of 17 decisions at tt, ss and ff and the held-input check on extracted C and R+C, DRC 0 / 0, LVS match.
`tests/mirror_rows_test.py`: 56 matched MOS pairs of the nine drawable comparators, each a DRC-clean component with equal strips.
A layout state of generation 4 keeps its rows, its orientation and one-sided columns. The know-how is in `skills/cmp/` (the
comparator pack; comparators no longer load the amplifier and ADC packs). Results: `results/debug/cmp_layout/index.html`
(`scripts/eval_cmp_job.sh`, `scripts/cmp_layout_report.py`).

Corrections after the second evaluation (same day): the router mirrors about the axis of the components that hold matched
devices, not the middle of the whole layout; FP-08 asks for that axis to 0.02 um in a design with matched net pairs (a tall
stack is allowed: FP-05 from 0.15, FP-04 from 0.4, and `arrange_options` builds it); a mirror row satisfies a matching label
(FP-17).

#### What a 9B model's layouts added (third evaluation, Qwen3.5-9B, 2026-12-02)

The third evaluation ran on that state. Its failed layouts were each traced to a measured cause, and each cause became an
engine step or a rule, none of them specific to a design:

| Seen in a failed layout | Change |
|---|---|
| `resize_box` grew a component from its corner: 0.51 um off the mirror axis after the floorplan had made it exact | `Toolbox.keep_axis` before routing (and inside `resize_box`): the stack back on its axis when no box then meets another. Components that are mirror partners beside the axis stay |
| Two one-finger devices that cannot share a diffusion stand 1.0 um apart; PL-01 allowed 0.5 um (40 minutes of placement on a rule nothing could meet), and pushed mirror rows back to `A B B A` | PL-01 (`checks.centroid_limit`): two NEIGHBOURING units for odd counts (`neighbour_pitch_um`), 2 um in a mirror row (`max_mirror_row_offset_um`). `make_array` names a mirror row and warns about hand-written rows that leave a pair unequal, with the pattern that makes them equal |
| One latch component placed with R180: its two nets crossed between components, both crossings needed the same metal 4, the pair stayed unmirrored (12.8 mV) | `Toolbox.keep_sides` before routing: components are turned (R0 <-> MY) so that each net of a pair has its terminals on one side of the axis in every component, where that removes a crossing |
| All pairs mirrored, but two tail nets drawn by hand beside one half (0.7 fF), the clock beside one input (0.33 against 0.02 fF), a 1 um supply wire on met4 over one output's column (1.9 fF): 12 of 17 decisions | RT-21 also counts the nets a clock switches (`checks._switched`: tail nodes). `auto_route` puts a net without a partner on the axis first, then where its twin column fits. `Toolbox.auto_mirror_routes` before sign-off: the single nets that couple unequally (`pair_asymmetry`, supplies included) are drawn again as their own mirror image, then if needed every net; each step is kept only when all nets are connected, DRC and LVS are no worse and the largest difference became smaller (`OLA_MIRROR_REROUTE=0` switches it off) |
| A pair whose second net could not take the mirror place | `auto_route` tries the pair again with the first column at up to four other places |
| On a Lewis-Gray latch the OUTPUT pair answers to clock coupling with 220 mV per fF (a StrongARM: 35 to 40): 0.06 fF of difference was 13 mV, and the trim found no room for its finger on met2 | `null_offset`: a scan on copies of the extracted netlist first (`offset_sensitivity`: mV per fF for every pair and every single net with a column, clock, tail, bias and supplies), fingers tried in that order, on met2 under the column or on met4 over it, the first step sized from the measured sensitivity, corrections interpolated inside the bracket, legs on the 5 nm grid |
| A debugger round traded a met target for speed: a StrongARM that met all three targets (17 of 17 at three corners) at 2.3 times the schematic's delay was replaced by a faster layout that decided 11 of 17, because the rule compared one sum of losses | `Run.debug_targets`: a round is never kept when it loses a target the layout met before it |
| Two components that each hold a whole matched pair passed FP-08 as "mirror partners" left and right of the axis | FP-08: a component that holds both devices of a pair, or a device that joins the two halves, stands on the axis itself; only a vertical axis counts |

Measured without a model on the placements the 9B model made (`scripts/cmp_engine_finish.py <run> --mode signoff|route`,
table in `results/debug/cmp_layout/index.html`): `comp_double_tail` from 12 of 17 right to 17 of 17 at tt, ss and ff on C and
R+C in both modes; `comp_lewis_gray` from 12 of 17 (13.7 mV) to 17 of 17 at three corners on both views when the engine also
routes it (0.08 mV; with the agent's own wires the trim reaches -0.08 mV at tt but two corners and the R+C view still fail: a
trim over 13 mV is not a repair); `comp_three_stage` to every target on the C view and 6.4 mV on R+C; `comp_cascode_double_tail`
still fails (two pair components beside the axis, the case FP-08 now refuses). Tests: `tests/keep_axis_test.py`,
`tests/mirror_reroute_test.py [--bench]` (fixture: the double-tail layout the 9B model ended with).

Not solved: a pair whose two nets cross inside ONE component cannot be mirrored and is only reported; a cross-coupled pair's
two gate tracks lie at different heights; a single switch between the two halves cannot share a track height at minimum gate
length; on `comp_three_stage` the C and R+C views disagree by 8.7 mV before any trim (-18.5 against -9.7 mV), so wire
RESISTANCE differs between its halves and nothing measures or equalises that yet; and the amount of wire on the regeneration
nodes (5 to 9 fF on 4 fF of devices) still costs a factor of 1.5 to 2.5 in delay. `comp_bipolar_latch` (NPN) and
`comp_dynamic_bias` (an NMOS with its body on a signal net: needs a deep n-well) cannot be drawn. The engine steps of the table
above have not been used by an agent run yet.

## Quick start

```bash
cd /home/USER/Analog_layout/OpenLayout-A
source env.sh
serve/start_vllm.sh 0 8111 &            # Qwen3.5-9B on GPU 0, OpenAI API on port 8111 (about 3 min to load; uses ~41 GB)
$OLA_PY scripts/import_designs.py       # once: sanitised design inputs -> designs/
$OLA_PY run.py cm_n_1to1 dp_n_abba ota_5t   # one run per design, in parallel -> runs/<design>/<timestamp>/
$OLA_PY run.py opamp_miller --resume-floorplan runs/opamp_miller/<timestamp>   # redo placement + routing on an approved floorplan
$OLA_PY evaluate.py                     # compare the latest runs with the reference layouts, incl. post-layout simulation -> results/
$OLA_PY scripts/score_layout_eval.py    # placement scores (Test_data/layout_eval), ours and reference -> results/layout_eval/
scripts/run_batches.sh 8112 a,b,c d,e   # many designs: batches a,b,c then d,e on the model server at port 8112

# PLLs (hierarchical flow); one model server per GPU, the block teams are spread over them
$OLA_PY scripts/import_pll.py schober2016 shi2007 williams2004        # once: flatten, check against the original netlist
$OLA_PY run_pll.py pll_schober2016 --servers 8111,8112,8113           # add --resume to reuse the clean blocks of the latest earlier run
$OLA_PY scripts/pll_summary.py                                        # results/PLL.md
$OLA_PY tests/scripted_pll.py pll_schober2016 runs/_scripted/x        # the same flow with the fixed non-LLM policy (no model needed)
```

Tests that need no model:

```bash
$OLA_PY tests/engine_smoke.py           # engine: generate, route, DRC, LVS, extract, render
$OLA_PY tests/scripted_flow.py ota_5t   # the whole tool layer with a fixed policy (no LLM)
$OLA_PY tests/bridge_test.py /tmp/b     # components side by side: met4 jumpers, refused columns
$OLA_PY tests/drc_report_test.py        # planted violations are reported with rule id, text, value, layer, location
$OLA_PY tests/test_sandbox.py           # answer-leak checks
$OLA_PY tests/parallel_tools_test.py    # several agents on one layout state: same result as one after another
$OLA_PY tests/llm_backend_test.py       # hosted-API back end, offline: message conversion, path scrubbing, key order, budget
$OLA_PY tests/skills_tools_test.py      # skills, passive shapes, L-shaped capacitor array, stage costs
$OLA_PY tests/refine_loop_test.py       # refinement loop with a scripted worker: keep / put back
$OLA_PY tests/post_route_test.py <pll run>   # post-route stage, dummies, loop nets (no model)
$OLA_PY tests/debugger_test.py <pll run>     # module simulation, parasitic tools, tickets, reopening a block, skill packs (no model)
$OLA_PY tests/stage_tools_test.py <pll_schober2016 run> [--measure]   # make_stages / route_stages on the oscillator block (no model)
$OLA_PY tests/regress_all.py            # fixed policy on all 35 imported designs (about 2 min): can the tools build each one cleanly?
```

## Hosted model APIs (`ola/llm.py`)

The agents can run on a hosted model instead of the local vLLM server. Nothing else changes: same prompts, tools, rule
gates and reviewers.

```bash
mkdir -p ~/.config/openlayout-a && chmod 700 ~/.config/openlayout-a
printf '%s' "$KEY" > ~/.config/openlayout-a/openai.key && chmod 600 ~/.config/openlayout-a/openai.key     # once
$OLA_PY run.py cm_n_1to1 --provider openai --model gpt-6.2-sol
$OLA_PY run_pll.py pll_schober2016 --provider openai --model gpt-6.2-sol --effort medium --token-budget 20
$OLA_PY scripts/pll_summary.py --model gpt-6.2-sol     # results/PLL_gpt-6.2-sol.md, results/layouts/gpt-6.2-sol/
$OLA_PY tests/llm_backend_test.py [--live]             # message conversion, path scrubbing, key order, budget (+ one tiny API episode)
```

| Option | Meaning |
|---|---|
| `--provider local` | vLLM server, chat completions (default) |
| `--provider openai` | OpenAI Responses API. The reasoning models accept function tools only there, not in chat completions |
| `--provider openai-chat --api-base URL` | any hosted OpenAI-compatible chat-completions API |
| `--model`, `--effort` | model name; reasoning effort `none / low / medium / high` (`--no-thinking` sends `none`) |
| `--token-budget N` | stop calling the model after N million tokens (input + output, cached input counted in full) in this process; the flow then ends through its fallbacks and the report says so |

- **Key.** Looked up in this order: `$OLA_API_KEY`, the file `~/.config/openlayout-a/openai.key` (`OLA_API_KEY_FILE`), `$OPENAI_API_KEY`.
  The file comes before the generic variable so that a key exported in the shell for another service is not sent by accident.
  The key is never written to a run folder or a log.
- **What leaves the machine.** Prompts, tool results and rendered images of the design being laid out. Absolute paths are
  rewritten first (the project folder becomes `/workspace/ola`, any home folder `/home/user`). Requests use `store=False`: the
  conversation is kept on our side and the model's reasoning items are sent back encrypted on the next request of the episode.
- **Parameters.** A parameter the model refuses (`temperature` and `top_p` on `gpt-6.2-sol`) is dropped and remembered.
- **Logs.** `llm_calls.jsonl` and the run record also hold cached and reasoning tokens; `run_record.json["llm"]` has the totals
  of the whole process.
- A refused key or an exhausted quota stops all further calls at once instead of retrying.

### The three PLLs on `gpt-6.2-sol` (one pass from scratch, 25 Nov 2026)

All three are DRC-clean in Magic and KLayout and LVS-clean, with every block built by its agent team on the first attempt and
no fallback. The Qwen3.5-9B column is the result above: several resumed runs plus the harness re-route pass.

| | `schober2016` Qwen / GPT | `shi2007` Qwen / GPT | `williams2004` Qwen / GPT |
|---|---|---|---|
| Blocks built by agents | 6 of 6 / 6 of 6 | 11 of 12 / 12 of 12 | 8 of 10 / 13 of 13 |
| Area (um2) | 32,441 / 26,762 | 90,896 / 64,343 | 255,967 / 287,723 |
| Wire between blocks (um) | 2,158 / 1,425 | 3,869 / 4,135 | 4,214 / 2,550 |
| Wire inside blocks (um) | 4,106 / 2,893 | 14,395 / 7,605 | 10,887 / 7,566 |
| Worst matched-pair C difference | 77 % (REF/FB) / 4.6 % | 76 % (REFI/DIV) / 38 % (DIV/PFD_XD) | 36 % (REFI/DIV) / 15 % (CP_S2/CP_S8) |
| Qwen: block work summed over all runs / wall-clock of the final run (min) | 146 / 14 | 388 / 17 | 267 / 14 |
| GPT: block work summed / wall-clock (min) | 18 / 13 | 52 / 19 | 53 / 21 |
| GPT: calls, input M tokens (cached), output k | 643, 7.3 (5.1), 49 | 1,734, 18.0 (11.9), 150 | 1,653, 15.5 (9.8), 142 |

The partitions differ between the two models (each architect chose its own), so block counts are not the same blocks.
`williams2004` on GPT is 12 % larger: its floorplan has three rows with the output buffer alone in one. The top routing review
needed 2 to 3 rounds on GPT and rule TR-07 (matched pairs) still warns on all three. One run per design.

## How it works

```
            +-----------------------------  tools (ola/tools.py)  ------------------------------+
 worker  -->| design info | rules / PDK | layout actions | verification | metrics | render      |
 reviewer ->| (read only: no layout actions)                                                    |
            +------------------------------------------+----------------------------------------+
                                                       |
                         layout state (JSON, ola/state.py): components, boxes, wires, vias, pins
                                                       |
                engine (ola/engine.py): exact geometry -> Magic .mag -> DRC / LVS / extraction / GDS / PNG
```

- **The LLM decides what and where; code draws.** The worker never writes polygons. It groups devices into components,
  chooses a unit order (`make_array`), dummies and rings, box positions, and for each net a layer and a path. The engine
  turns that into geometry that is DRC-correct by construction, using the reference flow's `arraygen.py` and `maglib.py`
  (vendored unchanged in `ola/flow/`).
- **Four device families.** A component is an array of identical units of one type: MOS fingers (NMOS, PMOS),
  `res_high_po_0p35` stripes, `cap_mim_m3_1` unit capacitors, or `pnp_05v5_W3p40L3p40` cells. Resistor stripes alternate
  direction so the internal nodes of a chain need no routing; capacitor and PNP arrays can be 2-D grids that are
  point-symmetric about their centre; capacitor top plates are one met4 mesh that `route` reaches with a met4 strap.
- **Every action is checked before it is applied.** A wire that would short to, or crowd, another net is refused, and the
  answer names the other net, the location, the rule distance and the nearest free position. Vias are placed automatically
  where a wire crosses its own net on the next layer.
- **The state is the single source of truth.** The GDS is generated from the JSON state. A snapshot is saved at every stage
  and every review round; when a review loop ends without passing, the best round is restored.
- **The reviewer gets numbers and a picture.** `check_rules` measures every checkable principle (PASS / FAIL / WARN with the
  value); `render` returns a PNG that the model actually sees. A review passes only if the reviewer says PASS **and** the
  hard-rule gate passes, so a small model cannot wave a failing layout through.

### Workflow (`ola/workflow.py`)

| Stage | Worker | Review loop (max 5 rounds) |
|---|---|---|
| 1 Analyze | reads schematic, devices, requirements, rules; submits groups, wells, net classes, pin plan | checked against AN-01..AN-06 (no reviewer) |
| 2 Floorplan | groups devices, trial-places each component for its real size, sets boxes | FP rules + reviewer; boxes are then fixed |
| 3 Placement | every component has its own worker: pattern, dummies, rings, component DRC. Up to `--parallel` components (default 4) are placed at the same time, matched and sensitive first | PL rules + its own reviewer, per component |
| 4 Routing | critical nets first; met2 / met3 / met4; DRC and LVS | RT rules + reviewer |
| 5 Sign-off | (no LLM) Magic DRC, KLayout DRC, netgen LVS, C and R+C extraction, post-layout simulation (ngspice), metrics, GDS, images, report | |

If a loop reaches 5 rounds, the remaining issues are logged and the flow continues.

### Parallel agents

After the floorplan is approved every component has a fixed box, so the components no longer depend on each other. The
placement stage then runs one worker / reviewer loop per component in its own thread (`run.py --parallel N`, default 4;
`--parallel 1` gives the old one-at-a-time order). How they share one layout:

- Each agent gets a child toolbox (`Toolbox.child`) with its own stage pointer, call history and caches. It can change only
  its own component; a call on another component is refused.
- Every tool call runs under one lock, so a call sees a consistent state and its check-then-change, or its rollback after a
  refusal, is atomic. The LLM calls, which take nearly all the time, run outside the lock.
- Snapshots and the best-round rollback of a loop concern only that loop's component (`StateStore.restore_component`).
- Each component has its own readable transcript, `transcript_<component>.md`; the `.jsonl` logs are shared and every record
  carries a `scope` field.
- The vLLM server batches the concurrent requests. One failing agent does not stop the others.

Measured on this machine (one RTX 6000 Ada serving all agents):

| Design | Components | Agents at once | Placement wall-clock | Sum of the agents' own times | Same floorplan, one at a time |
|---|---|---|---|---|---|
| `opamp_miller` (run `223851`) | 6 | 6 | 315 s | 1000 s | 522 s (run `213153`) |
| `ota_5t` (run `223852`) | 3 | 3 | 219 s | 323 s | not measured |

So six agents finished the op-amp placement 1.7 times sooner than one agent did, not six times: they share one GPU, so each
agent's own calls get slower (1000 s of agent time against 522 s), and the stage lasts as long as its slowest component
(the bias mirror, 315 s). A second model server on another GPU (`OLA_REVIEW_API_BASE`, or more servers behind one address)
is the way to get more out of it.

Analysis, floorplan and routing stay single-agent: the floorplan decides all boxes together, and nets share the routing
channels. `tests/parallel_tools_test.py` checks the locking without a model: six simulated agents editing at once give
exactly the state that the same edits give one after another.

## Layout

| Path | Content |
|---|---|
| `ola/design.py` | sanitising importer, the `Design` view, the read-path guard |
| `ola/state.py` | layout state, undo, snapshots |
| `ola/patterns.py` | finger-order patterns (common centroid, centre reference, interdigitated, sequential, 2-D) |
| `ola/engine.py` | component generation, rings, checked routing, connectivity, Magic / netgen / KLayout runs |
| `ola/metrics.py`, `ola/checks.py` | measurements and the rule checks (`principles/rules.json` holds the thresholds) |
| `ola/tools.py` | the tool schemas and handlers (the environment) |
| `ola/prompts.py`, `ola/llm.py`, `ola/workflow.py` | prompts, tool-calling loop, orchestration |
| `ola/postsim.py` | post-layout simulation with the benchmark's testbenches (ngspice), simulated gradient sensitivity, target checks |
| `ola/runlog.py`, `ola/report.py` | logging and the per-run report |
| `scripts/` | `import_designs.py` (sanitised inputs), `reextract.py` (re-extract finished runs from their saved state) |
| `principles/` | `01_analysis.md` .. `05_verification.md`: one file per stage, every principle with an ID; `rules.json` |
| `pdk/` | `extract_rules.py`, `sky130_key_rules.json` (505 rules), `sky130_key_rules.md` (cheat sheet in the worker prompt) |
| `designs/` | sanitised inputs: netlist, sizing, requirement, notes. `designs/_audit/` lists what the importer dropped |
| `runs/<design>/<timestamp>/` | everything a run produced (see below) |
| `results/` | `EVALUATION.md`, `evaluation.json` |
| `serve/start_vllm.sh`, `env.sh` | model serving and environment |

## Tools

| Group | Tools |
|---|---|
| Design info | `read_schematic`, `list_devices`, `get_requirements`, `list_nets`, `get_net_info(net)` |
| Rules / PDK | `get_drc_rule(query)`, `get_layer_info(layer)`, `list_layers` |
| Floorplan / placement | `create_component`, `delete_component`, `make_array(component, pattern, n_rows, dummies, rows)`, `add_dummy`, `add_tap`, `add_guard_ring(component, type, net)`, `remove_guard_ring`, `arrange(rows, gap)`, `set_box(component, x, y, w, h)`, `align(components, axis)`, `place(component, x, y, orient)`, `resize_box` |
| Routing | `route(net, layer, path, width)`, `match_length(net_a, net_b)`, `add_via(x, y, from, to)`, `delete_route`, `clear_routes`, `add_pin` |
| Verification | `run_drc(scope, tool)` (Magic, KLayout), `run_lvs` (netgen), `extract` (C and R+C), `simulate` (ngspice: schematic vs post-layout, requirement targets) |
| Measurement | `get_metrics(scope)`, `check_rules(stage, component)`, `get_layout_state` |
| Visualisation | `render(scope)`: floorplan diagram or the real layout, as a PNG the model sees |

The reviewer has the read-only tools. Each layout action is limited to its stage; during placement only the current
component can change.

Differences from the tool list in the spec:
- `place` positions and orients a whole component array inside its box. Single fingers are placed by the token order in
  `make_array`, which keeps diffusion sharing and DRC correct.
- `add_guard_ring` takes a component rather than a box, because the ring geometry follows the array.
- `route` accepts met2, met3 and met4. li1 and met1 are used only inside the generated components; met5 is not used.
- `arrange(rows)` is an extra high-level action: the worker names the grid (rows bottom to top, components left to right) and
  the code computes the coordinates, centred on one axis with the required clearances. It was added after the first
  medium-hard run, where the model moved boxes by hand more than 40 times without converging.
- When another component lies between a met2 track and its met3 column, `route` crosses it by itself with a via stack and a
  met4 jumper. A column that would connect to nothing is refused.
- `match_length(net_a, net_b)` is the second extra high-level action: the engine lengthens the shorter net's met3 column so both
  nets of a matched pair have the same total wire length. It was added after the model reached DRC- and LVS-clean routing on
  both multi-component designs but could not meet the 5 % length rule by hand in 80 steps.

## DRC rules for the agents

- `pdk/extract_rules.py` parses every `.output("id", "id : text : value")` statement of `sky130A.lydrc` and `sky130A_mr.drc`
  into `{rule_id, layer, type, value_um, description}` (505 rules). The agents never read the decks.
- The cheat sheet of spec section 6 is checked against the decks by the script (no mismatch) and sits in the worker prompt.
- `run_drc` returns each violation with rule id, rule text, value, layer and location.
- All coordinates are snapped to 0.005 um.

## Answer leakage

- The agents see only `designs/<name>/design.json`: netlist (no dummies), sizing, requirement, matching notes, net types.
- The importer drops the reference finger patterns, rows, groups, rings, results, and every clause of the description that
  talks about the layout. `designs/_audit/<name>.json` records what was dropped.
- No tool takes a file path. `design.guard_path()` refuses `Test_data` and anything outside the sandbox.
- Only `scripts/import_designs.py` (before the run) and `evaluate.py` (after it) read `Test_data`, plus `ola/postsim.py`, which
  loads the benchmark's testbenches (bias, load, stimulus: how the circuit is measured, not how it is laid out) and returns
  only simulation numbers.
- `tests/test_sandbox.py` checks all of this.

## What a run saves

`runs/<design>/<timestamp>/`:
- `report.md`, `run_record.json`: results, review rounds, remaining issues, cost
- `signoff/`: `<design>.gds`, `<design>.mag`, `<design>.png`, `<design>_floorplan.png`, `lvs.txt`, `schematic_lvs.spice`,
  `extracted_{lvs,pex,rc}.spice`, `drc_klayout.lyrdb`, `signoff.json`, `layout_state.json`, `placement.json`
- `transcript.md`: readable log of the whole run, including the model's thinking; `transcript_<component>.md` for each
  component's placement agent
- `llm_calls.jsonl` (every prompt and reply), `tool_calls.jsonl` (every call and result), `events.jsonl`
- `episodes/*.json`: one file per agent episode with system prompt, tool schemas and messages, for later SFT / RL
- `snapshots/*.json` (layout state per stage and round), `images/` (every render), `work/` (Magic work directories)

## What the test runs taught us

The first agent run (one-component current mirror) worked as designed. The two multi-component designs did not, and each
failure led to a change. All of it is in `runs/_superseded/` and in `results/EVALUATION.md`.

| Observed with Qwen3.5-9B | Change |
|---|---|
| Floorplan: the worker moved boxes by hand 40+ times without converging. | `arrange(rows)`: the model names the grid, code computes coordinates. |
| Placement: 6,000-token thinking loops over soft warnings that cannot be fixed inside a fixed box. | Thinking capped at 3,000 tokens; the prompt says to try one change per warning; two soft rules that contradicted each other (equal diffusion strips vs. dispersion, reference-in-the-middle vs. dispersion) were demoted or scoped. |
| Routing with components side by side: tracks at the same height block each other. | `route` crosses the obstacle with a met4 jumper; a column that would connect to nothing is refused with advice. |
| A wire that missed its only terminal was reported as "connected" and LVS failed on pin matching. | Connectivity now requires that no wire floats and that the pin label sits on the net. |
| Routing: layouts were DRC- and LVS-clean, but the 5 % matched-length rule was not met by hand in 80 steps. | `match_length(net_a, net_b)`; the rule now measures total wire length. |
| X and OUT of the 5T OTA were treated as a matched net pair and got a 16 um equalising stub. | A matched net pair now needs the same connection signature on both nets (my rule was wrong, not the agent). |
| The reviewer returned FAIL with only minor issues while every hard rule passed. | A FAIL needs at least one major issue; the reviewer may escalate a finding and must say why. |
| Mixed-device op-amp: a dummy ring around the Miller capacitor; DRC and LVS clean, but post-layout settling failed. | `simulate` tool and rule RT-16 (post-layout targets); a hint that dummies on unmatched arrays are optional. |
| PMOS-only and guard-ring cells: a supply pin that no device uses had no shape, so LVS failed on pins. | Rule FP-15 and hints: such a pin must exist as a guard ring. |
| Two matched single-unit devices (ladder ends) can never share a centroid, so the centroid rule could not pass. | The limit is one unit pitch when both devices have an odd unit count. |
| Two PMOS components 0.3 um apart when one has an outer p+ ring: n-well spacing violation. | Clearance is computed between the wells themselves. |
| DAC: NMOS and PMOS switch groups side by side could not be connected. | `arrange` leaves a routing channel between side-by-side components that share nets; the met4 jumper can start on the track and step up or down one or two pitches. |
| A bias mirror with one reference finger per row failed the centroid rule by 0.285 um (a diffusion break on one side of the lone finger) for five rounds. | Centroid limit raised from 0.10 um to 0.5 um (the benchmark's own requirement corresponds to 10 um). |
| Op-amp: blocks of very different width make a plain stack too empty. | `arrange` accepts a stack as one item of a row, so the matched stack can stand beside a large block. |

## Limits of this version

- **One agent run per design.** All 35 imported designs have been run with the agents, each once, so run-to-run variation is not
  measured. Two op-amp runs on the same floorplan differed by 7 % in area.
- **No way back from routing to the floorplan.** A floorplan that reaches the round limit is kept; the comparator shows the cost.
- **The thresholds are mine.** The principle file gives no numbers; `principles/rules.json` holds the ones I chose (the spec's
  three examples plus the rest). Several were adjusted after the first runs, as the table above says.
- **Device types:** `nfet_01v8`, `pfet_01v8`, `res_high_po_0p35`, `cap_mim_m3_1` and the fixed `pnp_05v5_W3p40L3p40` cell (diode-
  connected), i.e. everything in the 29 device-level cells and the 6 designed medium-hard blocks. The 8 open-layout blocks and
  the system-level designs (`mpw6`, `sar_adc_jku`, `avsdpll`) are finished third-party layouts with other device types
  (high-voltage MOS, MOM capacitors, standard cells); they have no entry in the benchmark's design tables and are not imported.
- **PLL post-route simulation is open loop** (output frequency, tuning slope, divider ratio, power at the lock control voltage);
  lock, spur, phase offset and noise are not simulated. See "Post-route simulation ... (sixth pass)".
- **No way back from routing to placement.** If post-layout simulation shows that a target fails because of a placement
  choice (for example dummy capacitors on a signal node), the routing stage can only report it; the placement is frozen.
- **Post-layout simulation** needs ngspice (`OLA_NGSPICE` in `env.sh`; ngspice 41 from conda-forge is installed in the `ngspice`
  conda env). The benchmark's numbers were made with ngspice 42. Device-level cells have no numeric targets in a common form,
  so for them the tool reports numbers and changes, not pass / fail.
- **R+C extraction on PNP arrays fails:** Magic 8.3.681 `extresist` crashes there, so those cells get C-only netlists.
- **LVS reference includes the dummies** the layout adds, as in the reference flow.
- **KLayout LVS is not run** (netgen is the LVS of record; KLayout is used for DRC).
- **Magic 8.3.681 quirk:** `drc listall` only lists errors inside the cursor box; an error at the layout edge was counted but not
  listed until the engine grew the box (see `Engine.drc_magic`).
- **Magic 8.3.681 quirk:** `ext2spice lvs` followed by `cthresh 0` drops node-to-substrate capacitors. The engine writes the
  parasitic netlists before the LVS preset (see `Engine.extract_run`).
- Serving needed two fixes on this machine, both in `serve/start_vllm.sh`: the conda env's `libstdc++` on
  `LD_LIBRARY_PATH`, and the env `bin` on `PATH` (flashinfer needs `ninja`).

## LDO layouts after parasitic extraction (2026-12-02)

`scripts/ldo_post_route.py` extracts every finished LDO layout, whoever drew it (OpenLayout-A runs with a clean sign-off and the
layouts of `claude_results/`), with one Magic recipe (`ola.engine.magic_extract`, also used by `Engine.extract_run`) and runs
the evaluation set's LDO bench on the schematic, the C netlist and the R+C netlist. `scripts/ldo_post_route_report.py` writes
`results/debug/ldo_post_route/{index.html, summary.json, summary.md}`; findings are in `results/debug/ldo_post_route/notes.py`.
A run is extracted from the layout file it signed off (`signoff/<design>.mag`): a rebuild from `layout_state.json` with a later
engine does not reproduce the layouts of before 2026-11-30.

## The first decision after start-up (2026-12-02)

A layout whose steady-state offset is trimmed to zero can still decide wrongly in the first clock period: a matched pair that
couples unequally to a net nothing resets (a node inside a transistor stack, `checks._unreset`) has an error that depends on
what that net held before. Before the offset trim the engine makes the pair equal there (`Toolbox.auto_equalise`, rule RT-21
`equalise_unreset_above_fF`; `OLA_EQUALISE=0` switches it off). `scripts/cmp_first_cycle.py` measures the turnover per clock
period and names the pair; `tests/equalise_test.py [--bench]`. Trace and numbers: `results/debug/cmp_layout/index.html`.

## Short pin columns in blocks (2026-12-02)

Until now every pin of a block left on a met3 column over the full block height (RT-17). On a tall block that column can be
most of a net's capacitance: the comparator block of `adc_prefasi2009` (60 um and 100 um high) had 10 and 17 fF of pin
column on the outputs of its SR latch, whose devices are 13 fF, and 29 fF on its clock.

Now a pin whose full-height column would add more than half of what the net's devices have (`checks.short_pin`: block height
x 0.16 fF/um against `checks.device_load_fF`; supplies and nets with resistors only keep the full height) gets a column over
its own terminals, at least 4 um high. `auto_route` tests the place over the whole block height, draws the short column and
keeps that track free of other nets' columns (`pin_tracks` in the layout state). `Engine.pin_access` reports `escape_up` /
`escape_down` (the met3 track from the column's end to the block edge is free) and `ok`; RT-17, the block acceptance of the
hierarchical flow and `Top.load_block` use `ok`. The top level lengthens a short column from its end into a channel, as it did
from the block edge before, and only in a direction that is free. When the track is blocked afterwards (a supply wire drawn
later), `complete_routing` gives the pin its full-height column as before. Old block layouts stay valid.
`OLA_SHORT_PINS=0` switches it off.

Measured on the comparator block, same placement, wires drawn again without a model (`scripts/block_pin_columns_check.py`,
records in `results/debug/adc_redo_cmp/`), C netlist, the block extracted alone inside the converter's schematic:

| placement | pin columns | wire C of Q / QB / CLK (fF) | converter loop | comparator delay at 300 mV (schematic 194 ps) | offset |
|---|---|---|---|---|---|
| 60 um (the accepted layout), as drawn | full | 18.5 / 19.2 / 16.7 | does not run | not measurable | not measurable |
| 60 um, drawn again | full | 15.1 / 15.9 / 13.7 | does not run | not measurable | not measurable |
| 60 um, drawn again | short | 7.9 / 8.8 / 9.5 | runs, limit cycle 31 MHz (schematic 69 MHz) | not measurable | 14.6 mV |
| 100 um (the debugger's redraw), drawn again | full | 18.0 / 17.6 / 32.0 | runs, 69 MHz | 363 ps | 11.0 mV |
| 100 um, drawn again | short | 7.7 / 7.7 / 13.5 | runs, 69 MHz | 317 ps | 13.0 mV |

The block still fails the bench (offset over the 5 mV allowed, delay over +30 %): what is left is the comparator's own
asymmetry and the wire inside its latch, not the pin columns.

## The comparator steps on a comparator inside a larger design (2026-12-02)

A block of a hierarchical design that is the layout of ONE cell with a bench of its own in the design's testbench (the
quantiser comparator of a converter: delay and systematic offset) is now measured against that bench by the same steps that
serve a comparator on its own: `Toolbox.own_bench()` gives the bench of a cell (`ola/postsim.py`) or of such a block
(`block_bench` of the hierarchy's simulation module), and `bench_now`, `offset_sensitivity`, `null_offset` /
`auto_null_offset` use it. Before, the offset trim left every block out.

Mirror partners: `Design.mirror_net_pairs()` adds to the matched net pairs of the notes the pairs the circuit's own symmetry
implies (`design.symmetry_net_pairs`: two equal devices whose terminals are on the same nets or on partner nets, one of them
on a known pair, make the nets on their remaining terminal partners; internal nets only, never a pin, a supply or a bias net).
The mirroring router and the coupling comparison (`pair_asymmetry`, `match_coupling`, `auto_equalise`) use them; the rules that
judge matching keep to the declared pairs. `OLA_MIRROR_CLOSURE=0` switches it off. Test: `tests/mirror_partners_test.py`.

Measured on the comparator block of `adc_prefasi2009` (the debugger's 100 um placement, wires drawn again without a model,
`scripts/block_pin_columns_check.py ... --finish`; C netlist unless noted; schematic: delay 194 ps at 300 mV, quantiser delay
229 ps, no offset):

| step | offset before the trim | offset after | offset on R+C | delay at 300 mV | quantiser delay in the loop |
|---|---|---|---|---|---|
| short pin columns only | 13.0 mV | (no trim) | | 317 ps | 456 ps |
| + offset trim against the block's bench | 13.0 mV | -0.03 mV | -9.3 mV | 323 ps | 316 ps |
| + mirror partners (LAT_Y1 / LAT_Y2, SR_R / SR_S, SR_PA / SR_PB), equalising, trim | 5.0 mV | -0.02 mV | -0.8 mV | 291 ps | 296 ps |

Still failing: the delay at 300 mV is 1.5 times the schematic's (limit +30 %), on R+C the quantiser delay is 498 ps, and with
the input alternating every period the comparator decides a small positive input (10 mV and below) wrongly after a negative
decision. What is left is speed: 12 fF of wire on each latch node and 8 to 11 fF on the pre-amplifier nets of a 100 um stack.

## Load-current paths without a model's help (2026-12-02)

The first pass over the 20 drawable LDOs of `eval_set/ldo` (5 topologies x 5 sizing variants; `cao2021` needs an isolated
p-well and is not drawn) showed that the power path depended on the model in four places. Each is now done by the engine.

| What went wrong in the first pass | What the engine does now | Switch |
|---|---|---|
| The load currents came from the analysis: Qwen3.5-9B stated none in 18 runs, DeepSeek none in 6 of 20, and where it did, ground and the pass gate got 100 mA. Without them rule RT-24 does not run and nothing is strapped | `postsim.operating_currents`: the schematic's devices at the top level of a deck, a 0 V source in every device terminal, the bench's full-load condition reached by a load ramp; 15 s, kept in `runs/_cache/op_currents`. `Toolbox.measure_currents` writes them to the state (`currents_mA`) at the start of a run; `Engine.net_currents` and `Engine.current_carriers` read them | `OLA_MEASURE_CURRENTS=0` |
| A pass device set to the grid build has pin pads of 1.2 um: 31.6 ohm from the supply pin, out of regulation at 6.6 of 10 mA | a component that holds a current carrier keeps the array build (rows of tracks, trunk room, straps) | - |
| A model took the output straps out to get a 1 um supply wire through; the output stayed on a 0.4 um wire, 40.8 ohm | `Toolbox.current_straps_missing`; `Run.complete` puts them back before a routed layout is judged (kept unless a net that was closed is open afterwards) | - |
| Pass devices drawn 31 x 147 um or 465 x 30 um: long stripes or a long trunk | `Engine.current_path_estimate` per component (stripes, trunk, device contacts, best row count), `current_path_ohm` in `shape_options`, floorplan rule FP-18 (hard) | - |
| A one-finger replica in the component of the pass device held it in one row (1,060 um) | `patterns.make_rows`: a size group with an eighth of the largest group's fingers or less keeps its own row count; `Design.row_gcd` | - |
| The supply rings of small components on the output side of a full-width pass device stayed open (3 of 14 runs) | `Toolbox._bridge_over_trunk`: a met5 bridge from the end of one of the net's own stripes over the other net's trunk | - |
| A via2 under a MiM plate (capm.8); a via pad 5 nm out of a strap (met3.3c / 3.3d) | both in `Engine._place_via` | - |
| -340 V at the output of one extracted netlist: counted as "not regulating" | `postsim._ldo_tb`: a result outside 0 .. supply is run again with `rshunt=1e11`; still wrong -> the view reports an error | - |
| A capacitor right beside the trunk takes met3 and met4 at the output pin: the sense wire joined the end of the trunk and the amplifier sensed half the trunk's drop (0.099 ohm shared with the load path) | `Toolbox._sense_under_trunk`: a met2 lead under the trunk, joined by one via exactly at the pin (0.029 ohm); `parasitics.load_paths` counts the source or drain of any device that is not a through device as a sense terminal | - |
| A capacitor as wide as the layout between the pass device and the amplifier: the only way between the two pieces of the output net led round it, outside the 60 um search window of layouts over 150 x 150 um; the net stayed open after seven completions of 15 minutes (second pass, `desai2018_fom_1`) | `maze._windows`: a layout up to `WHOLE_MAX_UM2` (90,000 um2) gets the whole layout as the last search stage (the net closes in 46 s) | - |

Where the resistance of a strapped path sits (598 fingers of 8 um, 100 mA, 0.33 ohm from the pin to the devices): 0.09 ohm in the
diffusion contacts of the device itself (585 ohm per p+ contact in this process, 185 per n+; no wire changes it), about 0.10 ohm
in three stripes of 134 um (the shape), the rest in tracks and vias.

Scripts and tests: `scripts/ldo_engine_finish.py <run>` (the engine's current-path steps on a finished agent layout, no model),
`scripts/ldo_pages.sh <tag>`, `scripts/ldo_layout_report.py <tags>`, `tests/ldo_current_test.py [--bench]`.
The same check one level up, for a block of a hierarchical design: `scripts/adc_block_top_tasks.py <design> --tasks hb,power --tag <name>
--view <label>=<module netlist>` runs the long top-level tasks of an ADC bench on netlists of the whole converter in which one block is
extracted (the quick task `loop2` is all a block measurement runs). A block that fails its own bench limits can still leave the converter
inside its limits: the comparator block of `adc_prefasi2009` with the offset steps (delay +50 to +70 %) gives SNDR 54.3 dB (schematic),
57.5 (C), 53.9 (R+C); as the agents drew it, the comparator never decides.
Results: `results/debug/ldo_layout/`.

## What a run prints while it runs (2026-12-03)

A run used to print two lines: its folder at the start and the sign-off result at the end. In between, the only way to see what
it was doing was to open `events.jsonl`. Now every run prints its main steps as they happen (`ola/progress.py`, called from
`RunLog.event`):

```
[14:02:11 +00:00:23] ldo_kim2023_psrr_1 | stage floorplan
[14:03:25 +00:01:37] ldo_kim2023_psrr_1 | floorplan round 1: 3 worker(s) made a floorplan at the same time, candidate 3 goes to the review
[14:03:49 +00:02:01] ldo_kim2023_psrr_1 | floorplan round 1: rule gate PASS, reviewer PASS -> passed
[14:03:49 +00:02:01] ldo_kim2023_psrr_1 | placement: component DP1 starts
[14:05:10 +00:03:22] ldo_kim2023_psrr_1 | placement [DP2] round 1: rule gate PASS, reviewer PASS -> passed
[14:22:36 +00:20:48] ldo_kim2023_psrr_1 | routing: no more rounds; rules still not met: RT-06, RT-21
[14:27:36 +00:25:48] ldo_kim2023_psrr_1 | still in verification: last step simulate 5 min ago; 212 model calls, 96 tool calls so far
[14:31:34 +00:29:46] ldo_kim2023_psrr_1 | sign-off: Magic DRC 0, KLayout DRC 0, LVS match; post-layout simulation: 6 targets checked, lost after layout: none
```

- Time of day, time since the run started, the run (`design`, `design / block <name>` for a block of a hierarchical design,
  `... / debugger round n` for a debugger round), then the step.
- Printed: stage changes, each review round with the rule gate's and the reviewer's verdict, why a stage stopped and which
  rules are still not met, what the engine finished by itself, finished and synthesized blocks, the sign-off and post-route
  result, debugger rounds, problems the run survived, and the end of the run. Not printed: single model and tool calls
  (37 lines for a cell run of 1,431 events).
- After five minutes without a line the run says where it still is (`still in <stage> ...`), so a long simulation or a long
  routing round does not look like a hang.
- It reads the events and nothing else, so it is the same for cells, blocks, the top level and every circuit type. A flow can
  add a line in its own words: `log.event("progress", text="...")`.
- `OLA_PROGRESS=0` turns the lines off, `OLA_PROGRESS_HEARTBEAT=<seconds>` sets the silence after which "still in" is printed
  (0 = never), `OLA_PROGRESS_DETAIL=1` adds one line per agent episode. The lines never contain "run dir" or "done:", which the
  status scripts search a log for. A floorplan candidate (a process of its own) prints nothing.
- Test: `tests/progress_test.py`.
