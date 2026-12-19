// SPDX-FileCopyrightText: © 2026 Siddhartha
// SPDX-License-Identifier: Apache-2.0
//
// prog_mem: the program memory. Every state machine has its OWN 64 slots of
// 16-bit instructions.
//
// One write port (the host loads programs over SPI). we[s] selects which
// memories take the word, so one SPI command can load one or several of them.
// One read port per memory. Reads are combinational: the instruction at
// address raddr appears on rdata in the same clock cycle.
//
// This is a flop array. A real SRAM macro would have one clock cycle of read
// latency, so swapping it in later changes the state machine timing.

`default_nettype none

module prog_mem #(
    parameter NUM_SM = 2,
    parameter AW     = 6                    // 2^AW words per state machine
) (
    input  wire                 clk,
    input  wire                 rst_n,

    // Write port, shared. One write enable per memory
    input  wire [NUM_SM-1:0]    we,
    input  wire [AW-1:0]        waddr,
    input  wire [15:0]          wdata,

    // Read ports, one per state machine, packed side by side
    input  wire [NUM_SM*AW-1:0] raddr,
    output wire [NUM_SM*16-1:0] rdata
);

    genvar s;
    generate
        for (s = 0; s < NUM_SM; s = s + 1) begin : g_mem
            reg [15:0] mem [0:(1<<AW)-1];
            integer    i;

            always @(posedge clk or negedge rst_n) begin
                if (!rst_n) begin
                    for (i = 0; i < (1 << AW); i = i + 1) mem[i] <= 16'h0000;   // 0x0000 = JMP 0
                end else if (we[s]) begin
                    mem[waddr] <= wdata;
                end
            end

            assign rdata[s*16 +: 16] = mem[raddr[s*AW +: AW]];
        end
    endgenerate

endmodule
