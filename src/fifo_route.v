// SPDX-FileCopyrightText: © 2026 Siddhartha
// SPDX-License-Identifier: Apache-2.0
//
// fifo_route: moves received words of one state machine into the transmit queue of the other (V3 plan, item 2).
//
//   route[0]: RX0 -> TX1      route[1]: RX1 -> TX0      (never both, v3_config refuses that)
//
// One word per clock, only when a word is there and a place is free, both seen before the clock edge, as in fifo.v.
// The host cannot use the two queue ends of the route. Emptying one end empties both: a half cleared bridge would
// deliver old words after new ones. The words thrown away are counted.

`default_nettype none

module fifo_route (
    input  wire        clk,
    input  wire        rst_n,
    input  wire        zero,        // counters back to 0
    input  wire        go,          // armed and not frozen
    input  wire [1:0]  route,       // stable while the fabric is committed
    input  wire [1:0]  rx_empty,
    input  wire [1:0]  tx_full,
    input  wire [7:0]  rx_level,
    input  wire [7:0]  tx_level,
    input  wire [1:0]  clr_in,      // the host empties the queues of these state machines
    output wire [1:0]  rx_pop,
    output wire [1:0]  tx_push,
    output wire [1:0]  rx_clr,      // empty these receive queues as well
    output wire [1:0]  tx_clr,
    output reg  [31:0] moves,
    output reg  [7:0]  dropped
);
    wire       hit01 = route[0] && (clr_in != 2'b00);
    wire       hit10 = route[1] && (clr_in != 2'b00);
    wire       mv01  = go && route[0] && !hit01 && !rx_empty[0] && !tx_full[1];
    wire       mv10  = go && route[1] && !hit10 && !rx_empty[1] && !tx_full[0];

    assign rx_pop  = {mv10, mv01};
    assign tx_push = {mv01, mv10};
    assign rx_clr  = {hit10, hit01};
    assign tx_clr  = {hit01, hit10};

    wire [4:0] lost = hit01 ? {1'b0, rx_level[3:0]} + {1'b0, tx_level[7:4]} :
                      hit10 ? {1'b0, rx_level[7:4]} + {1'b0, tx_level[3:0]} : 5'd0;
    wire [8:0] sum  = {1'b0, dropped} + {4'd0, lost};

    always @(posedge clk or negedge rst_n) begin
        if (!rst_n) begin
            moves   <= 32'd0;
            dropped <= 8'd0;
        end else if (zero) begin
            moves   <= 32'd0;
            dropped <= 8'd0;
        end else begin
            if (mv01 || mv10) moves <= moves + 32'd1;
            dropped <= sum[8] ? 8'hFF : sum[7:0];
        end
    end
endmodule
