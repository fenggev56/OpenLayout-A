// Self-checking testbench for therm_dec. Prints "PASS therm_dec" or "FAIL therm_dec: <reason>".
// With USE_RESET = 0 the registers start as X; there is no feedback, so a right value after
// the first clock edge covers every power-up state.
`timescale 1ns/1ps

module chk_tdec #(parameter BITS = 4, REG_OUT = 1, USE_RESET = 1) (input wire clk, output reg fin);
    localparam N = (1 << BITS) - 1;
    reg             rst_n;
    reg  [BITS-1:0] bin;
    wire [N-1:0]    t;
    therm_dec #(.BITS(BITS), .REG_OUT(REG_OUT), .USE_RESET(USE_RESET)) dut
        (.clk(clk), .rst_n(USE_RESET ? rst_n : 1'b1), .bin(bin), .t(t));

    integer k, i, seed;
    reg [N:0] want;

    initial begin
        fin = 0; rst_n = 0; bin = 0; seed = BITS;
        #1;
        if (USE_RESET) begin
            repeat (2) @(negedge clk);
            if (t !== {N{1'b0}}) begin $display("FAIL therm_dec: t not 0 in reset"); $finish(0); end
            rst_n = 1;
        end
        for (k = 0; k < 2 * (N + 1) + 500; k = k + 1) begin
            bin = (k <= N) ? k : (k <= 2 * N + 1) ? (2 * N + 1 - k) : $random(seed);
            @(negedge clk);                                  // one clock edge: latency 1
            want = (1 << bin) - 1;                           // bin ones at the bottom
            if (t !== want[N-1:0]) begin
                $display("FAIL therm_dec: BITS=%0d REG_OUT=%0d USE_RESET=%0d bin=%0d gives t=%b", BITS, REG_OUT, USE_RESET, bin, t);
                $finish(0);
            end
            // t must not follow bin without a clock edge
            bin = ~bin; #1;
            if (t !== want[N-1:0]) begin $display("FAIL therm_dec: t is not registered"); $finish(0); end
        end
        fin = 1;
    end
endmodule

module tb_therm_dec;
    reg clk = 0;
    always #5 clk = ~clk;
    wire [5:0] fin;
    chk_tdec #(.BITS(4), .REG_OUT(1), .USE_RESET(1)) c0 (clk, fin[0]);   // defaults
    chk_tdec #(.BITS(4), .REG_OUT(1), .USE_RESET(0)) c1 (clk, fin[1]);
    chk_tdec #(.BITS(4), .REG_OUT(0), .USE_RESET(1)) c2 (clk, fin[2]);
    chk_tdec #(.BITS(6), .REG_OUT(0), .USE_RESET(0)) c3 (clk, fin[3]);
    chk_tdec #(.BITS(2), .REG_OUT(1), .USE_RESET(0)) c4 (clk, fin[4]);
    chk_tdec #(.BITS(7), .REG_OUT(1), .USE_RESET(1)) c5 (clk, fin[5]);
    initial begin
        wait (&fin);
        $display("PASS therm_dec");
        $finish(0);
    end
    initial begin
        #50000000;
        $display("FAIL therm_dec: timeout");
        $finish(0);
    end
endmodule
