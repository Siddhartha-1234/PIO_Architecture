// SPDX-FileCopyrightText: © 2026 Siddhartha
// SPDX-License-Identifier: Apache-2.0
//
// pio_sm: one PIO-style state machine.
//
// It reads one 16-bit instruction at a time from the shared program memory
// and executes it on a "tick". A tick comes every CLKDIV system clocks.
//
// Instruction layout:   [15:13] opcode   [12:8] delay   [7:0] arguments
//
//   000 JMP   001 WAIT   010 IN   011 OUT   100 PUSH/PULL   101 MOV   110 IRQ   111 SET
//
// Pins are seen as a 32-bit "virtual pin" vector. Only 0..19 exist on the chip.
// The pin unit (pio_pins.v) maps them to real TT pins.

`default_nettype none

module pio_sm (
    input  wire        clk,
    input  wire        rst_n,
    input  wire        en,          // 1 = this state machine runs

    // Program memory read port
    output wire [4:0]  pc_o,
    input  wire [15:0] instr,

    // Pins
    input  wire [31:0] pins_in,     // current pin values (virtual pin numbers)
    output reg  [31:0] pin_mask,    // which pins this SM writes this cycle
    output reg  [31:0] pin_val,     // the values to write
    output reg  [31:0] dir_mask,    // which pin directions this SM writes
    output reg  [31:0] dir_val,     // the directions (1 = output)

    // Transmit queue (host -> SM)
    input  wire [15:0] txq_data,
    input  wire        txq_empty,
    output reg         txq_pop,

    // Receive queue (SM -> host)
    output wire [15:0] rxq_data,
    input  wire        rxq_full,
    output reg         rxq_push,

    // IRQ flags (shared by all state machines)
    input  wire [1:0]  irq_flags,
    output reg  [1:0]  irq_set,
    output reg  [1:0]  irq_clr,

    // Configuration write port (from the SPI host interface)
    input  wire        cfg_we,
    input  wire [2:0]  cfg_sel,
    input  wire [15:0] cfg_data
);

    // ------------------------------------------------------------------
    // Opcodes
    // ------------------------------------------------------------------
    localparam OP_JMP  = 3'b000;
    localparam OP_WAIT = 3'b001;
    localparam OP_IN   = 3'b010;
    localparam OP_OUT  = 3'b011;
    localparam OP_PP   = 3'b100;   // PUSH or PULL
    localparam OP_MOV  = 3'b101;
    localparam OP_IRQ  = 3'b110;
    localparam OP_SET  = 3'b111;

    // ------------------------------------------------------------------
    // Configuration registers (written by the host with SPI command 0x02)
    // ------------------------------------------------------------------
    reg [15:0] clkdiv;       // setting 0: tick every clkdiv clocks (0 and 1 = every clock)
    reg [4:0]  out_base;     // setting 1, bits  4:0
    reg [4:0]  set_base;     // setting 1, bits  9:5
    reg [4:0]  in_base;      // setting 1, bits 14:10
    reg [2:0]  set_count;    // setting 2, bits  2:0  (pins touched by SET, max 5)
    reg [4:0]  jmp_pin;      // setting 2, bits  7:3  (pin tested by JMP PIN)
    reg        out_shr;      // setting 2, bit   8    (1 = OSR shifts right, LSB first)
    reg        in_shr;       // setting 2, bit   9    (1 = ISR shifts right)
    reg [4:0]  out_count;    // setting 2, bits 14:10 (pins touched by MOV PINS)
    reg [4:0]  wrap_bot;     // setting 3, bits 12:8
    reg [4:0]  wrap_top;     // setting 3, bits  4:0
                             // setting 4: write the PC (forced jump)

    // ------------------------------------------------------------------
    // Run-time registers
    // ------------------------------------------------------------------
    reg [4:0]  pc;
    reg [15:0] x, y;
    reg [15:0] osr, isr;
    reg [4:0]  osr_cnt;      // bits shifted out of OSR since the last PULL (16 = empty)
    reg [4:0]  delay_cnt;    // ticks left in the current delay
    reg [15:0] div_cnt;      // clock divider counter
    reg        irq_waiting;  // an "IRQ wait" instruction set its flag and now waits

    assign pc_o     = pc;
    assign rxq_data = isr;

    // ------------------------------------------------------------------
    // Clock divider and the execute strobe
    // ------------------------------------------------------------------
    wire tick = en && ((clkdiv <= 16'd1) || (div_cnt == clkdiv - 16'd1));
    wire exec = tick && (delay_cnt == 5'd0);   // run the instruction at PC now

    // ------------------------------------------------------------------
    // Instruction fields
    // ------------------------------------------------------------------
    wire [2:0] op    = instr[15:13];
    wire [4:0] delay = instr[12:8];
    wire [2:0] a_hi  = instr[7:5];
    wire [4:0] a_lo  = instr[4:0];

    // Bit count for IN and OUT: 0 or more than 16 means 16.
    wire [4:0]  nbits = ((a_lo == 5'd0) || (a_lo > 5'd16)) ? 5'd16 : a_lo;
    wire [15:0] nmask = (nbits == 5'd16) ? 16'hFFFF : ((16'h0001 << nbits) - 16'h0001);

    // ------------------------------------------------------------------
    // Helper functions
    // ------------------------------------------------------------------
    function [31:0] rotl32(input [31:0] v, input [4:0] s);
        rotl32 = (v << s) | (v >> (6'd32 - {1'b0, s}));
    endfunction

    function [31:0] rotr32(input [31:0] v, input [4:0] s);
        rotr32 = (v >> s) | (v << (6'd32 - {1'b0, s}));
    endfunction

    function [15:0] rev16(input [15:0] v);
        integer k;
        for (k = 0; k < 16; k = k + 1) rev16[k] = v[15 - k];
    endfunction

    // n low bits set, n = 0..31
    function [31:0] lowmask32(input [4:0] n);
        lowmask32 = (32'h0000_0001 << n) - 32'h0000_0001;
    endfunction

    // Pins as seen from in_base: bit 0 = pin in_base, bit 1 = pin in_base+1, ...
    wire [31:0] pins_rel = rotr32(pins_in, in_base);

    // Default next PC: next address, or back to wrap_bot after wrap_top
    wire [4:0] pc_next_seq = (pc == wrap_top) ? wrap_bot : pc + 5'd1;

    // ------------------------------------------------------------------
    // Execute: work out every next value for the instruction at PC
    // ------------------------------------------------------------------
    reg        stall;                      // the instruction cannot finish this tick
    reg [4:0]  nx_pc;
    reg [15:0] nx_x, nx_y, nx_osr, nx_isr;
    reg [4:0]  nx_osr_cnt;
    reg        nx_irq_waiting;
    reg        cond;
    reg        wait_val;
    reg [15:0] data, src;
    reg [5:0]  cnt_sum;
    // One pin write per instruction: these describe it, and one rotator places it
    reg        wr_pins, wr_dirs;           // write pin values / pin directions
    reg [4:0]  wr_base;                    // first pin
    reg [4:0]  wr_cnt;                     // number of pins
    reg [15:0] wr_data;                    // values, bit 0 = first pin
    reg [31:0] wr_mask32, wr_val32;
    /* verilator lint_off UNUSEDSIGNAL */
    reg [31:0] in_tmp;     // only bits 15:0 are used
    /* verilator lint_on UNUSEDSIGNAL */

    always @(*) begin
        // Defaults: nothing changes, PC moves on
        stall          = 1'b0;
        nx_pc          = pc_next_seq;
        nx_x           = x;
        nx_y           = y;
        nx_osr         = osr;
        nx_isr         = isr;
        nx_osr_cnt     = osr_cnt;
        nx_irq_waiting = 1'b0;
        pin_mask       = 32'd0;
        pin_val        = 32'd0;
        dir_mask       = 32'd0;
        dir_val        = 32'd0;
        txq_pop        = 1'b0;
        rxq_push       = 1'b0;
        irq_set        = 2'b00;
        irq_clr        = 2'b00;
        cond           = 1'b0;
        wait_val       = 1'b0;
        data           = 16'd0;
        src            = 16'd0;
        cnt_sum        = 6'd0;
        wr_pins        = 1'b0;
        wr_dirs        = 1'b0;
        wr_base        = 5'd0;
        wr_cnt         = 5'd0;
        wr_data        = 16'd0;
        in_tmp         = 32'd0;

        case (op)
            // --------------------------------------------------------
            OP_JMP: begin
                case (a_hi)
                    3'b000: cond = 1'b1;                    // always
                    3'b001: cond = (x == 16'd0);            // !X
                    3'b010: begin                           // X--
                        cond = (x != 16'd0);
                        nx_x = x - 16'd1;
                    end
                    3'b011: cond = (y == 16'd0);            // !Y
                    3'b100: begin                           // Y--
                        cond = (y != 16'd0);
                        nx_y = y - 16'd1;
                    end
                    3'b101: cond = (x != y);                // X!=Y
                    3'b110: cond = pins_in[jmp_pin];        // PIN
                    default: cond = (osr_cnt < 5'd16);      // !OSRE
                endcase
                if (cond) nx_pc = a_lo;
            end

            // --------------------------------------------------------
            OP_WAIT: begin
                // bit 7 = polarity, bits 6:5 = source, bits 4:0 = index
                case (a_hi[1:0])
                    2'b00:   wait_val = pins_in[a_lo];      // GPIO (absolute pin)
                    2'b01:   wait_val = pins_rel[a_lo];     // PIN  (relative to in_base)
                    2'b10:   wait_val = irq_flags[a_lo[0]]; // IRQ flag
                    default: wait_val = a_hi[2];            // reserved: never waits
                endcase
                if (wait_val != a_hi[2]) begin
                    stall = 1'b1;
                end else if (a_hi[1:0] == 2'b10 && a_hi[2]) begin
                    irq_clr[a_lo[0]] = 1'b1;               // WAIT 1 IRQ clears the flag
                end
            end

            // --------------------------------------------------------
            OP_IN: begin
                case (a_hi)
                    3'b000:  src = pins_rel[15:0];          // PINS
                    3'b001:  src = x;
                    3'b010:  src = y;
                    3'b110:  src = isr;
                    3'b111:  src = osr;
                    default: src = 16'd0;                   // NULL and reserved
                endcase
                data = src & nmask;
                if (in_shr) begin                           // new bits enter at the top
                    in_tmp = {data, isr} >> nbits;
                    nx_isr = in_tmp[15:0];
                end else begin                              // new bits enter at the bottom
                    nx_isr = (isr << nbits) | data;
                end
            end

            // --------------------------------------------------------
            OP_OUT: begin
                if (out_shr) begin
                    data   = osr & nmask;                   // lowest bits go out first
                    nx_osr = osr >> nbits;
                end else begin
                    data   = osr >> (5'd16 - nbits);        // highest bits go out first
                    nx_osr = osr << nbits;
                end
                cnt_sum    = {1'b0, osr_cnt} + {1'b0, nbits};
                nx_osr_cnt = (cnt_sum > 6'd16) ? 5'd16 : cnt_sum[4:0];
                case (a_hi)
                    3'b000: begin                           // PINS
                        wr_pins = 1'b1;
                        wr_base = out_base;
                        wr_cnt  = nbits;
                        wr_data = data;
                    end
                    3'b001: nx_x = data;
                    3'b010: nx_y = data;
                    3'b100: begin                           // PINDIRS
                        wr_dirs = 1'b1;
                        wr_base = out_base;
                        wr_cnt  = nbits;
                        wr_data = data;
                    end
                    3'b101: nx_pc  = data[4:0];             // PC
                    3'b110: nx_isr = data;                  // ISR
                    default: ;                              // NULL, EXEC (not supported)
                endcase
            end

            // --------------------------------------------------------
            OP_PP: begin
                if (a_hi[2]) begin                          // PULL
                    if (!txq_empty) begin
                        txq_pop    = 1'b1;
                        nx_osr     = txq_data;
                        nx_osr_cnt = 5'd0;
                    end else if (a_hi[0]) begin             // block: wait for data
                        stall = 1'b1;
                    end else begin                          // noblock: OSR = X
                        nx_osr     = x;
                        nx_osr_cnt = 5'd0;
                    end
                end else begin                              // PUSH
                    if (!rxq_full) begin
                        rxq_push = 1'b1;
                        nx_isr   = 16'd0;
                    end else if (a_hi[0]) begin             // block: wait for room
                        stall = 1'b1;
                    end else begin                          // noblock: data is lost
                        nx_isr = 16'd0;
                    end
                end
            end

            // --------------------------------------------------------
            OP_MOV: begin
                // bits 7:5 = destination, 4:3 = operation, 2:0 = source
                case (instr[2:0])
                    3'b000:  src = pins_rel[15:0];          // PINS
                    3'b001:  src = x;
                    3'b010:  src = y;
                    3'b101:  src = {16{txq_empty}};         // STATUS: all 1s when TX queue empty
                    3'b110:  src = isr;
                    3'b111:  src = osr;
                    default: src = 16'd0;                   // NULL and reserved
                endcase
                case (instr[4:3])
                    2'b01:   data = ~src;                   // invert
                    2'b10:   data = rev16(src);             // bit reverse
                    default: data = src;
                endcase
                case (a_hi)
                    3'b000: begin                           // PINS
                        wr_pins = 1'b1;
                        wr_base = out_base;
                        wr_cnt  = out_count;
                        wr_data = data;
                    end
                    3'b001: nx_x   = data;
                    3'b010: nx_y   = data;
                    3'b101: nx_pc  = data[4:0];
                    3'b110: nx_isr = data;
                    3'b111: begin
                        nx_osr     = data;
                        nx_osr_cnt = 5'd0;
                    end
                    default: ;                              // reserved, EXEC (not supported)
                endcase
            end

            // --------------------------------------------------------
            OP_IRQ: begin
                // bit 6 = clear, bit 5 = wait, bit 0 = flag number
                if (a_hi[1]) begin
                    irq_clr[a_lo[0]] = 1'b1;
                end else if (irq_waiting) begin
                    // Already set: wait until someone clears it
                    if (irq_flags[a_lo[0]]) begin
                        stall          = 1'b1;
                        nx_irq_waiting = 1'b1;
                    end
                end else begin
                    irq_set[a_lo[0]] = 1'b1;
                    if (a_hi[0]) begin                      // wait
                        stall          = 1'b1;
                        nx_irq_waiting = 1'b1;
                    end
                end
            end

            // --------------------------------------------------------
            OP_SET: begin
                case (a_hi)
                    3'b000: begin                           // PINS
                        wr_pins = 1'b1;
                        wr_base = set_base;
                        wr_cnt  = {2'b00, set_count};
                        wr_data = {11'd0, a_lo};
                    end
                    3'b001: nx_x = {11'd0, a_lo};
                    3'b010: nx_y = {11'd0, a_lo};
                    3'b100: begin                           // PINDIRS
                        wr_dirs = 1'b1;
                        wr_base = set_base;
                        wr_cnt  = {2'b00, set_count};
                        wr_data = {11'd0, a_lo};
                    end
                    default: ;
                endcase
            end
        endcase

        // Place the pin write on the 32 virtual pins (one shared rotator)
        wr_mask32 = rotl32(lowmask32(wr_cnt), wr_base);
        wr_val32  = rotl32({16'd0, wr_data}, wr_base);
        pin_mask  = wr_pins ? wr_mask32 : 32'd0;
        pin_val   = wr_val32;
        dir_mask  = wr_dirs ? wr_mask32 : 32'd0;
        dir_val   = wr_val32;

        // Side effects only happen when the instruction really runs.
        // IRQ is special: it sets its flag on the first tick even though it then stalls.
        if (!exec) begin
            pin_mask = 32'd0;
            dir_mask = 32'd0;
            txq_pop  = 1'b0;
            rxq_push = 1'b0;
            irq_set  = 2'b00;
            irq_clr  = 2'b00;
        end
    end

    // ------------------------------------------------------------------
    // Registers
    // ------------------------------------------------------------------
    always @(posedge clk or negedge rst_n) begin
        if (!rst_n) begin
            clkdiv      <= 16'd1;
            out_base    <= 5'd0;
            set_base    <= 5'd0;
            in_base     <= 5'd0;
            set_count   <= 3'd1;
            jmp_pin     <= 5'd0;
            out_shr     <= 1'b1;
            in_shr      <= 1'b1;
            out_count   <= 5'd1;
            wrap_bot    <= 5'd0;
            wrap_top    <= 5'd31;
            pc          <= 5'd0;
            x           <= 16'd0;
            y           <= 16'd0;
            osr         <= 16'd0;
            isr         <= 16'd0;
            osr_cnt     <= 5'd16;
            delay_cnt   <= 5'd0;
            div_cnt     <= 16'd0;
            irq_waiting <= 1'b0;
        end else begin
            // Clock divider
            if (!en || tick) div_cnt <= 16'd0;
            else             div_cnt <= div_cnt + 16'd1;

            // Delay countdown, or run the instruction
            if (tick && delay_cnt != 5'd0) begin
                delay_cnt <= delay_cnt - 5'd1;
            end else if (exec) begin
                irq_waiting <= nx_irq_waiting;
                if (!stall) begin
                    pc        <= nx_pc;
                    x         <= nx_x;
                    y         <= nx_y;
                    osr       <= nx_osr;
                    isr       <= nx_isr;
                    osr_cnt   <= nx_osr_cnt;
                    delay_cnt <= delay;
                end
            end

            // Host configuration writes (they win over execution)
            if (cfg_we) begin
                case (cfg_sel)
                    3'd0: clkdiv <= cfg_data;
                    3'd1: begin
                        out_base <= cfg_data[4:0];
                        set_base <= cfg_data[9:5];
                        in_base  <= cfg_data[14:10];
                    end
                    3'd2: begin
                        set_count <= (cfg_data[2:0] > 3'd5) ? 3'd5 : cfg_data[2:0];
                        jmp_pin   <= cfg_data[7:3];
                        out_shr   <= cfg_data[8];
                        in_shr    <= cfg_data[9];
                        out_count <= cfg_data[14:10];
                    end
                    3'd3: begin
                        wrap_bot <= cfg_data[12:8];
                        wrap_top <= cfg_data[4:0];
                    end
                    3'd4: begin
                        pc          <= cfg_data[4:0];
                        delay_cnt   <= 5'd0;
                        div_cnt     <= 16'd0;
                        irq_waiting <= 1'b0;
                    end
                    default: ;
                endcase
            end
        end
    end

endmodule
