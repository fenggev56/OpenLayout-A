// Self-checking testbench for sar_logic. Prints "PASS sar_logic" or "FAIL sar_logic: <reason>".
// The comparator and DAC are ideal: cmp = (vin >= dac), so the result must equal vin.
`timescale 1ns/1ps

module chk_sar #(parameter BITS = 8, HOLD_DATA = 0, USE_RESET = 1) (input wire clk, output reg fin);
    localparam NV = 1 << BITS;
    reg             rst_n, start;
    wire            cmp;
    wire [BITS-1:0] dac, data;
    wire            done;
    integer         vin;
    sar_logic #(.BITS(BITS), .HOLD_DATA(HOLD_DATA), .USE_RESET(USE_RESET)) dut
        (.clk(clk), .rst_n(USE_RESET ? rst_n : 1'b1), .start(start), .cmp(cmp),
         .dac(dac), .data(data), .done(done));
    assign cmp = (vin >= dac);

    integer k, n, seed, t, prev_result, len, c;

    task randomize_state;
        begin
            dut.code = $random(seed); dut.fin = $random(seed); dut.data_r = $random(seed);
        end
    endtask

    // one conversion: start high for len cycles, then count the edges until done
    task convert;
        input integer v;
        input integer len;
        begin
            vin = v;
            start = 1;
            repeat (len) begin
                @(negedge clk);
                if (done !== 1'b0 || dac !== (1 << (BITS - 1))) begin
                    $display("FAIL sar_logic: BITS=%0d start does not give dac = 100..0 and done = 0", BITS); $finish(0);
                end
                if (HOLD_DATA && prev_result >= 0 && data !== prev_result) begin
                    $display("FAIL sar_logic: BITS=%0d HOLD_DATA=1 data not held during the next conversion", BITS); $finish(0);
                end
            end
            start = 0;
            for (c = 1; c <= BITS; c = c + 1) begin
                @(negedge clk);
                if (done !== (c == BITS)) begin
                    $display("FAIL sar_logic: BITS=%0d done=%b after %0d decision edges", BITS, done, c); $finish(0);
                end
                if (HOLD_DATA && c < BITS && prev_result >= 0 && data !== prev_result) begin
                    $display("FAIL sar_logic: BITS=%0d HOLD_DATA=1 data changed before done", BITS); $finish(0);
                end
            end
            if (data !== v || dac !== v) begin
                $display("FAIL sar_logic: BITS=%0d HOLD_DATA=%0d USE_RESET=%0d vin=%0d gives data=%0d dac=%0d",
                         BITS, HOLD_DATA, USE_RESET, v, data, dac);
                $finish(0);
            end
            prev_result = v;
        end
    endtask

    initial begin
        fin = 0; rst_n = 0; start = 0; vin = 0; seed = BITS + 3 * HOLD_DATA; prev_result = -1;
        repeat (3) @(negedge clk);
        rst_n = 1;
        if (USE_RESET) begin
            // idle after reset: no done without a start
            repeat (2 * BITS + 4) begin
                @(negedge clk);
                if (done !== 1'b0) begin $display("FAIL sar_logic: done without start after reset"); $finish(0); end
            end
        end else begin
            // any power-up state: it must not lock up (within BITS cycles it is done or idle), and
            // the first conversion begun with start must be right, also straight after power-up
            for (t = 0; t < 300; t = t + 1) begin
                @(negedge clk);
                randomize_state;
                prev_result = -1;
                if (t & 1) begin
                    repeat (BITS) @(negedge clk);
                    if (!(done === 1'b1 || dac === {BITS{1'b0}})) begin
                        $display("FAIL sar_logic: USE_RESET=0 state still busy after BITS cycles"); $finish(0);
                    end
                    prev_result = -1;
                end
                convert({$random(seed)} % NV, 1);
            end
        end
        // every code (or 3000 random ones), start as a pulse or as a longer level
        for (n = 0; n < ((NV <= 1024) ? NV : 3000); n = n + 1) begin
            convert((NV <= 1024) ? n : ({$random(seed)} % NV), 1 + (n % 3));
            if (n % 7 == 0) repeat (n % 5) begin
                @(negedge clk);                     // done and data hold until the next start
                if (done !== 1'b1 || data !== prev_result) begin
                    $display("FAIL sar_logic: BITS=%0d done/data not held", BITS); $finish(0);
                end
            end
        end
        // a start in the middle of a conversion restarts it
        vin = NV / 3; start = 1; @(negedge clk); start = 0;
        repeat (BITS / 2) @(negedge clk);
        prev_result = -1;
        convert(NV - 2, 1);
        fin = 1;
    end
endmodule

module tb_sar_logic;
    reg clk = 0;
    always #5 clk = ~clk;
    wire [4:0] fin;
    chk_sar #(.BITS(8),  .HOLD_DATA(0), .USE_RESET(1)) c0 (clk, fin[0]);   // defaults
    chk_sar #(.BITS(8),  .HOLD_DATA(0), .USE_RESET(0)) c1 (clk, fin[1]);
    chk_sar #(.BITS(10), .HOLD_DATA(1), .USE_RESET(1)) c2 (clk, fin[2]);
    chk_sar #(.BITS(12), .HOLD_DATA(1), .USE_RESET(0)) c3 (clk, fin[3]);
    chk_sar #(.BITS(2),  .HOLD_DATA(0), .USE_RESET(0)) c4 (clk, fin[4]);
    initial begin
        wait (&fin);
        $display("PASS sar_logic");
        $finish(0);
    end
    initial begin
        #50000000;
        $display("FAIL sar_logic: timeout");
        $finish(0);
    end
endmodule
