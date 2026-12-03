// Self-checking testbench for div_prog. Prints "PASS div_prog" or "FAIL div_prog: <reason>".
// It also needs sdm_mash111.v (fractional-N check); check.sh compiles a bench with all templates.
`timescale 1ns/1ps

module chk_div_prog #(parameter WIDTH = 6, DUTY50 = 1, USE_RESET = 1, FRAC = 0) (input wire clk, output reg fin);
    localparam NMAX = (1 << WIDTH) - 1;
    reg              rst_n;
    reg  [WIDTH-1:0] n;
    reg  signed [3:0] dn;
    wire             out;
    div_prog #(.WIDTH(WIDTH), .FRAC(FRAC), .DUTY50(DUTY50), .USE_RESET(USE_RESET)) dut
        (.clk(clk), .rst_n(USE_RESET ? rst_n : 1'b1), .n(n), .dn(dn), .out(out));

    integer k, t, per, hi, cyc, trial, nv, guard, seed, d;
    integer n_prev, n_cur;
    reg     prev;

    // wait for a rising edge of out (seen at the sampling points); fail after limit cycles
    task to_rise;
        input integer limit;
        begin
            guard = 0;
            prev = out;
            @(negedge clk);
            while (!(prev === 1'b0 && out === 1'b1)) begin
                prev = out;
                @(negedge clk);
                guard = guard + 1;
                if (guard > limit) begin
                    $display("FAIL div_prog: WIDTH=%0d DUTY50=%0d USE_RESET=%0d no rising edge of out within %0d cycles (n=%0d)",
                             WIDTH, DUTY50, USE_RESET, limit, n);
                    $finish(0);
                end
            end
        end
    endtask

    // from a rising edge: measure high time and period up to the next rising edge
    task measure;
        begin
            per = 0; hi = 0;
            prev = 1'b1;
            while (!(prev === 1'b0 && out === 1'b1) || per == 0) begin
                if (out === 1'b1) hi = hi + 1;
                prev = out;
                per = per + 1;
                @(negedge clk);
                if (per > 2 * NMAX + 4) begin
                    $display("FAIL div_prog: WIDTH=%0d DUTY50=%0d out stopped", WIDTH, DUTY50); $finish(0);
                end
            end
        end
    endtask

    // put the ratio r on the inputs: on n alone, or split into n + dn with a random dn
    task apply;
        input integer r;
        begin
            if (FRAC) begin
                d = ({$random(seed)} % 16) - 8;
                while (r - d < 0 || r - d > NMAX) d = ({$random(seed)} % 16) - 8;
                dn = d;
                n  = r - d;
            end else begin
                dn = $random(seed);                 // must be ignored
                n  = r;
            end
        end
    endtask

    function integer pick;                  // a legal ratio
        input integer i;
        begin
            case (i)
                0: pick = 2;
                1: pick = 3;
                2: pick = NMAX;
                3: pick = NMAX - 1;
                default: pick = 2 + ({$random(seed)} % (NMAX - 1));
            endcase
        end
    endfunction

    initial begin
        fin = 0; rst_n = 0; n = 2; dn = 0; seed = WIDTH * 7 + DUTY50;
        repeat (3) @(negedge clk);
        rst_n = 1;

        // 1. static ratios; with USE_RESET = 0 each one starts from a random state
        for (trial = 0; trial < 40; trial = trial + 1) begin
            nv = pick(trial);
            @(negedge clk);
            apply(nv);
            if (!USE_RESET) begin
                dut.cnt = $random(seed);
                dut.out = $random(seed);
            end
            to_rise((1 << WIDTH) + NMAX + 2);       // recovery, then at most one old period
            measure;                                // this period may still belong to the old n
            for (k = 0; k < 3; k = k + 1) begin
                measure;
                if (per != nv || hi != (DUTY50 ? (nv + 1) / 2 : 1)) begin
                    $display("FAIL div_prog: WIDTH=%0d DUTY50=%0d USE_RESET=%0d n=%0d gives period %0d, high %0d",
                             WIDTH, DUTY50, USE_RESET, nv, per, hi);
                    $finish(0);
                end
            end
        end

        // 2. a new n after every rising edge of out (as a sigma-delta modulator does it): the
        //    period that starts at a rising edge has the length that n had at that edge
        to_rise(2 * NMAX + 4);
        n_prev = nv;                                 // read at this rising edge
        for (k = 0; k < 300; k = k + 1) begin
            n_cur = pick(4 + k);
            apply(n_cur);                            // applied right after the rising edge
            measure;
            if (per != n_prev || hi < 1 || hi >= per) begin
                $display("FAIL div_prog: WIDTH=%0d DUTY50=%0d changing n: period %0d, expected %0d (high %0d)",
                         WIDTH, DUTY50, per, n_prev, hi);
                $finish(0);
            end
            n_prev = n_cur;
        end
        fin = 1;
    end
endmodule

// The fractional-N hookup as the README describes it: sdm_mash111 clocked by the divider
// output, its out on dn. The average ratio must be NINT + FRACV / 2^ACC_WIDTH.
module chk_fracn #(parameter WIDTH = 6, ACC_WIDTH = 8, NINT = 20, FRACV = 77, USE_RESET = 1)
                  (input wire clk, output reg fin);
    localparam NP = 2 << ACC_WIDTH;                 // periods of out that are measured
    reg               rst_n;
    wire              out;
    wire signed [3:0] dn;
    wire [WIDTH-1:0]     n    = NINT;
    wire [ACC_WIDTH-1:0] frac = FRACV;
    div_prog #(.WIDTH(WIDTH), .FRAC(1), .DUTY50(1), .USE_RESET(USE_RESET)) div
        (.clk(clk), .rst_n(USE_RESET ? rst_n : 1'b1), .n(n), .dn(dn), .out(out));
    sdm_mash111 #(.ACC_WIDTH(ACC_WIDTH), .USE_RESET(USE_RESET)) sdm
        (.clk(out), .rst_n(USE_RESET ? rst_n : 1'b1), .frac(frac), .out(dn));

    integer cycles, periods, len, seed, want, diff;
    reg     prev;

    initial begin
        fin = 0; rst_n = 0; seed = 99;
        #1;
        if (!USE_RESET) begin
            div.cnt = $random(seed); div.out = $random(seed);
            sdm.a1 = $random(seed); sdm.a2 = $random(seed); sdm.a3 = $random(seed);
            {sdm.c1d1, sdm.c1d2, sdm.c2d1, sdm.c2d2, sdm.c3d1, sdm.c3d2} = $random(seed);
            sdm.out = 0;                            // a start value inside the range of the divider
        end
        repeat (3) @(negedge clk);
        rst_n = 1;
        // let the divider start and the modulator fill its registers
        repeat (8 * NINT + (1 << WIDTH)) @(negedge clk);
        prev = out;
        @(negedge clk);
        while (!(prev === 1'b0 && out === 1'b1)) begin prev = out; @(negedge clk); end
        cycles = 0; periods = 0; len = 0;
        while (periods < NP) begin
            prev = out;
            @(negedge clk);
            cycles = cycles + 1; len = len + 1;
            if (prev === 1'b0 && out === 1'b1) begin
                if (len < NINT - 3 || len > NINT + 4) begin
                    $display("FAIL div_prog: fractional-N: a period of %0d cycles, outside NINT-3 ... NINT+4", len);
                    $finish(0);
                end
                periods = periods + 1; len = 0;
            end
            if (len > 4 * NINT) begin $display("FAIL div_prog: fractional-N: out stopped"); $finish(0); end
        end
        // NP periods take NP * (NINT + FRACV / 2^ACC_WIDTH) clk cycles; the modulator keeps the
        // running sum within 4 cycles of that
        want = NP * NINT + 2 * FRACV;
        diff = cycles - want;
        if (diff > 4 || diff < -4 || (USE_RESET && diff != 0)) begin
            $display("FAIL div_prog: fractional-N: %0d periods took %0d clk cycles, expected %0d", NP, cycles, want);
            $finish(0);
        end
        fin = 1;
    end
endmodule

module tb_div_prog;
    reg clk = 0;
    always #5 clk = ~clk;
    wire [8:0] fin;
    chk_div_prog #(.WIDTH(6), .DUTY50(1), .USE_RESET(1)) c0 (clk, fin[0]);   // defaults
    chk_div_prog #(.WIDTH(6), .DUTY50(1), .USE_RESET(0)) c1 (clk, fin[1]);
    chk_div_prog #(.WIDTH(4), .DUTY50(0), .USE_RESET(1)) c2 (clk, fin[2]);
    chk_div_prog #(.WIDTH(8), .DUTY50(0), .USE_RESET(0)) c3 (clk, fin[3]);
    chk_div_prog #(.WIDTH(3), .DUTY50(1), .USE_RESET(0)) c4 (clk, fin[4]);
    chk_div_prog #(.WIDTH(6), .DUTY50(1), .USE_RESET(1), .FRAC(1)) c5 (clk, fin[5]);   // n + dn, as with sdm_mash111
    chk_div_prog #(.WIDTH(5), .DUTY50(0), .USE_RESET(0), .FRAC(1)) c6 (clk, fin[6]);
    chk_fracn #(.WIDTH(6), .ACC_WIDTH(8),  .NINT(20), .FRACV(77),   .USE_RESET(1)) c7 (clk, fin[7]);
    chk_fracn #(.WIDTH(7), .ACC_WIDTH(10), .NINT(64), .FRACV(1000), .USE_RESET(0)) c8 (clk, fin[8]);
    initial begin
        wait (&fin);
        $display("PASS div_prog");
        $finish(0);
    end
    initial begin
        #20000000;
        $display("FAIL div_prog: timeout");
        $finish(0);
    end
endmodule
