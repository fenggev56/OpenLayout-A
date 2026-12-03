// Self-checking testbench for therm2bin. Prints "PASS therm2bin" or "FAIL therm2bin: <reason>".
// With USE_RESET = 0 the output register starts as X; it has no feedback, so a right value
// after the first clock edge covers every power-up state.
`timescale 1ns/1ps

module chk_t2b #(parameter BITS = 4, BUBBLE = 1, USE_RESET = 1) (input wire clk, output reg fin);
    localparam N = (1 << BITS) - 1;
    reg             rst_n;
    reg  [N-1:0]    t;
    wire [BITS-1:0] bin;
    therm2bin #(.BITS(BITS), .BUBBLE(BUBBLE), .USE_RESET(USE_RESET)) dut
        (.clk(clk), .rst_n(USE_RESET ? rst_n : 1'b1), .t(t), .bin(bin));

    integer v, k, i, ones, seed, dist, pos, diff;
    reg [N:0]   therm;
    reg         lo_ok, hi_ok;

    task apply;                                     // one clock edge with the present t
        begin
            @(negedge clk);
        end
    endtask

    initial begin
        fin = 0; rst_n = 0; t = 0; seed = BITS + 2 * BUBBLE;
        #1;                                         // past the start of the clock generator
        if (USE_RESET) begin repeat (2) @(negedge clk); rst_n = 1; end
        // clean thermometer codes: exact
        for (v = 0; v <= N; v = v + 1) begin
            therm = (1 << v) - 1;
            t = therm[N-1:0];
            apply;
            if (bin !== v) begin
                $display("FAIL therm2bin: BITS=%0d BUBBLE=%0d USE_RESET=%0d clean code %0d gives %0d", BITS, BUBBLE, USE_RESET, v, bin);
                $finish(0);
            end
        end
        // one bubble at distance 1 or 2 from the transition: the error stays within that distance
        for (v = 3; v <= N - 3; v = v + 1)
            for (k = 0; k < 4; k = k + 1) begin
                therm = (1 << v) - 1;
                dist = 1 + (k >> 1);
                if (k & 1) therm[v + dist] = 1'b1;          // a stray 1 above
                else       therm[v - 1 - dist] = 1'b0;      // a stray 0 below
                t = therm[N-1:0];
                apply;
                diff = bin - v;
                if (diff < 0) diff = -diff;
                if (BUBBLE ? (diff != 1) : (diff > dist + 1)) begin
                    $display("FAIL therm2bin: BITS=%0d BUBBLE=%0d code %0d with a bubble at distance %0d gives %0d", BITS, BUBBLE, v, dist, bin);
                    $finish(0);
                end
            end
        // arbitrary patterns
        for (k = 0; k < 4000; k = k + 1) begin
            for (i = 0; i < N; i = i + 1) t[i] = $random(seed);
            apply;
            ones = 0;
            for (i = 0; i < N; i = i + 1) ones = ones + t[i];
            if (BUBBLE) begin
                if (bin !== ones) begin
                    $display("FAIL therm2bin: BITS=%0d BUBBLE=1 bin=%0d, number of ones is %0d", BITS, bin, ones); $finish(0);
                end
            end else begin
                // the result is the place of a real 1-to-0 transition
                pos = bin;
                lo_ok = (pos == 0) || (t[pos - 1] === 1'b1);
                hi_ok = (pos == N) || (t[pos] === 1'b0);
                if (!lo_ok || !hi_ok || (^bin === 1'bx)) begin
                    $display("FAIL therm2bin: BITS=%0d BUBBLE=0 bin=%0d is not at a transition of t", BITS, bin); $finish(0);
                end
            end
        end
        fin = 1;
    end
endmodule

module tb_therm2bin;
    reg clk = 0;
    always #5 clk = ~clk;
    wire [6:0] fin;
    chk_t2b #(.BITS(4), .BUBBLE(1), .USE_RESET(1)) c0 (clk, fin[0]);   // defaults
    chk_t2b #(.BITS(4), .BUBBLE(1), .USE_RESET(0)) c1 (clk, fin[1]);
    chk_t2b #(.BITS(4), .BUBBLE(0), .USE_RESET(1)) c2 (clk, fin[2]);
    chk_t2b #(.BITS(6), .BUBBLE(0), .USE_RESET(0)) c3 (clk, fin[3]);
    chk_t2b #(.BITS(6), .BUBBLE(1), .USE_RESET(0)) c4 (clk, fin[4]);
    chk_t2b #(.BITS(3), .BUBBLE(1), .USE_RESET(0)) c5 (clk, fin[5]);
    chk_t2b #(.BITS(5), .BUBBLE(0), .USE_RESET(1)) c6 (clk, fin[6]);
    initial begin
        wait (&fin);
        $display("PASS therm2bin");
        $finish(0);
    end
    initial begin
        #50000000;
        $display("FAIL therm2bin: timeout");
        $finish(0);
    end
endmodule
