// SPDX-FileCopyrightText: © 2026 Siddhartha
// SPDX-License-Identifier: Apache-2.0
//
// spi_host: the SPI slave the RP2350 uses to load and control the engine.
//
// SPI mode 0 (CPOL=0, CPHA=0), most significant bit first.
// SCK, CS_n and MOSI are sampled with the system clock, so keep SCK at or
// below clk/8 (6 MHz at 48 MHz).
//
// Commands (first byte after CS_n falls):
//   01 addr hi lo        write instruction {hi,lo} to program memory[addr[5:0]]
//                        addr[7:6]: 00 = the memories of ALL state machines,
//                        01 = only state machine 0, 10 = only state machine 1
//   02 sm sel hi lo      write setting sel of state machine sm
//   03 mask              run (1) or stop (0) each state machine
//   04 sm hi lo          push {hi,lo} into the transmit queue of sm
//   05 sm xx xx          read one word from the receive queue of sm:
//                        the chip answers hi, lo on the two dummy bytes
//   06 xx                read the status byte (answered on the dummy byte)
//   07 mask              clear IRQ flags (1 = clear)
//   08 sm xx xx          error report of sm, on the two dummy bytes:
//                        {stopped, error, 0, code[4:0]} and the address it is at
//   09 mask              reset. Bit s = state machine s (registers, queues, error; it
//                        restarts at its start address, the program stays loaded),
//                        bits 2, 3 = only empty the queues of state machine 0, 1, which runs on,
//                        bit 5 = also put the settings of the machines in bits 0, 1 back to the defaults,
//                        bit 6 = clear the IRQ flags, bit 7 = outputs low, pins released
//   0A xx                read the design version (21 hex = v2.1, 20 = v2.0; v1 answers 00)
//   10 index 00 00       read word "index" of the capability table (answered on the last two bytes)
//   11 ah al dh dl       write one V3 setting          12 ah al 00 00   read a V3 setting or status word
//   13 mask              set IRQ flags                 14 op            0 disarm, 1 commit, 2 arm, 3 abort, 4 clear settings
//   15 sm op             debugger: 0 halt, 1 step, 2 continue, 3 snapshot        16 mh ml   clear V3 event flags
//                        (10 to 16 act on their last byte. More or fewer bytes only raise the frame error flag.)
//   0B sm 00 {xx xx 00}  fast read of the receive queue of sm: the chip answers the status
//                        byte, then hi, lo, the next status byte, hi, lo, ... for as long as
//                        the host keeps CS_n low. Stop after a status byte that shows an empty
//                        queue (or after any status byte): a word is only taken once its hi
//                        byte was read. 3 bytes per word instead of two transactions
//   0C sm {hi lo}        fast write: words for the transmit queue of sm, as many as the host wants, 2 bytes
//                        each. On every byte the chip answers the number of free places in the queue.
//                        A word was taken exactly if the answer on its lo byte was not 0. After the first
//                        word that was not taken, the rest of the transaction is not taken either, so the
//                        order is kept: go on with that word in a new transaction
//   0D addr {hi lo}      fast write of program memory: addr as in command 01, then one word after the other
//   0E addr {xx xx}      read program memory: addr as in command 01 (00 and 01 = state machine 0). The chip
//                        answers hi, lo, then the next word, ... Only while that state machine is stopped
//                        (command 03): if it runs, every answer is 00 and it is not disturbed
//   0F sm {xx xx}        read registers of sm, hi then lo. Each word is consistent; stop the state machine
//                        first if the words must belong together. Order:
//                        {stopped, waiting, constant next, running, 0, error code[4:0], address[5:0]}, X, Y, ISR, OSR,
//                        {bits in ISR, bits shifted out of OSR}, {words in TX queue, words in RX queue}, CRC,
//                        pins 15..0, pins 19..16, then six words of 0 and again from the start

