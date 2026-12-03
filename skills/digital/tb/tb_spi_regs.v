// Self-checking testbench for spi_regs. Prints "PASS spi_regs" or "FAIL spi_regs: <reason>".
// The SPI master runs on its own time base (sclk not aligned to clk), f_clk / f_sclk >= 8.
`timescale 1ns/1ps

module chk_spi #(parameter N_REGS = 4, REG_WIDTH = 8, USE_RESET = 1, HP = 43, ID = 0,
                 parameter [N_REGS*REG_WIDTH-1:0] RESET_VALUE = 0) (input wire clk, output reg fin);
    localparam A     = $clog2(N_REGS);
    localparam TOTAL = 1 + A + REG_WIDTH;
    localparam NA    = 1 << A;                              // addresses that can be sent
    reg  rst_n, sclk, csn, mosi;
    wire miso;
    wire [N_REGS*REG_WIDTH-1:0] regs;
    spi_regs #(.N_REGS(N_REGS), .REG_WIDTH(REG_WIDTH), .RESET_VALUE(RESET_VALUE), .USE_RESET(USE_RESET)) dut
        (.clk(clk), .rst_n(USE_RESET ? rst_n : 1'b1), .sclk(sclk), .csn(csn), .mosi(mosi),
         .miso(miso), .regs(regs));

    reg [REG_WIDTH-1:0] model [0:NA-1];
    reg [REG_WIDTH-1:0] rd, wd, pend_data;
    reg [TOTAL-1:0]     frame;
    integer pend_addr, r, i, k, seed, a, b, mon_on;

    // watch regs at every clock: a register holds its old value or, during a write to it, the
    // complete new value; never a mixture, and no other register moves
    always @(negedge clk) if (mon_on)
        for (r = 0; r < N_REGS; r = r + 1)
            if (regs[r*REG_WIDTH +: REG_WIDTH] !== model[r] &&
                !(pend_addr == r && regs[r*REG_WIDTH +: REG_WIDTH] === pend_data)) begin
                $display("FAIL spi_regs: N_REGS=%0d REG_WIDTH=%0d USE_RESET=%0d register %0d holds %h, expected %h",
                         N_REGS, REG_WIDTH, USE_RESET, r, regs[r*REG_WIDTH +: REG_WIDTH], model[r]);
                $finish(0);
            end

    // send nbits bits of a frame (all of it: nbits = TOTAL); csn stays low when keep is set
    task spi_frame;
        input              rw;
        input integer      addr;
        input [REG_WIDTH-1:0] data;
        input integer      nbits;
        input              keep;
        begin
            frame = {rw, {(TOTAL-1){1'b0}}};
            frame[REG_WIDTH +: A] = addr;
            frame[REG_WIDTH-1:0]  = data;
            rd = {REG_WIDTH{1'b0}};
            if (rw && nbits == TOTAL && addr < N_REGS) begin pend_addr = addr; pend_data = data; end
            if (csn) begin csn = 0; #(HP); end
            for (b = TOTAL - 1; b > TOTAL - 1 - nbits; b = b - 1) begin
                mosi = frame[b];
                #(HP);
                rd = {rd[REG_WIDTH-2:0], miso};             // master samples at the rising edge
                sclk = 1;
                #(HP);
                sclk = 0;
            end
            mosi = $random(seed);
            if (!keep) begin #(HP); csn = 1; end
            #(HP);
            repeat (4) @(negedge clk);                      // synchronizer delay
            if (rw && nbits == TOTAL && addr < N_REGS) model[addr] = data;
            pend_addr = -1;
            @(negedge clk);
        end
    endtask

    task do_read;
        input integer addr;
        input         keep;
        begin
            spi_frame(1'b0, addr, $random(seed), TOTAL, keep);
            if (rd !== ((addr < N_REGS) ? model[addr] : {REG_WIDTH{1'b0}})) begin
                $display("FAIL spi_regs: N_REGS=%0d REG_WIDTH=%0d USE_RESET=%0d HP=%0d read of register %0d gives %h, expected %h",
                         N_REGS, REG_WIDTH, USE_RESET, HP, addr, rd, (addr < N_REGS) ? model[addr] : {REG_WIDTH{1'b0}});
                $finish(0);
            end
        end
    endtask

    initial begin
        fin = 0; rst_n = 0; sclk = 0; csn = 1; mosi = 0; seed = 5 + ID; mon_on = 0; pend_addr = -1;
        #(3.3 + 1.7 * ID);                                  // SPI edges away from the clk grid
        repeat (3) @(negedge clk);
        if (!USE_RESET) begin
            // any power-up state, also in the middle of a frame; csn is high as at power-up
            dut.sck = $random(seed); dut.csq = $random(seed); dut.cnt = $random(seed);
            dut.wr = $random(seed); dut.miso = $random(seed);
            for (i = 0; i < TOTAL - 1; i = i + 1) dut.sh[i] = $random(seed);
            for (i = 0; i < N_REGS * REG_WIDTH; i = i + 1) dut.regs[i] = $random(seed);
            #1;
        end
        rst_n = 1;
        for (r = 0; r < NA; r = r + 1) model[r] = 0;
        for (r = 0; r < N_REGS; r = r + 1)
            model[r] = USE_RESET ? RESET_VALUE[r*REG_WIDTH +: REG_WIDTH] : regs[r*REG_WIDTH +: REG_WIDTH];
        mon_on = 1;
        repeat (4) @(negedge clk);                          // csn high for 3 clk cycles clears the frame logic
        #(0.9);

        // registers keep their start value until written; read them first
        for (a = 0; a < NA; a = a + 1) do_read(a, 1'b0);
        // write and read back every register, twice, with csn raised between frames
        for (k = 0; k < 2; k = k + 1) begin
            for (a = 0; a < NA; a = a + 1) begin wd = $random(seed); spi_frame(1'b1, a, wd, TOTAL, 1'b0); end
            for (a = NA - 1; a >= 0; a = a - 1) do_read(a, 1'b0);
        end
        // frames back to back with csn held low
        for (k = 0; k < 12; k = k + 1) begin
            a = {$random(seed)} % NA;
            if (k & 1) do_read(a, 1'b1);
            else begin wd = $random(seed); spi_frame(1'b1, a, wd, TOTAL, 1'b1); end
        end
        csn = 1; #(4 * HP);
        // a write frame cut short by csn changes nothing, and the next frame is taken as new
        for (k = 1; k < TOTAL; k = k + 1) begin
            spi_frame(1'b1, k % NA, $random(seed), k, 1'b0);
            if ((k % 3) == 0) do_read(k % NA, 1'b0);
        end
        wd = {REG_WIDTH{1'b1}}; spi_frame(1'b1, 0, wd, TOTAL, 1'b0);
        wd = {REG_WIDTH{1'b0}}; spi_frame(1'b1, N_REGS - 1, wd, TOTAL, 1'b0);
        for (a = 0; a < NA; a = a + 1) do_read(a, 1'b0);
        // random traffic
        for (k = 0; k < 60; k = k + 1) begin
            a = {$random(seed)} % NA;
            if ({$random(seed)} % 2) do_read(a, {$random(seed)} % 2);
            else begin wd = $random(seed); spi_frame(1'b1, a, wd, TOTAL, {$random(seed)} % 2); end
        end
        fin = 1;
    end
endmodule

module tb_spi_regs;
    reg clk = 0;
    always #5 clk = ~clk;
    wire [5:0] fin;
    chk_spi #(.N_REGS(4), .REG_WIDTH(8),  .USE_RESET(1), .HP(43), .ID(0)) c0 (clk, fin[0]);              // defaults
    chk_spi #(.N_REGS(4), .REG_WIDTH(8),  .USE_RESET(0), .HP(43), .ID(1)) c1 (clk, fin[1]);
    chk_spi #(.N_REGS(3), .REG_WIDTH(12), .USE_RESET(1), .HP(40), .ID(2),
              .RESET_VALUE(36'h8_00_7f_f0_01)) c2 (clk, fin[2]);                                         // reset values, f_clk = 8 f_sclk
    chk_spi #(.N_REGS(6), .REG_WIDTH(5),  .USE_RESET(0), .HP(40), .ID(3)) c3 (clk, fin[3]);
    chk_spi #(.N_REGS(2), .REG_WIDTH(2),  .USE_RESET(0), .HP(57), .ID(4)) c4 (clk, fin[4]);
    chk_spi #(.N_REGS(16),.REG_WIDTH(16), .USE_RESET(1), .HP(131),.ID(5)) c5 (clk, fin[5]);
    initial begin
        wait (&fin);
        $display("PASS spi_regs");
        $finish(0);
    end
    initial begin
        #500000000;
        $display("FAIL spi_regs: timeout");
        $finish(0);
    end
endmodule
