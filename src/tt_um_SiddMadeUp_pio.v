// SPDX-FileCopyrightText: © 2026 Siddhartha
// SPDX-License-Identifier: Apache-2.0
//
// tt_um_SiddMadeUp_pio: a basic PIO-style programmable protocol engine.
//
// The RP2350 loads a program over SPI. The state machines then run that
// program on the protocol pins. A new program gives a new protocol, with no
// change to the silicon.
//
// Pins:
//   ui[0]  SPI CS_n   (from the RP2350)
//   ui[1]  SPI SCK
//   ui[2]  SPI MOSI
//   uo[7]  SPI MISO   (to the RP2350)
//   uio[0..7]  protocol pins 0..7   (in or out)
//   uo[0..6]   protocol pins 8..14  (out)
//   ui[3..7]   protocol pins 15..19 (in)

`default_nettype none

module tt_um_SiddMadeUp_pio (
    input  wire [7:0] ui_in,
    output wire [7:0] uo_out,
    input  wire [7:0] uio_in,
    output wire [7:0] uio_out,
    output wire [7:0] uio_oe,
    input  wire       ena,
    input  wire       clk,
    input  wire       rst_n
);

    localparam NUM_SM = 2;
    localparam AW     = 6;      // 64 instructions per state machine

    // ------------------------------------------------------------------
    // Reset: starts at once, ends in step with the clock. Otherwise some of the registers could leave
    // the reset one clock earlier than others.
    // ------------------------------------------------------------------
    reg rst_meta, rst_i_n;
    always @(posedge clk or negedge rst_n) begin
        if (!rst_n) begin
            rst_meta <= 1'b0;
            rst_i_n  <= 1'b0;
        end else begin
            rst_meta <= 1'b1;
            rst_i_n  <= rst_meta;
        end
    end

    // ------------------------------------------------------------------
    // Wires between the blocks
    // ------------------------------------------------------------------
    wire [NUM_SM-1:0] imem_we;
    wire [AW-1:0]     imem_addr;
    wire [15:0]       imem_data;
    wire [NUM_SM-1:0] cfg_we;
    wire [3:0]        cfg_sel;
    wire [15:0]       cfg_data;
    wire [7:0]        run_mask;
    wire [NUM_SM-1:0] host_txq_push;
    wire [15:0]       host_txq_data;
    wire [NUM_SM-1:0] host_rxq_pop;
    wire [1:0]        host_irq_clr;

    wire [NUM_SM*AW-1:0] sm_pc;
    wire [NUM_SM*16-1:0] sm_instr;
    wire [NUM_SM*32-1:0] sm_pin_mask, sm_pin_val, sm_dir_mask, sm_dir_val;
    wire [31:0]          pins_in;

    wire [NUM_SM*16-1:0] txq_dout;
    wire [NUM_SM-1:0]    txq_empty, txq_full, txq_pop;
    wire [NUM_SM*16-1:0] rxq_din, rxq_dout;
    wire [NUM_SM-1:0]    rxq_empty, rxq_full, rxq_push;

    wire [NUM_SM*2-1:0]  sm_irq_set, sm_irq_clr;
    reg  [1:0]           irq_flags;

    wire [NUM_SM-1:0]    rst_sm, rst_cfg, rst_q;
    wire                 rst_pins;
    wire [NUM_SM-1:0]    sm_halted;
    wire [NUM_SM*5-1:0]  sm_err;
    wire [NUM_SM*8-1:0]  err_byte;
    wire [12:0]          pins_chg;

    wire [NUM_SM*4-1:0]  txq_level, rxq_level;
    wire [NUM_SM-1:0]    rb_mem_sel, rb_sm_sel;
    wire [AW-1:0]        rb_addr;
    wire [15:0]          rb_mem_word;
    reg  [15:0]          rb_reg_word;
    wire [NUM_SM*16-1:0] sm_x, sm_y, sm_osr, sm_isr, sm_crc, sm_cnt;
    wire [NUM_SM*2-1:0]  sm_busy;

    wire miso;
    wire [6:0] uo_pins;

    // ------------------------------------------------------------------
    // Status byte for SPI command 06
    //   bit 0 SM0 TX queue full    bit 1 SM0 has received data
    //   bit 2 SM1 TX queue full    bit 3 SM1 has received data
    //   bit 4 IRQ flag 0           bit 5 IRQ flag 1
    //   bit 6 SM0 stopped or error bit 7 SM1 stopped or error (details: command 08)
    // ------------------------------------------------------------------
    wire [7:0] status = {|err_byte[15:14], |err_byte[7:6], irq_flags,
                         ~rxq_empty[1], txq_full[1],
                         ~rxq_empty[0], txq_full[0]};

    // ------------------------------------------------------------------
    // SPI host interface
    // ------------------------------------------------------------------
    spi_host #(.NUM_SM(NUM_SM), .AW(AW)) u_host (
        .clk       (clk),
        .rst_n     (rst_i_n),
        .cs_n      (ui_in[0]),
        .sck       (ui_in[1]),
        .mosi      (ui_in[2]),
        .miso      (miso),
        .status    (status),
        .rxq_data  (rxq_dout),
        .rxq_empty (rxq_empty),
        .rxq_pop   (host_rxq_pop),
        .err_byte  (err_byte),
        .sm_pc     (sm_pc),
        .txq_level (txq_level),
        .rb_mem_sel  (rb_mem_sel),
        .rb_addr     (rb_addr),
        .rb_mem_word (rb_mem_word),
        .rb_sm_sel   (rb_sm_sel),
        .rb_reg_word (rb_reg_word),
        .rst_sm    (rst_sm),
        .rst_cfg   (rst_cfg),
        .rst_q     (rst_q),
        .rst_pins  (rst_pins),
        .imem_we   (imem_we),
        .imem_addr (imem_addr),
        .imem_data (imem_data),
        .cfg_we    (cfg_we),
        .cfg_sel   (cfg_sel),
        .cfg_data  (cfg_data),
        .run_mask  (run_mask),
        .txq_push  (host_txq_push),
        .txq_data  (host_txq_data),
        .irq_clr   (host_irq_clr)
    );

    // ------------------------------------------------------------------
    // Program memory: 64 words for each state machine
    // ------------------------------------------------------------------
    prog_mem #(.NUM_SM(NUM_SM), .AW(AW)) u_mem (
        .clk   (clk),
        .rst_n (rst_i_n),
        .we    (imem_we),
        .waddr (imem_addr),
        .wdata (imem_data),
        .raddr (sm_pc),
        .rdata (sm_instr),
        .h_sel  (rb_mem_sel),
        .h_addr (rb_addr),
        .h_data (rb_mem_word)
    );

    // ------------------------------------------------------------------
    // Registers the host can read (command 0F): word rb_addr[3:0] of the named state machine
    // ------------------------------------------------------------------
    reg [15:0] rb_w;
    integer    r;
    always @(*) begin
        rb_reg_word = 16'd0;
        for (r = 0; r < NUM_SM; r = r + 1) begin
            case (rb_addr[3:0])
                4'd0:    rb_w = {sm_halted[r], sm_busy[r*2 +: 2], run_mask[r], 1'b0, sm_err[r*5 +: 5], sm_pc[r*AW +: AW]};
                4'd1:    rb_w = sm_x[r*16 +: 16];
                4'd2:    rb_w = sm_y[r*16 +: 16];
                4'd3:    rb_w = sm_isr[r*16 +: 16];
                4'd4:    rb_w = sm_osr[r*16 +: 16];
                4'd5:    rb_w = sm_cnt[r*16 +: 16];
                4'd6:    rb_w = {4'd0, txq_level[r*4 +: 4], 4'd0, rxq_level[r*4 +: 4]};
                4'd7:    rb_w = sm_crc[r*16 +: 16];
                4'd8:    rb_w = pins_in[15:0];
                4'd9:    rb_w = pins_in[31:16];
                default: rb_w = 16'd0;
            endcase
            rb_reg_word = rb_reg_word | (rb_w & {16{rb_sm_sel[r]}});
        end
    end

    // ------------------------------------------------------------------
    // State machines, each with a transmit queue and a receive queue
    // ------------------------------------------------------------------
    genvar s;
    generate
        for (s = 0; s < NUM_SM; s = s + 1) begin : g_sm

            assign err_byte[s*8 +: 8] = {sm_halted[s], |sm_err[s*5 +: 5], 1'b0, sm_err[s*5 +: 5]};

            fifo #(.W(16), .DEPTH_LOG2(3)) u_txq (
                .clk   (clk),
                .rst_n (rst_i_n),
                .clr   (rst_sm[s] | rst_q[s]),
                .push  (host_txq_push[s]),
                .din   (host_txq_data),
                .pop   (txq_pop[s]),
                .dout  (txq_dout[s*16 +: 16]),
                .empty (txq_empty[s]),
                .full  (txq_full[s]),
                .level (txq_level[s*4 +: 4])
            );

            fifo #(.W(16), .DEPTH_LOG2(3)) u_rxq (
                .clk   (clk),
                .rst_n (rst_i_n),
                .clr   (rst_sm[s] | rst_q[s]),
                .push  (rxq_push[s]),
                .din   (rxq_din[s*16 +: 16]),
                .pop   (host_rxq_pop[s]),
                .dout  (rxq_dout[s*16 +: 16]),
                .empty (rxq_empty[s]),
                .full  (rxq_full[s]),
                .level (rxq_level[s*4 +: 4])
            );

            pio_sm u_sm (
                .clk       (clk),
                .rst_n     (rst_i_n),
                .en        (run_mask[s]),
                .rst_sm    (rst_sm[s]),
                .rst_cfg   (rst_cfg[s]),
                .halted    (sm_halted[s]),
                .err_code  (sm_err[s*5 +: 5]),
                .pc_o      (sm_pc[s*AW +: AW]),
                .instr     (sm_instr[s*16 +: 16]),
                .pins_in   (pins_in),
                .pins_chg  (pins_chg),
                .pin_mask  (sm_pin_mask[s*32 +: 32]),
                .pin_val   (sm_pin_val[s*32 +: 32]),
                .dir_mask  (sm_dir_mask[s*32 +: 32]),
                .dir_val   (sm_dir_val[s*32 +: 32]),
                .txq_data  (txq_dout[s*16 +: 16]),
                .txq_empty (txq_empty[s]),
                .txq_full  (txq_full[s]),
                .txq_pop   (txq_pop[s]),
                .rxq_data  (rxq_din[s*16 +: 16]),
                .rxq_full  (rxq_full[s]),
                .rxq_push  (rxq_push[s]),
                .irq_flags (irq_flags),
                .irq_set   (sm_irq_set[s*2 +: 2]),
                .irq_clr   (sm_irq_clr[s*2 +: 2]),
                .x_o       (sm_x[s*16 +: 16]),
                .y_o       (sm_y[s*16 +: 16]),
                .osr_o     (sm_osr[s*16 +: 16]),
                .isr_o     (sm_isr[s*16 +: 16]),
                .crc_o     (sm_crc[s*16 +: 16]),
                .cnt_o     (sm_cnt[s*16 +: 16]),
                .busy_o    (sm_busy[s*2 +: 2]),
                .cfg_we    (cfg_we[s]),
                .cfg_sel   (cfg_sel),
                .cfg_data  (cfg_data)
            );
        end
    endgenerate

    // ------------------------------------------------------------------
    // IRQ flags: shared by the state machines and seen by the host
    // A set in the same cycle as a clear wins.
    // ------------------------------------------------------------------
    reg [1:0] irq_set_any, irq_clr_any;
    integer   k;
    always @(*) begin
        irq_set_any = 2'b00;
        irq_clr_any = host_irq_clr;
        for (k = 0; k < NUM_SM; k = k + 1) begin
            irq_set_any = irq_set_any | sm_irq_set[k*2 +: 2];
            irq_clr_any = irq_clr_any | sm_irq_clr[k*2 +: 2];
        end
    end

    always @(posedge clk or negedge rst_i_n) begin
        if (!rst_i_n) irq_flags <= 2'b00;
        else        irq_flags <= (irq_flags & ~irq_clr_any) | irq_set_any;
    end

    // ------------------------------------------------------------------
    // Pin unit
    // ------------------------------------------------------------------
    pio_pins #(.NUM_SM(NUM_SM)) u_pins (
        .clk      (clk),
        .rst_n    (rst_i_n),
        .clr      (rst_pins),
        .pin_mask (sm_pin_mask),
        .pin_val  (sm_pin_val),
        .dir_mask (sm_dir_mask),
        .dir_val  (sm_dir_val),
        .pins_in  (pins_in),
        .pins_chg (pins_chg),
        .ui_hi    (ui_in[7:3]),
        .uio_in   (uio_in),
        .uo_pins  (uo_pins),
        .uio_out  (uio_out),
        .uio_oe   (uio_oe)
    );

    assign uo_out = {miso, uo_pins};

    // Unused input
    wire _unused = &{ena, run_mask[7:NUM_SM], 1'b0};

endmodule
