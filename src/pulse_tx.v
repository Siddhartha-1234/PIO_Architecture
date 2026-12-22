// SPDX-FileCopyrightText: © 2026 Siddhartha
// SPDX-License-Identifier: Apache-2.0
//
// pulse_tx: two channels that send the bits of a queue as pulses (V3.1, page 0B).
//
// A bit is an active phase and a passive phase; both lengths depend on the bit. Lengths count ticks of
// 2^presc clocks. The next word is taken from the queue while the last bit of the old one is still on the pin,
// so a word boundary costs no clock. If there is none the symbol is finished, "starved" pulses, and the pin goes
// to its idle level for at least the frame gap.
//
//   0B00+8c  0 enable | 5:1 pin | 6 open drain | 7 active level is 0 | 8 idle level | 9 first bit is the highest
//            | 10 queue | 11 start only on kick | 15:12 bits per word - 1
//   0B01+8c  3:0 prescaler, 0-11 | 4 leader first | 5 one more active phase of a zero after the last bit
//            | 15:8 frame gap in units of 128 ticks
//   0B02-05  T0H, T0L, T1H, T1L, 10 bits each (H = the active phase, it comes first). 0 counts as 1.
//   0B06     leader, for both channels: {passive, active} in units of 8 ticks

`default_nettype none

module pulse_tx (
    input  wire        clk,
    input  wire        rst_n,
    input  wire        clear,
    input  wire        cfg_we,
    input  wire [15:0] cfg_addr,
    input  wire [15:0] cfg_data,
    output wire        cfg_hit,
    output reg  [15:0] cfg_word,
    output wire        bad,
    output wire [15:0] bad_at,
    input  wire        live,        // not used: everything runs on armed
    input  wire        armed,
    input  wire        abort,
    input  wire        freeze,
    input  wire        zero,
    input  wire        kick,
    output wire        q_sel0,
    input  wire        q_empty0,
    input  wire [15:0] q_data0,
    output wire        q_pop0,
    output wire        q_sel1,
    input  wire        q_empty1,
    input  wire [15:0] q_data1,
    output wire        q_pop1,
    output wire [1:0]  own_tx,
    output wire [1:0]  p_used,
    output wire [9:0]  p_pin,
    output wire [1:0]  p_val,
    output wire [1:0]  p_od,
    output wire        busy,
    output wire        starved      // one clock: no word was there at the end of the last bit
);
    localparam IDLE = 3'd0, LH = 3'd1, LL = 3'd2, BH = 3'd3, BL = 3'd4, TR = 3'd5, GAP = 3'd6;

    reg  [15:0] lead;
    reg  [10:0] pre;
    wire        page  = (cfg_addr[15:4] == 12'h0B0);
    wire [2:0]  a     = cfg_addr[2:0];
    wire        lhit  = page && (cfg_addr[3:0] == 4'd6);
    wire [1:0]  chhit = {page && cfg_addr[3] && (a < 3'd6), page && !cfg_addr[3] && (a < 3'd6)};
    assign cfg_hit = lhit || (|chhit);

    always @(posedge clk or negedge rst_n) begin
        if (!rst_n) begin
            lead <= 16'd0;
            pre  <= 11'd0;
        end else begin
            if (cfg_we && lhit) lead <= cfg_data;
            if (!freeze) pre <= pre + 11'd1;
        end
    end

    wire [1:0]  q_empty = {q_empty1, q_empty0};
    wire [31:0] q_data  = {q_data1, q_data0};
    wire [1:0]  q_pop, q_sel, act, hungry, en, xbad;
    wire [31:0] rd;
    assign q_pop0  = q_pop[0];
    assign q_pop1  = q_pop[1];
    assign q_sel0  = q_sel[0];
    assign q_sel1  = q_sel[1];
    assign busy    = |act;
    assign starved = |hungry;
    assign p_used  = en;

    genvar g;
    generate
        for (g = 0; g < 2; g = g + 1) begin : ch
            reg  [15:0] c0;
            reg  [13:0] c1;                 // {gap, trail, leader, prescaler}
            reg  [9:0]  t0h, t0l, t1h, t1l;
            wire        we = cfg_we && chhit[g];
            always @(posedge clk or negedge rst_n) begin
                if (!rst_n) begin
                    c0  <= 16'd0;
                    c1  <= 14'd0;
                    t0h <= 10'd0;
                    t0l <= 10'd0;
                    t1h <= 10'd0;
                    t1l <= 10'd0;
                end else begin
                    if (clear) c0[0] <= 1'b0;
                    else if (we && a == 3'd0) c0 <= cfg_data;
                    if (we && a == 3'd1) c1 <= {cfg_data[15:8], cfg_data[5:0]};
                    if (we && a == 3'd2) t0h <= cfg_data[9:0];
                    if (we && a == 3'd3) t0l <= cfg_data[9:0];
                    if (we && a == 3'd4) t1h <= cfg_data[9:0];
                    if (we && a == 3'd5) t1l <= cfg_data[9:0];
                end
            end
            reg [15:0] r;
            always @(*) begin
                case (a)
                    3'd0:    r = c0;
                    3'd1:    r = {c1[13:6], 2'b00, c1[5:0]};
                    3'd2:    r = {6'd0, t0h};
                    3'd3:    r = {6'd0, t0l};
                    3'd4:    r = {6'd0, t1h};
                    default: r = {6'd0, t1l};
                endcase
            end
            assign rd[16*g +: 16] = chhit[g] ? r : 16'd0;

            reg  [15:0] sh;                 // the word being sent; it stays in place, idx moves
            reg  [3:0]  idx;
            reg         have;               // bits are left in sh
            reg         cur;                // the bit on the pin
            reg         kpend;
            reg         val;
            reg  [2:0]  st;
            reg  [14:0] cnt;
            wire        on    = c0[0] && armed && !abort && !zero;
            wire [10:0] slow  = 11'h7FF << c1[3:0];
            wire        tick  = !freeze && (&(pre | slow));
            wire        last  = tick && (cnt[14:1] == 14'd0);
            wire        go    = have && tick && (!c0[11] || kpend);
            wire        load  = on && !freeze && !have && !q_empty[g];
            wire        bitn  = sh[idx];
            reg  [2:0]  nst;
            always @(*) begin
                nst = st;
                case (st)
                    IDLE:    if (go) nst = c1[4] ? LH : BH;
                    LH:      if (last) nst = LL;
                    LL:      if (last) nst = BH;
                    BH:      if (last) nst = BL;
                    BL:      if (last) nst = have ? BH : c1[5] ? TR : GAP;
                    TR:      if (last) nst = GAP;
                    default: if (last) nst = IDLE;
                endcase
            end
            reg  [14:0] dur;
            always @(*) begin
                case (nst)
                    LH:      dur = {4'd0, lead[7:0], 3'd0};
                    LL:      dur = {4'd0, lead[15:8], 3'd0};
                    BH:      dur = {5'd0, bitn ? t1h : t0h};
                    BL:      dur = {5'd0, cur ? t1l : t0l};
                    TR:      dur = {5'd0, t0h};
                    default: dur = {c1[13:6], 7'd0};
                endcase
            end
            wire enter = ((st == IDLE) && go) || ((st != IDLE) && last);
            wire next  = enter && (nst == BH);
            always @(posedge clk or negedge rst_n) begin
                if (!rst_n) begin
                    sh    <= 16'd0;
                    idx   <= 4'd0;
                    have  <= 1'b0;
                    cur   <= 1'b0;
                    kpend <= 1'b0;
                    val   <= 1'b0;
                    st    <= IDLE;
                    cnt   <= 15'd0;
                end else begin
                    if (load) sh <= q_data[16*g +: 16];
                    if (enter) cnt <= dur;
                    else if (tick) cnt <= cnt - 15'd1;
                    if (!on) begin
                        have  <= 1'b0;
                        kpend <= 1'b0;
                        st    <= IDLE;
                        val   <= c0[8];
                    end else begin
                        if (kick) kpend <= 1'b1;
                        else if ((st == IDLE) && go) kpend <= 1'b0;
                        st <= nst;
                        case (nst)
                            LH, BH, TR: val <= !c0[7];
                            LL, BL:     val <= c0[7];
                            default:    val <= c0[8];
                        endcase
                        if (load) begin
                            have <= 1'b1;
                            idx  <= c0[9] ? c0[15:12] : 4'd0;
                        end else if (next) begin
                            cur  <= bitn;
                            have <= (idx != (c0[9] ? 4'd0 : c0[15:12]));
                            idx  <= c0[9] ? (idx - 4'd1) : (idx + 4'd1);
                        end
                    end
                end
            end
            assign q_pop[g]       = load;
            assign q_sel[g]       = c0[10];
            assign en[g]          = c0[0];
            assign p_pin[5*g +: 5] = c0[5:1];
            assign p_od[g]        = c0[6];
            assign p_val[g]       = val;
            assign act[g]         = (st != IDLE);
            assign hungry[g]      = on && (st == BL) && last && !have;
            assign xbad[g]        = c0[0] && ((c0[5:1] > 5'd14) || (c0[6] && c0[5:1] > 5'd7) || (c1[3:0] > 4'd11));
        end
    endgenerate

    always @(*) cfg_word = rd[15:0] | rd[31:16] | (lhit ? lead : 16'd0);
    wire both = (&en) && (q_sel[0] == q_sel[1]);
    assign own_tx = ({1'b0, en[0]} << q_sel[0]) | ({1'b0, en[1]} << q_sel[1]);
    assign bad    = (|xbad) || both;
    assign bad_at = xbad[0] ? 16'h0B00 : bad ? 16'h0B08 : 16'd0;

    wire _unused = &{1'b0, live};
endmodule
