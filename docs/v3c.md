# v3c: from a protocol description to a chip image

You describe a protocol in one text file. The compiler writes the program words and the settings for the chip that already exists. Nothing is synthesised.
It needs only Python 3.10 or later, no packages.

```
python -m v3c examples/uart.v3 -o out                                    in the compiler folder
PYTHONPATH=tools python -m v3c examples/uart.v3 -o out                   in the chip repository
python -m v3c examples/uart.v3 -D BAUD=9600baud --target v3_compact      other constants, another chip
```

It writes `out/uart.image.json` (for the loader), `.lst` (to read) and one `.hex` file for each program. If anything is wrong it writes nothing
and prints one message with a code and the source line.

## Write your own protocol

**1. Can the chip hold it?** Two state machines with 64 words each, two work registers (X, Y) of 16 bits, a queue of 8 words in each direction
for each machine. Pins 0-7 go both ways, 8-14 are outputs, 15-19 are inputs. One tick is one chip clock (16.7 ns) or a multiple of it.

**2. Is it only "shift bits with a clock"?** Then you may need no program: `spi_controller`, `uart_tx`, `uart_rx`, or a `timer` with a `shift`.

**3. Otherwise write a program.** Start with the smallest thing that moves a pin. This sends 16 bits with a clock:

```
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

**4. Compile it and read the listing.** It shows every rate and time that was made, who owns each pin, and the words.

**5. Look at the load sequence without a board, then use one:**

```
python runtime/run_image.py out/mine.image.json --dry-run --push 0:A5C3
python runtime/run_image.py out/mine.image.json --port COM18 --push 0:A5C3 --read 0
```

**6. Test it against something that does not come from you**: a real part, a logic analyzer, or a model written from the data sheet.
`test/test_examples.py` in the chip repository shows how a compiled text runs on the chip code.

## Examples

| File | What it is |
|---|---|
| `uart`, `spi_controller`, `spi_controller_cpha1`, `spi_target`, `spi_target_cpha1`, `i2c` | the required protocols as programs. The two SPI files cover modes 0/2 and 1/3 |
| `ws2812`, `onewire`, `ps2`, `jtag`, `swd`, `can` | protocols with exact times, open-drain lines, foreign clocks, CRC, arbitration |
| `hdlc`, `i3c`, `sd_card`, `unio` | HDLC in both directions; an I3C broadcast command; the command line of an SD card; a memory on one wire |
| `hx711`, `sht1x`, `biss_c`, `quadrature`, `pdm`, `camera`, `i2s` | sensors, encoders, a microphone, a camera bus, sound output |
| `nec`, `sirc`, `rc5`, `sent`, `cec` | codes made of pulse lengths. They receive one frame after the other |
| `usb_device` | a USB low-speed device, 1.5 Mbit/s. It needs a host that keeps answering: `runtime/usb_mouse.py` with the ESP32 |
| `uart_loop`, `spi_a5`, `sensor_poll`, `ssi_encoder` | timers and shifters only, no program |
| `uart_to_spi`, `bridge_loop` | a program, the queue route and a shifter together |
| `spi_sideset` | SPI in two instructions |
| `ethernet`, `packet_crc8` | the packet sender: a 10 Mbit/s Ethernet frame, and a packet of our own. No program |
| `ethernet_receive`, `ethernet_loop` | receives 10 Mbit/s Ethernet with a program of 15 words, although the chip has no unit for it; and both directions at once |
| `packet_then_flag`, `pulse_counter`, `sync_receive` | guards and counters: a program waits for the end of a packet, for a count, or receives 6 MHz with one instruction |
| `tlc5947` | a LED driver with 24 x 12 bits |
| `parallel_port`, `threshold`, `waveform` | 8 data pins with a foreign clock; an alarm with two limits; a pattern that repeats without the host |
| `frame_check`, `dali`, `nrzi_frame`, `pulse_watch` | checks the CRC of a frame on foreign wires; Manchester code with an answer; NRZI, stuffing and CRC without a program; a watchdog that counts |

## Statements

One statement per line, `#` starts a comment. Quantities need a unit: `1MHz`, `115200baud`, `500ns`, `24clk`.

