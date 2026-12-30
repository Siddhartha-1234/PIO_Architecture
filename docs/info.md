<!---
This file is used to generate your project datasheet. Please fill in the information below and delete any unused
sections.
-->

## How it works

A small programmable I/O engine, in the style of the RP2040 PIO. A new program gives a new protocol. The silicon does not
change.

- Two state machines (SM0, SM1), each with its own 64 x 16-bit program memory, clock divider, registers X, Y, OSR and ISR,
  and an 8-word transmit queue and receive queue.
- One instruction per tick: JMP, WAIT, IN, OUT, PUSH/PULL, MOV, IRQ, SET, each with a delay of 0 to 31 ticks.
- A line unit in each state machine: a bit timer that follows the sender's clock, NRZI, bit stuffing (USB and CAN rules) and
  a CRC of 1 to 16 bits. Every number in it is a setting. The unit knows no protocol.
- Side-set (every instruction can also drive one pin) and autopull / autopush, so an SPI controller is two instructions.
- Waits with a time limit, error codes, an error address, and a wait for a change on any of 13 input pins.
- Version 3: two timers, two shifters, four logic tables, two match units, a deadline, input filters, edge capture, a queue route and a
  debugger. They move data between pins and queues without a program, or together with one. All off after a reset. See `docs/v3.md`.
- Version 3.1: program words with a guard (wait for a combination of events, with a time limit), two event counters, compare with numbers,
  replay of a queue, HDLC stuffing and a four-wire host link. All off after a reset. The sources have more blocks that do not fit on this chip.
  See `docs/v31.md`.
- The shared 60 MHz experiment adds fractional PIO timing and a single programmable CRC monitor. Each of the
  64 addresses in each machine now has a 16-bit guard extension. The Manchester transmitter can send a
  programmable prefix, FIFO data, optional zero fill and a 1–32 bit CRC. Ethernet is one digital transmit
  example. This design has no dedicated Ethernet receiver or link maintenance. See `docs/shared.md`.
- The compiler's target for this chip is `shared60` (`docs/v3c.md`). Bit times in this text that are given for 48 MHz are 1.25 times as fast here.
- Program memory: one IHP SRAM (64 x 16) for each state machine. Two rules follow from it:
  - Load a program before you start the state machine. The SRAM holds random values after power-up, so a state machine executes nothing until its memory was written. A subsequent partial reload leaves unwritten slots executing JMP 0. Raw SPI readback can still show the retained lower words.
  - The next address and the wrap cost nothing. Every other change of the program address (taken jump, computed jump, error handler, skipped `LDI`) costs
    one more clock at full speed. A clock divider of 2 or more, or a delay on the jump, hides it.
- 20 protocol pins: pins 0-7 on `uio` (in or out), pins 8-14 on `uo[0..6]`, pins 15-19 on `ui[3..7]`.

The host (for example an RP2350) loads programs and settings over SPI (mode 0) on `ui[0..2]` and `uo[7]`. Clock: 60 MHz.

## How to test

SPI commands (first byte after CS_n falls):

| Bytes | Effect |
|---|---|
| `01 addr hi lo` | Write instruction `hi lo`. Address bits 5:0 = word, bits 7:6 = 00 both state machines, 01 SM0, 10 SM1 |
| `02 sm sel hi lo` | Write setting `sel` of state machine `sm` (table below) |
| `03 mask` | Run (1) or stop (0) each state machine |
| `04 sm hi lo` | Push a word into the transmit queue of `sm` |
| `05 sm 00 00` | Read a word from the receive queue of `sm` (answer on the last two bytes) |
| `06 00` | Status: SM0 TX full, SM0 RX has data, SM1 TX full, SM1 RX has data, IRQ 0, IRQ 1, SM0 error, SM1 error (bits 0-7) |
| `07 mask` | Clear IRQ flags |
| `08 sm 00 00` | Error report: {stopped, error, 0, code[4:0]}, then the program address |
| `09 mask` | Reset: bits 0-1 = state machines, 2-3 = only their queues, 5 = also their settings, 6 = IRQ flags, 7 = release all pins |
| `0A 00` | Version (32 hex) |
| `0B sm 00 ...` | Fast read: status, hi, lo, status, hi, lo, ... for as long as CS_n stays low |
| `0C sm hi lo hi lo ...` | Fast write to the transmit queue. Every answer byte = free places. A word was taken if the answer on its `lo` byte is not 0. After the first refused word, send the rest again in a new transaction |
| `0D addr hi lo hi lo ...` | Fast write of program memory, address as in `01`, counts up |
| `0E addr 00 00 ...` | Read program memory, address as in `01` (00 = SM0), counts up. Stop that state machine first: while it runs, every answer is 00 |
| `0F sm 00 00 ...` | Read registers: {stopped, waiting, constant next, running, 0, error[4:0], address[5:0]}, X, Y, ISR, OSR, {ISR bits, OSR bits}, {TX words, RX words}, CRC, pins 15-0, pins 19-16 |
| `10` to `16` | Version 3: capability table, settings, IRQ set, commit and arm, debugger, event flags. See `docs/v3.md` |
| `17 addr b3 b2 b1 b0 ...` | Write program words with their guards, address as in `01`, counts up |
| `18 addr 00 ...` | Read program words with their guards (stopped machines only) |
| `1C sm`, `1D sm` | Write or read a queue with four data wires. See `docs/v31.md` |

