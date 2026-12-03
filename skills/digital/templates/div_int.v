// div_int : integer clock divider, divide by N
//
// Replaces : the chain of custom divide-by-2/3 cells or TSPC counter that follows the prescaler.
// Used in  : PLL (feedback divider after the prescaler, reference divider, output divider).
//
// Ports
//   clk    in  1  clock to be divided (rising edge)
//   rst_n  in  1  asynchronous reset, active low; tie high when USE_RESET = 0
//   out    out 1  divided clock, taken straight from a flip-flop (no glitches)
//
// Parameters
//   N          7  division ratio, any integer >= 2
//   DUTY50     1  1: out is high for floor(N/2) clk cycles and low for the rest (about 50 %)
//                 0: out is high for one clk cycle in every N
//   USE_RESET  1  1: flip-flops with asynchronous reset, 0: no reset logic at all
//
// Timing : the period of out is exactly N clk cycles. The first rising edge comes within N
//          cycles after reset. The phase of out against the release of reset is not specified.
//
// Start-up without reset (USE_RESET = 0)
//   The only state is a down counter of ceil(log2 N) bits that reloads N-1 when it reads 0.
//   From any power-up value it can only count down, so it reads 0 after at most
//   2^ceil(log2 N) - 1 cycles and is in the normal cycle from then on. out is decoded from the
//   counter and registered, so it is right one cycle later.

module div_int #(
    parameter N         = 7,
    parameter DUTY50    = 1,
    parameter USE_RESET = 1
) (
    input  wire clk,
    input  wire rst_n,
    output wire out
);
    function integer clog2;
        input integer v;
        integer i;
        begin
            clog2 = 0;
            for (i = v - 1; i > 0; i = i >> 1) clog2 = clog2 + 1;
        end
    endfunction

    localparam W    = clog2(N);
    localparam POW2 = ((1 << W) == N);
    localparam [W-1:0] RELOAD = N - 1;
    localparam [W-1:0] HALF   = N / 2;

    reg  [W-1:0] cnt;
    reg          out_r;

    wire         zero  = (cnt == {W{1'b0}});
    wire [W-1:0] cnt_n = zero ? RELOAD : (cnt - 1'b1);
    wire         out_n = DUTY50 ? (cnt < HALF) : zero;

    generate
        if (USE_RESET) begin : g_rst
            always @(posedge clk or negedge rst_n)
                if (!rst_n) begin
                    cnt   <= {W{1'b0}};
                    out_r <= 1'b0;
                end else begin
                    cnt   <= cnt_n;
                    out_r <= out_n;
                end
        end else begin : g_norst
            always @(posedge clk) begin
                cnt   <= cnt_n;
                out_r <= out_n;
            end
        end
    endgenerate

    // With N a power of two the top counter bit already is the 50 % output; out_r is then
    // unused and removed by synthesis.
    assign out = (DUTY50 && POW2) ? cnt[W-1] : out_r;
endmodule