| Statement | Meaning |
|---|---|
| `target shared60` | which chip (`targets/*.json`): `shared60` (60 MHz, the submission), `v31_eth60` and `v32_eth60` (60 MHz, before it), `v3_compact` and `v3_b1` (48 MHz), `v21`. `--target` replaces it |
| `let NAME = value` | a constant. Every later whole word `NAME` becomes the value. `-D NAME=value` replaces it |
| `clock 60MHz` | optional, checked against the target |
| `pin NAME number in / out / inout / opendrain [shared]` | names a pin. `shared`: both programs may drive it |
| `timer NAME burst rate= bits= [clk= sel= lead= hold= mode= trigger= tolerance=] [sel_high]` | also `single time=`, `pwm high= low=`, `stamp` |
| `shift NAME tx / rx pin= width= timer= queue= [order=msb/lsb idle=]` | `timer=external` uses the edges named sample, launch, start |
| `route rx0 -> tx1` | or `rx1 -> tx0` |
| `edge NAME PIN rise / fall / both [pending]` | |
| `lut NAME i0= i1= i2= i3= truth= [mode= reset= irq=]` | names of edges and tables, or the words of `lut_sources` in `spec/abi.yaml` |
| `match NAME queue= value= mask= [irq=]` | |
| `deadline period= [first= timer= irq=] [drift]` | a period that is no whole number of clocks needs `drift` |
| `filter PIN n`, `attention rx0 ... mark= room=`, `reverse rx0` | |
| `loss detected` | accept that a source that cannot be stopped may be faster than the output |
| `spi_controller rate= sck= cs= [mosi= miso= width= words= mode= order= queue=]` | template: one timer, one or two shifters |
| `uart_tx baud= pin= queue=`, `uart_rx ...` | templates: 10-bit words with start and stop bit |
| `program sm0 options` ... `.end` | a program in text, see below |

A timer rate that is not a whole number of clocks uses the fraction of the timer (60 MHz chip): the average is exact, and half periods differ by one clock.

## Only on the `shared60` target

`baud=`, `tick=` and `tick_rate=` of a program also use a fraction, so 115200 baud is met exactly on average.

| Statement | Meaning |
|---|---|
| `packet NAME pin= rate= bytes= crc= [pin_n= data= prefix= queue= one=rise/fall tolerance=]` | sends prefix, data, zeros and CRC, Manchester coded |
| `guard ROW event=a,!b [level=0/1] [sticky]` | row 1 to 7 is true while event `a` is there and `b` is not |
| `counter NAME up= down= end= [start=0 then=stop/reload/free]` | counts events, 16 bits |
| `shift NAME rx pins=2/4/8 pin= width= timer= queue=` | takes 2, 4 or 8 neighbouring pins at once, `pin=` is the first |
| `match NAME at_least= / at_most= / inside=a..b / outside=a..b [signed] [count= rearm= queue= irq=]` | compares the words that arrive in RX0 or RX1 with numbers. One per chip |
| `route rx0 -> tx1 pack / unpack [high_first] [end=event]` | two bytes become one word on the way, or one word two bytes |
| `replay tx0 passes=n / forever` | the words that are in the queue at the start are sent n times |
| `monitor NAME from=pins data= clock= [edge=] bits= crc= [sync=]`, or `from=sm0` / `sm1` | checks the CRC (up to 32 bits) of a frame that somebody else receives |
| `manchester NAME tx / rx [start_bit] pin= rate= [width= bits= order= one= idle= first= silence= window= queue= reply= rx_queue=]` | Manchester code without a packet |
| `stream NAME tx pin= bit_rate= [sm= width= bits= order= queue= stuff= crc=] [nrzi] [diff]` | sends words through the line unit of a state machine, without a program |

**Packets.** `ethernet.v3` is one line: `packet frame pin=TXP pin_n=TXN rate=10MHz bytes=60 data=16 prefix=55555555555555D5 crc=32:0x04C11DB7:0xFFFFFFFF:inverted`.

- `prefix=`: 0, 2, 4, 6 or 8 bytes in the order in which they are sent. They do not go into the CRC.
- `data=` bytes come from the queue, zeros follow up to `bytes=`. In a word the low byte goes first, and in a byte the low bit.
  `run_image.py --bytes 0:HEX` takes them in the order of sending. With an odd number the upper byte of the last word must be 0.
