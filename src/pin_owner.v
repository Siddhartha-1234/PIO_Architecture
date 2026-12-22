// SPDX-FileCopyrightText: © 2026 Siddhartha
// SPDX-License-Identifier: Apache-2.0
//
// pin_owner: which output pins belong to the blocks of the fabric, and what they carry ("one owner per output").
//
// N possible outputs: clock and select of the timers, data of the shifters, outputs of the other blocks. v3_config
// refuses two on one pin.
// An owned pin follows the fabric from the commit on, so its idle level is there before anything starts. Writes of
// the state machines to it are ignored and reported. Pins 0-7 are driven while owned; an open-drain output
// drives only its zeros.
//
// Abort. The pin register of pio_pins keeps the last level, so the fabric must own its pins one clock longer than "live":
// in that clock all blocks are back at rest and "val" is the inactive level. The core therefore gives
//     live     = live || abort_q         with abort_q <= abort && live
//     release_ = abort || abort_q        (pio_pins, pins 0-7 let go in the clock of the abort and stay so)

`default_nettype none

module pin_owner #(
    parameter N = 17
) (
    input  wire           live,         // committed
    input  wire [N*5-1:0] pin,          // 31 = none
    input  wire [N-1:0]   used,
    input  wire [N-1:0]   val,
    input  wire [N-1:0]   od,           // open drain
    output reg  [14:0]    own,
    output reg  [14:0]    out,
    output reg  [7:0]     oe
);
    // Per pin an and-or over the outputs. (Written this way there is no priority chain: v3_config allows only one owner)
    integer i, k;
    reg     hit;
    always @(*) begin
        own = 15'd0;
        out = 15'd0;
        oe  = 8'd0;
        hit = 1'b0;
        for (i = 0; i < 15; i = i + 1)
            for (k = 0; k < N; k = k + 1) begin
                hit    = live && used[k] && (pin[k*5 +: 5] == i[4:0]);
                own[i] = own[i] | hit;
                out[i] = out[i] | (hit && val[k] && !od[k]);
                if (i < 8) oe[i[2:0]] = oe[i[2:0]] | (hit && !(od[k] && val[k]));
            end
    end
endmodule
