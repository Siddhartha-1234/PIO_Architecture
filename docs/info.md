<!---
This file is used to generate your project datasheet. Please fill in the information below and delete any unused
sections.
-->

## How it works

A small programmable I/O engine, in the style of the RP2040 PIO.

- A 32 x 16-bit program memory, shared by two state machines.
- Each state machine runs one instruction per tick: JMP, WAIT, IN, OUT, PUSH, PULL, MOV, IRQ, SET.
  Each instruction can add a delay of 0 to 31 ticks.
- Each state machine has a clock divider, registers X, Y, OSR and ISR, and a 4-word transmit queue and
  receive queue.
- 20 protocol pins: pins 0-7 on `uio` (in or out), pins 8-14 on `uo[0..6]`, pins 15-19 on `ui[3..7]`.

The host (for example an RP2350) loads the program and settings over SPI (mode 0) on `ui[0..2]` and `uo[7]`.
A new program gives a new protocol. The silicon does not change.

## How to test

SPI commands (first byte after CS_n falls):

| Bytes | Effect |
|---|---|
| `01 addr hi lo` | Write instruction `hi lo` to address `addr` |
| `02 sm sel hi lo` | Write setting `sel` of state machine `sm` (0 divider, 1 pin bases, 2 exec control, 3 wrap, 4 PC) |
| `03 mask` | Run (1) or stop (0) each state machine |
| `04 sm hi lo` | Push a word into the transmit queue of `sm` |
| `05 sm 00 00` | Read a word from the receive queue of `sm` (answer on the last two bytes) |
| `06 00` | Read the status byte (answer on the second byte) |
| `07 mask` | Clear IRQ flags |

Example: UART transmit on `uo[0]` at 115,741 baud (50 MHz clock):

1. Load `E001 80A0 E027 E700 6001 0644 E701` at addresses 0-6 (`01 00 E0 01`, `01 01 80 A0`, ...).
2. `02 00 00 00 36` (divider 54), `02 00 01 01 08` (OUT and SET base = pin 8), `02 00 03 01 06` (wrap 1..6).
3. `03 01` (run SM0), then `04 00 00 41`. The chip sends "A".

## External hardware

An SPI host (RP2350 or any microcontroller). Keep SCK at or below clk/8.
