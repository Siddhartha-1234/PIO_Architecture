// SPDX-FileCopyrightText: © 2026 Siddhartha
// SPDX-License-Identifier: Apache-2.0
//
// v3_core: everything version 3 adds next to the two state machines, wired together.
//
//   v3_config    settings, check, commit, arm           event_bank   edges of the inputs
//   fifo_route   RX of one machine -> TX of the other   irq_service  attention on the idle MISO
//   and, if FABRIC is not 0: 2 x flex_timer, 2 x flex_shifter, trigger_mux, flex_lut, 2 x match, deadline, pin_owner
//
// After a reset nothing here does anything, and the chip behaves as version 2.1.
//
// Queue ends. Every transmit queue has one producer (host or route) and one consumer (state machine or shifter), every
// receive queue one producer (state machine or shifter) and one consumer (host or route). They are fixed by the commit.

`default_nettype none

module v3_core #(
    parameter FABRIC = 1
) (
    input  wire         clk,
    input  wire         rst_n,

    // Host
    input  wire         clean,
    input  wire         x_we,
    input  wire         x_rd,
    input  wire [15:0]  x_addr,
    input  wire [15:0]  x_data,
    output wire [15:0]  x_word,
    input  wire         ctl,
    input  wire [7:0]   x_op,
    input  wire [1:0]   dbg_cmd,
    input  wire         ev_ack,
    input  wire         denied,
    input  wire         bad_frame,
    output wire         attn,
    output wire [1:0]   rev,
    output wire [1:0]   tx_block,       // not the host's
    output wire [1:0]   rx_block,

    // State machines
    input  wire [1:0]   run,
    input  wire [1:0]   sm_rst,
    input  wire [1:0]   sm_halted,
    input  wire [11:0]  sm_pc,
    input  wire [1:0]   sm_fresh,
    input  wire [1:0]   sm_slot,
    input  wire [1:0]   sm_wait,        // waiting or in a delay
    input  wire [15:0]  sm_err,
    output wire [1:0]   dbg_stop,
    output wire [1:0]   dbg_halted,
    output wire [1:0]   sm_freeze,
    input  wire [14:0]  sm_writes,      // pins a state machine writes in this clock

    // Queues
    input  wire [31:0]  txq_data,
    input  wire [1:0]   txq_empty,
    input  wire [1:0]   txq_full,
    input  wire [7:0]   txq_level,
    input  wire [1:0]   rxq_empty,
    input  wire [1:0]   rxq_full,
    input  wire [7:0]   rxq_level,
    input  wire [1:0]   q_clr,          // the host empties the queues of these state machines
    input  wire [1:0]   rx_accept,      // a word enters the receive queue ...
    input  wire [31:0]  rx_word,        // ... this one
    output wire [1:0]   rt_tx_push,     // route: push rxq_data of the other machine
    output wire [1:0]   rt_rx_pop,
    output wire [1:0]   rt_tx_clr,
    output wire [1:0]   rt_rx_clr,
    output wire [1:0]   sh_tx_own,      // the shifter takes the words of this transmit queue
    output wire [1:0]   sh_tx_pop,
    output wire [1:0]   sh_rx_own,      // the shifter fills this receive queue
    output wire [1:0]   sh_rx_push,
    output wire [31:0]  sh_rx_word,

    // IRQ flags
    input  wire [1:0]   irq_flags,
    output wire [1:0]   irq_set,

    // Pins
    input  wire [31:0]  pins_in,
    input  wire [12:0]  view,
    input  wire [12:0]  view_old,
    output wire         flt_on,
    output wire [38:0]  flt_len,
    output wire [14:0]  own,
    output wire [14:0]  own_out,
    output wire [7:0]   own_oe,
    output wire         own_release
);
    wire         live, armed, ending, abort, zero, idle;
    wire [1:0]   route;
    wire [15:0]  attn_mask;
    wire [55:0]  edges;
    wire [159:0] tim;
    wire [31:0]  shf;
    wire [3:0]   shf_role;
    wire [111:0] lut_cfg;
    wire [63:0]  lut_tab;
    wire [71:0]  mat;
    wire [67:0]  ddl;
    wire [13:0]  bp;
    wire         dbg_freeze, dbg_pop;
    wire [31:0]  moves, now;
    wire [15:0]  events;
    wire [255:0] stat;

    v3_config #(.FABRIC(FABRIC)) u_cfg (
        .clk (clk), .rst_n (rst_n), .clean (clean), .sm_run (|run),
        .we (x_we), .addr (x_addr), .wdata (x_data), .rd (x_rd), .rdata (x_word), .ctl (ctl), .ctl_op (x_op),
        .live (live), .armed (armed), .ending (ending), .abort (abort), .zero (zero), .idle (idle),
        .route (route), .attn_mask (attn_mask), .rev (rev), .flt (flt_len), .edges (edges), .tim (tim), .shf (shf),
        .shf_role (shf_role), .lut_cfg (lut_cfg), .lut_tab (lut_tab), .mat (mat), .ddl (ddl), .bp (bp),
        .dbg_freeze (dbg_freeze), .dbg_pop (dbg_pop),
        .events (events), .moves (moves), .now (now), .stat (stat)
    );
    assign flt_on      = live;
    assign own_release = abort;

    // ------------------------------------------------------------------
    // Debugger
    // ------------------------------------------------------------------
    wire [1:0]  dbg_st [0:1];
    wire [1:0]  dbg_why [0:1];
    wire        pause = dbg_freeze && (|dbg_halted);    // freeze mode: everything the engine drives stands still
    reg         moved;                                  // ... but the outside world went on
    wire _unused_err = &{sm_err[13:8], sm_err[5:0], 1'b0};
    genvar s;
    generate
        for (s = 0; s < 2; s = s + 1) begin : g_dbg
            debug_ctrl u_dbg (
                .clk (clk), .rst_n (rst_n), .clr (clean), .sm_rst (sm_rst[s]), .cmd (dbg_cmd[s]), .op (x_op[1:0]),
                .bp_on (bp[s*7 + 6]), .bp (bp[s*7 +: 6]), .pc (sm_pc[s*6 +: 6]), .fresh (sm_fresh[s]), .slot (sm_slot[s]),
                .stop (dbg_stop[s]), .halted (dbg_halted[s]), .state (dbg_st[s]), .why (dbg_why[s])
            );
            assign sm_freeze[s] = pause && !dbg_halted[s];
        end
    endgenerate
    always @(posedge clk or negedge rst_n) begin
        if (!rst_n)                       moved <= 1'b0;
        else if (clean || !(|dbg_halted)) moved <= 1'b0;
        else if (view != view_old)        moved <= 1'b1;
    end

    // ------------------------------------------------------------------
    // Edges, route, attention
    // ------------------------------------------------------------------
    wire [7:0] pulse, level, pend, over;
    wire [7:0] dropped;
    event_bank u_ev (
        .clk (clk), .rst_n (rst_n), .on (armed), .clr (clean || zero), .cfg (edges), .view (view), .view_d (view_old),
        .ack (ev_ack ? x_data[7:0] : 8'd0), .pulse (pulse), .level (level), .pend (pend), .over (over)
    );
    fifo_route u_route (
        .clk (clk), .rst_n (rst_n), .zero (zero || clean), .go (armed && !abort && !pause), .route (route),
        .rx_empty (rxq_empty), .tx_full (txq_full), .rx_level (rxq_level), .tx_level (txq_level), .clr_in (q_clr),
        .rx_pop (rt_rx_pop), .tx_push (rt_tx_push), .rx_clr (rt_rx_clr), .tx_clr (rt_tx_clr),
        .moves (moves), .dropped (dropped)
    );
    // The debugger keeps the received words of a stopped machine, unless the host asks for them (0502 bit 1)
    assign rx_block = route | (dbg_halted & {2{!dbg_pop}});
    assign tx_block = {route[0], route[1]};
    irq_service u_attn (
        .clk (clk), .rst_n (rst_n), .on (live), .mask (attn_mask), .rx_level (rxq_level), .tx_level (txq_level),
        .rx_block (rx_block), .tx_block (tx_block), .event_any (|events), .irq_any (|irq_flags),
        .stop_any (|{sm_err[15:14], sm_err[7:6], dbg_halted}), .attn (attn)
    );

    // ------------------------------------------------------------------
    // Event flags (status word 8003, cleared by command 16). A new event wins over a clear.
    // ------------------------------------------------------------------
    wire       m0_hit, m1_hit, dl_late, sh_fault;
    reg  [6:0] flag;                    // bits 9 to 15
    // A register here cuts the long path program memory -> decoder -> pins -> flag. The flag comes one clock later
    reg  [14:0] wrong_pin;
    always @(posedge clk or negedge rst_n) begin
        if (!rst_n) wrong_pin <= 15'd0;
        else        wrong_pin <= clean ? 15'd0 : (sm_writes & own);
    end
    wire       trespass = |wrong_pin;
    wire [6:0] flag_set = {bad_frame, denied, sh_fault, trespass, dl_late, m1_hit, m0_hit};
    assign events = {flag, |over, pend};
    always @(posedge clk or negedge rst_n) begin
        if (!rst_n)     flag <= 7'd0;
        else if (clean) flag <= 7'd0;
        else            flag <= (flag & ~(ev_ack ? x_data[15:9] : 7'd0)) | flag_set;
    end

    // ------------------------------------------------------------------
    // Timers, shifters, logic, match, deadline
    // ------------------------------------------------------------------
    wire [15:0] missed;                 // timer 1, timer 0
    wire [15:0] ddl_due, ddl_start;
    wire [7:0]  ddl_missed;
    wire [63:0] stamp;
    wire [1:0]  cap_new, cap_lost, t_busy, sh_busy;
    wire [3:0]  lut_state;

    generate if (FABRIC != 0) begin : g_fab
        wire [1:0]  t_start, t_lead, t_trail, t_last, t_done, t_sclk, t_sel, t_trig, t_lvl;
        wire [1:0]  s_ready, s_need, s_drain, s_done, s_fault, s_txd, s_pop, s_push;
        wire [31:0] s_din;
        wire [1:0]  hit_now;
        reg  [1:0]  hit_q;          // the word is compared in one clock, the hit is used in the next: otherwise the longest path of
                                    // the chip would go on from here through the tables and the IRQ flags
        always @(posedge clk or negedge rst_n) begin
            if (!rst_n)      hit_q <= 2'b00;
            else if (clean)  hit_q <= 2'b00;
            else if (!pause) hit_q <= hit_now;
        end
        wire [1:0]  hit = hit_q & {2{!pause}};      // a hit just before a freeze waits for the end of the freeze
        wire        dl_fire;
        wire [1:0]  is_tx = {shf_role[3:2] == 2'd1, shf_role[1:0] == 2'd1};
        wire [1:0]  is_rx = {shf_role[3:2] == 2'd2, shf_role[1:0] == 2'd2};
        wire [1:0]  used  = {shf_role[3:2] != 2'd0, shf_role[1:0] != 2'd0};
        wire [1:0]  s_ext = {shf[16 + 11], shf[11]};
        wire [1:0]  s_tim = {shf[16 + 10], shf[10]};
        wire [1:0]  s_que = {shf[16 + 12], shf[12]};
        wire [1:0]  cap_rd = {x_rd && (x_addr == 16'h800E), x_rd && (x_addr == 16'h800C)};

        for (s = 0; s < 2; s = s + 1) begin : g_tim
            wire [79:0] c = tim[s*80 +: 80];
            // Shifters that run on this timer. A trigger never starts it before they are ready
            wire [1:0]  mine = {used[1] && !s_ext[1] && (s_tim[1] == s), used[0] && !s_ext[0] && (s_tim[0] == s)};
            trigger_mux u_tr (
                .sel (c[64:61]), .deadline (dl_fire && (ddl[65] == s)), .other_done (t_done[1 - s]), .state (lut_state),
                .pulse (pulse), .trig (t_trig[s]), .level (t_lvl[s])
            );
            flex_timer u_t (
                .clk (clk), .rst_n (rst_n), .armed (armed), .abort (abort), .ending (ending), .freeze (pause),
                .mode (c[2:0]), .half (c[18:3]), .toggles (c[34:19]), .lead (c[52:45]), .hold (c[60:53]),
                .trig (t_trig[s]), .trig_lvl (t_lvl[s]),
                .ready (&(s_ready | ~mine)), .wait_word (|(s_need & mine)), .draining (|(s_drain & mine)),
                .now (now), .cap_read (cap_rd[s]),
                .busy (t_busy[s]), .start (t_start[s]), .e_lead (t_lead[s]), .e_trail (t_trail[s]), .e_last (t_last[s]),
                .done (t_done[s]), .sclk (t_sclk[s]), .sel (t_sel[s]), .missed (missed[s*8 +: 8]),
                .stamp (stamp[s*32 +: 32]), .cap_new (cap_new[s]), .cap_lost (cap_lost[s])
            );
            wire _unused = &{c[44:35], c[79:65], 1'b0};
        end

        for (s = 0; s < 2; s = s + 1) begin : g_shf
            wire [15:0] c = shf[s*16 +: 16];
            wire        t = c[10];
            wire        x = c[11];
            wire _unused = &{c[14], 1'b0};        // open drain: see pin_owner
            flex_shifter u_s (
                .clk (clk), .rst_n (rst_n), .armed (armed), .abort (abort), .freeze (pause),
                .role (shf_role[s*2 +: 2]), .width (c[4:0]), .ext (x), .lsb (c[13]), .idle_lvl (c[15]),
                .cpha (!x && tim[(t ? 80 : 0) + 66]),
                .start   (x ? pulse[2] : t_start[t]), .e_lead (x ? pulse[0] : t_lead[t]),
                .e_trail (x ? pulse[1] : t_trail[t]), .e_last (!x && t_last[t]), .t_done (!x && t_done[t]),
                .rxd (pins_in[c[9:5]]),
                .q_empty (txq_empty[c[12]]), .q_data (c[12] ? txq_data[31:16] : txq_data[15:0]), .q_pop (s_pop[s]),
                .q_full (rxq_full[c[12]]), .q_push (s_push[s]), .q_din (s_din[s*16 +: 16]),
                .ready (s_ready[s]), .need (s_need[s]), .draining (s_drain[s]), .done (s_done[s]), .fault (s_fault[s]),
                .txd (s_txd[s]), .busy (sh_busy[s])
            );
        end
        assign sh_fault = |s_fault;

        // Queue ends of the shifters
        wire [1:0] sh_hold;
        for (s = 0; s < 2; s = s + 1) begin : g_q
            wire [1:0] here = {s_que[1] == s, s_que[0] == s};
            assign sh_tx_own[s]  = live && (|(is_tx & here));
            assign sh_rx_own[s]  = live && (|(is_rx & here));
            assign sh_tx_pop[s]  = |(s_pop & here);
            assign sh_hold[s]    = armed && (|(is_tx & here & s_ready));
            assign sh_rx_push[s] = |(s_push & here);
            assign sh_rx_word[s*16 +: 16] = (is_rx[1] && here[1]) ? s_din[31:16] : s_din[15:0];
        end

        for (s = 0; s < 2; s = s + 1) begin : g_mat
            wire [35:0] c = mat[s*36 +: 36];
            wire _unused = &{c[35:34], 1'b0};     // IRQ flags: see irq_set
            match u_m (.on (live && c[33]), .value (c[15:0]), .mask (c[31:16]), .src (c[32]), .accept (rx_accept),
                       .word (rx_word), .hit (hit_now[s]));
        end
        assign {m1_hit, m0_hit} = hit;

        deadline u_dl (
            .clk (clk), .rst_n (rst_n), .armed (armed && !abort), .freeze (pause), .on (ddl[64]), .first (ddl[31:0]),
            .period (ddl[63:32]), .busy (t_busy[ddl[65]]), .started (t_start[ddl[65]]), .now (now), .fire (dl_fire),
            .late (dl_late), .missed (ddl_missed), .t_due (ddl_due), .t_start (ddl_start)
        );

        // A word waits to be sent: in the queue, or already in the holding register of the shifter
        wire [1:0] has_word = ~txq_empty | sh_hold;
        wire [1:0] lut_irq;
        flex_lut u_lut (
            .clk (clk), .rst_n (rst_n), .armed (armed), .freeze (pause), .cfg (lut_cfg), .truth (lut_tab),
            .sig ({!rxq_empty[0], sm_err[15] | dbg_halted[1], sm_err[7] | dbg_halted[0], s_done, t_done, irq_flags,
                   dl_fire, hit, t_busy, !rxq_full[1], !rxq_full[0], has_word, 4'd0, 2'b10}),
            .pulse (pulse), .level (level), .state (lut_state), .irq_set (lut_irq)
        );
        // Flags for the programs and the host: tables, match units (bits 2, 3 of their control word), deadline
        assign irq_set = lut_irq |
                         ({2{hit[0]}} & mat[35:34]) | ({2{hit[1]}} & mat[71:70]) | ({2{dl_fire}} & ddl[67:66]);

        pin_owner u_own (
            .live (live),
            .pin  ({shf[16 + 5 +: 5], shf[5 +: 5], tim[80 + 40 +: 5], tim[80 + 35 +: 5], tim[40 +: 5], tim[35 +: 5]}),
            .used ({is_tx, {2{tim[82:80] != 3'd0}}, {2{tim[2:0] != 3'd0}}}),
            .val  ({s_txd, t_sel[1] ^ !tim[80 + 67], t_sclk[1] ^ tim[80 + 65], t_sel[0] ^ !tim[67], t_sclk[0] ^ tim[65]}),
            .od   ({is_tx & {shf[16 + 14], shf[14]}, 4'd0}),
            .own  (own), .out (own_out), .oe (own_oe)
        );
        assign idle = (t_busy == 2'b00) && (sh_busy == 2'b00);
    end else begin : g_nofab
        reg [31:0] base;
        always @(posedge clk or negedge rst_n)
            if (!rst_n) base <= 32'd0;
            else        base <= base + 32'd1;
        assign now        = base;
        assign missed     = 16'd0;
        assign ddl_due    = 16'd0;
        assign ddl_start  = 16'd0;
        assign ddl_missed = 8'd0;
        assign stamp      = 64'd0;
        assign cap_new    = 2'd0;
        assign cap_lost   = 2'd0;
        assign t_busy     = 2'd0;
        assign sh_busy    = 2'd0;
        assign lut_state  = 4'd0;
        assign {m1_hit, m0_hit, dl_late, sh_fault} = 4'd0;
        assign sh_tx_own  = 2'd0;
        assign sh_tx_pop  = 2'd0;
        assign sh_rx_own  = 2'd0;
        assign sh_rx_push = 2'd0;
        assign sh_rx_word = 32'd0;
        assign irq_set    = 2'd0;
        assign own        = 15'd0;
        assign own_out    = 15'd0;
        assign own_oe     = 8'd0;
        assign idle       = 1'b1;
        wire _unused = &{tim, shf, shf_role, lut_cfg, lut_tab, mat, ddl, txq_data, rx_accept, rx_word, pins_in, level, pulse,
                         rxq_full, txq_empty, ending, sm_err, 1'b0};
    end endgenerate

    // ------------------------------------------------------------------
    // Status words 8009 to 8017 (and 8006 in the lowest place)
    // ------------------------------------------------------------------
    wire [15:0] dbg0 = {dbg_st[0], dbg_why[0], sm_wait[0], sm_halted[0], sm_fresh[0], moved, 2'b00, sm_pc[5:0]};
    wire [15:0] dbg1 = {dbg_st[1], dbg_why[1], sm_wait[1], sm_halted[1], sm_fresh[1], moved, 2'b00, sm_pc[11:6]};
    assign stat = {16'd0,                                               // 8017
                   16'd0,                                               // 8016
                   16'd0,                                               // 8015
                   16'd0,                                               // 8014
                   {4'd0, lut_state, t_busy, sh_busy, tx_block, rx_block},      // 8013
                   {level, over},                                       // 8012
                   dbg1, dbg0,                                          // 8011, 8010
                   {cap_lost, cap_new, 4'd0, dropped},                  // 800F
                   stamp[63:32],                                        // 800E, 800D
                   stamp[31:0],                                         // 800C, 800B
                   ddl_start, ddl_due,                                  // 800A, 8009
                   {ddl_missed, missed[15:8] | missed[7:0]}};           // 8006
endmodule
