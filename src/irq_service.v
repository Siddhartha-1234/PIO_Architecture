// SPDX-FileCopyrightText: © 2026 Siddhartha
// SPDX-License-Identifier: Apache-2.0
//
// irq_service: the attention level on the idle MISO wire (V3 plan, item 4).
//
// mask  bit 0, 1   receive queue 0, 1 holds at least "mark" words that the host may read
//       bit 2, 3   transmit queue 0, 1 has at least "room" free places that the host may fill
//       bit 4      a V3 event flag is set          bit 5   an IRQ flag is set
//       bit 6      a state machine stopped or has an error
//       bits 11:8  mark (0 counts as 1)            bits 15:12 room (0 counts as 1)
// The output is a register, so MISO has no glitches. spi_host shows it only while CS_n is high.

`default_nettype none

module irq_service (
    input  wire        clk,
    input  wire        rst_n,
    input  wire        on,
    input  wire [15:0] mask,
    input  wire [7:0]  rx_level,
    input  wire [7:0]  tx_level,
    input  wire [1:0]  rx_block,    // not the host's queue end
    input  wire [1:0]  tx_block,
    input  wire        event_any,
    input  wire        irq_any,
    input  wire        stop_any,
    output reg         attn
);
    wire [3:0] mark = (mask[11:8]  == 4'd0) ? 4'd1 : mask[11:8];
    wire [3:0] room = (mask[15:12] == 4'd0) ? 4'd1 : mask[15:12];
    wire [6:0] cause = {stop_any, irq_any, event_any,
                        !tx_block[1] && ({1'b0, tx_level[7:4]} + {1'b0, room} <= 5'd8),
                        !tx_block[0] && ({1'b0, tx_level[3:0]} + {1'b0, room} <= 5'd8),
                        !rx_block[1] && (rx_level[7:4] >= mark),
                        !rx_block[0] && (rx_level[3:0] >= mark)};
    wire _unused = &{mask[7], 1'b0};

    always @(posedge clk or negedge rst_n) begin
        if (!rst_n) attn <= 1'b0;
        else        attn <= on && ((cause & mask[6:0]) != 7'd0);
    end
endmodule
