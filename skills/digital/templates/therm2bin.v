// therm2bin : thermometer-to-binary encoder with bubble suppression
//
// Replaces : the ROM or wired-OR encoder behind the comparator bank of a flash ADC.
// Used in  : ADC (flash, the flash sub-ADC of a pipeline or SAR, a multi-bit delta-sigma
//            quantizer). Only at modest speed: at GHz rates the encoder is custom and pipelined.
//
// Ports
//   clk    in  1           sample clock
//   rst_n  in  1           asynchronous reset, active low; tie high when USE_RESET = 0
//   t      in  2^BITS - 1  thermometer code from the comparators, t[0] = lowest threshold
//   bin    out BITS        binary code, registered
//
// Parameters
//   BITS       4  output resolution; 2^BITS - 1 comparators
//   BUBBLE     1  1: ones counter (adder tree). bin = number of ones in t, so any bubble
//                    pattern gives the code nearest to the true one and never a sparkle code.
//                 0: binary-search multiplexer tree, a third to half of the area and faster. It
//                    returns the position of one real 1-to-0 transition, so a bubble moves the
//                    result by no more than its distance from the true transition (no sparkle
//                    code either), but it does not average bubbles out.
//   USE_RESET  1  1: flip-flops with asynchronous reset, 0: no reset logic at all
//
// Timing : latency 1 clock cycle (t sampled at an edge, bin valid after it). The comparator
//          outputs go straight into logic: they must be settled latch outputs at the clk edge.
//
// Start-up without reset (USE_RESET = 0)
//   The only registers are the output word, rewritten every cycle. bin is correct after the
//   first clock edge.

module therm2bin #(
    parameter BITS      = 4,
    parameter BUBBLE    = 1,
    parameter USE_RESET = 1
) (
    input  wire                  clk,
    input  wire                  rst_n,
    input  wire [(1<<BITS)-2:0]  t,
    output reg  [BITS-1:0]       bin
);
    wire [BITS-1:0] bin_n;

    genvar l, j;
    generate
        if (BUBBLE) begin : g_ones
            // Adder tree. Level l holds 2^(BITS-l) counts of l bits. A node adds two counts of
            // the level below and one more input as carry-in: 2^BITS - 1 - BITS full adders.
            for (l = 1; l <= BITS; l = l + 1) begin : g_lvl
                wire [l*(1<<(BITS-l))-1:0] s;
                for (j = 0; j < (1 << (BITS-l)); j = j + 1) begin : g_node
                    if (l == 1) begin : g_leaf
                        assign s[j] = t[j];
                    end else begin : g_add
                        assign s[j*l +: l] = g_lvl[l-1].s[(2*j)*(l-1) +: (l-1)]
                                           + g_lvl[l-1].s[(2*j+1)*(l-1) +: (l-1)]
                                           + t[(1<<BITS) - (1<<(BITS-l+1)) + j];
                    end
                end
            end
            assign bin_n = g_lvl[BITS].s;
        end else begin : g_mux
            // Binary search: bit b of the result is the comparator in the middle of the range
            // that the higher bits have selected.
            reg  [BITS-1:0] r;
            integer         b;
            always @* begin
                r = {BITS{1'b0}};
                for (b = BITS - 1; b >= 0; b = b - 1)
                    r[b] = t[(r | (1 << b)) - 1];
            end
            assign bin_n = r;
        end
    endgenerate

    generate
        if (USE_RESET) begin : g_rst
            always @(posedge clk or negedge rst_n)
                if (!rst_n) bin <= {BITS{1'b0}};
                else        bin <= bin_n;
        end else begin : g_norst
            always @(posedge clk) bin <= bin_n;
        end
    endgenerate
endmodule
