// SPDX-FileCopyrightText: © 2026 Siddhartha
// SPDX-License-Identifier: Apache-2.0
//
// trigger_mux: what starts a timer. A short list per timer instead of a crossbar.
//   0 never, 1 its shifters are ready, 2 deadline, 3 the other timer is done, 4-7 state bit 0-3, 8-15 event channel 0-7
// Levels (1, 4-7) keep asking until the timer starts. The others are one-clock pulses.

`default_nettype none

module trigger_mux (
    input  wire [3:0] sel,
    input  wire       deadline,
    input  wire       other_done,
    input  wire [3:0] state,
    input  wire [7:0] pulse,
    output wire       trig,
    output wire       level
);
    assign level = (sel == 4'd1) || (sel[3:2] == 2'b01);
    assign trig  = sel[3] ? pulse[sel[2:0]] : sel[2] ? state[sel[1:0]] :
                   (sel[1:0] == 2'd1) || ((sel[1:0] == 2'd2) && deadline) || ((sel[1:0] == 2'd3) && other_done);
endmodule
