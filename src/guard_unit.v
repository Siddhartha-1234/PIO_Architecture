// SPDX-FileCopyrightText: © 2026 Siddhartha
// SPDX-License-Identifier: Apache-2.0
//
// guard_unit: the conditions that both state machines and the sequencer share (version 3.1).
//
// 16 selectors pick 16 of the 64 events. Selector i gives bit i of the vector: the event itself, or with its
// sticky bit on a flag that the event sets and that stays until an operation consumes it. Sticky is meant for
// one-clock pulses: a level sets the flag again in every clock and raises the overrun flag.
//
// A row passes if every bit of the vector with a 1 in its mask equals its value. All 16 rows are worked out
// at the same time, so a user only selects a result with its row number. Row 0 always passes.
//
// Consume. A row owns the sticky flags for which it wants a 1. They are cleared when the operation is admitted.
// That is the reservation: from then on the flag belongs to a newer occurrence. If the operation is given up,
// the flags come back. More than one occurrence without a free flag sets the overrun bit. An arrival wins over
// a clear in the same clock. The unit remembers only the row number of each state machine's reservation,
// so the rows must not change while the machines run (the configuration lock makes sure of that).
//
// Smaller chips: NR, NV and NP (capability word 0D). A row that is not there never passes, an event that is not there is 0.
//
// Timing. vec follows ev in the same clock unless it is sticky, so ev must not depend on sm_pass or sq_pass.
//
//   0600+i  selector {sticky, event[5:0]}     0610+i  value     0620+i  mask     0630+i  timeout preset, ticks

