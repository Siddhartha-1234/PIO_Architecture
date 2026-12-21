// SPDX-FileCopyrightText: © 2026 Siddhartha
// SPDX-License-Identifier: Apache-2.0
//
// v3_config: settings of the V3 blocks, their check, commit and arm, the capability table and the status words.
//
// One bank of registers. The host writes it with command 11 while nothing runs, "commit" checks everything and locks
// the bank, "arm" lets the timers, shifters, routes and logic work, "disarm" stops them at the end of the present burst and
// unlocks the bank. Reads at address +4000 give the same bank, so there is no second copy.
// The addresses are listed in docs/v3.md and generated tools use spec/abi.json.
//
// Results (status word 8001):  0 ok   1 locked, or a state machine runs   2 no such address   3 wrong order of commands
//   4 two owners for one pin or queue   5 value not possible   6 pin cannot be an output   7 disarm waits for the end

`default_nettype none

module v3_config #(
    parameter FABRIC = 1                // 0 = without timers, shifters, logic, match and deadline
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

    // Settings
    output wire [1:0]   route,
    output wire [15:0]  attn_mask,
    output wire [1:0]   rev,
    output wire [38:0]  flt,
    output wire [55:0]  edges,
    output wire [159:0] tim,            // per timer, 80 bits
    output wire [31:0]  shf,            // per shifter, 16 bits: {order, queue, clock source, pin, width}
    output wire [3:0]   shf_role,
    output wire [111:0] lut_cfg,
    output wire [63:0]  lut_tab,
    output wire [71:0]  mat,            // per match unit, 36 bits
    output wire [67:0]  ddl,
    output wire [13:0]  bp,             // per state machine {on, address}
    output wire         dbg_freeze,
    output wire         dbg_pop,

    // Status
    input  wire [15:0]  events,
    input  wire [31:0]  moves,
    input  wire [31:0]  now,
    input  wire [255:0] stat            // words 8006, 8009 .. 8017, see v3_core
);
    integer i;

    // ------------------------------------------------------------------
    // The bank
    // ------------------------------------------------------------------
    reg        g_en;
    reg [1:0]  g_route, g_rev;
    reg [15:0] g_attn;
    reg [2:0]  r_flt  [0:12];
    reg [6:0]  r_edge [0:7];
    reg [6:0]  r_bp   [0:1];
    reg [1:0]  r_dbg;

    wire [7:0]  page = addr[15:8] & 8'hBF;              // bit 14: "active" view, the same bank
    wire [7:0]  a    = addr[7:0];
    wire        is_g    = (page == 8'h00) && (a[7:2] == 6'd0);
    wire        is_flt  = (page == 8'h00) && (a[7:4] == 4'h1) && (a[3:0] < 4'd13);
    wire        is_edge = (page == 8'h00) && (a[7:3] == 5'b00100);
    wire        is_bp   = (page == 8'h05) && (a < 8'd3);
    wire        is_tim, is_shf, is_lut, is_mat, is_ddl;
    wire [15:0] fab_word;

    wire known = is_g || is_flt || is_edge || is_bp || is_tim || is_shf || is_lut || is_mat || is_ddl;
    wire open_ = !live && !sm_run;
    // Breakpoints may change at any time: the debugger needs them while the engine is loaded
    wire wr    = we && !addr[14] && known && (open_ || is_bp);
    wire clear = clean || (ctl && (ctl_op == 8'd4) && !live);

    always @(posedge clk or negedge rst_n) begin
        if (!rst_n) begin
            g_en    <= 1'b0;
            g_route <= 2'd0;
            g_rev   <= 2'd0;
            g_attn  <= 16'd0;
            r_dbg   <= 2'd0;
            for (i = 0; i < 13; i = i + 1) r_flt[i]  <= 3'd0;
            for (i = 0; i < 8;  i = i + 1) r_edge[i] <= 7'd0;
            for (i = 0; i < 2;  i = i + 1) r_bp[i]   <= 7'd0;
        end else if (clear) begin
            g_en    <= 1'b0;
            g_route <= 2'd0;
            g_rev   <= 2'd0;
            g_attn  <= 16'd0;
            r_dbg   <= 2'd0;
            for (i = 0; i < 13; i = i + 1) r_flt[i]  <= 3'd0;
            for (i = 0; i < 8;  i = i + 1) r_edge[i] <= 7'd0;
            for (i = 0; i < 2;  i = i + 1) r_bp[i]   <= 7'd0;
        end else if (wr) begin
            if (is_g) case (a[1:0])
                2'd0:    g_en    <= wdata[0];
                2'd1:    g_route <= wdata[1:0];
                2'd2:    g_attn  <= wdata;
                default: g_rev   <= wdata[1:0];
            endcase
            if (is_flt)  r_flt[a[3:0]]  <= wdata[2:0];
            if (is_edge) r_edge[a[2:0]] <= wdata[6:0];
            if (is_bp) begin
                if (a[1]) r_dbg      <= wdata[1:0];
                else      r_bp[a[0]] <= {wdata[15], wdata[5:0]};
            end
        end
    end

    assign route      = live ? g_route : 2'd0;
    assign rev        = live ? g_rev   : 2'd0;
    assign attn_mask  = g_attn;
    assign bp         = {r_bp[1], r_bp[0]};
    assign dbg_freeze = r_dbg[0];
    assign dbg_pop    = r_dbg[1];
    genvar g;
    generate
        for (g = 0; g < 13; g = g + 1) begin : g_f
            assign flt[g*3 +: 3] = r_flt[g];
        end
        for (g = 0; g < 8; g = g + 1) begin : g_e
            assign edges[g*7 +: 7] = r_edge[g];
        end
    endgenerate

    // ------------------------------------------------------------------
    // Settings of the fabric, and their checks
    // ------------------------------------------------------------------
    reg  [3:0]  bad;                    // result code, 0 = fine
    reg  [15:0] bad_at;
    generate if (FABRIC != 0) begin : g_fab
        reg [2:0]  t_mode [0:1];
        reg [15:0] t_half [0:1];
        reg [15:0] t_tog  [0:1];
        reg [4:0]  t_clk  [0:1];
        reg [4:0]  t_sel  [0:1];
        reg [7:0]  t_lead [0:1];
        reg [7:0]  t_hold [0:1];
        reg [3:0]  t_trig [0:1];
        reg [2:0]  t_flag [0:1];
        reg [1:0]  s_role [0:1];
        reg [4:0]  s_wid  [0:1];
        reg [4:0]  s_pin  [0:1];
        reg [1:0]  s_src  [0:1];
        reg        s_que  [0:1];
        reg [2:0]  s_ord  [0:1];
        reg [27:0] l_cfg  [0:3];
        reg [15:0] l_tab  [0:3];
        reg [15:0] m_val  [0:1];
        reg [15:0] m_mask [0:1];
        reg [3:0]  m_ctl  [0:1];
        reg [31:0] d_first, d_per;
        reg [3:0]  d_ctl;
        integer    n;

        assign is_tim = (page == 8'h01) && (a[7:5] == 3'd0) && (a[3:0] < 4'd9);
        assign is_shf = (page == 8'h02) && (a[7:5] == 3'd0) && (a[3:0] < 4'd6);
        assign is_lut = (page == 8'h03) && (a[7:4] == 4'd0) && (a[1:0] != 2'd3);
        assign is_mat = (page == 8'h04) && (a[7:3] == 5'd0) && (a[1:0] != 2'd3);
        assign is_ddl = (page == 8'h04) && (a[7:4] == 4'd1) && (a[3:0] < 4'd5);

        always @(posedge clk or negedge rst_n) begin
            if (!rst_n) begin
                for (n = 0; n < 2; n = n + 1) begin
                    t_mode[n] <= 3'd0;  t_half[n] <= 16'd0; t_tog[n]  <= 16'd0; t_clk[n]  <= 5'd31; t_sel[n] <= 5'd31;
                    t_lead[n] <= 8'd0;  t_hold[n] <= 8'd0;  t_trig[n] <= 4'd0;  t_flag[n] <= 3'd0;
                    s_role[n] <= 2'd0;  s_wid[n]  <= 5'd0;  s_pin[n]  <= 5'd31; s_src[n]  <= 2'd0;
                    s_que[n]  <= 1'b0;  s_ord[n]  <= 3'd0;
                    m_val[n]  <= 16'd0; m_mask[n] <= 16'd0; m_ctl[n]  <= 4'd0;
                end
                for (n = 0; n < 4; n = n + 1) begin
                    l_cfg[n] <= 28'd0;  l_tab[n] <= 16'd0;
                end
                d_first <= 32'd0; d_per <= 32'd0; d_ctl <= 4'd0;
            end else if (clear) begin
                // Only the switches. The other bits have no effect without them, and clearing them would cost
                // one gate per bit
                for (n = 0; n < 2; n = n + 1) begin
                    t_mode[n] <= 3'd0;
                    s_role[n] <= 2'd0;
                    m_ctl[n]  <= 4'd0;
                end
                for (n = 0; n < 4; n = n + 1) l_cfg[n][27:20] <= 8'd0;
                d_ctl <= 4'd0;
            end else if (wr) begin
                if (is_tim) case (a[3:0])
                    4'd0:    t_mode[a[4]] <= wdata[2:0];
                    4'd1:    t_half[a[4]] <= wdata;
                    4'd2:    t_tog[a[4]]  <= wdata;
                    4'd3:    t_clk[a[4]]  <= wdata[4:0];
                    4'd4:    t_sel[a[4]]  <= wdata[4:0];
                    4'd5:    t_lead[a[4]] <= wdata[7:0];
                    4'd6:    t_hold[a[4]] <= wdata[7:0];
                    4'd7:    t_trig[a[4]] <= wdata[3:0];
                    default: t_flag[a[4]] <= wdata[2:0];
                endcase
                if (is_shf) case (a[3:0])
                    4'd0:    s_role[a[4]] <= wdata[1:0];
                    4'd1:    s_wid[a[4]]  <= wdata[4:0];
                    4'd2:    s_pin[a[4]]  <= wdata[4:0];
                    4'd3:    s_src[a[4]]  <= wdata[1:0];
                    4'd4:    s_que[a[4]]  <= wdata[0];
                    default: s_ord[a[4]]  <= wdata[2:0];
                endcase
                if (is_lut) case (a[1:0])
                    2'd0:    l_cfg[a[3:2]][14:0]  <= wdata[14:0];
                    2'd1:    l_cfg[a[3:2]][27:15] <= {2'b00, wdata[10:0]};
                    default: l_tab[a[3:2]]        <= wdata;
                endcase
                if (is_mat) case (a[1:0])
                    2'd0:    m_val[a[2]]  <= wdata;
                    2'd1:    m_mask[a[2]] <= wdata;
                    default: m_ctl[a[2]]  <= wdata[3:0];
                endcase
                if (is_ddl) case (a[2:0])
                    3'd0:    d_first[15:0]  <= wdata;
                    3'd1:    d_first[31:16] <= wdata;
                    3'd2:    d_per[15:0]    <= wdata;
                    3'd3:    d_per[31:16]   <= wdata;
                    default: d_ctl          <= wdata[3:0];
                endcase
            end
        end

        for (g = 0; g < 2; g = g + 1) begin : g_o
            assign tim[g*80 +: 80] = {12'd0, t_flag[g], t_trig[g], t_hold[g], t_lead[g], t_sel[g], t_clk[g],
                                      t_tog[g], t_half[g], t_mode[g]};
            assign shf[g*16 +: 16] = {s_ord[g], s_que[g], s_src[g], s_pin[g], s_wid[g]};
            assign mat[g*36 +: 36] = {m_ctl[g], m_mask[g], m_val[g]};
        end
        for (g = 0; g < 4; g = g + 1) begin : g_l
            assign lut_cfg[g*28 +: 28] = l_cfg[g];
            assign lut_tab[g*16 +: 16] = l_tab[g];
        end
        assign ddl = {d_ctl, d_per, d_first};

        // One read word. The bank is a plain and-or tree, not a shared bus of wires across the chip
        reg [15:0] w;
        always @(*) begin
            w = 16'd0;
            if (is_tim) case (a[3:0])
                4'd0:    w = {13'd0, t_mode[a[4]]};
                4'd1:    w = t_half[a[4]];
                4'd2:    w = t_tog[a[4]];
                4'd3:    w = {11'd0, t_clk[a[4]]};
                4'd4:    w = {11'd0, t_sel[a[4]]};
                4'd5:    w = {8'd0, t_lead[a[4]]};
                4'd6:    w = {8'd0, t_hold[a[4]]};
                4'd7:    w = {12'd0, t_trig[a[4]]};
                default: w = {13'd0, t_flag[a[4]]};
            endcase
            if (is_shf) case (a[3:0])
                4'd0:    w = {14'd0, s_role[a[4]]};
                4'd1:    w = {11'd0, s_wid[a[4]]};
                4'd2:    w = {11'd0, s_pin[a[4]]};
                4'd3:    w = {14'd0, s_src[a[4]]};
                4'd4:    w = {15'd0, s_que[a[4]]};
                default: w = {13'd0, s_ord[a[4]]};
            endcase
            if (is_lut) case (a[1:0])
                2'd0:    w = {1'b0, l_cfg[a[3:2]][14:0]};
                2'd1:    w = {5'd0, l_cfg[a[3:2]][25:15]};
                default: w = l_tab[a[3:2]];
            endcase
            if (is_mat) case (a[1:0])
                2'd0:    w = m_val[a[2]];
                2'd1:    w = m_mask[a[2]];
                default: w = {12'd0, m_ctl[a[2]]};
            endcase
            if (is_ddl) case (a[2:0])
                3'd0:    w = d_first[15:0];
                3'd1:    w = d_first[31:16];
                3'd2:    w = d_per[15:0];
                3'd3:    w = d_per[31:16];
                default: w = {12'd0, d_ctl};
            endcase
        end
        assign fab_word = w;

        // ---------------------------------------------------------------- the check
        // The six outputs: clock and select of the timers (31 = not used), data of transmitting shifters
        wire [29:0] op = {s_pin[1], s_pin[0], t_sel[1], t_clk[1], t_sel[0], t_clk[0]};
        wire [5:0]  ou = {s_role[1] == 2'd1, s_role[0] == 2'd1,
                          (t_mode[1] != 3'd0) && (t_sel[1] != 5'd31), (t_mode[1] != 3'd0) && (t_clk[1] != 5'd31),
                          (t_mode[0] != 3'd0) && (t_sel[0] != 5'd31), (t_mode[0] != 3'd0) && (t_clk[0] != 5'd31)};
        wire [95:0] oa = {16'h0212, 16'h0202, 16'h0114, 16'h0113, 16'h0104, 16'h0103};
        integer p, q;
        always @(*) begin
            bad    = 4'd0;
            bad_at = 16'd0;
            if (g_route == 2'b11) begin
                bad = 4'd4; bad_at = 16'h0001;
            end
            for (p = 0; p < 8; p = p + 1)
                if (r_edge[p][3:0] > 4'd12) begin
                    bad = 4'd5; bad_at = 16'h0020 + p[15:0];
                end
            for (p = 0; p < 2; p = p + 1) begin
                if ((t_mode[p] > 3'd4) ||
                    ((t_mode[p] == 3'd1 || t_mode[p] == 3'd2 || t_mode[p] == 3'd3) && (t_half[p] == 16'd0)) ||
                    ((t_mode[p] == 3'd1 || t_mode[p] == 3'd3) && (t_tog[p] == 16'd0)) ||
                    ((t_mode[p] == 3'd1) && t_tog[p][0])) begin
                    bad = 4'd5; bad_at = 16'h0100 + {11'd0, p[0], 4'd0};
                end
                if ((s_role[p] == 2'd3) || ((s_role[p] != 2'd0) &&
                    ((s_wid[p] == 5'd0) || (s_wid[p] > 5'd16) || (s_src[p] == 2'd3) || (s_pin[p] > 5'd19) ||
                     (!s_src[p][1] && (t_mode[s_src[p][0]] != 3'd1))))) begin
                    bad = 4'd5; bad_at = 16'h0200 + {11'd0, p[0], 4'd0};
                end
            end
            if (d_ctl[0] && ((d_per == 32'd0) || d_per[31] || d_first[31])) begin
                bad = 4'd5; bad_at = 16'h0412;
            end
            if ((s_role[0] != 2'd0) && (s_role[0] == s_role[1]) && (s_que[0] == s_que[1])) begin
                bad = 4'd4; bad_at = 16'h0214;
            end
            for (p = 0; p < 6; p = p + 1) begin
                if (ou[p] && (op[p*5 +: 5] > 5'd14)) begin
                    bad = 4'd6; bad_at = oa[p*16 +: 16];
                end
                for (q = 0; q < p; q = q + 1)
                    if (ou[p] && ou[q] && (op[p*5 +: 5] == op[q*5 +: 5])) begin
                        bad = 4'd4; bad_at = oa[p*16 +: 16];
                    end
            end
        end
        assign shf_role = {s_role[1], s_role[0]};
    end else begin : g_nofab
        assign is_tim = 1'b0;
        assign is_shf = 1'b0;
        assign is_lut = 1'b0;
        assign is_mat = 1'b0;
        assign is_ddl = 1'b0;
        assign fab_word = 16'd0;
        assign tim = {2{{35'd0, 5'd31, 5'd31, 35'd0}}};
        assign shf = 32'd0;
        assign lut_cfg = 112'd0;
        assign lut_tab = 64'd0;
        assign mat = 72'd0;
        assign ddl = 68'd0;
        assign shf_role = 4'd0;
        integer p;
        always @(*) begin
            bad    = 4'd0;
            bad_at = 16'd0;
            if (g_route == 2'b11) begin
                bad = 4'd4; bad_at = 16'h0001;
            end
            for (p = 0; p < 8; p = p + 1)
                if (r_edge[p][3:0] > 4'd12) begin
                    bad = 4'd5; bad_at = 16'h0020 + p[15:0];
                end
        end
    end endgenerate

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
            result   <= 4'd0;
            fault_at <= 16'd0;
        end else if (clean) begin
            live     <= 1'b0;
            armed    <= 1'b0;
            ending   <= 1'b0;
            result   <= 4'd0;
            fault_at <= 16'd0;
        end else begin
            if (ending && idle) begin
                live   <= 1'b0;
                armed  <= 1'b0;
                ending <= 1'b0;
                result <= 4'd0;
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
                        result <= 4'd0;
                    end
                end
                8'd1: begin
                    if (live || sm_run || !g_en) result <= live ? 4'd3 : sm_run ? 4'd1 : 4'd3;
                    else begin
                        live     <= (bad == 4'd0);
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
                    result <= 4'd0;
                end
                8'd4:    result <= live ? 4'd1 : 4'd0;
                default: result <= 4'd2;
            endcase
        end
    end

    // ------------------------------------------------------------------
    // Reading: capability table (C000), settings, status (8000). One register, so no long path to MISO
    // ------------------------------------------------------------------
    reg [15:0] now_hi;
    reg [15:0] rd_w;
    always @(*) begin
        rd_w = 16'd0;
        if (addr[15:14] == 2'b11) begin
            case (addr[7:0])
                8'h00:   rd_w = 16'h0300;                       // ABI
                8'h01:   rd_w = 16'h0202;                       // state machines, IRQ flags
                8'h02:   rd_w = 16'h0040;                       // words per state machine
                8'h03:   rd_w = 16'h1008;                       // word width, queue depth
                8'h04:   rd_w = (FABRIC != 0) ? 16'h0202 : 16'h0000;    // timers, shifters
                8'h05:   rd_w = (FABRIC != 0) ? 16'h0404 : 16'h0000;    // tables, state bits
                8'h06:   rd_w = 16'h0D08;                       // inputs, edge channels
                8'h07:   rd_w = (FABRIC != 0) ? 16'h03FF : 16'h037F;    // items 1 .. 10 (8 = match)
                8'h08:   rd_w = (FABRIC != 0) ? 16'h0039 : 16'h0020;    // item 17, 20 fabric, 21 SPI bursts, 22 exclusive queues
                8'h09:   rd_w = 16'hBB80;                       // 48000 kHz
                8'h0A:   rd_w = 16'h0001;                       // map revision
                8'h0B:   rd_w = (FABRIC != 0) ? 16'h0010 : 16'h0000;    // shifter width
                8'h0C:   rd_w = (FABRIC != 0) ? 16'h0002 : 16'h0001;    // build profile
                default: rd_w = 16'd0;
            endcase
        end else if (addr[15]) begin
            if (addr[7:5] == 3'd0) case (addr[4:0])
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
        end else begin
            rd_w = fab_word;
            if (is_g) case (a[1:0])
                2'd0:    rd_w = {15'd0, g_en};
                2'd1:    rd_w = {14'd0, g_route};
                2'd2:    rd_w = g_attn;
                default: rd_w = {14'd0, g_rev};
            endcase
            if (is_flt)  rd_w = {13'd0, r_flt[a[3:0]]};
            if (is_edge) rd_w = {9'd0, r_edge[a[2:0]]};
            if (is_bp)   rd_w = a[1] ? {14'd0, r_dbg} : {r_bp[a[0]][6], 9'd0, r_bp[a[0]][5:0]};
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
