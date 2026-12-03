// Self-checking testbench for deser. Prints "PASS deser" or "FAIL deser: <reason>".
`timescale 1ns/1ps

module chk_deser #(parameter M = 4, WIDTH = 1, MSB_FIRST = 1, HOLD_OUT = 1, USE_RESET = 1)
                  (input wire clk, output reg fin);
    localparam NC = 4000;
    localparam DW = M * WIDTH;
    reg              rst_n, sync;
    reg  [WIDTH-1:0] din;
    wire [DW-1:0]    dout;
    wire             valid, wclk;
    deser #(.M(M), .WIDTH(WIDTH), .MSB_FIRST(MSB_FIRST), .HOLD_OUT(HOLD_OUT), .USE_RESET(USE_RESET)) dut
        (.clk(clk), .rst_n(USE_RESET ? rst_n : 1'b1), .sync(sync), .din(din),
         .dout(dout), .valid(valid), .wclk(wclk));

    reg [WIDTH-1:0] xh [0:NC+2];                    // sample taken at edge k
    reg [DW-1:0]    want, held;
    integer k, j, seed, since, words, trial, expect_valid_at, sync_at;

    task run;
        input integer aligned;                      // 1: word boundaries are known (after reset)
        begin
            since = -1; words = 0; expect_valid_at = aligned ? M : -1; sync_at = -1;
            for (k = 1; k <= NC; k = k + 1) begin
                din = $random(seed);
                xh[k] = din;
                // now and then a framing pulse: the sample of this edge starts a word
                sync = (k > NC / 2) && (({$random(seed)} % 97) == 0);
                if (sync) begin expect_valid_at = k + M - 1; sync_at = k; end
                @(negedge clk);                     // edge k has passed
                // valid comes exactly every M edges, counted from reset, from the last framing
                // pulse, or (without reset) from the first valid, which must come within M edges
                if (expect_valid_at > 0) begin
                    if (valid !== (k == expect_valid_at)) begin
                        $display("FAIL deser: M=%0d USE_RESET=%0d valid=%b at edge %0d, the word boundary is expected at edge %0d",
                                 M, USE_RESET, valid, k, expect_valid_at);
                        $finish(0);
                    end
                end else if (k > M) begin
                    $display("FAIL deser: M=%0d USE_RESET=%0d no valid within M edges after power-up", M, USE_RESET); $finish(0);
                end
                if (valid === 1'b1) begin
                    expect_valid_at = k + M;
                    since = 0;
                end else if (since >= 0) since = since + 1;
                if (valid === 1'b1 && k >= M) begin
                    // the word is the last M samples in order
                    for (j = 0; j < M; j = j + 1)
                        if (MSB_FIRST) want[(M-1-j)*WIDTH +: WIDTH] = xh[k - M + 1 + j];
                        else           want[j*WIDTH +: WIDTH]       = xh[k - M + 1 + j];
                    if (dout !== want) begin
                        $display("FAIL deser: M=%0d WIDTH=%0d MSB_FIRST=%0d HOLD_OUT=%0d USE_RESET=%0d wrong word %h, expected %h (edge %0d)",
                                 M, WIDTH, MSB_FIRST, HOLD_OUT, USE_RESET, dout, want, k);
                        $finish(0);
                    end
                    held = dout; words = words + 1;
                end
                // word clock and held word, checked away from framing pulses
                if (words > 0 && since >= 0 && since < M && k > sync_at + 2 * M) begin
                    if (wclk !== (since >= (M + 1) / 2)) begin
                        $display("FAIL deser: M=%0d wclk=%b %0d cycles after the word changed", M, wclk, since); $finish(0);
                    end
                    if (HOLD_OUT && dout !== held) begin
                        $display("FAIL deser: M=%0d HOLD_OUT=1 dout changed between valid pulses", M); $finish(0);
                    end
                end
            end
            if (words < NC / M - 2 * (NC / 97) - 4) begin
                $display("FAIL deser: M=%0d only %0d words seen", M, words); $finish(0);
            end
        end
    endtask

    initial begin
        fin = 0; rst_n = 0; sync = 0; din = 0; seed = M * 11 + WIDTH + 2 * MSB_FIRST + HOLD_OUT;
        repeat (3) @(negedge clk);
        rst_n = 1;
        if (USE_RESET) run(1);
        else
            for (trial = 0; trial < 8; trial = trial + 1) begin
                @(negedge clk);
                dut.cnt = $random(seed); dut.sh = $random(seed); dut.word = $random(seed);
                dut.valid = $random(seed); dut.wclk = $random(seed);
                run(0);
            end
        fin = 1;
    end
endmodule

module tb_deser;
    reg clk = 0;
    always #5 clk = ~clk;
    wire [6:0] fin;
    chk_deser #(.M(4), .WIDTH(1), .MSB_FIRST(1), .HOLD_OUT(1), .USE_RESET(1)) c0 (clk, fin[0]);   // defaults
    chk_deser #(.M(4), .WIDTH(1), .MSB_FIRST(1), .HOLD_OUT(1), .USE_RESET(0)) c1 (clk, fin[1]);
    chk_deser #(.M(8), .WIDTH(2), .MSB_FIRST(0), .HOLD_OUT(1), .USE_RESET(0)) c2 (clk, fin[2]);
    chk_deser #(.M(5), .WIDTH(3), .MSB_FIRST(1), .HOLD_OUT(0), .USE_RESET(0)) c3 (clk, fin[3]);
    chk_deser #(.M(2), .WIDTH(1), .MSB_FIRST(0), .HOLD_OUT(0), .USE_RESET(1)) c4 (clk, fin[4]);
    chk_deser #(.M(3), .WIDTH(4), .MSB_FIRST(0), .HOLD_OUT(1), .USE_RESET(1)) c5 (clk, fin[5]);
    chk_deser #(.M(6), .WIDTH(1), .MSB_FIRST(1), .HOLD_OUT(1), .USE_RESET(0)) c6 (clk, fin[6]);
    initial begin
        wait (&fin);
        $display("PASS deser");
        $finish(0);
    end
    initial begin
        #50000000;
        $display("FAIL deser: timeout");
        $finish(0);
    end
endmodule