`default_nettype none

module spi_host #(
    parameter NUM_SM = 2,
    parameter AW     = 6
) (
    input  wire                 clk,
    input  wire                 rst_n,

    // SPI pins (raw, not synchronised)
    input  wire                 cs_n,
    input  wire                 sck,
    input  wire                 mosi,
    output wire                 miso,

    // Status byte to report with command 06
    input  wire [7:0]           status,

    // Receive queues (for command 05)
    input  wire [NUM_SM*16-1:0] rxq_data,
    input  wire [NUM_SM-1:0]    rxq_empty,
    output reg  [NUM_SM-1:0]    rxq_pop,

    // Error reports (command 08)
    input  wire [NUM_SM*8-1:0]  err_byte,
    input  wire [NUM_SM*AW-1:0] sm_pc,

    // Queue levels, program memory and registers to read (commands 0C, 0E, 0F)
    input  wire [NUM_SM*4-1:0]  txq_level,
    output reg  [NUM_SM-1:0]    rb_mem_sel,     // one clock: this memory reads at rb_addr, its machine is stopped
    output wire [AW-1:0]        rb_addr,
    input  wire [15:0]          rb_mem_word,
    output wire [NUM_SM-1:0]    rb_sm_sel,
    input  wire [15:0]          rb_reg_word,

    // Reset (command 09), one-cycle strobes
    output reg  [NUM_SM-1:0]    rst_sm,
    output reg  [NUM_SM-1:0]    rst_cfg,
    output reg  [NUM_SM-1:0]    rst_q,
    output reg                  rst_pins,

    // Program memory write (command 01)
    output reg  [NUM_SM-1:0]    imem_we,
    output reg  [AW-1:0]        imem_addr,
    output reg  [15:0]          imem_data,

    // State machine settings (command 02)
    output reg  [NUM_SM-1:0]    cfg_we,
    output reg  [3:0]           cfg_sel,
    output reg  [15:0]          cfg_data,

    // Run mask (command 03)
    output reg  [7:0]           run_mask,

    // Transmit queue push (command 04)
    output reg  [NUM_SM-1:0]    txq_push,
    output reg  [15:0]          txq_data,

    // IRQ clear (command 07)
    output reg  [1:0]           irq_clr,

    // Version 3 (commands 10 to 16)
    input  wire                 attn,           // level on MISO while CS_n is high (0 unless switched on)
    input  wire [NUM_SM-1:0]    rev,            // commands 05, 0B: turn the word of this queue round
    input  wire [NUM_SM-1:0]    tx_block,       // this queue end does not belong to the host
    input  wire [NUM_SM-1:0]    rx_block,
    input  wire [NUM_SM-1:0]    dbg_halted,     // stopped by the debugger: its program can be read
    output reg                  x_we,           // command 11
    output reg                  x_rd,           // commands 10, 12: read x_addr
    output reg  [15:0]          x_addr,
    output reg  [15:0]          x_data,
    input  wire [15:0]          x_word,         // valid one clock after x_rd
    output reg  [1:0]           irq_set,        // command 13
    output reg                  ctl,            // command 14
    output reg  [NUM_SM-1:0]    dbg_cmd,        // command 15
    output reg  [7:0]           x_op,           // ... their last byte
    output reg                  ev_ack,         // command 16: x_data = flags to clear
    output reg                  clean,          // command 09 E3: everything back to the start
    output reg                  denied,         // the host tried to use a queue end that is not its own
    output reg                  bad_frame       // a command 10 to 16 with too few or too many bytes, or 17 to FF
);

    // ------------------------------------------------------------------
    // Synchronise the SPI pins and find SCK edges
    // ------------------------------------------------------------------
    localparam VERSION = 8'h30;

    reg [2:0] sck_s;
    reg [1:0] cs_s;
    reg [1:0] mosi_s;

    always @(posedge clk or negedge rst_n) begin
        if (!rst_n) begin
            sck_s  <= 3'b000;
            cs_s   <= 2'b11;
            mosi_s <= 2'b00;
        end else begin
            sck_s  <= {sck_s[1:0], sck};
            cs_s   <= {cs_s[0], cs_n};
            mosi_s <= {mosi_s[0], mosi};
        end
    end

    wire selected  = ~cs_s[1];
    wire sck_rise  = selected &  sck_s[1] & ~sck_s[2];
    wire sck_fall  = selected & ~sck_s[1] &  sck_s[2];
    wire mosi_bit  = mosi_s[1];

    // ------------------------------------------------------------------
    // Byte assembly and command decoding
    // ------------------------------------------------------------------
    reg [2:0]  bit_cnt;     // bits received in the current byte
    reg [6:0]  shift_in;    // the first 7 bits of the current byte
    reg [2:0]  byte_idx;    // which byte of the command this is (stops at 7)
    reg [7:0]  cmd;         // byte 0
    reg [7:0]  b1, b2, b3;  // bytes 1, 2, 3
    reg [7:0]  tx_shift;    // byte being sent on MISO, bit 7 first
    reg [7:0]  tx_next;     // next reply byte, waiting for the next falling edge of SCK
    reg        tx_load;     // 1 = put tx_next on MISO at the next falling edge
    reg [7:0]  rd_lo;       // low byte of the word read by command 05
    reg [1:0]  rd_step;     // command 0B: the byte on MISO now is 1 = a status byte, 2 = hi, 3 = lo
    reg        rd_go;       // command 0B: that status byte announced a word
    reg        wr_lo;       // commands 0C to 0F: 1 = the next byte is the low byte of a word
    reg        wr_ok;       // command 0C: there is a place for this word
    reg        wr_stop;     // command 0C: a word found no place, take no more in this transaction
    reg        rb_go;       // commands 0E, 0F: fetch the word at wr_addr now
    reg [AW-1:0] wr_addr;   // commands 0D to 0F: address of the next word

    wire [7:0] rx_byte = {shift_in, mosi_bit};   // complete byte on the 8th rising edge
    wire       byte_done = sck_rise && (bit_cnt == 3'd7);

    assign miso = selected ? tx_shift[7] : attn;

    // Receive-queue word for the state machine named in byte 1 (commands 05, 08 and 0B)
    wire [NUM_SM-1:0] rd_sm_onehot;
    wire [15:0]       rd_word;
    wire              rd_valid;

    // One-hot "which state machine" decodes, one bit per state machine:
    //   rd_sm_onehot: from byte 1, also while it is still being received (commands 05, 08, 0B)
    //   b1_onehot:    from the stored byte 1 (commands 02 and 04)
    wire [NUM_SM-1:0] b1_onehot;
    wire [NUM_SM-1:0] mem_sel;          // which program memories command 01 writes

    genvar s;
    generate
        for (s = 0; s < NUM_SM; s = s + 1) begin : g_sel
            assign rd_sm_onehot[s] = (((byte_idx == 3'd1) ? rx_byte : b1) == s);
            assign b1_onehot[s]    = (b1 == s);
            assign mem_sel[s]      = (b1[7:6] == 2'd0) || (b1[7:6] == s + 1);
        end
    endgenerate

    function [15:0] rev16(input [15:0] v);
        integer b;
        for (b = 0; b < 16; b = b + 1) rev16[b] = v[15 - b];
    endfunction

    reg [15:0] rd_word_r;
    reg        rd_valid_r;
    reg [7:0]  er_byte;         // command 08: report and address of the named state machine
    reg [7:0]  er_pc;
    integer    k;
    always @(*) begin
        rd_word_r  = 16'd0;
        rd_valid_r = 1'b0;
        er_byte    = 8'd0;
        er_pc      = 8'd0;
        for (k = 0; k < NUM_SM; k = k + 1) begin
            if (rd_sm_onehot[k]) begin
                er_byte = err_byte[k*8 +: 8];
                er_pc   = {{(8-AW){1'b0}}, sm_pc[k*AW +: AW]};
            end
            if (rd_sm_onehot[k] && !rxq_empty[k] && !rx_block[k]) begin
                rd_word_r  = rev[k] ? rev16(rxq_data[k*16 +: 16]) : rxq_data[k*16 +: 16];
                rd_valid_r = 1'b1;
            end
        end
    end
    assign rd_word  = rd_word_r;
    assign rd_valid = rd_valid_r;

    // Commands 0C to 0F
    reg [3:0] tx_free;          // places in the transmit queue of the named state machine for this transaction
    integer   q;
    always @(*) begin
        tx_free = 4'd0;
        for (q = 0; q < NUM_SM; q = q + 1)
            if (rd_sm_onehot[q] && !wr_stop && !tx_block[q]) tx_free = 4'd8 - txq_level[q*4 +: 4];
    end

    wire is_wr   = (cmd == 8'h0C) || (cmd == 8'h0D);
    wire is_rb   = (cmd == 8'h0E) || (cmd == 8'h0F);

    assign rb_addr    = wr_addr;
    assign rb_sm_sel  = b1_onehot;

    // Command 0E borrows the read port of the program memory in the clock of rb_go. Never from a machine that
    // runs. The run mask cannot change in between: only another transaction (command 03) writes it
    wire [1:0]        rb_which = (byte_idx == 3'd1) ? rx_byte[7:6] : b1[7:6];
    wire [NUM_SM-1:0] rb_take;
    generate
        for (s = 0; s < NUM_SM; s = s + 1) begin : g_rb
            assign rb_take[s] = (cmd == 8'h0E) && (!run_mask[s] || dbg_halted[s]) &&
                                ((rb_which == s + 1) || ((s == 0) && (rb_which == 2'd0)));
        end
    endgenerate

    // Commands 10 to 16: number of the last byte, and whether this transaction was one of them
    reg        x_go;            // the word asked for with x_rd is on x_word now
    reg        x_over;          // more bytes than the command has
    wire       is_x   = (cmd[7:4] != 4'd0);
    wire [2:0] x_last = (cmd == 8'h10) ? 3'd3 : ((cmd == 8'h11) || (cmd == 8'h12)) ? 3'd4 :
                        ((cmd == 8'h15) || (cmd == 8'h16)) ? 3'd2 : 3'd1;
    wire       x_known = (cmd >= 8'h10) && (cmd <= 8'h16);

    always @(posedge clk or negedge rst_n) begin
        if (!rst_n) begin
            x_we      <= 1'b0;
            x_rd      <= 1'b0;
            x_go      <= 1'b0;
            x_over    <= 1'b0;
            x_addr    <= 16'd0;
            x_data    <= 16'd0;
            irq_set   <= 2'b00;
            ctl       <= 1'b0;
            dbg_cmd   <= {NUM_SM{1'b0}};
            x_op      <= 8'd0;
            ev_ack    <= 1'b0;
            clean     <= 1'b0;
            denied    <= 1'b0;
            bad_frame <= 1'b0;
        end else begin
            x_we      <= 1'b0;
            x_rd      <= 1'b0;
            x_go      <= x_rd;
            irq_set   <= 2'b00;
            ctl       <= 1'b0;
            dbg_cmd   <= {NUM_SM{1'b0}};
            ev_ack    <= 1'b0;
            clean     <= 1'b0;
            denied    <= 1'b0;
            bad_frame <= 1'b0;
            if (!selected) begin
                x_over <= 1'b0;
                // byte_idx, bit_cnt still hold what this transaction had, for one clock
                if (((byte_idx != 3'd0) && is_x) && (!x_known || x_over || (bit_cnt != 3'd0) || (byte_idx != x_last + 3'd1)))
                    bad_frame <= 1'b1;
            end else if (byte_done) begin
                if (is_x && (byte_idx > x_last)) x_over <= 1'b1;
                if ((byte_idx == 3'd1) && (cmd == 8'h09)) clean <= ((rx_byte & 8'hE3) == 8'hE3);
                if ((byte_idx == 3'd1) && (cmd == 8'h10)) begin
                    x_addr <= {8'hC0, rx_byte};
                    x_rd   <= 1'b1;
                end
                if ((byte_idx == 3'd2) && (cmd == 8'h12)) begin
                    x_addr <= {b1, rx_byte};
                    x_rd   <= 1'b1;
                end
                if ((byte_idx == 3'd4) && (cmd == 8'h11)) begin
                    x_addr <= {b1, b2};
                    x_data <= {b3, rx_byte};
                    x_we   <= 1'b1;
                end
                if ((byte_idx == 3'd1) && (cmd == 8'h13)) irq_set <= rx_byte[1:0];
                if ((byte_idx == 3'd1) && (cmd == 8'h14)) begin
                    x_op <= rx_byte;
                    ctl  <= 1'b1;
                end
                if ((byte_idx == 3'd2) && (cmd == 8'h15)) begin
                    x_op    <= rx_byte;
                    dbg_cmd <= b1_onehot;
                end
                if ((byte_idx == 3'd2) && (cmd == 8'h16)) begin
                    x_data <= {b1, rx_byte};
                    ev_ack <= 1'b1;
                end
                if (((cmd == 8'h05) || (cmd == 8'h0B)) && (byte_idx == 3'd1)) denied <= |(rd_sm_onehot & rx_block);
                if (((cmd == 8'h04) && (byte_idx == 3'd3)) || ((cmd == 8'h0C) && (byte_idx >= 3'd2) && wr_lo))
                    denied <= |(b1_onehot & tx_block);
            end
        end
    end

    always @(posedge clk or negedge rst_n) begin
        if (!rst_n) begin
            rd_step   <= 2'd0;
            rd_go     <= 1'b0;
            wr_lo     <= 1'b0;
            wr_ok     <= 1'b0;
            wr_stop   <= 1'b0;
            rb_go     <= 1'b0;
            rb_mem_sel <= {NUM_SM{1'b0}};
            wr_addr   <= {AW{1'b0}};
            bit_cnt   <= 3'd0;
            shift_in  <= 7'd0;
            byte_idx  <= 3'd0;
            cmd       <= 8'd0;
            b1        <= 8'd0;
            b2        <= 8'd0;
            b3        <= 8'd0;
            tx_shift  <= 8'd0;
            tx_next   <= 8'd0;
            tx_load   <= 1'b0;
            rd_lo     <= 8'd0;
            imem_we   <= {NUM_SM{1'b0}};
            imem_addr <= {AW{1'b0}};
            imem_data <= 16'd0;
            cfg_we    <= {NUM_SM{1'b0}};
            cfg_sel   <= 4'd0;
            cfg_data  <= 16'd0;
            run_mask  <= 8'd0;
            txq_push  <= {NUM_SM{1'b0}};
            txq_data  <= 16'd0;
            rxq_pop   <= {NUM_SM{1'b0}};
            irq_clr   <= 2'b00;
            rst_sm    <= {NUM_SM{1'b0}};
            rst_cfg   <= {NUM_SM{1'b0}};
            rst_q     <= {NUM_SM{1'b0}};
            rst_pins  <= 1'b0;
        end else begin
            // Strobes last one clock cycle
            imem_we  <= {NUM_SM{1'b0}};
            cfg_we   <= {NUM_SM{1'b0}};
            txq_push <= {NUM_SM{1'b0}};
            rxq_pop  <= {NUM_SM{1'b0}};
            irq_clr  <= 2'b00;
            rst_sm   <= {NUM_SM{1'b0}};
            rst_cfg  <= {NUM_SM{1'b0}};
            rst_q    <= {NUM_SM{1'b0}};
            rst_pins <= 1'b0;
            rb_go    <= 1'b0;
            rb_mem_sel <= {NUM_SM{1'b0}};

            // Commands 0E, 0F: the address was set one clock ago, the word is ready. Well before the next
            // falling edge of SCK
            if (rb_go) begin
                tx_next <= (cmd == 8'h0E) ? rb_mem_word[15:8] : rb_reg_word[15:8];
                rd_lo   <= (cmd == 8'h0E) ? rb_mem_word[7:0]  : rb_reg_word[7:0];
                wr_addr <= wr_addr + {{(AW-1){1'b0}}, 1'b1};
            end

            if (x_go) begin                         // commands 10, 12
                tx_next <= x_word[15:8];
                rd_lo   <= x_word[7:0];
            end

            if (!selected) begin
                // CS_n high: get ready for the next command
                bit_cnt  <= 3'd0;
                byte_idx <= 3'd0;
                wr_stop  <= 1'b0;
                tx_shift <= 8'd0;
                tx_load  <= 1'b0;
            end else begin
                // MISO changes ONLY on falling edges of SCK (SPI mode 0).
                // The falling edge just after a byte ends loads the next reply byte;
                // every other falling edge moves to the next bit.
                // (Loading it at byte_done, ~60 ns after a RISING edge, broke the hold time of the
                //  previous byte's last bit for hosts that sample slightly after the edge, e.g. the ESP32.)
                if (sck_fall) begin
                    if (tx_load) begin
                        tx_shift <= tx_next;
                        tx_load  <= 1'b0;
                    end else if (bit_cnt != 3'd0) begin
                        tx_shift <= {tx_shift[6:0], 1'b0};
                    end
                end

                if (sck_rise) begin
                    shift_in <= rx_byte[6:0];
                    bit_cnt  <= bit_cnt + 3'd1;
                end

                if (byte_done) begin
                    if (byte_idx != 3'd7) byte_idx <= byte_idx + 3'd1;

                    // Reply for the next byte: 00 unless the command sets something below
                    tx_next <= 8'd0;
                    tx_load <= 1'b1;

                    case (byte_idx)
                        3'd0: begin
                            cmd <= rx_byte;
                            if (rx_byte == 8'h06) tx_next <= status;
                            if (rx_byte == 8'h0A) tx_next <= VERSION;
                        end
                        3'd1: begin
                            b1      <= rx_byte;
                            wr_lo   <= 1'b0;
                            wr_addr <= (cmd == 8'h0F) ? {AW{1'b0}} : rx_byte[AW-1:0];
                            rb_go   <= is_rb;
                            rb_mem_sel <= rb_take;
                            if (cmd == 8'h0C) tx_next <= {4'd0, tx_free};
                            case (cmd)
                                8'h03: run_mask <= rx_byte;
                                8'h05: begin
                                    tx_next  <= rd_word[15:8];
                                    rd_lo    <= rd_word[7:0];
                                    if (rd_valid) rxq_pop <= rd_sm_onehot;
                                end
                                8'h07: irq_clr <= rx_byte[1:0];
                                8'h0B: begin
                                    tx_next <= status;
                                    rd_go   <= rd_valid;
                                    rd_step <= 2'd1;
                                end
                                8'h08: begin
                                    tx_next <= er_byte;
                                    rd_lo   <= er_pc;
                                end
                                8'h09: begin
                                    rst_sm   <= rx_byte[NUM_SM-1:0];
                                    rst_cfg  <= rx_byte[NUM_SM-1:0] & {NUM_SM{rx_byte[5]}};
                                    irq_clr  <= {2{rx_byte[6]}};
                                    rst_pins <= rx_byte[7];
                                    rst_q    <= rx_byte[NUM_SM+1:2];
                                end
                                default: ;
                            endcase
                        end
                        3'd2: begin
                            b2 <= rx_byte;
                            if ((cmd == 8'h05) || (cmd == 8'h08) || (cmd == 8'h10)) tx_next <= rd_lo;
                        end
                        3'd3: begin
                            b3 <= rx_byte;
                            case (cmd)
                                8'h01: begin
                                    imem_we   <= mem_sel;
                                    imem_addr <= b1[AW-1:0];
                                    imem_data <= {b2, rx_byte};
                                end
                                8'h04: begin
                                    txq_push <= b1_onehot;
                                    txq_data <= {b2, rx_byte};
                                end
                                8'h12: tx_next <= rd_lo;
                                default: ;
                            endcase
                        end
                        3'd4: begin
                            if (cmd == 8'h02) begin
                                cfg_we   <= b1_onehot;
                                cfg_sel  <= b2[3:0];
                                cfg_data <= {b3, rx_byte};
                            end
                        end
                        default: ;
                    endcase

                    if (is_wr && (byte_idx >= 3'd2)) begin
                        wr_lo <= ~wr_lo;
                        if (!wr_lo) begin                    // hi byte. Decide now whether there is a place:
                            b2      <= rx_byte;              // only the host fills the queue, so it stays free
                            wr_ok   <= (tx_free != 4'd0);
                            wr_stop <= (tx_free == 4'd0);
                            if (cmd == 8'h0C) tx_next <= {4'd0, tx_free};
                        end else if (cmd == 8'h0C) begin     // lo byte: the word is complete
                            txq_push <= b1_onehot & {NUM_SM{wr_ok}};
                            txq_data <= {b2, rx_byte};
                            tx_next  <= {4'd0, tx_free} - {7'd0, wr_ok};
                        end else begin
                            imem_we   <= mem_sel;
                            imem_addr <= wr_addr;
                            imem_data <= {b2, rx_byte};
                            wr_addr   <= wr_addr + {{(AW-1){1'b0}}, 1'b1};
                        end
                    end

                    if (is_rb && (byte_idx >= 3'd2)) begin
                        wr_lo <= ~wr_lo;
                        if (!wr_lo) tx_next <= rd_lo;        // hi is out
                        else begin                           // lo is out: fetch the next word
                            rb_go      <= 1'b1;
                            rb_mem_sel <= rb_take;
                        end
                    end

                    if ((cmd == 8'h0B) && (byte_idx >= 3'd2)) begin
                        case (rd_step)
                            2'd1: begin                      // the status byte is out: hi comes next
                                tx_next <= rd_go ? rd_word[15:8] : 8'd0;
                                rd_lo   <= rd_go ? rd_word[7:0]  : 8'd0;
                                rd_step <= 2'd2;
                            end
                            2'd2: begin                      // hi is out: the word is taken
                                tx_next <= rd_lo;
                                if (rd_go) rxq_pop <= rd_sm_onehot;
                                rd_step <= 2'd3;
                            end
                            default: begin                   // lo is out
                                tx_next <= status;
                                rd_go   <= rd_valid;
                                rd_step <= 2'd1;
                            end
                        endcase
                    end
                end
            end
        end
    end

endmodule
