// therm_dec : binary-to-thermometer decoder
//
// Replaces : the hand-drawn row/column or full thermometer decoder of the unary MSB segment.
// Used in  : DAC (current-steering: MSB segment, in front of the retiming latches and switch
//            drivers, which stay custom); also the unit-element select of a capacitor DAC.
//
// Ports
//   clk    in  1           DAC update clock
//   rst_n  in  1           asynchronous reset, active low; tie high when USE_RESET = 0
//   bin    in  BITS        binary input
//   t      out 2^BITS - 1  thermometer code: t[i] = 1 when bin > i (bin of the t lines are high)
//
// Parameters
//   BITS       4  input width; 2^BITS - 1 unit elements
//   REG_OUT    1  1: t comes from flip-flops (2^BITS - 1 of them); all lines switch together
//                 0: bin is registered (BITS flip-flops) and decoded after the register; smaller,
//                    but the t lines settle at different times after the clock edge. Use it only
//                    when retiming latches follow.
//   USE_RESET  1  1: flip-flops with asynchronous reset (t = 0), 0: no reset logic at all
//
// Timing : latency 1 clock cycle.
//
// Start-up without reset (USE_RESET = 0)
//   The registers have no feedback and are rewritten every cycle: t is correct after the first
//   clock edge.

module therm_dec #(
    parameter BITS      = 4,
    parameter REG_OUT   = 1,
    parameter USE_RESET = 1
) (
    input  wire                  clk,
    input  wire                  rst_n,
    input  wire [BITS-1:0]       bin,
    output wire [(1<<BITS)-2:0]  t
);
    localparam N = (1 << BITS) - 1;

    reg  [BITS-1:0] b_r;
    reg  [N-1:0]    t_r;
    wire [BITS-1:0] b = REG_OUT ? bin : b_r;
    wire [N-1:0]    dec;

    genvar i;
    generate
        for (i = 0; i < N; i = i + 1) begin : g_dec
            assign dec[i] = (b > i);
        end
    endgenerate

    generate
        if (USE_RESET) begin : g_rst
            always @(posedge clk or negedge rst_n)
                if (!rst_n) begin
                    b_r <= {BITS{1'b0}};
                    t_r <= {N{1'b0}};
                end else begin
                    b_r <= bin;
                    t_r <= dec;
                end
        end else begin : g_norst
            always @(posedge clk) begin
                b_r <= bin;
                t_r <= dec;
            end
        end
    endgenerate

    assign t = REG_OUT ? t_r : dec;          // the unused register is removed by synthesis
endmodule
