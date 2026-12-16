// SPDX-FileCopyrightText: © 2026 Siddhartha
// SPDX-License-Identifier: Apache-2.0
//
// prog_mem: the shared program memory. 32 slots of 16-bit instructions.
//
// One write port (the host loads programs over SPI).
// One read port per state machine. Reads are combinational: the instruction
// at address raddr appears on rdata in the same clock cycle.
//
// This is a flop array. A real SRAM macro would have one clock cycle of read
// latency, so swapping it in later changes the state machine timing.

`default_nettype none

module prog_mem #(
    parameter NUM_SM = 2
) (
    input  wire                 clk,
    input  wire                 rst_n,

    // Write port
    input  wire                 we,
    input  wire [4:0]           waddr,
    input  wire [15:0]          wdata,

    // Read ports, one per state machine, packed side by side
    input  wire [NUM_SM*5-1:0]  raddr,
    output wire [NUM_SM*16-1:0] rdata
);

    reg [15:0] mem [0:31];
    integer    i;

    always @(posedge clk or negedge rst_n) begin
        if (!rst_n) begin
            for (i = 0; i < 32; i = i + 1) mem[i] <= 16'h0000;   // 0x0000 = JMP 0
        end else if (we) begin
            mem[waddr] <= wdata;
        end
    end

    genvar s;
    generate
        for (s = 0; s < NUM_SM; s = s + 1) begin : g_rd
            assign rdata[s*16 +: 16] = mem[raddr[s*5 +: 5]];
        end
    endgenerate

endmodule
