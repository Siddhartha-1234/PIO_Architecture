// Masked channels against match.v + hit_q of v3_core in every clock; numeric channels against a word-by-word model.
`timescale 1ns/1ps
module tb_compare;
    reg clk = 0, rst_n = 0; always #5 clk = !clk;
    reg clear = 0, we = 0, live = 0, freeze = 0, zero = 0; reg [15:0] a = 0, d = 0; reg [1:0] acc = 0; reg [31:0] w = 0;
    wire h, bad; wire [15:0] q, bat; wire [3:0] hit, st; wire [1:0] irq;
    compare u (.clk(clk), .rst_n(rst_n), .clear(clear), .cfg_we(we), .cfg_addr(a), .cfg_data(d), .cfg_hit(h), .cfg_word(q), .bad(bad), .bad_at(bat),
        .live(live), .freeze(freeze), .zero(zero), .rx_accept(acc), .rx_word(w), .hit(hit), .state(st), .irq(irq));
    reg [15:0] lo[0:3], hi[0:3], re[0:3]; reg [3:0] ctl[0:3]; reg [8:0] md[0:3];
    integer seed = 3, tr, k, c, errs = 0, nh = 0, mh = 0, i;
    // V3
    wire [3:0] now; reg [3:0] hq = 0; genvar g;
    generate for (g = 0; g < 4; g = g + 1) begin : r
        match m (.on(live && ctl[g][1]), .value(lo[g]), .mask(hi[g]), .src(ctl[g][0]), .accept(acc), .word(w), .hit(now[g]));
    end endgenerate
    always @(posedge clk) if (clear) hq <= 0; else if (!freeze) hq <= now;
    // numeric model: result of the word of clock t shows two clocks later (freeze does not count)
    reg [3:0] ms = 0, h1 = 0, h2 = 0, s1 = 0; integer cn[0:3]; reg good; reg signed [17:0] x, l, m, r1;
    always @(posedge clk) if (zero || !live) begin ms = 0; h1 = 0; h2 = 0; s1 = 0; for (i = 0; i < 4; i = i + 1) cn[i] = 0; end
        else if (!freeze) begin
        h2 = h1; s1 = ms; h1 = 0;
        for (i = 0; i < 4; i = i + 1) if (ctl[i][1] && acc[ctl[i][0]]) begin
            x = ctl[i][0] ? w[31:16] : w[15:0]; l = lo[i]; m = hi[i]; r1 = re[i];
            if (md[i][1]) begin x = {{2{x[15]}}, x[15:0]}; l = {{2{l[15]}}, l[15:0]}; m = {{2{m[15]}}, m[15:0]}; r1 = {{2{r1[15]}}, r1[15:0]}; end
            case (md[i][3:2]) 0: good = x >= l; 1: good = x <= m; 2: good = x >= l && x <= m; default: good = x < l || x > m; endcase
            if (ms[i] && md[i][8]) good = md[i][2] ? x < r1 : x >= r1;
            if (!good) begin ms[i] = 0; cn[i] = 0; end
            else if (!ms[i]) begin cn[i] = cn[i] + 1; if (cn[i] >= md[i][7:4]) begin ms[i] = 1; h1[i] = 1; cn[i] = 0; end end
        end
    end
    integer e;
    reg [1:0] eq;
    always @(negedge clk) if (rst_n) begin
        eq = 0;
        for (e = 0; e < 4; e = e + 1) begin
            good = md[e][0] ? (h2[e] && !freeze) : (hq[e] && !freeze);
            if (good) begin eq = eq | ctl[e][3:2]; if (md[e][0]) nh = nh + 1; else mh = mh + 1; end
            if (hit[e] !== good || (md[e][0] && st[e] !== s1[e])) begin errs = errs + 1; if (errs < 8) $display("DIFF t %0t tr %0d ch %0d mode %h: hit %b %b state %b %b", $time, tr, e, md[e], hit[e], good, st[e], s1[e]); end
        end
        if (irq !== eq) errs = errs + 1;
    end
    task wr(input [15:0] aa, input [15:0] dd, input [15:0] ex); begin
        @(posedge clk); #1 a = aa; d = dd; we = 1; @(posedge clk); #1 we = 0; #1 if (!h || q !== ex) begin errs = errs + 1; $display("read %h %h", aa, q); end end endtask
    initial begin
        for (c = 0; c < 4; c = c + 1) begin lo[c] = 0; hi[c] = 0; re[c] = 0; ctl[c] = 0; md[c] = 0; cn[c] = 0; end
        repeat (3) @(posedge clk); rst_n <= 1;
        for (tr = 0; tr < 600; tr = tr + 1) begin
            @(posedge clk); #1 live = 0; acc = 0; freeze = 0; repeat (3) @(posedge clk);
            for (c = 0; c < 4; c = c + 1) begin
                ctl[c] = $random(seed); if ($random(seed) & 1) ctl[c][1] = 1; md[c] = $random(seed); md[c][7:6] = md[c][7:6] & {2{tr[0]}}; if (md[c][3]) md[c][8] = 0;
                i = {$random(seed)} % 65000; lo[c] = i; hi[c] = i + ({$random(seed)} % 24) ; re[c] = i + ({$random(seed)} % 24) - 4;
                if (!md[c][0]) hi[c] = 16'd1 << ({$random(seed)} % 16) | 16'd1 << ({$random(seed)} % 16);
                wr(16'h0400 + 4*c, lo[c], lo[c]); wr(16'h0401 + 4*c, hi[c], hi[c]); wr(16'h0402 + 4*c, {12'hABC, ctl[c]}, {12'd0, ctl[c]});
                wr(16'h0800 + 8*c, {7'd0, md[c]}, {7'd0, md[c]}); wr(16'h0801 + 8*c, re[c], re[c]);
            end
            if (bad) errs = errs + 1;
            @(posedge clk); #1 live = 1;
            for (k = 0; k < 300; k = k + 1) begin
                @(posedge clk); #1 acc = $random(seed); if (tr % 2) acc = acc & $random(seed); freeze = (tr % 3 == 0) && ({$random(seed)} % 5 == 0);
                zero = ({$random(seed)} % 100 == 0) && !freeze;
                c = {$random(seed)} % 4; w[15:0] = lo[c] + ({$random(seed)} % 40) - 8; c = {$random(seed)} % 4; w[31:16] = lo[c] + ({$random(seed)} % 40) - 8;
            end
            zero = 0;
        end
        // impossible setting
        live = 0; wr(16'h0402 + 8, 2, 2); wr(16'h0810, 16'h0109, 16'h0109); #1 if (!bad || bat !== 16'h0810) begin errs = errs + 1; $display("bad %b %h", bad, bat); end
        a = 16'h0403; #1 if (h || q != 0) errs = errs + 1; a = 16'h0820; #1 if (h) errs = errs + 1; a = 16'h0802; #1 if (h) errs = errs + 1;
        $display("compare: %0d masked hits, %0d numeric hits, %0d errors: %s", mh, nh, errs, errs ? "FAIL" : "PASS"); $finish;
    end
endmodule
