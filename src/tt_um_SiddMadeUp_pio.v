// SPDX-FileCopyrightText: © 2026 Siddhartha
// SPDX-License-Identifier: Apache-2.0
//
// tt_um_SiddMadeUp_pio: a basic PIO-style programmable protocol engine.
//
// The RP2350 loads a program over SPI. The state machines then run that
// program on the protocol pins. A new program gives a new protocol, with no
// change to the silicon.
//
// Pins:
//   ui[0]  SPI CS_n   (from the RP2350)
//   ui[1]  SPI SCK
//   ui[2]  SPI MOSI
//   uo[7]  SPI MISO   (to the RP2350)
//   uio[0..7]  protocol pins 0..7   (in or out)
//   uo[0..6]   protocol pins 8..14  (out)
//   ui[3..7]   protocol pins 15..19 (in)

`default_nettype none

module tt_um_SiddMadeUp_pio (
    input  wire [7:0] ui_in,
    output wire [7:0] uo_out,
    input  wire [7:0] uio_in,
    output wire [7:0] uio_out,
    output wire [7:0] uio_oe,
    input  wire       ena,
    input  wire       clk,
    input  wire       rst_n
);

    localparam NUM_SM = 2;
    localparam AW     = 6;      // 64 instructions per state machine

    // ------------------------------------------------------------------
    // Reset: starts at once, ends in step with the clock. Otherwise some of the registers could leave
    // the reset one clock earlier than others.
    // ------------------------------------------------------------------
    reg rst_meta, rst_i_n;
    always @(posedge clk or negedge rst_n) begin
        if (!rst_n) begin
            rst_meta <= 1'b0;
            rst_i_n  <= 1'b0;
        end else begin
            rst_meta <= 1'b1;
            rst_i_n  <= rst_meta;
        end
    end

    // ------------------------------------------------------------------
    // Wires between the blocks
    // ------------------------------------------------------------------
    wire [NUM_SM-1:0] imem_we;
    wire [AW-1:0]     imem_addr;
    wire [31:0]       imem_data;
    wire [NUM_SM-1:0] cfg_we;
    wire [3:0]        cfg_sel;
    wire [15:0]       cfg_data;
    wire [7:0]        run_mask;
    wire [NUM_SM-1:0] host_txq_push;
    wire [15:0]       host_txq_data;
    wire [NUM_SM-1:0] host_rxq_pop;
    wire [1:0]        host_irq_clr;

    wire [NUM_SM*AW-1:0] sm_pc, sm_pc_next;
    wire [NUM_SM-1:0]    sm_fetched;
    wire [NUM_SM*32-1:0] sm_instr;      // {guard half, instruction}
    wire [NUM_SM*32-1:0] sm_pin_mask, sm_pin_val, sm_dir_mask, sm_dir_val;
    wire [31:0]          pins_in;

    wire [NUM_SM*16-1:0] txq_dout;
    wire [NUM_SM-1:0]    txq_empty, txq_full, txq_pop;
    wire [NUM_SM*16-1:0] rxq_din, rxq_dout;
    wire [NUM_SM-1:0]    rxq_empty, rxq_full, rxq_push;

    wire [NUM_SM*2-1:0]  sm_irq_set, sm_irq_clr;
    reg  [1:0]           irq_flags;

    wire [NUM_SM-1:0]    rst_sm, rst_cfg, rst_q;
    wire                 rst_pins;
    wire [NUM_SM-1:0]    sm_halted;
    wire [NUM_SM*5-1:0]  sm_err;
    wire [NUM_SM*8-1:0]  err_byte;
    wire [12:0]          pins_chg;

    wire [NUM_SM*4-1:0]  txq_level, rxq_level;
    wire [NUM_SM-1:0]    rb_mem_sel, rb_sm_sel;
    wire [AW-1:0]        rb_addr;
    wire [31:0]          rb_mem_word;
    reg  [15:0]          rb_reg_word;
    wire [NUM_SM*16-1:0] sm_x, sm_y, sm_osr, sm_isr, sm_crc, sm_cnt;
    wire [NUM_SM*2-1:0]  sm_busy;

    wire miso;
    wire [6:0] uo_pins;

    // Version 3
    // ------------------------------------------------------------------
    // What this chip contains. The host reads it in the capability words 04 and 0D to 14, so tools never have to guess.
    // V31_FULL (simulations): every block of docs/v31_architecture.md in its full size. That does not fit on 8x4 tiles.
    // Default ASIC target is 60 MHz. BOARD40 selects a separate FPGA clock profile.
    // ------------------------------------------------------------------
`ifdef V31_FULL
    localparam [15:0] CLK_KHZ = 16'd48000;
    localparam NT = 4, NS = 4, ND = 2;                      // timers, shifters, deadlines
    localparam XW = 64;                                     // program words with a guard half: 64, 32, 16 or 0
    localparam P_GUARD = 1, G_ROWS = 16, G_EVS = 16, G_LIMS = 16;
    localparam P_SEQ = 1, S_STATES = 16;
    localparam P_CNT = 1;
    localparam C_CH = 4, C_NUM = 4;                         // compare channels, how many compare numbers
    localparam F_BYTES = 32;                                // buffer of the validated route
    localparam P_PRX = 1, P_PTX = 1, P_MANCH = 1, P_LINE = 1;
