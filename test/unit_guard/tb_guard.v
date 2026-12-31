// Directed tests: two guarded state machines on one guard_unit, and a leased line unit looped back to another one.
`timescale 1ns/1ps
`default_nettype none
module tb_guard;
    reg clk = 0, rst_n = 0;
    always #5 clk = ~clk;
    integer fails = 0, tests = 0, k;
    reg [31:0] mem0 [0:63], mem1 [0:63];
    reg        memw = 0;        // the memory was changed: forget the word that was fetched ahead
    reg [1:0]  en = 0, rst_sm = 0, cfg_we = 0, dbg = 0;
    reg [3:0]  cfg_sel = 0;
    reg [15:0] cfg_data = 0;
    reg        clear = 0, gwe = 0, live = 0, zero = 0;
    reg [15:0] ga = 0;
    reg [63:0] ev = 2;
    reg        txe = 1;
    reg [1:0]  irqf = 0;

    wire [5:0]  pc0, pc1;
    wire [5:0]  fa0, fa1;       // the memory is synchronous: the word at this address comes one clock later
    reg  [31:0] i0 = 0, i1 = 0;
    always @(posedge clk) begin i0 <= mem0[fa0]; i1 <= mem1[fa1]; end
    wire [1:0]  halted, pass, adm, use_, done, fail, gw, wrap, fresh, pop;
    wire [4:0]  err0, err1;
    wire [7:0]  gid, tid;
    wire [31:0] lim;
    wire [15:0] x0, y0, x1, aux0, aux1, osr0, vec, over, word, slim;
    wire [3:0]  tmr0, tmr1;
    wire [31:0] pm0, pv0, pm1, pv1;
    wire [1:0]  iset0, iset1;
    wire        hit;
    wire [1:0]  spass;
    reg  [7:0]  sgid = 0;
    reg  [1:0]  suse = 0;
    reg  [3:0]  stid = 0;

    // line lease of machine 1 (sender) and 0 (receiver)
    reg  ls1 = 0, go1 = 0, ld = 0, lb = 0, tk1 = 0, cs1 = 0, ls0 = 0, go0 = 0, tk0 = 0, cs0 = 0;
    wire ev0, ev1, rb0, le0, le1, rm1, cok0;
    wire [15:0] lc0, lc1;
    reg  wire_ = 0, force_bad = 0;
    always @(posedge clk) if (pm1[3]) wire_ <= pv1[3];
    wire [31:0] pins = {28'd0, wire_ | force_bad, 3'b000};

    pio_sm s0 (.clk(clk), .rst_n(rst_n), .en(en[0]), .rst_sm(rst_sm[0]), .rst_cfg(1'b0), .halted(halted[0]), .err_code(err0), .pc_o(pc0), .fetch_o(fa0), .fetched(1'b1), .mem_we(memw), .q_instr(i0[15:0]), .sm_frac(16'd0),
        .pins_in(pins), .pins_chg(13'd0), .pin_mask(pm0), .pin_val(pv0), .dir_mask(), .dir_val(), .txq_data(16'hBEEF), .txq_empty(txe), .txq_full(1'b0),
        .txq_pop(pop[0]), .rxq_data(), .rxq_full(1'b0), .rxq_push(), .irq_flags(irqf), .irq_set(iset0), .irq_clr(), .x_o(x0), .y_o(y0), .osr_o(osr0), .isr_o(),
        .crc_o(), .cnt_o(), .busy_o(), .fresh(fresh[0]), .slot(), .dbg_stop(dbg[0]), .freeze(1'b0), .q_ext(i0[31:16]), .gid(gid[3:0]), .g_pass(pass[0]),
        .tid(tid[3:0]), .g_limit(lim[15:0]), .g_adm(adm[0]), .g_use(use_[0]), .g_done(done[0]), .g_fail(fail[0]), .g_wait(gw[0]), .tmr_restart(tmr0),
        .aux_o(aux0), .aux_wrap(wrap[0]), .ls_on(ls0), .ls_go_rx(go0), .ls_go_tx(1'b0), .ls_load(1'b0), .ls_bit(1'b0), .ls_take(tk0), .ls_crc_start(cs0),
        .ls_ev(ev0), .ls_rx_bit(rb0), .ls_end(), .ls_err(le0), .ls_crc_ok(cok0), .ls_crc(lc0), .ls_room(), .cfg_we(cfg_we[0]), .cfg_sel(cfg_sel), .cfg_data(cfg_data));
    pio_sm s1 (.clk(clk), .rst_n(rst_n), .en(en[1]), .rst_sm(rst_sm[1]), .rst_cfg(1'b0), .halted(halted[1]), .err_code(err1), .pc_o(pc1), .fetch_o(fa1), .fetched(1'b1), .mem_we(memw), .q_instr(i1[15:0]), .sm_frac(16'd0),
        .pins_in(pins), .pins_chg(13'd0), .pin_mask(pm1), .pin_val(pv1), .dir_mask(), .dir_val(), .txq_data(16'hBEEF), .txq_empty(txe), .txq_full(1'b0),
        .txq_pop(pop[1]), .rxq_data(), .rxq_full(1'b0), .rxq_push(), .irq_flags(irqf), .irq_set(iset1), .irq_clr(), .x_o(x1), .y_o(), .osr_o(), .isr_o(),
        .crc_o(), .cnt_o(), .busy_o(), .fresh(fresh[1]), .slot(), .dbg_stop(dbg[1]), .freeze(1'b0), .q_ext(i1[31:16]), .gid(gid[7:4]), .g_pass(pass[1]),
        .tid(tid[7:4]), .g_limit(lim[31:16]), .g_adm(adm[1]), .g_use(use_[1]), .g_done(done[1]), .g_fail(fail[1]), .g_wait(gw[1]), .tmr_restart(tmr1),
        .aux_o(aux1), .aux_wrap(wrap[1]), .ls_on(ls1), .ls_go_rx(1'b0), .ls_go_tx(go1), .ls_load(ld), .ls_bit(lb), .ls_take(tk1), .ls_crc_start(cs1),
        .ls_ev(ev1), .ls_rx_bit(), .ls_end(), .ls_err(le1), .ls_crc_ok(), .ls_crc(lc1), .ls_room(rm1), .cfg_we(cfg_we[1]), .cfg_sel(cfg_sel), .cfg_data(cfg_data));
    guard_unit g (.clk(clk), .rst_n(rst_n), .clear(clear), .cfg_we(gwe), .cfg_addr(ga), .cfg_data(cfg_data), .cfg_hit(hit), .cfg_word(word), .bad(), .bad_at(),
        .live(live), .zero(zero), .ev(ev), .sm_gid(gid), .sm_pass(pass), .sm_tid(tid), .sm_limit(lim), .sm_adm(adm), .sm_use(use_), .sm_done(done),
        .sm_fail(fail), .sq_gid(sgid), .sq_pass(spass), .sq_use(suse), .sq_tid(stid), .sq_limit(slim), .vec(vec), .over(over));

    // what the machines did since the last start
    integer nset, npush, ndone, nskip, ntmr, nwrap;
    always @(posedge clk) begin
        if (iset0[0]) nset = nset + 1;
        if (done[0]) ndone = ndone + 1;
        if (tmr0 != 0) ntmr = ntmr + 1;
        if (wrap[0]) nwrap = nwrap + 1;
    end

    task ck(input [255:0] name, input ok);
        begin tests = tests + 1; if (ok !== 1'b1) begin fails = fails + 1; $display("FAIL %0s  t=%0t pc=%0d err=%0d halted=%b vec=%h over=%h aux=%h", name, $time, pc0, err0, halted, vec, over, aux0); end end
    endtask
    task t(input integer n); repeat (n) @(negedge clk); endtask
    task gw_(input [15:0] a, input [15:0] d); begin gwe = 1; ga = a; cfg_data = d; t(1); gwe = 0; #1 ck("readback", hit && word === d); end endtask
    task sc(input integer m, input [3:0] s, input [15:0] d); begin cfg_we[m] = 1; cfg_sel = s; cfg_data = d; t(1); cfg_we = 0; end endtask
    task pulse(input integer b); begin ev[b] = 1; t(1); ev[b] = 0; end endtask
    // the memory was changed: fetch again, then start. The host also writes only while the machines are stopped
    task go(input [1:0] m); begin memw = 1; t(1); memw = 0; t(3); en = m; end endtask
    // stop, wipe memory with "JMP here", forget events
    task fresh_start;
        begin
            en = 0; dbg = 0; txe = 1; ev = 2; irqf = 0; suse = 0; rst_sm = 3; zero = 1; t(1); zero = 0; rst_sm = 0; sc(0, 4, 0); sc(1, 4, 0); rst_sm = 3; t(1); rst_sm = 0;
            for (k = 0; k < 64; k = k + 1) begin mem0[k] = {16'd0, 3'b000, 5'd0, 3'b000, k[4:0]}; mem1[k] = mem0[k]; end
            t(1); nset = 0; ndone = 0; ntmr = 0; nwrap = 0;
        end
    endtask
    function [15:0] ex(input [3:0] gd, input [1:0] m, input [3:0] tm, input c, input r, input [1:0] tr, input [1:0] cn); ex = {gd, m, tm, c, r, tr, cn}; endfunction

    localparam SETX = 16'hE020, SETY = 16'hE040, IRQ0 = 16'hC000, PULLB = 16'h80A0, PULLT = 16'h80B0, LDIX = 16'hC0E0, CRCK = 16'hC0C1, ERR3 = 16'hC083, REP9 = 16'hC0A9;
    integer a, b, c;
    reg [31:0] sent;
    integer ns, nr, ones, stuffed;
    reg [23:0] got;

    initial begin
        fresh_start; t(2); rst_n = 1; t(1);
        clear = 1; t(1); clear = 0;
        // vector: 0 sticky ev40, 1 ev42 (level), 2 sticky ev41, 3 zero   rows: 1 = bit0, 2 = bit1, 3 = bit0 & bit1 & !bit3, 4 = bit2, 5 = !bit1
        gw_(16'h0600, 16'h0068); gw_(16'h0601, 16'h002A); gw_(16'h0602, 16'h0069);
        gw_(16'h0611, 1); gw_(16'h0621, 1); gw_(16'h0612, 2); gw_(16'h0622, 2); gw_(16'h0613, 3); gw_(16'h0623, 16'h000B);
        gw_(16'h0614, 4); gw_(16'h0624, 4); gw_(16'h0615, 0); gw_(16'h0625, 2); gw_(16'h061F, 4); gw_(16'h062F, 4);
        gw_(16'h0632, 4); gw_(16'h0633, 1); gw_(16'h063F, 16'h1234);
        ga = 16'h0640; #1 ck("no hit", !hit && word == 0); ga = 16'h0610; #1 ck("row 0 reads 0", hit && word == 0);

        // not live: rows fail, row 0 passes
        fresh_start; ev[42] = 1; ev[40] = 1; sgid = 8'h02; t(2); ck("not live", spass == 2'b10 && !vec[0]); live = 1; t(1); ck("live", spass == 2'b11);

        // wait: nothing visible, then runs
        fresh_start; sc(0, 15, 16'h0025); mem0[0] = {ex(2,0,0,0,0,0,1), IRQ0 | 16'h0800}; go(1); #1;
        for (a = 0; a < 6; a = a + 1) begin ck("wait quiet", pm0 == 0 && iset0 == 0 && pc0 == 0 && fresh[0]); t(1); end
        ck("g_wait", gw[0]); ev[42] = 1; #1 ck("wait runs", iset0 == 1 && pm0[5] && pv0[5]); t(1); ck("wait over", pc0 == 1 && !gw[0] && aux0 == 1); sc(0, 15, 0);

        // skip: one tick per word, no delay; LDI skips two words, also over the wrap
        fresh_start; sc(0, 3, {2'd0, 6'd2, 2'd0, 6'd5}); mem0[0] = {ex(2,1,0,1,1,2,1), IRQ0 | 16'h0700}; mem0[1] = {ex(2,1,0,0,1,1,1), LDIX}; mem0[2] = 32'h0000E05F;
        mem0[3] = {16'd0, SETY | 16'd1}; mem0[4] = {ex(2,1,0,0,0,0,0), LDIX}; mem0[5] = 32'h0000E04A;
        go(1); t(1); ck("skip 1", pc0 == 1); t(1); ck("skip LDI", pc0 == 3); t(1); ck("one more clock", pc0 == 3 && y0 == 0); t(1); ck("next", pc0 == 4 && y0 == 1); t(1); ck("skip LDI at top-1", pc0 == 2);
        ck("skip silent", nset == 0 && ntmr == 0 && aux0 == 0 && x0 == 0 && y0 == 1);
        fresh_start; mem0[5] = {ex(2,1,0,0,0,0,0), LDIX}; sc(0, 4, 5); go(1); t(1); ck("skip LDI at top", pc0 == 3); sc(0, 3, 16'h003F);

        // timed wait: preset 2 = 4 ticks
        fresh_start; mem0[0] = {ex(2,2,2,0,0,0,1), IRQ0}; go(1); t(3); ck("3 false", !halted[0]); t(1); ck("4th false = error 7", halted[0] && err0 == 7 && pc0 == 0 && nset == 0 && aux0 == 0);
        fresh_start; mem0[0] = {ex(2,2,2,0,0,0,1), IRQ0}; go(1); t(3); ev[42] = 1; t(1); ck("true on last tick", !halted[0] && nset == 1 && pc0 == 1 && err0 == 0);
        fresh_start; mem0[0] = {ex(2,2,3,0,0,0,1), IRQ0}; go(1); t(1); ck("N=1", halted[0] && err0 == 7);
        // the instruction's own time limit starts at admission
        fresh_start; sc(0, 7, 3); mem0[0] = {ex(2,2,2,0,0,0,1), PULLT}; go(1); t(3); ev[42] = 1; t(1); ev[42] = 0; ck("admitted", !fresh[0]); t(1); ck("own limit 2", !halted[0]);
        t(1); ck("own limit 3", halted[0] && err0 == 1 && aux0 == 0); sc(0, 7, 0);
        // fault, with an error handler
        fresh_start; mem0[0] = {ex(2,3,0,0,1,1,1), IRQ0}; go(1); t(1); ck("fault", halted[0] && err0 == 8 && nset == 0 && aux0 == 0);
        fresh_start; sc(0, 5, 8); sc(0, 6, 20); mem0[0] = {ex(2,3,0,0,0,0,0), IRQ0}; go(1); t(1); ck("fault jump", !halted[0] && err0 == 8 && pc0 == 20); sc(0, 5, 0);

        // one-clock pulse on a level selector admits a blocking PULL, which then stalls; C R count at completion only
        fresh_start; mem0[0] = {ex(3,0,0,1,1,3,2), PULLB}; go(1); pulse(40); t(1); ck("half true", fresh[0] && vec[0]); pulse(42);
        ck("remembered", !fresh[0] && !gw[0] && !vec[0]); t(5); ck("stall: no extras", ntmr == 0 && aux0 == 0 && ndone == 0); txe = 0; #1 ck("done strobe", done[0]); t(1);
        ck("extras", tmr0 == 4'b1000 && aux0 == 16'hFFFF && wrap[0] && osr0 == 16'hBEEF && pc0 == 1); t(1); ck("one clock", tmr0 == 0 && !wrap[0]); t(5); ck("once", nwrap == 1 && ntmr == 1 && !vec[0] && over == 0);

        // counter
        fresh_start; mem0[0] = {ex(0,0,0,0,0,0,2), SETX}; mem0[1] = {ex(0,0,0,0,0,0,1), SETX}; mem0[2] = {ex(0,0,0,0,0,0,1), 16'h0023}; mem0[3] = {ex(0,0,0,0,0,0,3), SETX};
        go(1); t(1); ck("dec wrap", aux0 == 16'hFFFF && wrap[0]); t(1); ck("inc wrap", aux0 == 0 && wrap[0]); t(1); ck("inc", aux0 == 1 && !wrap[0]); t(1); ck("jump: one more clock", aux0 == 1 && pc0 == 3); t(1); ck("clear", aux0 == 0 && !wrap[0]);

        // LDI: extras when the constant lands; a constant with an upper half is still only data
        fresh_start; mem0[0] = {ex(1,0,0,1,1,1,1), LDIX}; mem0[1] = {ex(5,3,0,1,1,2,2), 16'hABCD}; ev[42] = 1; go(1); pulse(40); t(1);
        ck("LDI first word", x0 == 0 && aux0 == 0 && tmr0 == 0 && !vec[0]); t(1); ck("LDI lands", x0 == 16'hABCD && aux0 == 1 && tmr0 == 4'b0010 && pc0 == 2);

        // reservation: newer event kept, a third one overruns
        fresh_start; mem0[0] = {ex(1,0,0,1,0,0,0), PULLB}; go(1); pulse(40); t(1); ck("reserved", !vec[0] && !fresh[0]); pulse(40); ck("newer", vec[0] && !over[0]); pulse(40); ck("overrun", vec[0] && over[0]);
        txe = 0; t(2); ck("newer stays", vec[0] && pc0 == 1);
        // restart in the middle: given back; with a newer one: overrun
        fresh_start; mem0[0] = {ex(1,0,0,1,0,0,1), PULLB}; go(1); pulse(40); t(1); en = 0; rst_sm = 1; t(1); rst_sm = 0; ck("given back", vec[0] && !over[0] && aux0 == 0);
        t(3); go(1); t(1); ck("taken again", !vec[0]); pulse(40); en = 0; sc(0, 4, 0); ck("given back twice", vec[0] && over[0]);
        // timeout of the PULL gives it back
        fresh_start; sc(0, 7, 3); mem0[0] = {ex(1,0,0,1,1,0,1), PULLT}; go(1); pulse(40); t(5); ck("timeout gives back", halted[0] && err0 == 1 && vec[0] && !over[0] && ntmr == 0 && aux0 == 0); sc(0, 7, 0);
        // failure at the tick of admission: CRC CHECK (crc 0, residue 1), ERROR n
        fresh_start; sc(0, 14, 1); mem0[0] = {ex(1,0,0,1,1,0,1), CRCK}; go(1); pulse(40); t(3); ck("check fails", halted[0] && err0 == 2 && vec[0] && !over[0] && ntmr == 0 && aux0 == 0); sc(0, 14, 0);
        fresh_start; mem0[0] = {ex(1,0,0,1,1,0,1), ERR3}; go(1); pulse(40); t(3); ck("ERROR n", halted[0] && err0 == 3 && vec[0] && ntmr == 0 && aux0 == 0);
        // arrival in the clock of the clear wins, without overrun
        fresh_start; mem0[0] = {ex(1,0,0,1,0,0,1), IRQ0}; mem0[1] = {ex(4,0,0,0,0,0,0), IRQ0}; go(1); ev[40] = 1; t(2); ev[40] = 0; ck("arrival wins", nset == 1 && vec[0] && !over[0] && aux0 == 1);
        // without C nothing is consumed; a level is never cleared
        fresh_start; mem0[0] = {ex(1,0,0,0,0,0,0), IRQ0}; mem0[1] = {ex(2,0,0,1,0,0,0), IRQ0}; ev[42] = 1; go(1); pulse(40); t(4); ck("no consume", vec[0] && vec[1] && pc0 == 2);
        // back to back at one instruction per clock: the second guard sees the flag cleared
        fresh_start; mem0[0] = {ex(1,0,0,1,0,0,1), SETX}; mem0[1] = {ex(1,1,0,1,0,0,1), IRQ0}; go(1); pulse(40); t(2); ck("consumed at once", pc0 == 2 && nset == 0 && aux0 == 1);
        // IRQ wait: flag set at the first tick, extras when it is cleared
        fresh_start; mem0[0] = {ex(1,0,0,1,0,0,1), 16'hC020}; go(1); pulse(40); irqf = 1; t(4); ck("irq wait", nset == 1 && aux0 == 0 && !fresh[0]); irqf = 0; t(1); ck("irq done", aux0 == 1 && pc0 == 1);
        // guarded JMP not taken: extras apply
        fresh_start; mem0[0] = {ex(0,0,0,0,1,2,1), 16'h0045}; go(1); t(1); ck("JMP not taken", pc0 == 1 && aux0 == 1 && tmr0 == 4'b0100);
        // debugger: a stop in a guard wait does not run or count, the machine stays fresh
        fresh_start; mem0[0] = {ex(2,2,2,0,0,0,0), IRQ0}; go(1); t(2); dbg = 3; ev[42] = 1; t(10); ck("dbg stop", fresh[0] && nset == 0 && !halted[0]); ev[42] = 0; dbg = 0; t(1); ck("counts on", !halted[0]); t(1); ck("4 in all", halted[0]);
        // slow divider: guard ticks, not clocks; short pulse on a level selector between ticks is not seen
        fresh_start; sc(0, 0, 5); mem0[0] = {ex(2,2,2,0,0,0,0), IRQ0}; go(1); t(1); pulse(42); t(17); ck("divider", !halted[0]); t(2); ck("divider 4 ticks", halted[0] && err0 == 7); sc(0, 0, 1);
        // a long delay before the guard is asked
        // two machines, two events; both reservations at the same time
        fresh_start; mem0[0] = {ex(1,0,0,1,0,0,1), PULLB}; mem1[0] = {ex(4,0,0,1,0,0,1), PULLB}; go(3); ev[40] = 1; ev[41] = 1; t(1); ev[41:40] = 0; t(1); ck("both", !vec[0] && !vec[2]);
        en = 2'b01; rst_sm = 2; t(1); rst_sm = 0; ck("only 1 back", !vec[0] && vec[2]); txe = 0; t(1); ck("0 done", aux0 == 1 && !vec[0] && vec[2]);
        // sequencer: consume by transition A and B, limits
        fresh_start; sgid = 8'h41; stid = 4'hF; pulse(40); pulse(41); ck("sq pass", spass == 2'b11 && slim == 16'h1234); suse = 1; t(1); ck("A", spass == 2'b10); suse = 2; t(1); suse = 0; ck("B", spass == 0 && over == 0);
        // zero forgets
        pulse(40); pulse(40); zero = 1; t(1); zero = 0; ck("zero", vec[0] == 0 && over == 0);

        // Lease: machine 1 sends through its line unit with HDLC stuffing, machine 0 receives. Both machines are stopped.
        fresh_start;
        for (a = 0; a < 2; a = a + 1) begin sc(a, 9, 8); sc(a, 10, 4); sc(a, 11, 16'h0323); sc(a, 12, 16'h1021); sc(a, 13, 16'hFFFF); end
        sent = 24'hF9_3FFE; ns = 0; nr = 0; got = 0; ones = 0; stuffed = 0;     // 5 ones, long run of ones
        ls1 = 1; ls0 = 1; cs1 = 1; cs0 = 1; t(1); cs1 = 0; cs0 = 0; go1 = 1; t(1); go1 = 0;
        force_bad = 1; t(1); go0 = 1; force_bad = 0; t(1); go0 = 0;
        for (c = 0; c < 600; c = c + 1) begin
            ld = rm1 && ns < 24; lb = sent[23 - ns]; tk0 = ev0 && nr < 24;
            if (ld) ns = ns + 1;
            if (tk0) begin got = {got[22:0], rb0}; nr = nr + 1; end
            #1 if (pm1[3]) begin
                if (ones == 5) begin stuffed = stuffed + 1; ck("stuffed 0", pv1[3] == 0); end
                ones = pv1[3] ? ones + 1 : 0;
            end
            rst_sm = {2{c == 120}};                                             // the machines' reset does not touch a leased unit
            t(1);
        end
        ld = 0; tk0 = 0; rst_sm = 0;
        ck("lease sent", ns == 24 && stuffed == 3); ck("lease CRC equal", lc0 == lc1 && lc0 != 16'hFFFF);
        // the line carries its own alignment: the receiver starts one idle bit early or late, so look for the data
        $display("lease: got %h, stuffed %0d, errors %b %b", got, stuffed, le0, le1);
        ck("lease data", got == sent[23:0] && !le1);
        // six 1s in a row: stuff error; the machine itself sees neither event nor error
        go0 = 1; t(1); go0 = 0; force_bad = 1; mem0[0] = 32'h00002000 | 32'h000000E1; go(1); a = 0;
        for (c = 0; c < 100; c = c + 1) begin tk0 = ev0; if (ev0 && !le0) a = a + 1; t(1); end
        tk0 = 0; ck("sixth 1", le0 && a == 5); ck("SM does not see it", pc0 == 0 && !halted[0] && !fresh[0]);
        ls0 = 0; t(1); ck("lease ends, SM sees it", halted[0] && err0 == 3); force_bad = 0;

        if (fails == 0) $display("ALL PASS (%0d checks)", tests); else $display("%0d of %0d checks FAILED", fails, tests);
        $finish;
    end
endmodule
