// dwa : data-weighted averaging (rotating unit-element selection)
//
// Replaces : the barrel shifter / pointer logic of a dynamic-element-matching DAC.
// Used in  : DAC (multi-bit delta-sigma DAC, unary segment of an oversampled current-steering
//            or capacitor DAC); ADC (feedback DAC of a multi-bit delta-sigma modulator, only at
//            modest speed: in a continuous-time loop it uses up excess-loop-delay budget).
//
// Ports
//   clk    in  1       sample clock
//   rst_n  in  1       asynchronous reset, active low; tie high when USE_RESET = 0
//   d      in  BITS+1  number of unit elements to switch on, 0 ... 2^BITS (binary)
//   sel    out 2^BITS  element select, registered: d ones in a row starting at the pointer and
//                      wrapping around; the pointer then moves on by d
//
// Parameters
//   BITS       4  log2 of the number of unit elements
//   USE_RESET  1  1: flip-flops with asynchronous reset, 0: no reset logic at all
//
// Timing : latency 1 clock cycle (d sampled at an edge, sel valid after it). Each element is
//          used equally often in the long run; at any time the use counts differ by at most 1.
// Area note : no barrel shifter. sel[i] = (i < p+d) xor (i < p) xor wrap, two thermometer
//          decodes and one adder.
//
// Start-up without reset (USE_RESET = 0)
//   The only state besides the output register is the pointer, and every pointer value is
//   legal (it is only the place where the rotation starts). sel is correct after the first
//   clock edge.

module dwa #(
    parameter BITS      = 4,
    parameter USE_RESET = 1
) (
    input  wire                  clk,
    input  wire                  rst_n,
    input  wire [BITS:0]         d,
    output reg  [(1<<BITS)-1:0]  sel
);
    localparam N = 1 << BITS;

    reg  [BITS-1:0] ptr;
    wire [BITS:0]   e = {1'b0, ptr} + d;         // {wrap, new pointer}
    wire [N-1:0]    sel_n;

    genvar i;
    generate
        for (i = 0; i < N; i = i + 1) begin : g_sel
            assign sel_n[i] = (i < e[BITS-1:0]) ^ (i < ptr) ^ e[BITS];
        end
    endgenerate

    generate
        if (USE_RESET) begin : g_rst
            always @(posedge clk or negedge rst_n)
                if (!rst_n) begin
                    ptr <= {BITS{1'b0}};
                    sel <= {N{1'b0}};
                end else begin
                    ptr <= e[BITS-1:0];
                    sel <= sel_n;
                end
        end else begin : g_norst
            always @(posedge clk) begin
                ptr <= e[BITS-1:0];
                sel <= sel_n;
            end
        end
    endgenerate
endmodule
