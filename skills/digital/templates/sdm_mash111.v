// sdm_mash111 : MASH 1-1-1 sigma-delta modulator (third order, three first-order accumulators)
//
// Replaces : the hand-drawn accumulator chain and noise-cancellation logic of a fractional-N
//            divider control.
// Used in  : PLL (fractional-N synthesizer). Clock it with the divider output and connect out
//            to dn of div_prog (FRAC = 1), which adds it to the integer ratio.
//
// Ports
//   clk    in  1          clock, one step per divider period
//   rst_n  in  1          asynchronous reset, active low; tie high when USE_RESET = 0
//   frac   in  ACC_WIDTH  fraction, unsigned: mean(out) = frac / 2^ACC_WIDTH
//   out    out 4          signed (two's complement), range -3 ... +4, registered
//
// Parameters
//   ACC_WIDTH  16  accumulator width = fraction resolution
//   USE_RESET  1   1: flip-flops with asynchronous reset, 0: no reset logic at all
//
// Timing : latency 3 clock cycles (frac sampled at edge k acts on out after edge k+2).
//          Exactly: 2^ACC_WIDTH * out[k] = frac[k-2] - (a3[k] - 3 a3[k-1] + 3 a3[k-2] - a3[k-3]),
//          with a3 the third accumulator, so the quantization noise is shaped by (1 - z^-1)^3.
//          Every stage adds registered values only: the longest path is one ACC_WIDTH-bit adder.
//
// Reset sets the first accumulator to 1 (an odd start value gives a long, tone-free sequence
// for every frac) and everything else to 0.
//
// Start-up without reset (USE_RESET = 0)
//   Every accumulator value is a legal state (it only sets the phase of the noise sequence),
//   and the six carry delay flip-flops and the output register are refilled from the
//   accumulators within 3 cycles. So out obeys the equation above from the 4th clock edge on,
//   whatever the power-up state. The start value of the sequence is then random; if it happens
//   to be even, some values of frac give a shorter sequence with stronger tones.

module sdm_mash111 #(
    parameter ACC_WIDTH = 16,
    parameter USE_RESET = 1
) (
    input  wire                 clk,
    input  wire                 rst_n,
    input  wire [ACC_WIDTH-1:0] frac,
    output reg  signed [3:0]    out
);
    reg  [ACC_WIDTH-1:0] a1, a2, a3;
    reg                  c1d1, c1d2, c2d1, c2d2, c3d1, c3d2;

    wire [ACC_WIDTH:0] s1 = {1'b0, a1} + {1'b0, frac};
    wire [ACC_WIDTH:0] s2 = {1'b0, a2} + {1'b0, a1};
    wire [ACC_WIDTH:0] s3 = {1'b0, a3} + {1'b0, a2};
    wire               c1 = s1[ACC_WIDTH];
    wire               c2 = s2[ACC_WIDTH];
    wire               c3 = s3[ACC_WIDTH];

    // out = c1 z^-2 + c2 (z^-1 - z^-2) + c3 (1 - 2 z^-1 + z^-2)
    wire [3:0] out_n = {3'b000, c1d2} + {3'b000, c2d1} - {3'b000, c2d2}
                     + {3'b000, c3} - {2'b00, c3d1, 1'b0} + {3'b000, c3d2};

    generate
        if (USE_RESET) begin : g_rst
            always @(posedge clk or negedge rst_n)
                if (!rst_n) begin
                    a1 <= {{(ACC_WIDTH-1){1'b0}}, 1'b1};
                    a2 <= {ACC_WIDTH{1'b0}};
                    a3 <= {ACC_WIDTH{1'b0}};
                    {c1d1, c1d2, c2d1, c2d2, c3d1, c3d2} <= 6'b0;
                    out <= 4'sd0;
                end else begin
                    a1 <= s1[ACC_WIDTH-1:0];
                    a2 <= s2[ACC_WIDTH-1:0];
                    a3 <= s3[ACC_WIDTH-1:0];
                    c1d1 <= c1;  c1d2 <= c1d1;
                    c2d1 <= c2;  c2d2 <= c2d1;
                    c3d1 <= c3;  c3d2 <= c3d1;
                    out <= out_n;
                end
        end else begin : g_norst
            always @(posedge clk) begin
                a1 <= s1[ACC_WIDTH-1:0];
                a2 <= s2[ACC_WIDTH-1:0];
                a3 <= s3[ACC_WIDTH-1:0];
                c1d1 <= c1;  c1d2 <= c1d1;
                c2d1 <= c2;  c2d2 <= c2d1;
                c3d1 <= c3;  c3d2 <= c3d1;
                out <= out_n;
            end
        end
    endgenerate
endmodule
