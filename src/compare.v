// SPDX-FileCopyrightText: © 2026 Siddhartha
// SPDX-License-Identifier: Apache-2.0
//
// compare: four channels that look at every word that enters a receive queue.
//
// Masked mode (as match.v of V3): hit = ((word ^ value) & mask) == 0, at every matching word, one clock after the word entered.
//   state = the last word matched.
// Numeric mode: the word is compared with low and high (both inclusive), signed or unsigned.
//   greater: word >= low     less: word <= high     inside: low <= word <= high     outside: not inside
//   N words in a row (N = 0 counts as 1) set state and give one hit, two clocks after the last of them entered.
//   Without re-arm value the first word that does not fulfil the condition clears state. With it (greater and less only):
//   greater: state ends with a word < rearm     less: state ends with a word >= rearm
//
// Registers of channel c:
//   0400 + 4c   value / low
//   0401 + 4c   mask / high
//   0402 + 4c   bit 0 receive queue, bit 1 enable, bits 2, 3 raise IRQ 0, 1
//   0800 + 8c   bit 0 numeric, bit 1 signed, bits 3:2 condition (0 greater, 1 less, 2 inside, 3 outside), bits 7:4 N, bit 8 use rearm
//   0801 + 8c   rearm

`default_nettype none

module compare #(
    parameter NC  = 4,              // channels 2..4
    parameter NNUM = 4              // so many of them, from channel 0, can compare numbers
) (
    input  wire        clk,
    input  wire        rst_n,
    input  wire        clear,
    input  wire        cfg_we,
    input  wire [15:0] cfg_addr,
    input  wire [15:0] cfg_data,
    output wire        cfg_hit,
    output wire [15:0] cfg_word,
    output wire        bad,
    output wire [15:0] bad_at,
    input  wire        live,
    input  wire        freeze,
    input  wire        zero,        // new arm: forget counts and states
    input  wire [1:0]  rx_accept,   // a word enters queue 0 / 1 in this clock
    input  wire [31:0] rx_word,
    output wire [3:0]  hit,         // one-clock pulses, already registered
    output wire [3:0]  state,
    output wire [1:0]  irq
);
    wire in4 = (cfg_addr[15:4] == 12'h040) && (cfg_addr[1:0] != 2'd3) && ({30'd0, cfg_addr[3:2]} < NC);
    wire in8 = (cfg_addr[15:5] == 11'h040) && (cfg_addr[2:1] == 2'd0) && ({30'd0, cfg_addr[4:3]} < NNUM);
    assign cfg_hit = in4 || in8;

    wire [63:0] rd;                 // AND-OR read path
    wire [3:0]  no;
    wire [7:0]  fl;
    assign cfg_word = rd[15:0] | rd[31:16] | rd[47:32] | rd[63:48];
    assign bad      = |no;
    assign bad_at   = !bad ? 16'd0 : {11'h040, no[0] ? 2'd0 : no[1] ? 2'd1 : no[2] ? 2'd2 : 2'd3, 3'd0};
    assign irq      = fl[1:0] | fl[3:2] | fl[5:4] | fl[7:6];

    genvar c;
    generate for (c = 0; c < 4; c = c + 1) begin : g_ch if (c >= NC) begin : g_off
        assign rd[c*16 +: 16] = 16'd0;
        assign no[c]    = 1'b0;
        assign hit[c]   = 1'b0;
        assign state[c] = 1'b0;
        assign fl[c*2 +: 2] = 2'd0;
    end else begin : g_on
        reg  [15:0] lo, hi, re;
        reg  [3:0]  ctl;
        reg  [8:0]  mode;
        wire my4 = in4 && (cfg_addr[3:2] == c);
        wire my8 = in8 && (cfg_addr[4:3] == c);

        always @(posedge clk or negedge rst_n) begin
            if (!rst_n) begin
                lo <= 16'd0;
                hi <= 16'd0;
                re <= 16'd0;
            end else begin
                if (cfg_we && my4 && (cfg_addr[1:0] == 2'd0)) lo <= cfg_data;
                if (cfg_we && my4 && (cfg_addr[1:0] == 2'd1)) hi <= cfg_data;
                if (cfg_we && my8 && cfg_addr[0])             re <= cfg_data;
            end
        end
        always @(posedge clk or negedge rst_n) begin
            if (!rst_n) begin
                ctl  <= 4'd0;
                mode <= 9'd0;
            end else if (clear) begin
                ctl  <= 4'd0;
                mode <= 9'd0;
            end else if (cfg_we) begin
                if (my4 && cfg_addr[1])  ctl  <= cfg_data[3:0];
                if (my8 && !cfg_addr[0]) mode <= cfg_data[8:0];
            end
        end
        assign rd[c*16 +: 16] = ({16{my4 && (cfg_addr[1:0] == 2'd0)}} & lo) | ({16{my4 && (cfg_addr[1:0] == 2'd1)}} & hi) |
                                ({16{my4 && cfg_addr[1]}} & {12'd0, ctl}) | ({16{my8 && !cfg_addr[0]}} & {7'd0, mode}) |
                                ({16{my8 && cfg_addr[0]}} & re);

        wire        num  = mode[0] && (c < NNUM);
        wire [1:0]  cond = mode[3:2];
        wire        hyst = mode[8] && num;          // (without the numeric mode its registers go away in synthesis)
        assign no[c] = ctl[1] && hyst && cond[1];        // one re-arm value makes no sense for a window

        // First clock: compare. The results are registered, because the word comes late in the clock
        reg         v, a, b;        // a: masked: match. Numeric: word >= low (or rearm). b: word <= high
        reg         st, p;
        reg  [3:0]  n;
        wire        st_n;
        wire [15:0] w    = ctl[0] ? rx_word[31:16] : rx_word[15:0];
        wire [15:0] flip = {mode[1], 15'd0};                    // signed: the top bit upside down
        wire [15:0] low  = (hyst && st_n) ? re : lo;
        wire [15:0] dl   = w ^ low;
        wire [15:0] dh   = w ^ hi;
        wire        eq   = ((dl & hi) == 16'd0);
        // Size: the highest bit that differs decides. Written as a chain: small, and w ^ low is there already for eq
        reg         ge, le;
        integer     i;
        always @(*) begin
            ge = 1'b1;
            le = 1'b1;
            for (i = 0; i < 16; i = i + 1) begin
                if (dl[i]) ge = w[i] ^ flip[i];
                if (dh[i]) le = hi[i] ^ flip[i];
            end
        end

        // Second clock (numeric): count and decide
        wire        in   = a && b;
        wire        ok   = (hyst && st) ? (a ^ cond[0])
                         : cond[1] ? (in ^ cond[0]) : (cond[0] ? b : a);
        wire        full = ({1'b0, n} + 5'd1 >= {1'b0, mode[7:4]});
        assign st_n = v ? (num ? (ok && (st || full)) : a) : st;

        always @(posedge clk or negedge rst_n) begin
            if (!rst_n) begin
                {v, a, b} <= 3'd0;
            end else if (clear) begin
                {v, a, b} <= 3'd0;
            end else if (!freeze) begin
                v  <= live && ctl[1] && rx_accept[ctl[0]] && !(zero && num);
                a  <= num ? ge : eq;
                b  <= le;
            end
        end
        always @(posedge clk or negedge rst_n) begin
            if (!rst_n) begin
                {st, p} <= 2'd0;
                n <= 4'd0;
            end else if (clear || zero || !live) begin
                {st, p} <= 2'd0;
                n <= 4'd0;
            end else if (!freeze) begin
                st <= st_n;
                p  <= num && st_n && !st;
                if (v) n <= (num && ok && !st_n) ? n + 4'd1 : 4'd0;
            end
        end
        assign hit[c]   = !freeze && (num ? p : (v && a));
        assign state[c] = st;
        assign fl[c*2 +: 2] = {2{hit[c]}} & ctl[3:2];
    end end endgenerate
endmodule
