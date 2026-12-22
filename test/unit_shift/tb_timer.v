// New functions with the timer of the chip: parallel receive, a transmitter and a receiver switched off for a burst, flush, held.
`timescale 1ns/1ps
module tb_timer;
    reg clk = 0, rst_n = 0; always #5 clk = !clk;
    reg armed = 0, lsb = 0, cpha = 0, trig = 0, sqt = 1, sqr = 1, fl = 0, qfull = 0; reg [1:0] par = 0; reg [4:0] width = 8; reg [15:0] half = 2, tog = 16;
    wire ts, tl, tt, te, td, tb, sclk, rt, rr, nt, nr, dr, dt, ft, fr, held, txd, bt, br, pop, push; wire [15:0] din;
    reg [7:0] pins = 0, s1 = 0, s2 = 0; reg [15:0] tq[0:255], rq[0:255], w[0:7]; reg [7:0] wp = 0, rp = 0;
    old_timer t (.clk(clk), .rst_n(rst_n), .armed(armed), .abort(1'b0), .ending(1'b0), .freeze(1'b0), .mode(3'd1), .half(half), .toggles(tog),
        .lead(8'd2), .hold(8'd2), .trig(trig), .trig_lvl(1'b0), .ready(rt && rr), .wait_word(nt || nr), .draining(dr), .now(32'd0), .cap_read(1'b0),
        .busy(tb), .start(ts), .e_lead(tl), .e_trail(tt), .e_last(te), .done(td), .sclk(sclk), .sel(), .missed(), .stamp(), .cap_new(), .cap_lost());
    flex_shifter x (.clk(clk), .rst_n(rst_n), .armed(armed), .abort(1'b0), .freeze(1'b0), .role(2'd1), .width(width), .ext(1'b0), .lsb(1'b0), .idle_lvl(1'b1),
        .cpha(cpha), .start(ts), .e_lead(tl), .e_trail(tt), .e_last(te), .t_done(td), .rxd(1'b0), .q_empty(wp == rp), .q_data(tq[rp]), .q_pop(pop), .q_full(1'b0),
        .q_push(), .q_din(), .ready(rt), .need(nt), .draining(), .done(dt), .fault(ft), .txd(txd), .busy(bt), .held(held),
        .par(2'd0), .rxp(8'd0), .sel_ok(1'b0), .quit(1'b0), .sq_en(sqt), .flush(fl), .discarded());
    flex_shifter r (.clk(clk), .rst_n(rst_n), .armed(armed), .abort(1'b0), .freeze(1'b0), .role(2'd2), .width(width), .ext(1'b0), .lsb(lsb), .idle_lvl(1'b1),
        .cpha(cpha), .start(ts), .e_lead(tl), .e_trail(tt), .e_last(te), .t_done(td), .rxd(s2[0]), .q_empty(1'b1), .q_data(16'd0), .q_pop(), .q_full(qfull),
        .q_push(push), .q_din(din), .ready(rr), .need(nr), .draining(dr), .done(), .fault(fr), .txd(), .busy(br), .held(),
        .par(par), .rxp(s2), .sel_ok(1'b0), .quit(1'b0), .sq_en(sqr), .flush(1'b0), .discarded());
    integer seed = 21, errs = 0, n, k, i, tr, nrx = 0, nf = 0, nft = 0, edges = 0, low = 0, ns = 0, g, lost = 0; reg q = 0; reg [15:0] y, sent[0:7], a;
    // device: gives a group of bits for every clock pulse. CPHA 0: valid before the leading edge. It also samples the transmitter
    task grp(input integer e); begin
        k = e / (width / n); i = e % (width / n); y = (k < 8) ? w[k] : 0; y = lsb ? y >> (i*n) : y >> (width - n*(i+1)); pins = $random(seed);
        case (n) 1: pins[0] = y[0]; 2: pins[1:0] = y[1:0]; 4: pins[3:0] = y[3:0]; default: pins = y[7:0]; endcase end endtask
    always @(posedge clk) begin
        #1 s2 = s1; s1 = pins; q <= sclk;
        if (sclk && !q) begin if (cpha) grp(edges); if (!cpha) begin sent[ns / width] = {sent[ns / width][14:0], txd}; ns = ns + 1; end edges = edges + 1; end
        if (!sclk && q) begin if (!cpha) grp(edges); else begin sent[ns / width] = {sent[ns / width][14:0], txd}; ns = ns + 1; end end
        if (!txd) low = low + 1;
    end
    always @(posedge clk) begin if (pop) rp <= rp + 1; if (push) begin rq[nrx] = din; nrx = nrx + 1; end nf = nf + fr; nft = nft + ft; end
    task chk(input ok, input [8*30-1:0] s); if (!ok) begin errs = errs + 1; if (errs < 12) $display("FAIL %0s (trial %0d par %0d w %0d half %0d cpha %b)", s, tr, par, width, half, cpha); end endtask
    task tick(input integer c); begin repeat (c) @(posedge clk); #2; end endtask
    task burst(input integer words); integer to; begin edges = 0; ns = 0; low = 0; for (g = 0; g < 8; g = g + 1) begin w[g] = $random(seed); w[g] = w[g] & ((17'd1 << width) - 1); sent[g] = 0; end
        tog = 2 * words * (width / n); if (!cpha) grp(0); tick(4); trig = 1; tick(1); trig = 0; to = 0; tick(2); while ((tb || bt || br) && to < 5000) begin tick(1); to = to + 1; end
        chk(to < 5000 && edges == tog / 2, "burst ends"); tick(5); end endtask
    initial begin
        tick(3); rst_n = 1;
        for (tr = 0; tr < 400; tr = tr + 1) begin
            armed = 0; tick(3); par = $random(seed); n = 1 << par; width = n * (1 + ({$random(seed)} % (16 / n))); lsb = $random(seed); cpha = $random(seed);
            half = 4 + ({$random(seed)} % 4); wp = 0; rp = 0; nrx = 0; nf = 0; nft = 0; sqt = 0; sqr = 1; armed = 1; tick(3);
            // the transmitter is off: receive only
            chk(!held && rt && !nt, "off, empty");
            burst(3); chk(nrx == 3 && nf == 0 && low == 0, "receive only"); for (k = 0; k < 3; k = k + 1) chk(rq[k] === w[k], "word");
            // the receiver is off, the transmitter sends full words: only with par 0 the clocks fit both
            if (par == 0) begin
                a = $random(seed); a = a & ((17'd1 << width) - 1); tq[wp] = a; wp = wp + 1; tick(3); chk(held && rt, "off, holds a word");
                burst(1); chk(low == 0 && held && nrx == 4, "still off"); nrx = 0;
                sqt = 1; sqr = 0; burst(1); chk(sent[0] === a && nrx == 0 && !held, "send only");
                tq[wp] = ~a; wp = wp + 1; tick(3); chk(held, "holds"); fl = 1; tick(1); fl = 0; chk(!held && !rt, "flushed");
                tq[wp] = a ^ 1; tq[wp + 8'd1] = a; wp = wp + 2; sqr = 1; burst(2);
                chk(sent[0] === (a ^ 1) && sent[1] === a && nrx == 2 && rq[0] === w[0] && rq[1] === w[1] && nft == 0, "both, after a flush");
            end
        end
        // limit: one group per word, fastest clock, no place in the queue
        par = 3; n = 8; width = 8; lsb = 0; cpha = 0; sqt = 0; sqr = 1;
        for (tr = 1000; tr < 1004; tr = tr + 1) begin
            armed = 0; tick(3); half = 1 + (tr - 1000); nrx = 0; nf = 0; armed = 1; tick(3); qfull = 0;
            fork burst(6); begin wait (edges == 2); qfull = 1; repeat (60) @(posedge clk); qfull = 0; end join
            $display("one group per word, half %0d, queue full for a while: %0d of 6 words, %0d faults", half, nrx, nf);
            chk(nrx + nf == 6, "a lost word has a fault");
        end
        $display("with the timer: %0d errors: %s", errs, errs ? "FAIL" : "PASS"); $finish;
    end
endmodule
