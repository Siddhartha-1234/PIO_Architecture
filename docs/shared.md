# Guards, clock fraction and the packet sender

The registers behind the statements `guard`, `packet` and `baud=` of the [compiler](v3c.md). The instruction itself is in [isa.md](isa.md).

## Instructions

Each machine has 64 addresses. Each now accepts either a 16-bit instruction or a 32-bit word containing the same instruction plus the 16-bit guard extension. A narrow write clears the guard. Use SPI 0x17 and 0x18 to write and read 32-bit words, high byte first, while stopped. The guard halves are in a second 64 × 16 SRAM per machine (block RAM on the FPGA). A guard that was not written since the reset reads as 0.

| Bits | Field |
|---|---|
| 31–28 | Guard row 0–7. Row 0 always passes. |
| 27–26 | False action, stall / skip / timeout / fault |
| 25–22 | Timeout preset index. The compact profile has four. |
| 21 | Consume sticky events |
| 20, 19–18 | Timer restart enable and timer index |
| 17–16 | Counter operation |
| 15–13, 12–8, 7–0 | Base opcode, delay or side-set field, arguments |

The encoding is the same as in [version 3.1](v31.md). A zero mask always passes. Configure a selector, value and mask for a real wait. The board test requires event 20 (IRQ 0) in guard row 1 and executes slot 63 on both machines. The RTL test also uses a sticky external edge.

## Clock divider

`baud=`, `tick=` and `tick_rate=` use the fraction when the period is not a whole number of clocks. The average rate is then exact to 1/65536 clock, and single ticks differ by one clock. A program with `clkdiv=` or a whole number of clocks has no fraction, and the loader clears the one of the program before.

## Compile a guarded program

Run the following in the repository root on Linux.

```bash
PYTHONPATH=tools python -m v3c examples/shared60_guard.v3 -o captures/guard
```

In [the example](../examples/shared60_guard.v3), `guard 1 event=20 level=1` selects host IRQ0. The instruction `set pins 1 guard=1` compiles to 0x1000E001. Its low half drives the selected pin high. Its upper half stalls until row 1 passes. Send SPI bytes `13 01` to release it. A guard suffix comes after any delay or side-set. Rows 1–7 each select one event in this shorthand. The lower-level register interface also supports multi-bit masks, sticky inputs and false actions.

A program containing a guard uses 8 hex digits per word. The loader writes and verifies at most 15 wide words per transaction, within the ESP32 bridge limit. Plain programs still use 31 narrow words per transaction. The compiled target is for 60 MHz. For the 40 MHz image use the board script, which generates its own SPI commands.

## Profile and registers

Probe first. SPI 0x0A returns 0x32 for compatibility. Read capability words using 0x10. Word 9 is 60000 kHz, 0x11 is 0x0EE5 (bit 11 set and bit 8 clear), and 0x14 is 64. Use target `shared60` and the included loader. The previous Ethernet page 0x0E00 is absent.

SPI 0x11 writes a register, 0x12 reads it. Stop, abort, clear, configure, preload the FIFO, commit, check 0x8001 and arm. Each arm sends one packet. See [image generation](../test/packet_image.py) and [complete transactions](../fpga/tools/board.py).

| Register | Function |
|---|---|
| 0x1000–01 | Fraction per machine. Average period in clocks equals max(1, integer) + fraction / 65536. |
| 0x1002 | 0x000D selects Manchester TX as CRC input. Sources 0, 1 and 2 remain PIO0, PIO1 and external data/clock. |
| 0x1005 | Protected length in bits including zero fill, excluding prefix and trailer. Range 1–65535. |
| 0x1006–09 | Polynomial then seed, low half first, left aligned in 32 bits. The leading polynomial bit is implicit. |
| 0x100C–0F | CRC low/high, status and count. TX status 3 means done and synchronized. The receiver must independently check the transmitted CRC. |
| 0x0D00–03 | 0x001B selects TX, LSB first, rising midpoint for 1. Set half period, format 15 and primary pin. |
| 0x0D04 | Busy bit 9, error bit 8, rolling count in bits 7–0. Read 0x100F for full protected length. |
| 0x0D05 | Bit 15 packet mode, 14 second output, 13 invert trailer, 12–8 second pin, 7–5 prefix word count (0–4), 4–0 trailer width minus one. |
| 0x0D06 | FIFO words before zero fill, 1 through ceil(protected bits / 16). |
| 0x0D07–0A | Up to four prefix words, sent low bit first. |

TX without turnaround accepts three or more clocks per half-bit. Receive and turnaround still need eight. Use push-pull, low idle, no start bit and no legacy length in packet mode. During a packet, FIFO underrun sets an error and suppresses the trailer. Padding begins only after the declared number of words. The prefix never enters the CRC. The trailer is emitted MSB-first from the final CRC with optional inversion. TX occupies the shared monitor. Per-machine line CRCs remain available.

## Demonstrations

- Ethernet uses a software-provided prefix of seven 0x55 bytes and 0xD5, polynomial 0x04C11DB7, seed 0xFFFFFFFF and inverted 32-bit trailer. The FPGA example preloads 16 bytes and pads to 60. Three clocks per half give 10 Mbit/s. The 1,514-byte simulation uses deterministic quad SPI refills. The PC serial bridge cannot sustain that schedule. The receiver is a program: [ethernet_receive](../examples/ethernet_receive.v3).
- The CRC-8 demo uses prefix 96 5A, polynomial 0x07, seed zero, no inversion and five clocks per half. The MSB-first check vector 123456789 yields 0xF4.
- [TLC5947](../test/tlc5947_program.py) is a pure PIO program based on the [TI datasheet](https://www.ti.com/lit/ds/symlink/tlc5947.pdf). Register Y selects channels 23 down to 0. Each gets its index as a 12-bit value. X counts bits, JC1 carries data, JC2 clocks it and JC3 latches all 288 bits. The decoder checks ordering and a single latch. No LED driver was physically connected.
