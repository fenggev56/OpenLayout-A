// nco : numerically controlled oscillator, phase accumulator with a quarter-wave sine table
//
// Replaces : nothing analog; it is the digital signal source in front of a DAC.
// Used in  : DAC (direct digital synthesis, test tone, digital upconversion LO); also a test
//            stimulus for an ADC or the phase accumulator of an ADPLL (use msb or the sine).
//
// Ports
//   clk    in  1            sample clock
//   rst_n  in  1            asynchronous reset, active low; tie high when USE_RESET = 0
//   fcw    in  PHASE_WIDTH  frequency control word: f_out = fcw * f_clk / 2^PHASE_WIDTH
//   out    out AMP_BITS     sine, signed (two's complement), registered
//   msb    out 1            top bit of the phase accumulator: a square wave at f_out
//
// Parameters
//   PHASE_WIDTH  16  accumulator width (frequency resolution), >= LUT_BITS
//   LUT_BITS     6   phase bits used for the sine: 2^LUT_BITS points per period, of which a
//                    quarter (2^(LUT_BITS-2) words) is stored as logic; >= 3
//   AMP_BITS     8   width of out, 2 ... 16
//   USE_RESET    1   1: flip-flops with asynchronous reset, 0: no reset logic at all
//
// Function : this is the sine version (not square/saw only). With p = the top LUT_BITS bits of
//            the phase:  out = floor( (2^(AMP_BITS-1) - 0.5) * sin(2 pi (p + 0.5) / 2^LUT_BITS) ).
//            The half-step phase offset makes the four quarters mirror images, and the floor
//            makes the negative half the bit-wise inverse of the positive half, so no adder is
//            needed after the table. The result is an exactly symmetric sine with a constant
//            offset of -0.5 LSB. The table is computed at elaboration by an integer function
//            (Taylor series in 64-bit fixed point), there is no ROM macro.
//            Phase truncation spurs are about -6 dB * LUT_BITS below the carrier.
// Timing : latency 1 clock cycle from the accumulator to out; msb is not delayed.
//
// Start-up without reset (USE_RESET = 0)
//   The only state besides the output register is the phase, and every phase value is legal.
//   The output is a correct sine from the first clock edge; only its start phase is random.

module nco #(
    parameter PHASE_WIDTH = 16,
    parameter LUT_BITS    = 6,
    parameter AMP_BITS    = 8,
    parameter USE_RESET   = 1
) (
    input  wire                       clk,
    input  wire                       rst_n,
    input  wire [PHASE_WIDTH-1:0]     fcw,
    output reg  signed [AMP_BITS-1:0] out,
    output wire                       msb
);
    localparam MW = AMP_BITS - 1;                // magnitude bits
    localparam QW = LUT_BITS - 2;                // address bits of the quarter table
    localparam QN = 1 << QW;

    // floor((2^(AMP_BITS-1) - 0.5) * sin(pi (2 idx + 1) / 2^LUT_BITS)), fixed point with 30
    // fraction bits; evaluated at elaboration only.
    function [MW-1:0] qsin;
        input integer idx;
        reg [63:0] x, x2, tt, sn;
        integer    j;
        begin
            x  = ((2 * idx + 1) * 64'd3373259426) >> LUT_BITS;      // angle, pi = 3373259426 / 2^30
            x2 = (x * x) >> 30;
            tt = 64'd1 << 30;
            for (j = 6; j >= 1; j = j - 1)                          // Horner form up to x^13
                tt = (64'd1 << 30) - (((x2 * tt) >> 30) / (2 * j * (2 * j + 1)));
            sn   = (x * tt) >> 30;
            qsin = (((64'd1 << AMP_BITS) - 64'd1) * sn) >> 31;
        end
    endfunction

    reg  [PHASE_WIDTH-1:0] phase;
    wire [PHASE_WIDTH-1:0] phase_n = phase + fcw;

    wire [MW*QN-1:0] lut;
    genvar i;
    generate
        for (i = 0; i < QN; i = i + 1) begin : g_lut
            assign lut[i*MW +: MW] = qsin(i);
        end
    endgenerate

    wire [LUT_BITS-1:0] p    = phase[PHASE_WIDTH-1 -: LUT_BITS];
    wire [QW-1:0]       addr = p[LUT_BITS-2] ? ~p[QW-1:0] : p[QW-1:0];   // 2nd and 4th quarter mirrored
    wire [MW-1:0]       mag  = lut[addr*MW +: MW];
    wire [AMP_BITS-1:0] out_n = p[LUT_BITS-1] ? {1'b1, ~mag} : {1'b0, mag};

    generate
        if (USE_RESET) begin : g_rst
            always @(posedge clk or negedge rst_n)
                if (!rst_n) begin
                    phase <= {PHASE_WIDTH{1'b0}};
                    out   <= {AMP_BITS{1'b0}};
                end else begin
                    phase <= phase_n;
                    out   <= out_n;
                end
        end else begin : g_norst
            always @(posedge clk) begin
                phase <= phase_n;
                out   <= out_n;
            end
        end
    endgenerate

    assign msb = phase[PHASE_WIDTH-1];
endmodule
