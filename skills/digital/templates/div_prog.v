// div_prog : programmable clock divider, ratio from the bus n (plus a signed correction dn)
//
// Replaces : the programmable (P/S or multi-modulus) counter of the feedback divider.
// Used in  : PLL (feedback divider of an integer-N synthesizer, after the prescaler; with
//            FRAC = 1 and sdm_mash111 on dn the divider of a fractional-N synthesizer).
//
// Ports
//   clk    in  1      clock to be divided (rising edge)
//   rst_n  in  1      asynchronous reset, active low; tie high when USE_RESET = 0
//   n      in  WIDTH  division ratio (integer part when FRAC = 1)
//   dn     in  4      signed correction, -8 ... +7, added to n when FRAC = 1: connect out of
//                     sdm_mash111. Ignored when FRAC = 0 (tie low).
//   out    out 1      divided clock, taken straight from a flip-flop (no glitches)
//
// Parameters
//   WIDTH      6  width of n and of the counter (>= 2). The ratio in use, n (FRAC = 0) or
//                 n + dn (FRAC = 1), must be 2 ... 2^WIDTH - 1.
//   FRAC       0  1: the ratio is n + dn (one WIDTH-bit adder more), for fractional-N
//   DUTY50     1  1: out is high for ceil(n/2) clk cycles and low for the rest
//                 0: out is high for one clk cycle in every n
//   USE_RESET  1  1: flip-flops with asynchronous reset, 0: no reset logic at all
//
// Timing : the counter runs n, n-1, ... 2, 1 and reloads n, so one period of out is n clk
//          cycles. n (and dn) is read at one clock edge per period: the edge at which out
//          rises. A new value acts on the period that starts there. Clock the block that makes
//          n or dn with out (sdm_mash111.clk = out): the value then changes right after it was
//          read and has a whole period to settle before the next read.
//          The rising edge of out is made by the reload alone, so every period has exactly one
//          rising edge whatever n does (at least one cycle high and one cycle low). With
//          DUTY50 = 1 only the falling edge depends on n/2 of the n present at that time.
//
// Start-up without reset (USE_RESET = 0)
//   The state is the down counter and the out flip-flop. The counter reloads the ratio
//   whenever it reads 1 or the illegal value 0, otherwise it counts down. So from any power-up
//   value it reaches 1 within 2^WIDTH - 2 cycles and is in the normal cycle from then on.
//   Every reload sets out, and out is cleared again before the next reload, so out is right
//   from the first reload on.

module div_prog #(
    parameter WIDTH     = 6,
    parameter FRAC      = 0,
    parameter DUTY50    = 1,
    parameter USE_RESET = 1
) (
    input  wire             clk,
    input  wire             rst_n,
    input  wire [WIDTH-1:0] n,
    input  wire signed [3:0] dn,
    output reg              out
);
    reg  [WIDTH-1:0] cnt;

    wire signed [WIDTH+3:0] dn_x = dn;                         // sign extension
    wire [WIDTH-1:0] n_use = FRAC ? (n + dn_x[WIDTH-1:0]) : n;

    wire             tc    = ~|cnt[WIDTH-1:1];                 // count is 1 (or 0): reload
    wire [WIDTH-1:0] dec   = cnt - 1'b1;
    wire [WIDTH-1:0] cnt_n = tc ? n_use : dec;
    // out rises with the reload and stays high while the next count is above half the ratio
    wire             out_n = tc | (DUTY50 ? (out & (dec > {1'b0, n_use[WIDTH-1:1]})) : 1'b0);

    generate
        if (USE_RESET) begin : g_rst
            always @(posedge clk or negedge rst_n)
                if (!rst_n) begin
                    cnt <= {WIDTH{1'b0}};
                    out <= 1'b0;
                end else begin
                    cnt <= cnt_n;
                    out <= out_n;
                end
        end else begin : g_norst
            always @(posedge clk) begin
                cnt <= cnt_n;
                out <= out_n;
            end
        end
    endgenerate
endmodule
