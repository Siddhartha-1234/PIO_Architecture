// par = 0, sel_ok = 1, quit = 0, sq_en = 1, flush = 0: every output of the new shifter equals the V3 shifter in every clock.
`timescale 1ns/1ps
module tb_equiv;
    reg clk = 0, rst_n = 0; always #5 clk = !clk;
    integer seed = 7, trial, k, errs = 0, words = 0, faults = 0;
    reg armed = 0, abort = 0, freeze = 0, ext = 0, lsb = 0, idle = 0, cpha = 0, rxd = 0, qe = 1, qf = 0, trig = 0;
    reg [1:0] role = 0; reg [4:0] width = 8; reg [15:0] half = 4, tog = 16; reg [7:0] ld = 2, ho = 2; reg [15:0] qd = 0; reg [7:0] rxp = 0;
    reg xs = 0, xl = 0, xt = 0, ph = 0; integer wt = 0;
    wire ts, tl, tt, te, td;
    wire start = ext ? xs : ts, el = ext ? xl : tl, et = ext ? xt : tt, la = !ext && te, dn = !ext && td;
    wire po, pn, uo, un; wire [15:0] dout_o, dout_n;
    wire ro, rn, no, nn, dro, drn, doo, don, fo, fn, xo, xn, bo, bn, disc;
    old_timer t (.clk(clk), .rst_n(rst_n), .armed(armed), .abort(abort), .ending(1'b0), .freeze(freeze), .mode(3'd1), .half(half), .toggles(tog),
        .lead(ld), .hold(ho), .trig(trig), .trig_lvl(1'b0), .ready(ro), .wait_word(no), .draining(dro), .now(32'd0), .cap_read(1'b0),
        .busy(), .start(ts), .e_lead(tl), .e_trail(tt), .e_last(te), .done(td), .sclk(), .sel(), .missed(), .stamp(), .cap_new(), .cap_lost());
    old_shifter o (.clk(clk), .rst_n(rst_n), .armed(armed), .abort(abort), .freeze(freeze), .role(role), .width(width), .ext(ext), .lsb(lsb), .idle_lvl(idle),
        .cpha(cpha), .start(start), .e_lead(el), .e_trail(et), .e_last(la), .t_done(dn), .rxd(rxd), .q_empty(qe), .q_data(qd), .q_pop(po), .q_full(qf),
        .q_push(uo), .q_din(dout_o), .ready(ro), .need(no), .draining(dro), .done(doo), .fault(fo), .txd(xo), .busy(bo));
    flex_shifter n (.clk(clk), .rst_n(rst_n), .armed(armed), .abort(abort), .freeze(freeze), .role(role), .width(width), .ext(ext), .lsb(lsb), .idle_lvl(idle),
        .cpha(cpha), .start(start), .e_lead(el), .e_trail(et), .e_last(la), .t_done(dn), .rxd(rxd), .q_empty(qe), .q_data(qd), .q_pop(pn), .q_full(qf),
        .q_push(un), .q_din(dout_n), .ready(rn), .need(nn), .draining(drn), .done(don), .fault(fn), .txd(xn), .busy(bn),
        .par(2'd0), .rxp(rxp), .sel_ok(1'b1), .quit(1'b0), .sq_en(1'b1), .flush(1'b0), .discarded(disc));
    always @(negedge clk) if (rst_n) begin      // inputs are stable here, compare the combinational outputs too
        if ({po, uo, ro, no, dro, doo, fo, xo, bo} !== {pn, un, rn, nn, drn, don, fn, xn, bn} || (uo && dout_o !== dout_n)) begin
            errs = errs + 1;
            if (errs < 6) $display("DIFF trial %0d role %0d ext %b w %0d lsb %b cpha %b: %b %b %h %h", trial, role, ext, width, lsb, cpha,
                {po, uo, ro, no, dro, doo, fo, xo, bo}, {pn, un, rn, nn, drn, don, fn, xn, bn}, dout_o, dout_n);
        end
        if (doo) words = words + 1;
        if (fo) faults = faults + 1;
    end
    initial begin
        repeat (3) @(posedge clk); rst_n <= 1;
        for (trial = 0; trial < 1500; trial = trial + 1) begin
            @(posedge clk); #1 armed = 0; abort = 0; freeze = 0; xs = 0; xl = 0; xt = 0; ph = 0; trig = 0;
            role = ($random(seed) & 1) ? 2'd1 : 2'd2; ext = $random(seed); lsb = $random(seed); idle = $random(seed); cpha = ext ? 1'b0 : $random(seed);
            width = 1 + ({$random(seed)} % 16); half = 1 + ({$random(seed)} % 5); tog = 2 * width * (1 + ({$random(seed)} % 4));
            if ({$random(seed)} % 8 == 0) tog = 1 + ({$random(seed)} % 60);
            ld = {$random(seed)} % 6; ho = {$random(seed)} % 6; wt = 5;
            repeat (2) @(posedge clk); #1 armed = 1;
            for (k = 0; k < 400; k = k + 1) begin
                @(posedge clk); #1
                rxd = $random(seed); rxp = $random(seed); qd = $random(seed);
                qe = ({$random(seed)} % 4 == 0); qf = ({$random(seed)} % 4 == 0);
                if (trial % 3 == 0) begin qe = ({$random(seed)} % 40 != 0); qf = qe; end
                trig = ({$random(seed)} % 6 == 0);
                freeze = (trial % 5 == 0) && ({$random(seed)} % 6 == 0);
                abort = ({$random(seed)} % 300 == 0);
                xs = 0; xl = 0; xt = 0;
                if (ext && !freeze) begin
                    if (wt > 0) wt = wt - 1;
                    else begin
                        wt = {$random(seed)} % 4;
                        if ({$random(seed)} % 60 == 0) begin xs = 1; ph = 0; end
                        else begin xl = !ph; xt = ph; ph = !ph; end
                    end
                end
            end
        end
        $display("equivalence with V3: %0d trials, %0d words, %0d faults, %0d differences: %s", trial, words, faults, errs, errs ? "FAIL" : "PASS");
        $finish;
    end
endmodule
