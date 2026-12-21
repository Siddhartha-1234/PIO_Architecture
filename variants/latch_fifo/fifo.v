// SPDX-FileCopyrightText: © 2026 Siddhartha
// SPDX-License-Identifier: Apache-2.0
//
// fifo with latches instead of flip-flops for the words (V3 plan, trial 14). Same module name and ports as src/fifo.v, so a
// build can swap one file for the other. Not in the submission build.
//
// A push stores the word and a one-hot "write now" in flip-flops. During the low half of the next clock that latch is open;
// both signals are stable then, so the enable (a NOR of clk and an inverted flip-flop) cannot glitch. Until the latch has
// closed, a read of this word comes from the flip-flops, so no path has only half a clock.
//
// Difference to src/fifo.v: "dout" of an EMPTY queue is not defined. No user of the queue looks at it then.

`default_nettype none

module fifo #(
    parameter W = 8,
    parameter DEPTH_LOG2 = 4
) (
    input  wire         clk,
    input  wire         rst_n,
    input  wire         clr,
    input  wire         push,
    input  wire [W-1:0] din,
    input  wire         pop,
    output wire [W-1:0] dout,
    output wire         empty,
    output wire         full,
    output wire [DEPTH_LOG2:0] level
);
    localparam D = 1 << DEPTH_LOG2;

    reg [DEPTH_LOG2:0] wp, rp;
    reg [W-1:0]        w_word;          // the word on its way into a latch
    reg [D-1:0]        w_shut;          // one bit low: this latch opens in the low half of this clock
    wire [W*D-1:0]     q;

    wire take = push && !full && !clr;

    integer i;
    always @(posedge clk or negedge rst_n) begin
        if (!rst_n) begin
            wp     <= {(DEPTH_LOG2+1){1'b0}};
            rp     <= {(DEPTH_LOG2+1){1'b0}};
            w_word <= {W{1'b0}};
            w_shut <= {D{1'b1}};
        end else begin
            for (i = 0; i < D; i = i + 1) w_shut[i] <= !(take && (wp[DEPTH_LOG2-1:0] == i));
            if (take) w_word <= din;
            if (clr) begin
                wp <= {(DEPTH_LOG2+1){1'b0}};
                rp <= {(DEPTH_LOG2+1){1'b0}};
            end else begin
                if (take)          wp <= wp + {{DEPTH_LOG2{1'b0}}, 1'b1};
                if (pop && !empty) rp <= rp + {{DEPTH_LOG2{1'b0}}, 1'b1};
            end
        end
    end

    genvar g;
    generate
        for (g = 0; g < D; g = g + 1) begin : g_word
            wire open = ~(clk | w_shut[g]);
            reg [W-1:0] store;
            /* verilator lint_off LATCH */
            always @(*) if (open) store = w_word;
            /* verilator lint_on LATCH */
            assign q[g*W +: W] = store;
        end
    endgenerate

    wire fresh = !w_shut[rp[DEPTH_LOG2-1:0]];
    assign dout  = fresh ? w_word : q[rp[DEPTH_LOG2-1:0]*W +: W];
    assign level = wp - rp;
    assign empty = (wp == rp);
    assign full  = (wp[DEPTH_LOG2-1:0] == rp[DEPTH_LOG2-1:0]) && (wp[DEPTH_LOG2] != rp[DEPTH_LOG2]);
endmodule
