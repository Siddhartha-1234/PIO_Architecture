// Bench for eth10 at 60 MHz: queues are q8 below, a copy of the plain V3 fifo.v; the line is written and read by run_eth.py (no loopback).
`timescale 1ps/1ps
`default_nettype none
module tb_eth;
    parameter LT = 20;
    reg clk = 0, rst_n = 0;
    always #8333 clk = ~clk;                      // 60.002 MHz
    reg cfg_we = 0, live = 0, zero = 0, kick = 0, abort = 0;
    reg [15:0] ca = 0, cd = 0;
    reg line = 0;
    reg s0 = 0, s1 = 0;
    always @(posedge clk) begin s0 <= line; s1 <= s0; end
    wire [12:0] raw = {9'h0A5, s1, 3'b010};       // input 3; its neighbours differ
    wire hit, bad, qs, qe, qpop, rs, rf, rpush, fe, er, bz, lk;
    wire [15:0] cw, ba, qd, rd, st, rq;
    wire [1:0] ot, orx, pu, pv, po; wire [9:0] pp;
    reg tpush = 0, rpop = 0; reg [15:0] td = 0; wire tfull, re;
    q8 ft(.clk(clk), .rst_n(rst_n), .clr(abort), .push(tpush), .din(td), .pop(qpop), .dout(qd), .empty(qe), .full(tfull));
    q8 fr(.clk(clk), .rst_n(rst_n), .clr(1'b0), .push(rpush), .din(rd), .pop(rpop), .dout(rq), .empty(re), .full(rf));
    eth10 #(.LT(LT)) dut(.clk(clk), .rst_n(rst_n), .clear(1'b0), .cfg_we(cfg_we), .cfg_addr(ca), .cfg_data(cd), .cfg_hit(hit), .cfg_word(cw),
        .bad(bad), .bad_at(ba), .live(live), .armed(live), .abort(abort), .freeze(1'b0), .zero(zero), .kick(kick), .q_sel(qs), .q_empty(qe), .q_data(qd),
        .q_pop(qpop), .r_sel(rs), .r_full(rf), .r_push(rpush), .r_din(rd), .own_tx(ot), .own_rx(orx), .p_used(pu), .p_pin(pp), .p_val(pv), .p_od(po),
        .raw(raw), .frame_end(fe), .err(er), .busy(bz), .link_ok(lk), .status(st));
    reg [8*200-1:0] dir;
    integer ftx, frx, fin, fed, r, cyc = 0, dly, rgap, s_a, s_b, mode, run, rc = 0, ab, kk, bn, bg, hs = 0; reg ws = 0, rs1 = 0;
    reg [63:0] et; reg [15:0] w; reg lv, lkq = 0;
    task wr(input [15:0] a, input [15:0] d); begin @(negedge clk); cfg_we = 1; ca = a; cd = d; @(negedge clk); cfg_we = 0; #1 if (!hit || cw !== d) $display("CFG FAIL %h", a); end endtask
    initial begin
        if (!$value$plusargs("dir=%s", dir)) dir = ".";
        if (!$value$plusargs("rgap=%d", rgap)) rgap = 2;
        if (!$value$plusargs("sa=%d", s_a)) s_a = -1;      // host does not read between these clocks
        if (!$value$plusargs("sb=%d", s_b)) s_b = -1;
        if (!$value$plusargs("mode=%h", mode)) mode = 3;
        if (!$value$plusargs("run=%d", run)) run = 1000;
        if (!$value$plusargs("ab=%d", ab)) ab = -1;        // abort in this clock
        if (!$value$plusargs("kk=%d", kk)) kk = -1;        // kick in this clock
        if (!$value$plusargs("bn=%d", bn)) bn = 0;         // host model: quad SPI at clk/8, bn words per transaction, 1C and 1D by turns
        if (!$value$plusargs("bg=%d", bg)) bg = 4;         // SCK periods between transactions
        ftx = $fopen({dir, "/line.txt"}, "w"); frx = $fopen({dir, "/rx.txt"}, "w");
        #100000 rst_n = 1;
        wr(16'h0E00, mode[15:0]); wr(16'h0E01, {2'b00, 4'd3, 5'd9, 5'd8});
        if (bad || pp !== {5'd9, 5'd8} || pu !== 2'b11 || ot !== 2'b01 || orx !== 2'b01) $display("CFG FAIL outputs");
        wr(16'h0E01, {2'b00, 4'd3, 5'd8, 5'd8}); if (!bad || ba !== 16'h0E01) $display("CFG FAIL bad"); wr(16'h0E01, {2'b00, 4'd3, 5'd9, 5'd8});
        @(negedge clk) live = 1; cyc = 0;
        fork
            begin : host_tx
                fin = $fopen({dir, "/tx.txt"}, "r");
                while ($fscanf(fin, "%h %d", w, dly) == 2) begin
                    repeat (dly) @(negedge clk);
                    while (tfull || (bn > 0 && !ws)) @(negedge clk);
                    td = w; tpush = 1; @(negedge clk); tpush = 0;
                end
            end
            begin : wire_rx
                fed = $fopen({dir, "/edges.txt"}, "r");
                while ($fscanf(fed, "%d %b", et, lv) == 2) begin
                    #(et) line = lv;                 // ps since the edge before
                end
            end
        join_none
        while (cyc < run) begin
            @(negedge clk);
            cyc = cyc + 1; rc = rc + 1; rpop = 0;
            if (bn > 0) begin                              // hs = clock in the pair of transactions; a word is there after its 4th SCK
                hs = (hs + 1 >= (33 + 8*bn + 2*bg)*8) ? 0 : hs + 1;
                ws  = (hs >= 20*8) && (hs <= (16 + 4*bn)*8) && (hs % 32 == 0);
                rs1 = (hs >= (37 + 4*bn + bg)*8) && (hs <= (33 + 8*bn + bg)*8) && ((hs - (33 + 4*bn + bg)*8) % 32 == 0);
            end
            abort = (cyc == ab); kick = (cyc == kk);
            $fwrite(ftx, "%0d", pv);
            if (fe) $fwrite(frx, "E %0d\n", cyc);
            if (er) $fwrite(frx, "X %0d\n", cyc);
            if (lk !== lkq) begin $fwrite(frx, "L%0d %0d\n", lk, cyc); lkq = lk; end
            if (!re && (bn > 0 ? rs1 : rc >= rgap) && !(cyc >= s_a && cyc < s_b)) begin rpop = 1; rc = 0; $fwrite(frx, "W %h\n", rq); end
        end
        $fwrite(frx, "S %h\n", st);
        $fclose(ftx); $fclose(frx); $finish;
    end
endmodule

module q8(input wire clk, rst_n, clr, push, pop, input wire [15:0] din, output wire [15:0] dout, output wire empty, full);
    reg [15:0] mem [0:7]; reg [3:0] wp, rp;
    always @(posedge clk or negedge rst_n)
        if (!rst_n) begin wp <= 0; rp <= 0; end
        else if (clr) begin wp <= 0; rp <= 0; end
        else begin
            if (push && !full) begin mem[wp[2:0]] <= din; wp <= wp + 4'd1; end
            if (pop && !empty) rp <= rp + 4'd1;
        end
    assign dout = mem[rp[2:0]]; assign empty = (wp == rp); assign full = (wp == {~rp[3], rp[2:0]});
endmodule
