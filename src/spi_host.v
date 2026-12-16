// SPDX-FileCopyrightText: © 2026 Siddhartha
// SPDX-License-Identifier: Apache-2.0
//
// spi_host: the SPI slave the RP2350 uses to load and control the engine.
//
// SPI mode 0 (CPOL=0, CPHA=0), most significant bit first.
// SCK, CS_n and MOSI are sampled with the system clock, so keep SCK at or
// below clk/8 (6.25 MHz at 50 MHz).
//
// Commands (first byte after CS_n falls):
//   01 addr hi lo        write instruction {hi,lo} to program memory[addr]
//   02 sm sel hi lo      write setting sel of state machine sm
//   03 mask              run (1) or stop (0) each state machine
//   04 sm hi lo          push {hi,lo} into the transmit queue of sm
//   05 sm xx xx          read one word from the receive queue of sm:
//                        the chip answers hi, lo on the two dummy bytes
//   06 xx                read the status byte (answered on the dummy byte)
//   07 mask              clear IRQ flags (1 = clear)

`default_nettype none

module spi_host #(
    parameter NUM_SM = 2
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

    // Program memory write (command 01)
    output reg                  imem_we,
    output reg  [4:0]           imem_addr,
    output reg  [15:0]          imem_data,

    // State machine settings (command 02)
    output reg  [NUM_SM-1:0]    cfg_we,
    output reg  [2:0]           cfg_sel,
    output reg  [15:0]          cfg_data,

    // Run mask (command 03)
    output reg  [7:0]           run_mask,

    // Transmit queue push (command 04)
    output reg  [NUM_SM-1:0]    txq_push,
    output reg  [15:0]          txq_data,

    // IRQ clear (command 07)
    output reg  [1:0]           irq_clr
);

    // ------------------------------------------------------------------
    // Synchronise the SPI pins and find SCK edges
    // ------------------------------------------------------------------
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

    wire [7:0] rx_byte = {shift_in, mosi_bit};   // complete byte on the 8th rising edge
    wire       byte_done = sck_rise && (bit_cnt == 3'd7);

    assign miso = selected ? tx_shift[7] : 1'b0;

    // Receive-queue word for the state machine named in rx_byte (command 05)
    wire [NUM_SM-1:0] rd_sm_onehot;
    wire [15:0]       rd_word;
    wire              rd_valid;

    // One-hot "which state machine" decodes, one bit per state machine:
    //   rd_sm_onehot: from the byte being received now (command 05)
    //   b1_onehot:    from the stored byte 1 (commands 02 and 04)
    wire [NUM_SM-1:0] b1_onehot;

    genvar s;
    generate
        for (s = 0; s < NUM_SM; s = s + 1) begin : g_sel
            assign rd_sm_onehot[s] = (rx_byte == s);
            assign b1_onehot[s]    = (b1 == s);
        end
    endgenerate

    reg [15:0] rd_word_r;
    reg        rd_valid_r;
    integer    k;
    always @(*) begin
        rd_word_r  = 16'd0;
        rd_valid_r = 1'b0;
        for (k = 0; k < NUM_SM; k = k + 1) begin
            if (rd_sm_onehot[k] && !rxq_empty[k]) begin
                rd_word_r  = rxq_data[k*16 +: 16];
                rd_valid_r = 1'b1;
            end
        end
    end
    assign rd_word  = rd_word_r;
    assign rd_valid = rd_valid_r;

    always @(posedge clk or negedge rst_n) begin
        if (!rst_n) begin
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
            imem_we   <= 1'b0;
            imem_addr <= 5'd0;
            imem_data <= 16'd0;
            cfg_we    <= {NUM_SM{1'b0}};
            cfg_sel   <= 3'd0;
            cfg_data  <= 16'd0;
            run_mask  <= 8'd0;
            txq_push  <= {NUM_SM{1'b0}};
            txq_data  <= 16'd0;
            rxq_pop   <= {NUM_SM{1'b0}};
            irq_clr   <= 2'b00;
        end else begin
            // Strobes last one clock cycle
            imem_we  <= 1'b0;
            cfg_we   <= {NUM_SM{1'b0}};
            txq_push <= {NUM_SM{1'b0}};
            rxq_pop  <= {NUM_SM{1'b0}};
            irq_clr  <= 2'b00;

            if (!selected) begin
                // CS_n high: get ready for the next command
                bit_cnt  <= 3'd0;
                byte_idx <= 3'd0;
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
                        end
                        3'd1: begin
                            b1 <= rx_byte;
                            case (cmd)
                                8'h03: run_mask <= rx_byte;
                                8'h05: begin
                                    tx_next  <= rd_word[15:8];
                                    rd_lo    <= rd_word[7:0];
                                    if (rd_valid) rxq_pop <= rd_sm_onehot;
                                end
                                8'h07: irq_clr <= rx_byte[1:0];
                                default: ;
                            endcase
                        end
                        3'd2: begin
                            b2 <= rx_byte;
                            if (cmd == 8'h05) tx_next <= rd_lo;
                        end
                        3'd3: begin
                            b3 <= rx_byte;
                            case (cmd)
                                8'h01: begin
                                    imem_we   <= 1'b1;
                                    imem_addr <= b1[4:0];
                                    imem_data <= {b2, rx_byte};
                                end
                                8'h04: begin
                                    txq_push <= b1_onehot;
                                    txq_data <= {b2, rx_byte};
                                end
                                default: ;
                            endcase
                        end
                        3'd4: begin
                            if (cmd == 8'h02) begin
                                cfg_we   <= b1_onehot;
                                cfg_sel  <= b2[2:0];
                                cfg_data <= {b3, rx_byte};
                            end
                        end
                        default: ;
                    endcase
                end
            end
        end
    end

endmodule
