`timescale 1ns/1ps
module tb_counters;
    reg clk = 0, rst_n = 0; always #5 clk = !clk;
    reg clear = 0, we = 0, armed = 0, abort = 0, freeze = 0, zero = 0; reg [15:0] a = 0, d = 0; reg [63:0] ev = 2; reg [1:0] sl = 0, sd = 0;
    wire h, bad; wire [15:0] q, bat; wire [1:0] term; wire [31:0] cnt;
    gp_counters u (.clk(clk), .rst_n(rst_n), .clear(clear), .cfg_we(we), .cfg_addr(a), .cfg_data(d), .cfg_hit(h), .cfg_word(q), .bad(bad), .bad_at(bat),
        .armed(armed), .abort(abort), .freeze(freeze), .zero(zero), .ev(ev), .sq_load(sl), .sq_dec(sd), .term(term), .count(cnt));
    reg [15:0] ctl[0:1], ld[0:1], tv[0:1], m[0:1]; reg [1:0] mt = 0; reg up, dn;
    integer seed = 5, tr, k, c, i, errs = 0, nt = 0;
    always @(posedge clk) for (i = 0; i < 2; i = i + 1) begin
        up = ev[ctl[i][5:0]]; dn = ev[ctl[i][13:8]] | sd[i];
        if (zero) begin m[i] = ld[i]; if (!freeze) mt[i] = 0; end
        else if (!freeze) begin
            mt[i] = 0;
            if (armed && !abort) begin
                if (sl[i]) begin m[i] = ld[i]; mt[i] = (m[i] == tv[i]); end
                else if (up != dn) begin
                    if (m[i] == tv[i] && ctl[i][15:14] == 0) ;
                    else begin if (m[i] == tv[i] && ctl[i][15:14] == 1) m[i] = ld[i]; else m[i] = up ? m[i] + 1 : m[i] - 1; mt[i] = (m[i] == tv[i]); end
                end
            end
        end
    end
    always @(negedge clk) if (armed) begin
        if (cnt !== {m[1], m[0]} || term !== (mt & {2{!freeze}})) begin errs = errs + 1; if (errs < 8) $display("DIFF %0t %h %h%h %b %b", $time, cnt, m[1], m[0], term, mt); end
        nt = nt + term[0] + term[1];
    end
    task wr(input [15:0] aa, input [15:0] dd); begin @(posedge clk); #1 a = aa; d = dd; we = 1; @(posedge clk); #1 we = 0; #1 if (!h || q !== dd) errs = errs + 1; end endtask
    initial begin
        m[0] = 0; m[1] = 0; for (c = 0; c < 2; c = c + 1) begin ctl[c] = 0; ld[c] = 0; tv[c] = 0; end
        repeat (3) @(posedge clk); rst_n <= 1;
        for (tr = 0; tr < 500; tr = tr + 1) begin
            @(posedge clk); #1 armed = 0;
            for (c = 0; c < 2; c = c + 1) begin
                ctl[c] = $random(seed) & 16'hFF3F; if ($random(seed) & 1) ctl[c][13:8] = 0; ld[c] = $random(seed); if ({$random(seed)} % 3 == 0) ld[c] = 0; tv[c] = ld[c] + ({$random(seed)} % 16) - 8;
                wr(16'h0900 + 8*c, ctl[c]); wr(16'h0901 + 8*c, ld[c]); wr(16'h0902 + 8*c, tv[c]);
            end
            @(posedge clk); #1 zero = 1; armed = 1; @(posedge clk); #1 zero = 0;
            for (k = 0; k < 300; k = k + 1) begin
                @(posedge clk); #1 ev = {$random(seed), $random(seed)}; ev[1:0] = 2'b10; sl = 0; sd = 0;
                if ({$random(seed)} % 40 == 0) sl = $random(seed); if ({$random(seed)} % 4 == 0) sd = $random(seed);
                freeze = (tr % 3 == 0) && ({$random(seed)} % 5 == 0); abort = ({$random(seed)} % 200 == 0); zero = !freeze && ({$random(seed)} % 200 == 0);
            end
            freeze = 0; abort = 0; zero = 0;
        end
        a = 16'h0903; #1 if (h) errs = errs + 1; a = 16'h0904; #1 if (h) errs = errs + 1;
        $display("counters: %0d terminal pulses, %0d errors: %s", nt, errs, errs ? "FAIL" : "PASS"); $finish;
    end
endmodule
