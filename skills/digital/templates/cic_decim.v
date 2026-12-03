// cic_decim : CIC (sinc^ORDER) decimation filter
//
// Replaces : nothing analog; it is the first decimation stage behind a delta-sigma modulator,
//            which otherwise is left to an off-chip or hand-written filter.
// Used in  : ADC (delta-sigma: bitstream or multi-bit modulator output to words).
//
// Ports
//   clk    in  1         modulator clock (input rate)
//   rst_n  in  1         asynchronous reset, active low; tie high when USE_RESET = 0
//   in     in  IN_WIDTH  modulator output, one sample per clk cycle
//   out    out IN_WIDTH + ORDER*ceil(log2 RATE)   filtered word, registered, new every RATE cycles
//   valid  out 1         high for one clk cycle when out has a new word (use as clock enable)
//
// Parameters
//   ORDER      3   number of integrator and comb stages (modulator order + 1 is usual)
//   RATE       16  decimation ratio (>= 2, any integer)
//   IN_WIDTH   1   width of in
//   SIGNED_IN  0   0: in is unsigned (a 1-bit stream is 0 / 1), 1: in is two's complement
//   USE_RESET  1   1: flip-flops with asynchronous reset, 0: no reset logic at all
//
// Function : out = sum of in over a window, weights = ORDER-fold convolution of RATE ones.
//            DC gain RATE^ORDER. Internal word length IN_WIDTH + ORDER*ceil(log2 RATE): the
//            full bit growth, so the wrapping integrators give the exact result.
// Timing : a new out every RATE clk cycles. The newest input in a word was sampled ORDER clock
//          edges before the edge that writes out; group delay about ORDER*(RATE-1)/2 + ORDER
//          input samples. The integrators are pipelined (longest path: one adder at the input
//          rate); the ORDER comb subtractors work in one cycle at the low rate.
//
// Start-up without reset (USE_RESET = 0)
//   The rate counter is compared with ">=" and so returns to its cycle from any value. An
//   arbitrary start value in the integrators adds a polynomial of degree < ORDER to the
//   decimated sequence, and the ORDER comb stages remove such a polynomial exactly (modular
//   arithmetic). The comb registers are refilled in ORDER outputs. So out is exact from the
//   (ORDER+1)-th word on, whatever the power-up state.

module cic_decim #(
    parameter ORDER     = 3,
    parameter RATE      = 16,
    parameter IN_WIDTH  = 1,
    parameter SIGNED_IN = 0,
    parameter USE_RESET = 1
) (
    input  wire                                    clk,
    input  wire                                    rst_n,
    input  wire [IN_WIDTH-1:0]                     in,
    output reg  [IN_WIDTH+ORDER*clog2(RATE)-1:0]   out,
    output reg                                     valid
);
    function integer clog2;
        input integer v;
        integer i;
        begin
            clog2 = 0;
            for (i = v - 1; i > 0; i = i >> 1) clog2 = clog2 + 1;
        end
    endfunction

    localparam W  = IN_WIDTH + ORDER * clog2(RATE);
    localparam CW = clog2(RATE);
    localparam [CW-1:0] TOP = RATE - 1;

    reg  [W*ORDER-1:0] integ;                // integrator k at integ[k*W +: W]
    reg  [W*ORDER-1:0] dly;                  // comb delay k at dly[k*W +: W]
    reg  [CW-1:0]      cnt;

    wire [W-1:0]       x      = {{(W-IN_WIDTH){SIGNED_IN ? in[IN_WIDTH-1] : 1'b0}}, in};
    wire               strobe = (cnt >= TOP);
    wire [CW-1:0]      cnt_n  = strobe ? {CW{1'b0}} : (cnt + 1'b1);

    wire [W*ORDER-1:0] integ_n;
    wire [W*ORDER-1:0] dly_n;
    wire [W*(ORDER+1)-1:0] c;                // comb chain, c[0] = last integrator

    assign c[W-1:0] = integ[(ORDER-1)*W +: W];

    genvar k;
    generate
        for (k = 0; k < ORDER; k = k + 1) begin : g_stage
            if (k == 0) begin : g_in
                assign integ_n[0 +: W] = integ[0 +: W] + x;
            end else begin : g_int
                assign integ_n[k*W +: W] = integ[k*W +: W] + integ[(k-1)*W +: W];
            end
            assign c[(k+1)*W +: W] = c[k*W +: W] - dly[k*W +: W];
            assign dly_n[k*W +: W] = strobe ? c[k*W +: W] : dly[k*W +: W];
        end
    endgenerate

    wire [W-1:0] out_n = strobe ? c[ORDER*W +: W] : out;

    generate
        if (USE_RESET) begin : g_rst
            always @(posedge clk or negedge rst_n)
                if (!rst_n) begin
                    integ <= {(W*ORDER){1'b0}};
                    dly   <= {(W*ORDER){1'b0}};
                    cnt   <= {CW{1'b0}};
                    out   <= {W{1'b0}};
                    valid <= 1'b0;
                end else begin
                    integ <= integ_n;
                    dly   <= dly_n;
                    cnt   <= cnt_n;
                    out   <= out_n;
                    valid <= strobe;
                end
        end else begin : g_norst
            always @(posedge clk) begin
                integ <= integ_n;
                dly   <= dly_n;
                cnt   <= cnt_n;
                out   <= out_n;
                valid <= strobe;
            end
        end
    endgenerate
endmodule
