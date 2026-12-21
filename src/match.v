// SPDX-FileCopyrightText: © 2026 Siddhartha
// SPDX-License-Identifier: Apache-2.0
//
// match: compares every word that enters a receive queue with a value, under a mask (V3 plan, item 8).
// hit = ((word ^ value) & mask) == 0, once per accepted word. A mask of 0 matches every word.

`default_nettype none

module match (
    input  wire        on,
    input  wire [15:0] value,
    input  wire [15:0] mask,
    input  wire        src,         // receive queue 0 or 1
    input  wire [1:0]  accept,      // a word enters queue 0 / 1 in this clock
    input  wire [31:0] word,
    output wire        hit
);
    wire [15:0] w = src ? word[31:16] : word[15:0];
    assign hit = on && accept[src] && (((w ^ value) & mask) == 16'd0);
endmodule
