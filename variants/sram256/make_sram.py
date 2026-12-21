# SPDX-License-Identifier: Apache-2.0
"""Trial 12: writes a copy of src/ with 256 words of synchronous RAM per state machine. The submission sources stay untouched.

The RAM is addressed with the value the PC gets at the next clock edge. So the word of the new address is there in the clock in which the
PC shows it, exactly as with the flip-flop memory: no bubble, no change in the timing of any program. The price is a longer path:
RAM output -> decoder -> next PC -> RAM address, all in one clock.

    setting 5 bit 11   wide mode: the PC counts through all 256 words, and LDI with argument bit 2 set is JMP ABS (two words: C0E4 | x, address)
                       off: addresses wrap inside the first 64 words, as before
    JMP                stays inside the 64-word page of the PC
    setting 3, 4, 6    wrap, start and error address use 8 bits
    command 17 page    page (0..3) for the program commands 01, 0D and 0E. Reset by 09 E3
One RAM port. A host write or read takes it for one clock; the state machine waits that clock (only matters if it runs, which the loader avoids).

usage: make_sram.py SRC DST
"""

import os
import shutil
import sys

src, dst = sys.argv[1:3]
shutil.copytree(src, dst, dirs_exist_ok=True)


def edit(name, pairs):
    p = os.path.join(dst, name)
    s = open(p, encoding="utf-8").read()
    for a, b, *n in pairs:
        assert s.count(a) == (n[0] if n else 1), (name, s.count(a), a[:80])
        s = s.replace(a, b)
    open(p, "w", encoding="utf-8", newline="\n").write(s)


