// Random version 3 programs (upper half 0): the new state machine must equal the old one in every clock.
// Each machine reads its own program memory with its own PC. Everything else is the same random input.
`timescale 1ns/1ps
`default_nettype none
module tb_equiv;
    reg clk = 0, rst_n = 0;
    always #5 clk = ~clk;
    integer seed, clocks, n, bad = 0, runs = 0, errs = 0, k;
    integer opcnt [0:7];

    reg [15:0] mem [0:63];
    reg en = 0, rst_sm = 0, rst_cfg = 0, dbg = 0, frz = 0, cfg_we = 0;
    reg [31:0] pins = 0;
    reg [12:0] chg = 0;
    reg [15:0] txd = 0, cfg_data = 0;
    reg txe = 0, txf = 0, rxf = 0;
    reg [1:0] irq = 0;
    reg [3:0] cfg_sel = 0;

    // outputs: halted err pc pm pv dm dv pop rxd push iset iclr x y osr isr crc cnt busy fresh slot
    localparam W = 1+5+6+128+1+16+1+4+96+2+2;
    wire [W-1:0] oa, ob;
    wire [5:0] pca, pcb;
    `define PORTS(o, p) \
        .clk(clk), .rst_n(rst_n), .en(en), .rst_sm(rst_sm), .rst_cfg(rst_cfg), .halted(o[0]), .err_code(o[5:1]), .pc_o(p), .instr(mem[p]), \
        .pins_in(pins), .pins_chg(chg), .pin_mask(o[43:12]), .pin_val(o[75:44]), .dir_mask(o[107:76]), .dir_val(o[139:108]), \
        .txq_data(txd), .txq_empty(txe), .txq_full(txf), .txq_pop(o[140]), .rxq_data(o[156:141]), .rxq_full(rxf), .rxq_push(o[157]), \
        .irq_flags(irq), .irq_set(o[159:158]), .irq_clr(o[161:160]), .x_o(o[177:162]), .y_o(o[193:178]), .osr_o(o[209:194]), .isr_o(o[225:210]), \
        .crc_o(o[241:226]), .cnt_o(o[257:242]), .busy_o(o[259:258]), .fresh(o[260]), .slot(o[261]), .dbg_stop(dbg), .freeze(frz), \
        .cfg_we(cfg_we), .cfg_sel(cfg_sel), .cfg_data(cfg_data)
    assign oa[11:6] = pca;
    assign ob[11:6] = pcb;
    pio_sm_v3 u_old (`PORTS(oa, pca));

    wire [3:0] gid, tid;
    wire g_pass, g_adm, g_use, g_done, g_fail, g_wait, aux_wrap;
    wire [3:0] tmr;
    wire [15:0] g_limit, aux;
    pio_sm u_new (`PORTS(ob, pcb), .ext(16'd0), .gid(gid), .g_pass(g_pass), .tid(tid), .g_limit(g_limit), .g_adm(g_adm), .g_use(g_use),
        .g_done(g_done), .g_fail(g_fail), .g_wait(g_wait), .tmr_restart(tmr), .aux_o(aux), .aux_wrap(aux_wrap),
        .ls_on(1'b0), .ls_go_rx(txd[0]), .ls_go_tx(txd[1]), .ls_load(txd[2]), .ls_bit(txd[3]), .ls_take(txd[4]), .ls_crc_start(txd[5]),
        .ls_ev(), .ls_rx_bit(), .ls_end(), .ls_err(), .ls_crc_ok(), .ls_crc(), .ls_room());
    wire p1;
    wire [15:0] l1;
    guard_unit u_g (.clk(clk), .rst_n(rst_n), .clear(1'b0), .cfg_we(1'b0), .cfg_addr(16'd0), .cfg_data(16'd0), .cfg_hit(), .cfg_word(),
        .bad(), .bad_at(), .live(1'b1), .zero(1'b0), .ev({txd, txd, txd, txd}), .sm_gid({4'd0, gid}), .sm_pass({p1, g_pass}),
        .sm_tid({4'd0, tid}), .sm_limit({l1, g_limit}), .sm_adm({1'b0, g_adm}), .sm_use({1'b0, g_use}), .sm_done({1'b0, g_done}),
        .sm_fail({1'b0, g_fail}), .sq_gid(8'd0), .sq_pass(), .sq_use(2'd0), .sq_tid(4'd0), .sq_limit(), .vec(), .over());

    function [15:0] rnd(input integer dummy); rnd = $random(seed) >>> 4; endfunction
    function [15:0] rinstr(input integer dummy);
        reg [15:0] a, b;
        begin
            a = rnd(0); b = rnd(0);
            if (b[1:0] != 0) a[12:8] = a[12:8] & {3'b100, b[3:2]};          // mostly short delays
            if (a[15:13] == 3'b110 && a[7:5] == 3'b100 && b[6:4] != 0) a[7:5] = 3'b110;   // few ERROR n
            if (b[9:7] == 0) a = {3'b110, a[12:8], 6'b110000, a[1:0]};      // line commands
            if (b[9:7] == 1) a = {b[10] ? 3'b010 : 3'b011, a[12:8], b[10] ? 3'b100 : 3'b111, a[4:0]};    // IN / OUT LINE
            rinstr = a;
        end
    endfunction

    task setting(input [3:0] s, input [15:0] d);
        begin
            @(negedge clk); cfg_we = 1; cfg_sel = s; cfg_data = d; #4 check;
            @(negedge clk); cfg_we = 0;
        end
    endtask
    task check;
        if (oa !== ob || g_wait || tmr != 0 || aux != 0 || aux_wrap) begin
            bad = bad + 1;
            if (bad < 5) $display("DIFF t=%0t pc %0d/%0d instr %h\n old %h\n new %h", $time, pca, pcb, mem[pca], oa, ob);
        end
    endtask
    task program;
        reg [15:0] r;
        begin
            for (k = 0; k < 64; k = k + 1) mem[k] = rinstr(0);
            r = rnd(0); setting(0, r[3:0] == 0 ? {12'd0, r[7:4]} : {14'd0, r[5:4]});
            setting(1, rnd(0));  setting(2, rnd(0)); setting(3, rnd(0) & 16'h1F3F); setting(5, rnd(0));
            setting(6, rnd(0));  r = rnd(0); setting(7, r[4] ? {12'd0, r[3:0]} : 16'd0); setting(8, rnd(0));
            r = rnd(0); setting(9, {12'd0, r[3:0]}); r = rnd(0); setting(10, {13'd0, r[2:0]});
            r = rnd(0); if (r[9:8] == 3) r[9] = 0; setting(11, r);          // code 3 (HDLC) is new
            setting(12, rnd(0)); setting(13, rnd(0)); setting(14, rnd(0));
            r = rnd(0); setting(15, r); setting(4, rnd(0));
            @(negedge clk); rst_sm = 1; #4 check; @(negedge clk); rst_sm = 0; en = 1;
        end
    endtask

    reg [31:0] q;
    initial begin
        if (!$value$plusargs("seed=%d", seed)) seed = 1;
        if (!$value$plusargs("clocks=%d", clocks)) clocks = 100000;
        for (k = 0; k < 8; k = k + 1) opcnt[k] = 0;
        for (k = 0; k < 64; k = k + 1) mem[k] = 0;
        repeat (3) @(negedge clk); rst_n = 1;
        for (n = 0; n < clocks; n = n + 1) begin
            if (n % 400 == 0) program;
            @(negedge clk);
            q = $random(seed);
            chg = $random(seed); if (q[1:0] != 0) chg = 0;
            if (q[3:2] == 0) pins = $random(seed);
            txd = $random(seed); txe = q[5:4] == 0; txf = q[6]; rxf = q[8:7] == 0;
            if (q[10:9] == 0) irq = q[12:11];
            dbg = q[15:13] == 0; frz = q[18:16] == 0; en = q[25:19] != 0;
            rst_sm = q[31:26] == 0 && q[1]; rst_cfg = 0;
            cfg_we = 0;
            if (q[31:26] == 1 || (oa[0] && q[28:26] == 2)) begin cfg_we = 1; cfg_sel = 4; cfg_data = $random(seed); end
            if (q[31:26] == 3 && q[2:0] == 0) rst_cfg = 1;
            #4 check;
            if (u_old.exec) begin runs = runs + 1; opcnt[u_old.op] = opcnt[u_old.op] + 1; if (u_old.raise) errs = errs + 1; end
        end
        if (bad == 0) $display("EQUAL seed %0d: %0d clocks, %0d executed ticks (%0d errors), per opcode %0d %0d %0d %0d %0d %0d %0d %0d", seed, clocks, runs, errs,
            opcnt[0], opcnt[1], opcnt[2], opcnt[3], opcnt[4], opcnt[5], opcnt[6], opcnt[7]);
        else $display("FAIL: %0d differing clocks", bad);
        $finish;
    end
endmodule
