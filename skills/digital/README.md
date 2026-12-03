# Digital blocks by synthesis

Some blocks of a PLL, ADC or DAC are plain clocked logic. Do not lay them out transistor by transistor. Pick a Verilog template
from `templates/`, set its parameters, and the flow synthesizes it (yosys, sky130_fd_sc_hd) and places and routes it (OpenROAD).
`index.json` lists every template with ports, parameters, latency and size. Each `.v` file starts with the full description.

## Which blocks to synthesize

| Circuit | Synthesize | Template |
|---|---|---|
| PLL | feedback divider stages after the prescaler (divided-down frequency, output retimed) | `div_int`, `div_prog` |
| PLL | sigma-delta modulator (arithmetic at the reference rate) | `sdm_mash111` |
| PLL | VCO band calibration (start-up state machine) | `afc_cal` |
| PLL | lock detect (slow counter) | `lock_detect` |
| PLL | digital loop filter of an ADPLL | `dlf_pi` |
| ADC | digital error correction (pipeline, subranging) | `pipe_dec` |
| ADC | calibration (gain, offset, mismatch, timing skew) | `cal_acc` |
| ADC | decimation filter (delta-sigma) | `cic_decim` |
| ADC | synchronous SAR logic at low or moderate speed | `sar_logic` |
| ADC | output data alignment, demux, JESD204 link layer | `deser`, `sync_fifo` (no JESD204 template) |
| DAC | thermometer decoder (before the retiming latches) | `therm_dec` |
| DAC | DEM, scrambling, DWA | `dwa` |
| DAC | calibration logic and trim memory | `cal_acc`, `spi_regs` |
| DAC | interpolation filter, digital delta-sigma modulator | `dsm2_dig` (no interpolation filter template) |
| DAC | NCO, digital upconversion, FIFOs, JESD204 link layer | `nco`, `sync_fifo` |
| DAC | decoder for R-string or R-2R DACs | `rstring_dec` |
| all | registers, SPI, I2C, test logic | `spi_regs` (no I2C template) |

Synthesize only when the speed is modest:
- Flash ADC thermometer-to-binary encoder (`therm2bin`). At GHz rates it is custom and pipelined right behind the comparators.
- DEM in the feedback DAC of a delta-sigma ADC (`dwa`). In a continuous-time loop it sits inside the loop and eats the
  excess-loop-delay budget.
- Small timing-sensitive glue logic. Standard cells, but with manual or tightly constrained placement.

Stays custom: PFD, prescaler, comparators, asynchronous SAR logic, clock generators, retiming latches, switch drivers, the final
high-speed mux.

Note: a synthesized block still needs its own supply and isolation, because data-dependent switching current can couple into
the analog output (rules at the end).

## Common rules of the templates

- One clock `clk` (rising edge) and one reset `rst_n` (asynchronous, active low). Every other input is sampled by `clk`.
- `USE_RESET = 1` (default): flip-flops with reset, known state after reset. `USE_RESET = 0`: no reset logic, about 10 % less
  area; tie `rst_n` high. Use 0 when the host circuit has no reset net. The block then recovers from any power-up state; the
  header of each file says how and how fast. Four templates need help from the host: `afc_cal` (pulse `start`), `sar_logic`
  (ignore `done` before the first `start`), `spi_regs` (write every register), `sync_fifo` (read until `empty`).
- In a simulation with `USE_RESET = 0` the registers start as X. Counters and accumulators never leave X by themselves, so
  set them to any value (0 or random) at time 0. Silicon does this by itself.
- Parameters that remove registers (`REG_OUT`, `HOLD_OUT`, `HOLD_DATA`) are there to save area. Take the small setting when
  the next block registers the signal anyway.
- Latency is counted in `clk` cycles. Latency 1 = one register: the input is sampled at a clock edge and the output is valid
  after that edge.

## Templates

- **`div_int`** replaces the fixed divider chain after the prescaler. `N` = ratio (any integer from 2), `DUTY50` = 1 for a
  50 % output, 0 for a one-cycle pulse. `clk` = prescaler output, `out` = divided clock to the PFD. Starts by itself.
- **`div_prog`** replaces the programmable counter. Ratio on the bus `n` (`WIDTH` bits, 2 or more), read at each rising edge of
  `out`. For fractional-N set `FRAC` = 1: the ratio is `n` + `dn`; connect `dn` to `out` of `sdm_mash111`. Else tie `dn` low.
- **`sdm_mash111`** replaces the accumulator chain of a fractional-N control. `frac` / 2^`ACC_WIDTH` is the fraction. `out` is
  signed, 4 bits, -3 to +4, and goes to `dn` of `div_prog`. Its `clk` is the divider output (`out` of `div_prog`).
- **`afc_cal`** replaces the frequency counter and search logic for the VCO capacitor bank. `clk` = divided VCO (at least
  4 x the reference), `ref` = reference (as data), `band` (`BAND_BITS`) goes to the bank, `done` releases the loop. Set
  `target` or `TARGET` = 2^`WIN_LOG2` x f_clk wanted / f_ref. `BAND_UP_FASTER` = 0 if a larger code lowers the frequency.
- **`lock_detect`** replaces the analog lock detector. `clk` = reference, `err` = 1 when this cycle's phase error is outside the
  window (for example UP xor DN sampled after a delay). `lock` rises after `LOCK_COUNT` clean cycles, falls after `UNLOCK_COUNT` bad ones.
