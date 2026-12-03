// sar_logic : synchronous successive-approximation controller
//
// Replaces : the custom shift-register sequencer and code register of a SAR ADC.
// Used in  : ADC (synchronous SAR at low or moderate speed; also a SAR-type calibration loop).
//
// Ports
//   clk    in  1     bit clock: one comparator decision per cycle
//   rst_n  in  1     asynchronous reset, active low; tie high when USE_RESET = 0
//   start  in  1     synchronous, has priority. While high the DAC code is the first trial
//                    (100..0) and done is low; the conversion runs when start is low. Connect
//                    the sampling phase (high while the input is sampled) or a one-cycle pulse.
//   cmp    in  1     comparator decision for the code on dac: 1 = keep the bit under test
//                    (input above the DAC level), 0 = clear it
//   dac    out BITS  code to the DAC, registered
//   data   out BITS  conversion result
//   done   out 1     high from the end of a conversion until the next start
//
// Parameters
//   BITS       8  resolution (>= 2)
//   HOLD_DATA  0  0: data is the same register as dac; it is valid while done is high
//                 1: data has its own register, loaded when done rises, and keeps the result
//                    during the next conversion (BITS more flip-flops)
//   USE_RESET  1  1: flip-flops with asynchronous reset, 0: no reset logic at all
//
// Timing : start is high at edge 0. Edges 1 ... BITS each take one decision: cmp at edge j
//          belongs to the code that dac shows after edge j-1, so comparator and DAC have one
//          clk period to settle. done and data are valid after edge BITS.
//          Latency = BITS clock cycles after start; one conversion needs BITS + 1 cycles.
// Area note : there is no sequencer. The bit under test is the lowest 1 of the code register
//          (all bits below it are still 0), so BITS + 1 flip-flops are enough.
//
// Start-up without reset (USE_RESET = 0)
//   start has priority over everything and writes all state bits that control the sequence
//   (code and done flag), so the first conversion begun with start is correct from any
//   power-up state. Before the first start a random state either sits idle or runs to done
//   within BITS cycles; it cannot lock up. WEAKER POINT: done may be high (or pulse) once
//   before the first start, with a meaningless data word.

module sar_logic #(
    parameter BITS      = 8,
    parameter HOLD_DATA = 0,
    parameter USE_RESET = 1
) (
    input  wire            clk,
    input  wire            rst_n,
    input  wire            start,
    input  wire            cmp,
    output wire [BITS-1:0] dac,
    output wire [BITS-1:0] data,
    output wire            done
);
    localparam [BITS-1:0] MSB = 1 << (BITS - 1);

    reg  [BITS-1:0] code;
    reg             fin;
    reg  [BITS-1:0] data_r;

    wire [BITS-1:0] t      = code & (~code + 1'b1);            // lowest set bit = bit under test
    wire [BITS-1:0] kept   = cmp ? code : (code & ~t);
    wire [BITS-1:0] step   = kept | (t >> 1);                  // decide this bit, try the next
    wire [BITS-1:0] code_n = start ? MSB : (fin ? code : step);
    wire            fin_n  = start ? 1'b0 : (fin | code[0]);   // the LSB was under test
    wire            load   = ~start & ~fin & code[0];
    wire [BITS-1:0] data_n = load ? step : data_r;

    generate
        if (USE_RESET) begin : g_rst
            always @(posedge clk or negedge rst_n)
                if (!rst_n) begin
                    code   <= {BITS{1'b0}};
                    fin    <= 1'b0;
                    data_r <= {BITS{1'b0}};
                end else begin
                    code   <= code_n;
                    fin    <= fin_n;
                    data_r <= data_n;
                end
        end else begin : g_norst
            always @(posedge clk) begin
                code   <= code_n;
                fin    <= fin_n;
                data_r <= data_n;
            end
        end
    endgenerate

    assign dac  = code;
    assign done = fin;
    assign data = HOLD_DATA ? data_r : code;       // data_r is removed when HOLD_DATA = 0
endmodule
