// Self-checking testbench for afc_cal. Prints "PASS afc_cal" or "FAIL afc_cal: <reason>".
// The clock of the block is a model of the divided VCO: its frequency depends on the band code.
`timescale 1ns/1ps

module chk_afc #(parameter BAND_BITS = 4, COUNT_BITS = 8, WIN_LOG2 = 3, TARGET = 0,
                 BAND_UP_FASTER = 1, USE_RESET = 1, BASE = 100, STEP = 6, ID = 0)
                (input wire ref, output reg fin);
    localparam NB   = 1 << BAND_BITS;
    localparam real WINDOW = 1000.0 * (1 << WIN_LOG2);       // ns, reference period 1000 ns
    localparam STEP_REFS = (1 << WIN_LOG2) + 1;              // reference periods per search step

    reg                   rst_n, start;
    reg  [COUNT_BITS-1:0] target;
    wire [BAND_BITS-1:0]  band;
    wire                  done;
    reg                   clk;
    real                  half;
    integer               count;                             // clk cycles per window for this band

    // VCO model: count cycles per window = BASE + STEP * band (or falling with band)
    always @(band) begin
        if (^band === 1'bx) count = BASE;
        else count = BAND_UP_FASTER ? (BASE + STEP * band) : (BASE + STEP * (NB - 1 - band));
        half = WINDOW / (2.0 * count);
    end
    initial begin clk = 0; half = WINDOW / (2.0 * BASE); #(0.37 * ID + 1.0); forever #(half) clk = ~clk; end

    afc_cal #(.BAND_BITS(BAND_BITS), .COUNT_BITS(COUNT_BITS), .WIN_LOG2(WIN_LOG2), .TARGET(TARGET),
              .BAND_UP_FASTER(BAND_UP_FASTER), .USE_RESET(USE_RESET)) dut
        (.clk(clk), .rst_n(USE_RESET ? rst_n : 1'b1), .start(start), .ref(ref),
         .target(target), .band(band), .done(done));

    integer k, expect, seed, guard, tgt, held;

    task randomize_state;
        begin
            dut.rs = $random(seed); dut.win = $random(seed); dut.cnt = $random(seed);
            dut.band = $random(seed); dut.bsel = $random(seed); dut.done = $random(seed);
        end
    endtask

    // wait until done, at most the promised BAND_BITS steps (plus synchronizer slack)
    task wait_done;
        begin
            guard = 0;
            while (done !== 1'b1) begin
                @(posedge ref);
                guard = guard + 1;
                if (guard > BAND_BITS * STEP_REFS + 3) begin
                    $display("FAIL afc_cal: id %0d search not finished after %0d reference periods", ID, guard);
                    $finish(0);
                end
            end
        end
    endtask

    task check_band;
        input integer want;
        begin
            if (band !== want) begin
                $display("FAIL afc_cal: id %0d target %0d gives band %0d, expected %0d", ID, tgt, band, want);
                $finish(0);
            end
            // band and done must hold
            held = band;
            repeat (3 * STEP_REFS) @(posedge ref);
            if (band !== held || done !== 1'b1) begin
                $display("FAIL afc_cal: id %0d band or done changed after the search", ID); $finish(0);
            end
        end
    endtask

    initial begin
        fin = 0; rst_n = 0; start = 0; target = 0; seed = 11 + ID;
        if (!USE_RESET) begin #3; randomize_state; end
        #2800;                                   // reset ends while ref is high: no false edge may be seen
        if (TARGET != 0) begin
            // fixed target, started by the reset alone
            tgt = TARGET;
            rst_n = 1;
            #100;
            wait_done;
            expect = BAND_UP_FASTER ? (TARGET - BASE) / STEP : NB - 1 - (TARGET - BASE + STEP - 1) / STEP;
            check_band(expect);
        end else begin
            rst_n = 1;
            if (!USE_RESET) begin
                // no start: from a random state the machine must still end (no calibrated code)
                #100;
                wait_done;
            end
            // every band as the right answer; the target lies half a step away from the two
            // neighbouring counts, the count error of one cycle cannot change the result
            for (k = 0; k < NB; k = k + 1) begin
                if (BAND_UP_FASTER) tgt = BASE + STEP * k + STEP / 2;                // largest code not above
                else                tgt = BASE + STEP * (NB - 1 - k) - STEP / 2;     // largest code still above
                @(negedge clk);
                target = tgt;
                if (!USE_RESET) randomize_state;
                start = 1;
                repeat (1 + (k % 5)) @(negedge clk);     // one-cycle pulse or a longer level
                if (band !== (1 << (BAND_BITS - 1)) || done !== 1'b0) begin
                    $display("FAIL afc_cal: id %0d start does not set the first search step", ID); $finish(0);
                end
                start = 0;
                #(100 + 37 * k);
                wait_done;
                check_band(k);
            end
            // start during a search restarts it
            @(negedge clk); target = BASE + STEP * 5 + STEP / 2; tgt = target; start = 1; @(negedge clk); start = 0;
            repeat (STEP_REFS + 2) @(posedge ref);
            @(negedge clk); target = BAND_UP_FASTER ? BASE + STEP * 10 + STEP / 2 : BASE + STEP * (NB - 1 - 10) - STEP / 2;
            tgt = target; start = 1; @(negedge clk); start = 0;
            #100;
            wait_done;
            check_band(10);
        end
        fin = 1;
    end
endmodule

module tb_afc_cal;
    reg ref = 0;
    always #500 ref = ~ref;                                  // 1 MHz reference
    wire [5:0] fin;
    chk_afc #(.ID(0)) c0 (ref, fin[0]);                                             // defaults
    chk_afc #(.USE_RESET(0), .ID(1)) c1 (ref, fin[1]);
    chk_afc #(.BAND_UP_FASTER(0), .ID(2)) c2 (ref, fin[2]);
    chk_afc #(.BAND_UP_FASTER(0), .USE_RESET(0), .ID(3)) c3 (ref, fin[3]);
    // fixed target, started by the reset alone. 145 lies just below the count of the first
    // search step (148), so a window that is cut short by a false reference edge is noticed.
    chk_afc #(.TARGET(145), .ID(4)) c4 (ref, fin[4]);
    chk_afc #(.BAND_BITS(5), .COUNT_BITS(10), .WIN_LOG2(2), .BASE(300), .STEP(8), .USE_RESET(0), .ID(5))
        c5 (ref, fin[5]);
    initial begin
        wait (&fin);
        $display("PASS afc_cal");
        $finish(0);
    end
    initial begin
        #200000000;
        $display("FAIL afc_cal: timeout");
        $finish(0);
    end
endmodule
