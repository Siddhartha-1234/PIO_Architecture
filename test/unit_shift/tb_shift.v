// The new functions of flex_shifter with a foreign clock: parallel receive, select, sequencer enable, flush, discarded.
`timescale 1ns/1ps
module tb_shift;
    reg clk = 0, rst_n = 0; always #5 clk = !clk;
    reg armed = 0, abort = 0, freeze = 0, lsb = 0, xs = 0, xl = 0, xt = 0, rxd = 0, sel = 1, quit = 0, sq = 1, fl = 0, qf = 0;
    reg [1:0] role = 0, par = 0; reg [4:0] width = 16; reg [7:0] rxp = 0;
    reg [15:0] tq[0:255]; reg [7:0] wp = 0, rp = 0; reg [15:0] rq[0:255]; integer nr = 0, nf = 0, nd = 0, ndone = 0;
    wire pop, push, txd, busy, done, fault, disc, ready, need; wire [15:0] din;
    flex_shifter u (.clk(clk), .rst_n(rst_n), .armed(armed), .abort(abort), .freeze(freeze), .role(role), .width(width), .ext(1'b1), .lsb(lsb), .idle_lvl(1'b1),
        .cpha(1'b0), .start(xs), .e_lead(xl), .e_trail(xt), .e_last(1'b0), .t_done(1'b0), .rxd(rxd), .par(par), .rxp(rxp), .sel_ok(sel), .quit(quit),
        .sq_en(sq), .flush(fl), .q_empty(wp == rp), .q_data(tq[rp]), .q_pop(pop), .q_full(qf), .q_push(push), .q_din(din), .ready(ready), .need(need),
        .draining(), .done(done), .fault(fault), .discarded(disc), .txd(txd), .busy(busy));
    always @(posedge clk) begin
        if (pop) rp <= rp + 1;
        if (push) begin rq[nr] = din; nr = nr + 1; end
        nf = nf + fault; nd = nd + disc; ndone = ndone + done;
    end
    integer seed = 11, errs = 0, i, n, k, tr, want; reg [15:0] x, got, y;
    task chk(input ok, input [8*30-1:0] s); if (!ok) begin errs = errs + 1; $display("FAIL %0s (trial %0d, t %0t)", s, tr, $time); end endtask
    task tick(input integer c); begin repeat (c) @(posedge clk); #1; end endtask
    task pls(input integer w); begin if (w == 0) xs = 1; if (w == 1) xl = 1; if (w == 2) xt = 1; if (w == 3) quit = 1; if (w == 4) fl = 1; tick(1); {xs, xl, xt, quit, fl} = 0; end endtask
    task re(input [1:0] r); begin armed = 0; {sel, sq} = 2'b11; tick(3); wp = 0; rp = 0; nr = 0; nf = 0; nd = 0; ndone = 0; role = r; armed = 1; tick(3); end endtask
    task put(input [15:0] v); begin tq[wp] = v; wp = wp + 1; end endtask
    // the master reads c bits, the highest first
    task rd(input integer c); begin got = 0; for (k = 0; k < c; k = k + 1) begin tick(2); got = {got[14:0], txd}; pls(1); tick(2); pls(2); end tick(1); end endtask
    // the master sends word x in groups of n, only c groups
    task wrw(input integer c); begin for (k = 0; k < c; k = k + 1) begin
        y = lsb ? x >> (k*n) : x >> (width - n*(k+1)); rxp = $random(seed); rxd = y[0];
        if (n == 8) rxp = y[7:0]; else if (n == 4) rxp[3:0] = y[3:0]; else if (n == 2) rxp[1:0] = y[1:0]; else rxp[0] = !y[0];
        pls(1); rxp = $random(seed); pls(2); end tick(2); end endtask
    initial begin
        tr = 0; tick(3); rst_n = 1;
        // parallel and serial receive, whole words, partial words, clocks while deselected
        for (tr = 0; tr < 400; tr = tr + 1) begin
            par = $random(seed); lsb = $random(seed); n = 1 << par; width = n * (1 + ({$random(seed)} % (16 / n)));
            re(2); pls(0); want = 0;
            for (i = 0; i < 4; i = i + 1) begin
                x = $random(seed); x = x & ((17'd1 << width) - 1); wrw(width / n);
                chk(nr == i + 1 && rq[i] === x, "receive word");
            end
            chk(nf == 0 && ndone == 4, "receive flags");
            if (width > n) begin x = $random(seed); wrw(1 + ({$random(seed)} % (width / n - 1))); want = 1; end
            sel = 0; pls(3); tick(3); chk(nf == want && nr == 4 && !busy, "partial word");
            x = $random(seed); wrw(width / n + 1); chk(nr == 4 && nf == want, "clocks while deselected");
            sel = 1; pls(0); x = $random(seed); x = x & ((17'd1 << width) - 1); wrw(width / n); chk(nr == 5 && rq[4] === x, "word after deselect");
            pls(3); tick(2); chk(nf == want, "quit at a boundary");
        end
        // transmit
        par = 0; lsb = 0;
        for (tr = 0; tr < 200; tr = tr + 1) begin
            width = 2 + ({$random(seed)} % 15); x = $random(seed); y = $random(seed); x = x & ((17'd1 << width) - 1); y = y & ((17'd1 << width) - 1);
            re(1); put(x); put(y); put(16'h5555 >> (16 - width)); tick(3);
            pls(0); rd(width); chk(got === x, "send word 1"); sel = 0; pls(3); tick(2);
            chk(!busy && txd && nf == 0 && ndone == 1, "end of frame");
            for (i = 0; i < 5; i = i + 1) begin pls(1); pls(2); end
            tick(2); sel = 1; pls(0); rd(width); chk(got === y, "kept word in the next frame"); 
            rd(1); sel = 0; pls(3); tick(2); chk(nf == 1 && !busy, "partial send");   // third word cut
            // deselect after the last sample edge without a launch edge
            re(1); put(x); put(y); tick(3); pls(0); rd(width - 1); tick(2); pls(1); pls(3); tick(2); chk(nf == 0 && ndone == 1 && !busy, "end on a sample edge");
            pls(0); rd(width); chk(got === y, "next word");
            // disarm with two words held (kept and holding register): two pulses
            re(1); put(x); put(y); put(x); tick(3); pls(0); rd(width); pls(3); tick(2); armed = 0; tick(4); chk(nd == 2, "discarded 2");
            re(1); put(x); tick(3); abort = 1; tick(1); abort = 0; armed = 0; tick(3); chk(nd == 1, "discarded 1");
            re(1); tick(3); armed = 0; tick(3); chk(nd == 0, "discarded 0");
            // flush: nothing old comes out
            re(1); put(x); put(y); put(x); tick(3); pls(0); rd(width); if (tr & 1) begin pls(3); tick(1); end
            wp = rp; if (tr & 2) freeze = 1; pls(4); freeze = 0; put(~y & ((17'd1 << width) - 1)); tick(3); if (tr & 1) pls(0);
            if (!(tr & 2) || (tr & 1)) begin rd(width); chk(got === (~y & ((17'd1 << width) - 1)), "flush"); end
            // sequencer: enabled inside a frame, before the last trailing edge of the command
            re(1); sq = 0; tick(1); chk(ready && !need, "not enabled: ready"); put(x); put(y); tick(3); pls(0); chk(!busy, "not enabled");
            for (i = 0; i < 3; i = i + 1) begin pls(1); tick(1); pls(2); tick(1); end
            pls(1); tick(1); sq = 1; tick(2); pls(2); rd(width); chk(got === x && nf == 0, "enabled inside a frame");
            sq = 0; tick(3); chk(!busy && nf == 0 && txd, "enable goes away"); pls(1); pls(2); sq = 1; tick(3); rd(width); chk(got === y, "enabled again");
        end
        // receive: flush drops a held word
        width = 8; re(2); qf = 1; pls(0); n = 1; x = 16'h00A5; wrw(8); chk(busy && nr == 0, "held"); pls(4); qf = 0; tick(3); chk(nr == 0 && !busy, "flush receive");
        $display("new shifter functions: %0d errors: %s", errs, errs ? "FAIL" : "PASS"); $finish;
    end
endmodule
