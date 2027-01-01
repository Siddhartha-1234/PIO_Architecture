# Edgewise: a programmable chip for serial protocols

**This chip has no UART, SPI or I2C block. You load a small program over SPI, and the chip speaks that protocol.** A new protocol is a new text file, not new
silicon. It is made for the Jane Street protocol emulator competition: Tiny Tapeout, IHP CMOS5L, 8x4 tiles, 60 MHz.

It works like the PIO blocks of the RP2040: two small processors ("state machines") move pins with exact timing. What PIO does not have:

- **Guards.** Every instruction can wait for a combination of hardware events, such as "clock edge **and** select is low". It can give up after a time and report an error. A PIO
  program waits for one thing at a time, in an extra instruction, and without a time limit.
- **The hard parts of real buses in hardware, but with free settings**: a bit clock that follows the sender, NRZI, bit stuffing, and a CRC with any polynomial up to 16 bits in
  each state machine. One more CRC unit with up to 32 bits checks a frame while somebody else receives it, or serves the packet sender.
- **Timers and shifters that work without a program**, with a direct path from one state machine to the other.

| | State on 1 January 2027 |
|---|---|
| FPGA board, 60 MHz | [45 of 45 test cards pass, with 28 different protocols](docs/board_results.md) |
| Layout, precheck, gate-level tests | [all pass on GitHub](https://github.com/Siddhartha-1234/PIO_Architecture/actions/runs/52681283599) (commit `dd82e08`, the Verilog has not changed since) |
| Tests through the pins of the chip | [192 of 192 pass](docs/verification.md) in simulation |
| Silicon | none yet |

## Protocols nobody planned for

These two were chosen after the hardware blocks they use were finished. **Not one line of Verilog was changed for them.**

| Protocol | How it was done | Tested |
|---|---|---|
| SSI position encoder | [eight lines of text](examples/ssi_encoder.v3), no program at all. [The whole trial](docs/heldout/README.md), with the mistake it found | simulation |
| TLC5947, a driver for 24 LEDs | [a program of 13 instructions](examples/tlc5947.v3), written from the data sheet | FPGA board, without the LED driver itself |

Can the compiler be learned from its guide? As a trial we wrote [a program for the DHT22 humidity sensor](examples/dht22.v3) with nothing but the guide. The second attempt worked (simulation).

An example of a guard. This is a complete receiver for a clock, a data and a select line, up to 6 MHz, in **one instruction**
([sync_receive.v3](examples/sync_receive.v3)):

```text
edge tick CLK rise
edge select SEL both
guard 1 event=tick,!select.level        # a rising clock edge, and SEL is low

program sm0 in=DATA in_shift=left autopush=16
    in pins 1 guard=1                   # take one bit, each time the guard is true
.end
```

## Which protocols work

"Board" means that our test program passes on the FPGA at 60 MHz, with an ESP32 as the other device. "Example" is a text for the compiler in this repository. "To the pins" means
that a test here compiles this text, loads it into the simulated chip and checks the signals.

| Protocol | Board | Example | Tested from the text to the pins |
|---|---|---|---|
| UART, both directions | yes | [uart](examples/uart.v3), [uart_loop](examples/uart_loop.v3) (no program) | yes |
| SPI controller, modes 0-3 | yes | [spi_controller](examples/spi_controller.v3), [..._cpha1](examples/spi_controller_cpha1.v3), [spi_a5](examples/spi_a5.v3) (no program) | yes |
| SPI target, modes 0-3 | yes | [spi_target](examples/spi_target.v3), [..._cpha1](examples/spi_target_cpha1.v3) | yes |
| I2C controller, 100 and 400 kHz | yes | [i2c](examples/i2c.v3) | yes |
| USB low-speed device (mouse) | yes, the ESP32 plays the PC | [usb_device](examples/usb_device.v3) | yes |
| CAN 2.0A node | yes | [can](examples/can.v3) | only a Python version of the program |
| JTAG, SWD, PS/2 | yes | [jtag](examples/jtag.v3), [swd](examples/swd.v3), [ps2](examples/ps2.v3) | only Python versions of the programs |
| 1-Wire | yes | [onewire](examples/onewire.v3) | no |
| WS2812 LEDs | yes | [ws2812](examples/ws2812.v3) | yes |
| Ethernet frame at 10 Mbit/s, sending | yes, logic signals only | [ethernet](examples/ethernet.v3), one statement | yes |
| Ethernet frame at 10 Mbit/s, receiving | not tried yet | [ethernet_receive](examples/ethernet_receive.v3), a program of 15 words | yes, 64 to 1518 bytes |
| Our own packet with CRC-8 | yes | [packet_crc8](examples/packet_crc8.v3), one statement | yes |
| DALI, the bus for lamps: a request and its answer | the board test only receives a request | [dali](examples/dali.v3), one statement | yes |
| HDLC, both directions | yes | [hdlc](examples/hdlc.v3) | yes |
| I3C broadcast command, SD card command line, UNI/O memory | yes | [i3c](examples/i3c.v3), [sd_card](examples/sd_card.v3), [unio](examples/unio.v3) | yes |
| Sensors: HX711, SHT1x, BiSS C, quadrature encoder, PDM microphone, camera bus | yes | [hx711](examples/hx711.v3), [sht1x](examples/sht1x.v3), [biss_c](examples/biss_c.v3), [quadrature](examples/quadrature.v3), [pdm](examples/pdm.v3), [camera](examples/camera.v3) | yes |
| I2S sound output | yes | [i2s](examples/i2s.v3) | yes |
| Infrared remotes: NEC, Sony SIRC, Philips RC5 | yes, with simpler programs | [nec](examples/nec.v3), [sirc](examples/sirc.v3), [rc5](examples/rc5.v3) | yes |
| SENT car sensors, HDMI-CEC (only listening) | yes, with simpler programs | [sent](examples/sent.v3), [cec](examples/cec.v3) | yes |

[All 28 protocols, and what each test does and does not show](docs/board_results.md)

**The best example of flexibility is receiving Ethernet.** The chip has no receiver for it: its own Manchester unit stops at 3.75 Mbit/s. After the layout was finished we wrote one as a
program. A bit lasts 6 clocks, and two instructions take it, because a guard starts the first one exactly at the edge. It takes edges that are up to 8 ns early or late, as
much as the Ethernet unit that an older version of this chip had in hardware.

The compiler also has one statement each for useful things that are not a protocol: [an 8-bit parallel port](examples/parallel_port.v3), [an alarm with two limits](examples/threshold.v3),
[a pattern that repeats without the host](examples/waveform.v3), [a CRC check on foreign wires](examples/frame_check.v3), [a watchdog that counts](examples/pulse_watch.v3).
These are tested in simulation, from the text to the pins.

## Try it in ten minutes

On Linux or WSL. The first part needs only Python 3.10 or later and takes a few seconds. It also runs in Windows PowerShell: first `$env:PYTHONPATH="tools"`, then the same
commands with `py` in place of `python3`.

```bash
git clone https://github.com/Siddhartha-1234/PIO_Architecture && cd PIO_Architecture

# 1. Compile a protocol, and look at the program words and settings
PYTHONPATH=tools python3 -m v3c examples/uart.v3 -o captures

# 2. See every SPI byte that loads it into the chip and sends 55 and A5
python3 runtime/run_image.py captures/uart.image.json --dry-run --push 0:55,A5

# 3. Give the compiler 260 wrong descriptions. It must refuse all of them
python3 tools/test_v3c.py
```

The second part runs compiled examples on the Verilog of the chip. It needs Icarus Verilog and make (`sudo apt install iverilog make python3-venv`).

```bash
python3 -m venv .venv && source .venv/bin/activate
pip install -r test/requirements.txt
cd test
make -B COCOTB_TEST_MODULES=test_examples && python -m cocotb_tools.check_results results.xml
```

This takes about one minute. The whole suite is the same command without `COCOTB_TEST_MODULES=...` and takes close to an hour. More: [test/README.md](test/README.md).

**On an FPGA board**: a Basys 3, an ESP32, five wires and [the bitstream that passed our tests](fpga/prebuilt). [Board guide](fpga/README.md).

## Write your own protocol

This is a complete program. It sends 16 bits with a clock:

```text
target shared60
pin DATA 8 out
pin CLK 9 out

program sm0 tick=500ns out=DATA side=CLK out_shift=left
start:
    pull side 0             # wait for a word from the host
    set x 15 side 0
bit:
    out pins 1 side 0       # next bit, highest first, clock low
    jmp x-- bit side 1      # clock high. 16 times
.end
```

You write times and rates (`500ns`, `115200baud`), the compiler works out the clock counts. It refuses what the chip cannot do and says why. Start with the
[language guide](docs/v3c.md). [Instruction set](docs/isa.md), [registers and SPI commands](docs/info.md).

## What is inside

**[Watch the chip work](https://siddhartha-1234.github.io/Edgewise/)**: scroll, and one word of Ethernet goes through the real layout. Below it, a player shows six recordings: every register that changes lights up,
next to the signals and the running program line. [Where the data comes from](site/README.md). Offline: open `site/index.html`, no server needed.

**[The architecture page](docs/architecture.md)**: a map of the real layout, how an instruction runs, reaction times, and why the chip is built this way.

```text
                      +-----------------------------------------------+
 host --SPI--> loader |  SM0: 64 instructions + guards (2 SRAMs)      |--> pins 0-7    in and out
                      |  SM1: 64 instructions + guards (2 SRAMs)      |--> pins 8-14   out
   queues, 8 x 16 bit |  each: X, Y, shift registers, bit clock,      |<-- pins 15-19  in
   in each direction  |        NRZI, bit stuffing, CRC-16             |
                      +-----------------------------------------------+
                      |  Works without a program:                     |
                      |  2 timers, 2 shifters, 4 logic tables,        |
                      |  2 comparators, 2 counters, deadline,         |
                      |  queue route SM0 <-> SM1, packet sender       |
                      |  (prefix, data, CRC-32, Manchester)           |
                      +-----------------------------------------------+
                         events from all of these start the guards
```

- **Memory:** four IHP SRAMs of 64 x 16 bits. The chip loses its program when it is switched off.
- **Host:** any SPI controller, such as the RP2350 of the demo board. [All commands, and two examples byte for byte](docs/info.md).
- **Layout:** 44,752 cells, 61.6 % of the area. No setup, hold, wiring or LVS errors. Reserve at 60 MHz: 1.41 ns setup (slow corner), 0.065 ns hold (fast corner).
  33 signals are slower than their recommended limit, and 3 loads are too high. [Why, and why we accept it](docs/shared_layout.md).

## What it cannot do

- **No real Ethernet port.** The chip sends and receives frames as logic signals. It sends no link pulses and no pulse at the end of a frame, so a switch will not accept the line. The host must read a long frame while it arrives.
- **No real device was connected in these tests.** The other side is always our own ESP32 program or our own model. If we misunderstood a protocol, both sides have the same mistake.
- The FPGA has its own memory blocks. The IHP SRAMs are checked in simulation and in the layout only.
- A state machine has 64 instructions, two 16-bit registers and no data memory. Protocols with large tables or long packets need the host.
- Most compiled examples ran in simulation only. The programs that passed on the board come from our test software.
  For 19 protocols the program words are the same: [details](docs/verification.md#the-compiler).

[Everything that is weak in our testing](docs/verification.md#what-is-weak)

## Where to find things

| Folder | Content |
|---|---|
| [src/](src) | the Verilog. `pio_sm.v` is a state machine, `guard_unit.v` the guards, `spi_host.v` the commands |
| [examples/](examples), [tools/v3c/](tools/v3c), [runtime/](runtime) | protocol texts, compiler, loader |
| [test/](test), [formal/](formal) | tests and formal proofs |
| [fpga/](fpga) | board guide, bitstream, ESP32 sketch |
| [site/](site/README.md) | the page with the recordings, and the tools that made them |
| [docs/](docs) | **[architecture](docs/architecture.md)**, [datasheet](docs/info.md), [instructions](docs/isa.md), [compiler](docs/v3c.md), [blocks without a program](docs/v3.md), [guards and counters](docs/v31.md), [packet sender](docs/shared.md), [verification](docs/verification.md), [layout](docs/shared_layout.md), [how to build the GDS](docs/gds.md), [older versions](docs/history/README.md) |

## Team

Siddhartha Agarwal and Dhruv Bhavsar, IIT Gandhinagar. We used AI tools for a large part of the work: [what they did, and how it was checked](docs/verification.md#use-of-ai).
Licence: [Apache 2.0](LICENSE).
