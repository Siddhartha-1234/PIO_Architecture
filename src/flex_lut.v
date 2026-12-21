// SPDX-FileCopyrightText: © 2026 Siddhartha
// SPDX-License-Identifier: Apache-2.0
//
// flex_lut: four 4-input truth tables, each with one state bit (V3 plan, "triggers, logic and word matching").
//
// index = i0 + 2*i1 + 4*i2 + 8*i3, f = truth[index]. The result always goes through the state bit, one clock later,
// so there are no combinational loops. Two boundaries (event -> state bit -> timer) are two clocks.
//   mode 0  state = f        mode 1  state is set by f        mode 2  f inverts the state     mode 3  f clears the state
//
// Inputs, selected by 5 bits each:
//   0 zero, 1 one, 2-5 state bits, 6 / 7 TX0 / TX1 has a word, 8 / 9 RX0 / RX1 has a place, 10 / 11 timer busy,
//   12 / 13 match, 14 deadline, 15 / 16 IRQ flags, 17 / 18 timer done, 19 / 20 shifter done, 21 / 22 state machine
//   stopped, 23 RX0 has a word, 24-31 event channel 0-7: its edge pulse on i0 and i1, its level on i2 and i3

`default_nettype none

module flex_lut (
    input  wire         clk,
    input  wire         rst_n,
    input  wire         armed,
    input  wire         freeze,
    input  wire [111:0] cfg,        // per table, 28 bits: {irq1, irq0, enable, reset value, mode, i3, i2, i1, i0}
    input  wire [63:0]  truth,
    input  wire [23:0]  sig,        // sources 0..23, with 2..5 replaced by the state bits here
    input  wire [7:0]   pulse,
    input  wire [7:0]   level,
    output reg  [3:0]   state,
    output wire [1:0]   irq_set     // a state bit went to 1
);
    wire [31:0] src_p = {pulse, sig[23:6], state, sig[1:0]};
    wire [31:0] src_l = {level, sig[23:6], state, sig[1:0]};
    wire [3:0]  nx, i0r, i1r;
    genvar t;
    generate
        for (t = 0; t < 4; t = t + 1) begin : g_lut
            wire [27:0] c  = cfg[t*28 +: 28];
            wire [3:0]  ix = {src_l[c[19:15]], src_l[c[14:10]], src_p[c[9:5]], src_p[c[4:0]]};
            wire        f  = truth[{t[1:0], ix}];
            wire        s  = state[t];
            wire        n  = (c[21:20] == 2'd0) ? f : (c[21:20] == 2'd1) ? (s | f) :
                             (c[21:20] == 2'd2) ? (s ^ f) : (s & ~f);
            assign nx[t]   = !armed ? c[22] : (c[23] && !freeze) ? n : s;
            assign i0r[t]  = armed && nx[t] && !s && c[24];
            assign i1r[t]  = armed && nx[t] && !s && c[25];
            wire _unused   = &{c[27:26], 1'b0};
        end
    endgenerate
    assign irq_set = {|i1r, |i0r};
    wire _unused2 = &{sig[5:2], 1'b0};

    always @(posedge clk or negedge rst_n) begin
        if (!rst_n) state <= 4'd0;
        else        state <= nx;
    end
endmodule
