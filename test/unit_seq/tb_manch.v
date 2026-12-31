// Self-checking bench of manch.v: sender against levels sampled here, receiver against levels made here, and both together.
`timescale 1ns/1ps
`default_nettype none
module tb_manch;
    reg clk = 0; always #5 clk = ~clk;
    reg rst_n = 0, clear = 0, live = 0, abort = 0, freeze = 0, kick = 0; reg [1:0] we = 0;
    reg [15:0] cfg_addr = 0, cfg_data = 0;
    reg line = 0, loop = 0, r_full = 0;
    integer errors = 0, checks = 0;
    // sender / half duplex unit a, receiver b
    reg [15:0] txq [0:255]; reg [7:0] tw = 0, trd = 0;
    wire [15:0] cw_a, cw_b; wire pop, pa, oda, pu, pub, fe_a, fe_b, er_a, er_b, bz_a, bz_b, push_a, push_b, pb;
    wire [15:0] da, db; reg [15:0] rx [0:255]; reg [7:0] rw = 0; reg [15:0] rxa [0:255]; reg [7:0] raw = 0;
    integer nfe_a = 0, ner_a = 0, nfe_b = 0, ner_b = 0;
    wire wire_v = loop ? pa : line;
    wire bad_a, bad_b;
    reg echo = 0; reg [2:0] seen = 0; always @(posedge clk) seen <= {seen[1:0], line & pa};     // open-drain wire, three clocks late
    manch a (.clk(clk), .crc_enable(1'b0), .crc_length(16'd0), .crc_result(32'd0), .crc_feed(), .crc_bit(), .inv_used(), .inv_val(), .inv_pin(), .rst_n(rst_n), .clear(clear), .cfg_we(we[0]), .cfg_addr(cfg_addr), .cfg_data(cfg_data), .cfg_hit(), .cfg_word(cw_a), .bad(bad_a), .bad_at(),
        .live(live), .armed(live), .abort(abort), .freeze(freeze), .zero(1'b0), .q_sel(), .q_empty(tw == trd), .q_data(txq[trd]), .q_pop(pop), .r_sel(), .r_full(1'b0),
        .r_push(push_a), .r_din(da), .own_tx(), .own_rx(), .p_used(pu), .p_pin(), .p_val(pa), .p_od(oda), .view({12'd0, echo ? seen[2] : wire_v}), .kick(kick),
        .frame_end(fe_a), .err(er_a), .busy(bz_a));
    manch b (.clk(clk), .crc_enable(1'b0), .crc_length(16'd0), .crc_result(32'd0), .crc_feed(), .crc_bit(), .inv_used(), .inv_val(), .inv_pin(), .rst_n(rst_n), .clear(clear), .cfg_we(we[1]), .cfg_addr(cfg_addr), .cfg_data(cfg_data), .cfg_hit(), .cfg_word(cw_b), .bad(bad_b), .bad_at(),
        .live(live), .armed(live), .abort(abort), .freeze(freeze), .zero(1'b0), .q_sel(), .q_empty(1'b1), .q_data(16'd0), .q_pop(), .r_sel(), .r_full(r_full),
        .r_push(push_b), .r_din(db), .own_tx(), .own_rx(), .p_used(pub), .p_pin(), .p_val(pb), .p_od(), .view({12'd0, wire_v}), .kick(1'b0),
        .frame_end(fe_b), .err(er_b), .busy(bz_b));
    always @(posedge clk) begin
        if (pop) trd <= trd + 1;
        if (push_b) begin rx[rw] = db; rw = rw + 1; end
        if (push_a) begin rxa[raw] = da; raw = raw + 1; end
        if (fe_a) nfe_a = nfe_a + 1; if (er_a) ner_a = ner_a + 1; if (fe_b) nfe_b = nfe_b + 1; if (er_b) ner_b = ner_b + 1;
    end
    task chk(input [255:0] what, input [63:0] got, input [63:0] want);
        begin checks = checks + 1; if (got !== want) begin errors = errors + 1; $display("FAIL %0s at %0t: %h, want %h", what, $time, got, want); end end
    endtask
    task step; begin @(posedge clk); #1; end endtask
    task wr(input [1:0] u, input [15:0] ad, input [15:0] v); begin we = u; cfg_addr = ad; cfg_data = v; step; we = 0; end endtask
    integer H, jit, i, j, k, w, idle_l, conv, seed = 5;
    reg [63:0] v; reg [15:0] m;
    task hold(input lv, input integer n); begin line = lv; repeat (n) step; end endtask
    // n bits, most significant first, the first half may be shorter or longer than half a bit
    task send_bits(input [63:0] b, input integer n);
        integer q, d1; begin
            for (q = n - 1; q >= 0; q = q - 1) begin
                d1 = (jit == 0) ? 0 : ($random(seed) % (jit + 1));
                hold(conv ? !b[q] : b[q], H + d1); hold(conv ? b[q] : !b[q], H - d1);
            end
            line = idle_l;
        end
    endtask
    task fresh; begin live = 0; step; rw = 0; raw = 0; nfe_a = 0; ner_a = 0; nfe_b = 0; ner_b = 0; tw = 0; trd = 0; line = idle_l; step; end endtask
    reg [15:0] c;
    initial begin
        step; rst_n = 1; step;
        // RC5: 14 bits, 1 = low to high, idle low, first edge in the middle of the first (start) bit, half bit 889 us at 1 MHz
        H = 889; conv = 1; idle_l = 0; jit = 100; fresh;
        wr(2, 16'h0D01, 889); wr(2, 16'h0D02, {8'd14, 4'd1, 4'd13}); wr(2, 16'h0D03, 0); wr(2, 16'h0D00, 16'h0109); live = 1; repeat (100) step;
        chk("bad", bad_b, 0);
        send_bits(14'h3175, 14); hold(0, 6 * H); send_bits(14'h2AAA, 14); hold(0, 6 * H);
        chk("rc5 frames", {nfe_b[7:0], ner_b[7:0], rw}, {8'd2, 8'd0, 8'd2}); chk("rc5 0", rx[0], 16'h3175); chk("rc5 1", rx[1], 16'h2AAA);
        // a bit is missing, then a good frame; then more jitter with the wide window
        send_bits(13'h1555, 13); hold(0, 6 * H); chk("rc5 short", {ner_b[7:0], rw}, {8'd1, 8'd3}); send_bits(14'h3175, 14); hold(0, 6 * H);
        chk("rc5 after short", {nfe_b[7:0], ner_b[7:0], rw, rx[3]}, {8'd4, 8'd1, 8'd4, 16'h3175});
        jit = 150; live = 0; wr(2, 16'h0D00, 16'h1109); live = 1; send_bits(14'h2D35, 14); hold(0, 6 * H); chk("rc5 wide", {ner_b[7:0], rw, rx[4]}, {8'd1, 8'd5, 16'h2D35});
        // DALI: idle high, start bit 1, 16 data bits, 1 = low to high, half bit 416 us
        H = 417; idle_l = 1; jit = 50; fresh;
        wr(2, 16'h0D01, 416); wr(2, 16'h0D02, {8'd16, 4'd2, 4'd15}); wr(2, 16'h0D00, 16'h00C9); live = 1; step;
        send_bits(17'h1A5FE, 17); hold(1, 8 * H); send_bits(17'h10001, 17); hold(1, 8 * H);
        chk("dali", {nfe_b[7:0], ner_b[7:0], rw}, {8'd2, 8'd0, 8'd2}); chk("dali 0", rx[0], 16'hA5FE); chk("dali 1", rx[1], 16'h0001);
        cfg_addr = 16'h0D04; #1; chk("status", cw_b, 16'h0010);
        // the start bit is wrong
        send_bits(17'h05555, 17); hold(1, 8 * H); chk("bad start", {ner_b[7:0], rw}, {8'd1, 8'd2});
        // too short a frame: the partial word and an error; then a missing and an additional transition
        send_bits(6'b110110, 6); hold(1, 8 * H); chk("short", {ner_b[7:0], rw}, {8'd2, 8'd3}); chk("short word", rx[2], 16'hB000);
        send_bits(3'b110, 3); hold(1, 3 * H); send_bits(3'b110, 3); hold(1, 8 * H); chk("missing", {nfe_b[7:0], ner_b[7:0], rw}, {8'd5, 8'd3, 8'd4}); chk("missing word", rx[3], 16'h8000);
        send_bits(3'b110, 3); hold(0, H); hold(1, H / 2); hold(0, 20); hold(1, H / 2); hold(1, 8 * H); chk("extra", {nfe_b[7:0], ner_b[7:0]}, {8'd6, 8'd4});
        send_bits(17'h1C3A7, 17); hold(1, 8 * H); chk("good again", {nfe_b[7:0], ner_b[7:0], rx[5]}, {8'd7, 8'd4, 16'hC3A7});
        r_full = 1; send_bits(17'h1C3A7, 17); hold(1, 8 * H); r_full = 0; chk("lost word", {ner_b[7:0], rw}, {8'd5, 8'd6});
        // sender: levels in the middle of every half
        for (k = 0; k < 8; k = k + 1) begin
            H = (k < 4) ? 8 : 37; conv = k[0]; idle_l = k[1]; loop = 1; fresh;
            c = 16'h0003 | (conv << 3) | (k[2] << 4) | 16'h0020 | (idle_l << 6);
            wr(1, 16'h0D01, H); wr(1, 16'h0D02, {8'd0, 4'd3, 4'd7}); wr(1, 16'h0D00, c); txq[0] = 8'h9C; txq[1] = 8'h35; step; chk("own idle", pa, idle_l); live = 1; tw = 2;
            step; repeat (H / 2 + 1) step;
            for (i = 0; i < 16; i = i + 1) begin m = txq[i / 8]; j = k[2] ? m[i % 8] : m[7 - i % 8];
                chk("tx half 0", pa, conv ? !j[0] : j[0]); repeat (H) step; chk("tx half 1", pa, conv ? j[0] : !j[0]); repeat (H) step; end
            chk("tx idle", pa, idle_l); chk("tx end", {nfe_a[7:0], ner_a[7:0], trd}, {8'd1, 8'd0, 8'd2}); repeat (6 * H) step; chk("tx done", bz_a, 0);
        end
        // loop back: random width, order, convention, idle level, window; start bit on, silence ends the frame
        for (k = 0; k < 60; k = k + 1) begin
            H = 8 + ($random(seed) & 63); conv = $random(seed) & 1; idle_l = conv; w = $random(seed) & 15; j = 1 + ($random(seed) & 3); fresh;
            c = 16'h0081 | (conv << 3) | (($random(seed) & 1) << 4) | (idle_l << 6) | (($random(seed) & 3) << 12);
            wr(3, 16'h0D01, H); wr(3, 16'h0D02, {8'd0, 4'd2, w[3:0]}); wr(1, 16'h0D00, c | 2); wr(2, 16'h0D00, c);
            for (i = 0; i < j; i = i + 1) txq[i] = $random(seed) & ((1 << (w + 1)) - 1);
            live = 1; tw = j; if (k % 4 == 3) begin repeat (H * 5 + k) step; freeze = 1; repeat (50) step; freeze = 0; end
            repeat (H * 2 * (j * (w + 1) + 6)) step;
            chk("loop ends", {nfe_a[7:0], ner_a[7:0], nfe_b[7:0], ner_b[7:0]}, 32'h01000100); chk("loop words", rw, j);
            for (i = 0; i < j; i = i + 1) chk("loop word", rx[i], txq[i]);
        end
        // half duplex like UNI/O: 9 bits out, then the answer of the other side starts at once; kick mode
        loop = 0; H = 50; conv = 1; idle_l = 1; jit = 6; fresh;
        wr(1, 16'h0D01, H); wr(1, 16'h0D02, {8'd9, 4'd1, 4'd8}); wr(1, 16'h0D00, 16'h026F); txq[0] = 9'h0AB; txq[1] = 9'h155; live = 1; tw = 1; repeat (300) step;
        chk("waits for kick", {bz_a, trd}, 0); kick = 1; step; kick = 0; repeat (18 * H + 3) step; chk("sent", nfe_a, 1);
        send_bits(9'h1C5, 9); hold(1, 8 * H); chk("reply", {nfe_a[7:0], ner_a[7:0], raw, rxa[0]}, {8'd2, 8'd0, 8'd1, 16'h01C5});
        tw = 2; kick = 1; step; kick = 0; step; chk("again", bz_a, 1); repeat (200) step; abort = 1; step; abort = 0; chk("abort", {bz_a, pa}, 2'b01);
        // the wire is seen by the sender itself: every last bit sent against every first bit of the reply, and no reply at all
        for (k = 0; k < 8; k = k + 1) begin
            H = 50; jit = 0; echo = 1; fresh; repeat (5) step; wr(1, 16'h0D02, {8'd9, 4'd0, 4'd8}); txq[0] = 9'h0AA | k[0]; txq[1] = 9'h155; live = 1; tw = 2;
            kick = 1; step; kick = 0; repeat (18 * H + 1) step;
            chk("echo sent", {nfe_a[7:0], ner_a[7:0]}, {8'd1, 8'd0});
            if (k[2]) begin hold(1, 6 * H); chk("no reply", {nfe_a[7:0], ner_a[7:0], raw}, {8'd1, 8'd0, 8'd0}); end
            else begin
                m = k[1] ? 9'h1C5 : 9'h12A; send_bits(m[8:1], 8); hold(!m[0], H);
                line = m[0]; repeat (5) step; chk("echo reply", {nfe_a[7:0], ner_a[7:0], raw, rxa[0]}, {8'd2, 8'd0, 8'd1, m});
                kick = 1; step; kick = 0; for (i = 6; i < H; i = i + 1) begin chk("turn at the boundary", pa, 1); step; end
                line = 1; repeat (H / 2) step; chk("next frame", {pa, trd}, {1'b0, 8'd2});
            end
        end
        $display("manch: %0d checks, %0d errors", checks, errors); if (errors != 0) $display("FAILED"); $finish;
    end
endmodule