`default_nettype none

module guard_unit #(
    parameter READBACK = 1,         // 0 = cfg_word always 0, saves about 8500 um2
    parameter NR = 16,              // rows, with row 0
    parameter NV = 16,              // selected events
    parameter NP = 16               // time limits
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
    input  wire        zero,        // new arm: no old events

    input  wire [63:0] ev,

    // State machines, index = machine
    input  wire [7:0]  sm_gid,
    output wire [1:0]  sm_pass,
    input  wire [7:0]  sm_tid,
    output wire [31:0] sm_limit,
    input  wire [1:0]  sm_adm,      // the operation starts
    input  wire [1:0]  sm_use,      // ... and consumes its events
    input  wire [1:0]  sm_done,     // it is finished
    input  wire [1:0]  sm_fail,     // it was given up

    // Sequencer, index = transition A / B
    input  wire [7:0]  sq_gid,
    output wire [1:0]  sq_pass,
    input  wire [1:0]  sq_use,      // consume the events of this row now
    input  wire [3:0]  sq_tid,
    output wire [15:0] sq_limit,

    output wire [15:0] vec,
    output reg  [15:0] over
);
    // ------------------------------------------------------------------
    // Settings
    // ------------------------------------------------------------------
    reg [15:0] sticky;

    wire [3:0]  ci     = cfg_addr[3:0];
    wire [15:0] ci_dec = 16'd1 << ci;
    wire        there  = (cfg_addr[5:4] == 2'd0) ? ({28'd0, ci} < NV) : (cfg_addr[5:4] == 2'd3) ? ({28'd0, ci} < NP) : ({28'd0, ci} < NR);
    assign cfg_hit = (cfg_addr[15:6] == 10'h018) && there;     // a row that is not built: "no such address"
    wire        we     = cfg_we && cfg_hit;
    wire        _unused = &{ci_dec, 1'b0};
    assign bad     = 1'b0;                      // every setting is possible
    assign bad_at  = 16'd0;

    wire [255:0] value_f, mask_f, limit_f;      // registers as flat vectors
    wire [95:0]  sel_f;
    assign value_f[15:0] = 16'd0;
    assign mask_f[15:0]  = 16'd0;

    reg [15:0] word;
    always @(*) begin
        case (cfg_addr[5:4])
            2'd0:    word = {9'd0, sticky[ci], sel_f[{3'd0, ci} * 7'd6 +: 6]};
            2'd1:    word = value_f[{ci, 4'd0} +: 16];
            2'd2:    word = mask_f[{ci, 4'd0} +: 16];
            default: word = limit_f[{ci, 4'd0} +: 16];
        endcase
    end
    assign cfg_word = (cfg_hit && (READBACK != 0)) ? word : 16'd0;

    // ------------------------------------------------------------------
    // Vector and rows
    // ------------------------------------------------------------------
    reg  [15:0] pend;
    wire [15:0] raw;
    wire [15:0] row_pass;
    assign vec         = (sticky & pend) | (~sticky & raw);
    assign row_pass[0] = 1'b1;

    genvar i;
    generate
        for (i = 0; i < 16; i = i + 1) begin : g_sel
            if (i < NV) begin : g_v
                reg [5:0] sel;
                assign raw[i] = ev[sel];
                assign sel_f[6*i +: 6] = sel;
                always @(posedge clk or negedge rst_n) begin
                    if (!rst_n)                                         sel <= 6'd0;
                    else if (we && ci_dec[i] && cfg_addr[5:4] == 2'd0)  sel <= cfg_data[5:0];
                end
            end else begin : g_nov
                assign raw[i] = 1'b0;
                assign sel_f[6*i +: 6] = 6'd0;
            end
            if (i < NP) begin : g_p
                reg [15:0] limit;
                assign limit_f[16*i +: 16] = limit;
                always @(posedge clk or negedge rst_n) begin
                    if (!rst_n)                                         limit <= 16'd0;
                    else if (we && ci_dec[i] && cfg_addr[5:4] == 2'd3)  limit <= cfg_data;
                end
            end else begin : g_nop
                assign limit_f[16*i +: 16] = 16'd0;
            end
        end
        for (i = 1; i < 16; i = i + 1) begin : g_row
            if (i < NR) begin : g_r
                reg [NV-1:0] value, mask;
                assign value_f[16*i +: 16] = {{(16-NV){1'b0}}, value};
                assign mask_f[16*i +: 16]  = {{(16-NV){1'b0}}, mask};
                assign row_pass[i] = live && (((vec[NV-1:0] ^ value) & mask) == {NV{1'b0}});
                always @(posedge clk or negedge rst_n) begin
                    if (!rst_n)                                         value <= {NV{1'b0}};
                    else if (we && ci_dec[i] && cfg_addr[5:4] == 2'd1)  value <= cfg_data[NV-1:0];
                end
                always @(posedge clk or negedge rst_n) begin
                    if (!rst_n)                                         mask  <= {NV{1'b0}};
                    else if (we && ci_dec[i] && cfg_addr[5:4] == 2'd2)  mask  <= cfg_data[NV-1:0];
                end
            end else begin : g_nor
                assign value_f[16*i +: 16] = 16'd0;
                assign mask_f[16*i +: 16]  = 16'd0;
                assign row_pass[i] = 1'b0;
            end
        end
    endgenerate

    assign sm_pass  = {row_pass[sm_gid[7:4]], row_pass[sm_gid[3:0]]};
    assign sq_pass  = {row_pass[sq_gid[7:4]], row_pass[sq_gid[3:0]]};
    assign sm_limit = {limit_f[{sm_tid[7:4], 4'd0} +: 16], limit_f[{sm_tid[3:0], 4'd0} +: 16]};
    assign sq_limit = limit_f[{sq_tid, 4'd0} +: 16];

    // ------------------------------------------------------------------
    // Consume: rows taken now, and rows given back now
    // ------------------------------------------------------------------
    reg  [1:0]  held;                           // a state machine's operation holds events
    reg  [7:0]  held_row;
    wire [1:0]  take = sm_adm & sm_use & ~sm_fail;
    wire [1:0]  back = held & sm_fail;

    wire [15:0] row_take = ({15'd0, take[0]}   << sm_gid[3:0]) | ({15'd0, take[1]}   << sm_gid[7:4]) |
                           ({15'd0, sq_use[0]} << sq_gid[3:0]) | ({15'd0, sq_use[1]} << sq_gid[7:4]);
    wire [15:0] row_back = ({15'd0, back[0]} << held_row[3:0]) | ({15'd0, back[1]} << held_row[7:4]);

    reg  [15:0] clr_bits, back_bits;
    integer r;
    always @(*) begin
        clr_bits  = 16'd0;
        back_bits = 16'd0;
        for (r = 1; r < 16; r = r + 1) begin
            clr_bits  = clr_bits  | ({16{row_take[r]}} & value_f[16*r +: 16] & mask_f[16*r +: 16]);
            back_bits = back_bits | ({16{row_back[r]}} & value_f[16*r +: 16] & mask_f[16*r +: 16]);
        end
    end
    wire [15:0] set  = raw & sticky;
    wire [15:0] keep = pend & ~clr_bits;
    wire [15:0] ret  = back_bits & sticky;

    always @(posedge clk or negedge rst_n) begin
        if (!rst_n) begin
            sticky   <= 16'd0;
            pend     <= 16'd0;
            over     <= 16'd0;
            held     <= 2'd0;
            held_row <= 8'd0;
        end else begin
            if (clear)                                  sticky     <= 16'd0;
            else if (we && (cfg_addr[5:4] == 2'd0))     sticky[ci] <= cfg_data[6];

            if (clear || zero || !live) begin
                pend <= 16'd0;
                over <= 16'd0;
                held <= 2'd0;
            end else begin
                pend <= keep | set | ret;
                over <= over | (set & keep) | (ret & (keep | set));
                held <= (held | take) & ~sm_done & ~sm_fail;
                if (take[0]) held_row[3:0] <= sm_gid[3:0];
                if (take[1]) held_row[7:4] <= sm_gid[7:4];
            end
        end
    end
endmodule
