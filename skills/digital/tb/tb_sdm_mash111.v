// Self-checking testbench for sdm_mash111. Prints "PASS sdm_mash111" or "FAIL sdm_mash111: <reason>".
`timescale 1ns/1ps

module chk_sdm #(parameter ACC_WIDTH = 16, USE_RESET = 1) (input wire clk, output reg fin);
    localparam NC = 6000;
    reg                    rst_n;
    reg  [ACC_WIDTH-1:0]   frac;
    wire signed [3:0]      out;
    sdm_mash111 #(.ACC_WIDTH(ACC_WIDTH), .USE_RESET(USE_RESET)) dut
        (.clk(clk), .rst_n(USE_RESET ? rst_n : 1'b1), .frac(frac), .out(out));

    // history, index = clock edge number
    reg [ACC_WIDTH-1:0] fh  [0:NC+8];
    reg [ACC_WIDTH-1:0] a3h [0:NC+8];
    integer k, k0, trial, seed, o, sum_o, cnt_o, phase;
    reg signed [63:0] lhs, rhs, acc, m;

    task randomize_state;
        begin
            dut.a1 = $random(seed); dut.a2 = $random(seed); dut.a3 = $random(seed);
            dut.c1d1 = $random(seed); dut.c1d2 = $random(seed);
            dut.c2d1 = $random(seed); dut.c2d2 = $random(seed);
            dut.c3d1 = $random(seed); dut.c3d2 = $random(seed);
            dut.out = $random(seed);
        end
    endtask

    // run NC clock edges; phase 0: frac constant, phase 1: frac random every cycle
    task run;
        input integer rnd;
        begin
            k0 = 0;
            acc = 0;
            a3h[0] = dut.a3;
            for (k = 1; k <= NC; k = k + 1) begin
                if (rnd) frac = $random(seed);
                fh[k] = frac;
                @(negedge clk);                      // clock edge k has passed
                a3h[k] = dut.a3;
                o = out;                             // sign extended
                if (k >= 4) begin
                    if (o < -3 || o > 4) begin
                        $display("FAIL sdm_mash111: ACC_WIDTH=%0d out=%0d outside -3..4", ACC_WIDTH, o); $finish(0);
                    end
                    // 2^W * out[k] = frac[k-2] - (a3[k] - 3 a3[k-1] + 3 a3[k-2] - a3[k-3])
                    m   = 64'sd1 <<< ACC_WIDTH;
                    lhs = m * o;
                    rhs = $signed({1'b0, fh[k-2]}) - ($signed({1'b0, a3h[k]}) - 3 * $signed({1'b0, a3h[k-1]})
                          + 3 * $signed({1'b0, a3h[k-2]}) - $signed({1'b0, a3h[k-3]}));
                    if (lhs !== rhs) begin
                        $display("FAIL sdm_mash111: ACC_WIDTH=%0d USE_RESET=%0d third-order noise-shaping identity broken at edge %0d",
                                 ACC_WIDTH, USE_RESET, k);
                        $finish(0);
                    end
                    // black box: the running sum of (2^W out - frac) stays within 4 * 2^W
                    acc = acc + lhs - $signed({1'b0, fh[k-2]});
                    if (acc >= 4 * m || acc <= -4 * m) begin
                        $display("FAIL sdm_mash111: ACC_WIDTH=%0d mean of out drifts away from frac/2^W", ACC_WIDTH); $finish(0);
                    end
                end
            end
        end
    endtask

    initial begin
        fin = 0; rst_n = 0; frac = 0; seed = ACC_WIDTH + 100 * USE_RESET;
        repeat (3) @(negedge clk);
        rst_n = 1;
        for (trial = 0; trial < 8; trial = trial + 1) begin
            @(negedge clk);
            if (!USE_RESET) randomize_state;
            case (trial)
                0: frac = 0;
                1: frac = {ACC_WIDTH{1'b1}};
                2: frac = 1;
                3: frac = 1 << (ACC_WIDTH - 1);
                default: frac = $random(seed);
            endcase
            run(trial >= 6);
        end
        // exact mean over a whole number of sequence periods: the sum of out over 2^(W+1)
        // cycles is 2 * frac for the reset start (odd seed), checked for the small instance
        if (USE_RESET && ACC_WIDTH <= 8) begin
            rst_n = 0; @(negedge clk); rst_n = 1;
            frac = 77 % (1 << ACC_WIDTH);
            repeat (8) @(negedge clk);
            sum_o = 0;
            for (k = 0; k < (2 << ACC_WIDTH); k = k + 1) begin
                o = out; sum_o = sum_o + o; @(negedge clk);
            end
            if (sum_o != 2 * frac) begin
                $display("FAIL sdm_mash111: sum of out over 2^(W+1) cycles is %0d, expected %0d", sum_o, 2 * frac);
                $finish(0);
            end
        end
        fin = 1;
    end
endmodule

module tb_sdm_mash111;
    reg clk = 0;
    always #5 clk = ~clk;
    wire [3:0] fin;
    chk_sdm #(.ACC_WIDTH(16), .USE_RESET(1)) c0 (clk, fin[0]);   // defaults
    chk_sdm #(.ACC_WIDTH(16), .USE_RESET(0)) c1 (clk, fin[1]);
    chk_sdm #(.ACC_WIDTH(8),  .USE_RESET(1)) c2 (clk, fin[2]);
    chk_sdm #(.ACC_WIDTH(24), .USE_RESET(0)) c3 (clk, fin[3]);
    initial begin
        wait (&fin);
        $display("PASS sdm_mash111");
        $finish(0);
    end
    initial begin
        #20000000;
        $display("FAIL sdm_mash111: timeout");
        $finish(0);
    end
endmodule
