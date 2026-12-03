// Self-checking testbench for dsm2_dig. Prints "PASS dsm2_dig" or "FAIL dsm2_dig: <reason>".
// Check without a copy of the design: e[k] = in[k] - 2^F out[k] + 2 e[k-1] - e[k-2] is the
// truncation error that a second-order error-feedback loop must have left, and it has to stay
// in 0 ... 2^F - 1 for every sample. That is true only if out is exactly the shaped output.
`timescale 1ns/1ps

module chk_dsm #(parameter IN_WIDTH = 12, OUT_BITS = 4, REG_OUT = 1, USE_RESET = 1) (input wire clk, output reg fin);
    localparam F     = IN_WIDTH - OUT_BITS;
    localparam LSB   = 1 << F;
    localparam IN_LO = LSB;                                  // range without limiting
    localparam IN_HI = (1 << IN_WIDTH) - 2 * LSB;
    reg                 rst_n;
    reg  [IN_WIDTH-1:0] in;
    wire [OUT_BITS-1:0] out;
    dsm2_dig #(.IN_WIDTH(IN_WIDTH), .OUT_BITS(OUT_BITS), .REG_OUT(REG_OUT), .USE_RESET(USE_RESET)) dut
        (.clk(clk), .rst_n(USE_RESET ? rst_n : 1'b1), .in(in), .out(out));

    integer k, seed, e, e1m, e2m, y, trial, mode, x, sum_x, sum_y, dc, levels_lo, levels_hi;
    real    ph;

    // one sample: apply x, return the output that belongs to it
    task sample;
        input integer xv;
        begin
            in = xv;
            if (REG_OUT) begin @(negedge clk); y = out; end
            else begin #1; y = out; @(negedge clk); end      // combinational output, then the edge
        end
    endtask

    initial begin
        fin = 0; rst_n = 0; in = IN_LO; seed = IN_WIDTH * 3 + OUT_BITS;
        repeat (3) @(negedge clk);
        rst_n = 1;
        for (trial = 0; trial < (USE_RESET ? 1 : 10); trial = trial + 1) begin
            @(negedge clk);
            if (USE_RESET) begin rst_n = 0; @(negedge clk); rst_n = 1; e1m = 0; e2m = 0; end
            else begin
                dut.e1 = $random(seed); dut.e2 = $random(seed); dut.out_r = $random(seed);
                e1m = dut.e1; e2m = dut.e2;                  // every error value is a legal start
            end
            sum_x = 0; sum_y = 0; ph = 0.0;
            for (k = 0; k < 8000; k = k + 1) begin
                if (k % 2000 == 0) begin mode = k / 2000; dc = IN_LO + ({$random(seed)} % (IN_HI - IN_LO + 1)); end
                case (mode)
                    0: x = dc;                                                        // DC
                    1: x = IN_LO + ({$random(seed)} % (IN_HI - IN_LO + 1));            // full-range noise
                    2: begin ph = ph + 0.02;                                           // slow sine, full range
                             x = $rtoi((IN_LO + IN_HI) / 2.0 + (IN_HI - IN_LO) / 2.0 * $sin(ph)); end
                    default: x = (k & 64) ? IN_HI : IN_LO;                            // square wave between the ends
                endcase
                sample(x);
                e = x - LSB * y + 2 * e1m - e2m;
                if (e < 0 || e >= LSB || (^out === 1'bx)) begin
                    $display("FAIL dsm2_dig: IN_WIDTH=%0d OUT_BITS=%0d REG_OUT=%0d USE_RESET=%0d out=%0d is not the second-order shaped output (error %0d outside 0..%0d) at sample %0d",
                             IN_WIDTH, OUT_BITS, REG_OUT, USE_RESET, y, e, LSB - 1, k);
                    $finish(0);
                end
                e2m = e1m; e1m = e;
                sum_x = sum_x + x; sum_y = sum_y + y;
                // the mean follows the input: running sums differ by less than 2 LSB of the output
                if (k >= 2 && (sum_x - LSB * sum_y >= 3 * LSB || sum_x - LSB * sum_y <= -3 * LSB)) begin
                    $display("FAIL dsm2_dig: mean of out drifts away from in"); $finish(0);
                end
            end
            // outside the range the output limits and does not wrap
            for (k = 0; k < 200; k = k + 1) begin
                sample((1 << IN_WIDTH) - 1);
                if (k >= 2 && y != (1 << OUT_BITS) - 1) begin
                    $display("FAIL dsm2_dig: full-scale input gives out=%0d, expected the top code", y); $finish(0);
                end
            end
            for (k = 0; k < 200; k = k + 1) begin
                sample(0);
                if (k >= 2 && y > 1) begin
                    $display("FAIL dsm2_dig: zero input gives out=%0d", y); $finish(0);
                end
            end
            // and it recovers within two samples
            sample(IN_LO); sample(IN_LO);
            e1m = dut.e1; e2m = dut.e2;
            for (k = 0; k < 500; k = k + 1) begin
                x = IN_LO + ({$random(seed)} % (IN_HI - IN_LO + 1));
                sample(x);
                e = x - LSB * y + 2 * e1m - e2m;
                if (e < 0 || e >= LSB) begin $display("FAIL dsm2_dig: wrong output after limiting"); $finish(0); end
                e2m = e1m; e1m = e;
            end
        end
        fin = 1;
    end
endmodule

module tb_dsm2_dig;
    reg clk = 0;
    always #5 clk = ~clk;
    wire [4:0] fin;
    chk_dsm #(.IN_WIDTH(12), .OUT_BITS(4), .REG_OUT(1), .USE_RESET(1)) c0 (clk, fin[0]);   // defaults
    chk_dsm #(.IN_WIDTH(12), .OUT_BITS(4), .REG_OUT(1), .USE_RESET(0)) c1 (clk, fin[1]);
    chk_dsm #(.IN_WIDTH(16), .OUT_BITS(3), .REG_OUT(0), .USE_RESET(1)) c2 (clk, fin[2]);
    chk_dsm #(.IN_WIDTH(8),  .OUT_BITS(5), .REG_OUT(0), .USE_RESET(0)) c3 (clk, fin[3]);
    chk_dsm #(.IN_WIDTH(10), .OUT_BITS(2), .REG_OUT(1), .USE_RESET(0)) c4 (clk, fin[4]);
    initial begin
        wait (&fin);
        $display("PASS dsm2_dig");
        $finish(0);
    end
    initial begin
        #100000000;
        $display("FAIL dsm2_dig: timeout");
        $finish(0);
    end
endmodule