`else
`ifdef BOARD40
    localparam [15:0] CLK_KHZ = 16'd40000;
`else
    localparam [15:0] CLK_KHZ = 16'd60000;
`endif
    localparam NT = 2, NS = 2, ND = 1;
    localparam XW = 64;
    localparam P_GUARD = 1, G_ROWS = 8, G_EVS = 8, G_LIMS = 4;
    localparam P_SEQ = 0, S_STATES = 8;
    localparam P_CNT = 1;
    localparam C_CH = 2, C_NUM = 1;
    localparam F_BYTES = 0;
    localparam P_PRX = 0, P_PTX = 0, P_MANCH = 1, P_LINE = 1;
`endif
    wire                 x_we, x_rd, x_ctl, x_ack, x_clean, x_denied, x_badframe, x_attn;
    wire [15:0]          x_addr, x_data, x_word;
    wire [7:0]           x_op;
    wire [NUM_SM-1:0]    x_dbg, x_rev, tx_block, rx_block;
    wire [1:0]           host_irq_set, v3_irq_set;
    wire [NUM_SM-1:0]    sm_fresh, sm_slot, dbg_stop, dbg_halted, sm_freeze;
    wire [NUM_SM-1:0]    rt_tx_push, rt_rx_pop, rt_tx_clr, rt_rx_clr;
    wire [NUM_SM-1:0]    bk_tx_own, bk_tx_pop, bk_rx_own, bk_rx_push, rt_loop, tx_replayed, rx_replayed;
    wire [31:0]          bk_rx_word, rt_tx_din;
    wire [15:0]          rt_loop_n;
    wire [NUM_SM-1:0]    q_tx_push, q_tx_pop, q_rx_push, q_rx_pop, q_tx_clr, q_rx_clr;
    wire [NUM_SM*16-1:0] q_tx_din, q_rx_din;
    wire [12:0]          view, view_old;
    wire                 flt_on, own_release;
    wire [38:0]          flt_len;
    wire [14:0]          own, own_out;
    wire [7:0]           own_oe;
    wire [12:0]          raw_in;

    // Version 3.1
    wire [NUM_SM-1:0]    rxq_hold;
    wire [2:0]           quad_out;
    wire                 quad_oe, quad_on;
    wire [1:0]           monitor_start, monitor_feed, monitor_bit;
    wire [31:0]          sm_frac;
    wire [7:0]           sm_gid, sm_tid, sm_restart;
    wire [NUM_SM-1:0]    sm_gpass, sm_adm, sm_use, sm_gdone, sm_gfail, sm_gwait, sm_aux_wrap;
    wire [31:0]          sm_limit, sm_aux, ls_crc;
    wire [NUM_SM-1:0]    ls_on, ls_go_rx, ls_go_tx, ls_load, ls_bit, ls_take, ls_crc_start;
    wire [NUM_SM-1:0]    ls_ev, ls_rx_bit, ls_end, ls_err, ls_crc_ok, ls_room;

    // ------------------------------------------------------------------
    // Status byte for SPI command 06
    //   bit 0 SM0 TX queue full    bit 1 SM0 has received data
    //   bit 2 SM1 TX queue full    bit 3 SM1 has received data
    //   bit 4 IRQ flag 0           bit 5 IRQ flag 1
    //   bit 6 SM0 stopped or error bit 7 SM1 stopped or error (details: command 08)
    // ------------------------------------------------------------------
    wire [7:0] status = {|err_byte[15:14], |err_byte[7:6], irq_flags,
                         ~rxq_empty[1] & ~rx_block[1], txq_full[1] | tx_block[1],
                         ~rxq_empty[0] & ~rx_block[0], txq_full[0] | tx_block[0]};

    // (a queue end that a V3 route or the debugger has taken looks full or empty to the host)

    // ------------------------------------------------------------------
    // SPI host interface
    // ------------------------------------------------------------------
    spi_host #(.NUM_SM(NUM_SM), .AW(AW)) u_host (
        .clk       (clk),
        .rst_n     (rst_i_n),
        .cs_n      (ui_in[0]),
        .sck       (ui_in[1]),
        .mosi      (ui_in[2]),
        .miso      (miso),
        .status    (status),
        .rxq_data  (rxq_dout),
        .rxq_empty (rxq_empty),
        .rxq_pop   (host_rxq_pop),
        .rxq_hold  (rxq_hold),
        .err_byte  (err_byte),
        .sm_pc     (sm_pc),
        .txq_level (txq_level),
        .rb_mem_sel  (rb_mem_sel),
        .rb_addr     (rb_addr),
        .rb_mem_word (rb_mem_word),
        .rb_sm_sel   (rb_sm_sel),
        .rb_reg_word (rb_reg_word),
        .rst_sm    (rst_sm),
        .rst_cfg   (rst_cfg),
        .rst_q     (rst_q),
        .rst_pins  (rst_pins),
        .imem_we   (imem_we),
        .imem_addr (imem_addr),
        .imem_data (imem_data),
        .cfg_we    (cfg_we),
        .cfg_sel   (cfg_sel),
        .cfg_data  (cfg_data),
        .run_mask  (run_mask),
        .txq_push  (host_txq_push),
        .txq_data  (host_txq_data),
        .irq_clr   (host_irq_clr),
        .quad_in   (uio_in[7:5]),
        .quad_out  (quad_out),
        .quad_oe   (quad_oe),
        .quad_on   (quad_on),
        .quad_free (own[7:5] == 3'd0),
        .attn      (x_attn),
        .rev       (x_rev),
        .tx_block  (tx_block),
        .rx_block  (rx_block),
        .dbg_halted (dbg_halted),
        .x_we      (x_we),
        .x_rd      (x_rd),
        .x_addr    (x_addr),
        .x_data    (x_data),
        .x_word    (x_word),
        .irq_set   (host_irq_set),
        .ctl       (x_ctl),
        .dbg_cmd   (x_dbg),
        .x_op      (x_op),
        .ev_ack    (x_ack),
        .clean     (x_clean),
        .denied    (x_denied),
        .bad_frame (x_badframe)
    );

    // ------------------------------------------------------------------
    // Program memory: 64 words for each state machine. The upper halves hold the guards (docs/v31.md)
    // ------------------------------------------------------------------
    prog_mem #(.NUM_SM(NUM_SM), .AW(AW), .XW(XW)) u_mem (
        .clk   (clk),
        .rst_n (rst_i_n),
        .we    (imem_we),
        .waddr (imem_addr),
        .wdata (imem_data),
        .raddr (sm_pc_next),
        .rdata (sm_instr),
        .fetched (sm_fetched),
        .h_sel  (rb_mem_sel),
        .h_addr (rb_addr),
        .h_data (rb_mem_word)
    );

    // ------------------------------------------------------------------
    // Registers the host can read (command 0F): word rb_addr[3:0] of the named state machine
    // ------------------------------------------------------------------
    reg [15:0] rb_w;
    integer    r;
    always @(*) begin
        rb_reg_word = 16'd0;
        for (r = 0; r < NUM_SM; r = r + 1) begin
            case (rb_addr[3:0])
                4'd0:    rb_w = {sm_halted[r], sm_busy[r*2 +: 2], run_mask[r], 1'b0, sm_err[r*5 +: 5], sm_pc[r*AW +: AW]};
                4'd1:    rb_w = sm_x[r*16 +: 16];
                4'd2:    rb_w = sm_y[r*16 +: 16];
                4'd3:    rb_w = sm_isr[r*16 +: 16];
                4'd4:    rb_w = sm_osr[r*16 +: 16];
                4'd5:    rb_w = sm_cnt[r*16 +: 16];
                4'd6:    rb_w = {4'd0, txq_level[r*4 +: 4], 4'd0, rxq_level[r*4 +: 4]};
                4'd7:    rb_w = sm_crc[r*16 +: 16];
                4'd8:    rb_w = pins_in[15:0];
                4'd9:    rb_w = pins_in[31:16];
                default: rb_w = 16'd0;
            endcase
            rb_reg_word = rb_reg_word | (rb_w & {16{rb_sm_sel[r]}});
        end
    end

    // ------------------------------------------------------------------
    // State machines, each with a transmit queue and a receive queue
    // ------------------------------------------------------------------
    genvar s;
    generate
        for (s = 0; s < NUM_SM; s = s + 1) begin : g_sm

            assign err_byte[s*8 +: 8] = {sm_halted[s], |sm_err[s*5 +: 5], 1'b0, sm_err[s*5 +: 5]};

            // Who uses the queue ends is fixed while V3 is committed. Without V3: host -> TX -> state machine -> RX -> host.
            // A state machine whose queue end belongs to a V3 block sees an empty TX or a full RX queue, and waits.
            assign q_tx_push[s] = tx_block[s] ? rt_tx_push[s] : host_txq_push[s];
            assign q_tx_din[s*16 +: 16] = tx_block[s] ? rt_tx_din[s*16 +: 16] : host_txq_data;
            assign q_tx_pop[s]  = bk_tx_own[s] ? bk_tx_pop[s] : txq_pop[s];
            assign q_rx_push[s] = bk_rx_own[s] ? bk_rx_push[s] : rxq_push[s];
            assign q_rx_din[s*16 +: 16] = bk_rx_own[s] ? bk_rx_word[s*16 +: 16] : rxq_din[s*16 +: 16];
            assign q_rx_pop[s]  = rt_rx_pop[s] | (host_rxq_pop[s] & (~rx_block[s] | rxq_hold[s]));
            assign q_tx_clr[s]  = rst_sm[s] | rst_q[s] | rt_tx_clr[s];
            assign q_rx_clr[s]  = rst_sm[s] | rst_q[s] | rt_rx_clr[s];

            fifo #(.W(16), .DEPTH_LOG2(3)) u_txq (
                .clk   (clk),
                .rst_n (rst_i_n),
                .clr   (q_tx_clr[s]),
                .push  (q_tx_push[s]),
                .din   (q_tx_din[s*16 +: 16]),
                .pop   (q_tx_pop[s]),
                .dout  (txq_dout[s*16 +: 16]),
                .empty (txq_empty[s]),
                .full  (txq_full[s]),
                .level (txq_level[s*4 +: 4]),
                .loop  (rt_loop[s]),
                .loop_n (rt_loop_n[s*8 +: 8]),
                .loop_done (tx_replayed[s])
            );

            fifo #(.W(16), .DEPTH_LOG2(3)) u_rxq (
                .clk   (clk),
                .rst_n (rst_i_n),
                .clr   (q_rx_clr[s]),
                .push  (q_rx_push[s]),
                .din   (q_rx_din[s*16 +: 16]),
                .pop   (q_rx_pop[s]),
                .dout  (rxq_dout[s*16 +: 16]),
                .empty (rxq_empty[s]),
                .full  (rxq_full[s]),
                .level (rxq_level[s*4 +: 4]),
                .loop  (1'b0),
                .loop_n (8'd0),
                .loop_done (rx_replayed[s])
            );

            pio_sm u_sm (
                .clk       (clk),
                .rst_n     (rst_i_n),
                .en        (run_mask[s]),
                .rst_sm    (rst_sm[s]),
                .rst_cfg   (rst_cfg[s]),
                .halted    (sm_halted[s]),
                .err_code  (sm_err[s*5 +: 5]),
                .pc_o      (sm_pc[s*AW +: AW]),
                .fetch_o   (sm_pc_next[s*AW +: AW]),
                .fetched   (sm_fetched[s]),
                .mem_we    (imem_we[s]),
                .q_instr   (sm_instr[s*32 +: 16]),
                .q_ext     (sm_instr[s*32 + 16 +: 16]),
                .gid       (sm_gid[s*4 +: 4]),
                .g_pass    (sm_gpass[s]),
                .tid       (sm_tid[s*4 +: 4]),
                .g_limit   (sm_limit[s*16 +: 16]),
                .g_adm     (sm_adm[s]),
                .g_use     (sm_use[s]),
                .g_done    (sm_gdone[s]),
                .g_fail    (sm_gfail[s]),
                .g_wait    (sm_gwait[s]),
                .tmr_restart (sm_restart[s*4 +: 4]),
                .aux_o     (sm_aux[s*16 +: 16]),
                .aux_wrap  (sm_aux_wrap[s]),
                .ls_on     (ls_on[s]),
                .ls_go_rx  (ls_go_rx[s]),
                .ls_go_tx  (ls_go_tx[s]),
                .ls_load   (ls_load[s]),
                .ls_bit    (ls_bit[s]),
                .ls_take   (ls_take[s]),
                .ls_crc_start (ls_crc_start[s]),
                .ls_ev     (ls_ev[s]),
                .ls_rx_bit (ls_rx_bit[s]),
                .ls_end    (ls_end[s]),
                .ls_err    (ls_err[s]),
                .ls_crc_ok (ls_crc_ok[s]),
                .sm_frac(sm_frac[s*16 +: 16]),
                .monitor_start(monitor_start[s]), .monitor_feed(monitor_feed[s]), .monitor_bit(monitor_bit[s]),
                .ls_crc    (ls_crc[s*16 +: 16]),
                .ls_room   (ls_room[s]),
                .pins_in   (pins_in),
                .pins_chg  (pins_chg),
                .pin_mask  (sm_pin_mask[s*32 +: 32]),
                .pin_val   (sm_pin_val[s*32 +: 32]),
                .dir_mask  (sm_dir_mask[s*32 +: 32]),
                .dir_val   (sm_dir_val[s*32 +: 32]),
                .txq_data  (txq_dout[s*16 +: 16]),
                .txq_empty (txq_empty[s] | bk_tx_own[s]),
                .txq_full  (txq_full[s] & ~bk_tx_own[s]),
                .txq_pop   (txq_pop[s]),
                .rxq_data  (rxq_din[s*16 +: 16]),
                .rxq_full  (rxq_full[s] | bk_rx_own[s]),
                .rxq_push  (rxq_push[s]),
                .irq_flags (irq_flags),
                .irq_set   (sm_irq_set[s*2 +: 2]),
                .irq_clr   (sm_irq_clr[s*2 +: 2]),
                .x_o       (sm_x[s*16 +: 16]),
                .y_o       (sm_y[s*16 +: 16]),
                .osr_o     (sm_osr[s*16 +: 16]),
                .isr_o     (sm_isr[s*16 +: 16]),
                .crc_o     (sm_crc[s*16 +: 16]),
                .cnt_o     (sm_cnt[s*16 +: 16]),
                .busy_o    (sm_busy[s*2 +: 2]),
                .fresh     (sm_fresh[s]),
                .slot      (sm_slot[s]),
                .dbg_stop  (dbg_stop[s]),
                .freeze    (sm_freeze[s]),
                .cfg_we    (cfg_we[s]),
                .cfg_sel   (cfg_sel),
                .cfg_data  (cfg_data)
            );
        end
    endgenerate

    // ------------------------------------------------------------------
    // IRQ flags: shared by the state machines and seen by the host
    // A set in the same cycle as a clear wins.
    // ------------------------------------------------------------------
    reg [1:0] irq_set_any, irq_clr_any;
    integer   k;
    always @(*) begin
        irq_set_any = host_irq_set | v3_irq_set;
        irq_clr_any = host_irq_clr;
        for (k = 0; k < NUM_SM; k = k + 1) begin
            irq_set_any = irq_set_any | sm_irq_set[k*2 +: 2];
            irq_clr_any = irq_clr_any | sm_irq_clr[k*2 +: 2];
        end
    end

    always @(posedge clk or negedge rst_i_n) begin
        if (!rst_i_n) irq_flags <= 2'b00;
        else        irq_flags <= (irq_flags & ~irq_clr_any) | irq_set_any;
    end

    // ------------------------------------------------------------------
    // Version 3: settings, events, routes, timers, shifters, debugger
    // ------------------------------------------------------------------
    v3_core #(
        .CLK_KHZ (CLK_KHZ), .NT (NT), .NS (NS), .ND (ND), .XW (XW), .P_GUARD (P_GUARD), .P_SEQ (P_SEQ), .P_CNT (P_CNT),
        .G_ROWS (G_ROWS), .G_EVS (G_EVS), .G_LIMS (G_LIMS), .S_STATES (S_STATES), .C_CH (C_CH), .C_NUM (C_NUM), .F_BYTES (F_BYTES),
        .P_PRX (P_PRX), .P_PTX (P_PTX), .P_MANCH (P_MANCH), .P_LINE (P_LINE)
    ) u_v3 (
        .clk (clk), .rst_n (rst_i_n),
        .clean (x_clean), .x_we (x_we), .x_rd (x_rd), .x_addr (x_addr), .x_data (x_data), .x_word (x_word),
        .ctl (x_ctl), .x_op (x_op), .dbg_cmd (x_dbg), .ev_ack (x_ack), .denied (x_denied), .bad_frame (x_badframe),
        .attn (x_attn), .rev (x_rev), .tx_block (tx_block), .rx_block (rx_block),
        .run (run_mask[1:0]), .sm_rst (rst_sm), .sm_halted (sm_halted), .sm_pc (sm_pc), .sm_fresh (sm_fresh),
        .sm_slot (sm_slot), .sm_wait ({sm_busy[3], sm_busy[1]}), .sm_err (err_byte),
        .dbg_stop (dbg_stop), .dbg_halted (dbg_halted), .sm_freeze (sm_freeze),
        .sm_writes (sm_pin_mask[14:0] | sm_pin_mask[46:32] | {7'd0, sm_dir_mask[7:0] | sm_dir_mask[39:32]}),
        .sm_gid (sm_gid), .sm_pass (sm_gpass), .sm_tid (sm_tid), .sm_limit (sm_limit), .sm_adm (sm_adm), .sm_use (sm_use),
        .sm_done (sm_gdone), .sm_fail (sm_gfail), .sm_gwait (sm_gwait), .sm_restart (sm_restart), .sm_aux (sm_aux),
        .sm_aux_wrap (sm_aux_wrap),
        .ls_on (ls_on), .ls_go_rx (ls_go_rx), .ls_go_tx (ls_go_tx), .ls_load (ls_load), .ls_bit (ls_bit), .ls_take (ls_take),
        .ls_crc_start (ls_crc_start), .ls_ev (ls_ev), .ls_rx_bit (ls_rx_bit), .ls_end (ls_end), .ls_err (ls_err),
        .sm_frac(sm_frac),
        .monitor_start(monitor_start), .monitor_feed(monitor_feed), .monitor_bit(monitor_bit),
        .ls_crc_ok (ls_crc_ok), .ls_crc (ls_crc), .ls_room (ls_room),
        .txq_data (txq_dout), .txq_empty (txq_empty), .txq_full (txq_full), .txq_level (txq_level),
        .rxq_data (rxq_dout), .rxq_empty (rxq_empty), .rxq_full (rxq_full), .rxq_level (rxq_level),
        .q_clr (rst_sm | rst_q), .rx_accept (q_rx_push & ~rxq_full), .rx_word (q_rx_din),
        .rt_tx_push (rt_tx_push), .rt_tx_din (rt_tx_din), .rt_loop (rt_loop), .rt_loop_n (rt_loop_n), .rt_rx_pop (rt_rx_pop), .rt_tx_clr (rt_tx_clr), .rt_rx_clr (rt_rx_clr),
        .bk_tx_own (bk_tx_own), .bk_tx_pop (bk_tx_pop), .bk_rx_own (bk_rx_own), .bk_rx_push (bk_rx_push),
        .bk_rx_word (bk_rx_word), .irq_flags (irq_flags), .irq_set (v3_irq_set),
        .pins_in (pins_in), .view (view), .view_old (view_old), .raw (raw_in), .flt_on (flt_on), .flt_len (flt_len),
        .own (own), .own_out (own_out), .own_oe (own_oe), .own_release (own_release)
    );

    // ------------------------------------------------------------------
    // Pin unit
    // ------------------------------------------------------------------
    pio_pins #(.NUM_SM(NUM_SM)) u_pins (
        .clk      (clk),
        .rst_n    (rst_i_n),
        .clr      (rst_pins),
        .pin_mask (sm_pin_mask),
        .pin_val  (sm_pin_val),
        .dir_mask (sm_dir_mask),
        .dir_val  (sm_dir_val),
        .pins_in  (pins_in),
        .pins_chg (pins_chg),
        .flt_on   (flt_on),
        .flt_len  (flt_len),
        .view     (view),
        .view_old (view_old),
        .raw      (raw_in),
        .own      (own),
        .own_out  (own_out),
        .own_oe   (own_oe),
        .release_ (own_release),
        .quad_on  (quad_on),
        .quad_oe  (quad_oe),
        .quad_out (quad_out),
        .ui_hi    (ui_in[7:3]),
        .uio_in   (uio_in),
        .uo_pins  (uo_pins),
        .uio_out  (uio_out),
        .uio_oe   (uio_oe)
    );

    assign uo_out = {miso, uo_pins};

    // Unused input
    wire _unused = &{ena, run_mask[7:NUM_SM], tx_replayed, rx_replayed, 1'b0};

endmodule
