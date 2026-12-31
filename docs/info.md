<!---
This file is used to generate your project datasheet. Please fill in the information below and delete any unused
sections.
-->

## How it works

A programmable engine for serial protocols, in the style of the RP2040 PIO. A new program gives a new protocol. The silicon does not change, and it
has no UART, SPI or I2C block.

- Two state machines (SM0, SM1), each with 64 program words, a clock divider with a fraction, registers X, Y, OSR and ISR, and an 8-word transmit queue
  and receive queue.
- One instruction per tick: JMP, WAIT, IN, OUT, PUSH/PULL, MOV, IRQ, SET, each with a delay of 0 to 31 ticks (`docs/isa.md`).
- Every instruction can have a guard: it starts only when a chosen combination of events is true, with a time limit, and it can use the events up. The
  events come from pin edges, timers, queues, counters, compare units and the packet sender.
- A line unit in each state machine: a bit timer that follows the sender's clock, NRZI, bit stuffing (USB, CAN and HDLC rules) and
  a CRC of 1 to 16 bits. Every number in it is a setting. The unit knows no protocol.
- Side-set (an instruction can also drive one more pin) and autopull / autopush, so an SPI controller is two instructions.
- Waits with a time limit, error codes, an error address, and a wait for a change on any of 13 input pins.
- Blocks that work without a program, or together with one: two timers, two shifters, four logic tables, two match units, a deadline, two event counters,
  input filters, edge capture, a queue route from one state machine to the other, and a debugger (`docs/v3.md`, `docs/v31.md`).
- A packet sender: a prefix of your choice, data from a queue, zeros up to a length and a CRC of 1 to 32 bits, Manchester coded on one or two pins. An Ethernet frame at
  10 Mbit/s is one set of numbers for it (`docs/shared.md`). A program can receive Ethernet frames (`examples/ethernet_receive.v3`). The chip sends no link pulses and no pulse at the end of a frame.
- After a reset all of this is off, except the plain state machines.
- Program memory: four IHP SRAMs of 64 x 16 bits, two for each state machine (instructions, guards). Two rules follow from it:
  - Load a program before you start the state machine. The SRAM holds random values after power-up, so a state machine executes nothing until its memory was written.
    If you load only a part, the words that were never written run as JMP 0.
  - The next address and the wrap cost nothing. Every other change of the program address (taken jump, computed jump, error handler, skipped `LDI`) costs
    one more clock at full speed. A clock divider of 2 or more, or a delay on the jump, hides it.
- 20 protocol pins: pins 0-7 on `uio` (in or out), pins 8-14 on `uo[0..6]`, pins 15-19 on `ui[3..7]`.

The host (for example the RP2350 of the demo board) loads programs and settings over SPI (mode 0) on `ui[0..2]` and `uo[7]`. Clock: 60 MHz. The chip loses its program when it is
switched off or another project is selected: load it again after that.

Programs are written as text and compiled on a PC: `docs/v3c.md`, with examples in `examples/`.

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
| `10` to `16` | Capability table, settings of the other blocks, IRQ set, commit and arm, debugger, event flags. See `docs/v3.md` |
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

Error codes and instructions are explained in `docs/isa.md`.

`test/test_datasheet.py` sends the bytes of the two examples below to the chip in simulation, exactly as they are printed here.

### Example 1: UART transmit on `uo[0]`, 115,385 baud

1. Reset everything: `09 E3`
2. Load seven words into SM0: `0D 40 E0 01 80 A0 E0 27 E7 00 60 01 06 44 E7 01`
3. Clock divider 65, so that 8 ticks are one bit: `02 00 00 00 41`
4. Pin 8 (`uo[0]`) for OUT and SET: `02 00 01 01 08`
5. Repeat words 1 to 6: `02 00 03 01 06`
6. Run SM0: `03 01`
7. Send a byte: `04 00 00 41`. The chip sends "A".

The program, one word per line: `set pins 1`, `pull`, `set x 7`, `set pins 0 [7]` (start bit), `out pins 1`, `jmp x-- 4 [6]` (8 data bits), `set pins 1 [7]` (stop bit).

### Example 2: SPI at 1 MHz without a program

Mode 0, 8 bits, MOSI `uo[0]`, SCK `uo[1]`, CS `uo[2]`, MISO `ui[3]`. The text for the compiler is `examples/spi_a5.v3`.

1. Reset everything: `09 E3`
2. Timer 0 makes SCK (half period 30 clocks, 16 edges) and CS: `11 01 00 00 01`, `11 01 01 00 1E`, `11 01 02 00 10`, `11 01 03 00 09`, `11 01 04 00 0A`, `11 01 05 00 1E`,
   `11 01 06 00 1E`, `11 01 07 00 01`, `11 01 08 00 00`
3. Shifter 0 sends 8 bits from queue TX1: `11 02 00 00 01`, `11 02 01 00 08`, `11 02 02 00 08`, `11 02 03 00 00`, `11 02 04 00 01`, `11 02 05 00 00`
4. Shifter 1 receives 8 bits into queue RX1: `11 02 10 00 02`, `11 02 11 00 08`, `11 02 12 00 0F`, `11 02 13 00 00`, `11 02 14 00 01`, `11 02 15 00 00`
5. Switch on, check the settings (commit): `11 00 00 00 01`, `14 01`
6. The byte to send, start (arm): `0C 01 00 A5`, `14 02`. The chip sends A5.
7. Read the byte that came back: `05 01 00 00`

## External hardware

- An SPI host (the RP2350 of the demo board or any microcontroller). Keep SCK at or below clk/8 (7.5 MHz), and high and low for at least 4 clocks (67 ns) each. With a
  shorter high time the chip returns zeros when it reads back a program.
- 3.3 V signals only.
- Pull-up resistors for open-drain buses (I2C, 1-Wire, PS/2, DHT22, SHT1x): 4.7 kOhm to 3.3 V on each line. The chip has none.
- A transceiver where the bus is not a 3.3 V logic signal: CAN (3.3 V CAN transceiver), RS-232, RS-485, DALI, encoders with RS-422.
- Ethernet: the two outputs are logic signals. Never connect them to a network cable or port. A line driver and a transformer are needed, and we have not built one.
