// Self-checking testbench for dlf_pi. Prints "PASS dlf_pi" or "FAIL dlf_pi: <reason>".
`timescale 1ns/1ps

module chk_dlf #(parameter IN_WIDTH = 4, OUT_WIDTH = 10, KP_SHIFT = 0, KI_SHIFT = 5, SIGNED_OUT = 0,
                 USE_RESET = 1) (input wire clk, output reg fin);
    localparam AW = OUT_WIDTH + KI_SHIFT;
    localparam EMAX = (IN_WIDTH > 2) ? (1 << (IN_WIDTH - 1)) - 2 : 1;
    localparam PL = 2 * ((1 << AW) / EMAX) + 200;           // long enough to cross the whole range
    reg                        rst_n;
    reg  signed [IN_WIDTH-1:0] err;
    wire [OUT_WIDTH-1:0]       out;
    dlf_pi #(.IN_WIDTH(IN_WIDTH), .OUT_WIDTH(OUT_WIDTH), .KP_SHIFT(KP_SHIFT), .KI_SHIFT(KI_SHIFT),
             .SIGNED_OUT(SIGNED_OUT), .USE_RESET(USE_RESET)) dut
        (.clk(clk), .rst_n(USE_RESET ? rst_n : 1'b1), .err(err), .out(out));

    integer k, seed, mode, e, integ_m, p, want, lo, hi, offs, got, saw_max, saw_min, trial;

    function integer clamp;
        input integer v;
        begin
            clamp = (v > hi) ? hi : (v < lo) ? lo : v;
        end
    endfunction

    initial begin
        fin = 0; rst_n = 0; err = 0; seed = IN_WIDTH + 10 * OUT_WIDTH + USE_RESET;
        hi = (1 << (AW - 1)) - 1;
        lo = -(1 << (AW - 1));
        offs = SIGNED_OUT ? 0 : (1 << (OUT_WIDTH - 1));
        repeat (3) @(negedge clk);
        rst_n = 1;
        integ_m = 0;
        if (USE_RESET && out !== offs[OUT_WIDTH-1:0]) begin
            $display("FAIL dlf_pi: out after reset is %0d, expected %0d", out, offs); $finish(0);
        end
        saw_max = 0; saw_min = 0;
        for (trial = 0; trial < (USE_RESET ? 1 : 5); trial = trial + 1) begin
            if (!USE_RESET) begin
                // any integrator value is a legal start; the model starts from the same value
                dut.integ = $random(seed);
                dut.out   = $random(seed);
                integ_m   = $signed(dut.integ);
            end
            for (k = 0; k < 4 * PL; k = k + 1) begin
                // four phases: random, pushed up to the top limit, small random, pushed down
                mode = k / PL;
                case (mode)
                    0: e = $random(seed);
                    1: e = (1 << (IN_WIDTH - 1)) - 1 - ((k % 7) == 0);            // near +max
                    2: e = ({$random(seed)} % 3) - 1;
                    default: e = -(1 << (IN_WIDTH - 1)) + ((k % 7) == 0);         // near -max
                endcase
                err = e;
                e = err;                                   // wrapped to IN_WIDTH, sign extended
                // model: out uses the integrator before this sample
                p = clamp(integ_m + e * (1 << (KI_SHIFT - KP_SHIFT)));
                want = (p >>> KI_SHIFT) + offs;
                integ_m = clamp(integ_m + e);
                @(negedge clk);
                if (SIGNED_OUT) got = $signed(out); else got = out;
                if (got !== want) begin
                    $display("FAIL dlf_pi: IN=%0d OUT=%0d KP=%0d KI=%0d SIGNED=%0d USE_RESET=%0d out=%0d expected %0d at cycle %0d",
                             IN_WIDTH, OUT_WIDTH, KP_SHIFT, KI_SHIFT, SIGNED_OUT, USE_RESET, got, want, k);
                    $finish(0);
                end
                if (out === (SIGNED_OUT ? {1'b0, {(OUT_WIDTH-1){1'b1}}} : {OUT_WIDTH{1'b1}})) saw_max = 1;
                if (out === (SIGNED_OUT ? {1'b1, {(OUT_WIDTH-1){1'b0}}} : {OUT_WIDTH{1'b0}})) saw_min = 1;
            end
        end
        if (!saw_max || !saw_min) begin
            $display("FAIL dlf_pi: test did not reach both saturation limits (max %0d, min %0d)", saw_max, saw_min);
            $finish(0);
        end
        fin = 1;
    end
endmodule

module tb_dlf_pi;
    reg clk = 0;
    always #5 clk = ~clk;
    wire [4:0] fin;
    chk_dlf #(.USE_RESET(1)) c0 (clk, fin[0]);                                                  // defaults
    chk_dlf #(.USE_RESET(0)) c1 (clk, fin[1]);
    chk_dlf #(.IN_WIDTH(6), .OUT_WIDTH(8), .KP_SHIFT(2), .KI_SHIFT(7), .SIGNED_OUT(1), .USE_RESET(1)) c2 (clk, fin[2]);
    chk_dlf #(.IN_WIDTH(2), .OUT_WIDTH(6), .KP_SHIFT(0), .KI_SHIFT(0), .SIGNED_OUT(0), .USE_RESET(0)) c3 (clk, fin[3]);
    chk_dlf #(.IN_WIDTH(8), .OUT_WIDTH(5), .KP_SHIFT(1), .KI_SHIFT(3), .SIGNED_OUT(0), .USE_RESET(0)) c4 (clk, fin[4]);
    initial begin
        wait (&fin);
        $display("PASS dlf_pi");
        $finish(0);
    end
    initial begin
        #50000000;
        $display("FAIL dlf_pi: timeout");
        $finish(0);
    end
endmodule
