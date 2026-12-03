// Self-checking testbench for lock_detect. Prints "PASS lock_detect" or "FAIL lock_detect: <reason>".
`timescale 1ns/1ps

module chk_lock #(parameter LOCK_COUNT = 16, UNLOCK_COUNT = 4, SYNC_STAGES = 1, USE_RESET = 1)
                 (input wire clk, output reg fin);
    localparam MAXC = (LOCK_COUNT > UNLOCK_COUNT) ? LOCK_COUNT : UNLOCK_COUNT;
    localparam SIDX = (SYNC_STAGES > 0) ? SYNC_STAGES - 1 : 0;
    reg  rst_n, err;
    wire lock;
    lock_detect #(.LOCK_COUNT(LOCK_COUNT), .UNLOCK_COUNT(UNLOCK_COUNT), .SYNC_STAGES(SYNC_STAGES),
                  .USE_RESET(USE_RESET)) dut
        (.clk(clk), .rst_n(USE_RESET ? rst_n : 1'b1), .err(err), .lock(lock));

    integer k, n, seed, trial, run, lm, e_d, level, len;
    reg [7:0] eh;                                  // err history for the synchronizer delay

    // one clock cycle with the given err; returns after the edge
    task step;
        input v;
        begin
            err = v;
            @(negedge clk);
        end
    endtask

    // hold err at a level and count the edges until lock equals want
    task edges_until;
        input v;
        input want;
        output integer cnt;
        begin
            cnt = 0;
            while (lock !== want && cnt < 4 * MAXC + 16) begin
                step(v);
                cnt = cnt + 1;
            end
        end
    endtask

    initial begin
        fin = 0; rst_n = 0; err = 1; seed = LOCK_COUNT * 3 + SYNC_STAGES;
        repeat (3) @(negedge clk);
        rst_n = 1;

        if (USE_RESET) begin
            if (lock !== 1'b0) begin $display("FAIL lock_detect: lock high after reset"); $finish(0); end
            // directed: exact number of edges
            repeat (5) step(1);
            edges_until(0, 1, n);
            if (n != LOCK_COUNT + SYNC_STAGES) begin
                $display("FAIL lock_detect: lock rose after %0d edges, expected %0d", n, LOCK_COUNT + SYNC_STAGES); $finish(0);
            end
            repeat (7) step(0);
            // bursts of err shorter than UNLOCK_COUNT must not drop the lock
            for (k = 0; k < 6; k = k + 1) begin
                repeat (UNLOCK_COUNT - 1) step(1);
                repeat (2) step(0);
            end
            repeat (SYNC_STAGES + 1) step(0);
            if (lock !== 1'b1) begin $display("FAIL lock_detect: lock dropped on short err bursts"); $finish(0); end
            edges_until(1, 0, n);
            if (n != UNLOCK_COUNT + SYNC_STAGES) begin
                $display("FAIL lock_detect: lock fell after %0d edges, expected %0d", n, UNLOCK_COUNT + SYNC_STAGES); $finish(0);
            end
            // an interrupted run of err = 0 does not lock
            repeat (4) begin
                repeat (LOCK_COUNT - 1) step(0);
                step(1);
            end
            repeat (SYNC_STAGES + 1) step(1);
            if (lock !== 1'b0) begin $display("FAIL lock_detect: locked without LOCK_COUNT clean cycles in a row"); $finish(0); end

            // random err against a reference model
            rst_n = 0; err = 1; eh = 8'hff; @(negedge clk); rst_n = 1;
            lm = 0; run = 0;
            for (k = 0; k < 20000; k = k + 1) begin
                if (k % 64 == 0) level = {$random(seed)} % 100;        // slowly varying error rate
                err = ({$random(seed)} % 100) < level;
                e_d = (SYNC_STAGES == 0) ? err : eh[SIDX];    // what the counter sees this cycle
                eh  = {eh[6:0], err};
                if (e_d == lm) run = run + 1; else run = 0;
                if (run == (lm ? UNLOCK_COUNT : LOCK_COUNT)) begin lm = !lm; run = 0; end
                @(negedge clk);
                if (lock !== lm) begin
                    $display("FAIL lock_detect: LOCK_COUNT=%0d UNLOCK_COUNT=%0d SYNC=%0d differs from model at cycle %0d",
                             LOCK_COUNT, UNLOCK_COUNT, SYNC_STAGES, k);
                    $finish(0);
                end
            end
        end else begin
            // no reset: from random states lock must reach the true condition within the bound
            for (trial = 0; trial < 400; trial = trial + 1) begin
                @(negedge clk);
                dut.cnt = $random(seed); dut.sy = $random(seed); dut.lock = $random(seed);
                level = trial & 1;
                repeat (MAXC + SYNC_STAGES) step(level);
                if (lock !== !level) begin
                    $display("FAIL lock_detect: USE_RESET=0 lock=%b after %0d cycles of err=%0d", lock, MAXC + SYNC_STAGES, level);
                    $finish(0);
                end
                repeat (MAXC + 3) begin
                    step(level);
                    if (lock !== !level) begin $display("FAIL lock_detect: USE_RESET=0 lock does not stay"); $finish(0); end
                end
            end
        end
        fin = 1;
    end
endmodule

module tb_lock_detect;
    reg clk = 0;
    always #5 clk = ~clk;
    wire [5:0] fin;
    chk_lock #(.LOCK_COUNT(16), .UNLOCK_COUNT(4),  .SYNC_STAGES(1), .USE_RESET(1)) c0 (clk, fin[0]);   // defaults
    chk_lock #(.LOCK_COUNT(16), .UNLOCK_COUNT(4),  .SYNC_STAGES(1), .USE_RESET(0)) c1 (clk, fin[1]);
    chk_lock #(.LOCK_COUNT(100),.UNLOCK_COUNT(7),  .SYNC_STAGES(2), .USE_RESET(1)) c2 (clk, fin[2]);
    chk_lock #(.LOCK_COUNT(5),  .UNLOCK_COUNT(12), .SYNC_STAGES(0), .USE_RESET(1)) c3 (clk, fin[3]);
    chk_lock #(.LOCK_COUNT(5),  .UNLOCK_COUNT(12), .SYNC_STAGES(0), .USE_RESET(0)) c4 (clk, fin[4]);
    chk_lock #(.LOCK_COUNT(37), .UNLOCK_COUNT(2),  .SYNC_STAGES(2), .USE_RESET(0)) c5 (clk, fin[5]);
    initial begin
        wait (&fin);
        $display("PASS lock_detect");
        $finish(0);
    end
    initial begin
        #20000000;
        $display("FAIL lock_detect: timeout");
        $finish(0);
    end
endmodule
