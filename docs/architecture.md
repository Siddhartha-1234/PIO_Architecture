# Architecture of Edgewise

**Edgewise is a small processor for wires.** Two state machines run short programs that read and move pins with exact timing. Around them are units for the
parts of a protocol that are too fast or too dull for a program: clocks, shifting, line codes, checksums. No unit knows a protocol. A UART, an I2C bus or an Ethernet
receiver is a text file that you load over SPI.

The idea that is new compared with other chips of this kind is the **guard**: every instruction can carry the condition under which it may start.

```text
 in pins 1 [2] guard=2:5        take one bit, but only at an edge of the line; if none comes within 5 clocks, the frame is over
```

## The chip

![Every cell of the finished layout, coloured by block](layout_map.png)

This is the real layout, 1.72 x 0.71 mm. Each dot is a cell, coloured by the block it belongs to
([how the picture was made](../tools/layout_map.py); at the borders the block of a gate is an estimate).

| Block | Verilog | Share of the cell area | What it is for |
|---|---|---|---|
| Two state machines | `pio_sm.v` | 18.5 % | run the programs. 64 instructions, X, Y, two shift registers, a clock divider with a fraction |
| Program memory | `prog_mem.v` | 11.7 % | four SRAMs of 64 x 16 bits: for each machine one with instructions, one with guards |
| Guards | `guard_unit.v` | 4.3 % | picks 8 of 64 events and combines them into 7 conditions |
| Line units, one in each machine | `pio_line.v` | 3.4 % | a bit clock that follows the sender, NRZI, bit stuffing (USB, CAN, HDLC), a CRC of 1 to 16 bits |
| Queues | `fifo.v` | 8.2 % | 8 words of 16 bits in each direction for each machine |
| Pins and filters | `pio_pins.v`, `pin_filter.v`, `pin_owner.v` | 4.6 % | synchronise the inputs, remove spikes of up to 6 clocks, one owner for each output |
| Timers and deadline | `flex_timer.v`, `trigger_mux.v`, `deadline.v` | 8.3 % | 2 timers for bursts of clock pulses, delays, PWM and time stamps; one period that never drifts |
| Shifters | `flex_shifter.v` | 4.0 % | 2 shifters between a queue and a pin, with a timer or with a clock from outside |
| Logic tables | `flex_lut.v` | 1.6 % | 4 tables with 4 inputs and one stored bit each |
| Edge channels | `event_bank.v` | 2.3 % | 8 detectors for edges |
| Compare | `compare.v` | 1.6 % | 2 units watch the received words; one of them can compare numbers |
| Counters | `gp_counters.v` | 1.0 % | 2 counters of 16 bits for any event |
| Route | `fifo_route.v` | 3.8 % | moves words from one machine to the other, packs and unpacks bytes, repeats a queue |
| Line stream | `line_stream.v` | 1.7 % | lets a queue use a line unit without a program |
| Packet sender, Manchester, CRC | `manch.v`, `frame_crc.v` | 8.2 % | sends a prefix, data, padding and a CRC of up to 32 bits; or codes and decodes Manchester; or checks the CRC of a foreign frame |
| SPI host, settings | `spi_host.v`, `v3_config.v`, `debug_ctrl.v`, `irq_service.v` | 16.6 % | commands, check of all settings, status, debugger |

