// SPDX-License-Identifier: Apache-2.0
// Bench for spi_host + prog_mem of V3.1, next to the ones of V3 (commit 94c7ff5, names with _old) on the same pins.
`timescale 1ns/1ps
`default_nettype none
module tb_host;
    reg clk = 0, rst_n = 0, cs_n = 1, sck = 0, mosi = 0;
    reg [7:0]  status = 8'hA5;
    reg [1:0]  rev = 0, tx_block = 0, rx_block = 0, halted = 0;
    reg [1:0]  sm_push = 0, sm_pop = 0;
    reg [15:0] sm_din = 0;
    reg        live = 0;        // 1 = the status byte is made as in the top level
    reg        quad_free = 1, host_drv = 0;
    reg [2:0]  host_q = 0;
    always #10 clk = ~clk;

    function [15:0] regs(input [3:0] a, input [1:0] s, input [15:0] lv);
        regs = (a == 4'd6) ? lv : {s, a, 4'h9, ~a, s};
    endfunction

`define HOST(P, MOD, MEM, BW, POPGATE) \
    wire [1:0] P``hold; wire [2:0] P``qo; wire P``qoe, P``qon; \
    wire P``miso, P``rst_pins, P``x_we, P``x_rd, P``ctl, P``ev_ack, P``clean, P``denied, P``bad; \
    wire [1:0] P``pop, P``rst_sm, P``rst_cfg, P``rst_q, P``we, P``cfg_we, P``push, P``irq_clr, P``irq_set, P``dbg, P``ms, P``ss; \
    wire [5:0] P``rba, P``wa; wire [BW-1:0] P``wd, P``mw; wire [2*BW-1:0] P``rdata; wire [15:0] P``cfg_data, P``txd, P``xa, P``xd; \
    wire [3:0] P``cfg_sel; wire [7:0] P``run, P``xop; reg [15:0] P``xw; \
    wire [31:0] P``rxd, P``txo; wire [1:0] P``re, P``te, P``rf, P``tf; wire [7:0] P``rl, P``tl; \
    always @(posedge clk) if (P``x_rd) P``xw <= P``xa ^ 16'h5AC3; \
    MOD P``u (.clk(clk), .rst_n(rst_n), .cs_n(cs_n), .sck(sck), .mosi(mosi), .miso(P``miso), .status(live ? {4'd0, {~P``re[1] & ~rx_block[1], P``tf[1], ~P``re[0] & ~rx_block[0], P``tf[0]}} : status), \
        .rxq_data(P``rxd), .rxq_empty(P``re), .rxq_pop(P``pop), .err_byte(16'h8342), .sm_pc(12'h9A5), .txq_level(P``tl), \
        .rb_mem_sel(P``ms), .rb_addr(P``rba), .rb_mem_word(P``mw), .rb_sm_sel(P``ss), \
        .rb_reg_word(regs(P``rba[3:0], P``ss, P``ss[0] ? {4'd0, P``tl[3:0], 4'd0, P``rl[3:0]} : P``ss[1] ? {4'd0, P``tl[7:4], 4'd0, P``rl[7:4]} : 16'd0)), \
        .rst_sm(P``rst_sm), .rst_cfg(P``rst_cfg), .rst_q(P``rst_q), .rst_pins(P``rst_pins), .imem_we(P``we), .imem_addr(P``wa), .imem_data(P``wd), \
        .cfg_we(P``cfg_we), .cfg_sel(P``cfg_sel), .cfg_data(P``cfg_data), .run_mask(P``run), .txq_push(P``push), .txq_data(P``txd), .irq_clr(P``irq_clr), \
        .attn(1'b0), .rev(rev), .tx_block(tx_block), .rx_block(rx_block), .dbg_halted(halted), .x_we(P``x_we), .x_rd(P``x_rd), .x_addr(P``xa), \
        .x_data(P``xd), .x_word(P``xw), .irq_set(P``irq_set), .ctl(P``ctl), .dbg_cmd(P``dbg), .x_op(P``xop), .ev_ack(P``ev_ack), .clean(P``clean), \
        .denied(P``denied), .bad_frame(P``bad), \
        .rxq_hold(P``hold), .quad_in(host_q), .quad_out(P``qo), .quad_oe(P``qoe), .quad_on(P``qon), .quad_free(quad_free)); \
    MEM P``mem (.clk(clk), .rst_n(rst_n), .we(P``we), .waddr(P``wa), .wdata(P``wd), .raddr(12'd0), .rdata(P``rdata), \
        .h_sel(P``ms), .h_addr(P``rba), .h_data(P``mw)); \
    generate for (g = 0; g < 2; g = g + 1) begin : P``q \
        fifo #(.W(16), .DEPTH_LOG2(3)) t (.clk(clk), .rst_n(rst_n), .clr(P``rst_q[g] | P``rst_sm[g]), .push(P``push[g]), .din(P``txd), .pop(sm_pop[g]), \
            .dout(P``txo[g*16 +: 16]), .empty(P``te[g]), .full(P``tf[g]), .level(P``tl[g*4 +: 4])); \
        fifo #(.W(16), .DEPTH_LOG2(3)) r (.clk(clk), .rst_n(rst_n), .clr(P``rst_q[g] | P``rst_sm[g]), .push(sm_push[g]), .din(sm_din), .pop(P``pop[g] & POPGATE), \
            .dout(P``rxd[g*16 +: 16]), .empty(P``re[g]), .full(P``rf[g]), .level(P``rl[g*4 +: 4])); \
    end endgenerate

    genvar g;
    `HOST(n_, spi_host, prog_mem, 32, (~rx_block[g] | n_hold[g]))
    `HOST(o_, spi_host_old, prog_mem_old, 16, ~rx_block[g])

    wire [2:0] qo = n_qo;
    wire       qoe = n_qoe, qon = n_qon;

    // Strobes and answers of both must be the same in every clock
    wire [150:0] vn = {n_miso, n_rst_pins, n_x_we, n_x_rd, n_ctl, n_ev_ack, n_clean, n_denied, n_bad, n_pop, n_rst_sm, n_rst_cfg, n_rst_q, n_we, n_cfg_we,
                       n_push, n_irq_clr, n_irq_set, n_dbg, n_ms, n_wa, n_wd[15:0], n_cfg_data, n_txd, n_xa, n_xd, n_cfg_sel, n_run, n_xop, n_rl};
    wire [150:0] vo = {o_miso, o_rst_pins, o_x_we, o_x_rd, o_ctl, o_ev_ack, o_clean, o_denied, o_bad, o_pop, o_rst_sm, o_rst_cfg, o_rst_q, o_we, o_cfg_we,
                       o_push, o_irq_clr, o_irq_set, o_dbg, o_ms, o_wa, o_wd, o_cfg_data, o_txd, o_xa, o_xd, o_cfg_sel, o_run, o_xop, o_rl};
    integer diffs = 0, bads = 0, denies = 0, clashes = 0, upper = 0, lost = 0;
    always @(negedge clk) if (!rst_n) begin
        diffs = 0; bads = 0; denies = 0; clashes = 0; upper = 0; lost = 0;
    end else begin
        if (vn !== vo) diffs = diffs + 1;
        if (n_bad) bads = bads + 1;
        if (n_denied) denies = denies + 1;
        if ((|n_we) && (n_wd[31:16] != 0)) upper = upper + 1;
        if (|(sm_push & n_rf) || |(n_push & n_tf)) lost = lost + 1;
    end

    // Pins 7:5: the state machines of this chip always want to drive them, the outside host only in 1C
    wire clash = host_drv & (qoe | ~qon);
    always @(posedge clash) clashes = clashes + 1;
endmodule
