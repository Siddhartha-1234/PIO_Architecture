// SPDX-FileCopyrightText: © 2026 Siddhartha
// SPDX-License-Identifier: Apache-2.0
//
// crc_stream: a serial CRC of 1 to 32 bits (V3 plan, trial 11). Separate from pio_line, not in the submission build.
//
// One bit per accepted event, in the order of the wire. The register is aligned to bit 31, highest power first, like the
// 16-bit unit of pio_line. A "reflected" CRC (CRC-32 of Ethernet, zip) is the same calculation with the bits of each byte
// sent low bit first and the result turned round, so it needs no second recurrence, only refout.
//
//   result = (refout ? register turned round : register) ^ xorout       refout: aligned to bit 0, else to bit 31
//
// One owner at a time: "start" takes the unit for a source, "finish" releases it. Bits of another source are ignored and
// raise "clash". The settings must not change while busy.
//
// FIXED = 1 builds only CRC-32/ISO-HDLC, to compare the area.

`default_nettype none

module crc_stream #(
    parameter FIXED = 0
) (
    input  wire        clk,
    input  wire        rst_n,
    input  wire [31:0] poly,        // aligned to bit 31
    input  wire [31:0] init,
    input  wire        refout,
    input  wire [31:0] xorout,
    input  wire        start,
    input  wire        bit_valid,
    input  wire        bit_in,
    input  wire        finish,
    input  wire [1:0]  src,         // who sends start, bit_valid and finish
    output reg         busy,
    output reg         done,        // one clock: result is final
    output reg         clash,       // one clock: ignored, the unit belongs to another source
    output wire [31:0] result
);
    wire [31:0] p = (FIXED != 0) ? 32'h04C11DB7 : poly;
    wire [31:0] i = (FIXED != 0) ? 32'hFFFFFFFF : init;
    wire [31:0] x = (FIXED != 0) ? 32'hFFFFFFFF : xorout;
    wire        r = (FIXED != 0) ? 1'b1 : refout;

    reg [31:0] crc;
    reg [1:0]  owner;
    reg [31:0] turned;
    integer    k;
    always @(*) for (k = 0; k < 32; k = k + 1) turned[k] = crc[31 - k];
    assign result = (r ? turned : crc) ^ x;

    wire mine = busy && (src == owner);

    always @(posedge clk or negedge rst_n) begin
        if (!rst_n) begin
            crc   <= 32'd0;
            owner <= 2'd0;
            busy  <= 1'b0;
            done  <= 1'b0;
            clash <= 1'b0;
        end else begin
            done  <= 1'b0;
            clash <= busy && !mine && (start || bit_valid || finish);
            if (start && (!busy || mine)) begin
                crc   <= i;
                owner <= src;
                busy  <= 1'b1;
            end else if (mine) begin
                if (bit_valid) crc <= {crc[30:0], 1'b0} ^ ((crc[31] ^ bit_in) ? p : 32'd0);
                if (finish) begin           // a bit in the same clock still counts
                    busy <= 1'b0;
                    done <= 1'b1;
                end
            end
        end
    end
endmodule