Settings:

| No. | Content |
|---|---|
| 0 | Clock divider |
| 1 | Pin bases: OUT (4:0), SET (9:5), IN (14:10) |
| 2 | SET pin count (2:0), JMP pin (7:3), OUT shifts right (8), IN shifts right (9), MOV pin count (14:10) |
| 3, 4 | Wrap: bottom (13:8), top (5:0). Start address |
| 5 | Long jumps (0), JMP PIN on low (1), autopush (2), errors jump to the error address (3), autopush bits (8:4), JMP PIN tests "end of line" (9), CRC follows IN/OUT PINS,1 (10) |
| 6, 7, 8 | Error address. Time limit in ticks. Watched pins |
| 9, 10 | Bit timer: clocks per bit, sample point |
| 11 | Line: pin (4:0), resync (5), only on falling edges (6), NRZI (7), stuffing (9:8: 1 USB, 2 CAN, 3 HDLC), differential pair (10), compare sent bits with the line at the sample point (11), transmit pin + 1 (15:12, 0 = the line pin) |
| 12, 13, 14 | CRC polynomial, start value, residue, aligned to bit 15 |
| 15 | Side-set pin (4:0), on (5), drives the direction (6). Autopull (7), its threshold in bits (12:8, 0 = 16) |

Error codes from the hardware: 1 time limit, 2 CRC, 3 stuffing, 4 bit lost, 5 sent 1 but the line was 0 (lost arbitration),
6 sent 0 but the line was 1, 7 a guard stayed false for its whole time limit, 8 a guard that had to be true was false. With side-set on, instruction bit 11 is the pin value and delays are 0 to 15 ticks (0 to 7 for a JMP
in long-jump mode).

The instruction encoder `test/pio_asm.py` lists every instruction.

Example: UART transmit on `uo[0]` at 115,385 baud (60 MHz clock):

1. Load `E001 80A0 E027 E700 6001 0644 E701` at addresses 0-6 (`01 00 E0 01`, `01 01 80 A0`, ...).
2. `02 00 00 00 41` (divider 65), `02 00 01 01 08` (OUT and SET base = pin 8), `02 00 03 01 06` (wrap 1..6).
3. `03 01` (run SM0), then `04 00 00 41`. The chip sends "A".

Example without a program: SPI at 1 MHz, mode 0, MOSI `uo[0]`, SCK `uo[1]`, CS `uo[2]`, MISO `ui[3]` (`examples/spi_a5.v3`):

1. `11 01 00 00 01`, `11 01 01 00 18`, `11 01 02 00 10`, `11 01 03 00 09`, `11 01 04 00 0A`, `11 01 05 00 18`, `11 01 06 00 18`, `11 01 07 00 01`,
   `11 01 08 00 00` (timer 0), `11 02 00 00 01`, `11 02 01 00 08`, `11 02 02 00 08`, `11 02 03 00 00`, `11 02 04 00 01`, `11 02 05 00 00` (transmit),
   `11 02 10 00 02`, `11 02 11 00 08`, `11 02 12 00 0F`, `11 02 13 00 00`, `11 02 14 00 01`, `11 02 15 00 00` (receive), `11 00 00 00 01` (enable).
2. `14 01` (commit), `0C 01 00 A5` (the byte to send), `14 02` (arm). The chip sends A5.
3. `05 01 00 00` reads the byte that came back.

## External hardware

An SPI host (RP2350 or any microcontroller). Keep SCK at or below clk/8 (7.5 MHz).
