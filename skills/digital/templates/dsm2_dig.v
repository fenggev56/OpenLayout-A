// dsm2_dig : second-order digital delta-sigma modulator (error feedback), multi-bit output
//
// Replaces : nothing analog; it shortens the word in front of a DAC so that a few unit
//            elements (with dwa) reach the resolution of a long word.
// Used in  : DAC (oversampled / delta-sigma DAC, behind the interpolation filter); also the
//            fractional part of a DCO control word in an ADPLL.
//
// Ports
//   clk    in  1         oversampling clock
//   rst_n  in  1         asynchronous reset, active low; tie high when USE_RESET = 0
//   in     in  IN_WIDTH  input word, unsigned
//   out    out OUT_BITS  output word, unsigned; mean(out) * 2^F = mean(in), F = IN_WIDTH - OUT_BITS
//
// Parameters
//   IN_WIDTH   12  width of in
//   OUT_BITS   4   width of out, 2 <= OUT_BITS < IN_WIDTH (3 or more is practical)
//   REG_OUT    1   1: out is registered. 0: out comes straight from the adder (one cycle less
//                  latency, OUT_BITS flip-flops fewer); use it only when the next block
//                  registers it at once (dwa and therm_dec do).
//   USE_RESET  1   1: flip-flops with asynchronous reset, 0: no reset logic at all
//
// Function : v = in + 2 e[k-1] - e[k-2];  out = v / 2^F (floor), limited to 0 ... 2^OUT_BITS - 1;
//            e[k] = the F low bits of v.  So out * 2^F = in - (1 - 2 z^-1 + z^-2) e: the
//            truncation error is shaped by (1 - z^-1)^2.
//            Input range without limiting: 2^F <= in <= 2^IN_WIDTH - 2^(F+1), that is one output
//            step of headroom at the bottom and two at the top. Outside it the output clips
//            (more noise, no instability).
// Timing : latency 1 clock cycle with REG_OUT = 1, 0 with REG_OUT = 0.
//
// Start-up without reset (USE_RESET = 0)
//   The state is the last two truncation errors, F bits each. They are stored as the low bits
//   of v, so every bit pattern is a legal error value, also after clipping, and a state is
//   forgotten after two samples. The modulator cannot become unstable or stick, whatever the
//   power-up state.

module dsm2_dig #(
    parameter IN_WIDTH  = 12,
    parameter OUT_BITS  = 4,
    parameter REG_OUT   = 1,
    parameter USE_RESET = 1
) (
    input  wire                clk,
    input  wire                rst_n,
    input  wire [IN_WIDTH-1:0] in,
    output wire [OUT_BITS-1:0] out
);
    localparam F  = IN_WIDTH - OUT_BITS;
    localparam VW = IN_WIDTH + 2;                // v as a two's complement number

    reg  [F-1:0]        e1, e2;
    reg  [OUT_BITS-1:0] out_r;

    wire [VW-1:0] v     = {2'b00, in} + {{(VW-F-1){1'b0}}, e1, 1'b0} - {{(VW-F){1'b0}}, e2};
    wire          neg   = v[VW-1];
    wire          over  = v[VW-2];               // v >= 2^IN_WIDTH
    wire [OUT_BITS-1:0] y = neg  ? {OUT_BITS{1'b0}}
                          : over ? {OUT_BITS{1'b1}}
                          :        v[IN_WIDTH-1:F];

    generate
        if (USE_RESET) begin : g_rst
            always @(posedge clk or negedge rst_n)
                if (!rst_n) begin
                    e1    <= {F{1'b0}};
                    e2    <= {F{1'b0}};
                    out_r <= {OUT_BITS{1'b0}};
                end else begin
                    e1    <= v[F-1:0];
                    e2    <= e1;
                    out_r <= y;
                end
        end else begin : g_norst
            always @(posedge clk) begin
                e1    <= v[F-1:0];
                e2    <= e1;
                out_r <= y;
            end
        end
    endgenerate

    assign out = REG_OUT ? out_r : y;            // out_r is removed when REG_OUT = 0
endmodule
