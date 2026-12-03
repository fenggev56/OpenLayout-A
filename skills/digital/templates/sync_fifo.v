// sync_fifo : small synchronous FIFO built from flip-flops
//
// Replaces : nothing analog; it takes up rate or phase differences between two digital blocks
//            on the same clock (for example a burst-wise data source in front of a DAC).
// Used in  : common (DAC input buffer, ADC output buffer, link layer glue).
//
// Ports
//   clk    in  1      clock for both sides
//   rst_n  in  1      asynchronous reset, active low; tie high when USE_RESET = 0
//   wr_en  in  1      write request; ignored while full
//   din    in  WIDTH  write data
//   full   out 1      no room (combinational from the pointers)
//   rd_en  in  1      read request (take the word on dout); ignored while empty
//   dout   out WIDTH  oldest word, shown without a read request (first-word fall-through,
//                     not registered); meaningless while empty
//   empty  out 1      no word (combinational from the pointers)
//
// Parameters
//   WIDTH       8  word width
//   LOG2_DEPTH  2  depth = 2^LOG2_DEPTH words (>= 1). Storage is DEPTH*WIDTH flip-flops; above
//                  about 32 words a RAM macro is smaller and this template is the wrong choice.
//   USE_RESET   1  1: the two pointers have an asynchronous reset (the storage never has one),
//                  0: no reset logic at all
//
// Timing : a word written at an edge is on dout after that edge if the FIFO was empty
//          (latency 1 clock cycle). Read and write in the same cycle are allowed unless the
//          FIFO is full (then only the read is done) or empty (then only the write).
//
// Start-up without reset (USE_RESET = 0)
//   WEAKER GUARANTEE: the pointers power up at random values, so the FIFO starts with an
//   unknown number of meaningless words. It cannot lock up: full is "level >= depth", so an
//   illegal pointer distance blocks writes and still allows reads, and reading until empty goes
//   high (at most 2*DEPTH - 1 reads) brings it to the correct empty state. A host without reset
//   must drain the FIFO once and throw those words away.

module sync_fifo #(
    parameter WIDTH      = 8,
    parameter LOG2_DEPTH = 2,
    parameter USE_RESET  = 1
) (
    input  wire             clk,
    input  wire             rst_n,
    input  wire             wr_en,
    input  wire [WIDTH-1:0] din,
    output wire             full,
    input  wire             rd_en,
    output wire [WIDTH-1:0] dout,
    output wire             empty
);
    localparam DEPTH = 1 << LOG2_DEPTH;
    localparam PW    = LOG2_DEPTH + 1;

    reg  [PW-1:0]          wp, rp;
    reg  [WIDTH*DEPTH-1:0] mem;                  // word a at mem[a*WIDTH +: WIDTH]

    wire [PW-1:0] level = wp - rp;
    assign full  = level[LOG2_DEPTH];            // level >= DEPTH
    assign empty = (level == {PW{1'b0}});

    wire          do_wr = wr_en & ~full;
    wire          do_rd = rd_en & ~empty;
    wire [PW-1:0] wp_n  = wp + do_wr;
    wire [PW-1:0] rp_n  = rp + do_rd;

    assign dout = mem[rp[LOG2_DEPTH-1:0]*WIDTH +: WIDTH];

    genvar a;
    generate
        for (a = 0; a < DEPTH; a = a + 1) begin : g_mem
            always @(posedge clk)
                if (do_wr && (wp[LOG2_DEPTH-1:0] == a)) mem[a*WIDTH +: WIDTH] <= din;
        end
    endgenerate

    generate
        if (USE_RESET) begin : g_rst
            always @(posedge clk or negedge rst_n)
                if (!rst_n) begin
                    wp <= {PW{1'b0}};
                    rp <= {PW{1'b0}};
                end else begin
                    wp <= wp_n;
                    rp <= rp_n;
                end
        end else begin : g_norst
            always @(posedge clk) begin
                wp <= wp_n;
                rp <= rp_n;
            end
        end
    endgenerate
endmodule
