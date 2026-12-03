// dlf_pi : digital proportional-integral loop filter, saturating
//
// Replaces : the charge pump and the passive RC loop filter (in an all-digital PLL).
// Used in  : PLL (ADPLL: between the TDC or bang-bang phase detector and the DCO).
//
// Ports
//   clk    in  1          reference clock (one phase-error sample per cycle)
//   rst_n  in  1          asynchronous reset, active low; tie high when USE_RESET = 0
//   err    in  IN_WIDTH   phase error, signed (two's complement)
//   out    out OUT_WIDTH  DCO control word, registered
//
// Parameters
//   IN_WIDTH    4   width of err
//   OUT_WIDTH   10  width of out
//   KP_SHIFT    0   proportional gain = 2^-KP_SHIFT (0 <= KP_SHIFT <= KI_SHIFT)
//   KI_SHIFT    5   integral gain = 2^-KI_SHIFT per sample
//   SIGNED_OUT  0   0: out is offset binary, zero = mid code 100..0 (usual for a DCO)
//                   1: out is two's complement
//   USE_RESET   1   1: flip-flops with asynchronous reset, 0: no reset logic at all
//
// Function : integ[k] = sat(integ[k-1] + err[k])                (OUT_WIDTH + KI_SHIFT bits)
//            out[k]   = sat(integ[k-1] + err[k] * 2^(KI_SHIFT-KP_SHIFT)) / 2^KI_SHIFT   (floor)
//            Both sums saturate at the ends of the output range, they never wrap.
//            For a proportional gain above 1 connect err shifted left (zeros in the low bits)
//            and make IN_WIDTH wider.
// Timing : latency 1 clock cycle (err sampled at an edge acts on out after that edge).
//
// Start-up without reset (USE_RESET = 0)
//   Every integrator value is legal because the integrator saturates and never wraps, and out
//   is recomputed every cycle. The loop then starts from a random DCO code instead of the mid
//   code and pulls in from there. Lock is reached, only the pull-in time differs.

module dlf_pi #(
    parameter IN_WIDTH   = 4,
    parameter OUT_WIDTH  = 10,
    parameter KP_SHIFT   = 0,
    parameter KI_SHIFT   = 5,
    parameter SIGNED_OUT = 0,
    parameter USE_RESET  = 1
) (
    input  wire                       clk,
    input  wire                       rst_n,
    input  wire signed [IN_WIDTH-1:0] err,
    output reg  [OUT_WIDTH-1:0]       out
);
    localparam AW  = OUT_WIDTH + KI_SHIFT;                 // integrator: KI_SHIFT fraction bits
    localparam PS  = KI_SHIFT - KP_SHIFT;                  // puts err on the integrator scale
    localparam PW  = IN_WIDTH + PS;
    localparam SW  = ((PW > AW) ? PW : AW) + 1;            // width of the sums

    reg  signed [AW-1:0] integ;

    wire signed [SW-1:0] e_x  = err;                       // sign extension
    wire signed [SW-1:0] i_x  = integ;
    wire signed [SW-1:0] isum = i_x + e_x;
    wire signed [SW-1:0] psum = i_x + (e_x <<< PS);

    function [AW-1:0] sat;                                 // SW bits signed -> AW bits signed
        input [SW-1:0] v;
        begin
            if (!v[SW-1] && (|v[SW-2:AW-1]))        sat = {1'b0, {(AW-1){1'b1}}};
            else if (v[SW-1] && !(&v[SW-2:AW-1]))   sat = {1'b1, {(AW-1){1'b0}}};
            else                                    sat = v[AW-1:0];
        end
    endfunction

    wire [AW-1:0]        integ_n = sat(isum);
    wire [AW-1:0]        p_sat   = sat(psum);
    wire [OUT_WIDTH-1:0] o_2c    = p_sat[AW-1:KI_SHIFT];
    wire [OUT_WIDTH-1:0] o_flip  = {{1'b1}, {(OUT_WIDTH-1){1'b0}}};
    wire [OUT_WIDTH-1:0] out_n   = SIGNED_OUT ? o_2c : (o_2c ^ o_flip);
    wire [OUT_WIDTH-1:0] out_rst = SIGNED_OUT ? {OUT_WIDTH{1'b0}} : o_flip;

    generate
        if (USE_RESET) begin : g_rst
            always @(posedge clk or negedge rst_n)
                if (!rst_n) begin
                    integ <= {AW{1'b0}};
                    out   <= out_rst;
                end else begin
                    integ <= integ_n;
                    out   <= out_n;
                end
        end else begin : g_norst
            always @(posedge clk) begin
                integ <= integ_n;
                out   <= out_n;
            end
        end
    endgenerate
endmodule
