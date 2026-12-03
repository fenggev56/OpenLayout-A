// cal_acc : calibration accumulator with a one-LSB step trim output
//
// Replaces : the analog auto-zero / offset-storage loop, or a hand-built up-down counter that
//            drives a trim DAC.
// Used in  : ADC (comparator offset, stage gain, channel mismatch or timing-skew calibration:
//            one instance per trimmed quantity); also DAC current-source trim loops.
//
// Ports
//   clk    in  1          clock of the error samples
//   rst_n  in  1          asynchronous reset, active low; tie high when USE_RESET = 0
//   en     in  1          1: take the sample of this cycle; 0: everything holds (trim frozen)
//   err    in  IN_WIDTH   error sample, signed (two's complement). For a comparator decision
//                         use IN_WIDTH = 2 and connect +1 (01) / -1 (11).
//   trim   out TRIM_BITS  trim code, unsigned, registered; it stops at 0 and at full scale
//
// Parameters
//   IN_WIDTH   2  width of err
//   TRIM_BITS  6  width of the trim code
//   LOG2N      6  the error is summed over 2^LOG2N samples before each step (>= 1)
//   DEADBAND   0  no step while |sum| <= DEADBAND (sum = average * 2^LOG2N)
//   INVERT     0  0: a positive sum lowers the trim code, a negative sum raises it
//                 1: the other way round
//   USE_RESET  1  1: flip-flops with asynchronous reset (trim starts at mid code 100..0),
//                 0: no reset logic at all
//
// Timing : trim can change by one LSB every 2^LOG2N enabled samples, at the clock edge that
//          takes the last sample of the window. Worst-case settling: 2^(TRIM_BITS-1) windows
//          after reset, 2^TRIM_BITS - 1 windows from an end of the range.
//
// Start-up without reset (USE_RESET = 0)
//   Every state is legal: the trim counter saturates, and sum and sample counter can start
//   anywhere. The first window is shorter than 2^LOG2N and starts from a random sum, so its one
//   step may go the wrong way; from the second window on every step is right. The loop then
//   walks from the random start code to the same end value as with reset.

module cal_acc #(
    parameter IN_WIDTH  = 2,
    parameter TRIM_BITS = 6,
    parameter LOG2N     = 6,
    parameter DEADBAND  = 0,
    parameter INVERT    = 0,
    parameter USE_RESET = 1
) (
    input  wire                       clk,
    input  wire                       rst_n,
    input  wire                       en,
    input  wire signed [IN_WIDTH-1:0] err,
    output reg  [TRIM_BITS-1:0]       trim
);
    localparam AW = IN_WIDTH + LOG2N;
    localparam signed [AW:0] DB = DEADBAND;

    reg  signed [AW-1:0]    acc;
    reg  [LOG2N-1:0]        cnt;

    wire signed [IN_WIDTH-1:0] e_g = en ? err : {IN_WIDTH{1'b0}};   // 0 holds acc while en = 0
    wire signed [AW-1:0]    e_x  = e_g;                     // sign extension
    wire signed [AW-1:0]    sum  = acc + e_x;
    wire signed [AW:0]      s_x  = sum;
    wire                    last = &cnt;
    wire                    pos  = (s_x > DB);
    wire                    neg  = (s_x < -DB);
    wire                    up   = INVERT ? pos : neg;
    wire                    dn   = INVERT ? neg : pos;

    wire [LOG2N-1:0]        cnt_n  = cnt + en;
    wire signed [AW-1:0]    acc_n  = (en && last) ? {AW{1'b0}} : sum;
    wire [TRIM_BITS-1:0]    trim_n = !(en && last)      ? trim
                                   : (up && !(&trim))   ? (trim + 1'b1)
                                   : (dn && (|trim))    ? (trim - 1'b1)
                                   :                      trim;

    generate
        if (USE_RESET) begin : g_rst
            always @(posedge clk or negedge rst_n)
                if (!rst_n) begin
                    acc  <= {AW{1'b0}};
                    cnt  <= {LOG2N{1'b0}};
                    trim <= 1 << (TRIM_BITS - 1);
                end else begin
                    acc  <= acc_n;
                    cnt  <= cnt_n;
                    trim <= trim_n;
                end
        end else begin : g_norst
            always @(posedge clk) begin
                acc  <= acc_n;
                cnt  <= cnt_n;
                trim <= trim_n;
            end
        end
    endgenerate
endmodule
