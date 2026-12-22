// SPDX-FileCopyrightText: © 2026 Siddhartha
// SPDX-License-Identifier: Apache-2.0
//
// v3_config: settings of the fabric, their check, commit and arm, the capability table and the status words.
//
// One bank of registers. The host writes it with command 11 while nothing runs, "commit" checks everything and locks
// the bank, "arm" lets the blocks work, "disarm" stops them at the end of the present burst and unlocks the bank.
// Reads at address +4000 give the same bank, so there is no second copy.
//
// Version 3.1: four timers and shifters, two deadlines, and a small bus (cfg_*, ext_*) to the blocks that keep their own
// registers (compare, guards, sequencer, ...). The addresses and the result codes of version 3 are unchanged.
//
// Results (status word 8001):  0 ok   1 locked, or a state machine runs   2 no such address   3 wrong order of commands
//   4 two owners for one pin or queue   5 value not possible   6 pin cannot be this output   7 disarm waits for the end
//
// The commit looks at the 17 outputs one after the other, so "live" comes 18 clocks after the command. A command on the
// host bus takes longer than that. Place of a wrong pin (8002): the pin register, or 00F0 + n for output n of xp_pin.

`default_nettype none

module v3_config #(
    parameter [15:0] CLK_KHZ  = 16'd48000,  // system clock, told to the host
    parameter [15:0] FEATURES = 16'h00FF,   // capability word 11
    parameter NT = 4,                       // timers, shifters, deadlines that exist
    parameter NS = 4,
    parameter ND = 2,
    parameter XW = 64,                      // program words per state machine with an upper half
    parameter G_ROWS = 16, G_EVS = 16, S_STATES = 16, C_CH = 4, F_BYTES = 32     // sizes, only told to the host
) (
    input  wire         clk,
    input  wire         rst_n,
    input  wire         clean,          // command 09 E3
    input  wire         sm_run,         // a state machine runs

    // From spi_host
    input  wire         we,             // command 11
    input  wire [15:0]  addr,           // also the read address of 10 (addr[15:14] = 11) and 12
    input  wire [15:0]  wdata,
    input  wire         rd,             // read addr: rdata is valid one clock later
    output reg  [15:0]  rdata,
    input  wire         ctl,            // command 14
    input  wire [7:0]   ctl_op,

    // Control
    output reg          live,           // committed
    output reg          armed,
    output reg          ending,
    output wire         abort,
    output wire         zero,           // a new arm: counters back to 0
    input  wire         idle,           // no burst is running

    // Blocks with their own registers
    output wire         cfg_we_o,       // write now (not live, no machine runs)
    output wire [15:0]  cfg_addr_o,     // bit 14 is 0
    output wire [15:0]  cfg_data_o,
    output wire         clear_o,        // switches to 0
    input  wire         ext_hit,
    input  wire [15:0]  ext_word,
    input  wire         ext_bad,
    input  wire [15:0]  ext_bad_at,
    input  wire [511:0] ext_stat,       // words 8100 .. 811F
    input  wire [4:0]   xp_used,        // output pins of these blocks
    input  wire [24:0]  xp_pin,

    // Settings
    output wire [1:0]   route,
    output wire [1:0]   route_set,      // the register itself, for the check at the commit
    output wire [15:0]  attn_mask,
    output wire [1:0]   rev,
    output wire [38:0]  flt,
    output wire [55:0]  edges,
    output wire [383:0] tim,            // per timer 96: {frac, 11'd0, trig[4], flag, trig[3:0], hold, lead, sel, clk, toggles, half, mode}
    output wire [75:0]  shf,            // per shifter 19: {par, src[2], order, queue, src[1:0], pin, width}
    output wire [7:0]   shf_role,
    output wire [111:0] lut_cfg,
    output wire [63:0]  lut_tab,
    output wire [137:0] ddl,            // per deadline 69: {timer[1], irq1, irq0, timer[0], on, period, first}
    output wire [13:0]  bp,             // per state machine {on, address}
    output wire         dbg_freeze,
    output wire         dbg_pop,

    // Status
    input  wire [15:0]  events,
    input  wire [31:0]  moves,
    input  wire [31:0]  now,
    input  wire [255:0] stat            // words 8006, 8009 .. 8017, see v3_core
);
    // ------------------------------------------------------------------
    // Address
    // ------------------------------------------------------------------
    wire [7:0]  page = {addr[15], 1'b0, addr[13:8]};    // bit 14: "active" view, the same bank
    wire [7:0]  a    = addr[7:0];
    wire        is_g    = (page == 8'h00) && (a[7:2] == 6'd0);
    wire        is_flt  = (page == 8'h00) && (a[7:4] == 4'h1) && (a[3:0] < 4'd13);
    wire        is_edge = (page == 8'h00) && (a[7:3] == 5'b00100);
    wire        is_tim  = (page == 8'h01) && ({24'd0, a} < NT*16) && (a[3:0] < 4'd10);
    wire        is_shf  = (page == 8'h02) && ({24'd0, a} < NS*16) && (a[3:0] < 4'd7);
    wire        is_lut  = (page == 8'h03) && (a[7:4] == 4'd0) && (a[1:0] != 2'd3);
    wire        is_ddl  = (page == 8'h04) && (a[7:4] == 4'd1) && ({31'd0, a[3]} < ND) && (a[2:0] < 3'd5);
    wire        is_bp   = (page == 8'h05) && (a < 8'd3);

    reg  chk;                                           // the commit looks at the pins
    wire known = is_g || is_flt || is_edge || is_bp || is_tim || is_shf || is_lut || is_ddl || (ext_hit && !addr[15]);
    wire open_ = !live && !sm_run && !chk;
    // Breakpoints may change at any time: the debugger needs them while the engine is loaded
    wire wr    = we && !addr[14] && (open_ || is_bp);
    wire clear = clean || (ctl && (ctl_op == 8'd4) && !live);

    assign cfg_we_o   = we && !addr[14] && open_;
    assign cfg_addr_o = {addr[15], 1'b0, addr[13:0]};
    assign cfg_data_o = wdata;
    assign clear_o    = clear;

    // ------------------------------------------------------------------
    // The bank. "clear" writes 0 through the common data input: one gate per register instead of one per bit
    // ------------------------------------------------------------------
    wire [15:0] d = wdata & {16{!clear}};

    reg        g_en;
    reg [1:0]  g_route, g_rev;
    reg [15:0] g_attn;
    reg [2:0]  r_flt  [0:12];
    reg [6:0]  r_edge [0:7];
    reg [6:0]  r_bp   [0:1];
    reg [1:0]  r_dbg;
    reg [2:0]  t_mode [0:3];
    reg [15:0] t_half [0:3];
    reg [15:0] t_tog  [0:3];
    reg [4:0]  t_clk  [0:3];
    reg [4:0]  t_sel  [0:3];
    reg [7:0]  t_lead [0:3];
    reg [7:0]  t_hold [0:3];
    reg [4:0]  t_trig [0:3];
    reg [2:0]  t_flag [0:3];
    reg [15:0] t_frac [0:3];
    reg [1:0]  s_role [0:3];
    reg [4:0]  s_wid  [0:3];
    reg [4:0]  s_pin  [0:3];
    reg [2:0]  s_src  [0:3];
    reg        s_que  [0:3];
    reg [2:0]  s_ord  [0:3];
    reg [1:0]  s_par  [0:3];
    reg [14:0] l_in   [0:3];
    reg [10:0] l_ctl  [0:3];
    reg [15:0] l_tab  [0:3];
    reg [31:0] d_first [0:1];
    reg [31:0] d_per   [0:1];
    reg [4:0]  d_ctl   [0:1];

    always @(posedge clk or negedge rst_n) begin
        if (!rst_n) begin
            g_en    <= 1'b0;
            g_route <= 2'd0;
            g_rev   <= 2'd0;
            g_attn  <= 16'd0;
            r_dbg   <= 2'd0;
        end else begin
            if (clear || (wr && is_g && (a[1:0] == 2'd0))) g_en    <= d[0];
            if (clear || (wr && is_g && (a[1:0] == 2'd1))) g_route <= d[1:0];
            if (clear || (wr && is_g && (a[1:0] == 2'd2))) g_attn  <= d;
            if (clear || (wr && is_g && (a[1:0] == 2'd3))) g_rev   <= d[1:0];
            if (clear || (wr && is_bp && a[1]))            r_dbg   <= d[1:0];
        end
    end

    genvar g;
    generate
        for (g = 0; g < 13; g = g + 1) begin : g_f
            always @(posedge clk or negedge rst_n)
                if (!rst_n) r_flt[g] <= 3'd0;
                else if (clear || (wr && is_flt && (a[3:0] == g))) r_flt[g] <= d[2:0];
            assign flt[g*3 +: 3] = r_flt[g];
        end
        for (g = 0; g < 8; g = g + 1) begin : g_e
            always @(posedge clk or negedge rst_n)
                if (!rst_n) r_edge[g] <= 7'd0;
                else if (clear || (wr && is_edge && (a[2:0] == g))) r_edge[g] <= d[6:0];
            assign edges[g*7 +: 7] = r_edge[g];
        end
        for (g = 0; g < 2; g = g + 1) begin : g_b
            always @(posedge clk or negedge rst_n)
                if (!rst_n) r_bp[g] <= 7'd0;
                else if (clear || (wr && is_bp && !a[1] && (a[0] == g))) r_bp[g] <= {d[15], d[5:0]};
            assign bp[g*7 +: 7] = r_bp[g];
        end
        // Timers, shifters, tables. "clear" takes the switches only, and what an image for version 3 does not write
        for (g = 0; g < 4; g = g + 1) begin : g_4
            wire wt = wr && is_tim && (a[5:4] == g) && (g < NT);      // (registers of a missing one go away in synthesis)
            wire ws = wr && is_shf && (a[5:4] == g) && (g < NS);
            wire wl = wr && is_lut && (a[3:2] == g);
            always @(posedge clk or negedge rst_n) begin
                if (!rst_n) begin
                    t_mode[g] <= 3'd0;  t_half[g] <= 16'd0; t_tog[g]  <= 16'd0; t_clk[g]  <= 5'd31; t_sel[g] <= 5'd31;
                    t_lead[g] <= 8'd0;  t_hold[g] <= 8'd0;  t_trig[g] <= 5'd0;  t_flag[g] <= 3'd0;  t_frac[g] <= 16'd0;
                    s_role[g] <= 2'd0;  s_wid[g]  <= 5'd0;  s_pin[g]  <= 5'd31; s_src[g]  <= 3'd0;
                    s_que[g]  <= 1'b0;  s_ord[g]  <= 3'd0;  s_par[g]  <= 2'd0;
                    l_in[g]   <= 15'd0; l_ctl[g]  <= 11'd0; l_tab[g]  <= 16'd0;
                end else begin
                    if (clear || (wt && (a[3:0] == 4'd0))) t_mode[g] <= d[2:0];
                    if (wt && (a[3:0] == 4'd1))            t_half[g] <= wdata;
                    if (wt && (a[3:0] == 4'd2))            t_tog[g]  <= wdata;
                    if (wt && (a[3:0] == 4'd3))            t_clk[g]  <= wdata[4:0];
                    if (wt && (a[3:0] == 4'd4))            t_sel[g]  <= wdata[4:0];
                    if (wt && (a[3:0] == 4'd5))            t_lead[g] <= wdata[7:0];
                    if (wt && (a[3:0] == 4'd6))            t_hold[g] <= wdata[7:0];
                    if (wt && (a[3:0] == 4'd7))            t_trig[g] <= wdata[4:0];
                    if (wt && (a[3:0] == 4'd8))            t_flag[g] <= wdata[2:0];
                    if (clear || (wt && (a[3:0] == 4'd9))) t_frac[g] <= d;
                    if (clear || (ws && (a[2:0] == 3'd0))) s_role[g] <= d[1:0];
                    if (ws && (a[2:0] == 3'd1))            s_wid[g]  <= wdata[4:0];
                    if (ws && (a[2:0] == 3'd2))            s_pin[g]  <= wdata[4:0];
                    if (ws && (a[2:0] == 3'd3))            s_src[g]  <= wdata[2:0];
                    if (ws && (a[2:0] == 3'd4))            s_que[g]  <= wdata[0];
                    if (ws && (a[2:0] == 3'd5))            s_ord[g]  <= wdata[2:0];
                    if (clear || (ws && (a[2:0] == 3'd6))) s_par[g]  <= d[1:0];
                    if (wl && (a[1:0] == 2'd0))            l_in[g]   <= wdata[14:0];
                    if (wl && (a[1:0] == 2'd1))            l_ctl[g][4:0]  <= wdata[4:0];
                    if (clear || (wl && (a[1:0] == 2'd1))) l_ctl[g][10:5] <= d[10:5];
                    if (wl && a[1])                        l_tab[g]  <= wdata;
                end
            end
            assign tim[g*96 +: 96] = {t_frac[g], 11'd0, t_trig[g][4], t_flag[g], t_trig[g][3:0], t_hold[g], t_lead[g],
                                      t_sel[g], t_clk[g], t_tog[g], t_half[g], t_mode[g]};
            assign shf[g*19 +: 19] = {s_par[g], s_src[g][2], s_ord[g], s_que[g], s_src[g][1:0], s_pin[g], s_wid[g]};
            assign shf_role[g*2 +: 2]  = s_role[g];
            assign lut_cfg[g*28 +: 28] = {2'b00, l_ctl[g], l_in[g]};
            assign lut_tab[g*16 +: 16] = l_tab[g];
        end
        for (g = 0; g < 2; g = g + 1) begin : g_d
            wire wd = wr && is_ddl && (a[3] == g) && (g < ND);
            always @(posedge clk or negedge rst_n) begin
                if (!rst_n) begin
                    d_first[g] <= 32'd0; d_per[g] <= 32'd0; d_ctl[g] <= 5'd0;
                end else begin
                    if (wd && (a[2:0] == 3'd0)) d_first[g][15:0]  <= wdata;
                    if (wd && (a[2:0] == 3'd1)) d_first[g][31:16] <= wdata;
                    if (wd && (a[2:0] == 3'd2)) d_per[g][15:0]    <= wdata;
                    if (wd && (a[2:0] == 3'd3)) d_per[g][31:16]   <= wdata;
                    if (clear || (wd && a[2]))  d_ctl[g]          <= d[4:0];
                end
            end
            assign ddl[g*69 +: 69] = {d_ctl[g], d_per[g], d_first[g]};
        end
    endgenerate

    assign route      = live ? g_route : 2'd0;
    assign route_set  = g_route;
    assign rev        = live ? g_rev   : 2'd0;
    assign attn_mask  = g_attn;
    assign dbg_freeze = r_dbg[0];
    assign dbg_pop    = r_dbg[1];

    // ------------------------------------------------------------------
    // The check, first part: values. The last line that finds something wins
    // ------------------------------------------------------------------
    reg  [3:0]  bad;                    // result code, 0 = fine
    reg  [15:0] bad_at;
    reg  [3:0]  t_burst;                // timers that can clock a shifter
    integer     p, q;
    always @(*) begin
        bad    = ext_bad ? 4'd5 : 4'd0;
        bad_at = ext_bad ? ext_bad_at : 16'd0;
        for (p = 0; p < 4; p = p + 1) t_burst[p] = (t_mode[p] == 3'd1);
        if (g_route == 2'b11) begin
            bad = 4'd4; bad_at = 16'h0001;
        end
        for (p = 0; p < 8; p = p + 1)
            if (r_edge[p][3:0] > 4'd12) begin
                bad = 4'd5; bad_at = 16'h0020 + p[15:0];
            end
        for (p = 0; p < 4; p = p + 1) begin
            if ((t_mode[p] > 3'd4) ||
                ((t_mode[p] == 3'd1 || t_mode[p] == 3'd2 || t_mode[p] == 3'd3) && (t_half[p] == 16'd0)) ||
                ((t_mode[p] == 3'd1 || t_mode[p] == 3'd3) && (t_tog[p] == 16'd0)) ||
                ((t_mode[p] == 3'd1) && t_tog[p][0])) begin
                bad = 4'd5; bad_at = {8'h01, 2'd0, p[1:0], 4'd0};
            end
            if ((s_role[p] == 2'd3) || ((s_role[p] != 2'd0) &&
                ((s_wid[p] == 5'd0) || (s_wid[p] > 5'd16) || (s_pin[p] > 5'd19) ||
                 (s_src[p][1] ? (s_src[p] != 3'd2) : !t_burst[{s_src[p][2], s_src[p][0]}])))) begin
                bad = 4'd5; bad_at = {8'h02, 2'd0, p[1:0], 4'd0};
            end
            // Parallel: receive only, whole groups in a word, all inputs exist
            if ((s_role[p] != 2'd0) && (s_par[p] != 2'd0) &&
                ((s_role[p] != 2'd2) || s_wid[p][0] || (s_par[p][1] && s_wid[p][1]) || ((s_par[p] == 2'd3) && s_wid[p][2]) ||
                 (s_pin[p] > ((s_par[p] == 2'd1) ? 5'd18 : (s_par[p] == 2'd2) ? 5'd16 : 5'd12)))) begin
                bad = 4'd5; bad_at = {8'h02, 2'd0, p[1:0], 4'd6};
            end
        end
        for (p = 0; p < 2; p = p + 1)
            if (d_ctl[p][0] && ((d_per[p] == 32'd0) || d_per[p][31] || d_first[p][31] || ({30'd0, d_ctl[p][4], d_ctl[p][1]} >= NT))) begin
                bad = 4'd5; bad_at = {12'h041, p[0], 3'd2};
            end
        for (p = 1; p < 4; p = p + 1)
            for (q = 0; q < p; q = q + 1)
                if ((s_role[p] != 2'd0) && (s_role[p] == s_role[q]) && (s_que[p] == s_que[q])) begin
                    bad = 4'd4; bad_at = {8'h02, 2'd0, p[1:0], 4'd4};
                end
    end

    // ------------------------------------------------------------------
    // Second part: the outputs, one per clock. 0-7 clock and select of the timers (31 = none), 8-11 data of the transmitting
    // shifters, 12-16 the other blocks
    // ------------------------------------------------------------------
    reg  [4:0]   k;
    reg  [15:0]  seen;                  // pins that have an owner already
    reg  [31:0]  ou, oo;                // used, open drain
    reg  [159:0] ob;                    // 5 x 32: bit b of the pin of every output
    integer      m, b;
    always @(*) begin
        ou = 32'd0;
        oo = 32'd0;
        ob = 160'd0;
        for (m = 0; m < 4; m = m + 1) begin
            ou[m*2]     = (t_mode[m] != 3'd0) && (t_clk[m] != 5'd31);
            ou[m*2 + 1] = (t_mode[m] != 3'd0) && (t_sel[m] != 5'd31);
            ou[8 + m]   = (s_role[m] == 2'd1);
            oo[8 + m]   = s_ord[m][1];
            for (b = 0; b < 5; b = b + 1) begin
                ob[b*32 + m*2]     = t_clk[m][b];
                ob[b*32 + m*2 + 1] = t_sel[m][b];
                ob[b*32 + 8 + m]   = s_pin[m][b];
            end
        end
        for (m = 0; m < 5; m = m + 1) begin
            ou[12 + m] = xp_used[m];
            for (b = 0; b < 5; b = b + 1) ob[b*32 + 12 + m] = xp_pin[m*5 + b];
        end
    end
    wire [4:0]  o_pin = {ob[{3'd4, k}], ob[{3'd3, k}], ob[{3'd2, k}], ob[{3'd1, k}], ob[{3'd0, k}]};
    wire        o_far = (o_pin > 5'd14);
    wire        o_two = !o_far && seen[o_pin[3:0]];
    wire        o_bad = ou[k] && (o_far || (oo[k] && o_pin[3]) || o_two);
    wire [15:0] o_at  = (k[4:3] == 2'd0)              ? {8'h01, 2'd0, k[2:1], k[0] ? 4'd4 : 4'd3} :
                        ((k[4:2] == 3'b010) ? {8'h02, 2'd0, k[1:0], 4'd2} : {8'h00, 5'b11110, k[4], k[1:0]});

    // ------------------------------------------------------------------
    // Commit, arm, disarm (command 14)
    // ------------------------------------------------------------------
    reg [3:0]  result;
    reg [15:0] fault_at;
    wire arm_now = ctl && (ctl_op == 8'd2) && live && !armed;
    assign abort = clean || (ctl && (ctl_op == 8'd3));
    assign zero  = arm_now;

    always @(posedge clk or negedge rst_n) begin
        if (!rst_n) begin
            live     <= 1'b0;
            armed    <= 1'b0;
            ending   <= 1'b0;
            chk      <= 1'b0;
            k        <= 5'd0;
            seen     <= 16'd0;
            result   <= 4'd0;
            fault_at <= 16'd0;
        end else if (clean) begin
            live     <= 1'b0;
            armed    <= 1'b0;
            ending   <= 1'b0;
            chk      <= 1'b0;
            result   <= 4'd0;
            fault_at <= 16'd0;
        end else begin
            if (ending && idle) begin
                live   <= 1'b0;
                armed  <= 1'b0;
                ending <= 1'b0;
                result <= 4'd0;
            end
            if (chk) begin
                k <= k + 5'd1;
                if (ou[k] && !o_far) seen[o_pin[3:0]] <= 1'b1;
                if (o_bad) begin
                    result   <= o_two ? 4'd4 : 4'd6;
                    fault_at <= o_at;
                end
                if (k[4]) begin
                    chk  <= 1'b0;
                    live <= (result == 4'd0) && !o_bad;
                end
            end
            if (we) begin
                result   <= (addr[14] || !known) ? 4'd2 : (open_ || is_bp) ? 4'd0 : 4'd1;
                fault_at <= addr;
            end
            if (ctl) case (ctl_op)
                8'd0: begin
                    if (armed && !(ending && idle)) begin
                        ending <= 1'b1;
                        result <= 4'd7;
                    end else begin
                        live   <= 1'b0;
                        chk    <= 1'b0;
                        result <= 4'd0;
                    end
                end
                8'd1: begin
                    if (live || sm_run || !g_en) result <= live ? 4'd3 : sm_run ? 4'd1 : 4'd3;
                    else begin
                        chk      <= 1'b1;
                        k        <= 5'd0;
                        seen     <= 16'd0;
                        result   <= bad;
                        fault_at <= bad_at;
                    end
                end
                8'd2: begin
                    if (arm_now) armed <= 1'b1;
                    result <= arm_now ? 4'd0 : 4'd3;
                end
                8'd3: begin
                    live   <= 1'b0;
                    armed  <= 1'b0;
                    ending <= 1'b0;
                    chk    <= 1'b0;
                    result <= 4'd0;
                end
                8'd4: begin
                    if (!live) chk <= 1'b0;
                    result <= live ? 4'd1 : 4'd0;
                end
                default: result <= 4'd2;
            endcase
        end
    end

    // ------------------------------------------------------------------
    // Reading: capability table (C000), settings, status (8000, 8100). One register, so no long path to MISO
    // ------------------------------------------------------------------
    reg [15:0] now_hi;
    reg [15:0] rd_w;
    always @(*) begin
        rd_w = 16'd0;
        if (addr[15:14] == 2'b11) begin
            case (addr[7:0])
                8'h00:   rd_w = 16'h0310;                       // ABI
                8'h01:   rd_w = 16'h0202;                       // state machines, IRQ flags
                8'h02:   rd_w = 16'h0040;                       // words per state machine
                8'h03:   rd_w = 16'h2008;                       // word width, queue depth
                8'h04:   rd_w = {NT[7:0], NS[7:0]};              // timers, shifters
                8'h05:   rd_w = 16'h0404;                       // tables, state bits
                8'h06:   rd_w = 16'h0D08;                       // inputs, edge channels
                8'h07:   rd_w = 16'h03FF;                       // items 1 .. 10 (8 = match)
                8'h08:   rd_w = 16'h0039;                       // item 17, 20 fabric, 21 SPI bursts, 22 exclusive queues
                8'h09:   rd_w = CLK_KHZ;
                8'h0A:   rd_w = 16'h0002;                       // map revision
                8'h0B:   rd_w = 16'h0010;                       // shifter width
                8'h0C:   rd_w = 16'h0002;                       // build profile: with the fabric
                8'h0D:   rd_w = FEATURES[0] ? {G_ROWS[7:0], G_EVS[7:0]} : 16'd0;  // guard rows, guard events
                8'h0E:   rd_w = FEATURES[1] ? S_STATES[15:0] : 16'd0;  // sequencer states
                8'h0F:   rd_w = F_BYTES[15:0];                   // bytes of the frame buffer
                8'h10:   rd_w = {6'd0, {2{FEATURES[3]}} & 2'd2, 6'd0, {2{FEATURES[4]}} & 2'd2};  // pulse channels: receive, transmit
                8'h11:   rd_w = FEATURES;
                8'h12:   rd_w = {C_CH[7:0], 6'd0, {2{FEATURES[2]}} & 2'd2};     // compare channels, counters
                8'h13:   rd_w = ND[15:0];                        // deadlines
                8'h14:   rd_w = XW[15:0];                        // guarded program words per state machine
                default: rd_w = 16'd0;
            endcase
        end else if (addr[15]) begin
            if (addr[7:5] == 3'd0) begin
                if (addr[8]) rd_w = ext_stat[{addr[4:0], 4'd0} +: 16];
                else case (addr[4:0])
                    5'h00:   rd_w = {12'd0, (result != 4'd0) && (result != 4'd7), !idle, armed, live};
                    5'h01:   rd_w = {12'd0, result};
                    5'h02:   rd_w = fault_at;
                    5'h03:   rd_w = events;
                    5'h04:   rd_w = moves[15:0];
                    5'h05:   rd_w = moves[31:16];
                    5'h06:   rd_w = stat[15:0];
                    5'h07:   rd_w = now[15:0];
                    5'h08:   rd_w = now_hi;
                    default: if (addr[4:0] < 5'h18) rd_w = stat[{addr[3:0] ^ 4'h8, 4'd0} +: 16];
                endcase
            end
        end else begin
            if (ext_hit) rd_w = ext_word;
            if (is_g) case (a[1:0])
                2'd0:    rd_w = {15'd0, g_en};
                2'd1:    rd_w = {14'd0, g_route};
                2'd2:    rd_w = g_attn;
                default: rd_w = {14'd0, g_rev};
            endcase
            if (is_flt)  rd_w = {13'd0, r_flt[a[3:0]]};
            if (is_edge) rd_w = {9'd0, r_edge[a[2:0]]};
            if (is_bp)   rd_w = a[1] ? {14'd0, r_dbg} : {r_bp[a[0]][6], 9'd0, r_bp[a[0]][5:0]};
            if (is_tim) case (a[3:0])
                4'd0:    rd_w = {13'd0, t_mode[a[5:4]]};
                4'd1:    rd_w = t_half[a[5:4]];
                4'd2:    rd_w = t_tog[a[5:4]];
                4'd3:    rd_w = {11'd0, t_clk[a[5:4]]};
                4'd4:    rd_w = {11'd0, t_sel[a[5:4]]};
                4'd5:    rd_w = {8'd0, t_lead[a[5:4]]};
                4'd6:    rd_w = {8'd0, t_hold[a[5:4]]};
                4'd7:    rd_w = {11'd0, t_trig[a[5:4]]};
                4'd8:    rd_w = {13'd0, t_flag[a[5:4]]};
                default: rd_w = t_frac[a[5:4]];
            endcase
            if (is_shf) case (a[2:0])
                3'd0:    rd_w = {14'd0, s_role[a[5:4]]};
                3'd1:    rd_w = {11'd0, s_wid[a[5:4]]};
                3'd2:    rd_w = {11'd0, s_pin[a[5:4]]};
                3'd3:    rd_w = {13'd0, s_src[a[5:4]]};
                3'd4:    rd_w = {15'd0, s_que[a[5:4]]};
                3'd5:    rd_w = {13'd0, s_ord[a[5:4]]};
                default: rd_w = {14'd0, s_par[a[5:4]]};
            endcase
            if (is_lut) case (a[1:0])
                2'd0:    rd_w = {1'b0, l_in[a[3:2]]};
                2'd1:    rd_w = {5'd0, l_ctl[a[3:2]]};
                default: rd_w = l_tab[a[3:2]];
            endcase
            if (is_ddl) case (a[2:0])
                3'd0:    rd_w = d_first[a[3]][15:0];
                3'd1:    rd_w = d_first[a[3]][31:16];
                3'd2:    rd_w = d_per[a[3]][15:0];
                3'd3:    rd_w = d_per[a[3]][31:16];
                default: rd_w = {11'd0, d_ctl[a[3]]};
            endcase
        end
    end

    always @(posedge clk or negedge rst_n) begin
        if (!rst_n) begin
            rdata  <= 16'd0;
            now_hi <= 16'd0;
        end else if (rd) begin
            rdata  <= rd_w;
            if (addr == 16'h8007) now_hi <= now[31:16];         // both halves belong to one moment
        end
    end
endmodule
