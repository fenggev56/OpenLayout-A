// spi_regs : SPI slave (mode 0) with a small register file
//
// Replaces : the hand-wired shift register and latches that hold bias, trim and mode bits.
// Used in  : common (PLL, ADC, DAC: configuration and trim registers, test modes).
//
// Ports
//   clk    in  1                system clock. sclk, csn and mosi are sampled by clk, so this is
//                               a one-clock design. f_clk must be at least 8 x f_sclk.
//   rst_n  in  1                asynchronous reset, active low; tie high when USE_RESET = 0
//   sclk   in  1                SPI clock (idle low), treated as data
//   csn    in  1                chip select, active low; high resets the bit counter
//   mosi   in  1                serial data in, taken at the rising edge of sclk
//   miso   out 1                serial data out, changes after the falling edge of sclk. Always
//                               driven (no tri-state): one slave per bus, or gate it outside.
//   regs   out N_REGS*REG_WIDTH all registers side by side, register a at
//                               regs[a*REG_WIDTH +: REG_WIDTH]
//
// Parameters
//   N_REGS       4  number of registers (>= 2)
//   REG_WIDTH    8  bits per register (>= 2)
//   RESET_VALUE  0  N_REGS*REG_WIDTH bits: value of regs after reset (USE_RESET = 1 only)
//   USE_RESET    1  1: flip-flops with asynchronous reset, 0: no reset logic at all
//
// Frame (MSB first, csn low for the whole frame), A = ceil(log2 N_REGS) address bits:
//   bit 1          1 = write, 0 = read
//   next A bits    register address
//   next REG_WIDTH bits   write: data on mosi;  read: data on miso (mosi ignored)
//   Frames may follow each other without raising csn. A write to an address >= N_REGS does
//   nothing, a read gives 0.
// Timing : a written register changes 3 clk cycles (2 synchronizer flip-flops and the edge
//          detector) after the rising sclk edge of the last data bit. All bits of a register
//          change together.
//
// Start-up without reset (USE_RESET = 0)
//   Frame logic: csn high clears the bit counter and the write flag synchronously, and the
//   shift register is refilled by every frame, so after csn has been high for 3 clk cycles any
//   power-up state is gone and the next frame is handled correctly.
//   WEAKER POINT: the registers themselves hold random values until they are written. A host
//   without reset must write every register before it relies on regs.

module spi_regs #(
    parameter N_REGS    = 4,
    parameter REG_WIDTH = 8,
    parameter [N_REGS*REG_WIDTH-1:0] RESET_VALUE = 0,
    parameter USE_RESET = 1
) (
    input  wire                        clk,
    input  wire                        rst_n,
    input  wire                        sclk,
    input  wire                        csn,
    input  wire                        mosi,
    output reg                         miso,
    output reg  [N_REGS*REG_WIDTH-1:0] regs
);
    function integer clog2;
        input integer v;
        integer i;
        begin
            clog2 = 0;
            for (i = v - 1; i > 0; i = i >> 1) clog2 = clog2 + 1;
        end
    endfunction

    localparam A     = clog2(N_REGS);            // address bits
    localparam TOTAL = 1 + A + REG_WIDTH;        // bits per frame
    localparam SW    = TOTAL - 1;                // shift register: all bits but the last
    localparam CW    = clog2(TOTAL);
    localparam [CW-1:0] C_CMD = A;               // count at the last address bit
    localparam [CW-1:0] C_END = TOTAL - 1;       // count at the last data bit

    reg  [2:0]    sck;                           // sclk: 2 synchronizer stages + edge detector
    reg           csq;                           // csn sampled
    reg  [SW-1:0] sh;
    reg  [CW-1:0] cnt;                           // rising sclk edges seen in this frame
    reg           wr;                            // this frame is a write

    wire          rise = sck[1] & ~sck[2];
    wire          fall = ~sck[1] & sck[2];
    wire [SW:0]   sh_x = {sh, mosi};             // shift register with the bit of this edge
    wire          cmd  = rise && (cnt == C_CMD);
    wire          last = rise && (cnt >= C_END);
    wire [A-1:0]  ra   = sh_x[A-1:0];            // address, complete at cmd
    wire [A-1:0]  wa   = sh[SW-2 -: A];          // address at the last data bit
    wire [REG_WIDTH-1:0] wdata = sh_x[REG_WIDTH-1:0];

    // read multiplexer
    reg  [REG_WIDTH-1:0] rdata;
    integer r;
    always @* begin
        rdata = {REG_WIDTH{1'b0}};
        for (r = 0; r < N_REGS; r = r + 1)
            if (ra == r) rdata = regs[r*REG_WIDTH +: REG_WIDTH];
    end

    reg  [SW-1:0] sh_n;
    reg  [CW-1:0] cnt_n;
    reg           wr_n;
    always @* begin
        sh_n   = sh;
        cnt_n  = cnt;
        wr_n   = wr;
        if (csq) begin
            cnt_n = {CW{1'b0}};
            wr_n  = 1'b0;
        end else if (rise) begin
            sh_n  = sh_x[SW-1:0];
            cnt_n = last ? {CW{1'b0}} : (cnt + 1'b1);
            if (cmd) begin
                wr_n = sh_x[A];                              // first bit of the frame
                if (!sh_x[A]) sh_n = {rdata, {A{1'b0}}};     // read: data to the top of sh
            end
            if (last) wr_n = 1'b0;
        end
    end

    // write: the whole register at once, at the last data bit
    wire          we = !csq && last && wr;
    reg  [N_REGS*REG_WIDTH-1:0] regs_n;
    integer w;
    always @* begin
        regs_n = regs;
        for (w = 0; w < N_REGS; w = w + 1)
            if (we && (wa == w)) regs_n[w*REG_WIDTH +: REG_WIDTH] = wdata;
    end

    wire miso_n = (fall && !csq) ? sh[SW-1] : miso;

    generate
        if (USE_RESET) begin : g_rst
            always @(posedge clk or negedge rst_n)
                if (!rst_n) begin
                    sck  <= 3'b000;
                    csq  <= 1'b1;
                    sh   <= {SW{1'b0}};
                    cnt  <= {CW{1'b0}};
                    wr   <= 1'b0;
                    miso <= 1'b0;
                    regs <= RESET_VALUE;
                end else begin
                    sck  <= {sck[1:0], sclk};
                    csq  <= csn;
                    sh   <= sh_n;
                    cnt  <= cnt_n;
                    wr   <= wr_n;
                    miso <= miso_n;
                    regs <= regs_n;
                end
        end else begin : g_norst
            always @(posedge clk) begin
                sck  <= {sck[1:0], sclk};
                csq  <= csn;
                sh   <= sh_n;
                cnt  <= cnt_n;
                wr   <= wr_n;
                miso <= miso_n;
                regs <= regs_n;
            end
        end
    endgenerate
endmodule
