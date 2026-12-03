// afc_cal : VCO band calibration (automatic frequency calibration) by binary search
//
// Replaces : the frequency counter, comparator and successive-approximation state machine that
//            pick the capacitor-bank code of an LC or ring VCO before the loop is closed.
// Used in  : PLL (coarse tuning at start-up).
//
// Ports
//   clk     in  1           the VCO signal after the prescaler (the clock that is counted).
//                           Its frequency must be at least 4 times the reference frequency.
//   rst_n   in  1           asynchronous reset, active low; tie high when USE_RESET = 0
//   start   in  1           synchronous restart. While high the search is held at its first
//                           step (band = mid code); it runs after start goes low. Tie low when
//                           the reset alone starts the calibration.
//   ref     in  1           reference clock, used as data: synchronized (2 flip-flops) and its
//                           rising edges mark the counting window
//   target  in  COUNT_BITS  wanted number of clk cycles in one window (ignored if TARGET != 0)
//   band    out BAND_BITS   band code to the VCO, registered
//   done    out 1           high when the search has finished; band is then held
//
// Parameters
//   BAND_BITS       4  width of the band code = number of search steps
//   COUNT_BITS      8  width of the cycle counter (it saturates, it does not wrap)
//   WIN_LOG2        3  the window is 2^WIN_LOG2 reference periods
//   TARGET          0  if not 0, a fixed target and the target port is unused (tie it low).
//                      target = 2^WIN_LOG2 * f_clk_wanted / f_ref
//   BAND_UP_FASTER  1  1: a larger band code gives a higher VCO frequency, 0: a lower one
//   USE_RESET       1  1: flip-flops with asynchronous reset, 0: no reset logic at all
//
// Timing : each of the BAND_BITS steps takes 2^WIN_LOG2 + 1 reference periods (one period for
//          the VCO to settle on the new code, then the window). The count has an error of one
//          clk cycle, so choose the window long enough that one band step changes the count by
//          several cycles. Result with BAND_UP_FASTER = 1: the largest code whose count is not
//          above the target (the nearest frequency below the target); with 0 the same from
//          the other side. After done every register but the 3 synchronizer flip-flops is still.
//
// Start-up without reset (USE_RESET = 0)
//   start puts every register that matters into the first search step, so a calibration begun
//   with start is correct from any power-up state. WEAKER GUARANTEE without start: from any
//   state the machine still ends with done = 1 within BAND_BITS steps (the step marker only
//   shifts out; a missing or multiple marker also ends), but the band code is then not a
//   calibrated one. A host without a reset net must pulse start (for example from the PLL
//   enable).

module afc_cal #(
    parameter BAND_BITS      = 4,
    parameter COUNT_BITS     = 8,
    parameter WIN_LOG2       = 3,
    parameter TARGET         = 0,
    parameter BAND_UP_FASTER = 1,
    parameter USE_RESET      = 1
) (
    input  wire                  clk,
    input  wire                  rst_n,
    input  wire                  start,
    input  wire                  ref,
    input  wire [COUNT_BITS-1:0] target,
    output reg  [BAND_BITS-1:0]  band,
    output reg                   done
);
    localparam [BAND_BITS-1:0] MSB = 1 << (BAND_BITS - 1);

    reg  [2:0]            rs;       // reference synchronizer and edge detector
    reg  [WIN_LOG2:0]     win;      // 0: wait for an edge, 1 ... 2^WIN_LOG2: reference periods counted
    reg  [COUNT_BITS-1:0] cnt;      // clk cycles in the window
    reg  [BAND_BITS-1:0]  bsel;     // one-hot marker of the bit under test, 0 = finished

    wire [COUNT_BITS-1:0] tgt  = (TARGET != 0) ? TARGET : target;
    wire                  run  = |bsel;
    wire                  rise = rs[1] & ~rs[2];
    wire                  last = win[WIN_LOG2];
    wire                  fast = (cnt >= tgt);          // cnt is one below the number of cycles
    wire                  drop = BAND_UP_FASTER ? fast : ~fast;

    reg  [WIN_LOG2:0]     win_n;
    reg  [COUNT_BITS-1:0] cnt_n;
    reg  [BAND_BITS-1:0]  band_n;
    reg  [BAND_BITS-1:0]  bsel_n;

    always @* begin
        win_n  = win;
        cnt_n  = cnt;
        band_n = band;
        bsel_n = bsel;
        if (start) begin
            win_n  = {(WIN_LOG2+1){1'b0}};
            cnt_n  = {COUNT_BITS{1'b0}};
            band_n = MSB;
            bsel_n = MSB;
        end else if (run) begin
            if (win == {(WIN_LOG2+1){1'b0}}) cnt_n = {COUNT_BITS{1'b0}};
            else if (!(&cnt))                cnt_n = cnt + 1'b1;
            if (rise) begin
                if (last) begin
                    win_n  = {(WIN_LOG2+1){1'b0}};
                    band_n = (drop ? (band & ~bsel) : band) | (bsel >> 1);
                    bsel_n = bsel >> 1;
                end else begin
                    win_n  = win + 1'b1;
                end
            end
        end
    end

    wire [2:0] rs_n   = {rs[1:0], ref};
    wire       done_n = ~|bsel_n;

    generate
        if (USE_RESET) begin : g_rst
            always @(posedge clk or negedge rst_n)
                if (!rst_n) begin
                    rs   <= 3'b111;              // no false edge if ref is high at release
                    win  <= {(WIN_LOG2+1){1'b0}};
                    cnt  <= {COUNT_BITS{1'b0}};
                    band <= MSB;
                    bsel <= MSB;
                    done <= 1'b0;
                end else begin
                    rs   <= rs_n;
                    win  <= win_n;
                    cnt  <= cnt_n;
                    band <= band_n;
                    bsel <= bsel_n;
                    done <= done_n;
                end
        end else begin : g_norst
            always @(posedge clk) begin
                rs   <= rs_n;
                win  <= win_n;
                cnt  <= cnt_n;
                band <= band_n;
                bsel <= bsel_n;
                done <= done_n;
            end
        end
    endgenerate
endmodule
