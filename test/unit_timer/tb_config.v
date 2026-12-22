// Unit test: v3_config against the V3 one with random V3 images (results, places, read-back), then the new checks
`default_nettype none
module tb_config;
    reg clk = 0, rst_n = 0;
    always #5 clk = !clk;
    integer errors = 0, seed = 3, i, j, n_ok = 0, n_bad = 0, n_skip = 0;
    reg clean = 0, sm_run = 0, we = 0, rd = 0, ctl = 0, idle = 1; reg [15:0] addr = 0, wdata = 0; reg [7:0] op = 0;
    reg [255:0] stat; reg [511:0] xs; reg [4:0] xu = 0; reg [24:0] xp = 0; reg xb = 0;
    wire [15:0] ra, rb, ca, cd; wire cwe, clr;
    wire [4:0] fa, fb;
    wire [383:0] tim; wire [75:0] shf; wire [7:0] role; wire [111:0] lc; wire [63:0] lt; wire [137:0] ddl; wire [38:0] flt; wire [55:0] ed;
    wire [159:0] tim_o; wire [31:0] shf_o; wire [3:0] role_o; wire [111:0] lc_o; wire [63:0] lt_o; wire [67:0] ddl_o; wire [38:0] flt_o; wire [55:0] ed_o;
    // the match registers live in another block now: a model of it on the bus
    reg [15:0] mr [0:7];
    wire eh = (ca[15:3] == 13'h0080) && (ca[1:0] != 3);
    always @(posedge clk or negedge rst_n)
        if (!rst_n) for (j = 0; j < 8; j = j + 1) mr[j] <= 0;
        else if (clr) begin mr[2] <= 0; mr[6] <= 0; end
        else if (cwe && eh) mr[ca[2:0]] <= (ca[1:0] == 2) ? {12'd0, cd[3:0]} : cd;
    v3_config #(.CLK_KHZ(16'd60000)) n (.clk(clk), .rst_n(rst_n), .clean(clean), .sm_run(sm_run), .we(we), .addr(addr), .wdata(wdata), .rd(rd), .rdata(ra),
        .ctl(ctl), .ctl_op(op), .live(fa[0]), .armed(fa[1]), .ending(fa[2]), .abort(fa[3]), .zero(fa[4]), .idle(idle),
        .cfg_we_o(cwe), .cfg_addr_o(ca), .cfg_data_o(cd), .clear_o(clr), .ext_hit(eh), .ext_word(mr[ca[2:0]]), .ext_bad(xb), .ext_bad_at(16'h0712),
        .ext_stat(xs), .xp_used(xu), .xp_pin(xp), .route(), .attn_mask(), .rev(), .flt(flt), .edges(ed), .tim(tim), .shf(shf), .shf_role(role),
        .lut_cfg(lc), .lut_tab(lt), .ddl(ddl), .bp(), .dbg_freeze(), .dbg_pop(), .events(16'h1234), .moves(32'h55667788), .now(32'h99AABBCC), .stat(stat));
    v3_config_v3 o (.clk(clk), .rst_n(rst_n), .clean(clean), .sm_run(sm_run), .we(we), .addr(addr), .wdata(wdata), .rd(rd), .rdata(rb),
        .ctl(ctl), .ctl_op(op), .live(fb[0]), .armed(fb[1]), .ending(fb[2]), .abort(fb[3]), .zero(fb[4]), .idle(idle),
        .route(), .attn_mask(), .rev(), .flt(flt_o), .edges(ed_o), .tim(tim_o), .shf(shf_o), .shf_role(role_o),
        .lut_cfg(lc_o), .lut_tab(lt_o), .mat(), .ddl(ddl_o), .bp(), .dbg_freeze(), .dbg_pop(), .events(16'h1234), .moves(32'h55667788), .now(32'h99AABBCC), .stat(stat));

    task check(input ok, input [40*8-1:0] what); if (!ok) begin errors = errors + 1; if (errors < 20) $display("FAIL %0s addr %h new %h old %h", what, addr, ra, rb); end endtask
    task w(input [15:0] a, input [15:0] d); begin addr = a; wdata = d; we = 1; @(posedge clk); #1; we = 0; end endtask
    task c(input [7:0] o_); begin op = o_; ctl = 1; @(posedge clk); #1; ctl = 0; repeat (25) @(posedge clk); #1; end endtask
    task r(input [15:0] a); begin addr = a; rd = 1; @(posedge clk); #1; rd = 0; end endtask
    task same(input [15:0] a); begin r(a); check(ra === rb, "read"); end endtask
    task res(input [15:0] code, input [15:0] at, input [40*8-1:0] what);
        begin r(16'h8001); check(ra === code, what); r(16'h8002); check(ra === at, what); check(fa[0] === (code == 0), what); end endtask
    function [4:0] rpin(input integer x); rpin = ((x & 15) == 0) ? 5'd31 : ((x & 15) == 1) ? 15 + ((x >> 4) & 7) : ((x >> 4) & 255) % 15; endfunction
    // Two known differences: open drain needs pin 0-7, and two outputs on the same impossible pin give 6 instead of 4
    reg skip; reg [4:0] pp [0:5]; reg [5:0] uu;
    task known;
        integer x, y;
        begin
            skip = 0;
            for (x = 0; x < 2; x = x + 1) begin
                pp[x*2] = tim_o[x*80 + 35 +: 5]; pp[x*2+1] = tim_o[x*80 + 40 +: 5]; pp[4+x] = shf_o[x*16 + 5 +: 5];
                uu[x*2] = (tim_o[x*80 +: 3] != 0) && (pp[x*2] != 31); uu[x*2+1] = (tim_o[x*80 +: 3] != 0) && (pp[x*2+1] != 31); uu[4+x] = role_o[x*2 +: 2] == 1;
                if (uu[4+x] && shf_o[x*16 + 14] && pp[4+x] > 7) skip = 1;
            end
            for (x = 0; x < 6; x = x + 1) for (y = 0; y < x; y = y + 1) if (uu[x] && uu[y] && pp[x] == pp[y] && pp[x] > 14) skip = 1;
        end
    endtask
    task base;      // timer 0 burst with clock 8, select 9; shifter 0 sends on pin 10
        begin
            c(3); c(4); w(16'h0000, 1);
            w(16'h0100, 1); w(16'h0101, 24); w(16'h0102, 32); w(16'h0103, 8); w(16'h0104, 9);
            w(16'h0200, 1); w(16'h0201, 16); w(16'h0202, 10); w(16'h0203, 0); w(16'h0204, 0); w(16'h0205, 0);
        end
    endtask
    integer x;
    initial begin
        for (j = 0; j < 8; j = j + 1) begin stat[j*32 +: 32] = $random(seed); xs[j*64 +: 64] = {$random(seed), $random(seed)}; end
        repeat (3) @(posedge clk); #1 rst_n = 1;
        for (i = 0; i < 1200; i = i + 1) begin
            if (i & 1) c(4);
            w(16'h0000, (i % 50) != 0);
            if ((i & 7) == 0) begin w(16'h0001, $random(seed)); w(16'h0020 + (i >> 3) % 8, $random(seed)); end
            else begin w(16'h0001, 1); for (j = 0; j < 8; j = j + 1) w(16'h0020 + j, $unsigned($random(seed)) % 13 + ($random(seed) & 'h70)); end
            w(16'h0010 + $unsigned($random(seed)) % 16, $random(seed)); w(16'h0002, $random(seed)); w(16'h0003, $random(seed));
            for (j = 0; j < 2; j = j + 1) begin
                w(16'h0100 + 16*j, ($random(seed) & 7) == 0 ? $random(seed) : 1); w(16'h0101 + 16*j, ($random(seed) & 15) == 0 ? 0 : $random(seed));
                w(16'h0102 + 16*j, ($random(seed) & 7) == 0 ? $random(seed) & 3 : $random(seed) & 'hFFFE); w(16'h0103 + 16*j, rpin($random(seed))); w(16'h0104 + 16*j, rpin($random(seed)));
                w(16'h0105 + 16*j, $random(seed)); w(16'h0106 + 16*j, $random(seed)); w(16'h0107 + 16*j, $random(seed) & 15); w(16'h0108 + 16*j, $random(seed));
                w(16'h0200 + 16*j, ($random(seed) & 15) == 0 ? 3 : $unsigned($random(seed)) % 3); w(16'h0201 + 16*j, ($random(seed) & 15) == 0 ? $random(seed) : 1 + ($random(seed) & 15));
                x = rpin($random(seed)); if (x > 19 && (i & 3)) x = 19; w(16'h0202 + 16*j, x);
                w(16'h0203 + 16*j, ($random(seed) & 15) == 0 ? 3 : $unsigned($random(seed)) % 3); w(16'h0204 + 16*j, $random(seed) & 1);
                w(16'h0205 + 16*j, $random(seed) & ((i & 1) ? 5 : 7));
            end
            w(16'h0300 + ($random(seed) & 15), $random(seed)); w(16'h0400 + ($random(seed) & 7), $random(seed)); w(16'h0500 + ($random(seed) & 3), $random(seed));
            w(16'h0411 + 2 * ($random(seed) & 1), $random(seed) & 'h7FFF); w(16'h0410 + ($random(seed) & 3), $random(seed)); w(16'h0414, $random(seed) & 15);
            r(16'h8001); check(ra === rb, "result of a write");
            sm_run = (i % 40) == 7; known; c(1); sm_run = 0;
            if (skip) begin n_skip = n_skip + 1; check(!fa[0], "not refused"); c(3); end
            else begin
                same(16'h8000); same(16'h8001); same(16'h8002); check(fa === fb, "state");
                if (fa[0]) begin
                    n_ok = n_ok + 1; w(16'h0101, 5); same(16'h8001); same(16'h8002); c(4); same(16'h8001); c(2); same(16'h8001); same(16'h8000); c(1); same(16'h8001);
                    idle = 0; c(0); same(16'h8000); same(16'h8001); idle = 1; repeat (3) @(posedge clk); #1; same(16'h8000); if (i & 2) c(3); else c(0);
                end else n_bad = n_bad + 1;
            end
            if ((i % 20) == 0) begin
                for (j = 0; j < 'h600; j = j + 1)
                    if (!((j >= 'h120 && j < 'h140) || (j >= 'h220 && j < 'h240) || (j & 'hFEF) == 'h109 || (j & 'hFEF) == 'h206 || (j >= 'h418 && j < 'h420)))
                        same(j[15:0] | ((i & 32) ? 16'h4000 : 16'h0000));
                if (!skip) for (j = 0; j < 32; j = j + 1) same(16'h8000 + j);
            end
            check({tim[96 +: 80], tim[0 +: 80]} === tim_o && {shf[19 +: 16], shf[0 +: 16]} === shf_o && role[3:0] === role_o && lc === lc_o && lt === lt_o
                  && ddl[67:0] === ddl_o && !ddl[68] && flt === flt_o && ed === ed_o, "settings");
        end
        $display("V3 images: %0d accepted, %0d refused with the same code and place, %0d known differences; errors %0d", n_ok, n_bad, n_skip, errors);
        // ---- new things
        base; c(1); res(0, 0, "base");
        base; w(16'h0202, 9); c(1); res(4, 16'h0202, "same pin");
        base; w(16'h0202, 15); c(1); res(6, 16'h0202, "input pin");
        base; w(16'h0205, 2); c(1); res(6, 16'h0202, "open drain on 10"); base; w(16'h0205, 2); w(16'h0202, 7); c(1); res(0, 0, "open drain on 7");
        for (j = 1; j < 4; j = j + 1) begin
            base; w(16'h0100 + 16*j, 3); w(16'h0101 + 16*j, 5); w(16'h0102 + 16*j, 5); w(16'h0103 + 16*j, 8); w(16'h0104 + 16*j, 31); c(1); res(4, 16'h0103 + 16*j, "timer clock pin");
            c(4); base; w(16'h0100 + 16*j, 3); w(16'h0103 + 16*j, 31); w(16'h0104 + 16*j, 17); c(1); res(6, 16'h0104 + 16*j, "timer select pin");
            base; w(16'h0200 + 16*j, 1); w(16'h0201 + 16*j, 8); w(16'h0202 + 16*j, 1); w(16'h0203 + 16*j, 0); w(16'h0204 + 16*j, 0); w(16'h0205 + 16*j, 0); c(1); res(4, 16'h0204 + 16*j, "queue twice");
            c(4); base; w(16'h0200 + 16*j, 1); w(16'h0204 + 16*j, 1); c(1); res(0, 0, "two senders");
        end
        base; w(16'h0203, 4); c(1); res(5, 16'h0200, "timer 2 is off"); w(16'h0120, 1); w(16'h0121, 3); w(16'h0122, 4); w(16'h0123, 31); w(16'h0124, 31); c(1); res(0, 0, "clock from timer 2");
        check(shf[18:10] === {2'd0, 1'b1, 3'd0, 1'b0, 2'd0}, "source bits");
        base; w(16'h0203, 5); w(16'h0130, 1); w(16'h0131, 3); w(16'h0132, 4); w(16'h0133, 31); w(16'h0134, 31); c(1); res(0, 0, "clock from timer 3");
        base; w(16'h0203, 6); c(1); res(5, 16'h0200, "source 6"); base; w(16'h0203, 2); c(1); res(0, 0, "outside clock");
        base; w(16'h0206, 1); c(1); res(5, 16'h0206, "parallel transmit"); w(16'h0200, 2); w(16'h0202, 0); c(1); res(0, 0, "parallel receive"); check(shf[18:17] === 1, "par bits"); c(3);
        w(16'h0206, 3); w(16'h0201, 12); c(1); res(5, 16'h0206, "parallel width"); w(16'h0201, 8); c(1); res(0, 0, "parallel 8"); c(3); w(16'h0202, 13); c(1); res(5, 16'h0206, "parallel pin");
        base; w(16'h0414, 5'h12); w(16'h041C, 5'h01); w(16'h0418, 7); w(16'h041A, 0); w(16'h041B, 0); c(1); res(5, 16'h041A, "deadline 1"); w(16'h041A, 9); c(1); res(0, 0, "deadline 1 ok");
        check(ddl[68:64] === 5'h12 && ddl[137:133] === 1 && ddl[132:101] === 9 && ddl[69 +: 32] === 7, "ddl bits");
        base; w(16'h0107, 5'h13); w(16'h0109, 16'hBEEF); check(tim[68:61] === 8'h83 + (tim[67:65] << 4) && tim[95:80] === 16'hBEEF, "tim bits"); r(16'h4109); check(ra === 16'hBEEF, "frac read");
        c(4); check(tim[95:80] === 0 && shf[18:17] === 0, "clear of the new fields");
        for (j = 0; j < 5; j = j + 1) begin
            base; xu = 1 << j; xp = 0; xp[j*5 +: 5] = 9; c(1); res(4, 16'h00F0 + j, "block pin twice"); xp[j*5 +: 5] = 19; c(1); res(6, 16'h00F0 + j, "block pin input"); xp[j*5 +: 5] = 14; c(1); res(0, 0, "block pin"); xu = 0;
        end
        base; xb = 1; c(1); res(5, 16'h0712, "block setting"); xb = 0;
        base; addr = 16'h0701; wdata = 5; we = 1; #1; check(cwe && ca === 16'h0701 && cd === 5, "bus write"); sm_run = 1; #1; check(!cwe, "bus while running"); sm_run = 0; addr = 16'h4701; #1; check(!cwe && ca === 16'h0701, "bus view");
        we = 0; c(1); addr = 16'h0701; we = 1; #1; check(!cwe, "bus locked"); we = 0; r(16'h8001); 
        for (j = 0; j < 32; j = j + 1) begin r(16'h8100 + j); check(ra === xs[j*16 +: 16], "ext status"); end
        r(16'hC000); check(ra === 16'h0310, "ABI"); r(16'hC009); check(ra === 60000, "clock"); r(16'hC00D); check(ra === 16'h1010, "guards");
        if (errors == 0) $display("PASS config"); else $display("FAILED %0d", errors);
        $finish;
    end
endmodule