edit("pio_sm.v", [
    ("    output wire [5:0]  pc_o,\n", "    output wire [7:0]  pc_o,\n    output wire [7:0]  pc_next_o,   // what pc_o will be after the next clock edge: the RAM address\n    input  wire        fetched,     // instr is the word at pc_o\n"),
    ("    reg [5:0]  wrap_bot;     // setting 3, bits 13:8\n    reg [5:0]  wrap_top;     // setting 3, bits  5:0",
     "    reg        wide;         // setting 5, bit  11\n    reg [7:0]  wrap_bot;     // setting 3, bits 15:8\n    reg [7:0]  wrap_top;     // setting 3, bits  7:0"),
    ("    reg [5:0]  err_addr;     // setting 6, bits  5:0", "    reg [7:0]  err_addr;     // setting 6, bits  7:0"),
    ("    reg [5:0]  pc;\n", "    reg [7:0]  pc;\n    reg        imm_jmp;      // that constant is the target of a JMP ABS\n"),
    ("    reg [5:0]  start_pc;", "    reg [7:0]  start_pc;"),
    ("    assign slot  = tick &&", "    assign slot  = tick && fetched &&"),
    ("(!en || tick)  div_cnt <= 16'd0;", "(!en || (tick && fetched))  div_cnt <= 16'd0;"),
    ("else if (!freeze) div_cnt", "else if (!freeze && !tick) div_cnt"),
    ("            if (tick && delay_cnt != 5'd0) begin", "            if (tick && fetched && delay_cnt != 5'd0) begin"),
    ("    wire [5:0] pc_next_seq = (pc == wrap_top) ? wrap_bot : pc + 6'd1;",
     "    wire [7:0] pc_inc      = pc + 8'd1;\n    wire [7:0] pc_next_seq = (pc == wrap_top) ? wrap_bot : {wide ? pc_inc[7:6] : pc[7:6], pc_inc[5:0]};"),
    ("    reg [5:0]  nx_pc;", "    reg [7:0]  nx_pc;"),
    ("            case (imm_dst)                                  // this word is data, not an instruction",
     "            if (imm_jmp) nx_pc = instr[7:0];\n            else case (imm_dst)                             // this word is data, not an instruction"),
    ("if (cond) nx_pc = {long_jmp & instr[12], a_lo};", "if (cond) nx_pc = {pc[7:6], long_jmp & instr[12], a_lo};"),
    ("3'b101: nx_pc  = {long_jmp & data[5], data[4:0]};             // PC", "3'b101: nx_pc  = {pc[7:6], long_jmp & data[5], data[4:0]};    // PC"),
    ("                    3'b101: nx_pc  = {long_jmp & data[5], data[4:0]};\n", "                    3'b101: nx_pc  = {pc[7:6], long_jmp & data[5], data[4:0]};\n"),
    ("            wrap_bot    <= 6'd0;\n            wrap_top    <= 6'd31;", "            wrap_bot    <= 8'd0;\n            wrap_top    <= 8'd31;\n            wide        <= 1'b0;\n            imm_jmp     <= 1'b0;"),
    ("            pc          <= 6'd0;\n            x           <= 16'd0;", "            pc          <= 8'd0;\n            x           <= 16'd0;"),
    ("            err_addr    <= 6'd0;", "            err_addr    <= 8'd0;"),
    ("            start_pc    <= 6'd0;", "            start_pc    <= 8'd0;"),
    ("                    if (err_en) pc     <= err_addr;\n                    else        halted <= 1'b1;", "                    if (!err_en) halted <= 1'b1;"),
    ("                    imm_dst   <= a_lo[1:0];\n                    if (!do_halt) pc <= nx_pc;              // after ERROR the PC shows where it stopped\n",
     "                    imm_dst   <= a_lo[1:0];\n                    imm_jmp   <= do_ldi && wide && a_lo[2];\n"),
    ("                        wrap_bot <= cfg_data[13:8];\n                        wrap_top <= cfg_data[5:0];", "                        wrap_bot <= cfg_data[15:8];\n                        wrap_top <= cfg_data[7:0];"),
    ("                        crc_pins <= cfg_data[10];\n", "                        crc_pins <= cfg_data[10];\n                        wide     <= cfg_data[11];\n"),
    ("4'd6: err_addr <= cfg_data[5:0];", "4'd6: err_addr <= cfg_data[7:0];"),
    ("                        pc          <= cfg_data[5:0];\n                        start_pc    <= cfg_data[5:0];", "                        start_pc    <= cfg_data[7:0];"),
    ("                pc          <= start_pc;\n                x           <= 16'd0;", "                x           <= 16'd0;"),
    ("                wrap_bot  <= 6'd0;\n                wrap_top  <= 6'd31;", "                wrap_bot  <= 8'd0;\n                wrap_top  <= 8'd31;\n                wide      <= 1'b0;"),
    ("                err_addr  <= 6'd0;", "                err_addr  <= 8'd0;"),
    ("                pc        <= 6'd0;\n                start_pc  <= 6'd0;", "                start_pc  <= 8'd0;"),
    ("    // ------------------------------------------------------------------\n    // Registers\n    // ------------------------------------------------------------------\n",
     """    // ------------------------------------------------------------------
    // The PC, and what it will be: the RAM needs its address one clock earlier
    // ------------------------------------------------------------------
    reg [7:0] pc_d;
    always @(*) begin
        pc_d = pc;
        if (exec) begin
            if (raise) begin
                if (err_en) pc_d = err_addr;
            end else if (!step && !stall && !do_halt) pc_d = nx_pc;     // after ERROR the PC shows where it stopped
        end
        if (cfg_we && (cfg_sel == 4'd4)) pc_d = cfg_data[7:0];
        if (rst_sm)  pc_d = start_pc;
        if (rst_cfg) pc_d = 8'd0;
    end
    assign pc_next_o = pc_d;

    // ------------------------------------------------------------------
    // Registers
    // ------------------------------------------------------------------
"""),
    ("        end else begin\n            // Clock divider", "        end else begin\n            pc <= pc_d;\n            // Clock divider"),
])

