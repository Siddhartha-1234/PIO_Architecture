// flex_timer, burst mode, half 1..3, up to 6 edges, short lead and hold: exactly "toggles" edges per burst, the clock ends idle, no pulse is
// shorter than "half", select frames all edges, nothing moves after an abort or without the arm. Waits and freezes at any time.
`default_nettype none
module timer_f (input wire clk, input wire armed, input wire abort, input wire freeze, input wire trig, input wire ready, input wire wait_word, input wire restart);
    reg rst_n = 0; always @(posedge clk) rst_n <= 1;
    (* anyconst *) reg [1:0] half; (* anyconst *) reg [2:0] tog; (* anyconst *) reg [1:0] lead, hold; (* anyconst *) reg [15:0] frac;
`ifndef FREE
    always @(*) assume (frac == 0 && !restart);        // as in version 3. FREE: any fraction, restart at any time, fewer clocks
`endif
    always @(*) begin assume (half != 0); assume (tog != 0 && !tog[0]); end
    wire busy, start, e1, e2, el, done, sclk, sel;
    flex_timer u (.frac(frac), .restart(restart), .clk(clk), .rst_n(rst_n), .armed(armed), .abort(abort), .ending(1'b0), .freeze(freeze), .mode(3'd1), .half({14'd0, half}), .toggles({13'd0, tog}),
        .lead({6'd0, lead}), .hold({6'd0, hold}), .trig(trig), .trig_lvl(1'b1), .ready(ready), .wait_word(wait_word), .draining(1'b0), .now(32'd0), .cap_read(1'b0),
        .busy(busy), .start(start), .e_lead(e1), .e_trail(e2), .e_last(el), .done(done), .sclk(sclk), .sel(sel));
    reg [3:0] n = 0; reg sq = 0, bq = 0, killed = 1, fz = 0, aq = 0; reg [3:0] age = 15;
    always @(posedge clk) begin
        sq <= sclk; bq <= busy; fz <= freeze; aq <= !armed || abort;
        if (!rst_n || !armed || abort) begin n <= 0; killed <= 1; age <= 15; end
        else begin
            if (start) begin n <= 0; killed <= 0; age <= 15; end
            else if (e1 || e2) n <= n + 1;
            if (e1 || e2) age <= 1; else if (!freeze && age != 15) age <= age + 1;
        end
        if (rst_n) begin
            assert (!(e1 && e2));
            if (e1) assert (!sclk); if (e2) assert (sclk);
            if (e1 || e2) assert (sel && armed && !abort && !freeze && age >= half);
            if (el) assert (n == tog - 1 && e2);
            if (done && !killed && !aq) assert (n == tog && !sclk);
            if (!busy) assert (!sclk && !sel);
            if (sclk) assert (sel);
            if (start) assert (ready && trig && !busy);
            assert (n <= tog);
        end
        cover (done && tog == 6 && half == 3 && lead == 2 && hold == 2);
    end
endmodule