- `crc=width:polynomial:start[:inverted]`, 1 to 32 bits, in the usual form (CRC-8 is `8:0x07:0`). It is sent highest bit first.
- Half a bit is a whole number of clocks, 3 or more: 10, 7.5, 6, 5 Mbit/s and so on. `pin_n=` is the inverted output of a pair.
- **One packet for each start (arm).** `loader.again()` sends the next one, `loader.packet_result()` says if it went out.
- The queue holds 16 bytes. For more the host must bring a word every 16 bits. If it is late, the packet ends without a CRC and `ran_dry` is set.
  `NAME.done` means that the packet has ended, also in that case.
- The packet sender cannot receive. For Ethernet a program does it: `ethernet_receive.v3`. There are no link pulses, and no pulse at the end of a frame.

**Receiving Ethernet.** `ethernet_receive.v3` waits for the edge in the middle of each bit with a guard, takes the level behind it, and looks away for 4 clocks, so that the edge between two
bits does not count. A guard with a time limit finds the end of the frame. The queue gets the bytes with the CRC and then the number of bits, `loader.ethernet_frame()` checks both.
Without a fast host a frame of 18 bytes fits, with the longer queue of `ethernet_loop.v3` 50 bytes. The program does not notice a full queue, but then the CRC or the length is wrong.
For whole frames (64 to 1518 bytes) the host must read with the four-wire link (`1D`) while the frame arrives.
Each edge may be 8 ns early or late. As far as we remember, the standard asks a receiver for about 13.5 ns, so do not count on long cables.
If a program has to see the first bit of a packet from the same chip, start it with `loader.again(..., programs_first=True)`, as `runtime/ethernet_loop.py` does.

**More pins at once.** The bits of the lowest pin are the lowest ones of each group. With `order=msb` the first group is the high end of the word. All pins must be
inputs of the chip: 0 to 7, or 15 to 19.

**Numbers.** The match comes once, after `count=` words in a row that fit. It can come again after a word that does not fit, or with `rearm=` only after a word below that number
(`at_least=`), or of that number and more (`at_most=`). All limits belong to the range. The host must read the queue: a word that finds no place is not compared.

**Packing.** The first byte is the low half of the word, with `high_first` the high half. An odd last byte waits for the next one. If `end=` names an event, it leaves alone when that event
comes, with zeros beside it.

**Replay.** Fill the queue before the start. While the chip is armed the queue takes no more words. The status says "full", but the answer of the fast write command
wrongly says that the word was taken.

**Monitor.** `bits=` counts the data without the CRC. The CRC must follow directly, highest bit first. `sync=A55A` skips everything up to this pattern of 8 or 16 bits; at least
16 bits must have gone by. From pins it checks **one frame for each start (arm)**. From a state machine it takes the bits that go through its CRC unit (`crc_pins`, `in line`, `out line`, or a stream), and
every `crc start` begins a new frame. `NAME.sync`, `NAME.done` and `NAME.error` are events; `done` comes for a wrong frame too, together with `error`.
`loader.monitor_result()` gives the result.

**Manchester.** `one=rise` means that a 1 goes from low to high (Ethernet, DALI), `fall` the opposite. `start_bit` adds a 1 in front, and takes it away on receive. Without it `first=` must say which bit
every received frame begins with, because the chip needs to know if the first edge is the beginning or the middle of a bit. A frame has `bits=` bits, or ends when the queue is empty
(send) or the line is silent (receive). `silence=n`: n half bits more pause after sending, and before a received frame counts as ended. `window=1/4`: how far an edge may be off, in half bits.
Half a bit is at least 3 clocks to send and 8 to receive (3.75 Mbit/s). With `reply=PIN` a sender listens after each frame. If no answer comes, the next frame needs a new start.
`loader.manchester_result()` tells about the last frame. The Manchester unit and the packet sender are the same hardware: use one of them.

**Stream.** A frame is `bits=` long or lasts until the queue is empty. The next word must be there in time; the listing says how long a word lasts. The bit rate is at most
20 Mbit/s. The state machine keeps working for other things, but without its line unit and CRC. On pins 0 to 7 it needs a program with `set pindirs 1`. A stream cannot
receive: this chip has nothing that could start it with a frame. Use a program with `line rx`.

**Events** for guards, counters, and `trigger=` (there only an edge, `counter.end`, and the events of a packet, Manchester unit, stream or monitor): the name of an edge, table or match; `NAME.level` of an
edge; `NAME.done` of a timer, shifter, packet, Manchester unit, stream or monitor; `NAME.busy` of a timer; `NAME.end` of a counter; `NAME.sync` and `NAME.error` of a monitor; `irq0 irq1 tx0_word tx1_word rx0_space rx1_space rx0_word
rx1_word deadline sm0_stopped sm1_stopped fault`; or a number from `docs/v31.md`.

