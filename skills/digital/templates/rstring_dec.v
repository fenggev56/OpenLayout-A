// rstring_dec : binary to one-hot decoder for the tap switches of a resistor-string DAC
//
// Replaces : the hand-drawn tap decoder (NAND/NOR tree) next to the resistor string.
// Used in  : DAC (R-string, and the coarse string of a segmented or R-2R DAC; also a reference
//            ladder tap select or a trim multiplexer in an ADC).
//
// Ports
//   clk    in  1       DAC update clock
//   rst_n  in  1       asynchronous reset, active low; tie high when USE_RESET = 0
//   bin    in  BITS    binary input
//   sel    out 2^BITS  one-hot switch select: sel[bin] = 1, all others 0
//
// Parameters
//   BITS       4  input width; 2^BITS taps
//   REG_OUT    1  1: sel comes from flip-flops (2^BITS of them): exactly one switch is on at
//                    any time, apart from the clock-to-output spread of the flip-flops
//                 0: bin is registered (BITS flip-flops) and decoded after the register; much
//                    smaller for BITS > 3, but two taps can be on or all off for a gate delay
//                    after the clock edge
//   USE_RESET  1  1: flip-flops with asynchronous reset (tap 0 selected), 0: no reset logic
//
// Timing : latency 1 clock cycle.
//
// Start-up without reset (USE_RESET = 0)
//   The registers have no feedback and are rewritten every cycle: sel is one-hot and correct
//   after the first clock edge. Before that edge several switches may be on at once (REG_OUT = 1).

module rstring_dec #(
    parameter BITS      = 4,
    parameter REG_OUT   = 1,
    parameter USE_RESET = 1
) (
    input  wire                  clk,
    input  wire                  rst_n,
    input  wire [BITS-1:0]       bin,
    output wire [(1<<BITS)-1:0]  sel
);
    localparam N = 1 << BITS;

    reg  [BITS-1:0] b_r;
    reg  [N-1:0]    s_r;
    wire [BITS-1:0] b = REG_OUT ? bin : b_r;
    wire [N-1:0]    dec;

    genvar i;
    generate
        for (i = 0; i < N; i = i + 1) begin : g_dec
            assign dec[i] = (b == i);
        end
    endgenerate

    generate
        if (USE_RESET) begin : g_rst
            always @(posedge clk or negedge rst_n)
                if (!rst_n) begin
                    b_r <= {BITS{1'b0}};
                    s_r <= {{(N-1){1'b0}}, 1'b1};
                end else begin
                    b_r <= bin;
                    s_r <= dec;
                end
        end else begin : g_norst
            always @(posedge clk) begin
                b_r <= bin;
                s_r <= dec;
            end
        end
    endgenerate

    assign sel = REG_OUT ? s_r : dec;        // the unused register is removed by synthesis
endmodule
