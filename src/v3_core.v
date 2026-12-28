// SPDX-FileCopyrightText: © 2026 Siddhartha
// SPDX-License-Identifier: Apache-2.0
//
// v3_core: everything versions 3 and 3.1 add next to the two state machines, wired together.
//
//   v3_config    settings, check, commit, arm           event_bank   edges of the inputs
//   fifo_route   RX of one machine -> TX of the other   irq_service  attention on the idle MISO
//   trigger_mux, flex_timer, flex_shifter, flex_lut, compare, deadline, pin_owner
//   and, each with a build switch (P_*): guard_unit, seq, gp_counters, pulse_rx, pulse_tx, manch, line_stream, eth10
//
// After a reset nothing here does anything, and the chip behaves as version 2.1.
//
// Queue ends. Every transmit queue has one producer (host or route) and one consumer (state machine or one block here),
// every receive queue one producer (state machine or one block) and one consumer (host or route). They are fixed by the
// commit, which refuses two owners (result 5, place 00FE = transmit, 00FF = receive).
//
// Events. ev[63:0] is the common catalogue (docs/v31.md). A pulse that comes from the program of a state machine passes a
// register first, so no loop through the guards is possible.

`default_nettype none

module v3_core #(
    parameter [15:0] CLK_KHZ = 16'd48000,
    parameter NT      = 4,          // timers 2..4
    parameter NS      = 4,          // shifters 2..4
    parameter ND      = 2,          // deadlines 1..2
    parameter XW      = 64,         // program words with an upper half, only told to the host
    parameter G_ROWS  = 16,         // guard rows, events, time limits
    parameter G_EVS   = 16,
    parameter G_LIMS  = 16,
    parameter S_STATES = 16,        // of the sequencer
    parameter C_CH    = 4,          // compare channels, and how many compare numbers
    parameter C_NUM   = 4,
    parameter F_BYTES = 32,         // frame buffer of the validated route, 0 = without (then also without packing and replay)
    parameter P_GUARD = 1,
    parameter P_SEQ   = 1,
    parameter P_CNT   = 1,
    parameter P_PRX   = 1,
    parameter P_PTX   = 1,
    parameter P_MANCH = 1,
    parameter P_LINE  = 1,
    parameter P_ETH   = 0           // uses the pin drivers of pulse_tx: not together with P_PTX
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

    // Guards of the state machines, index = machine
    input  wire [7:0]   sm_gid,
    output wire [1:0]   sm_pass,
    input  wire [7:0]   sm_tid,
    output wire [31:0]  sm_limit,
    input  wire [1:0]   sm_adm,
    input  wire [1:0]   sm_use,
    input  wire [1:0]   sm_done,
    input  wire [1:0]   sm_fail,
    input  wire [1:0]   sm_gwait,
    input  wire [7:0]   sm_restart,     // timers to start again
    input  wire [31:0]  sm_aux,
    input  wire [1:0]   sm_aux_wrap,

    // Line units, leased to line_stream
    output wire [1:0]   ls_on,
    output wire [1:0]   ls_go_rx,
    output wire [1:0]   ls_go_tx,
    output wire [1:0]   ls_load,
    output wire [1:0]   ls_bit,
    output wire [1:0]   ls_take,
    output wire [1:0]   ls_crc_start,
    input  wire [1:0]   ls_ev,
    input  wire [1:0]   ls_rx_bit,
    input  wire [1:0]   ls_end,
    input  wire [1:0]   ls_err,
    input  wire [1:0]   ls_crc_ok,
    input  wire [1:0]   monitor_start, monitor_feed, monitor_bit,
    output wire [31:0]  sm_frac,
    input  wire [31:0]  ls_crc,
    input  wire [1:0]   ls_room,

    // Queues
    input  wire [31:0]  txq_data,
    input  wire [1:0]   txq_empty,
    input  wire [1:0]   txq_full,
    input  wire [7:0]   txq_level,
    input  wire [31:0]  rxq_data,
    input  wire [1:0]   rxq_empty,
    input  wire [1:0]   rxq_full,
    input  wire [7:0]   rxq_level,
    input  wire [1:0]   q_clr,          // the host empties the queues of these state machines
    input  wire [1:0]   rx_accept,      // a word enters the receive queue ...
    input  wire [31:0]  rx_word,        // ... this one
    output wire [1:0]   rt_tx_push,     // route: push this ...
    output wire [31:0]  rt_tx_din,
    output wire [1:0]   rt_rx_pop,
    output wire [1:0]   rt_tx_clr,
    output wire [1:0]   rt_rx_clr,
    output wire [1:0]   rt_loop,        // replay of this transmit queue
    output wire [15:0]  rt_loop_n,
    output wire [1:0]   bk_tx_own,      // a block takes the words of this transmit queue
    output wire [1:0]   bk_tx_pop,
    output wire [1:0]   bk_rx_own,      // a block fills this receive queue
    output wire [1:0]   bk_rx_push,
    output wire [31:0]  bk_rx_word,

    // IRQ flags
    input  wire [1:0]   irq_flags,
    output wire [1:0]   irq_set,

    // Pins
    input  wire [31:0]  pins_in,
    input  wire [12:0]  view,
    input  wire [12:0]  view_old,
    input  wire [12:0]  raw,            // before the glitch filter
    output wire         flt_on,
    output wire [38:0]  flt_len,
    output wire [14:0]  own,
    output wire [14:0]  own_out,
    output wire [7:0]   own_oe,
    output wire         own_release
);
    localparam [15:0] FEATURES = {5'd0, 2'b11, (P_ETH != 0), 1'b1, (P_LINE != 0), (P_MANCH != 0), (P_PTX != 0),
                                  (P_PRX != 0), (P_CNT != 0), (P_SEQ != 0), (P_GUARD != 0)};

    wire         live, armed, ending, abort, zero, idle;
    wire [1:0]   route, route_set;
    wire [15:0]  attn_mask;
    wire [55:0]  edges;
    wire [383:0] tim;
    wire [75:0]  shf;
    wire [7:0]   shf_role;
    wire [111:0] lut_cfg;
    wire [63:0]  lut_tab;
    wire [137:0] ddl;
    wire [13:0]  bp;
    wire         dbg_freeze, dbg_pop;
    wire [31:0]  moves, now;
    wire [15:0]  events;
    wire [255:0] stat;
    wire [511:0] ext_stat;

    // Bus to the blocks that keep their own registers:
    // 0 compare, 1 guard, 2 seq, 3 counters, 4 pulse_rx, 5 pulse_tx, 6 route, 7 manch, 8 line, 9 eth10
    localparam NB = 11; // 10 frame monitor and fractional PIO divider settings
    wire             c_we, c_clr;
    wire [15:0]      c_addr, c_data;
    wire [NB-1:0]    b_hit, b_bad;
    wire [NB*16-1:0] b_word, b_at;
    reg  [15:0]      ext_word, ext_bad_at;
    wire             two_tx, two_rx;    // a queue end with two owners
    integer          i;
    always @(*) begin
        ext_word   = 16'd0;
        ext_bad_at = two_tx ? 16'h00FE : 16'h00FF;
        for (i = 0; i < NB; i = i + 1) begin
            ext_word = ext_word | (b_word[i*16 +: 16] & {16{b_hit[i]}});
            if (b_bad[i]) ext_bad_at = b_at[i*16 +: 16];
        end
    end
    // Pin drivers of these blocks: 0, 1 pulse_tx or eth10, 2 manch, 3, 4 seq
    wire [4:0]   xp_used, xp_val, xp_od;
    wire [24:0]  xp_pin;

    v3_config #(.CLK_KHZ(CLK_KHZ), .FEATURES(FEATURES), .NT(NT), .NS(NS), .ND(ND), .XW(XW), .G_ROWS(G_ROWS), .G_EVS(G_EVS),
                .S_STATES(S_STATES), .C_CH(C_CH), .F_BYTES(F_BYTES)) u_cfg (
        .clk (clk), .rst_n (rst_n), .clean (clean), .sm_run (|run),
        .we (x_we), .addr (x_addr), .wdata (x_data), .rd (x_rd), .rdata (x_word), .ctl (ctl), .ctl_op (x_op),
        .live (live), .armed (armed), .ending (ending), .abort (abort), .zero (zero), .idle (idle),
        .cfg_we_o (c_we), .cfg_addr_o (c_addr), .cfg_data_o (c_data), .clear_o (c_clr),
        .ext_hit (|b_hit), .ext_word (ext_word), .ext_bad ((|b_bad) || two_tx || two_rx), .ext_bad_at (ext_bad_at),
        .ext_stat (ext_stat), .xp_used (xp_used), .xp_pin (xp_pin),
        .route (route), .route_set (route_set), .attn_mask (attn_mask), .rev (rev), .flt (flt_len), .edges (edges), .tim (tim), .shf (shf),
        .shf_role (shf_role), .lut_cfg (lut_cfg), .lut_tab (lut_tab), .ddl (ddl), .bp (bp),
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
    wire [63:0] ev;
    wire [15:0] act;                    // actions of the sequencer
    wire [7:0]  pulse, level, pend, over;
    wire [7:0]  dropped;
    wire        fr_ok, fr_bad, fr_busy, fr_coll, wm_attn, svc_attn;
    wire [15:0] fr_status, fr_info;
    event_bank u_ev (
        .clk (clk), .rst_n (rst_n), .on (armed), .clr (clean || zero), .cfg (edges), .view (view), .view_d (view_old),
        .ack (ev_ack ? x_data[7:0] : 8'd0), .pulse (pulse), .level (level), .pend (pend), .over (over)
    );
    fifo_route #(.FB(F_BYTES)) u_route (
        .clk (clk), .rst_n (rst_n), .clear (c_clr), .cfg_we (c_we), .cfg_addr (c_addr), .cfg_data (c_data),
        .cfg_hit (b_hit[6]), .cfg_word (b_word[6*16 +: 16]), .bad (b_bad[6]), .bad_at (b_at[6*16 +: 16]),
        .zero (zero || clean), .live (live), .armed (armed), .go (armed && !abort && !pause), .route (route), .route_set (route_set), .ev (ev),
        .fr_open (act[7]), .fr_close (act[8]), .fr_drop (act[9]), .sm_ok (!(sm_err[15] || sm_err[7])),
        .rx_empty (rxq_empty), .tx_full (txq_full), .rx_level (rxq_level), .tx_level (txq_level), .rxq_data (rxq_data),
        .clr_in (q_clr), .rx_pop (rt_rx_pop), .tx_push (rt_tx_push), .tx_din (rt_tx_din),
        .rx_clr (rt_rx_clr), .tx_clr (rt_tx_clr), .loop (rt_loop), .loop_n (rt_loop_n),
        .committed (fr_ok), .discarded (fr_bad), .fr_busy (fr_busy), .collecting (fr_coll), .wm_attn (wm_attn),
        .fr_status (fr_status), .fr_info (fr_info), .moves (moves), .dropped (dropped)
    );
    // The debugger keeps the received words of a stopped machine, unless the host asks for them (0502 bit 1)
    assign rx_block = route | (dbg_halted & {2{!dbg_pop}});
    assign tx_block = {route[0], route[1]};
    irq_service u_attn (
        .clk (clk), .rst_n (rst_n), .on (live), .mask (attn_mask), .rx_level (rxq_level), .tx_level (txq_level),
        .rx_block (rx_block), .tx_block (tx_block), .event_any (|events), .irq_any (|irq_flags),
        .stop_any (|{sm_err[15:14], sm_err[7:6], dbg_halted}), .attn (svc_attn)
    );
    assign attn = svc_attn || (live && wm_attn);        // 0C09: more watermarks

    // ------------------------------------------------------------------
    // Event flags (status word 8003, cleared by command 16). A new event wins over a clear.
    // ------------------------------------------------------------------
    wire [3:0] hit;
    wire [1:0] dl_late;
    wire       sh_fault;
    reg  [6:0] flag;                    // bits 9 to 15
    // A register here cuts the long path program memory -> decoder -> pins -> flag. The flag comes one clock later
    reg  [14:0] wrong_pin;
    always @(posedge clk or negedge rst_n) begin
        if (!rst_n) wrong_pin <= 15'd0;
        else        wrong_pin <= clean ? 15'd0 : (sm_writes & own);
    end
    wire       trespass = |wrong_pin;
    wire [6:0] flag_set = {bad_frame, denied, sh_fault, trespass, |dl_late, hit[1], hit[0]};
    assign events = {flag, |over, pend};
    always @(posedge clk or negedge rst_n) begin
        if (!rst_n)     flag <= 7'd0;
        else if (clean) flag <= 7'd0;
        else            flag <= (flag & ~(ev_ack ? x_data[15:9] : 7'd0)) | flag_set;
    end

    // More flags of version 3.1 (status word 8112): stay until the next arm
    wire       sq_timeout, prx_bad, ptx_starved, mc_err, ln_err, et_err;
    reg        fault_q;                 // a hardware fault, one clock later. Not a time limit of the sequencer itself
    reg  [9:0] more;
    always @(posedge clk or negedge rst_n) begin
        if (!rst_n) begin
            fault_q <= 1'b0;
            more    <= 10'd0;
        end else begin
            fault_q <= armed && (sh_fault || trespass || (|dl_late) || mc_err || ln_err || et_err);
            if (zero || clean) more <= 10'd0;
            else more <= more | {sm_aux_wrap, fr_bad, et_err, ln_err, mc_err, ptx_starved, prx_bad, sq_timeout, fault_q};
        end
    end

    // ------------------------------------------------------------------
    // Timers. c = {fraction, 11'd0, trig[4], flags, trig[3:0], hold, lead, select pin, clock pin, toggles, half, mode}
    // ------------------------------------------------------------------
    wire [3:0]   t_busy, t_start, t_lead, t_trail, t_last, t_done, t_sclk, t_sel, t_used, t_cpha, t_cpol, t_spol;
    wire [31:0]  missed;
    wire [127:0] stamp;
    wire [3:0]   cap_new, cap_lost;
    wire [3:0]   s_ready, s_held, s_need, s_drain, s_done, s_fault, s_lost, s_txd, s_pop, s_push, sh_busy;
    wire [63:0]  s_din;
    wire [3:0]   is_tx, is_rx, s_ext, s_que;
    wire [7:0]   s_tim;                 // timer number of each shifter
    wire [1:0]   dl_fire;
    wire [3:0]   lut_state;
    wire [3:0]   sh_en;                 // the sequencer lets this shifter work
    wire [3:0]   cap_rd = {4{x_rd}} & {x_addr == 16'h8107, x_addr == 16'h8105, x_addr == 16'h800E, x_addr == 16'h800C};
    wire [1:0]   d0_t = {ddl[68], ddl[65]};             // timer of each deadline
    wire [1:0]   d1_t = {ddl[69 + 68], ddl[69 + 65]};

    // Select of a foreign clock. Edge channel 2 = start of a frame. If channel 3 watches the same input for the other edge, it is
    // the end of the frame: outside the frame the clock does nothing. Without it: as in version 3
    wire [1:0] tx_flush = q_clr | rt_tx_clr;
    wire [1:0] e2       = edges[2*7 + 4 +: 2];          // {falling, rising}
    wire       framed   = (edges[2*7 +: 4] == edges[3*7 +: 4]) && (e2[1] != e2[0]) && (edges[3*7 + 4 +: 2] == ~e2);
    wire       sel_ok   = !framed || (level[2] == e2[0]);
    wire       quit     = framed && pulse[3];

    generate
        for (s = 0; s < 4; s = s + 1) begin : g_tim
            if (s < NT) begin : g_on
                wire [95:0] c = tim[s*96 +: 96];
                wire        trig, lvl;
                reg  [3:0]  mine;       // shifters that run on this timer. A trigger never starts it before they are ready
                integer     n;
                always @(*)
                    for (n = 0; n < 4; n = n + 1)
                        mine[n] = (is_tx[n] || is_rx[n]) && !s_ext[n] && (s_tim[n*2 +: 2] == s) && sh_en[n];
                trigger_mux u_tr (
                    .sel ({c[68], c[64:61]}), .deadline ((dl_fire[0] && (d0_t == s)) || (dl_fire[1] && (d1_t == s))),
                    .other_done (t_done[s ^ 1]), .state (lut_state), .pulse (pulse), .ev_hi (ev[63:48]),
                    .trig (trig), .level (lvl)
                );
                flex_timer u_t (
                    .clk (clk), .rst_n (rst_n), .armed (armed), .abort (abort), .ending (ending), .freeze (pause),
                    .mode (c[2:0]), .half (c[18:3]), .toggles (c[34:19]), .lead (c[52:45]), .hold (c[60:53]),
                    .frac (c[95:80]), .restart (sm_restart[s] || sm_restart[4 + s]),
                    .trig (trig || act[s]), .trig_lvl (lvl && !act[s]),
                    .ready (&(s_ready | ~mine)), .wait_word (|(s_need & mine)), .draining (|(s_drain & mine)),
                    .now (now), .cap_read (cap_rd[s]),
                    .busy (t_busy[s]), .start (t_start[s]), .e_lead (t_lead[s]), .e_trail (t_trail[s]), .e_last (t_last[s]),
                    .done (t_done[s]), .sclk (t_sclk[s]), .sel (t_sel[s]), .missed (missed[s*8 +: 8]),
                    .stamp (stamp[s*32 +: 32]), .cap_new (cap_new[s]), .cap_lost (cap_lost[s])
                );
                assign t_used[s] = (c[2:0] != 3'd0);
                assign t_cpol[s] = c[65];
                assign t_cpha[s] = c[66];
                assign t_spol[s] = c[67];
                wire _unused = &{c[79:69], c[44:35], 1'b0};
            end else begin : g_off
                assign {t_busy[s], t_start[s], t_lead[s], t_trail[s], t_last[s], t_done[s], t_sclk[s], t_sel[s], t_used[s],
                        t_cpha[s], t_cpol[s], t_spol[s], cap_new[s], cap_lost[s]} = 14'd0;
                assign missed[s*8 +: 8]   = 8'd0;
                assign stamp[s*32 +: 32]  = 32'd0;
                wire _unused = &{tim[s*96 +: 96], cap_rd[s], sm_restart[s], sm_restart[4 + s], act[s], 1'b0};
            end
        end

        // ------------------------------------------------------------------
        // Shifters. c = {parallel, source[2], order, queue, source[1:0], pin, width}
        // ------------------------------------------------------------------
        for (s = 0; s < 4; s = s + 1) begin : g_shf
            wire [18:0] c = shf[s*19 +: 19];
            assign s_que[s]        = c[12];
            assign s_tim[s*2 +: 2] = {c[16], c[10]};
            assign s_ext[s]        = c[11];
            if (s < NS) begin : g_on
                wire [1:0]  t = s_tim[s*2 +: 2];
                wire        x = c[11];
                wire [31:0] rxp = pins_in >> c[9:5];
                wire _unused = &{rxp[31:8], c[14], 1'b0};       // open drain: see pin_owner
                assign is_tx[s] = (shf_role[s*2 +: 2] == 2'd1);
                assign is_rx[s] = (shf_role[s*2 +: 2] == 2'd2);
                flex_shifter u_s (
                    .clk (clk), .rst_n (rst_n), .armed (armed), .abort (abort), .freeze (pause),
                    .role (shf_role[s*2 +: 2]), .width (c[4:0]), .ext (x), .lsb (c[13]), .idle_lvl (c[15]),
                    .cpha (!x && t_cpha[t]),
                    .start   (x ? pulse[2] : t_start[t]), .e_lead (x ? pulse[0] : t_lead[t]),
                    .e_trail (x ? pulse[1] : t_trail[t]), .e_last (!x && t_last[t]), .t_done (!x && t_done[t]),
                    .rxd (rxp[0]), .par (c[18:17]), .rxp (rxp[7:0]), .sel_ok (sel_ok), .quit (x && quit), .sq_en (sh_en[s]),
                    .flush (tx_flush[c[12]] && is_tx[s]),
                    .q_empty (txq_empty[c[12]]), .q_data (c[12] ? txq_data[31:16] : txq_data[15:0]), .q_pop (s_pop[s]),
                    .q_full (rxq_full[c[12]]), .q_push (s_push[s]), .q_din (s_din[s*16 +: 16]),
                    .ready (s_ready[s]), .held (s_held[s]), .need (s_need[s]), .draining (s_drain[s]), .done (s_done[s]),
                    .fault (s_fault[s]), .discarded (s_lost[s]), .txd (s_txd[s]), .busy (sh_busy[s])
                );
            end else begin : g_off
                assign {is_tx[s], is_rx[s], s_ready[s], s_held[s], s_need[s], s_drain[s], s_done[s], s_fault[s], s_lost[s],
                        s_txd[s], s_pop[s], s_push[s], sh_busy[s]} = 13'd0;
                assign s_din[s*16 +: 16] = 16'd0;
                wire _unused = &{c, shf_role[s*2 +: 2], sh_en[s], 1'b0};
            end
        end
    endgenerate
    assign sh_fault = |s_fault;

    // ------------------------------------------------------------------
    // Queue ends of the blocks: 0-3 shifters, 4, 5 pulse_tx / 4 pulse_rx, 6 manch, 7 line, 8 eth10
    // ------------------------------------------------------------------
    wire        pr_q, p0_q, p1_q, mc_q, mc_r, ln_q, ln_r, et_q, et_r;
    wire        pr_push, p0_pop, p1_pop, mc_pop, mc_push, ln_pop, ln_push, et_pop, et_push;
    wire [15:0] pr_din, mc_din, ln_din, et_din;
    wire [1:0]  pr_orx, pt_otx, mc_otx, mc_orx, ln_otx, ln_orx, et_otx, et_orx;
    wire [1:0]  sh_otx, sh_orx, sh_held;
    wire [1:0]  dup_tx, dup_rx;
    generate
        for (s = 0; s < 2; s = s + 1) begin : g_q
            wire [3:0] here = {s_que[3] == s, s_que[2] == s, s_que[1] == s, s_que[0] == s};
            assign sh_otx[s]  = |(is_tx & here);
            assign sh_orx[s]  = |(is_rx & here);
            assign sh_held[s] = armed && (|(is_tx & here & s_held));
            // (two shifters on one queue are refused by v3_config, two channels of pulse_tx by pulse_tx)
            wire [4:0] wt = {et_otx[s], ln_otx[s], mc_otx[s], pt_otx[s], sh_otx[s]};
            wire [4:0] wr = {et_orx[s], ln_orx[s], mc_orx[s], pr_orx[s], sh_orx[s]};
            assign dup_tx[s] = |(wt & (wt - 5'd1));
            assign dup_rx[s] = |(wr & (wr - 5'd1));
            assign bk_tx_own[s]  = live && (|wt);
            assign bk_rx_own[s]  = live && (|wr);
            assign bk_tx_pop[s]  = (|(s_pop & here)) || (p0_pop && (p0_q == s)) || (p1_pop && (p1_q == s)) ||
                                   (mc_pop && (mc_q == s)) || (ln_pop && (ln_q == s)) || (et_pop && (et_q == s));
            assign bk_rx_push[s] = (|(s_push & here)) || (pr_push && (pr_q == s)) || (mc_push && (mc_r == s)) ||
                                   (ln_push && (ln_r == s)) || (et_push && (et_r == s));
            assign bk_rx_word[s*16 +: 16] = ({16{is_rx[0] && here[0]}} & s_din[15:0])  | ({16{is_rx[1] && here[1]}} & s_din[31:16]) |
                                            ({16{is_rx[2] && here[2]}} & s_din[47:32]) | ({16{is_rx[3] && here[3]}} & s_din[63:48]) |
                                            ({16{pr_orx[s]}} & pr_din) | ({16{mc_orx[s]}} & mc_din) |
                                            ({16{ln_orx[s]}} & ln_din) | ({16{et_orx[s]}} & et_din);
        end
    endgenerate
    assign two_tx = |dup_tx;
    assign two_rx = |dup_rx;

    // ------------------------------------------------------------------
    // Compare, deadlines, logic tables
    // ------------------------------------------------------------------
    wire [3:0] cmp_state;
    wire [1:0] cmp_irq, lut_irq;
    compare #(.NC(C_CH), .NNUM(C_NUM)) u_cmp (
        .clk (clk), .rst_n (rst_n), .clear (c_clr), .cfg_we (c_we), .cfg_addr (c_addr), .cfg_data (c_data),
        .cfg_hit (b_hit[0]), .cfg_word (b_word[15:0]), .bad (b_bad[0]), .bad_at (b_at[15:0]),
        .live (live), .freeze (pause), .zero (zero || clean), .rx_accept (rx_accept), .rx_word (rx_word),
        .hit (hit), .state (cmp_state), .irq (cmp_irq)
    );

    wire [31:0] ddl_due, ddl_start;
    wire [15:0] ddl_missed;
    deadline #(.MASTER(1)) u_dl0 (
        .clk (clk), .rst_n (rst_n), .armed (armed && !abort), .freeze (pause), .on (ddl[64]), .first (ddl[31:0]),
        .period (ddl[63:32]), .busy (t_busy[d0_t]), .started (t_start[d0_t]), .now_i (32'd0), .now (now),
        .fire (dl_fire[0]), .late (dl_late[0]), .missed (ddl_missed[7:0]), .t_due (ddl_due[15:0]), .t_start (ddl_start[15:0])
    );
    generate if (ND > 1) begin : g_dl1
        wire [31:0] _now;
        wire _unused = &{_now, 1'b0};
        deadline #(.MASTER(0)) u_dl1 (
            .clk (clk), .rst_n (rst_n), .armed (armed && !abort), .freeze (pause), .on (ddl[69 + 64]), .first (ddl[69 +: 32]),
            .period (ddl[69 + 32 +: 32]), .busy (t_busy[d1_t]), .started (t_start[d1_t]), .now_i (now), .now (_now),
            .fire (dl_fire[1]), .late (dl_late[1]), .missed (ddl_missed[15:8]), .t_due (ddl_due[31:16]),
            .t_start (ddl_start[31:16])
        );
    end else begin : g_nodl1
        assign dl_fire[1] = 1'b0;
        assign dl_late[1] = 1'b0;
        assign ddl_missed[15:8] = 8'd0;
        assign ddl_due[31:16]   = 16'd0;
        assign ddl_start[31:16] = 16'd0;
        wire _unused = &{ddl[69 +: 65], 1'b0};
    end endgenerate

    // A word waits to be sent: in the queue, or already in the holding register of the shifter
    wire [1:0] has_word = ~txq_empty | sh_held;
    wire [1:0] stopped  = {sm_err[15] | dbg_halted[1], sm_err[7] | dbg_halted[0]};
    flex_lut u_lut (
        .clk (clk), .rst_n (rst_n), .armed (armed), .freeze (pause), .cfg (lut_cfg), .truth (lut_tab),
        .sig ({!rxq_empty[0], stopped, s_done[1:0], t_done[1:0], irq_flags, dl_fire[0], hit[1:0], t_busy[1:0],
               !rxq_full[1], !rxq_full[0], has_word, 4'd0, 2'b10}),
        .pulse (pulse), .level (level), .state (lut_state), .irq_set (lut_irq)
    );
    // Flags for the programs and the host: tables, compare channels, deadlines, sequencer
    assign irq_set = lut_irq | cmp_irq | ({2{dl_fire[0]}} & ddl[67:66]) | ({2{dl_fire[1]}} & ddl[69 + 67:69 + 66]) | act[11:10];

    // ------------------------------------------------------------------
    // Counters, guards, sequencer
    // ------------------------------------------------------------------
    wire [1:0]  term, sq_dec;
    wire [31:0] count;
    wire        sq_running;
    wire [3:0]  sq_state;
    generate if (P_CNT != 0) begin : g_cnt
        gp_counters u_cnt (
            .clk (clk), .rst_n (rst_n), .clear (c_clr), .cfg_we (c_we), .cfg_addr (c_addr), .cfg_data (c_data),
            .cfg_hit (b_hit[3]), .cfg_word (b_word[3*16 +: 16]), .bad (b_bad[3]), .bad_at (b_at[3*16 +: 16]),
            .armed (armed), .abort (abort), .freeze (pause), .zero (zero), .ev (ev), .sq_load (act[5:4]), .sq_dec (sq_dec),
            .term (term), .count (count)
        );
    end else begin : g_nocnt
        assign b_hit[3] = 1'b0;
        assign b_bad[3] = 1'b0;
        assign b_word[3*16 +: 16] = 16'd0;
        assign b_at[3*16 +: 16]   = 16'd0;
        assign term  = 2'd0;
        assign count = 32'd0;
        wire _unused = &{act[5:4], sq_dec, 1'b0};
    end endgenerate

    wire [7:0]  sq_gid;
    wire [1:0]  sq_pass, sq_use;
    wire [3:0]  sq_tid;
    wire [15:0] sq_limit, g_vec, g_over;
    generate if (P_GUARD != 0) begin : g_guard
        guard_unit #(.NR(G_ROWS), .NV(G_EVS), .NP(G_LIMS)) u_gd (
            .clk (clk), .rst_n (rst_n), .clear (c_clr), .cfg_we (c_we), .cfg_addr (c_addr), .cfg_data (c_data),
            .cfg_hit (b_hit[1]), .cfg_word (b_word[16 +: 16]), .bad (b_bad[1]), .bad_at (b_at[16 +: 16]),
            .live (live), .zero (zero || clean), .ev (ev),
            .sm_gid (sm_gid), .sm_pass (sm_pass), .sm_tid (sm_tid), .sm_limit (sm_limit), .sm_adm (sm_adm), .sm_use (sm_use),
            .sm_done (sm_done), .sm_fail (sm_fail),
            .sq_gid (sq_gid), .sq_pass (sq_pass), .sq_use (sq_use), .sq_tid (sq_tid), .sq_limit (sq_limit),
            .vec (g_vec), .over (g_over)
        );
    end else begin : g_noguard
        assign b_hit[1] = 1'b0;
        assign b_bad[1] = 1'b0;
        assign b_word[16 +: 16] = 16'd0;
        assign b_at[16 +: 16]   = 16'd0;
        assign sm_pass  = {sm_gid[7:4] == 4'd0, sm_gid[3:0] == 4'd0};
        assign sq_pass  = {sq_gid[7:4] == 4'd0, sq_gid[3:0] == 4'd0};
        assign sm_limit = 32'd0;
        assign sq_limit = 16'd0;
        assign g_vec    = 16'd0;
        assign g_over   = 16'd0;
        wire _unused = &{sm_tid, sm_adm, sm_use, sm_done, sm_fail, sq_use, sq_tid, 1'b0};
    end endgenerate

    generate if (P_SEQ != 0) begin : g_seq
        wire [1:0] oe, val;
        seq #(.NST(S_STATES)) u_seq (
            .clk (clk), .rst_n (rst_n), .clear (c_clr), .cfg_we (c_we), .cfg_addr (c_addr), .cfg_data (c_data),
            .cfg_hit (b_hit[2]), .cfg_word (b_word[2*16 +: 16]), .bad (b_bad[2]), .bad_at (b_at[2*16 +: 16]),
            .live (live), .armed (armed), .abort (abort), .freeze (pause), .zero (zero), .fault (fault_q),
            .pass (sq_pass), .gid (sq_gid), .use_row (sq_use), .tid (sq_tid), .limit (sq_limit), .act (act), .cnt_dec (sq_dec),
            .sh_en (sh_en), .drv_used (xp_used[4:3]), .drv_pin (xp_pin[24:15]), .drv_val (val), .drv_oe (oe),
            .running (sq_running), .state (sq_state), .timeout (sq_timeout)
        );
        // not driven = open drain with a 1. (Pins 8 to 14 cannot let go: they are 0 then)
        assign xp_val[4:3] = val | ~oe;
        assign xp_od[4:3]  = ~oe;
    end else begin : g_noseq
        assign b_hit[2] = 1'b0;
        assign b_bad[2] = 1'b0;
        assign b_word[2*16 +: 16] = 16'd0;
        assign b_at[2*16 +: 16]   = 16'd0;
        assign sq_gid  = 8'd0;
        assign sq_use  = 2'd0;
        assign sq_tid  = 4'd0;
        assign act     = 16'd0;
        assign sq_dec  = 2'd0;
        assign sh_en   = 4'hF;
        assign xp_used[4:3] = 2'd0;
        assign xp_pin[24:15] = 10'd0;
        assign xp_val[4:3]  = 2'd0;
        assign xp_od[4:3]   = 2'd0;
        assign sq_running   = 1'b0;
        assign sq_state     = 4'd0;
        assign sq_timeout   = 1'b0;
        wire _unused = &{sq_pass, sq_limit, 1'b0};
    end endgenerate
    wire _unused_act = &{act[14:12], act[6], 1'b0};         // 14 is spare, the others belong to blocks that may be left out

    // ------------------------------------------------------------------
    // Protocol blocks
    // ------------------------------------------------------------------
    wire [1:0]  pr_sym;
    wire [7:0]  pr_lost;
    generate if (P_PRX != 0) begin : g_prx
        pulse_rx u_prx (
            .clk (clk), .rst_n (rst_n), .clear (c_clr), .cfg_we (c_we), .cfg_rd (x_rd && (x_addr[15:14] == 2'b00)),
            .cfg_addr (c_addr), .cfg_data (c_data),
            .cfg_hit (b_hit[4]), .cfg_word (b_word[4*16 +: 16]), .bad (b_bad[4]), .bad_at (b_at[4*16 +: 16]),
            .live (live), .armed (armed), .abort (abort), .freeze (pause), .zero (zero), .now (now[15:0]), .view (view),
            .r_sel (pr_q), .r_full (rxq_full[pr_q]), .r_push (pr_push), .r_din (pr_din), .own_rx (pr_orx),
            .sym (pr_sym), .invalid (prx_bad), .lost (pr_lost)
        );
    end else begin : g_noprx
        assign b_hit[4] = 1'b0;
        assign b_bad[4] = 1'b0;
        assign b_word[4*16 +: 16] = 16'd0;
        assign b_at[4*16 +: 16]   = 16'd0;
        assign {pr_q, pr_push, prx_bad} = 3'd0;
        assign pr_din  = 16'd0;
        assign pr_orx  = 2'd0;
        assign pr_sym  = 2'd0;
        assign pr_lost = 8'd0;
    end endgenerate

    wire       pt_busy, et_busy, et_end, link_ok;
    wire [15:0] et_status;
    generate if (P_PTX != 0) begin : g_ptx
        pulse_tx u_ptx (
            .clk (clk), .rst_n (rst_n), .clear (c_clr), .cfg_we (c_we), .cfg_addr (c_addr), .cfg_data (c_data),
            .cfg_hit (b_hit[5]), .cfg_word (b_word[5*16 +: 16]), .bad (b_bad[5]), .bad_at (b_at[5*16 +: 16]),
            .live (live), .armed (armed), .abort (abort), .freeze (pause), .zero (zero), .kick (act[12]),
            .q_sel0 (p0_q), .q_empty0 (txq_empty[p0_q]), .q_data0 (p0_q ? txq_data[31:16] : txq_data[15:0]), .q_pop0 (p0_pop),
            .q_sel1 (p1_q), .q_empty1 (txq_empty[p1_q]), .q_data1 (p1_q ? txq_data[31:16] : txq_data[15:0]), .q_pop1 (p1_pop),
            .own_tx (pt_otx), .p_used (xp_used[1:0]), .p_pin (xp_pin[9:0]), .p_val (xp_val[1:0]), .p_od (xp_od[1:0]),
            .busy (pt_busy), .starved (ptx_starved)
        );
    end else begin : g_noptx
        assign b_hit[5] = 1'b0;
        assign b_bad[5] = 1'b0;
        assign b_word[5*16 +: 16] = 16'd0;
        assign b_at[5*16 +: 16]   = 16'd0;
        assign {p0_q, p1_q, p0_pop, p1_pop, pt_busy, ptx_starved} = 6'd0;
        assign pt_otx = 2'd0;
    end endgenerate
    generate if (P_ETH != 0) begin : g_eth
        eth10 u_eth (
            .clk (clk), .rst_n (rst_n), .clear (c_clr), .cfg_we (c_we), .cfg_addr (c_addr), .cfg_data (c_data),
            .cfg_hit (b_hit[9]), .cfg_word (b_word[9*16 +: 16]), .bad (b_bad[9]), .bad_at (b_at[9*16 +: 16]),
            .live (live), .armed (armed), .abort (abort), .freeze (pause), .zero (zero), .kick (act[13]),
            .q_sel (et_q), .q_empty (txq_empty[et_q]), .q_data (et_q ? txq_data[31:16] : txq_data[15:0]), .q_pop (et_pop),
            .r_sel (et_r), .r_full (rxq_full[et_r]), .r_push (et_push), .r_din (et_din), .own_tx (et_otx), .own_rx (et_orx),
            .p_used (xp_used[1:0]), .p_pin (xp_pin[9:0]), .p_val (xp_val[1:0]), .p_od (xp_od[1:0]), .raw (raw),
            .frame_end (et_end), .err (et_err), .busy (et_busy), .link_ok (link_ok), .status (et_status)
        );
    end else begin : g_noeth
        assign b_hit[9] = 1'b0;
        assign b_bad[9] = 1'b0;
        assign b_word[9*16 +: 16] = 16'd0;
        assign b_at[9*16 +: 16]   = 16'd0;
        assign {et_q, et_r, et_pop, et_push, et_end, et_err, et_busy, link_ok} = 8'd0;
        assign et_din    = 16'd0;
        assign et_otx    = 2'd0;
        assign et_orx    = 2'd0;
        assign et_status = 16'd0;
        wire _unused = &{raw, 1'b0};
        if (P_PTX == 0) begin : g_free
            assign xp_used[1:0] = 2'd0;
            assign xp_pin[9:0]  = 10'd0;
            assign xp_val[1:0]  = 2'd0;
            assign xp_od[1:0]   = 2'd0;
        end
    end endgenerate

    wire mc_end, mc_busy, ln_done, ln_busy;
    generate if (P_MANCH != 0) begin : g_mc
        manch u_mc (
            .clk (clk), .rst_n (rst_n), .clear (c_clr), .cfg_we (c_we), .cfg_addr (c_addr), .cfg_data (c_data),
            .cfg_hit (b_hit[7]), .cfg_word (b_word[7*16 +: 16]), .bad (b_bad[7]), .bad_at (b_at[7*16 +: 16]),
            .live (live), .armed (armed), .abort (abort), .freeze (pause), .zero (zero),
            .q_sel (mc_q), .q_empty (txq_empty[mc_q]), .q_data (mc_q ? txq_data[31:16] : txq_data[15:0]), .q_pop (mc_pop),
            .r_sel (mc_r), .r_full (rxq_full[mc_r]), .r_push (mc_push), .r_din (mc_din), .own_tx (mc_otx), .own_rx (mc_orx),
            .p_used (xp_used[2]), .p_pin (xp_pin[14:10]), .p_val (xp_val[2]), .p_od (xp_od[2]), .view (view),
            .kick (act[13]), .frame_end (mc_end), .err (mc_err), .busy (mc_busy)
        );
    end else begin : g_nomc
        assign b_hit[7] = 1'b0;
        assign b_bad[7] = 1'b0;
        assign b_word[7*16 +: 16] = 16'd0;
        assign b_at[7*16 +: 16]   = 16'd0;
        assign {mc_q, mc_r, mc_pop, mc_push, mc_end, mc_err, mc_busy} = 7'd0;
        assign mc_din = 16'd0;
        assign mc_otx = 2'd0;
        assign mc_orx = 2'd0;
        assign xp_used[2]    = 1'b0;
        assign xp_pin[14:10] = 5'd0;
        assign xp_val[2]     = 1'b0;
        assign xp_od[2]      = 1'b0;
    end endgenerate
    generate if (P_LINE != 0) begin : g_ln
        line_stream u_ln (
            .clk (clk), .rst_n (rst_n), .clear (c_clr), .cfg_we (c_we), .cfg_addr (c_addr), .cfg_data (c_data),
            .cfg_hit (b_hit[8]), .cfg_word (b_word[8*16 +: 16]), .bad (b_bad[8]), .bad_at (b_at[8*16 +: 16]),
            .live (live), .armed (armed), .abort (abort), .freeze (pause), .kick (act[6]),
            .q_sel (ln_q), .q_empty (txq_empty[ln_q]), .q_data (ln_q ? txq_data[31:16] : txq_data[15:0]), .q_pop (ln_pop),
            .r_sel (ln_r), .r_full (rxq_full[ln_r]), .r_push (ln_push), .r_din (ln_din), .own_tx (ln_otx), .own_rx (ln_orx),
            .ls_on (ls_on), .ls_go_rx (ls_go_rx), .ls_go_tx (ls_go_tx), .ls_load (ls_load), .ls_bit (ls_bit),
            .ls_take (ls_take), .ls_crc_start (ls_crc_start), .ls_ev (ls_ev), .ls_rx_bit (ls_rx_bit), .ls_end (ls_end),
            .ls_err (ls_err), .ls_crc_ok (ls_crc_ok), .ls_crc (ls_crc), .ls_room (ls_room),
            .frame_end (ln_done), .err (ln_err), .busy (ln_busy)
        );
    end else begin : g_noln
        assign b_hit[8] = 1'b0;
        assign b_bad[8] = 1'b0;
        assign b_word[8*16 +: 16] = 16'd0;
        assign b_at[8*16 +: 16]   = 16'd0;
        assign {ln_q, ln_r, ln_pop, ln_push, ln_done, ln_err, ln_busy} = 7'd0;
        assign ln_din = 16'd0;
        assign ln_otx = 2'd0;
        assign ln_orx = 2'd0;
        assign {ls_on, ls_go_rx, ls_go_tx, ls_load, ls_bit, ls_take, ls_crc_start} = 14'd0;
        wire _unused = &{ls_ev, ls_rx_bit, ls_end, ls_err, ls_crc_ok, ls_crc, ls_room, 1'b0};
    end endgenerate

    // ------------------------------------------------------------------
    // The event catalogue
    // ------------------------------------------------------------------
    reg fin_q;                          // the sequencer has finished, one clock later: its actions depend on the guards
    always @(posedge clk or negedge rst_n) begin
        if (!rst_n) fin_q <= 1'b0;
        else        fin_q <= act[15];
    end
    wire fm_sync, fm_done, fm_error;
    frame_crc u_frame_crc (
        .clk(clk), .rst_n(rst_n), .clear(c_clr), .cfg_we(c_we), .cfg_addr(c_addr), .cfg_data(c_data),
        .cfg_hit(b_hit[10]), .cfg_word(b_word[10*16 +: 16]), .bad(b_bad[10]), .bad_at(b_at[10*16 +: 16]),
        .armed(armed), .abort(abort), .pause(pause), .zero(zero), .view(view), .view_old(view_old),
        .feed(monitor_feed), .serial_bit(monitor_bit), .start(monitor_start), .sm_frac(sm_frac),
        .sync_event(fm_sync), .done_event(fm_done), .error_event(fm_error));
    // Pulse RX is absent from the Ethernet build. Full simulation retains its events.
    wire [2:0] frame_events = (P_PRX != 0) ? {prx_bad, pr_sym} : {fm_error, fm_done, fm_sync};
    assign ev = {fault_q,                                       // 63
                 ~rxq_empty,                                    // 62, 61
                 mc_end | ln_done | et_end,                     // 60
                 sq_running, fin_q,                             // 59, 58
                 pt_busy | et_busy,                             // 57
                 frame_events,                               // 56, 55, 54
                 fr_coll, fr_busy, fr_bad, fr_ok,               // 53 .. 50
                 term,                                          // 49, 48
                 pulse, level,                                  // 47 .. 40, 39 .. 32
                 stopped,                                       // 31, 30
                 s_done, t_done,                                // 29 .. 26, 25 .. 22
                 irq_flags, dl_fire, hit, t_busy,               // 21, 20, 19, 18, 17 .. 14, 13 .. 10
                 ~rxq_full, has_word,                           // 9, 8, 7, 6
                 lut_state, 2'b10};                             // 5 .. 2, 1, 0

    // ------------------------------------------------------------------
    // Pins: clock and select of the timers, data of the shifters, the other blocks (same order as in v3_config)
    // ------------------------------------------------------------------
    pin_owner #(.N(17)) u_own (
        .live (live),
        .pin  ({xp_pin, shf[57 + 5 +: 5], shf[38 + 5 +: 5], shf[19 + 5 +: 5], shf[5 +: 5],
                tim[288 + 40 +: 5], tim[288 + 35 +: 5], tim[192 + 40 +: 5], tim[192 + 35 +: 5],
                tim[96 + 40 +: 5], tim[96 + 35 +: 5], tim[40 +: 5], tim[35 +: 5]}),
        .used ({xp_used, is_tx, {2{t_used[3]}}, {2{t_used[2]}}, {2{t_used[1]}}, {2{t_used[0]}}}),
        .val  ({xp_val, s_txd, t_sel[3] ^ !t_spol[3], t_sclk[3] ^ t_cpol[3], t_sel[2] ^ !t_spol[2], t_sclk[2] ^ t_cpol[2],
                t_sel[1] ^ !t_spol[1], t_sclk[1] ^ t_cpol[1], t_sel[0] ^ !t_spol[0], t_sclk[0] ^ t_cpol[0]}),
        .od   ({xp_od, is_tx & {shf[57 + 14], shf[38 + 14], shf[19 + 14], shf[14]}, 8'd0}),
        .own  (own), .out (own_out), .oe (own_oe)
    );
    assign idle = (t_busy == 4'd0) && (sh_busy == 4'd0) && !pt_busy && !mc_busy && !ln_busy && !et_busy;

    // ------------------------------------------------------------------
    // Status words 8009 to 8017 (and 8006 in the lowest place)
    // ------------------------------------------------------------------
    wire [15:0] dbg0 = {dbg_st[0], dbg_why[0], sm_wait[0], sm_halted[0], sm_fresh[0], moved, 2'b00, sm_pc[5:0]};
    wire [15:0] dbg1 = {dbg_st[1], dbg_why[1], sm_wait[1], sm_halted[1], sm_fresh[1], moved, 2'b00, sm_pc[11:6]};
    assign stat = {16'd0,                                               // 8017
                   16'd0,                                               // 8016
                   16'd0,                                               // 8015
                   16'd0,                                               // 8014
                   {4'd0, lut_state, t_busy[1:0], sh_busy[1:0], tx_block, rx_block},    // 8013
                   {level, over},                                       // 8012
                   dbg1, dbg0,                                          // 8011, 8010
                   {cap_lost[1:0], cap_new[1:0], 4'd0, dropped},        // 800F
                   stamp[63:32],                                        // 800E, 800D
                   stamp[31:0],                                         // 800C, 800B
                   ddl_start[15:0], ddl_due[15:0],                      // 800A, 8009
                   {ddl_missed[7:0], missed[15:8] | missed[7:0]}};      // 8006

    // Status words 8100 to 811F
    reg [7:0] held_lost;                // held words that a disarm or an abort threw away
    always @(posedge clk or negedge rst_n) begin
        if (!rst_n)                                     held_lost <= 8'd0;
        else if (zero || clean)                         held_lost <= 8'd0;
        else if ((|s_lost) && (held_lost != 8'hFF))     held_lost <= held_lost + 8'd1;
    end
    assign ext_stat = {{10{16'd0}},                                     // 8116 to 811F
                       et_status,                                       // 8115
                       {held_lost, pr_lost},                            // 8114
                       {cap_lost[3:2], cap_new[3:2], cmp_state, t_busy, sh_busy},       // 8113
                       {4'd0, link_ok, sq_running, more},               // 8112
                       sm_aux[31:16], sm_aux[15:0],                     // 8111, 8110
                       {8'd0, ddl_missed[15:8]},                        // 810F
                       ddl_start[31:16], ddl_due[31:16],                // 810E, 810D
                       {10'd0, sm_gwait, sq_state},                     // 810C
                       fr_info, fr_status,                              // 810B, 810A
                       missed[31:16],                                   // 8109: timer 3, timer 2
                       16'd0,                                           // 8108
                       stamp[127:64],                                   // 8107, 8106, 8105, 8104
                       count,                                           // 8103, 8102
                       g_over, g_vec};                                  // 8101, 8100
endmodule
