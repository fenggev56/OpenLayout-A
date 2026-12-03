// lock_detect : counter-based lock detector
//
// Replaces : the analog lock detector (RC filter and Schmitt trigger on the PFD outputs).
// Used in  : PLL (lock flag for the system, start signal for blocks that wait for lock).
//
// Ports
//   clk    in  1  reference clock
//   rst_n  in  1  asynchronous reset, active low; tie high when USE_RESET = 0
//   err    in  1  phase-error flag, sampled once per clk cycle: 1 = the phase error of this
//                 cycle is outside the lock window (for example UP xor DN of the PFD, looked at
//                 a fixed delay after the reference edge). It must be a level at the clk edge.
//   lock   out 1  lock flag, registered
//
// Parameters
//   LOCK_COUNT    16  lock goes high after this many consecutive cycles with err = 0
//   UNLOCK_COUNT  4   lock goes low after this many consecutive cycles with err = 1
//   SYNC_STAGES   1   flip-flops on err before it is used (0, 1 or 2). Use 2 if err can change
//                     at any time; 0 only if err is already synchronous to clk.
//   USE_RESET     1   1: flip-flops with asynchronous reset, 0: no reset logic at all
//
// Timing : lock changes LOCK_COUNT + SYNC_STAGES (or UNLOCK_COUNT + SYNC_STAGES) clock edges
//          after err went to the new level and stayed there.
//
// Start-up without reset (USE_RESET = 0)
//   Every state is legal: one counter serves both directions and is compared with ">=", so a
//   power-up value above the threshold just ends the count at once. Whatever the power-up
//   state, lock equals the true condition after at most
//   max(LOCK_COUNT, UNLOCK_COUNT) + SYNC_STAGES cycles of steady err.

module lock_detect #(
    parameter LOCK_COUNT   = 16,
    parameter UNLOCK_COUNT = 4,
    parameter SYNC_STAGES  = 1,
    parameter USE_RESET    = 1
) (
    input  wire clk,
    input  wire rst_n,
    input  wire err,
    output reg  lock
);
    function integer clog2;
        input integer v;
        integer i;
        begin
            clog2 = 0;
            for (i = v - 1; i > 0; i = i >> 1) clog2 = clog2 + 1;
        end
    endfunction

    localparam MAXC = (LOCK_COUNT > UNLOCK_COUNT) ? LOCK_COUNT : UNLOCK_COUNT;
    localparam W    = (MAXC > 2) ? clog2(MAXC) : 1;
    localparam SS   = (SYNC_STAGES > 0) ? SYNC_STAGES : 1;
    localparam [W-1:0] TH_LOCK   = LOCK_COUNT - 1;
    localparam [W-1:0] TH_UNLOCK = UNLOCK_COUNT - 1;

    reg  [W-1:0]  cnt;
    reg  [SS-1:0] sy;

    wire [SS:0]   sy_x   = {sy, err};
    wire          e      = (SYNC_STAGES > 0) ? sy[SS-1] : err;
    wire          toward = (e == lock);                 // this cycle counts toward a change of lock
    wire          hit    = (cnt >= (lock ? TH_UNLOCK : TH_LOCK));
    wire [W-1:0]  cnt_n  = (toward && !hit) ? (cnt + 1'b1) : {W{1'b0}};
    wire          lock_n = (toward && hit) ? ~lock : lock;

    generate
        if (USE_RESET) begin : g_rst
            always @(posedge clk or negedge rst_n)
                if (!rst_n) begin
                    sy   <= {SS{1'b1}};
                    cnt  <= {W{1'b0}};
                    lock <= 1'b0;
                end else begin
                    sy   <= sy_x[SS-1:0];
                    cnt  <= cnt_n;
                    lock <= lock_n;
                end
        end else begin : g_norst
            always @(posedge clk) begin
                sy   <= sy_x[SS-1:0];
                cnt  <= cnt_n;
                lock <= lock_n;
            end
        end
    endgenerate
endmodule
