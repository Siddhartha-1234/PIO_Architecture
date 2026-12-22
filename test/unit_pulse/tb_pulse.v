// Self-checking bench for pulse_rx and pulse_tx. Compile with -DMHZ=48 or 60. All pulse lengths are given in ns by the
// bench itself (no use of the block's own counters), see run.sh.
`timescale 1ns/1ps
`default_nettype none
module tb_pulse;
    localparam real PER = 1000.0 / `MHZ;
    reg clk = 0, rst_n = 0, clear = 0, we = 0, rd = 0, armed = 0, abort = 0, freeze = 0, zero = 0, kick = 0;
    reg [15:0] addr = 0, data = 0, now = 0;
    reg [1:0]  ln = 0;
    always #(PER/2) clk = ~clk;
    always @(posedge clk) now <= now + 1;
    wire hr, ht, badr, badt, rsel, rpush, inv, busy, starved, qs0, qs1, qp0, qp1;
    wire [15:0] wr, wt, bar, bat, rdin;
    wire [1:0] own_rx, sym, own_tx, pu, pv, pod;
    wire [9:0] pp;
    wire [7:0] lost;
    reg  rfull = 0;
    pulse_rx rx (.clk(clk), .rst_n(rst_n), .clear(clear), .cfg_we(we), .cfg_rd(rd), .cfg_addr(addr), .cfg_data(data), .cfg_hit(hr), .cfg_word(wr),
        .bad(badr), .bad_at(bar), .live(armed), .armed(armed), .abort(abort), .freeze(freeze), .zero(zero), .now(now), .view({11'd0, ln}), .r_sel(rsel), .r_full(rfull),
        .r_push(rpush), .r_din(rdin), .own_rx(own_rx), .sym(sym), .invalid(inv), .lost(lost));
    // two send queues, filled by the bench
    reg [15:0] tq [0:31]; integer tw = 0, tr = 0;
    reg [15:0] uq [0:31]; integer uw = 0, ur = 0;
    pulse_tx tx (.clk(clk), .rst_n(rst_n), .clear(clear), .cfg_we(we), .cfg_addr(addr), .cfg_data(data), .cfg_hit(ht), .cfg_word(wt),
        .bad(badt), .bad_at(bat), .live(armed), .armed(armed), .abort(abort), .freeze(freeze), .zero(zero), .kick(kick),
        .q_sel0(qs0), .q_empty0(tw == tr), .q_data0(tq[tr & 31]), .q_pop0(qp0),
        .q_sel1(qs1), .q_empty1(uw == ur), .q_data1(uq[ur & 31]), .q_pop1(qp1),
        .own_tx(own_tx), .p_used(pu), .p_pin(pp), .p_val(pv), .p_od(pod), .busy(busy), .starved(starved));
    always @(posedge clk) begin if (qp0) tr <= tr + 1; if (qp1) ur <= ur + 1; end

    integer errs = 0, nr = 0, ninv = 0, nst = 0;
    integer nsym0 = 0, nsym1 = 0;
    reg [16:0] rq [0:63];
    always @(posedge clk) if (rst_n) begin
        if (rpush) begin rq[nr] <= {rsel, rdin}; nr <= nr + 1; end
        if (inv) ninv <= ninv + 1;
        if (starved) nst <= nst + 1;
        if (sym[0]) nsym0 <= nsym0 + 1;
        if (sym[1]) nsym1 <= nsym1 + 1;
    end
    // times of the edges at both outputs
    realtime ed0 [0:255], ed1 [0:255]; integer n0 = 0, n1 = 0;
    always @(pv[0]) if (armed) begin ed0[n0 & 255] = $realtime; n0 = n0 + 1; end
    always @(pv[1]) if (armed) begin ed1[n1 & 255] = $realtime; n1 = n1 + 1; end

    task chk(input [255:0] name, input integer got, input integer want);
        if (got !== want) begin errs = errs + 1; $display("FAIL %0s: got %0h, expected %0h", name, got, want); end
    endtask
    task near(input [255:0] name, input real got, input real want, input real tol);
        if (got < want - tol || got > want + tol) begin errs = errs + 1; $display("FAIL %0s: %0f ns, expected %0f", name, got, want); end
    endtask
    task w(input [15:0] a, input [15:0] d);
        begin @(negedge clk); addr = a; data = d; we = 1; @(negedge clk); we = 0; #0.1;
              chk("read back", hr ? wr : wt, d); chk("hit", hr ^ ht, 1); end
    endtask
    reg [15:0] rv;
    task r(input [15:0] a); begin @(negedge clk); addr = a; rd = 1; #0.1; rv = hr ? wr : wt; @(negedge clk); rd = 0; end endtask
    task fresh(input v0, input v1);
        begin
            armed = 0; repeat (3) @(negedge clk); clear = 1; @(negedge clk); clear = 0; ln = {v1, v0};
            @(negedge clk); nr = 0; ninv = 0; nst = 0; nsym0 = 0; nsym1 = 0; tw = 0; tr = 0; uw = 0; ur = 0;
        end
    endtask
    task arm; begin repeat (20) @(negedge clk); chk("settings accepted", {badr, badt}, 0);
        zero = 1; @(negedge clk); zero = 0; armed = 1; n0 = 0; n1 = 0; repeat (3) @(negedge clk); end endtask
    function [7:0] tk(input real ns, input integer p); tk = $rtoi(ns / (PER * (1 << p)) + 0.5); endfunction
    function [9:0] tt(input real ns, input integer p); tt = $rtoi(ns / (PER * (1 << p)) + 0.5); endfunction
    function [15:0] winf(input real lo, input real hi, input integer p); winf = {tk(hi, p), tk(lo, p)}; endfunction
    task pulse(input c, input v, input real ns); begin ln[c] = v; #(ns); end endtask

    integer i, k, p;
    reg [47:0] v;
    real t;
    initial begin
        #100 rst_n = 1; #100;
        // ---------------- WS2812B in: high time, 24 bits, highest bit first, 50 us pause
        fresh(0, 0);
        w(16'h0A00, 16'h7001); w(16'h0A01, 16'h1000 | $rtoi(50000 / PER)); w(16'h0A02, 24);
        w(16'h0A08, winf(200, 550, 0)); w(16'h0A09, winf(600, 1000, 0));
        arm; v = 48'hA5C30F_3C5AF1;
        for (i = 47; i >= 0; i = i - 1) begin pulse(0, 1, v[i] ? 800 : 400); pulse(0, 0, v[i] ? 450 : 850); end
        #60000;
        chk("ws rx words", nr, 4); chk("ws0", rq[0], 16'hA5C3); chk("ws1", rq[1], 16'h000F); chk("ws2", rq[2], 16'h3C5A); chk("ws3", rq[3], 16'h00F1);
        chk("ws inv", ninv, 0); chk("ws sym", nsym0, 48);
        // ---------------- a bad pulse is reported and restarts the frame
        nr = 0; pulse(0, 1, 400); pulse(0, 0, 850); pulse(0, 1, 2000); pulse(0, 0, 850);
        for (i = 23; i >= 0; i = i - 1) begin pulse(0, 1, v[i] ? 800 : 400); pulse(0, 0, 450); end
        #2000 chk("bad inv", ninv, 1); chk("bad words", nr, 2); chk("bad w0", rq[0], 16'h3C5A); chk("bad w1", rq[1], 16'h00F1);
        // ---------------- queue full: word lost and counted
        rfull = 1; for (i = 23; i >= 0; i = i - 1) begin pulse(0, 1, 400); pulse(0, 0, 450); end rfull = 0; #1000;
        chk("full lost", lost, 2);

        // ---------------- SIRC on channel 1: active low receiver, low time, leader, 12 bits, the pause ends the frame
        fresh(1, 1); p = 10;
        w(16'h0A04, 16'hD013 | (p << 8)); w(16'h0A05, 16'h3000 | $rtoi(5.0e6 / (PER * 1024))); w(16'h0A06, 0);
        w(16'h0A08, winf(400e3, 800e3, p)); w(16'h0A09, winf(1000e3, 1500e3, p)); w(16'h0A0A, winf(2000e3, 2700e3, p));
        arm; v = 12'h9A5;
        pulse(1, 0, 600e3); pulse(1, 1, 600e3);            // before the leader: ignored
        pulse(1, 0, 2400e3); pulse(1, 1, 600e3);
        for (i = 0; i < 12; i = i + 1) begin pulse(1, 0, v[i] ? 1200e3 : 600e3); pulse(1, 1, 600e3); end
        #6.0e6;
        chk("sirc words", nr, 1); chk("sirc", rq[0], 17'h109A5); chk("sirc inv", ninv, 0); chk("sirc own", own_rx, 2);

        // ---------------- DHT22: 80 us leader, 40 bits, highest first
        fresh(1, 0); p = 5;
        w(16'h0A00, 16'h7001 | (p << 8)); w(16'h0A01, 16'hA000 | $rtoi(200e3 / (PER * 32))); w(16'h0A02, 40);
        w(16'h0A08, winf(20e3, 32e3, p)); w(16'h0A09, winf(60e3, 74.5e3, p)); w(16'h0A0A, winf(77e3, 84e3, p));
        arm; v = 40'h02_8C_01_5F_EE;
        pulse(0, 0, 1.0e6); pulse(0, 1, 30e3); pulse(0, 0, 80e3); pulse(0, 1, 80e3);
        for (i = 39; i >= 0; i = i - 1) begin pulse(0, 0, 50e3); pulse(0, 1, v[i] ? 70e3 : 26e3); end
        pulse(0, 0, 50e3); ln[0] = 1; #300e3;
        chk("dht words", nr, 5); for (i = 0; i < 5; i = i + 1) chk("dht byte", rq[i], (40'h028C015FEE >> (32 - 8*i)) & 40'hFF);

        // ---------------- SENT raw, 3 us ticks, falling to falling, sync 56 then nibbles 12+n; also in the capture FIFO
        fresh(1, 0); p = 2;
        w(16'h0A00, 16'h4007 | (p << 8)); w(16'h0A01, 16'h0FFF); w(16'h0A02, 64);
        arm;
        for (i = 0; i < 9; i = i + 1) begin
            k = (i == 0) ? 56 : (i == 8) ? 12 : 12 + ((i * 7) & 15);
            pulse(0, 0, 15e3); pulse(0, 1, k * 3000.0 - 15e3);
        end
        ln[0] = 0; #1000;
        chk("sent words", nr, 9);
        for (i = 0; i < 9; i = i + 1) begin
            k = (i == 0) ? 56 : (i == 8) ? 12 : 12 + ((i * 7) & 15);
            near("sent interval", rq[i][15:0] * PER * 4, k * 3000.0, PER * 5);
        end
        // nine captures, eight places: the old ones stay
        chk("cap lost", lost, 1); chk("cap inv", ninv, 1);
        r(16'h0A0D); chk("status", rv & 16'hFFCF, 16'h0148);
        for (i = 0; i < 8; i = i + 1) begin r(16'h0A0C); chk("cap entry", rv, {4'b1001, rq[i][11:0]}); end
        r(16'h0A0C); chk("cap empty", rv, 0);

        // ---------------- both channels end in the same clock; a limit as an error
        fresh(0, 0);
        w(16'h0A00, 16'h0001); w(16'h0A01, 200); w(16'h0A02, 64);
        w(16'h0A04, 16'h0018); w(16'h0A05, 100); w(16'h0A06, 64); w(16'h0A04, 16'h0019);
        arm;
        @(negedge clk) ln = 3; repeat (37) @(negedge clk); ln = 0; repeat (20) @(negedge clk);
        r(16'h0A0C); chk("both 0", rv, 16'h9025); r(16'h0A0C); chk("both 1", rv, 16'hD025);
        ln = 2; repeat (150) @(negedge clk); ln = 0; repeat (20) @(negedge clk);
        r(16'h0A0C); chk("the low time before", rv[15:12], 4'hF); r(16'h0A0C); chk("over limit", rv, {4'b1110, 12'd100}); r(16'h0A0C); chk("nothing more", rv, 0); chk("limit inv", ninv, 1);

        // ---------------- windows that overlap are refused
        armed = 0; w(16'h0A08, 16'h2010); w(16'h0A09, 16'h3020); w(16'h0A00, 16'h1001); repeat (20) @(negedge clk);
        chk("overlap", badr, 1); chk("overlap at", bar, 16'h0A08);
        w(16'h0A09, 16'h3021); repeat (20) @(negedge clk); chk("no overlap", badr, 0);
        w(16'h0A09, 16'h2130); repeat (20) @(negedge clk); chk("upside down", badr, 1);
        w(16'h0A09, 0); w(16'h0A00, 16'h4001); w(16'h0A04, 16'h4001); chk("same queue", badr, 1);

        // ---------------- WS2812B out, two channels at once, 3 words without a gap, 50 us reset
        fresh(0, 0);
        for (i = 0; i < 2; i = i + 1) begin
            w(16'h0B01 + 8*i, 16'h1800); w(16'h0B02 + 8*i, tt(400, 0)); w(16'h0B03 + 8*i, tt(850, 0)); w(16'h0B04 + 8*i, tt(800, 0)); w(16'h0B05 + 8*i, tt(450, 0));
            w(16'h0B00 + 8*i, 16'hF201 | (i << 10) | (i << 1));
        end
        arm; chk("own", own_tx, 3); chk("pins", pp, 10'h20);
        tq[0] = 16'hA5C3; tq[1] = 16'h0F3C; tq[2] = 16'h8001; uq[0] = 16'h1234; tw = 3; uw = 1;
        repeat (100) @(negedge clk); wait (!busy); @(negedge clk);
        chk("ws tx edges", n0, 96); chk("ws tx edges 1", n1, 32); chk("starved", nst, 2); chk("popped", tr, 3);
        v = 48'hA5C3_0F3C_8001;
        for (i = 0; i < 48; i = i + 1) begin
            near("ws T H", ed0[2*i+1] - ed0[2*i], v[47-i] ? tt(800, 0)*PER : tt(400, 0)*PER, 0.1);
            if (i < 47) near("ws T L", ed0[2*i+2] - ed0[2*i+1], v[47-i] ? tt(450, 0)*PER : tt(850, 0)*PER, 0.1);
        end
        t = ed0[95]; tq[3] = 16'hFFFF; tw = 4; #2000;
        if (ed0[96] - t < 50000) begin errs = errs + 1; $display("FAIL gap %f", ed0[96] - t); end
        // abort: idle level at once
        wait (pv[0]); @(negedge clk) abort = 1; @(negedge clk) abort = 0; chk("abort", pv[0], 0); chk("abort busy", busy, 0);

        // ---------------- NEC out with leader and stop burst on kick, looped into the receiver (mark = 1, spaces measured)
        fresh(0, 0); p = 9;
        w(16'h0B01, 16'h0130 | p); w(16'h0B02, tt(562.5e3, p)); w(16'h0B03, tt(562.5e3, p)); w(16'h0B04, tt(562.5e3, p)); w(16'h0B05, tt(1687.5e3, p));
        w(16'h0B06, {tk(4.5e6, p + 3), tk(9.0e6, p + 3)}); w(16'h0B00, 16'hF801);
        p = 11; w(16'h0A00, 16'h5003 | (p << 8)); w(16'h0A01, 16'h3000 | $rtoi(12e6 / (PER * 2048))); w(16'h0A02, 32);
        w(16'h0A08, winf(400e3, 800e3, p)); w(16'h0A09, winf(1400e3, 2000e3, p)); w(16'h0A0A, {8'd255, tk(4.0e6, p)}); w(16'h0A0B, 0);
        arm; tq[0] = 16'hFF00; tq[1] = 16'hE916; tw = 2; #50000 chk("waits for kick", n0, 0);
        @(negedge clk) kick = 1; @(negedge clk) kick = 0;
        while (n0 < 68) begin @(pv[0]); ln[0] = pv[0]; end
        near("nec leader", ed0[1] - ed0[0], 9.0e6, 0.05e6); near("nec space", ed0[2] - ed0[1], 4.5e6, 0.05e6);
        near("nec bit 0", ed0[4] - ed0[2], 1125e3, 15e3); near("nec bit 31", ed0[66] - ed0[64], 2250e3, 15e3); near("nec stop", ed0[67] - ed0[66], 562.5e3, 6e3);
        #20000 chk("nec words", nr, 2); chk("nec0", rq[0], 16'hFF00); chk("nec1", rq[1], 16'hE916); chk("nec inv", ninv, 0);

        // ---------------- DHT22 out: active low, open drain, idle high; freeze stands still
        fresh(1, 0); p = 4;
        w(16'h0B01, 16'h0130 | p); w(16'h0B02, tt(50e3, p)); w(16'h0B03, tt(26e3, p)); w(16'h0B04, tt(50e3, p)); w(16'h0B05, tt(70e3, p));
        w(16'h0B06, {tk(80e3, p + 3), tk(80e3, p + 3)}); w(16'h0B00, 16'h73C1);
        arm; chk("dht idle", pv[0], 1); chk("od", pod[0], 1);
        tq[0] = 16'h0002; tq[1] = 16'h008C; tw = 2; wait (n0 == 1); freeze = 1; #100000 chk("freeze", n0, 1); freeze = 0; wait (n0 == 3);
        near("dht leader", ed0[2] - ed0[1], 80e3, 3e3); wait (n0 == 36); #1;
        for (i = 0; i < 16; i = i + 1) begin
            v = 16'h028C;
            near("dht low", ed0[2*i+3] - ed0[2*i+2], 50e3, 500); near("dht high", ed0[2*i+4] - ed0[2*i+3], v[15-i] ? 70e3 : 26e3, 500);
        end
        near("dht stop", ed0[35] - ed0[34], 50e3, 500);
        if (errs == 0) $display("PASS all at %0d MHz", `MHZ); else $display("FAILED %0d checks at %0d MHz", errs, `MHZ);
        $finish;
    end
    initial begin #250e6 $display("FAIL timeout at %0t, n0=%0d", $time, n0); $finish; end
endmodule
