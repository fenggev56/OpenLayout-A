# Stage 5 principles: verification and sign-off

Source: `Test_data/principles.md`, section "V. After routing".

| ID | Sev. | Principle | Checkable form |
|---|---|---|---|
| VF-01 | hard | Fix LVS first, then DRC. LVS must be clean. | `[check]` netgen: "Circuits match uniquely." |
| VF-02 | hard | Magic DRC is clean. | `[check]` Magic DRC count = 0 |
| VF-03 | hard | KLayout DRC (sky130A_mr.drc) is clean. | `[check]` KLayout DRC count = 0 |
| VF-04 | soft | Check the interconnect and remove unnecessary detours. | `[check]` total routed length and detour ratios are reported |
| VF-05 | soft | Run parasitic extraction (C and R+C) and hand the result to the circuit designer. | `[check]` extraction ran; matched-net capacitance difference is reported |
| VF-06 | hard | Save the sign-off package: GDS, Magic file, images, logs, report. | `[check]` all files exist |
| VF-07 | soft | Hand the extracted netlist to simulation and compare with the schematic. | `[check]` post-layout simulation ran (schematic, C, R+C); targets met are reported |

## After sign-off: performance against the schematic (the debugger)

| ID | Kind | Principle | Check |
|---|---|---|---|
| PS-10 | soft | A finished layout performs like its schematic. What a layout costs is measured, not assumed: the same bench on the schematic, on the layout with extracted capacitors, and with resistors and capacitors. | `[check]` no simulated metric more than 20 % worse after layout (either view; dB values compared as ratios), every target the schematic meets still met, every metric still measurable. When it fails, the debugger agent finds the cause in the parasitics, names the stage that owns it, and that stage is done again with its ticket; the new layout is kept only if it loses less |
| PS-11 | soft | A converter still converts after layout. The quick task of its bench runs on the extracted netlist, and the output codes and the number of compare pulses are those of the schematic. Checked before PS-10: a changed code or a bench that finds no decision edges is a lost function, not a metric that moved. For ADCs the bench and its limits per metric are in the evaluation set (`tools/adc_testbench`, `reference/testbench/tb.json`); every block is measured alone first (RT-19), then the whole converter. |