The sources also contain a sequencer, pulse units, an unused frame buffer and more timers. They are switched off by the constants at the top of `tt_um_SiddMadeUp_pio.v`, because they do not
fit ([below](#what-was-left-out)). Software can ask the chip what is there (command `10`).

## How a bit becomes a word

```text
 input pin --> 2 registers --> filter --+--> state machine: in pins 1 ---+--> receive queue --+--> host, over SPI
               (synchroniser)  (0 to 7) |    or in line 1 (line unit)    |                    +--> route --> transmit queue of the other machine
                                        +--> shifter, clocked by a timer +
                                        +--> edge channel --> guards, timers, counters

 output pin <-- 1 register <--+-- state machine: set, out, mov, side-set <--+-- transmit queue <-- host
                              +-- timer, shifter, packet sender, stream  <--+
```

- **The host is not in the bit path.** It fills and empties the queues. Bits are timed by the chip clock only, so a slow or busy host never bends a waveform.
- **Every output comes from a register.** There are no short spikes from logic, and the time of an edge does not depend on the path inside the chip.
- **Bidirectional pins have a direction register**, so open-drain buses work: a program writes the direction, not the level.

## How an instruction runs

One instruction takes one tick. A tick is one clock (16.7 ns) or longer. The delay in the instruction adds 0 to 31 ticks. [All instructions](isa.md).

**The memory is an SRAM, and an SRAM answers one clock late.** So the chip reads ahead: while an instruction runs, the next one is already on its way. Going on to the next
address costs nothing, and neither does the jump from the end of the loop to its beginning (wrap). A taken jump arrives at an address that nobody has read yet, and costs one more clock.
A delay on the jump, or a tick of two clocks or more, hides it.

**The guard is asked before the instruction starts.** While the condition is false nothing of the instruction happens. When it becomes true, the instruction runs in that same
clock. That is why a guard is faster than an instruction that waits, and why it needs no extra instruction:

| | PIO style | With a guard |
|---|---|---|
| wait for an edge, then act | 2 instructions | 1 instruction |
| "edge, and select is low" | several instructions, and an edge can slip between them | 1 condition, checked in one clock |
| the other side stops sending | the program hangs until the host notices | the instruction gives up after a set time, and the program handles it |

A row of the guard table names up to 8 events and the level each must have. The events are pin edges and levels, timers, queues, counters, compare units, the packet sender, IRQ flags and errors
([list](v31.md#events)). An event can be kept until an instruction uses it up, so a short pulse is not lost while the program is busy.

## Reaction times

Measured at the pins in simulation by [`test_latency.py`](../test/test_latency.py). An input changes; at which clock edge does the output answer? The same number every time.

| Path | Clock edge | Time at 60 MHz |
|---|---|---|
| input, guard, output | 3rd | 33 to 50 ns |
| input, program with `wait`, output | 4th | 50 to 67 ns |
| input, edge channel, timer, output. No program | 4th | 50 to 67 ns |
| input, edge channel, logic table, timer, output. No program | 5th | 67 to 83 ns |
| input with a filter of 4 clocks, guard, output | 7th | 100 to 117 ns |
| one state machine moves a pin and passes a word on, the other one answers on its pin | 4 clocks later | 67 ns |

The time has a range because an outside signal can change just before or just after a clock edge. The delay of the pads comes on top.

The shortest loop is two instructions without a jump, 33 ns: a square wave of 30 MHz. With a taken jump at the end it lasts 4 clocks.

## Working without a program

Timers, shifters, tables, the route and the packet sender can do a whole protocol alone. Then both state machines stay free.

| Example | What works | Program words |
|---|---|---|
| [spi_a5.v3](../examples/spi_a5.v3) | a timer makes SCK and CS, two shifters move the data | 0 |
| [ssi_encoder.v3](../examples/ssi_encoder.v3) | a deadline asks a position encoder for its value again and again | 0 |
| [ethernet.v3](../examples/ethernet.v3) | the packet sender sends an Ethernet frame at 10 Mbit/s | 0 |
| [uart_to_spi.v3](../examples/uart_to_spi.v3) | a program receives UART, the route and a shifter send it on as SPI. The host does not touch a byte | 11 |

**One owner for everything.** The host writes the settings, then says *commit*. The chip checks them all: two units on one pin or one queue, an output on an input pin, a value out of range. If something
is wrong, nothing starts, and the chip names the first wrong setting. After the commit the settings are locked. *Arm* starts the units. *Disarm* stops them at the end of
the running burst, *abort* at once.

## A worked example: an Ethernet receiver in 15 words

The chip was built without a receiver for Ethernet. This program is one ([source](../examples/ethernet_receive.v3)).

10 Mbit/s Ethernet uses Manchester code: each bit has an edge in its middle, and the level after this edge is the bit. Between two equal bits there is one more edge that means
nothing. A bit lasts 100 ns. That is 6 clocks.

```text
bit:
    in pins 1 [2] guard=2:5     # row 2 = any edge. Take the level behind it. Give up after 5 clocks
    jmp x-- bit [1]             # count the bit
```

```text
 clock        0     1     2     3     4     5     6     7     8     9     10    11    12
 line    _____/~~~~~~~~~~~~~~~~~\_________________/~~~~~~~~~~~~~~~~~\_________________/~~~~~
              ^ middle          ^ between         ^ middle          ^ between         ^ middle
                of a 1            bits              of a 1            bits              of a 1
 program      in    .     .     jmp   .     guard in    .     .     jmp   .     guard in
```

The chip sees every edge 2 clocks later than the wire. The picture leaves that out. `guard` is the clock in which the guard listens.

- After an edge the two instructions last 5 clocks. The edge between two bits comes after 3 clocks, while nobody looks.
- The guard listens again from the 5th clock on and finds the middle of the next bit in the 6th. Each bit starts the count again, so the clocks of the two sides may differ.
- At the end of the frame no edge comes. The time limit of the guard ends the loop and calls the error handler, which hands over the number of bits.

It receives frames of 64 to 1518 bytes, with edges up to 8 ns early or late (simulation, [`test_ethernet.py`](../test/test_ethernet.py)). It has not run on the board yet.

## Decisions

| Decision | Why | Price |
|---|---|---|
| Two state machines with 64 instructions each, not four with 32 | programs for real buses are long: a CAN node has 98 instructions, a USB device all 128 | only two things at the same time by program |
| 16-bit registers and queues | half the flip-flops. Few buses use longer words, and a program can join two | a 32-bit word takes two steps |
| Program and guards in SRAM | in flip-flops the guards alone need 2,048 of them. Cells after synthesis: 518,421 um2 with SRAM, 660,756 um2 without, and that version could not be wired | the extra clock for jumps; the memory is random after power-up, so the chip runs nothing before it was loaded |
| 60 MHz | Ethernet at 10 Mbit/s gets exactly 6 clocks per bit | small margins: 1.41 ns setup, 0.065 ns hold |
| Line codes and CRC in hardware, with free settings | USB and CAN need clock recovery, bit stuffing and a CRC for every bit. In hardware they cost no instructions and no register, so these stay free for the protocol itself | 3.4 % of the cell area |
| One bank of settings that is checked and locked | no half-written setting can ever drive a pin | to change a setting, the units must stop |
| Errors stop the machine and say where | a wrong bus state is found where it happens, not later in the data | |

### What was left out

The first design had more ([proposal of 22 December](v31_architecture.md)). The wiring, not the cell area, was the limit.

| Block | Why it is not in the chip |
|---|---|
| Ethernet unit with a receiver | it was in the version before. The packet sender took its place: it sends any packet with any CRC, not only Ethernet. Receiving turned out to be possible as a program |
| Sequencer, frame buffer of 16 bytes | a layout with them and with only 16 guarded words had about 900 wiring errors that the router could not remove |
| Pulse receiver and transmitter, more timers and shifters | programs do the same work: [WS2812](../examples/ws2812.v3), [infrared](board_results.md) |

[How the layout was made to fit](shared_layout.md), [all layout runs](flow_runs.md).

## Compared with the PIO of the RP2040

PIO is the best known design of this kind, and Edgewise uses the same instruction style.

| | RP2040 PIO | Edgewise |
|---|---|---|
| State machines | 8, in two blocks | 2 |
| Program memory | 32 instructions shared by 4 machines | 64 instructions for each machine |
| Registers, queues | 32 bits, 4 words | 16 bits, 8 words |
| Condition on every instruction | no | yes, up to 8 events, with a time limit |
| Waits with a time limit, error handler | no | yes |
| CRC, bit stuffing, NRZI, clock recovery | by program | in hardware, free settings |
| Work without a program | no | timers, shifters, tables, route, packets |
| Feeding the queues | DMA and 264 KB of memory on the same chip | a host over SPI, at most 7.5 MHz, or four data wires |

PIO is better for many simple channels at once and for long streams. Edgewise is better where a protocol answers, checks, gives up or arbitrates.

## Limits

- 64 instructions and two registers for each machine, no data memory. Long packets and tables stay with the host.
- The queues hold 16 bytes. At 10 Mbit/s that is 13 microseconds, so the host must read a long frame while it arrives. One wire is too slow for that, the four-wire link is fast enough.
- SCK of the host is at most 7.5 MHz.
- A machine sees an input 2 clocks late, and the chip does not correct for it.
- Nothing survives switching off. The host loads the program each time.

## More

[Instructions](isa.md) · [Registers and SPI commands](info.md) · [Units without a program](v3.md) · [Guards and counters](v31.md) · [Packet sender](shared.md) ·
[Compiler](v3c.md) · [How it was tested](verification.md) · [What passed on the board](board_results.md)
