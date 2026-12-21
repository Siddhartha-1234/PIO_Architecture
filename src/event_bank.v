// SPDX-FileCopyrightText: © 2026 Siddhartha
// SPDX-License-Identifier: Apache-2.0
//
// event_bank: eight edge channels (V3 plan, "events while the program is busy").
//
// A channel watches one input for rising, falling or both edges. It gives a one-clock pulse (for timers, shifters
// and logic) and, if enabled, remembers the edge in a pending flag until the host clears it. A new edge wins over a
// clear in the same clock. An edge on a flag that is still set raises the overrun flag of the channel.

`default_nettype none

module event_bank (
    input  wire        clk,
    input  wire        rst_n,
    input  wire        on,          // channels work only while the fabric is armed
    input  wire        clr,         // forget everything
    input  wire [55:0] cfg,         // 7 bits per channel: {pending enable, falling, rising, input[3:0]}
    input  wire [12:0] view,
    input  wire [12:0] view_d,      // one clock older
    input  wire [7:0]  ack,         // clear these pending and overrun flags
    output wire [7:0]  pulse,
    output wire [7:0]  level,
    output reg  [7:0]  pend,
    output reg  [7:0]  over
);
    wire [15:0] now  = {3'd0, view};
    wire [15:0] old  = {3'd0, view_d};
    wire [7:0]  keep;
    genvar c;
    generate
        for (c = 0; c < 8; c = c + 1) begin : g_ch
            wire [6:0] f = cfg[c*7 +: 7];
            assign level[c] = now[f[3:0]];
            assign pulse[c] = on && ((f[4] && level[c] && !old[f[3:0]]) || (f[5] && !level[c] && old[f[3:0]]));
            assign keep[c]  = f[6];
        end
    endgenerate

    always @(posedge clk or negedge rst_n) begin
        if (!rst_n) begin
            pend <= 8'd0;
            over <= 8'd0;
        end else if (clr) begin
            pend <= 8'd0;
            over <= 8'd0;
        end else begin
            pend <= (pend & ~ack) | (pulse & keep);
            over <= (over & ~ack) | (pulse & keep & pend & ~ack);
        end
    end
endmodule
