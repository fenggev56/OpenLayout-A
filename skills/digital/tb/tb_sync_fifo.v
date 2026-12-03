// Self-checking testbench for sync_fifo. Prints "PASS sync_fifo" or "FAIL sync_fifo: <reason>".
`timescale 1ns/1ps

module chk_fifo #(parameter WIDTH = 8, LOG2_DEPTH = 2, USE_RESET = 1) (input wire clk, output reg fin);
    localparam DEPTH = 1 << LOG2_DEPTH;
    localparam QN    = 1 << 16;
    reg              rst_n, wr_en, rd_en;
    reg  [WIDTH-1:0] din;
    wire [WIDTH-1:0] dout;
    wire             full, empty;
    sync_fifo #(.WIDTH(WIDTH), .LOG2_DEPTH(LOG2_DEPTH), .USE_RESET(USE_RESET)) dut
        (.clk(clk), .rst_n(USE_RESET ? rst_n : 1'b1), .wr_en(wr_en), .din(din), .full(full),
         .rd_en(rd_en), .dout(dout), .empty(empty));

    reg [WIDTH-1:0] q [0:QN-1];                     // scoreboard
    integer head, tail, k, seed, wr_pct, rd_pct, trial, reads, i, saw_full, saw_empty, moved;

    initial begin
        fin = 0; rst_n = 0; wr_en = 0; rd_en = 0; din = 0; seed = WIDTH * 9 + LOG2_DEPTH + USE_RESET;
        repeat (3) @(negedge clk);
        rst_n = 1;
        for (trial = 0; trial < (USE_RESET ? 1 : 25); trial = trial + 1) begin
            @(negedge clk);
            wr_en = 0; rd_en = 0;
            if (!USE_RESET) begin
                // random pointers (also distances above the depth) and random storage
                dut.wp = $random(seed); dut.rp = $random(seed);
                for (i = 0; i < WIDTH * DEPTH; i = i + 1) dut.mem[i] = $random(seed);
                #1;
                // writes are refused while the level is illegal or full; reading until empty
                // takes at most 2 * DEPTH - 1 reads and gives the proper empty state
                reads = 0;
                wr_en = 1; rd_en = 1;
                while (empty !== 1'b1) begin
                    if (full !== 1'b1 && (dut.wp - dut.rp) % (2 * DEPTH) >= DEPTH) begin
                        $display("FAIL sync_fifo: illegal level not reported as full"); $finish(0);
                    end
                    wr_en = full;                   // only offer data that will be refused
                    @(negedge clk);
                    reads = reads + 1;
                    if (reads > 2 * DEPTH - 1) begin
                        $display("FAIL sync_fifo: USE_RESET=0 not empty after %0d reads", reads); $finish(0);
                    end
                end
                wr_en = 0; rd_en = 0;
            end
            if (empty !== 1'b1 || full !== 1'b0) begin
                $display("FAIL sync_fifo: WIDTH=%0d LOG2_DEPTH=%0d USE_RESET=%0d not empty at the start", WIDTH, LOG2_DEPTH, USE_RESET);
                $finish(0);
            end
            head = 0; tail = 0; saw_full = 0; saw_empty = 0; moved = 0;
            for (k = 0; k < 6000; k = k + 1) begin
                // phases: fill, drain, balanced, bursts
                if (k % 500 == 0) begin
                    wr_pct = 10 + ({$random(seed)} % 9) * 10;
                    rd_pct = 10 + ({$random(seed)} % 9) * 10;
                    if (k == 0)   begin wr_pct = 100; rd_pct = 0;   end
                    if (k == 500) begin wr_pct = 0;   rd_pct = 100; end
                    if (k == 1000) begin wr_pct = 100; rd_pct = 100; end
                end
                wr_en = ({$random(seed)} % 100) < wr_pct;
                rd_en = ({$random(seed)} % 100) < rd_pct;
                din = $random(seed);
                #1;                                 // flags and dout before the edge
                if (empty !== (head == tail) || full !== (tail - head == DEPTH)) begin
                    $display("FAIL sync_fifo: WIDTH=%0d LOG2_DEPTH=%0d USE_RESET=%0d flags full=%b empty=%b with %0d words stored",
                             WIDTH, LOG2_DEPTH, USE_RESET, full, empty, tail - head);
                    $finish(0);
                end
                if (head != tail && dout !== q[head % QN]) begin
                    $display("FAIL sync_fifo: WIDTH=%0d LOG2_DEPTH=%0d USE_RESET=%0d dout=%h, expected %h (word %0d)",
                             WIDTH, LOG2_DEPTH, USE_RESET, dout, q[head % QN], head);
                    $finish(0);
                end
                if (full) saw_full = 1;
                if (empty) saw_empty = 1;
                // what the edge will do (the flags are those before the edge)
                if (rd_en && head != tail) begin head = head + 1; moved = moved + 1; end
                if (wr_en && !full) begin q[tail % QN] = din; tail = tail + 1; end
                @(negedge clk);
            end
            if (!saw_full || !saw_empty || moved < 1000) begin
                $display("FAIL sync_fifo: test too weak (full %0d, empty %0d, %0d words)", saw_full, saw_empty, moved); $finish(0);
            end
        end
        fin = 1;
    end
endmodule

module tb_sync_fifo;
    reg clk = 0;
    always #5 clk = ~clk;
    wire [4:0] fin;
    chk_fifo #(.WIDTH(8),  .LOG2_DEPTH(2), .USE_RESET(1)) c0 (clk, fin[0]);   // defaults
    chk_fifo #(.WIDTH(8),  .LOG2_DEPTH(2), .USE_RESET(0)) c1 (clk, fin[1]);
    chk_fifo #(.WIDTH(3),  .LOG2_DEPTH(1), .USE_RESET(0)) c2 (clk, fin[2]);
    chk_fifo #(.WIDTH(12), .LOG2_DEPTH(4), .USE_RESET(1)) c3 (clk, fin[3]);
    chk_fifo #(.WIDTH(1),  .LOG2_DEPTH(3), .USE_RESET(0)) c4 (clk, fin[4]);
    initial begin
        wait (&fin);
        $display("PASS sync_fifo");
        $finish(0);
    end
    initial begin
        #200000000;
        $display("FAIL sync_fifo: timeout");
        $finish(0);
    end
endmodule
