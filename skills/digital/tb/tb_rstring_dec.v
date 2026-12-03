// Self-checking testbench for rstring_dec. Prints "PASS rstring_dec" or "FAIL rstring_dec: <reason>".
// With USE_RESET = 0 the registers start as X; there is no feedback, so a right value after
// the first clock edge covers every power-up state.
`timescale 1ns/1ps

module chk_rdec #(parameter BITS = 4, REG_OUT = 1, USE_RESET = 1) (input wire clk, output reg fin);
    localparam N = 1 << BITS;
    reg             rst_n;
    reg  [BITS-1:0] bin;
    wire [N-1:0]    sel;
    rstring_dec #(.BITS(BITS), .REG_OUT(REG_OUT), .USE_RESET(USE_RESET)) dut
        (.clk(clk), .rst_n(USE_RESET ? rst_n : 1'b1), .bin(bin), .sel(sel));

    integer k, seed;
    reg [N-1:0] want;

    initial begin
        fin = 0; rst_n = 0; bin = {BITS{1'b1}}; seed = BITS;
        #1;
        if (USE_RESET) begin
            repeat (2) @(negedge clk);
            want = 1;
            if (sel !== want) begin $display("FAIL rstring_dec: tap 0 not selected in reset"); $finish(0); end
            rst_n = 1;
        end
        for (k = 0; k < N + 500; k = k + 1) begin
            bin = (k < N) ? k : $random(seed);
            @(negedge clk);                                  // one clock edge: latency 1
            want = {N{1'b0}};
            want[bin] = 1'b1;
            if (sel !== want) begin
                $display("FAIL rstring_dec: BITS=%0d REG_OUT=%0d USE_RESET=%0d bin=%0d gives sel=%b", BITS, REG_OUT, USE_RESET, bin, sel);
                $finish(0);
            end
            bin = ~bin; #1;                                  // sel must not follow bin without a clock edge
            if (sel !== want) begin $display("FAIL rstring_dec: sel is not registered"); $finish(0); end
        end
        fin = 1;
    end
endmodule

module tb_rstring_dec;
    reg clk = 0;
    always #5 clk = ~clk;
    wire [5:0] fin;
    chk_rdec #(.BITS(4), .REG_OUT(1), .USE_RESET(1)) c0 (clk, fin[0]);   // defaults
    chk_rdec #(.BITS(4), .REG_OUT(1), .USE_RESET(0)) c1 (clk, fin[1]);
    chk_rdec #(.BITS(4), .REG_OUT(0), .USE_RESET(1)) c2 (clk, fin[2]);
    chk_rdec #(.BITS(6), .REG_OUT(0), .USE_RESET(0)) c3 (clk, fin[3]);
    chk_rdec #(.BITS(1), .REG_OUT(1), .USE_RESET(0)) c4 (clk, fin[4]);
    chk_rdec #(.BITS(7), .REG_OUT(1), .USE_RESET(1)) c5 (clk, fin[5]);
    initial begin
        wait (&fin);
        $display("PASS rstring_dec");
        $finish(0);
    end
    initial begin
        #50000000;
        $display("FAIL rstring_dec: timeout");
        $finish(0);
    end
endmodule
