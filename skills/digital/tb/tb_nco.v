// Self-checking testbench for nco. Prints "PASS nco" or "FAIL nco: <reason>".
// Reference: floor((2^(AMP_BITS-1) - 0.5) * sin(2 pi (p + 0.5) / 2^LUT_BITS)) in floating point.
`timescale 1ns/1ps

module chk_nco #(parameter PHASE_WIDTH = 16, LUT_BITS = 6, AMP_BITS = 8, USE_RESET = 1) (input wire clk, output reg fin);
    localparam NP = 1 << LUT_BITS;
    reg                        rst_n;
    reg  [PHASE_WIDTH-1:0]     fcw;
    wire signed [AMP_BITS-1:0] out;
    wire                       msb;
    nco #(.PHASE_WIDTH(PHASE_WIDTH), .LUT_BITS(LUT_BITS), .AMP_BITS(AMP_BITS), .USE_RESET(USE_RESET)) dut
        (.clk(clk), .rst_n(USE_RESET ? rst_n : 1'b1), .fcw(fcw), .out(out), .msb(msb));

    reg [PHASE_WIDTH-1:0] ph_m;
    integer k, seed, want, p, trial, got, rises, prev_msb, mx, mn, sum;
    real    amp, pi;

    function integer ideal;
        input integer pp;
        begin
            ideal = $rtoi($floor(amp * $sin(2.0 * pi * (pp + 0.5) / NP)));
        end
    endfunction

    initial begin
        fin = 0; rst_n = 0; fcw = 0; seed = PHASE_WIDTH + LUT_BITS * 3 + AMP_BITS;
        pi = 3.14159265358979323846;
        amp = (1 << (AMP_BITS - 1)) - 0.5;
        repeat (3) @(negedge clk);
        rst_n = 1;
        ph_m = 0;
        for (trial = 0; trial < (USE_RESET ? 1 : 6); trial = trial + 1) begin
            @(negedge clk);
            if (!USE_RESET) begin
                dut.phase = $random(seed); dut.out = $random(seed);
                ph_m = dut.phase;                           // every phase is a legal start
            end else ph_m = dut.phase;
            // 1. one table step per clock: every point of the sine, twice around
            fcw = 1 << (PHASE_WIDTH - LUT_BITS);
            mx = -(1 << 30); mn = 1 << 30; sum = 0;
            for (k = 0; k < 2 * NP; k = k + 1) begin
                p = ph_m >> (PHASE_WIDTH - LUT_BITS);       // phase before the edge: out after it
                ph_m = ph_m + fcw;
                @(negedge clk);
                got = out;
                if (got !== ideal(p)) begin
                    $display("FAIL nco: PHASE_WIDTH=%0d LUT_BITS=%0d AMP_BITS=%0d USE_RESET=%0d phase point %0d: out=%0d, sine gives %0d",
                             PHASE_WIDTH, LUT_BITS, AMP_BITS, USE_RESET, p, got, ideal(p));
                    $finish(0);
                end
                if (msb !== ph_m[PHASE_WIDTH-1]) begin $display("FAIL nco: msb is not the top phase bit"); $finish(0); end
                if (got > mx) mx = got;
                if (got < mn) mn = got;
                sum = sum + got;
            end
            // symmetric sine with -0.5 LSB offset: sum over whole periods = -points / 2
            if (sum != -NP || mx != -mn - 1) begin
                $display("FAIL nco: sine not symmetric (max %0d, min %0d, sum over two periods %0d)", mx, mn, sum); $finish(0);
            end
            if (mx < (1 << (AMP_BITS - 1)) - 1 - (1 << AMP_BITS) / NP) begin
                $display("FAIL nco: amplitude too small (max %0d)", mx); $finish(0);
            end
            // 2. random frequency words, changed now and then; count the output periods
            rises = 0; prev_msb = msb;
            for (k = 0; k < 6000; k = k + 1) begin
                if (k % 300 == 0) fcw = $random(seed);
                p = ph_m >> (PHASE_WIDTH - LUT_BITS);
                ph_m = ph_m + fcw;
                @(negedge clk);
                got = out;
                if (got !== ideal(p) || msb !== ph_m[PHASE_WIDTH-1]) begin
                    $display("FAIL nco: PHASE_WIDTH=%0d LUT_BITS=%0d AMP_BITS=%0d fcw=%0d: out=%0d, sine gives %0d", PHASE_WIDTH, LUT_BITS, AMP_BITS, fcw, got, ideal(p));
                    $finish(0);
                end
            end
            // 3. frequency: fcw = 2^PHASE_WIDTH / 64 gives one msb period every 64 clocks
            fcw = 1 << (PHASE_WIDTH - 6);
            prev_msb = msb; rises = 0;
            for (k = 0; k < 6400; k = k + 1) begin
                @(negedge clk);
                if (prev_msb == 0 && msb === 1'b1) rises = rises + 1;
                prev_msb = msb;
            end
            if (rises != 100) begin $display("FAIL nco: %0d output periods in 6400 clocks, expected 100", rises); $finish(0); end
            ph_m = dut.phase;
        end
        fin = 1;
    end
endmodule

module tb_nco;
    reg clk = 0;
    always #5 clk = ~clk;
    wire [5:0] fin;
    chk_nco #(.PHASE_WIDTH(16), .LUT_BITS(6),  .AMP_BITS(8),  .USE_RESET(1)) c0 (clk, fin[0]);   // defaults
    chk_nco #(.PHASE_WIDTH(16), .LUT_BITS(6),  .AMP_BITS(8),  .USE_RESET(0)) c1 (clk, fin[1]);
    chk_nco #(.PHASE_WIDTH(24), .LUT_BITS(8),  .AMP_BITS(10), .USE_RESET(0)) c2 (clk, fin[2]);
    chk_nco #(.PHASE_WIDTH(8),  .LUT_BITS(3),  .AMP_BITS(2),  .USE_RESET(1)) c3 (clk, fin[3]);
    chk_nco #(.PHASE_WIDTH(12), .LUT_BITS(10), .AMP_BITS(14), .USE_RESET(0)) c4 (clk, fin[4]);
    chk_nco #(.PHASE_WIDTH(10), .LUT_BITS(5),  .AMP_BITS(16), .USE_RESET(1)) c5 (clk, fin[5]);
    initial begin
        wait (&fin);
        $display("PASS nco");
        $finish(0);
    end
    initial begin
        #200000000;
        $display("FAIL nco: timeout");
        $finish(0);
    end
endmodule
