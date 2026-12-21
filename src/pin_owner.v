// SPDX-FileCopyrightText: © 2026 Siddhartha
// SPDX-License-Identifier: Apache-2.0
//
// pin_owner: which output pins belong to the timers and shifters, and what they carry (V3 plan, "one owner per output").
//
// Six possible outputs: clock and select of both timers, data of both shifters. v3_config refuses two on one pin.
// An owned pin follows the fabric from the commit on, so its idle level is there before anything starts. Writes of
// the state machines to it are ignored and reported. Pins 0-7 are driven while owned; an open-drain transmitter
// drives only its zeros.

`default_nettype none

module pin_owner (
    input  wire        live,        // committed
    input  wire [29:0] pin,         // {tx1, tx0, sel1, clk1, sel0, clk0}, 5 bits each, 31 = none
    input  wire [5:0]  used,
    input  wire [5:0]  val,
    input  wire [5:0]  od,          // open drain
    output reg  [14:0] own,
    output reg  [14:0] out,
    output reg  [7:0]  oe
);
    integer k;
    always @(*) begin
        own = 15'd0;
        out = 15'd0;
        oe  = 8'd0;
        for (k = 0; k < 6; k = k + 1) begin
            if (live && used[k] && (pin[k*5 +: 5] < 5'd15)) begin
                own[pin[k*5 +: 4]] = 1'b1;
                if (val[k] && !od[k]) out[pin[k*5 +: 4]] = 1'b1;
                if (!pin[k*5 + 3] && !(od[k] && val[k])) oe[pin[k*5 +: 3]] = 1'b1;
            end
        end
    end
endmodule
