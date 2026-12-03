// pipe_dec : digital error correction of a pipeline ADC (1.5-bit stages and a final flash)
//
// Replaces : the hand-placed delay flip-flop rows and the overlap adder behind the stages.
// Used in  : ADC (pipeline; also a subranging / two-step ADC with STAGES = 1 or 2).
//
// Ports
//   clk    in  1                 ADC sample clock
//   rst_n  in  1                 asynchronous reset, active low; tie high when USE_RESET = 0
//   d      in  2*STAGES          stage codes, stage i at d[2*i+1 : 2*i]; stage 0 is the first
//                                stage (most significant). Code 00, 01 or 10 (value 0, 1, 2).
//   f      in  LAST_BITS         code of the final flash, binary
//   out    out STAGES+LAST_BITS  corrected output word, registered
//
// Parameters
//   STAGES     8  number of 1.5-bit stages
//   LAST_BITS  2  resolution of the final flash (>= 1)
//   SPC        2  stages per clock cycle: how the codes of one sample arrive.
//                 2: two-phase pipeline, neighbouring stages work on opposite clock phases, so
//                    stage i is valid floor(i/2) cycles after stage 0 (the usual case)
//                 1: stage i is valid i cycles after stage 0
//                 > STAGES: all codes of a sample are valid in the same cycle (no delay registers)
//   PHASE      0  0 <= PHASE < SPC; shifts the grouping: stage i is valid
//                 floor((i+PHASE)/SPC) cycles after stage 0 (PHASE = 1, SPC = 2: stage 0 alone,
//                 then pairs 1-2, 3-4, ...)
//   USE_RESET  1  1: flip-flops with asynchronous reset, 0: no reset logic at all
//
// Function : out = sum over i of d_i * 2^(STAGES-1-i) * 2^(LAST_BITS-1)  +  f
//            (each stage overlaps the next by one bit; the result always fits, no overflow).
// Timing : with A(i) = floor((i+PHASE)/SPC): the code of stage i for a sample must be valid at
//          the clock edge number A(i), counted from the edge that takes stage 0 (edge 0); the
//          flash code at edge A(STAGES). out is valid after that edge.
//          Latency = A(STAGES) + 1 clock cycles from the stage-0 code to out (default 5).
// Area note : the partial sum is carried through the delay registers (i+2 bits after stage i)
//          instead of the raw stage bits, which needs about half the flip-flops.
//
// Start-up without reset (USE_RESET = 0)
//   There is no feedback: every register is rewritten from the inputs every cycle. Any power-up
//   state is flushed after A(STAGES) + 1 cycles and out is correct from then on.

module pipe_dec #(
    parameter STAGES    = 8,
    parameter LAST_BITS = 2,
    parameter SPC       = 2,
    parameter PHASE     = 0,
    parameter USE_RESET = 1
) (
    input  wire                        clk,
    input  wire                        rst_n,
    input  wire [2*STAGES-1:0]         d,
    input  wire [LAST_BITS-1:0]        f,
    output reg  [STAGES+LAST_BITS-1:0] out
);
    localparam OW = STAGES + LAST_BITS;

    genvar i;
    generate
        for (i = 0; i < STAGES; i = i + 1) begin : g_st
            wire [i+1:0] sum;                 // running sum after stage i
            wire [i+1:0] q;                   // the same, as the next stage sees it
            if (i == 0) begin : g_first
                assign sum = d[1:0];
            end else begin : g_add
                assign sum = {g_st[i-1].q, 1'b0} + d[2*i+1:2*i];
            end
            if (((i + 1 + PHASE) / SPC) != ((i + PHASE) / SPC)) begin : g_reg
                // the next stage (or the flash) arrives one cycle later: hold the sum
                reg [i+1:0] r;
                if (USE_RESET) begin : g_rst
                    always @(posedge clk or negedge rst_n)
                        if (!rst_n) r <= {(i+2){1'b0}};
                        else        r <= sum;
                end else begin : g_norst
                    always @(posedge clk) r <= sum;
                end
                assign q = r;
            end else begin : g_wire
                assign q = sum;
            end
        end
    endgenerate

    wire [OW-1:0] q_last = g_st[STAGES-1].q;
    wire [OW-1:0] out_n  = (q_last << (LAST_BITS - 1)) + f;

    generate
        if (USE_RESET) begin : g_rst
            always @(posedge clk or negedge rst_n)
                if (!rst_n) out <= {OW{1'b0}};
                else        out <= out_n;
        end else begin : g_norst
            always @(posedge clk) out <= out_n;
        end
    endgenerate
endmodule
