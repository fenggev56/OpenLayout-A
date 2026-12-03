// Self-checking testbench for cic_decim. Prints "PASS cic_decim" or "FAIL cic_decim: <reason>".
// Reference: the filter written directly as a FIR (ORDER boxcars of length RATE convolved).
`timescale 1ns/1ps

module chk_cic #(parameter ORDER = 3, RATE = 16, IN_WIDTH = 1, SIGNED_IN = 0, USE_RESET = 1)
                (input wire clk, output reg fin);
    localparam NC   = 6000;                                 // clock edges per run
    localparam HLEN = ORDER * (RATE - 1) + 1;
    reg                 rst_n;
    reg  [IN_WIDTH-1:0] in;
    wire [IN_WIDTH+ORDER*$clog2(RATE)-1:0] out;
    wire                valid;
    cic_decim #(.ORDER(ORDER), .RATE(RATE), .IN_WIDTH(IN_WIDTH), .SIGNED_IN(SIGNED_IN), .USE_RESET(USE_RESET)) dut
        (.clk(clk), .rst_n(USE_RESET ? rst_n : 1'b1), .in(in), .out(out), .valid(valid));
    localparam W = IN_WIDTH + ORDER * $clog2(RATE);

    integer h  [0:HLEN-1];
    integer h2 [0:HLEN-1];
    integer xh [0:NC+2];                                    // input taken at edge k (0 before the run)
    integer k, j, o, i, seed, words, since, want, mode, trial, checked, mask;
    reg [W-1:0] prev_out;

    task run;
        begin
            words = 0; since = -1; checked = 0;
            for (k = 0; k <= NC; k = k + 1) xh[k] = 0;
            for (k = 1; k <= NC; k = k + 1) begin
                if (k % 700 == 1) mode = {$random(seed)} % 4;
                case (mode)
                    0: in = $random(seed);
                    1: in = SIGNED_IN ? {1'b0, {(IN_WIDTH-1){1'b1}}} : {IN_WIDTH{1'b1}};   // largest
                    2: in = SIGNED_IN ? {1'b1, {(IN_WIDTH-1){1'b0}}} : {IN_WIDTH{1'b0}};   // smallest
                    default: in = $random(seed);
                endcase
                if (SIGNED_IN) xh[k] = $signed(in); else xh[k] = in;
                @(negedge clk);                             // edge k has passed
                if (valid === 1'b1) begin
                    words = words + 1;
                    if (since >= 0 && since != RATE - 1) begin
                        $display("FAIL cic_decim: RATE=%0d valid period is %0d cycles", RATE, since + 1); $finish(0);
                    end
                    since = 0;
                    // newest input in this word: edge k - ORDER
                    want = 0;
                    for (j = 0; j < HLEN; j = j + 1)
                        if (k - ORDER - j >= 1) want = want + h[j] * xh[k - ORDER - j];
                    // with reset the history before the run is zero; without reset the word is
                    // promised from the (ORDER+1)-th on
                    if (USE_RESET || words >= ORDER + 1) begin
                        if (!USE_RESET && (k - ORDER - (HLEN - 1) < 1)) begin
                            $display("FAIL cic_decim: testbench: word %0d needs inputs from before the start", words); $finish(0);
                        end
                        if (out !== (want & mask)) begin
                            $display("FAIL cic_decim: ORDER=%0d RATE=%0d IN_WIDTH=%0d SIGNED_IN=%0d USE_RESET=%0d word %0d: out=%0d expected %0d",
                                     ORDER, RATE, IN_WIDTH, SIGNED_IN, USE_RESET, words, out, want & mask);
                            $finish(0);
                        end
                        checked = checked + 1;
                    end
                end else begin
                    if (since >= 0) since = since + 1;
                    if (since > RATE) begin $display("FAIL cic_decim: valid stopped"); $finish(0); end
                    if (words > 0 && out !== prev_out) begin
                        $display("FAIL cic_decim: out changed without valid"); $finish(0);
                    end
                end
                prev_out = out;
            end
            if (checked < NC / RATE - ORDER - 2) begin
                $display("FAIL cic_decim: only %0d words checked", checked); $finish(0);
            end
        end
    endtask

    initial begin
        fin = 0; rst_n = 0; in = 0; seed = ORDER * 13 + RATE;
        mask = (W >= 32) ? -1 : ((1 << W) - 1);
        // impulse response
        for (j = 0; j < HLEN; j = j + 1) h[j] = (j == 0);
        for (o = 0; o < ORDER; o = o + 1) begin
            for (j = 0; j < HLEN; j = j + 1) begin
                h2[j] = 0;
                for (i = 0; i < RATE; i = i + 1)
                    if (j - i >= 0) h2[j] = h2[j] + h[j - i];
            end
            for (j = 0; j < HLEN; j = j + 1) h[j] = h2[j];
        end
        repeat (3) @(negedge clk);
        rst_n = 1;
        if (USE_RESET) run;
        else
            for (trial = 0; trial < 6; trial = trial + 1) begin
                @(negedge clk);
                for (i = 0; i < W * ORDER; i = i + 1) begin
                    dut.integ[i] = $random(seed);
                    dut.dly[i]   = $random(seed);
                end
                dut.cnt = $random(seed); dut.out = $random(seed); dut.valid = $random(seed);
                run;
            end
        fin = 1;
    end
endmodule

module tb_cic_decim;
    reg clk = 0;
    always #5 clk = ~clk;
    wire [5:0] fin;
    chk_cic #(.ORDER(3), .RATE(16), .IN_WIDTH(1), .SIGNED_IN(0), .USE_RESET(1)) c0 (clk, fin[0]);   // defaults
    chk_cic #(.ORDER(3), .RATE(16), .IN_WIDTH(1), .SIGNED_IN(0), .USE_RESET(0)) c1 (clk, fin[1]);
    chk_cic #(.ORDER(4), .RATE(10), .IN_WIDTH(4), .SIGNED_IN(1), .USE_RESET(1)) c2 (clk, fin[2]);
    chk_cic #(.ORDER(4), .RATE(10), .IN_WIDTH(4), .SIGNED_IN(1), .USE_RESET(0)) c3 (clk, fin[3]);
    chk_cic #(.ORDER(2), .RATE(5),  .IN_WIDTH(3), .SIGNED_IN(0), .USE_RESET(0)) c4 (clk, fin[4]);
    chk_cic #(.ORDER(1), .RATE(2),  .IN_WIDTH(2), .SIGNED_IN(1), .USE_RESET(0)) c5 (clk, fin[5]);
    initial begin
        wait (&fin);
        $display("PASS cic_decim");
        $finish(0);
    end
    initial begin
        #500000000;
        $display("FAIL cic_decim: timeout");
        $finish(0);
    end
endmodule