open(os.path.join(dst, "prog_mem.v"), "w", encoding="utf-8", newline="\n").write('''// SPDX-FileCopyrightText: © 2026 Siddhartha
// SPDX-License-Identifier: Apache-2.0
//
// prog_mem, trial 12: 256 words of synchronous single-port RAM per state machine.
// USE_MACRO: the RAM of the IHP library (chip). Otherwise a register array with a registered read: block RAM on the FPGA.

`default_nettype none

module prog_mem #(
    parameter NUM_SM = 2,
    parameter AW     = 8
) (
    input  wire                 clk,
    input  wire                 rst_n,
    input  wire [NUM_SM-1:0]    we,
    input  wire [AW-1:0]        waddr,
    input  wire [15:0]          wdata,
    input  wire [NUM_SM*AW-1:0] raddr,      // address for the next clock
    output wire [NUM_SM*16-1:0] rdata,
    output wire [NUM_SM-1:0]    fetched,    // rdata belongs to the raddr of the last clock
    input  wire [NUM_SM-1:0]    h_sel,
    input  wire [AW-1:0]        h_addr,
    output reg  [15:0]          h_data      // one clock after h_sel
);
    reg [NUM_SM-1:0] ok, h_was;
    always @(posedge clk or negedge rst_n) begin
        if (!rst_n) begin
            ok    <= {NUM_SM{1'b0}};
            h_was <= {NUM_SM{1'b0}};
        end else begin
            ok    <= ~(we | h_sel);
            h_was <= h_sel;
        end
    end
    assign fetched = ok;

    integer h;
    always @(*) begin
        h_data = 16'd0;
        for (h = 0; h < NUM_SM; h = h + 1) h_data = h_data | (rdata[h*16 +: 16] & {16{h_was[h]}});
    end

    genvar s;
    generate
        for (s = 0; s < NUM_SM; s = s + 1) begin : g_mem
            wire [AW-1:0] a = we[s] ? waddr : h_sel[s] ? h_addr : raddr[s*AW +: AW];
`ifdef USE_MACRO
            RM_IHPSG13_1P_256x16_c2_bm_bist u_ram (
                .A_CLK (clk), .A_MEN (rst_n), .A_WEN (we[s]), .A_REN (!we[s]), .A_ADDR (a), .A_DIN (wdata), .A_DLY (1'b1),
                .A_DOUT (rdata[s*16 +: 16]), .A_BM (16'hFFFF), .A_BIST_CLK (1'b0), .A_BIST_EN (1'b0), .A_BIST_MEN (1'b0),
                .A_BIST_WEN (1'b0), .A_BIST_REN (1'b0), .A_BIST_ADDR (8'd0), .A_BIST_DIN (16'd0), .A_BIST_BM (16'd0)
            );
`else
            reg [15:0] mem [0:(1<<AW)-1];
            reg [15:0] q;
            integer    i;
            initial for (i = 0; i < (1 << AW); i = i + 1) mem[i] = 16'h0000;
            always @(posedge clk) begin
                if (we[s]) mem[a] <= wdata;
                else       q <= mem[a];
            end
            assign rdata[s*16 +: 16] = q;
`endif
        end
    endgenerate
endmodule
''')

edit("spi_host.v", [
    ("    input  wire [NUM_SM*AW-1:0] sm_pc,", "    input  wire [NUM_SM*8-1:0]  sm_pc,\n    output reg  [1:0]           page,           // command 17"),
    ("er_pc   = {{(8-AW){1'b0}}, sm_pc[k*AW +: AW]};", "er_pc   = sm_pc[k*8 +: 8];"),
    ("            if (rb_go) begin\n", "            rb_go_d <= rb_go;\n            if (rb_go_d) begin\n"),
    ("    reg        rb_go; ", "    reg        rb_go_d;     // ... the RAM answers one clock later\n    reg        rb_go; "),
    ("            rb_go     <= 1'b0;\n            rb_mem_sel <= {NUM_SM{1'b0}};\n            wr_addr", "            rb_go     <= 1'b0;\n            rb_go_d   <= 1'b0;\n            rb_mem_sel <= {NUM_SM{1'b0}};\n            wr_addr"),
    ("(cmd >= 8'h10) && (cmd <= 8'h16)", "(cmd >= 8'h10) && (cmd <= 8'h17)"),
    ("            bad_frame <= 1'b0;\n        end else begin\n            x_we ", "            bad_frame <= 1'b0;\n            page      <= 2'd0;\n        end else begin\n            if (clean) page <= 2'd0;\n            x_we "),
    ("                if ((byte_idx == 3'd1) && (cmd == 8'h13)) irq_set", "                if ((byte_idx == 3'd1) && (cmd == 8'h17)) page <= rx_byte[1:0];\n                if ((byte_idx == 3'd1) && (cmd == 8'h13)) irq_set"),
])

