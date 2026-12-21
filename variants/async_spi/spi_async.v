// SPDX-FileCopyrightText: © 2026 Siddhartha
// SPDX-License-Identifier: Apache-2.0
//
// spi_async: a write-only SPI front end in its own SCK clock domain (V3 plan, trial 15 B). Not in the submission build.
//
//   1D sm {hi lo}...     push words into the transmit queue of sm, with SCK faster than clk/8, even faster than clk
//
// It listens next to the normal parser (spi_host), which ignores command 1D. Only whole words cross, through an asynchronous
// queue with Gray pointers. There is no answer on MISO: with a fast SCK the chip could not know it in time. Instead the word
// counters are read afterwards with the normal commands ("taken" and "lost").
//
// CS_n high resets the bit and byte counters asynchronously. So a transaction that is cut off while SCK stands still leaves
// nothing behind, and no SCK edge is needed after it. The Gray pointer of the SCK side is reset only with the chip.
//
// Constraints for a layout: two clocks (clk, sck), max delay of one SCK period on wg[*] -> wg1[*] and rg[*] -> rg1[*].

`default_nettype none

module spi_async #(
    parameter AW = 3                    // 2^AW words in the crossing
) (
    // SCK side
    input  wire         sck,
    input  wire         cs_n,
    input  wire         mosi,
    input  wire         rst_n,          // asynchronous, both sides
    // chip side
    input  wire         clk,
    input  wire [1:0]   full,           // the transmit queues have no place
    output wire [1:0]   push,
    output wire [15:0]  word,
    output reg  [15:0]  taken,          // words that went into a queue
    output wire         waiting,        // a word waits for a place
    output reg  [7:0]   lost            // words that found the crossing full (counted on the SCK side, stable after CS_n)
);
    localparam D = 1 << AW;

    // ------------------------------------------------------------------ SCK side
    wire       s_rst_n = rst_n & ~cs_n;
    reg [15:0] sh;                      // the last 16 bits
    reg [4:0]  cnt;                     // bits, 0..15 header, then 16..31 per word
    reg        mine;                    // the command is 1D
    reg        sm;
    wire [15:0] nx = {sh[14:0], mosi};
    always @(posedge sck) sh <= nx;
    always @(posedge sck or negedge s_rst_n) begin
        if (!s_rst_n) begin
            cnt  <= 5'd0;
            mine <= 1'b0;
            sm   <= 1'b0;
        end else begin
            cnt <= (cnt == 5'd31) ? 5'd16 : cnt + 5'd1;
            if (cnt == 5'd15) begin
                mine <= (nx[15:1] == {8'h1D, 7'd0});        // sm must be 0 or 1
                sm   <= nx[0];
            end
        end
    end
    wire whole = mine && (cnt == 5'd31);

    reg [16:0]  mem [0:D-1];
    reg [AW:0]  wb, wg;                 // write pointer, binary and Gray
    reg [AW:0]  rg1, rg2;               // read pointer, seen from here
    reg [AW:0]  rb, rg;
    wire        s_full = (wg == {~rg2[AW:AW-1], rg2[AW-2:0]});
    wire [AW:0] wb_n = wb + {{AW{1'b0}}, 1'b1};
    always @(posedge sck or negedge rst_n) begin
        if (!rst_n) begin
            wb   <= {(AW+1){1'b0}};
            wg   <= {(AW+1){1'b0}};
            rg1  <= {(AW+1){1'b0}};
            rg2  <= {(AW+1){1'b0}};
            lost <= 8'd0;
        end else begin
            rg1 <= rg;
            rg2 <= rg1;
            if (whole && !s_full) begin
                wb <= wb_n;
                wg <= wb_n ^ (wb_n >> 1);
            end
            if (whole && s_full && (lost != 8'hFF)) lost <= lost + 8'd1;
        end
    end
    always @(posedge sck) if (whole && !s_full) mem[wb[AW-1:0]] <= {sm, nx};

    // ------------------------------------------------------------------ chip side
    reg [AW:0]  wg1, wg2;
    wire        have = (wg2 != rg);
    wire [16:0] head = mem[rb[AW-1:0]];
    wire        go   = have && !full[head[16]];
    assign push    = {go && head[16], go && !head[16]};
    assign word    = head[15:0];
    assign waiting = have && !go;
    wire [AW:0] rb_n = rb + {{AW{1'b0}}, 1'b1};
    always @(posedge clk or negedge rst_n) begin
        if (!rst_n) begin
            wg1   <= {(AW+1){1'b0}};
            wg2   <= {(AW+1){1'b0}};
            rb    <= {(AW+1){1'b0}};
            rg    <= {(AW+1){1'b0}};
            taken <= 16'd0;
        end else begin
            wg1 <= wg;
            wg2 <= wg1;
            if (go) begin
                rb    <= rb_n;
                rg    <= rb_n ^ (rb_n >> 1);
                taken <= taken + 16'd1;
            end
        end
    end
endmodule