**Guards in a program.** `guard=1` is the last thing on the line, after a delay or side value. The instruction waits until row 1 is true.

| Text | If the row is false |
|---|---|
| `guard=1` | wait |
| `guard=1:20us` (or ticks: `guard=1:400`) | wait at most so long, then error 7. Four different times for the whole chip |
| `guard=1:skip` | go on without this instruction |
| `guard=1:fault` | error 8 |
| `guard=1:consume`, also together: `guard=1:consume:20us` | when it is true, the kept event is used up |

An edge or `.done` lasts one clock. Without `sticky` it only counts while an instruction is waiting. With `sticky` the chip keeps it until an instruction with
`consume`, also while the other conditions of the row are false: an edge from before then lets the instruction run at once (see `sync_receive.v3`). Eight different events can be used in all rows together.

**Actions.** `do=up`, `do=down` or `do=clear` at the end of a line moves the 16-bit counter of this state machine when the instruction is finished. `do=restart:NAME` starts a running `single` or `pwm`
timer again from its beginning. Both together: `nop guard=1:consume do=up,restart:alive` (see `pulse_watch.v3`). No extra time, and no guard is needed. A program
cannot read the counter, the host does it with `loader.read_v3(ST["sm0_count"])`.

**Counters.** Each clock in which the event is there is one step, so use edges. A level counts clocks, and the listing warns. At `end=` comes the event
`NAME.end`; then the counter stops, starts again at `start=`, or goes on (`then=`). The host reads it with `loader.read_v3(ST["counter0"])`.

## Options of a program

| Option | Meaning |
|---|---|
| `tick=1us`, `tick_rate=12MHz`, `clkdiv=60`, or `baud=115200baud ticks=8` | how long one tick is. Without it one tick is one clock |
| `in= out= set= side= jmp_pin=` | the first pin of each group. `set_count=` pins for SET, `out_count=` pins for MOV PINS. `out pins n` drives n pins |
| `side_dirs` | side-set switches the direction of the pin, not its level |
| `out_shift=left/right`, `in_shift=` | left = highest bit first. Without it: right, lowest bit first |
| `autopull=n`, `autopush=n` | the queue is used by itself after n bits |
| `timeout=16ms` (or ticks) | the limit of instructions with `timed`, then error 1 |
| `crc=width:polynomial:start[:inverted]`, `residue=`, `crc_pins` | the CRC unit. `crc_pins`: every IN and OUT of one pin goes through it |
| `line=PIN line_tx=PIN bit_rate= sample=75% stuff=none/can/usb/hdlc`, `nrzi diff resync fall_only check` | the line unit: follows the sender's clock, codes and stuffs bits |
| `watch=PIN,PIN` | pins for `wait change` |
| `far` | more than 32 words: jumps reach all 64, with a delay of at most 15 |
| `jmp_low`, `jmp_line` | JMP PIN jumps at 0, or looks at the line unit |
| `tolerance=5%` | how far a time in `[ ]` may be off |

## Instructions

| Text | What it does |
|---|---|
| `jmp [cond] label` | cond: `!x` `x--` `!y` `y--` `x!=y` `pin` `!osre`. `x--` tests, then counts down |
| `wait 0/1 gpio PIN`, `wait 0/1 pin PIN [timed]`, `wait 0/1 irq 0` | `gpio` any pin, `pin` counts from `in=`. Names or numbers |
| `wait change [timed]`, `wait bit [timed]` | a watched pin changed; the next bit of the line unit |
| `in source n` | source: `pins x y null line status isr osr`, 1 to 16 bits into ISR |
| `out destination n` | destination: `pins x y null pindirs pc isr line`, from OSR |
| `push [noblock] [timed]`, `pull [noblock] [timed]` | ISR to the receive queue, transmit queue to OSR |
| `mov destination [~ or ::]source` | `~` inverts, `::` reverses. Destinations `pins x y pc isr osr`, sources also `null crc status` |
| `set pins/x/y/pindirs value` | 0 to 31 |
| `ldi x/y/isr/osr value` | 16-bit constant, two words |
| `irq n`, `irq clear n`, `irq wait n` | flag 0 or 1 |
| `crc start`, `crc check`, `line rx`, `line tx`, `clear_events` | the CRC and line units |
| `report n`, `error n` | report a code and go on, or stop |
| `nop` | |

