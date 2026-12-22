// SPDX-FileCopyrightText: © 2026 Siddhartha
// SPDX-License-Identifier: Apache-2.0
//
// trigger_mux: what starts a timer. A short list per timer instead of a crossbar.
//   0 never, 1 its shifters are ready, 2 deadline, 3 the other timer is done, 4-7 state bit 0-3, 8-15 event channel 0-7
//   16-31 events 48-63 of the catalogue
// Levels (1, 4-7, and the events 52, 53, 57, 59, 61, 62) keep asking until the timer starts. The others are one-clock pulses.

`default_nettype none

module trigger_mux (
    input  wire [4:0]  sel,
    input  wire        deadline,
    input  wire        other_done,
    input  wire [3:0]  state,
    input  wire [7:0]  pulse,
    input  wire [15:0] ev_hi,       // events 63 .. 48
    output wire        trig,
    output wire        level
);
    localparam [15:0] HI_LEVEL = 16'b0110_1010_0011_0000;
    wire [15:0] lo = {pulse, state, other_done, deadline, 2'b10};
    assign level = sel[4] ? HI_LEVEL[sel[3:0]] : (sel[3:0] == 4'd1) || (sel[3:2] == 2'b01);
    assign trig  = sel[4] ? ev_hi[sel[3:0]] : lo[sel[3:0]];
endmodule
