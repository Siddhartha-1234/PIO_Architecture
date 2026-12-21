// SPDX-FileCopyrightText: © 2026 Siddhartha
// SPDX-License-Identifier: Apache-2.0
//
// pin_filter: glitch filter for the 13 protocol inputs (V3 plan, item 1).
//
// Each input has its own length N (0..7 clocks). N = 0 or 1: the filter is bypassed and the synchronised
// input passes straight through, exactly as in v2.1. N = 2..7: the output takes a new level after N samples
// in a row that differ from the present one. One sample that agrees starts the count again.
// The output is a register: it shows the new level one clock after the Nth sample.

`default_nettype none

module pin_filter (
    input  wire        clk,
    input  wire        rst_n,
    input  wire        on,          // 0 = bypass everything
    input  wire [38:0] len,         // 3 bits per input
    input  wire [12:0] raw,         // synchronised inputs
    output wire [12:0] view         // what the engine sees
);
    genvar i;
    generate
        for (i = 0; i < 13; i = i + 1) begin : g_in
            wire [2:0] n   = len[i*3 +: 3];
            wire       act = on && (n[2:1] != 2'b00);
            reg        q;
            reg  [2:0] cnt;
            always @(posedge clk or negedge rst_n) begin
                if (!rst_n) begin
                    q   <= 1'b0;
                    cnt <= 3'd0;
                end else if (!act) begin
                    q   <= raw[i];              // follows the input, so switching the filter on starts at the present level
                    cnt <= 3'd0;
                end else if (raw[i] == q) begin
                    cnt <= 3'd0;
                end else if (cnt == n - 3'd1) begin
                    q   <= raw[i];
                    cnt <= 3'd0;
                end else begin
                    cnt <= cnt + 3'd1;
                end
            end
            assign view[i] = act ? q : raw[i];
        end
    endgenerate
endmodule