- `label:` marks an address, `start:` is the first instruction. `.wrap_target`, `.wrap` and `.error` mark the loop and the error handler. Without marks
  the whole program is the loop.
- `out pins`, `mov pins` and `set pins` need `out=` or `set=` in the first line of the program, so that no pin moves by accident.
- **An open-drain pin**: use `pindirs`. 1 pulls the line low, 0 lets it go.
- `side 0` or `side 1` at the end sets the side pin in the same tick. With `side=` every instruction needs it.

**Delays.** `[6]` waits 6 ticks more, as on other chips of this kind. `[400ns]` means that the instruction lasts 400 ns in all. The compiler counts the
ticks for the chosen chip, prints the time it made, and refuses if it is too far off. `[400ns-1]` leaves one tick for a neighbour, `[400ns-jump]` leaves the
time of a taken jump. The most is 32 ticks (`far` jumps 16, with side-set 16 or 8).

**The extra clock.** On the 60 MHz chip a taken jump without a delay lasts 2 clocks when the tick is one clock, because the program is in SRAM. The listing
warns about the lines. `-jump` in a time takes it into account. Computed jumps (`mov pc`, `out pc`) have it too, without a warning.

## What is checked

1. Units, names, directions, widths, every word of an instruction. 2. One owner per pin and per queue end; the message names both. 3. Rates: the nearest
divider must be inside the tolerance, minimum times are rounded up. 4. Program size, labels, jump targets. 5. A route needs a user at both ends, and its
output must be faster than an input that cannot wait. 6. A filter must be shorter than half a bit. 7. ACK bits must not go into a CRC.
Then `verify.py`, which shares no code with the compiler, reads the image back and checks it again.

Not checked: whether the program does what you mean, and the time of a path through several instructions.

| Code | Example |
|---|---|
| `E_ASM_05` | `set foo 1`: no destination 'foo', one of pins, x, y, pindirs |
| `E_ASM_08` | this instruction can last at most 32 ticks = 32000 ns here, 40 are asked. Put a 'nop [...]' behind it, or use a longer tick |
| `E_PIN_04` | pin 8 already used by data of spi_tx, also requested by SM0 |
| `E_PIN_08` | 'out pins 2': the program has no out=, so it does not say which pin that is |
| `E_TIME_03` | tick=30ns: the nearest rate is +44.0 % off, outside 1 % |
| `E_TIME_08` | [30ns]: one tick is 20.83 ns, the nearest time is 20.833 ns, outside 5 % |
| `E_STORE_01` | 66 words with the handler and constants, available 64 |
| `E_GUARD` | guard 1 has no sticky event that could be consumed |
| `E_CRC_02` | ACK would be included in the protected data stream |
| `E_RATE_01` | 23041 words/s come in but only 5990 can go out |

`test_v3c.py` has a wrong description for each kind of message, and damages the examples at random: the compiler may refuse them, but never crash.

## Not supported by the compiler

- The second set of watermarks (register `0C09`) and the breakpoints (`0500` to `0502`). Use the registers directly (`docs/v31.md`). `attention` covers the usual watermarks.
- Receiving with a stream, and frames that start with a signal of the sequencer. The registers exist, but this chip has no sequencer.
- The Ethernet unit of `v31_eth60`, and the units that only older or larger versions of the chip have.

## Loading

`runtime/loader.py` does the seven steps probe, quiesce, load, configure, prepare, start, finish. It is a set of generators that yield one SPI
transaction at a time, so the same code runs in the simulation and over the ESP32 bridge (`runtime/run_image.py`). It stops before the first write if
version, profile or clock do not fit, reads every program word and every V3 setting back, and keeps the old error and status words before it clears
them. Settings of the state machines (command `02`) cannot be read back in this chip: they stay unverified until the self-test of the image runs.
Words are never sent twice: after a refusal the loader knows exactly which ones were taken.

The image also lists the address of every label (`labels`). A host can use it to change a constant while the program runs: the constant of an `ldi` is the word after its label.
`usb_device.v3` gets its bus address this way.

## AI-written descriptions

A description may be written by a language model from a data sheet. It then goes through exactly the same compiler, checker and simulation. The model
never writes settings or hex itself. What a person must check is in `docs/verification.md`.
