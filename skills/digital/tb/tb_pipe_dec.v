// Self-checking testbench for pipe_dec. Prints "PASS pipe_dec" or "FAIL pipe_dec: <reason>".
// With USE_RESET = 0 the registers start as X (unknown): the block has no feedback, so the
// check that out is right after the stated latency covers every power-up state.
`timescale 1ns/1ps

module chk_pipe #(parameter STAGES = 8, LAST_BITS = 2, SPC = 2, PHASE = 0, USE_RESET = 1)
                 (input wire clk, output reg fin);
    localparam NS = 3000;                                   // samples
    localparam OW = STAGES + LAST_BITS;
    localparam AL = (STAGES + PHASE) / SPC;                 // arrival cycle of the flash code
    reg                  rst_n;
    reg  [2*STAGES-1:0]  d;
    reg  [LAST_BITS-1:0] f;
    wire [OW-1:0]        out;
    pipe_dec #(.STAGES(STAGES), .LAST_BITS(LAST_BITS), .SPC(SPC), .PHASE(PHASE), .USE_RESET(USE_RESET)) dut
        (.clk(clk), .rst_n(USE_RESET ? rst_n : 1'b1), .d(d), .f(f), .out(out));

    reg [1:0]           dv [0:NS*STAGES-1];                 // code of stage i for sample n at [n*STAGES+i]
    reg [LAST_BITS-1:0] fv [0:NS-1];
    integer             ex [0:NS-1];
    integer n, i, c, seed, v, smp;
    real    vin, res, o1, o2;

    initial begin
        fin = 0; rst_n = 0; d = 0; f = 0; seed = STAGES * 5 + SPC + PHASE;
        for (n = 0; n < NS; n = n + 1) begin
            if (n < NS / 2) begin
                // an ideal pipeline with comparator offsets up to 0.2 (thresholds nominally at
                // -1/4 and +1/4 of a range -1 ... +1): the corrected word must be the plain
                // quantization of the input, the offsets must not show
                vin = $random(seed) / 2147483648.0;                 // -1 ... +1
                if (n == 0) vin = -1.0;
                if (n == 1) vin = 1.0 - 1.0 / 1073741824.0;
                res = vin;
                for (i = 0; i < STAGES; i = i + 1) begin
                    o1 = 0.2 * ($random(seed) / 2147483648.0);
                    o2 = 0.2 * ($random(seed) / 2147483648.0);
                    if (res < -0.25 + o1)     dv[n*STAGES+i] = 2'd0;
                    else if (res > 0.25 + o2) dv[n*STAGES+i] = 2'd2;
                    else                      dv[n*STAGES+i] = 2'd1;
                    res = 2.0 * res - (dv[n*STAGES+i] - 1.0);
                end
                fv[n] = $rtoi((res + 1.0) / 2.0 * (1 << LAST_BITS));
                ex[n] = $rtoi((vin + 1.0) / 2.0 * (1 << OW));
            end else begin
                // arbitrary codes, also the code 11 that a 1.5-bit stage never gives
                v = 0;
                for (i = 0; i < STAGES; i = i + 1) begin
                    if (n > 3 * NS / 4) dv[n*STAGES+i] = $random(seed);
                    else                dv[n*STAGES+i] = {$random(seed)} % 3;
                    v = v + dv[n*STAGES+i] * (1 << (STAGES - 1 - i + LAST_BITS - 1));
                end
                fv[n] = $random(seed);
                ex[n] = (v + fv[n]) % (1 << OW);
            end
        end
        repeat (2) @(negedge clk);
        rst_n = 1;
        // cycle c: stage i shows its code of sample c - A(i); out after the edge is sample c - AL
        for (c = 0; c < NS; c = c + 1) begin
            for (i = 0; i < STAGES; i = i + 1) begin
                smp = c - (i + PHASE) / SPC;
                d[2*i +: 2] = (smp >= 0) ? dv[smp*STAGES+i] : 2'b00;
            end
            f = (c - AL >= 0) ? fv[c - AL] : {LAST_BITS{1'b0}};
            @(negedge clk);
            if (c - AL >= 0 && out !== ex[c - AL]) begin
                $display("FAIL pipe_dec: STAGES=%0d LAST_BITS=%0d SPC=%0d PHASE=%0d USE_RESET=%0d sample %0d: out=%0d expected %0d",
                         STAGES, LAST_BITS, SPC, PHASE, USE_RESET, c - AL, out, ex[c - AL]);
                $finish(0);
            end
        end
        fin = 1;
    end
endmodule

module tb_pipe_dec;
    reg clk = 0;
    always #5 clk = ~clk;
    wire [6:0] fin;
    chk_pipe #(.STAGES(8),  .LAST_BITS(2), .SPC(2),   .PHASE(0), .USE_RESET(1)) c0 (clk, fin[0]);   // defaults
    chk_pipe #(.STAGES(8),  .LAST_BITS(2), .SPC(2),   .PHASE(0), .USE_RESET(0)) c1 (clk, fin[1]);
    chk_pipe #(.STAGES(8),  .LAST_BITS(2), .SPC(1),   .PHASE(0), .USE_RESET(1)) c2 (clk, fin[2]);
    chk_pipe #(.STAGES(9),  .LAST_BITS(3), .SPC(2),   .PHASE(1), .USE_RESET(0)) c3 (clk, fin[3]);
    chk_pipe #(.STAGES(5),  .LAST_BITS(3), .SPC(100), .PHASE(0), .USE_RESET(0)) c4 (clk, fin[4]);   // all aligned
    chk_pipe #(.STAGES(3),  .LAST_BITS(1), .SPC(1),   .PHASE(0), .USE_RESET(0)) c5 (clk, fin[5]);
    chk_pipe #(.STAGES(10), .LAST_BITS(4), .SPC(3),   .PHASE(2), .USE_RESET(1)) c6 (clk, fin[6]);
    initial begin
        wait (&fin);
        $display("PASS pipe_dec");
        $finish(0);
    end
    initial begin
        #50000000;
        $display("FAIL pipe_dec: timeout");
        $finish(0);
    end
endmodule
