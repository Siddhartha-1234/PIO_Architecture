// SPDX-FileCopyrightText: © 2026 Siddhartha
// SPDX-License-Identifier: Apache-2.0
//
// prog_mem: the lower 16 bits of every program word are in one IHP SRAM (64 x 16, single port) per state machine. The upper
// half (the guard) is in a second SRAM beside it if every word has one (XW = 64). With fewer guarded words it stays in
// flip-flops, read in the same clock as the RAM.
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
    parameter XW     = 64                   // so many of them, from address 0, have an upper half. The others read 0 there. USE_MACRO: 64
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

    // What the host drives, half a clock later (falling edge), only for the pins of the SRAMs. The SRAM reads its pins at the same
    // rising edge as without these registers. Its pins must stay stable for up to 0.5 ns after that edge (hold), and these signals
    // come straight from registers with an early clock. Delay gates against that also slowed down the program address, the
    // slowest signal of the chip, because both share the wire to the SRAM. All five inputs must come from registers on clk.
    reg [NUM_SM-1:0] we_l, h_sel_l;
    reg [AW-1:0]     waddr_l, h_addr_l;
    reg [31:0]       wdata_l;
    always @(negedge clk or negedge rst_n) begin
        if (!rst_n) begin
            we_l     <= {NUM_SM{1'b0}};
            h_sel_l  <= {NUM_SM{1'b0}};
            waddr_l  <= {AW{1'b0}};
            h_addr_l <= {AW{1'b0}};
            wdata_l  <= 32'd0;
        end else begin
            we_l     <= we;
            h_sel_l  <= h_sel;
            waddr_l  <= waddr;
            h_addr_l <= h_addr;
            wdata_l  <= wdata;
        end
    end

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
    wire [NUM_SM*16-1:0] ram_q;               // lower halves
    wire [NUM_SM*16-1:0] ext_q;               // upper halves, if every word has one (XW = 64)
`ifndef USE_MACRO
    wire _unused_a = &{a_all, ext_q, 1'b0};   // only the macros use a_all
`endif

`ifdef USE_MACRO
    // The two macros by name (src/config.json places them). This build has two state machines.
    RM_IHPSG13_1P_64x16_c2 u_ram0 (
        .A_CLK (clk), .A_MEN (1'b1), .A_WEN (we_l[0]), .A_REN (!we_l[0]), .A_ADDR (a_all[0 +: AW]), .A_DIN (wdata_l[15:0]), .A_DLY (1'b1),
        .A_DOUT (ram_q[0 +: 16])
    );
    RM_IHPSG13_1P_64x16_c2 u_ram1 (
        .A_CLK (clk), .A_MEN (1'b1), .A_WEN (we_l[1]), .A_REN (!we_l[1]), .A_ADDR (a_all[AW +: AW]), .A_DIN (wdata_l[15:0]), .A_DLY (1'b1),
        .A_DOUT (ram_q[16 +: 16])
    );
    // The upper halves (guards). Only for XW = 64: a build with fewer guarded words keeps them in flip-flops, without these two
    RM_IHPSG13_1P_64x16_c2 u_ram2 (
        .A_CLK (clk), .A_MEN (1'b1), .A_WEN (we_l[0]), .A_REN (!we_l[0]), .A_ADDR (a_all[0 +: AW]), .A_DIN (wdata_l[31:16]), .A_DLY (1'b1),
        .A_DOUT (ext_q[0 +: 16])
    );
    RM_IHPSG13_1P_64x16_c2 u_ram3 (
        .A_CLK (clk), .A_MEN (1'b1), .A_WEN (we_l[1]), .A_REN (!we_l[1]), .A_ADDR (a_all[AW +: AW]), .A_DIN (wdata_l[31:16]), .A_DLY (1'b1),
        .A_DOUT (ext_q[16 +: 16])
    );
`endif

    genvar s;
    generate
        for (s = 0; s < NUM_SM; s = s + 1) begin : g_mem
            wire [AW-1:0] a = we_l[s] ? waddr_l : h_sel_l[s] ? h_addr_l : raddr[s*AW +: AW];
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
                if (we_l[s]) mem[a] <= wdata_l[15:0];
                else         q      <= mem[a];
            end
            assign ram_q[s*16 +: 16] = q;
`endif
            // A bank may hold stale or unknown data after a partial load.
            // Reset eligibility per slot without attempting to clear the SRAM.
            // The bit is looked up with the stored address, in the clock in which the word comes out. The address of the next clock is the
            // slowest signal of the chip, so it only goes into a register here. No write can come between: valid changes only at a
            // clock edge with we = 1, and after that edge was_read is 0.
            reg [(1<<AW)-1:0] valid;
            reg [AW-1:0] a_was;
            reg          was_read;
            always @(posedge clk or negedge rst_n) begin
                if (!rst_n) begin
                    valid    <= 0;
                    a_was    <= 0;
                    was_read <= 1'b0;
                end else begin
                    if (we[s]) valid[waddr] <= 1'b1;
                    a_was    <= a;
                    was_read <= !we[s];
                end
            end
            wire read_valid = was_read && valid[a_was];
            // A stopped host may read retained SRAM after reset (legacy 0E).
            // h_was implies !fetched, so only the host sees an invalid raw word.
            assign rdata[s*32 +: 16] = (h_was[s] || read_valid) ? ram_q[s*16 +: 16] : 16'd0;

            if (XW == (1 << AW)) begin : g_xram
                // Every word has an upper half: a second RAM with the same address, written in the same clock. A narrow write
                // brings zeros in wdata[31:16], so it clears the guard. The upper half of a word that was not written since the
                // reset reads as 0, also for the host.
`ifndef USE_MACRO
                reg [15:0] ext [0:(1<<AW)-1];
                reg [15:0] xq;
                integer    j;
                initial begin
                    for (j = 0; j < (1 << AW); j = j + 1) ext[j] = 16'd0;
                    xq = 16'd0;
                end
                always @(posedge clk) begin
                    if (we_l[s]) ext[a] <= wdata_l[31:16];
                    else         xq     <= ext[a];
                end
                assign ext_q[s*16 +: 16] = xq;
`endif
                assign rdata[s*32 + 16 +: 16] = read_valid ? ext_q[s*16 +: 16] : 16'd0;
            end else if (XW > 0) begin : g_x
`ifndef USE_MACRO
                assign ext_q[s*16 +: 16] = 16'd0;           // no second RAM in this build
`endif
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
            end else begin : g_nox
`ifndef USE_MACRO
                assign ext_q[s*16 +: 16] = 16'd0;           // no second RAM in this build
`endif
                assign rdata[s*32 + 16 +: 16] = 16'd0;
                wire _unused = &{wdata[31:16], 1'b0};
            end
        end
    endgenerate

endmodule
