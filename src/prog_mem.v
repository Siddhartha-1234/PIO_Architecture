// SPDX-FileCopyrightText: © 2026 Siddhartha
// SPDX-License-Identifier: Apache-2.0
//
// prog_mem: the program memory. Every state machine has its OWN 64 slots of
// 32-bit instructions (the 16-bit commands of the host write 0 to the upper half).
//
// One write port (the host loads programs over SPI). we[s] selects which
// memories take the word, so one SPI command can load one or several of them.
// One read port per memory for its state machine. Reads are combinational: the
// instruction at address raddr appears on rdata in the same clock cycle.
// The host reads a program back through the same port (h_sel), which it borrows for one clock per word.
// spi_host does that only while the state machine is stopped. A second read port for the host cost
// 16 % more synthesis area on the chip and brought slow signals in the layout.
//
// This is a flop array. A real SRAM macro would have one clock cycle of read
// latency, so swapping it in later changes the state machine timing.

`default_nettype none

module prog_mem #(
    parameter NUM_SM = 2,
    parameter AW     = 6,                   // 2^AW words per state machine
    parameter XW     = 64                   // so many of them, from address 0, have an upper half. The others read 0 there
) (
    input  wire                 clk,
    input  wire                 rst_n,

    // Write port, shared. One write enable per memory
    input  wire [NUM_SM-1:0]    we,
    input  wire [AW-1:0]        waddr,
    input  wire [31:0]          wdata,

    // Read ports, one per state machine, packed side by side
    input  wire [NUM_SM*AW-1:0] raddr,
    output wire [NUM_SM*32-1:0] rdata,

    // Read by the host
    input  wire [NUM_SM-1:0]    h_sel,     // 1 = h_addr instead of raddr. At most one bit, only if that machine is stopped
    input  wire [AW-1:0]        h_addr,
    output reg  [31:0]          h_data
);

    localparam XB = (XW > 32) ? 6 : (XW > 16) ? 5 : (XW > 8) ? 4 : 3;
    integer h;
    always @(*) begin
        h_data = 32'd0;
        for (h = 0; h < NUM_SM; h = h + 1) h_data = h_data | (rdata[h*32 +: 32] & {32{h_sel[h]}});
    end

    genvar s;
    generate
        for (s = 0; s < NUM_SM; s = s + 1) begin : g_mem
            reg [15:0] mem [0:(1<<AW)-1];
            integer    i;

            always @(posedge clk or negedge rst_n) begin
                if (!rst_n) begin
                    for (i = 0; i < (1 << AW); i = i + 1) mem[i] <= 16'd0;   // 0 = JMP 0
                end else begin                              // one plain enable per word, for clock gating
                    for (i = 0; i < (1 << AW); i = i + 1)
                        if (we[s] && (waddr == i[AW-1:0])) mem[i] <= wdata[15:0];
                end
            end

            wire [AW-1:0] ra = h_sel[s] ? h_addr : raddr[s*AW +: AW];
            assign rdata[s*32 +: 16] = mem[ra];

            if (XW > 0) begin : g_x
                reg [15:0] ext [0:XW-1];
                integer    j;
                always @(posedge clk or negedge rst_n) begin
                    if (!rst_n) begin
                        for (j = 0; j < XW; j = j + 1) ext[j] <= 16'd0;
                    end else begin
                        for (j = 0; j < XW; j = j + 1)
                            if (we[s] && (waddr == j[AW-1:0])) ext[j] <= wdata[31:16];
                    end
                end
                assign rdata[s*32 + 16 +: 16] = ({26'd0, ra} < XW) ? ext[ra[XB-1:0]] : 16'd0;
            end else begin : g_nox
                assign rdata[s*32 + 16 +: 16] = 16'd0;
                wire _unused = &{wdata[31:16], 1'b0};
            end
        end
    endgenerate

endmodule
