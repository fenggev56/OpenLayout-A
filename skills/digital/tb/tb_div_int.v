// Self-checking testbench for div_int. Prints "PASS div_int" or "FAIL div_int: <reason>".
`timescale 1ns/1ps

// One instance under test. With USE_RESET = 0 every possible power-up state is tried.
module chk_div_int #(parameter N = 7, DUTY50 = 1, USE_RESET = 1) (input wire clk, output reg fin);
    localparam L  = 6 * N + 4;
    localparam HI = DUTY50 ? (N / 2) : 1;
    localparam W  = $clog2(N);                  // counter width of the block
    reg  rst_n;
    wire out;
    div_int #(.N(N), .DUTY50(DUTY50), .USE_RESET(USE_RESET)) dut
        (.clk(clk), .rst_n(USE_RESET ? rst_n : 1'b1), .out(out));

    reg     smp [0:L-1];
    integer i, i0, p, j, s, nstates;

    // record L cycles and check three full periods after the first rising edge
    task record_and_check;
        input integer first_edge_limit;       // the first rising edge must come this early
        begin
            for (i = 0; i < L; i = i + 1) begin @(negedge clk); smp[i] = out; end
            i0 = -1;
            for (i = L - 1; i >= 1; i = i - 1)
                if (smp[i-1] === 1'b0 && smp[i] === 1'b1) i0 = i;
            if (i0 < 0 || i0 > first_edge_limit) begin
                $display("FAIL div_int: N=%0d DUTY50=%0d USE_RESET=%0d no rising edge within %0d cycles",
                         N, DUTY50, USE_RESET, first_edge_limit);
                $finish(0);
            end
            for (p = 0; p < 3; p = p + 1)
                for (j = 0; j < N; j = j + 1)
                    if (smp[i0 + p*N + j] !== (j < HI)) begin
                        $display("FAIL div_int: N=%0d DUTY50=%0d USE_RESET=%0d wrong level in period %0d at cycle %0d",
                                 N, DUTY50, USE_RESET, p, j);
                        $finish(0);
                    end
        end
    endtask

    initial begin
        fin = 0; rst_n = 0;
        if (USE_RESET) begin
            repeat (3) @(negedge clk);
            rst_n = 1;
            record_and_check(N);              // first rising edge within N cycles after reset
            rst_n = 0; @(negedge clk);        // reset in the middle of operation
            if (out !== 1'b0 && !(DUTY50 && (1 << W) == N)) begin
                $display("FAIL div_int: N=%0d out not low in reset", N); $finish(0);
            end
            rst_n = 1;
            record_and_check(N);
        end else begin
            nstates = 1 << (W + 1);
            for (s = 0; s < nstates; s = s + 1) begin
                @(negedge clk);
                dut.cnt   = s;                // every counter value, legal or not
                dut.out_r = s >> W;
                repeat ((1 << W) + 1) @(negedge clk);   // promised recovery time
                record_and_check(N);
            end
        end
        fin = 1;
    end
endmodule

module tb_div_int;
    reg clk = 0;
    always #5 clk = ~clk;
    wire [8:0] fin;
    chk_div_int #(.N(7),  .DUTY50(1), .USE_RESET(1)) c0 (clk, fin[0]);   // defaults
    chk_div_int #(.N(2),  .DUTY50(1), .USE_RESET(1)) c1 (clk, fin[1]);
    chk_div_int #(.N(8),  .DUTY50(1), .USE_RESET(1)) c2 (clk, fin[2]);   // power of two: no out flop
    chk_div_int #(.N(5),  .DUTY50(0), .USE_RESET(1)) c3 (clk, fin[3]);
    chk_div_int #(.N(7),  .DUTY50(1), .USE_RESET(0)) c4 (clk, fin[4]);
    chk_div_int #(.N(12), .DUTY50(0), .USE_RESET(0)) c5 (clk, fin[5]);
    chk_div_int #(.N(3),  .DUTY50(1), .USE_RESET(0)) c6 (clk, fin[6]);
    chk_div_int #(.N(16), .DUTY50(1), .USE_RESET(0)) c7 (clk, fin[7]);
    chk_div_int #(.N(37), .DUTY50(1), .USE_RESET(0)) c8 (clk, fin[8]);
    initial begin
        wait (&fin);
        $display("PASS div_int");
        $finish(0);
    end
    initial begin
        #5000000;
        $display("FAIL div_int: timeout");
        $finish(0);
    end
endmodule
