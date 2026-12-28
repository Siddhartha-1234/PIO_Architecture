// SPDX-FileCopyrightText: © 2026 Siddhartha
// SPDX-License-Identifier: Apache-2.0
//
// pio_sm: one PIO-style state machine.
//
// It reads one 16-bit instruction at a time from its own 64-word program memory
// and executes it on a "tick". A tick comes every CLKDIV system clocks.
//
// Instruction layout:   [15:13] opcode   [12:8] delay   [7:0] arguments
//
//   000 JMP   001 WAIT   010 IN   011 OUT   100 PUSH/PULL   101 MOV   110 IRQ   111 SET
//
// Long jumps: a JMP has room for a 5-bit address. With setting 5 bit 0 on, the top delay bit of a JMP
// is address bit 5, so it reaches all 64 words and can delay at most 15 ticks. Off = exactly as before.
//
// New in v2 (all in encodings that v1 did not use, so v1 programs run unchanged):
//   Timed waits   WAIT PIN / WAIT IRQ / WAIT CHANGE / WAIT BIT, PUSH and PULL with argument bit 4 set
//                 give up after TLIMIT ticks (setting 7) and raise error 1.
//   ERROR n       110 ddddd 1 00 nnnnn   stop and report code n (n = 0: finished, no error)
//   REPORT n      110 ddddd 1 01 nnnnn   report code n and go on
//   WAIT CHANGE   001 ddddd 0 11 t0000   wait until a watched pin (setting 8) changed:
//                                        X = {level now, 10'b0, pin number}
//   WAIT BIT      001 ddddd 1 11 t0001   wait for the bit timer's next data bit (see pio_line.v)
//   CLEAR EVENTS  001 ddddd 0 11 00010   forget pin changes and bit events seen so far (never waits)
//   IN LINE,n     010 ddddd 100 nnnnn    wait for n received data bits and shift them in. Stops early at the
//                                        end of the line state (test it with JMP PIN and setting 5 bit 9)
//   OUT LINE,n    011 ddddd 111 nnnnn    send n bits; done when the last one has just gone onto the line
//   IN STATUS,n   010 ddddd 101 nnnnn    {RX queue full, TX full, TX empty, IRQ flag 1, IRQ flag 0}
//   Guards (v3.1) the upper 16 bits of the program word: see port ext and docs/v31_architecture.md
//   LDI dst       110 ddddd 1 11 000dd   load the NEXT program word, dd = X / Y / ISR / OSR (2 ticks)
//   CRC START / CRC CHECK / LINE RX / LINE TX    110 ddddd 1 10 000nn, nn = 00 / 01 / 10 / 11
//                                        CRC CHECK raises error 2 if the CRC is wrong
//   MOV dst,CRC   source 100; MOV operation 11 = invert and reverse the bits
//   Errors found by the hardware (timeout) jump to the error address (setting 6) when
//   setting 5 bit 3 is on. Otherwise the state machine stops, like ERROR.
//
// New in v2.1 (setting 15, off by default, so older programs run unchanged):
//   Side-set      every instruction also writes one pin (its level, or its direction) at the moment it starts,
//                 also when it then has to wait. The value is instruction bit 11, so the delay field keeps
//                 {bit 12, bits 10:8} = 0..15 ticks, and 0..7 for a JMP in long-jump mode. Side-set wins over an
//                 instruction and over the line unit that write the same pin in the same clock.
//   Autopull      an OUT that finds the OSR used up (pull_thr bits shifted out) takes the next word from
//                 the transmit queue in the same tick, or waits for one. JMP !OSRE then compares with pull_thr.
//
// Pins are seen as a 32-bit "virtual pin" vector. Only 0..19 exist on the chip.
// The pin unit (pio_pins.v) maps them to real TT pins.

