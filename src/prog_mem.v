// SPDX-FileCopyrightText: © 2026 Siddhartha
// SPDX-License-Identifier: Apache-2.0
//
// prog_mem, SRAM trial: the lower 16 bits of every program word are in one IHP SRAM (64 x 16, single port) per state
// machine. The upper half (the guards of the first XW words) stays in flip-flops, read in the same clock as the RAM.
//
// Reads are synchronous: raddr is the address for the NEXT clock (the state machine's next PC), and rdata belongs to the
// raddr of the last clock. A host write or read uses the port for one clock; fetched = 0 in the clock after it.
// The RAM is not cleared by a reset and holds random values after power-up. Guard: a machine whose memory was not
// written since the reset gets fetched = 0, so it executes nothing (it waits as for a busy memory).
// USE_MACRO (the layout): the IHP macro. Otherwise a register array with a registered read, the same behaviour.

`default_nettype none

module prog_mem #(
    parameter NUM_SM = 2,
    parameter AW     = 6,                   // 2^AW words per state machine (the macro is 64 x 16: AW = 6)
    parameter XW     = 64                   // so many of them, from address 0, have an upper half. The others read 0 there
) (
    input  wire                 clk,
    input  wire                 rst_n,

    // Write port, shared. One write enable per memory
    input  wire [NUM_SM-1:0]    we,
    input  wire [AW-1:0]        waddr,
    input  wire [31:0]          wdata,

    // Read ports, one per state machine: the address of the next clock
    input  wire [NUM_SM*AW-1:0] raddr,
    output wire [NUM_SM*32-1:0] rdata,
    output wire [NUM_SM-1:0]    fetched,    // rdata is the word at the raddr of the last clock, and the memory was written

    // Read by the host: the word comes one clock after h_sel
    input  wire [NUM_SM-1:0]    h_sel,      // 1 = h_addr instead of raddr. At most one bit, only if that machine is stopped
    input  wire [AW-1:0]        h_addr,
    output reg  [31:0]          h_data
);

    localparam XB = (XW > 32) ? 6 : (XW > 16) ? 5 : (XW > 8) ? 4 : 3;

    reg [NUM_SM-1:0] ok, h_was, loaded;
    always @(posedge clk or negedge rst_n) begin
        if (!rst_n) begin
            ok     <= {NUM_SM{1'b0}};
            h_was  <= {NUM_SM{1'b0}};
            loaded <= {NUM_SM{1'b0}};         // no program since the reset: the SRAM content is random
        end else begin
            ok     <= ~(we | h_sel);
            h_was  <= h_sel;
            loaded <= loaded | we;            // set by the first write to this memory, cleared only by the reset
        end
    end
    assign fetched = ok & loaded;

    integer h;
    always @(*) begin
        h_data = 32'd0;
        for (h = 0; h < NUM_SM; h = h + 1) h_data = h_data | (rdata[h*32 +: 32] & {32{h_was[h]}});
    end

    wire [NUM_SM*AW-1:0] a_all;               // the address of each memory in this clock
    wire [NUM_SM*16-1:0] ram_q;
`ifndef USE_MACRO
    wire _unused_a = &{a_all, 1'b0};          // only the macros use it
`endif

`ifdef USE_MACRO
    // The two macros by name (src/config.json places them). This build has two state machines.
    RM_IHPSG13_1P_64x16_c2 u_ram0 (
        .A_CLK (clk), .A_MEN (1'b1), .A_WEN (we[0]), .A_REN (!we[0]), .A_ADDR (a_all[0 +: AW]), .A_DIN (wdata[15:0]), .A_DLY (1'b1),
        .A_DOUT (ram_q[0 +: 16])
    );
    RM_IHPSG13_1P_64x16_c2 u_ram1 (
        .A_CLK (clk), .A_MEN (1'b1), .A_WEN (we[1]), .A_REN (!we[1]), .A_ADDR (a_all[AW +: AW]), .A_DIN (wdata[15:0]), .A_DLY (1'b1),
        .A_DOUT (ram_q[16 +: 16])
    );
`endif

    genvar s;
    generate
        for (s = 0; s < NUM_SM; s = s + 1) begin : g_mem
            wire [AW-1:0] a = we[s] ? waddr : h_sel[s] ? h_addr : raddr[s*AW +: AW];
            assign a_all[s*AW +: AW] = a;
`ifndef USE_MACRO
            reg [15:0] mem [0:(1<<AW)-1];
            reg [15:0] q;
            integer    i;
            initial begin                           // simulation and FPGA block RAM start at 0. The chip's SRAM does not
                for (i = 0; i < (1 << AW); i = i + 1) mem[i] = 16'd0;
                q = 16'd0;
            end
            always @(posedge clk) begin
                if (we[s]) mem[a] <= wdata[15:0];
                else       q      <= mem[a];
            end
            assign ram_q[s*16 +: 16] = q;
`endif
            // A bank may hold stale or unknown data after a partial load.
            // Reset eligibility per slot without attempting to clear the SRAM.
            reg [(1<<AW)-1:0] valid;
            reg read_valid;
            always @(posedge clk or negedge rst_n) begin
                if (!rst_n) begin
                    valid <= 0;
                    read_valid <= 0;
                end else begin
                    if (we[s]) valid[waddr] <= 1'b1;
                    read_valid <= !we[s] && valid[a];
                end
            end
            // A stopped host may read retained SRAM after reset (legacy 0E).
            // h_was implies !fetched, so only the host sees an invalid raw word.
            assign rdata[s*32 +: 16] = (h_was[s] || read_valid) ? ram_q[s*16 +: 16] : 16'd0;

            if (XW > 0) begin : g_x
`ifdef FPGA_GUARD_RAM
                // Basys 3 uses a second synchronous RAM for guard halves.
                // Mask unwritten slots, including host reads, just like reset flops.
                (* ram_style = "block" *) reg [15:0] ext [0:XW-1];
                reg [15:0] xq;
                reg x_in_range;
                always @(posedge clk) begin
                    if (we[s] && ({26'd0, a} < XW)) ext[a[XB-1:0]] <= wdata[31:16];
                    if (!we[s]) begin
                        xq <= ext[a[XB-1:0]];
                        x_in_range <= {26'd0, a} < XW;
                    end
                end
                assign rdata[s*32 + 16 +: 16] = (read_valid && x_in_range) ? xq : 16'd0;
`else
                reg [15:0] ext [0:XW-1];
                reg [15:0] xq;
                integer    j;
                always @(posedge clk or negedge rst_n) begin
                    if (!rst_n) begin
                        for (j = 0; j < XW; j = j + 1) ext[j] <= 16'd0;
                        xq <= 16'd0;
                    end else begin
                        for (j = 0; j < XW; j = j + 1)
                            if (we[s] && (waddr == j[AW-1:0])) ext[j] <= wdata[31:16];
                        if (!we[s]) xq <= ({26'd0, a} < XW) ? ext[a[XB-1:0]] : 16'd0;
                    end
                end
                assign rdata[s*32 + 16 +: 16] = xq;
`endif
            end else begin : g_nox
                assign rdata[s*32 + 16 +: 16] = 16'd0;
                wire _unused = &{wdata[31:16], 1'b0};
            end
        end
    endgenerate

endmodule
