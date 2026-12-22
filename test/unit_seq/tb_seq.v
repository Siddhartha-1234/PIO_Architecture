// Self-checking bench of seq.v. Run: test/unit_seq/run.sh
`timescale 1ns/1ps
`default_nettype none
module tb_seq;
    reg clk = 0; always #5 clk = ~clk;
    reg rst_n = 0, clear = 0, cfg_we = 0, live = 0, armed = 0, abort = 0, freeze = 0, zero = 0, fault = 0;
    reg [15:0] cfg_addr = 0, cfg_data = 0;
    reg [15:0] g = 16'h0001;          // guard values, row 0 always passes
    wire [7:0] gid; wire [1:0] use_row, cnt_dec, du, dv, doe; wire [3:0] tid, sh_en, state; wire [15:0] act, cfg_word, bad_at; wire [9:0] dp;
    wire cfg_hit, bad, running, timeout;
    wire [1:0] pass = {g[gid[7:4]], g[gid[3:0]]};
    wire [15:0] limit = (tid == 1) ? 16'd5 : (tid == 2) ? 16'd1 : 16'd20;
    seq dut (.clk(clk), .rst_n(rst_n), .clear(clear), .cfg_we(cfg_we), .cfg_addr(cfg_addr), .cfg_data(cfg_data), .cfg_hit(cfg_hit), .cfg_word(cfg_word),
        .bad(bad), .bad_at(bad_at), .live(live), .armed(armed), .abort(abort), .freeze(freeze), .zero(zero), .fault(fault), .pass(pass), .gid(gid),
        .use_row(use_row), .tid(tid), .limit(limit), .act(act), .cnt_dec(cnt_dec), .sh_en(sh_en), .drv_used(du), .drv_pin(dp), .drv_val(dv), .drv_oe(doe),
        .running(running), .state(state), .timeout(timeout));
    integer errors = 0, checks = 0, i, k;
    task chk(input [255:0] what, input [31:0] got, input [31:0] want);
        begin checks = checks + 1; if (got !== want) begin errors = errors + 1; $display("FAIL %0s at %0t: %h, want %h", what, $time, got, want); end end
    endtask
    task step; begin @(posedge clk); #1; end endtask
    task wr(input [15:0] a, input [15:0] v); begin cfg_we = 1; cfg_addr = a; cfg_data = v; step; cfg_we = 0; end endtask
    function [15:0] tr(input [3:0] gd, input [3:0] dst, input [2:0] c); tr = {4'd0, c, dst, gd, 1'b1}; endfunction
    task desc(input [3:0] s, input [15:0] e, input [15:0] a, input [15:0] b);
        begin wr(16'h0700 + 4*s, e); wr(16'h0701 + 4*s, a); wr(16'h0702 + 4*s, b); end endtask
    task off; begin armed = 0; live = 0; g = 1; step; step; end endtask
    task on; begin live = 1; armed = 1; #1; end endtask
    initial begin
        step; rst_n = 1; step;
        // storage and read-back
        for (i = 0; i < 64; i = i + 1) wr(16'h0700 + i, 16'hA500 ^ (i * 16'h0123));
        for (i = 0; i < 64; i = i + 1) begin cfg_addr = 16'h0700 + i; #1;
            chk("readback", cfg_word, (i % 4 == 3) ? 0 : (16'hA500 ^ (i * 16'h0123))); chk("hit", cfg_hit, 1); end
        cfg_addr = 16'h0742; #1; chk("no hit", cfg_hit, 0);
        for (i = 0; i < 16; i = i + 1) desc(i, 0, 0, 0);
        // 0: start timer 0, pin 0 high, shifter 1; waits for A guard 1 -> 1 (count down 0) or B guard 2 -> 2 (commit)
        desc(0, 16'h0001, tr(1, 1, 1) | 16'h2000, tr(2, 2, 3) | 16'h3000);
        desc(1, 16'h0000, tr(0, 2, 0), 0);                          // no actions, but a completion came in: two clocks
        desc(2, 16'h0000, tr(0, 3, 0), 0);                          // left after one clock
        desc(3, 16'h0400 | 16'h4000 | 16'h0080, tr(3, 3, 0), tr(4, 5, 7));      // timeout 5 -> 4; self transition on guard 3; finish on 4
        desc(4, 16'h0800 | 16'h5000, tr(5, 3, 4), 0);               // timeout 1 -> 5
        desc(5, 16'h0300, tr(6, 5, 7), tr(0, 6, 5));
        desc(6, 16'h0000, tr(0, 7, 6), 0);
        desc(7, 16'h0000, tr(7, 0, 2), 0);
        desc(9, 16'h0040, 0, 0);                                    // recovery
        wr(16'h0741, 16'h0002 | (5'd9 << 4) | (5'd10 << 9) | 16'hC000);
        wr(16'h0740, 16'h0001 | (4'd8 << 6));                       // start at 0 on guard 8, once
        step; chk("not live", running, 0);
        on; step; step; chk("start guard", running, 0); chk("start gid", gid, 8'h08); chk("others on", sh_en, 4'hD);
        g[8] = 1; #1; chk("start use", use_row, 1); step; g[8] = 0; #1;
        chk("run", running, 1); chk("entry", act, 16'h0001); chk("pins later", doe, 0); chk("pins", {du, dp}, {2'd3, 5'd10, 5'd9});
        g[1] = 1; g[2] = 1; #1; chk("settle", use_row, 0); step; chk("entry once", act, 0); chk("A before B", use_row, 1); chk("profile", {doe, dv, sh_en}, {2'b01, 2'b01, 4'hF});
        freeze = 1; #1; chk("freeze use", use_row, 0); step; step; chk("freeze", {running, state, doe}, {1'b1, 4'd0, 2'b01});
        freeze = 0; #1; step; chk("to 1", state, 1); chk("completion", {act, cnt_dec}, {16'h0, 2'b01});
        freeze = 1; #1; chk("completion held", cnt_dec, 0); step; freeze = 0; #1; chk("completion after freeze", cnt_dec, 1);
        step; chk("1 settles", state, 1); step; chk("to 2", state, 2); step; chk("one clock", state, 3); g[1] = 0; g[2] = 0; #1;
        chk("frame open", act, 16'h0080);
        for (i = 0; i < 5; i = i + 1) begin step; chk("wait", state, 3); chk("no act", act, 0); end
        g[3] = 1; #1; chk("deadline: A wins", use_row, 1); step; g[3] = 0; #1; chk("self", {state, act}, {4'd3, 16'h0080}); chk("no timeout", timeout, 0);
        for (i = 0; i < 6; i = i + 1) step;
        chk("timeout", {timeout, state}, {1'b1, 4'd4});
        step; chk("4 stays", {timeout, state}, {1'b0, 4'd4}); step; chk("timeout 1", {timeout, state}, {1'b1, 4'd5});
        chk("entry 12 13", act, 16'h3000); step; step; chk("to 6, irq 0", {state, act}, {4'd6, 16'h0400}); step; step; chk("to 7, irq 1", {state, act}, {4'd7, 16'h0800});
        repeat (30) step; chk("no limit", state, 7);
        fault = 1; #1; g[7] = 1; #1; chk("fault first", use_row, 0); step; fault = 0; g[7] = 0; #1; chk("fault stops", running, 0); repeat (4) step; chk("stays off", running, 0);
        off;
        // recovery, B, finish, repeat
        wr(16'h0740, 16'h0403 | (4'd8 << 6) | (4'd9 << 11)); on; g[8] = 1; step; g[8] = 0; step;
        fault = 1; g[1] = 1; #1; step; fault = 0; g[1] = 0; #1; chk("recovery", {running, state, act}, {1'b1, 4'd9, 16'h0040});
        abort = 1; g[8] = 1; step; chk("abort", {running, doe}, 0); abort = 0; repeat (3) step; chk("abort needs arm", running, 0);
        zero = 1; g[8] = 0; step; zero = 0; g[8] = 1; step; chk("zero restarts", running, 1); g[8] = 0; g[2] = 1; step; #1; chk("B", use_row, 2); step; g[2] = 0; #1;
        chk("B commit", {state, act}, {4'd2, 16'h0100}); step; step; chk("in 3", state, 3); step; g[4] = 1; #1; chk("finish use", use_row, 2); step; g[4] = 0; #1;
        chk("finished", {running, act}, {1'b0, 16'h8000}); step; chk("finish once", act, 0); chk("safe", {doe, sh_en}, {2'b00, 4'hD});
        g[8] = 1; step; chk("repeat", running, 1); clear = 1; step; clear = 0; step; chk("clear", {running, du, sh_en}, {1'b0, 2'b00, 4'hF});
        off;
        // fault destination of the state itself
        desc(0, 16'hB000, 0, 0); desc(11, 0, 0, 0); wr(16'h0740, 16'hCC01); on; step; step; fault = 1; step; fault = 0; #1; chk("own fault state", {running, state}, {1'b1, 4'd11});
        off;
        // chain of 16 states, one per clock
        for (i = 0; i < 16; i = i + 1) desc(i, 0, tr(0, i + 1, 0), 0);
        wr(16'h0740, 16'h0001); on; step;
        for (i = 0; i < 40; i = i + 1) begin chk("chain", state, i % 16); step; end
        $display("seq: %0d checks, %0d errors", checks, errors); if (errors != 0) $display("FAILED"); $finish;
    end
endmodule
