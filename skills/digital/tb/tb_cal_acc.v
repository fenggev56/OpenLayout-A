// Self-checking testbench for cal_acc. Prints "PASS cal_acc" or "FAIL cal_acc: <reason>".
`timescale 1ns/1ps

module chk_cal #(parameter IN_WIDTH = 2, TRIM_BITS = 6, LOG2N = 6, DEADBAND = 0, INVERT = 0, USE_RESET = 1)
                (input wire clk, output reg fin);
    localparam NW   = 1 << LOG2N;
    localparam TMAX = (1 << TRIM_BITS) - 1;
    reg                        rst_n, en;
    reg  signed [IN_WIDTH-1:0] err;
    wire [TRIM_BITS-1:0]       trim;
    cal_acc #(.IN_WIDTH(IN_WIDTH), .TRIM_BITS(TRIM_BITS), .LOG2N(LOG2N), .DEADBAND(DEADBAND),
              .INVERT(INVERT), .USE_RESET(USE_RESET)) dut
        (.clk(clk), .rst_n(USE_RESET ? rst_n : 1'b1), .en(en), .err(err), .trim(trim));

    integer k, seed, sum_m, cnt_m, trim_m, e, w, goal, plant, trial, bias, held, steps;

    task randomize_state;
        begin
            dut.acc = $random(seed); dut.cnt = $random(seed); dut.trim = $random(seed);
        end
    endtask

    // closed loop: the "circuit" has an error with the sign of (trim - goal), seen through a
    // noisy comparator; the loop must bring trim to goal and keep it within one step
    task closed_loop;
        input integer g;
        input integer windows;
        begin
            goal = g;
            en = 1;
            for (w = 0; w < windows; w = w + 1)
                for (k = 0; k < NW; k = k + 1) begin
                    plant = (trim > goal) ? 1 : (trim < goal) ? -1 : 0;
                    if (INVERT) plant = -plant;
                    // at the goal: a balanced +1 / -1 sequence (sum exactly 0 over a window)
                    if (plant == 0) e = (k & 1) ? 1 : -1;
                    else            e = (({$random(seed)} % 8) == 0) ? -plant : plant;   // mostly the true sign
                    err = e;
                    @(negedge clk);
                end
        end
    endtask

    initial begin
        fin = 0; rst_n = 0; en = 0; err = 0; seed = TRIM_BITS * 17 + LOG2N + INVERT;
        repeat (3) @(negedge clk);
        rst_n = 1;
        if (USE_RESET && trim !== (1 << (TRIM_BITS - 1))) begin
            $display("FAIL cal_acc: trim after reset is %0d, expected mid code", trim); $finish(0);
        end

        // 1. closed loop from the start state (random without reset)
        for (trial = 0; trial < 6; trial = trial + 1) begin
            if (!USE_RESET) begin @(negedge clk); randomize_state; end
            goal = (trial == 0) ? 3 : (trial == 1) ? TMAX - 2 : ({$random(seed)} % (TMAX + 1));
            // worst case without noise: the whole range plus the first, short window. With
            // the noisy comparator a short window sometimes sums to 0, so allow four times that.
            closed_loop(goal, 4 * (TMAX + 2) + 8);
            repeat (4) begin
                closed_loop(goal, 1);
                if (trim !== goal) begin
                    $display("FAIL cal_acc: TRIM_BITS=%0d LOG2N=%0d INVERT=%0d USE_RESET=%0d loop settled at %0d, goal %0d",
                             TRIM_BITS, LOG2N, INVERT, USE_RESET, trim, goal);
                    $finish(0);
                end
            end
        end

        // 2. open loop against a model: random err and en, including the limits
        @(negedge clk);
        en = 0; err = 0;
        if (USE_RESET) begin rst_n = 0; @(negedge clk); rst_n = 1; end
        else randomize_state;
        sum_m = $signed(dut.acc); cnt_m = dut.cnt; trim_m = dut.trim;      // every state is a legal start
        steps = 0;
        for (k = 0; k < 60000; k = k + 1) begin
            if (k % 6000 == 0) bias = ({$random(seed)} % 5) - 2;
            e = $random(seed);
            if (bias >= 1)  e = (1 << (IN_WIDTH - 1)) - 1 - (({$random(seed)} % 4) == 0);
            if (bias <= -1) e = -(1 << (IN_WIDTH - 1)) + (({$random(seed)} % 4) == 0);
            err = e; e = err;
            en = (({$random(seed)} % 5) != 0);
            if (en) begin
                sum_m = sum_m + e;
                if (cnt_m == NW - 1) begin
                    if (sum_m > DEADBAND)       begin if (INVERT) begin if (trim_m < TMAX) trim_m = trim_m + 1; end
                                                      else        begin if (trim_m > 0)    trim_m = trim_m - 1; end end
                    else if (sum_m < -DEADBAND) begin if (INVERT) begin if (trim_m > 0)    trim_m = trim_m - 1; end
                                                      else        begin if (trim_m < TMAX) trim_m = trim_m + 1; end end
                    sum_m = 0; cnt_m = 0; steps = steps + 1;
                end else cnt_m = cnt_m + 1;
            end
            held = trim;
            @(negedge clk);
            if (trim !== trim_m) begin
                $display("FAIL cal_acc: IN_WIDTH=%0d TRIM_BITS=%0d LOG2N=%0d DEADBAND=%0d INVERT=%0d USE_RESET=%0d trim=%0d, model %0d (cycle %0d)",
                         IN_WIDTH, TRIM_BITS, LOG2N, DEADBAND, INVERT, USE_RESET, trim, trim_m, k);
                $finish(0);
            end
            if (!en && trim !== held) begin $display("FAIL cal_acc: trim changed with en = 0"); $finish(0); end
        end
        fin = 1;
    end
endmodule

module tb_cal_acc;
    reg clk = 0;
    always #5 clk = ~clk;
    wire [4:0] fin;
    chk_cal #(.USE_RESET(1)) c0 (clk, fin[0]);                                                            // defaults
    chk_cal #(.USE_RESET(0)) c1 (clk, fin[1]);
    chk_cal #(.IN_WIDTH(2), .TRIM_BITS(4), .LOG2N(3), .DEADBAND(0), .INVERT(1), .USE_RESET(0)) c2 (clk, fin[2]);
    chk_cal #(.IN_WIDTH(5), .TRIM_BITS(5), .LOG2N(4), .DEADBAND(9), .INVERT(0), .USE_RESET(1)) c3 (clk, fin[3]);
    chk_cal #(.IN_WIDTH(3), .TRIM_BITS(3), .LOG2N(1), .DEADBAND(1), .INVERT(1), .USE_RESET(0)) c4 (clk, fin[4]);
    initial begin
        wait (&fin);
        $display("PASS cal_acc");
        $finish(0);
    end
    initial begin
        #200000000;
        $display("FAIL cal_acc: timeout");
        $finish(0);
    end
endmodule