`default_nettype none

module pio_sm (
    input  wire        clk,
    input  wire        rst_n,
    input  wire        en,          // 1 = this state machine runs
    input  wire        rst_sm,      // 1 = back to the start address, registers and errors cleared
    input  wire        rst_cfg,     // 1 = all settings back to their defaults

    // Error report
    output reg         halted,      // 1 = stopped by ERROR or by an error without a handler
    output reg  [4:0]  err_code,    // last error (0 = none)

    // Program memory read port
    output wire [5:0]  pc_o,
    output wire [5:0]  fetch_o,     // address for the SRAM in this clock: its word comes in the next one
    input  wire        fetched,     // q_instr and q_ext are the word at the fetch_o of the last clock
    input  wire        mem_we,      // the host writes this program memory: what was fetched may be old
    input  wire [15:0] q_instr,

    // Pins
    input  wire [31:0] pins_in,     // current pin values (virtual pin numbers)
    input  wire [12:0] pins_chg,    // 1 = this input changed in this cycle: [7:0] pins 0-7, [12:8] pins 15-19
    output reg  [31:0] pin_mask,    // which pins this SM writes this cycle
    output reg  [31:0] pin_val,     // the values to write
    output reg  [31:0] dir_mask,    // which pin directions this SM writes
    output reg  [31:0] dir_val,     // the directions (1 = output)

    // Transmit queue (host -> SM)
    input  wire [15:0] txq_data,
    input  wire        txq_empty,
    input  wire        txq_full,
    output reg         txq_pop,

    // Receive queue (SM -> host)
    output reg  [15:0] rxq_data,
    input  wire        rxq_full,
    output reg         rxq_push,

    // IRQ flags (shared by all state machines)
    input  wire [1:0]  irq_flags,
    output reg  [1:0]  irq_set,
    output reg  [1:0]  irq_clr,

    // Registers for the host to read (command 0F)
    output wire [15:0] x_o,
    output wire [15:0] y_o,
    output wire [15:0] osr_o,
    output wire [15:0] isr_o,
    output wire [15:0] crc_o,
    output wire [15:0] cnt_o,       // {000, bits in ISR, 000, bits shifted out of OSR}
    output wire [1:0]  busy_o,      // {waiting or in a delay, the next word is the constant of an LDI}

    // Debugger (version 3)
    output wire        fresh,       // the instruction at PC has not started: nothing of it is done yet
    output wire        slot,        // an instruction would run in this clock
    input  wire        dbg_stop,    // ... but it must not
    input  wire        freeze,      // the clock of this state machine stands still (the other one is being debugged)

    // Upper half of the instruction and its guard (version 3.1). ext = 0: exactly as version 3
    //   ext = {guard 4, false mode 2, timeout 4, consume, restart, timer 2, count 2}
    input  wire [15:0] q_ext,
    output wire [3:0]  gid,         // guard row
    input  wire        g_pass,      // its result
    output wire [3:0]  tid,         // timeout preset
    input  wire [15:0] g_limit,     // its value, in ticks (0 counts as 65536)
    output wire        g_adm,       // the instruction starts now and wants its events
    output wire        g_use,       // consume bit of that instruction
    output wire        g_done,      // it is finished
    output wire        g_fail,      // it was given up (error, ERROR n, restart by the host)
    output reg         g_wait,      // waiting for a guard: the instruction at PC was not admitted yet
    output reg  [3:0]  tmr_restart, // one clock each, in the clock after completion
    output reg  [15:0] aux_o,       // auxiliary counter
    output reg         aux_wrap,    // it went over 65535 or under 0 (one clock)

    // The line unit, leased to the fabric (see pio_line.v)
    input  wire        ls_on,
    input  wire        ls_go_rx,
    input  wire        ls_go_tx,
    input  wire        ls_load,
    input  wire        ls_bit,
    input  wire        ls_take,
    input  wire        ls_crc_start,
    output wire        ls_ev,
    output wire        ls_rx_bit,
    output wire        ls_end,
    output wire        ls_err,
    output wire        ls_crc_ok,
    output wire        monitor_start, monitor_feed, monitor_bit,
    input  wire [15:0] sm_frac,
    output wire [15:0] ls_crc,
    output wire        ls_room,

    // Configuration write port (from the SPI host interface)
    input  wire        cfg_we,
    input  wire [3:0]  cfg_sel,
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

    localparam ERR_TIMEOUT = 5'd1;
    localparam ERR_CRC     = 5'd2;
    localparam ERR_STUFF   = 5'd3;
    localparam ERR_LOST    = 5'd4;
    localparam ERR_ARB     = 5'd5;     // sent a 1, read a 0: another sender won the bus
    localparam ERR_BIT     = 5'd6;     // sent a 0, read a 1
    localparam ERR_GUARD   = 5'd7;     // a guard stayed false for its whole time limit
    localparam ERR_COND    = 5'd8;     // a guard that had to be true was false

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
    reg [5:0]  wrap_bot;     // setting 3, bits 13:8
    reg [5:0]  wrap_top;     // setting 3, bits  5:0
    reg        long_jmp;     // setting 5, bit   0    (1 = JMP reaches all 64 words)
    reg        jmp_inv;      // setting 5, bit   1    (1 = JMP PIN jumps when the pin is LOW)
    reg        autopush;     // setting 5, bit   2    (1 = IN pushes by itself after push_thr bits)
    reg        err_en;       // setting 5, bit   3    (1 = errors jump to err_addr)
    reg [4:0]  push_thr;     // setting 5, bits  8:4  (1..16 bits, 0 = 16)
    reg        jmp_line;     // setting 5, bit   9    (1 = JMP PIN tests "end of line" instead of a pin)
    reg        crc_pins;     // setting 5, bit  10    (1 = IN PINS,1 and OUT PINS,1 also feed the CRC)
    reg [5:0]  err_addr;     // setting 6, bits  5:0
    reg [15:0] tlimit;       // setting 7: ticks a timed wait may take (0 = no limit)
    reg [12:0] watch;        // setting 8: watched pins, [7:0] pins 0-7, [12:8] pins 15-19
    reg [4:0]  side_pin;     // setting 15, bits  4:0
    reg        side_en;      // setting 15, bit   5    (1 = instruction bit 11 goes to side_pin)
    reg        side_dir;     // setting 15, bit   6    (1 = it sets the direction of the pin, not its level)
    reg        autopull;     // setting 15, bit   7    (1 = OUT fetches the next word by itself)
    reg [4:0]  pull_thr;     // setting 15, bits 12:8  (1..16 bits, 0 = 16)
                             // setting 4: write the PC (forced jump)

    // ------------------------------------------------------------------
    // Run-time registers
    // ------------------------------------------------------------------
    reg [5:0]  pc;
    reg [15:0] x, y;
    reg [15:0] osr, isr;
    reg [4:0]  osr_cnt;      // bits shifted out of OSR since the last PULL (16 = empty)
    reg [4:0]  delay_cnt;    // ticks left in the current delay
    reg [15:0] div_cnt;      // clock divider counter
    reg        irq_waiting;  // an "IRQ wait" instruction set its flag and now waits
    reg [4:0]  isr_cnt;      // bits shifted into ISR since the last PUSH (16 = full)
    reg [15:0] to_cnt;       // ticks spent in the current timed wait
    reg [12:0] pend;         // watched pins that changed and were not served yet
    reg [4:0]  ln_cnt;       // IN LINE / OUT LINE: bits done so far
    reg        ln_loaded;    // OUT LINE: the current bit was handed over, waiting for its bit event
    reg        imm;          // the word at PC is the constant of an LDI
    reg [1:0]  imm_dst;
    reg [5:0]  start_pc;     // the last address written with setting 4: where a reset restarts
    reg        waiting;      // the instruction at PC could not finish at the last tick

    // Instruction register. The SRAM word comes late in the clock, so it is kept here for one clock and runs in the next.
    // The word after it is fetched ahead: going on to the next address (or around the wrap) costs nothing. Every other
    // change of the PC throws that word away and costs one more clock, unless a tick or a delay leaves time for it.
    reg [31:0] ir;           // the word at PC
    reg        iv;           // ir is valid
    reg [5:0]  qa;           // address of the word that comes out of the SRAM in this clock
    wire [15:0] instr = ir[15:0];
    wire [15:0] ext   = ir[31:16];

    assign pc_o     = pc;

    // ------------------------------------------------------------------
    // Clock divider and the execute strobe
    // ------------------------------------------------------------------
    // Fractional clock enable. Register the next period's carry so the
    // accumulator is outside the instruction decode and SRAM fetch path.
    reg [15:0] phase;
    reg extra;
    wire [16:0] sum_frac = {1'b0, phase} + {1'b0, sm_frac};
    wire due = (clkdiv <= 1) || (div_cnt == clkdiv - 16'd1);
    wire tick = en && !freeze && (extra ? (div_cnt == (clkdiv == 0 ? 16'd1 : clkdiv)) : due);
    assign fresh = !waiting && !imm && !irq_waiting && !ln_loaded && (ln_cnt == 5'd0);
    wire tick_ok = tick && (iv || (delay_cnt != 5'd0));     // a tick without an instruction waits: the divider holds. A delay needs none
    assign slot  = tick_ok && (delay_cnt == 5'd0) && !halted;
    wire run  = slot && !dbg_stop;

    // Guard: asked once, before the instruction starts. !fresh = it was admitted at an earlier tick
    // (or this word is the constant of an LDI), so its guard no longer matters.
    wire exec    = run && (g_pass || !fresh);   // run the instruction at PC now
    wire g_false = run && fresh && !g_pass;
    wire [15:0] to_inc = to_cnt + 16'd1;
    wire g_skip  = (ext[11:10] == 2'b01);
    wire g_time  = (ext[11:10] == 2'b10);
    wire g_err   = (ext[11:10] == 2'b11) || (g_time && (to_inc == g_limit));
    assign gid   = ext[15:12];
    assign tid   = ext[9:6];
    assign g_use = ext[5];
    assign g_adm = exec && fresh && ext[5];

    // Extra actions {restart, timer, count}. An LDI keeps them until its constant lands.
    reg  [4:0] act_ldi;
    wire [4:0] act = imm ? act_ldi : ext[4:0];
    wire [16:0] aux_sum = {1'b0, aux_o} + {1'b0, {15{act[1]}}, 1'b1};     // +1, or -1 (no carry = it went under 0)

    // ------------------------------------------------------------------
    // Instruction fields
    // ------------------------------------------------------------------
    wire [2:0] op    = instr[15:13];
    wire       dly4  = instr[12] & ~(long_jmp & (instr[15:13] == 3'b000));
    wire [4:0] delay = imm     ? 5'd0 :
                       side_en ? {1'b0, dly4, instr[10:8]} : {dly4, instr[11:8]};
    wire [2:0] a_hi  = instr[7:5];
    wire [4:0] a_lo  = instr[4:0];

    // Bit count for IN and OUT: 0 or more than 16 means 16.
    wire [4:0]  nbits = ((a_lo == 5'd0) || (a_lo > 5'd16)) ? 5'd16 : a_lo;
    wire [15:0] nmask = (nbits == 5'd16) ? 16'hFFFF : ((16'h0001 << nbits) - 16'h0001);

    // Side-set: one pin, with its own small decoder
    wire        side_on   = exec && side_en && !imm;
    wire [31:0] side_mask = side_on ? (32'h0000_0001 << side_pin) : 32'd0;
    wire [31:0] side_val  = {32{instr[11]}};

    // Autopull: the word an OUT takes its bits from. Both choices come straight from registers,
    // so this adds nothing to the path through the instruction.
    wire [4:0]  pull_at  = (pull_thr == 5'd0) ? 5'd16 : pull_thr;
    wire        refill   = autopull && (osr_cnt >= pull_at);
    wire [15:0] osr_src  = refill ? txq_data : osr;
    wire [4:0]  osr_used = refill ? 5'd0 : osr_cnt;

    assign x_o    = x;
    assign y_o    = y;
    assign osr_o  = osr;
    assign isr_o  = isr;
    assign cnt_o  = {3'd0, isr_cnt, 3'd0, osr_cnt};
    assign busy_o = {(delay_cnt != 5'd0) || waiting || g_wait, imm};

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

    // Lowest watched pin with an unserved change
    reg [4:0]  ev_pin;
    reg [12:0] ev_bit;
    integer    e;
    always @(*) begin
        ev_pin = 5'd0;
        ev_bit = 13'd0;
        for (e = 12; e >= 0; e = e - 1) begin
            if (pend[e]) begin
                ev_pin = (e < 8) ? e[4:0] : e[4:0] + 5'd7;      // index 8..12 = pins 15..19
                ev_bit = 13'd1 << e;
            end
        end
    end

    // ------------------------------------------------------------------
    // Bit timer, line coder and CRC (settings 9..14)
    // ------------------------------------------------------------------
    wire        ln_ev, ln_bit, ln_end, ln_stuff, ln_lost, ln_bus, ln_sent, crc_ok;
    wire        ln_err  = ln_stuff || ln_lost || ln_bus;
    wire [4:0]  ln_code = ln_stuff ? ERR_STUFF : ln_lost ? ERR_LOST : ln_sent ? ERR_ARB : ERR_BIT;
    wire [15:0] crc;
    wire [31:0] ln_mask, ln_val;
    assign crc_o = crc;
    assign ls_rx_bit = ln_bit;
    assign ls_end    = ln_end;
    assign ls_crc    = crc;
    assign ls_crc_ok = crc_ok;
    reg         ev_forget;                 // CLEAR EVENTS
    reg         ln_take, go_rx, go_tx, tx_load, crc_start, crc_feed;
    reg         data_bit;                  // the bit moved by IN LINE / OUT LINE

    pio_line u_line (
        .clk       (clk),
        .rst_n     (rst_n),
        .clr_i      (rst_sm),
        .rst_cfg   (rst_cfg),
        .en_i       (en && !halted),
        .pins_in   (pins_in),
        .pin_mask  (ln_mask),
        .pin_val   (ln_val),
        .ev_take_i  (ln_take),
        .ev_forget_i(ev_forget),
        .go_rx_i    (go_rx),
        .go_tx_i    (go_tx),
        .tx_load_i  (tx_load),
        .tx_bit_i   (data_bit),
        .crc_start_i(crc_start),
        .crc_feed_i (crc_feed),
        .crc_bit_i  (data_bit),
        .monitor_start(monitor_start), .monitor_feed(monitor_feed), .monitor_bit(monitor_bit),
        .ev_o       (ln_ev),
        .rx_bit    (ln_bit),
        .line_end  (ln_end),
        .stuff_err_o(ln_stuff),
        .lost_err_o (ln_lost),
        .bus_err_o  (ln_bus),
        .bus_sent  (ln_sent),
        .crc       (crc),
        .crc_ok    (crc_ok),
        .ls_on       (ls_on),
        .ls_go_rx    (ls_go_rx),
        .ls_go_tx    (ls_go_tx),
        .ls_load     (ls_load),
        .ls_bit      (ls_bit),
        .ls_take     (ls_take),
        .ls_crc_start(ls_crc_start),
        .ls_ev       (ls_ev),
        .ls_err      (ls_err),
        .ls_room     (ls_room),
        .cfg_we    (cfg_we),
        .cfg_sel   (cfg_sel),
        .cfg_data  (cfg_data)
    );

    // Waits that may time out: argument bit 4 of PUSH, PULL and of every WAIT except WAIT GPIO
    wire timed = !imm && instr[4] && ((op == OP_PP) || ((op == OP_WAIT) && (a_hi[1:0] != 2'b00)));

    always @(posedge clk or negedge rst_n) begin
        if (!rst_n) begin
            phase <= 0;
            extra <= 0;
        end else if (!en || rst_sm || rst_cfg || (cfg_we && (cfg_sel == 4'd4))) begin
            phase <= sm_frac;
            extra <= 0;
        end else if (tick_ok) begin
            phase <= sum_frac[15:0];
            extra <= sum_frac[16];
        end
    end

    // Ticks of the instruction itself. While it waits for its guard, to_cnt counts the ticks of the guard.
    wire [15:0] to_own = g_wait ? 16'd1 : to_inc;       // with this tick

    // Default next PC: next address, or back to wrap_bot after wrap_top
    wire [5:0] pc_next_seq = (pc == wrap_top) ? wrap_bot : pc + 6'd1;

    // A guard that skips an instruction also skips the constant of an LDI
    wire       two_words = (op == OP_IRQ) && (a_hi == 3'b111);
    wire [5:0] pc_next_2 = (pc_next_seq == wrap_top) ? wrap_bot : pc_next_seq + 6'd1;

    // ------------------------------------------------------------------
    // Execute: work out every next value for the instruction at PC
    // ------------------------------------------------------------------
    reg        stall;                      // the instruction cannot finish this tick
    reg [5:0]  nx_pc;
    reg [15:0] nx_x, nx_y, nx_osr, nx_isr;
    reg [4:0]  nx_osr_cnt;
    reg        nx_irq_waiting;
    reg        cond;
    reg        jump;                       // the PC goes to nx_pc, not to the next address
    reg        wait_val;
    reg [15:0] data, src;
    reg [5:0]  cnt_sum;
    reg [5:0]  in_sum;
    reg [4:0]  mv_n;                       // bits moved by IN / OUT in this tick
    reg        step;                       // IN LINE / OUT LINE: one bit done, the instruction goes on
    reg        ln_stop;                    // IN LINE: end of the line state, nothing to shift
    reg [4:0]  nx_ln_cnt;
    reg        nx_loaded;
    reg        do_ldi;
    reg [4:0]  nx_isr_cnt;
    reg [12:0] ev_clr;                     // pin changes served or forgotten now
    reg        raise;                      // an error found by the hardware
    reg [4:0]  raise_code;
    reg        do_halt;                    // ERROR n
    reg        do_report;                  // ERROR n or REPORT n: store the code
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
        jump           = 1'b0;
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
        in_sum         = 6'd0;
        mv_n           = nbits;
        step           = 1'b0;
        ln_stop        = 1'b0;
        nx_ln_cnt      = 5'd0;
        nx_loaded      = 1'b0;
        do_ldi         = 1'b0;
        nx_isr_cnt     = isr_cnt;
        rxq_data       = isr;
        ev_clr         = 13'd0;
        ev_forget      = 1'b0;
        raise          = 1'b0;
        raise_code     = ERR_TIMEOUT;
        do_halt        = 1'b0;
        do_report      = 1'b0;
        ln_take        = 1'b0;
        go_rx          = 1'b0;
        go_tx          = 1'b0;
        tx_load        = 1'b0;
        crc_start      = 1'b0;
        crc_feed       = 1'b0;
        data_bit       = ln_bit;

        if (imm) begin
            case (imm_dst)                                  // this word is data, not an instruction
                2'd0:    nx_x = instr;
                2'd1:    nx_y = instr;
                2'd2: begin
                    nx_isr     = instr;
                    nx_isr_cnt = 5'd0;
                end
                default: begin
                    nx_osr     = instr;
                    nx_osr_cnt = 5'd0;
                end
            endcase
        end else case (op)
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
                    3'b110: cond = (jmp_line ? ln_end : pins_in[jmp_pin]) ^ jmp_inv;  // PIN
                    default: cond = (osr_cnt < (autopull ? pull_at : 5'd16));   // !OSRE
                endcase
                nx_pc = {long_jmp & instr[12], a_lo};
                jump  = cond;
            end

            // --------------------------------------------------------
            OP_WAIT: begin
                // bit 7 = polarity, bits 6:5 = source, bits 4:0 = index
                case (a_hi[1:0])
                    2'b00:   wait_val = pins_in[a_lo];      // GPIO (absolute pin)
                    2'b01:   wait_val = pins_rel[{1'b0, a_lo[3:0]}];  // PIN  (relative to in_base)
                    2'b10:   wait_val = irq_flags[a_lo[0]]; // IRQ flag
                    default: begin                          // events
                        case (a_lo[3:0])
                            4'd0: begin                     // CHANGE
                                wait_val = (|pend) ^ ~a_hi[2];
                                if (|pend) begin
                                    nx_x   = {pins_in[ev_pin], 10'd0, ev_pin};
                                    ev_clr = ev_bit;
                                end
                            end
                            4'd1: begin                     // BIT
                                wait_val = ln_ev ^ ~a_hi[2];
                                ln_take  = ln_ev;
                                if (ln_err) begin
                                    raise      = 1'b1;
                                    raise_code = ln_code;
                                end
                            end
                            4'd2: begin                     // CLEAR EVENTS
                                wait_val  = a_hi[2];
                                ev_forget = 1'b1;
                            end
                            default: wait_val = a_hi[2];    // reserved: never waits
                        endcase
                    end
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
                    3'b100: begin                           // LINE: one bit per event, nbits times
                        src  = {15'd0, ln_bit};
                        mv_n = 5'd1;
                        if (ln_err) begin
                            raise      = 1'b1;
                            raise_code = ln_code;
                            ln_stop    = 1'b1;
                        end else if (!ln_ev) begin
                            stall   = 1'b1;
                            ln_stop = 1'b1;
                        end else if (ln_end) begin
                            ln_take = 1'b1;
                            ln_stop = 1'b1;
                        end else begin
                            ln_take  = 1'b1;
                            crc_feed = 1'b1;
                            if (ln_cnt + 5'd1 != nbits) begin
                                step      = 1'b1;
                                nx_ln_cnt = ln_cnt + 5'd1;
                            end
                        end
                    end
                    3'b101:  src = {11'd0, rxq_full, txq_full, txq_empty, irq_flags};       // STATUS
                    3'b110:  src = isr;
                    3'b111:  src = osr;
                    default: src = 16'd0;                   // NULL and reserved
                endcase
                data = (a_hi == 3'b100) ? src : src & nmask;
                if (a_hi == 3'b000) begin
                    crc_feed = crc_pins;
                    data_bit = data[0];
                end
                if (ln_stop) begin
                    in_tmp = 32'd0;                         // no bit this time
                end else if (in_shr) begin                  // new bits enter at the top
                    in_tmp = {data, isr} >> mv_n;
                    nx_isr = in_tmp[15:0];
                end else begin                              // new bits enter at the bottom
                    nx_isr = (isr << mv_n) | data;
                end
                in_sum     = {1'b0, isr_cnt} + (ln_stop ? 6'd0 : {1'b0, mv_n});
                nx_isr_cnt = (in_sum > 6'd16) ? 5'd16 : in_sum[4:0];
                if (autopush && !ln_stop && (nx_isr_cnt >= ((push_thr == 5'd0) ? 5'd16 : push_thr))) begin
                    rxq_data = nx_isr;                      // the word with the new bits goes out at once
                    if (rxq_full) begin
                        stall   = 1'b1;                     // nothing is lost: the IN runs when there is room
                        step    = 1'b0;
                        ln_take = 1'b0;
                    end else begin
                        rxq_push   = 1'b1;
                        nx_isr     = 16'd0;
                        nx_isr_cnt = 5'd0;
                    end
                end
            end

            // --------------------------------------------------------
            OP_OUT: begin
                if (a_hi == 3'b111) mv_n = 5'd1;            // OUT LINE: bit by bit
                if (out_shr) begin
                    data   = osr_src & ((mv_n == 5'd1) ? 16'd1 : nmask);   // lowest bits go out first
                    nx_osr = osr_src >> mv_n;
                end else begin
                    data   = osr_src >> (5'd16 - mv_n);     // highest bits go out first
                    nx_osr = osr_src << mv_n;
                end
                cnt_sum    = {1'b0, osr_used} + {1'b0, mv_n};
                nx_osr_cnt = (cnt_sum > 6'd16) ? 5'd16 : cnt_sum[4:0];
                txq_pop    = refill && !txq_empty;
                if (refill && txq_empty && !((a_hi == 3'b111) && (ln_err || ln_loaded))) begin
                    stall = 1'b1;                           // autopull: nothing to send yet
                end else case (a_hi)
                    3'b000: begin                           // PINS
                        wr_pins = 1'b1;
                        wr_base = out_base;
                        wr_cnt  = nbits;
                        wr_data = data;
                        crc_feed = crc_pins;
                        data_bit = data[0];
                    end
                    3'b001: nx_x = data;
                    3'b010: nx_y = data;
                    3'b100: begin                           // PINDIRS
                        wr_dirs = 1'b1;
                        wr_base = out_base;
                        wr_cnt  = nbits;
                        wr_data = data;
                    end
                    3'b101: begin                           // PC
                        nx_pc = {long_jmp & data[5], data[4:0]};
                        jump  = 1'b1;
                    end
                    3'b110: begin                           // ISR
                        nx_isr     = data;
                        nx_isr_cnt = nbits;
                    end
                    3'b111: begin                           // LINE (v1: EXEC, not supported)
                        data_bit = data[0];
                        if (ln_err) begin
                            txq_pop    = 1'b0;
                            nx_osr     = osr;
                            nx_osr_cnt = osr_cnt;
                            raise      = 1'b1;
                            raise_code = ln_code;
                        end else if (!ln_loaded) begin      // hand the next bit over
                            tx_load   = 1'b1;
                            crc_feed  = 1'b1;
                            step      = 1'b1;
                            nx_ln_cnt = ln_cnt;
                            nx_loaded = 1'b1;
                        end else begin                      // wait until it is on the line
                            txq_pop    = 1'b0;
                            nx_osr     = osr;
                            nx_osr_cnt = osr_cnt;
                            if (!ln_ev) begin
                                stall = 1'b1;
                            end else begin
                                ln_take = 1'b1;
                                if (ln_cnt + 5'd1 != nbits) begin
                                    step      = 1'b1;
                                    nx_ln_cnt = ln_cnt + 5'd1;
                                end
                            end
                        end
                    end
                    default: ;                              // NULL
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
                        rxq_push   = 1'b1;
                        nx_isr     = 16'd0;
                        nx_isr_cnt = 5'd0;
                    end else if (a_hi[0]) begin             // block: wait for room
                        stall = 1'b1;
                    end else begin                          // noblock: data is lost
                        nx_isr     = 16'd0;
                        nx_isr_cnt = 5'd0;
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
                    3'b100:  src = crc;                     // CRC
                    3'b101:  src = {16{txq_empty}};         // STATUS: all 1s when TX queue empty
                    3'b110:  src = isr;
                    3'b111:  src = osr;
                    default: src = 16'd0;                   // NULL and reserved
                endcase
                case (instr[4:3])
                    2'b01:   data = ~src;                   // invert
                    2'b10:   data = rev16(src);             // bit reverse
                    2'b11:   data = ~rev16(src);            // both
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
                    3'b101: begin
                        nx_pc = {long_jmp & data[5], data[4:0]};
                        jump  = 1'b1;
                    end
                    3'b110: begin
                        nx_isr     = data;
                        nx_isr_cnt = 5'd0;
                    end
                    3'b111: begin
                        nx_osr     = data;
                        nx_osr_cnt = 5'd0;
                    end
                    default: ;                              // reserved, EXEC (not supported)
                endcase
            end

            // --------------------------------------------------------
            OP_IRQ: begin
                if (a_hi[2]) begin                          // ERROR, REPORT
                    case (a_hi[1:0])
                        2'b00: begin
                            do_halt   = 1'b1;
                            do_report = 1'b1;
                        end
                        2'b01:   do_report = 1'b1;
                        2'b10: begin                        // CRC and line operations
                            case (a_lo[1:0])
                                2'd0:    crc_start = 1'b1;
                                2'd1:    if (!crc_ok) begin
                                    raise      = 1'b1;
                                    raise_code = ERR_CRC;
                                end
                                2'd2:    go_rx = 1'b1;
                                default: go_tx = 1'b1;
                            endcase
                        end
                        default: do_ldi = 1'b1;
                    endcase
                end else if (a_hi[1]) begin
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
        // A timed wait that used up its ticks
        if (stall && timed && (tlimit != 16'd0) && (to_own == tlimit)) raise = 1'b1;

        if (stall) crc_feed = 1'b0;                         // the bit is counted when the instruction finishes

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
            ev_clr    = 13'd0;
            ev_forget = 1'b0;
            ln_take   = 1'b0;
            go_rx     = 1'b0;
            go_tx     = 1'b0;
            tx_load   = 1'b0;
            crc_start = 1'b0;
            crc_feed  = 1'b0;
        end

        // The transmitter drives its pins by itself. An instruction that writes the same pin wins.
        pin_val  = (pin_val & pin_mask) | (ln_val & ~pin_mask);
        pin_mask = pin_mask | ln_mask;

        // Side-set comes last and wins
        if (side_dir) begin
            dir_val  = (dir_val & ~side_mask) | (side_val & side_mask);
            dir_mask = dir_mask | side_mask;
        end else begin
            pin_val  = (pin_val & ~side_mask) | (side_val & side_mask);
            pin_mask = pin_mask | side_mask;
        end
    end

    // ------------------------------------------------------------------
    // The end of an instruction (version 3.1)
    // ------------------------------------------------------------------
    // ERROR n counts as giving up, like an error found by the hardware
    wire restart_pc = rst_sm || rst_cfg || (cfg_we && (cfg_sel == 4'd4));     // the host interrupts it
    assign g_fail   = restart_pc || (exec && (raise || do_halt));
    assign g_done   = exec && !stall && !step && !raise && !do_halt && !do_ldi && !restart_pc;

    // ------------------------------------------------------------------
    // The next PC, in the same order of priority as the clocked block below (later lines win), and the fetch
    //   adv: on to the next address   go: to pc_go   neither: stay
    // ------------------------------------------------------------------
    reg       adv, go;
    reg [5:0] pc_go;
    always @(*) begin
        adv   = 1'b0;
        go    = 1'b0;
        pc_go = nx_pc;
        if (tick_ok && delay_cnt != 5'd0) begin
        end else if (g_false) begin
            if (g_skip) begin                               // a skipped LDI takes its constant with it
                adv   = !two_words;
                go    = two_words;
                pc_go = pc_next_2;
            end
            if (g_err && err_en) begin
                adv   = 1'b0;
                go    = 1'b1;
                pc_go = err_addr;
            end
        end else if (exec) begin
            if (raise) begin
                go    = err_en;
                pc_go = err_addr;
            end else if (!step && !stall && !do_halt) begin // after ERROR the PC shows where it stopped
                adv = !jump;
                go  = jump;
            end
        end
        if (cfg_we && (cfg_sel == 4'd4)) begin
            go    = 1'b1;
            pc_go = cfg_data[5:0];
        end
        if (rst_sm) begin
            go    = 1'b1;
            pc_go = start_pc;
        end
        if (rst_cfg) begin
            go    = 1'b1;
            pc_go = 6'd0;
        end
    end

    wire q0 = fetched && (qa == pc);                        // the SRAM gives the word at PC
    wire q1 = fetched && (qa == pc_next_seq);               // ... the one after it
    assign fetch_o = go  ? pc_go :
                     adv ? (q1 ? pc_next_2 : pc_next_seq) :
                           ((iv || q0) ? pc_next_seq : pc);

    always @(posedge clk or negedge rst_n) begin
        if (!rst_n) begin
            ir <= 32'd0;
            iv <= 1'b0;
            qa <= 6'd0;
        end else begin
            qa <= fetch_o;
            if (fetched && (adv || !iv)) ir <= {q_ext, q_instr};
            iv <= (go || mem_we) ? 1'b0 : adv ? q1 : (iv || q0);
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
            wrap_bot    <= 6'd0;
            wrap_top    <= 6'd31;
            long_jmp    <= 1'b0;
            pc          <= 6'd0;
            x           <= 16'd0;
            y           <= 16'd0;
            osr         <= 16'd0;
            isr         <= 16'd0;
            osr_cnt     <= 5'd16;
            delay_cnt   <= 5'd0;
            div_cnt     <= 16'd0;
            irq_waiting <= 1'b0;
            jmp_inv     <= 1'b0;
            autopush    <= 1'b0;
            err_en      <= 1'b0;
            ln_cnt      <= 5'd0;
            ln_loaded   <= 1'b0;
            imm         <= 1'b0;
            imm_dst     <= 2'd0;
            jmp_line    <= 1'b0;
            crc_pins    <= 1'b0;
            push_thr    <= 5'd0;
            err_addr    <= 6'd0;
            tlimit      <= 16'd0;
            watch       <= 13'd0;
            isr_cnt     <= 5'd0;
            to_cnt      <= 16'd0;
            pend        <= 13'd0;
            start_pc    <= 6'd0;
            halted      <= 1'b0;
            err_code    <= 5'd0;
            waiting     <= 1'b0;
            g_wait      <= 1'b0;
            tmr_restart <= 4'd0;
            aux_o       <= 16'd0;
            aux_wrap    <= 1'b0;
            act_ldi     <= 5'd0;
            side_pin    <= 5'd0;
            side_en     <= 1'b0;
            side_dir    <= 1'b0;
            autopull    <= 1'b0;
            pull_thr    <= 5'd0;
        end else begin
            pc <= go ? pc_go : adv ? pc_next_seq : pc;
            // Extra actions, once, when the instruction is finished
            tmr_restart <= 4'd0;
            aux_wrap    <= 1'b0;
            if (exec && do_ldi) act_ldi <= ext[4:0];
            if (g_done) begin
                if (act[4]) tmr_restart[act[3:2]] <= 1'b1;
                if (act[1:0] != 2'b00) aux_o <= (act[1:0] == 2'b11) ? 16'd0 : aux_sum[15:0];
                aux_wrap <= (act[1] ^ act[0]) && (aux_sum[16] ^ act[1]);
            end

            // Clock divider
            if (!en || tick_ok)         div_cnt <= 16'd0;
            else if (!freeze && !tick) div_cnt <= div_cnt + 16'd1;

            // Delay countdown, or run the instruction
            if (tick_ok && delay_cnt != 5'd0) begin
                delay_cnt <= delay_cnt - 5'd1;
            end else if (g_false) begin                     // the guard does not let it start
                g_wait <= !g_skip && !g_err;
                to_cnt <= (g_time && !g_err) ? to_inc : 16'd0;
                if (g_err) begin
                    err_code <= g_time ? ERR_GUARD : ERR_COND;
                    if (!err_en) halted <= 1'b1;
                end
            end else if (exec) begin
                g_wait      <= 1'b0;
                irq_waiting <= nx_irq_waiting;
                waiting     <= stall && !raise;
                to_cnt      <= (stall && timed && !raise) ? to_own : 16'd0;
                if (do_report) err_code <= a_lo;
                if (do_halt)   halted   <= 1'b1;
                if (raise) begin                            // the instruction does not finish
                    err_code    <= raise_code;
                    irq_waiting <= 1'b0;
                    ln_cnt      <= 5'd0;
                    ln_loaded   <= 1'b0;
                    if (!err_en) halted <= 1'b1;
                end else if (step) begin                    // IN LINE / OUT LINE: one bit done, stay here
                    osr       <= nx_osr;
                    isr       <= nx_isr;
                    isr_cnt   <= nx_isr_cnt;
                    osr_cnt   <= nx_osr_cnt;
                    ln_cnt    <= nx_ln_cnt;
                    ln_loaded <= nx_loaded;
                end else if (!stall) begin
                    ln_cnt    <= 5'd0;
                    ln_loaded <= 1'b0;
                    imm       <= do_ldi;
                    imm_dst   <= a_lo[1:0];
                    x         <= nx_x;
                    y         <= nx_y;
                    osr       <= nx_osr;
                    isr       <= nx_isr;
                    isr_cnt   <= nx_isr_cnt;
                    osr_cnt   <= nx_osr_cnt;
                    delay_cnt <= delay;
                end
            end

            // Host configuration writes (they win over execution)
            // Pin changes are collected while the state machine runs, also when it is busy elsewhere
            if (!en || ev_forget) pend <= 13'd0;
            else                  pend <= (pend & ~ev_clr) | (pins_chg & watch);

            if (cfg_we) begin
                case (cfg_sel)
                    4'd0: clkdiv <= cfg_data;
                    4'd1: begin
                        out_base <= cfg_data[4:0];
                        set_base <= cfg_data[9:5];
                        in_base  <= cfg_data[14:10];
                    end
                    4'd2: begin
                        set_count <= (cfg_data[2:0] > 3'd5) ? 3'd5 : cfg_data[2:0];
                        jmp_pin   <= cfg_data[7:3];
                        out_shr   <= cfg_data[8];
                        in_shr    <= cfg_data[9];
                        out_count <= cfg_data[14:10];
                    end
                    4'd3: begin
                        wrap_bot <= cfg_data[13:8];
                        wrap_top <= cfg_data[5:0];
                    end
                    4'd5: begin
                        long_jmp <= cfg_data[0];
                        jmp_inv  <= cfg_data[1];
                        autopush <= cfg_data[2];
                        err_en   <= cfg_data[3];
                        push_thr <= cfg_data[8:4];
                        jmp_line <= cfg_data[9];
                        crc_pins <= cfg_data[10];
                    end
                    4'd6: err_addr <= cfg_data[5:0];
                    4'd7: tlimit   <= cfg_data;
                    4'd15: begin
                        side_pin <= cfg_data[4:0];
                        side_en  <= cfg_data[5];
                        side_dir <= cfg_data[6];
                        autopull <= cfg_data[7];
                        pull_thr <= cfg_data[12:8];
                    end
                    4'd8: begin
                        watch <= cfg_data[12:0];
                        pend  <= 13'd0;
                    end
                    4'd4: begin
                        start_pc    <= cfg_data[5:0];
                        delay_cnt   <= 5'd0;
                        div_cnt     <= 16'd0;
                        irq_waiting <= 1'b0;
                        to_cnt      <= 16'd0;
                        ln_cnt      <= 5'd0;
                        ln_loaded   <= 1'b0;
                        imm         <= 1'b0;
                        waiting     <= 1'b0;
                        g_wait      <= 1'b0;
                        halted      <= 1'b0;                // a new start address also restarts after an error
                        err_code    <= 5'd0;
                    end
                    default: ;
                endcase
            end

            // Host command 09: start this state machine again. The program stays loaded.
            if (rst_sm) begin
                x           <= 16'd0;
                y           <= 16'd0;
                osr         <= 16'd0;
                isr         <= 16'd0;
                osr_cnt     <= 5'd16;
                isr_cnt     <= 5'd0;
                delay_cnt   <= 5'd0;
                div_cnt     <= 16'd0;
                irq_waiting <= 1'b0;
                to_cnt      <= 16'd0;
                pend        <= 13'd0;
                ln_cnt      <= 5'd0;
                ln_loaded   <= 1'b0;
                imm         <= 1'b0;
                waiting     <= 1'b0;
                g_wait      <= 1'b0;
                aux_o       <= 16'd0;
                halted      <= 1'b0;
                err_code    <= 5'd0;
            end
            if (rst_cfg) begin
                clkdiv    <= 16'd1;
                out_base  <= 5'd0;
                set_base  <= 5'd0;
                in_base   <= 5'd0;
                set_count <= 3'd1;
                jmp_pin   <= 5'd0;
                out_shr   <= 1'b1;
                in_shr    <= 1'b1;
                out_count <= 5'd1;
                wrap_bot  <= 6'd0;
                wrap_top  <= 6'd31;
                long_jmp  <= 1'b0;
                jmp_inv   <= 1'b0;
                autopush  <= 1'b0;
                err_en    <= 1'b0;
                jmp_line  <= 1'b0;
                crc_pins  <= 1'b0;
                push_thr  <= 5'd0;
                err_addr  <= 6'd0;
                tlimit    <= 16'd0;
                watch     <= 13'd0;
                side_pin  <= 5'd0;
                side_en   <= 1'b0;
                side_dir  <= 1'b0;
                autopull  <= 1'b0;
                pull_thr  <= 5'd0;
                start_pc  <= 6'd0;
            end
        end
    end

endmodule
