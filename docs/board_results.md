# Tests on the FPGA board

**31 December 2026: 45 of 45 test cards pass at 60 MHz, and so do the packet tests and the program memory test.**

| | |
|---|---|
| Board | Digilent Basys 3 (XC7A35T), clock 60 MHz, the same Verilog as the chip on `main` (29 of 29 files compared) |
| Bitstream | [`fpga/prebuilt/shared60.bit`](../fpga/prebuilt), Vivado 2026.1, timing met (setup +0.315 ns, hold +0.044 ns) |
| Other side | an ESP32 on jumper wires. It passes the SPI commands on from the PC, and it plays the device: sensor, card, bus partner or PC |
| Recorder | a logic analyzer inside the FPGA |

**What this does not show.** The FPGA has its own block RAM in place of the IHP SRAMs. The ESP32 and the test programs are ours, so a shared mistake about a
protocol would not show. No real sensor, no cable, no transceiver and no commercial analyzer was used in this run.

## The 45 cards cover 28 protocols

The first number is the card in our test software. Several cards test the same protocol in another way: with the CRC in the chip, or without a program.

| Protocol | Cards | What passes |
|---|---|---|
| UART | 21, 44 | 8N1 in both directions; 44 without a program, also at 921,600 baud |
| SPI controller and target | 22, 23, 42, 43 | modes 0 to 3, both directions at once; 42 and 43 without a program |
| I2C controller | 24 | 100 and 400 kHz, ACK, repeated START, STOP, clock stretching |
| USB low speed, device | 25 | 1.5 Mbit/s mouse. The ESP32 plays the PC. Clock recovery, NRZI, bit stuffing, CRC, ACK and NAK in the chip |
| CAN 2.0A | 18, 40 | 125 kbit/s node: sends, receives, acknowledges, loses arbitration; 18 only listens |
| HDLC | 41 | both directions at once: flags, bit stuffing, FCS-16, abort |
| JTAG controller | 38 | scans of any length, both directions at once |
| SWD host | 39 | one data line that changes direction |
| PS/2 host | 37 | both directions, parity |
| 1-Wire controller | 2, 31 | reset, presence, read ROM; 31 checks the CRC-8 in the chip |
| I3C controller | 17 | a broadcast command with reduced speed, open drain only |
| SD card, native mode | 19 | the command line at the start of the card (CMD0, CMD8, ACMD41). No data transfer |
| I2S transmitter | 15, 45 | 16-bit stereo; 45 without a program |
| PDM microphone | 16, 46 | 46 without a program |
| Parallel camera bus | 20, 49 | 8 bits with HREF and VSYNC; 49 without a program |
| HX711 weight sensor | 1, 47 | 24-bit read; 47 without a program |
| BiSS C encoder | 7, 32, 48 | 32 checks the CRC-6 in the chip; 48 without a program |
| SHT1x sensor | 11, 33 | 33 checks the CRC-8 in the chip |
| UNI/O EEPROM | 6 | read with acknowledge, Manchester on one wire |
| WS2812B LEDs | 13, 50 | two pixels; 50 without a program |
| Quadrature encoder | 12 | position and error flag |
| NEC infrared | 10 | receive, check of the inverted bytes |
| Sony SIRC, Philips RC5 | 9, 8 | receive one frame |
| DHT22 sensor | 4 | receives the answer. The request of the host is not part of this card |
| DALI | 5 | receives a 16-bit forward frame. Logic level, no answer |
| SENT | 3 | receives eight nibbles at a fixed tick. The CRC is not checked |
| HDMI-CEC | 14 | listens to one header. Nothing is driven |

Three more cards test hardware blocks: 34 (UART to SPI without the host in between), 35 (guards) and 36 (event counters).

These programs are in the repository of our FPGA project. The examples in this repository are texts for the compiler. For UART, SPI, I2C, USB, 1-Wire, PS/2, JTAG, SWD,
HDLC, I3C, SD card, UNI/O, I2S, PDM, camera bus, HX711, BiSS C, SHT1x and the quadrature encoder they give the same words and settings as the cards, when compiled for the 60 MHz
chip before this one (`v31_eth60`). For this chip the compiler may add a clock fraction. The compiled files themselves have run in simulation only, except the one of card 34.

**These examples are not the programs of the cards:** `can` and `ws2812` (small differences), `nec` (two ticks more reserve between its two words), and `sirc`, `rc5`, `cec`, `sent`. The cards stop after
one frame, the examples keep receiving. So the board says nothing about these seven texts.

## Packets, guards and memory

`fpga/tools/board.py --case all`. Each link is the recording of the board run. Download it and open it in a browser.

| Test | What passes |
|---|---|
| Memory | 128 program words with their guards, written and read back |
| [Guard](waveforms/board_guard.html) | both state machines wait at their last word and go on together after an event |
| [Ethernet frame](waveforms/board_ethernet.html) | 10 Mbit/s on two inverted outputs: preamble, 60 bytes, CRC-32. **Logic signals only.** No cable, no link pulses, no other Ethernet device |
| [Our own packet with CRC-8](waveforms/board_crc8.html) | another prefix, bit rate and CRC on the same hardware |
| [TLC5947 LED driver](waveforms/board_tlc5947.html) | 24 channels of 12 bits and one latch pulse. No LED driver was connected |

A second memory test wrote and read 22 patterns, compared 20 pairs of random programs and checked that nothing runs after a reset until a program is written.

## Repeat it

The [board guide](../fpga/README.md) needs a Basys 3, an ESP32 and five wires.
