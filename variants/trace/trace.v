// SPDX-FileCopyrightText: © 2026 Siddhartha
// SPDX-License-Identifier: Apache-2.0
//
// trace: a small logic analyzer inside the chip (V3 plan, trial 16). Not in the submission build.
//
// A ring of 2^AW samples of 16 bits. Sampling every DIV clocks (1 = every clock). It fills all the time after "arm"; the trigger
// is a level or an edge of the masked sample. The sample with the trigger is stored once, then exactly "post" more, then it
// freezes. Reading is by age: index 0 is the oldest valid sample. Nothing can be read while it runs (rdata = 0).
//
//   start of the valid data = where the ring began to overwrite, or 0 if it was not full yet ("count" tells how many are valid,
//   "before" how many of them came before the trigger; "cut" = fewer than asked for, because the trigger came early)

`default_nettype none

module trace #(
    parameter AW = 6
) (
    input  wire          clk,
    input  wire          rst_n,
    input  wire [15:0]   sample,
    input  wire [31:0]   now,
    input  wire          arm,           // one-clock strobes
    input  wire          abort,
    input  wire [15:0]   mask,
    input  wire [15:0]   value,
    input  wire          edge_mode,     // 1 = trigger when the match begins, 0 = whenever it matches
    input  wire [AW-1:0] pre,           // samples wanted before the trigger
    input  wire [AW-1:0] post,          // samples after it. pre + post + 1 must fit in the ring
    input  wire [15:0]   div,
    output reg           running,
    output reg           frozen,
    output reg           hit,
    output reg  [AW:0]   count,
    output reg  [AW:0]   n_before,
    output wire          cut,
    output reg  [31:0]   t_hit,
    input  wire [AW-1:0] raddr,
    output wire [15:0]   rdata
);
    reg [15:0]   mem [0:(1<<AW)-1];
    reg [AW-1:0] wp, first;
    reg [AW-1:0] left;
    reg [15:0]   dc;
    reg          was;

    wire         tick  = running && ((div <= 16'd1) || (dc == div - 16'd1));
    wire         match = ((sample ^ value) & mask) == 16'd0;
    wire         fire  = tick && !hit && match && !(edge_mode && was);
    wire         full  = count[AW];
    assign cut   = frozen && (n_before < {1'b0, pre});
    wire [AW-1:0] ra = first + raddr;
    assign rdata = (frozen && ({1'b0, raddr} < count)) ? mem[ra] : 16'd0;

    always @(posedge clk) if (tick) mem[wp] <= sample;

    always @(posedge clk or negedge rst_n) begin
        if (!rst_n) begin
            running <= 1'b0;
            frozen  <= 1'b0;
            hit     <= 1'b0;
            count   <= {(AW+1){1'b0}};
            n_before  <= {(AW+1){1'b0}};
            t_hit   <= 32'd0;
            wp      <= {AW{1'b0}};
            first   <= {AW{1'b0}};
            left    <= {AW{1'b0}};
            dc      <= 16'd0;
            was     <= 1'b1;
        end else if (abort) begin
            running <= 1'b0;
        end else if (arm) begin
            running <= 1'b1;
            frozen  <= 1'b0;
            hit     <= 1'b0;
            count   <= {(AW+1){1'b0}};
            n_before  <= {(AW+1){1'b0}};
            wp      <= {AW{1'b0}};
            first   <= {AW{1'b0}};
            dc      <= 16'd0;
            was     <= 1'b1;                    // an edge needs a sample that does not match first
        end else if (running) begin
            dc <= tick ? 16'd0 : dc + 16'd1;
            if (tick) begin
                was <= match;
                wp  <= wp + {{(AW-1){1'b0}}, 1'b1};
                if (full) first <= first + {{(AW-1){1'b0}}, 1'b1};
                else      count <= count + {{AW{1'b0}}, 1'b1};
                if (fire) begin
                    hit    <= 1'b1;
                    t_hit  <= now;
                    n_before <= full ? {1'b0, {AW{1'b1}}} : count;
                    left   <= post;
                    if (post == {AW{1'b0}}) begin
                        running <= 1'b0;
                        frozen  <= 1'b1;
                    end
                end else if (hit) begin
                    if (full) n_before <= n_before - {{AW{1'b0}}, 1'b1};
                    left <= left - {{(AW-1){1'b0}}, 1'b1};
                    if (left == {{(AW-1){1'b0}}, 1'b1}) begin
                        running <= 1'b0;
                        frozen  <= 1'b1;
                    end
                end
            end
        end
    end
endmodule