edit("tt_um_SiddMadeUp_pio.v", [
    ("    wire [NUM_SM*AW-1:0] sm_pc;", "    wire [NUM_SM*8-1:0]  sm_pc, sm_pc_next;\n    wire [1:0]           page;\n    wire [NUM_SM-1:0]    fetched;"),
    ("        .sm_pc     (sm_pc),\n", "        .sm_pc     (sm_pc),\n        .page      (page),\n"),
    ("    prog_mem #(.NUM_SM(NUM_SM), .AW(AW)) u_mem (", "    prog_mem #(.NUM_SM(NUM_SM), .AW(8)) u_mem ("),
    ("        .waddr (imem_addr),", "        .waddr ({page, imem_addr}),"),
    ("        .raddr (sm_pc),\n        .rdata (sm_instr),", "        .raddr (sm_pc_next),\n        .rdata (sm_instr),\n        .fetched (fetched),"),
    ("        .h_addr (rb_addr),", "        .h_addr ({page, rb_addr}),"),
    ("sm_err[r*5 +: 5], sm_pc[r*AW +: AW]};", "sm_err[r*5 +: 5], sm_pc[r*8 +: 6]};"),
    ("                4'd9:    rb_w = pins_in[31:16];", "                4'd9:    rb_w = pins_in[31:16];\n                4'd10:   rb_w = {8'd0, sm_pc[r*8 +: 8]};"),
    ("                .pc_o      (sm_pc[s*AW +: AW]),", "                .pc_o      (sm_pc[s*8 +: 8]),\n                .pc_next_o (sm_pc_next[s*8 +: 8]),\n                .fetched   (fetched[s]),"),
])
edit("v3_core.v", [
    ("    input  wire [11:0]  sm_pc,", "    input  wire [15:0]  sm_pc,"),
    ("    wire [13:0]  bp;", "    wire [17:0]  bp;"),
    (".bp_on (bp[s*7 + 6]), .bp (bp[s*7 +: 6]), .pc (sm_pc[s*6 +: 6])", ".bp_on (bp[s*9 + 8]), .bp (bp[s*9 +: 8]), .pc (sm_pc[s*8 +: 8])"),
    ("moved, 2'b00, sm_pc[5:0]};", "moved, sm_pc[7:0]};"),
    ("moved, 2'b00, sm_pc[11:6]};", "moved, sm_pc[15:8]};"),
])
edit("debug_ctrl.v", [("    input  wire [5:0] bp,\n    input  wire [5:0] pc,", "    input  wire [7:0] bp,\n    input  wire [7:0] pc,")])
edit("v3_config.v", [
    ("    output wire [13:0]  bp, ", "    output wire [17:0]  bp, "),
    ("    reg [6:0]  r_bp   [0:1];", "    reg [8:0]  r_bp   [0:1];"),
    ("r_bp[i]   <= 7'd0;", "r_bp[i]   <= 9'd0;", 2),
    ("r_bp[a[0]] <= {wdata[15], wdata[5:0]};", "r_bp[a[0]] <= {wdata[15], wdata[7:0]};"),
    ("{r_bp[a[0]][6], 9'd0, r_bp[a[0]][5:0]}", "{r_bp[a[0]][8], 7'd0, r_bp[a[0]][7:0]}"),
    ("8'h02:   rd_w = 16'h0040;", "8'h02:   rd_w = 16'h0100;"),
    ("(FABRIC != 0) ? 16'h0002 : 16'h0001;    // build profile", "16'h0012;                       // build profile: trial 12"),
])
