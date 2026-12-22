// SPDX-FileCopyrightText: © 2026 Siddhartha
// SPDX-License-Identifier: Apache-2.0
//
// fifo: a queue of 2**DEPTH_LOG2 words, with replay (V3.1).
//
// Replay. The words in the queue in the clock in which `loop` goes on are sent, and then sent again from the first
//   one: loop_n more times (1..255), or for ever if loop_n is 0. After the last pass the queue is empty and loop_done
//   comes for one clock. Pushes are refused while `loop` is on. If it goes off early, the running pass is finished.
//   With loop = 0 this is a plain queue.

`default_nettype none

module fifo #(
    parameter W = 8,
    parameter DEPTH_LOG2 = 4
) (
    input  wire         clk,
    input  wire         rst_n,
    input  wire         clr,        // 1 = forget everything in the queue
    input  wire         push,
    input  wire [W-1:0] din,
    input  wire         pop,
    output wire [W-1:0] dout,
    output wire         empty,
    output wire         full,       // no place, or replay is on
    output wire [DEPTH_LOG2:0] level,   // words in the queue (in replay: left of this pass)
    input  wire         loop,       // send the words again
    input  wire [7:0]   loop_n,     // how many times again (0 = for ever)
    output reg          loop_done
);

    localparam D = 1 << DEPTH_LOG2;
    localparam [DEPTH_LOG2:0] ONE = {{DEPTH_LOG2{1'b0}}, 1'b1};

    reg [W-1:0]        mem [0:D-1];
    reg [DEPTH_LOG2:0] wp;
    reg [DEPTH_LOG2:0] rp;
    reg [DEPTH_LOG2:0] base;        // replay: the first word
    reg [7:0]          pass;        // replay: passes already sent again
    reg                loop_d;
    integer            i;

    wire [DEPTH_LOG2:0] rp_1  = rp + ONE;
    wire                last  = loop && pop && !empty && (rp_1 == wp);
    wire                again = last && ((loop_n == 8'd0) || !loop_d || (pass != loop_n));

    always @(posedge clk or negedge rst_n) begin
        if (!rst_n) begin
            wp <= {(DEPTH_LOG2+1){1'b0}};
            rp <= {(DEPTH_LOG2+1){1'b0}};
            for (i = 0; i < D; i = i + 1) begin
                mem[i] <= {W{1'b0}};
            end
        end else if (clr) begin
            wp <= {(DEPTH_LOG2+1){1'b0}};
            rp <= {(DEPTH_LOG2+1){1'b0}};
        end else begin
            if (push && !full) begin
                mem[wp[DEPTH_LOG2-1:0]] <= din;
                wp <= wp + ONE;
            end
            if (pop && !empty) rp <= again ? (loop_d ? base : rp) : rp_1;
        end
    end

    always @(posedge clk or negedge rst_n) begin
        if (!rst_n) begin
            base      <= {(DEPTH_LOG2+1){1'b0}};
            pass      <= 8'd0;
            loop_d    <= 1'b0;
            loop_done <= 1'b0;
        end else begin
            loop_d    <= loop;
            loop_done <= last && !again && !clr;
            if (loop && !loop_d) begin
                base <= rp;
                pass <= {7'd0, again};
            end else if (again && (loop_n != 8'd0)) begin
                pass <= pass + 8'd1;
            end
        end
    end

    assign dout  = mem[rp[DEPTH_LOG2-1:0]];
    assign level = wp - rp;
    assign empty = (wp == rp);
    assign full  = loop || ((wp[DEPTH_LOG2-1:0] == rp[DEPTH_LOG2-1:0]) &&
                            (wp[DEPTH_LOG2]     != rp[DEPTH_LOG2]));

endmodule
