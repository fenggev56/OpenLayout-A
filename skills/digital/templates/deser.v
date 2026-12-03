// deser : 1-to-M deserializer (demultiplexer) with word clock
//
// Replaces : the custom demux tree and its divided clock at the ADC output.
// Used in  : ADC (output data alignment: serial or time-interleaved samples to parallel words
//            at a lower rate); also any serial-to-parallel conversion in a PLL or DAC test path.
//
// Ports
//   clk    in  1        fast clock; din is sampled on every rising edge
//   rst_n  in  1        asynchronous reset, active low; tie high when USE_RESET = 0
//   sync   in  1        synchronous framing, optional (tie low): when high at a clock edge, the
//                       sample taken at that edge is the first of a new word
//   din    in  WIDTH    serial input (WIDTH bits per sample)
//   dout   out M*WIDTH  word. Sample k of the word is at dout[(M-1-k)*WIDTH +: WIDTH] when
//                       MSB_FIRST = 1 (first sample on top), at dout[k*WIDTH +: WIDTH] when 0.
//   valid  out 1        high for one clk cycle, the first cycle of every new word
//   wclk   out 1        word clock = clk / M, registered. It falls when dout changes and rises
//                       ceil(M/2) clk cycles later, in the middle of the word: capture dout on
//                       its rising edge.
//
// Parameters
//   M          4  samples per word (>= 2, any integer)
//   WIDTH      1  bits per sample
//   MSB_FIRST  1  1: the first sample of a word goes to the top of dout, 0: to the bottom
//   HOLD_OUT   1  1: dout has its own register and holds each word for M cycles
//                    (M-1 shift stages + M output stages)
//                 0: dout is the shift register itself (M stages only); it holds a whole word
//                    only in the cycle where valid is high
//   USE_RESET  1  1: flip-flops with asynchronous reset, 0: no reset logic at all
//
// Timing : latency 1 clock cycle from the last sample of a word to dout / valid.
//
// Start-up without reset (USE_RESET = 0)
//   The word counter is compared with ">=", so from any power-up value it is back in its
//   0 ... M-1 cycle after one clock edge. The data registers have no feedback and are refilled
//   within one word. Every word that comes with valid after the first M + 1 cycles is a correct
//   group of M consecutive samples. Where the word boundary falls is random without reset; use
//   sync (or align downstream) if the boundary matters.

module deser #(
    parameter M         = 4,
    parameter WIDTH     = 1,
    parameter MSB_FIRST = 1,
    parameter HOLD_OUT  = 1,
    parameter USE_RESET = 1
) (
    input  wire               clk,
    input  wire               rst_n,
    input  wire               sync,
    input  wire [WIDTH-1:0]   din,
    output wire [M*WIDTH-1:0] dout,
    output reg                valid,
    output reg                wclk
);
    function integer clog2;
        input integer v;
        integer i;
        begin
            clog2 = 0;
            for (i = v - 1; i > 0; i = i >> 1) clog2 = clog2 + 1;
        end
    endfunction

    localparam CW = clog2(M);
    localparam SW = (M - 1) * WIDTH;
    localparam DW = M * WIDTH;
    localparam [CW-1:0] TOP  = M - 1;
    localparam [CW-1:0] HALF = (M + 1) / 2;

    reg  [CW-1:0] cnt;
    reg  [SW-1:0] sh;                        // the M-1 earlier samples (HOLD_OUT = 1)
    reg  [DW-1:0] word;

    wire [CW-1:0] c      = sync ? {CW{1'b0}} : cnt;
    wire          last   = (c >= TOP);       // this sample completes a word
    wire [CW-1:0] cnt_n  = last ? {CW{1'b0}} : (c + 1'b1);
    wire          wclk_n = (cnt_n >= HALF);

    wire [DW-1:0] full   = MSB_FIRST ? {sh, din} : {din, sh};
    wire [SW-1:0] sh_n   = MSB_FIRST ? full[SW-1:0] : full[DW-1:WIDTH];
    wire [DW+WIDTH-1:0] wsh = MSB_FIRST ? {word, din} : {din, word};
    wire [DW-1:0] word_n = HOLD_OUT  ? (last ? full : word)
                         : MSB_FIRST ? wsh[DW-1:0] : wsh[DW+WIDTH-1:WIDTH];

    generate
        if (USE_RESET) begin : g_rst
            always @(posedge clk or negedge rst_n)
                if (!rst_n) begin
                    cnt   <= {CW{1'b0}};
                    sh    <= {SW{1'b0}};
                    word  <= {DW{1'b0}};
                    valid <= 1'b0;
                    wclk  <= 1'b0;
                end else begin
                    cnt   <= cnt_n;
                    sh    <= sh_n;
                    word  <= word_n;
                    valid <= last;
                    wclk  <= wclk_n;
                end
        end else begin : g_norst
            always @(posedge clk) begin
                cnt   <= cnt_n;
                sh    <= sh_n;
                word  <= word_n;
                valid <= last;
                wclk  <= wclk_n;
            end
        end
    endgenerate

    assign dout = word;                      // sh is unused and removed when HOLD_OUT = 0
endmodule
