// Self-checking testbench for dwa. Prints "PASS dwa" or "FAIL dwa: <reason>".
`timescale 1ns/1ps

module chk_dwa #(parameter BITS = 4, USE_RESET = 1) (input wire clk, output reg fin);
    localparam N = 1 << BITS;
    reg            rst_n;
    reg  [BITS:0]  d;
    wire [N-1:0]   sel;
    dwa #(.BITS(BITS), .USE_RESET(USE_RESET)) dut
        (.clk(clk), .rst_n(USE_RESET ? rst_n : 1'b1), .d(d), .sel(sel));

    integer use_cnt [0:N-1];
    integer k, i, seed, ones, p, mn, mx, trial, mode;
    reg [N-1:0] want;

    initial begin
        fin = 0; rst_n = 0; d = 0; seed = BITS * 31 + USE_RESET;
        repeat (3) @(negedge clk);
        if (USE_RESET && sel !== {N{1'b0}}) begin $display("FAIL dwa: sel not 0 in reset"); $finish(0); end
        rst_n = 1;
        for (trial = 0; trial < (USE_RESET ? 1 : 4); trial = trial + 1) begin
            if (!USE_RESET) begin
                @(negedge clk);
                dut.ptr = $random(seed);              // every pointer value is a legal start
                for (i = 0; i < N; i = i + 1) dut.sel[i] = $random(seed);
            end
            p = dut.ptr;                              // where the rotation starts
            for (i = 0; i < N; i = i + 1) use_cnt[i] = 0;
            for (k = 0; k < 3000; k = k + 1) begin
                if (k % 500 == 0) mode = (k / 500) % 4;
                case (mode)
                    0: d = {$random(seed)} % (N + 1);
                    1: d = N / 2 + ({$random(seed)} % 3) - 1;          // a busy mid-scale signal
                    2: d = ({$random(seed)} % 2) ? N : 0;              // the two ends
                    default: d = 1 + ({$random(seed)} % 2);
                endcase
                @(negedge clk);
                // d ones in a row from the pointer, wrapping around
                want = {N{1'b0}};
                for (i = 0; i < d; i = i + 1) want[(p + i) % N] = 1'b1;
                if (sel !== want) begin
                    $display("FAIL dwa: BITS=%0d USE_RESET=%0d d=%0d pointer=%0d gives sel=%b, expected %b", BITS, USE_RESET, d, p, sel, want);
                    $finish(0);
                end
                p = (p + d) % N;
                // black box: number of ones, and equal use of all elements
                ones = 0; mn = 1 << 30; mx = 0;
                for (i = 0; i < N; i = i + 1) begin
                    ones = ones + sel[i];
                    use_cnt[i] = use_cnt[i] + sel[i];
                    if (use_cnt[i] < mn) mn = use_cnt[i];
                    if (use_cnt[i] > mx) mx = use_cnt[i];
                end
                if (ones != d) begin $display("FAIL dwa: BITS=%0d %0d elements on for d=%0d", BITS, ones, d); $finish(0); end
                if (mx - mn > 1) begin
                    $display("FAIL dwa: BITS=%0d element use counts differ by %0d", BITS, mx - mn); $finish(0);
                end
            end
        end
        fin = 1;
    end
endmodule

module tb_dwa;
    reg clk = 0;
    always #5 clk = ~clk;
    wire [4:0] fin;
    chk_dwa #(.BITS(4), .USE_RESET(1)) c0 (clk, fin[0]);   // defaults
    chk_dwa #(.BITS(4), .USE_RESET(0)) c1 (clk, fin[1]);
    chk_dwa #(.BITS(3), .USE_RESET(1)) c2 (clk, fin[2]);
    chk_dwa #(.BITS(6), .USE_RESET(0)) c3 (clk, fin[3]);
    chk_dwa #(.BITS(1), .USE_RESET(0)) c4 (clk, fin[4]);
    initial begin
        wait (&fin);
        $display("PASS dwa");
        $finish(0);
    end
    initial begin
        #100000000;
        $display("FAIL dwa: timeout");
        $finish(0);
    end
endmodule