- **`dlf_pi`** replaces charge pump and loop filter in an ADPLL. `err` (signed, `IN_WIDTH`) from the TDC or bang-bang detector,
  `out` (`OUT_WIDTH`) to the DCO. Gains are 2^-`KP_SHIFT` and 2^-`KI_SHIFT`. The output saturates and starts at mid code.
- **`pipe_dec`** replaces the delay registers and overlap adder of a pipeline ADC. `d` = 2 bits per 1.5-bit stage, stage 0
  (first stage) at `d[1:0]`; `f` = final flash code; `out` has `STAGES` + `LAST_BITS` bits. `SPC` says how the stage codes
  arrive: 2 for the usual two-phase pipeline (two stages per clock cycle), 1 for one stage per cycle.
- **`sar_logic`** replaces the SAR sequencer and code register. `start` = sampling phase (high while sampling), `cmp` = comparator
  output (1 = keep the bit), `dac` = code to the capacitor DAC, `data` valid while `done` is high. One conversion takes
  `BITS` + 1 clock cycles. Only for a synchronous SAR with an external bit clock.
- **`cic_decim`** is the first decimation filter behind a delta-sigma modulator. `in` = bitstream (`IN_WIDTH` = 1) or
  multi-bit code, `RATE` = decimation ratio, `ORDER` = modulator order + 1. `out` is new when `valid` pulses, once per `RATE` cycles.
- **`therm2bin`** replaces the ROM encoder behind a comparator bank: 2^`BITS` - 1 thermometer inputs `t`, binary `bin`.
  `BUBBLE` = 1 counts the ones (removes any bubble), 0 is a multiplexer tree of a third to half the size. Modest speed only.
- **`deser`** replaces the output demux: `M` samples of `WIDTH` bits on `din` become one word on `dout`, with `valid` and a
  word clock `wclk` (capture `dout` on its rising edge). `sync` marks the first sample of a word; tie it low if not used.
- **`cal_acc`** replaces an analog offset-storage or trim loop. `err` = signed error or a comparator decision as +1 / -1, summed
  over 2^`LOG2N` samples; then `trim` (`TRIM_BITS`) moves one LSB against the sign. `en` = 0 freezes it. One instance per trim.
- **`therm_dec`** replaces the thermometer decoder of the unary MSB segment: `bin` (`BITS`) to 2^`BITS` - 1 lines `t`.
  `REG_OUT` = 0 saves most flip-flops when custom retiming latches follow.
- **`dwa`** replaces the element-rotation logic of a multi-bit DAC: `d` (0 to 2^`BITS`) elements are switched on, starting where
  the last sample stopped. `sel` has 2^`BITS` lines, one per unit element. Put it after `dsm2_dig` or after the quantizer.
- **`dsm2_dig`** shortens a long word in front of a small DAC: `in` (`IN_WIDTH`, unsigned) to `out` (`OUT_BITS`, 2 or more),
  second-order noise shaping. Keep `in` one output step above the bottom and two below the top. `REG_OUT` = 0 when `dwa` follows.
- **`nco`** is the signal source in front of a DAC: `fcw` sets f_out = `fcw` x f_clk / 2^`PHASE_WIDTH`. `out` is a sine (signed,
  `AMP_BITS`, quarter-wave table of 2^(`LUT_BITS`-2) words as logic), `msb` is a square wave.
- **`rstring_dec`** replaces the tap decoder of a resistor-string DAC: `bin` (`BITS`) to one-hot `sel` (2^`BITS` switches).
  `REG_OUT` = 1 keeps exactly one switch on; 0 is much smaller but may overlap two taps for a gate delay.
- **`spi_regs`** replaces hand-wired configuration latches: SPI slave, mode 0, `N_REGS` registers of `REG_WIDTH` bits on the flat
  bus `regs` (register a at `regs[a*REG_WIDTH +: REG_WIDTH]`). `sclk` is sampled by `clk` (f_clk at least 8 x f_sclk).
  `RESET_VALUE` gives the start values. Frame: 1 = write / 0 = read, address, data, MSB first.
- **`sync_fifo`** is a small buffer between two digital blocks on one clock: `WIDTH` x 2^`LOG2_DEPTH` flip-flops, `full`,
  `empty`, the oldest word always on `dout`. Above about 32 words use something else.

## Rules for a synthesized block in an analog design

- Give it its own supply pins (for example `DVDD`, `DVSS`) and connect them to the analog supply only at the top level or at
  the pads. Put a guard ring around it and keep it away from the VCO, the comparator inputs, the references and the DAC
  output. Reason: its switching current depends on the data and couples into the analog output through supply and substrate.
- Outputs that drive analog switches (`therm_dec`, `dwa`, `rstring_dec`, `sar_logic`, `afc_cal`) come from flip-flops. Route
  them short, or retime them in the custom latches next to the switches.
- Inputs that come from analog circuits (`cmp`, `err`, `t`) must be full-swing logic levels that are settled at the clock
  edge. Buffer them on the analog side. `ref` of `afc_cal` and the SPI pins may change at any time; they are synchronized inside.
- Run the block on the slowest clock that does the job (prescaler or divider output, reference, sample clock), never on the
  VCO itself.
- Not listed above means: no template yet. Ask for one or keep the block custom; do not bend a template to another job.

Check everything with `./check.sh` (testbench with iverilog, synthesis with and without reset, one line per template).
