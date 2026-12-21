# v3c: from a protocol description to a chip image

No HDL synthesis: the compiler writes program words and settings for the chip that already exists. It needs only Python 3.10 or later.

```
PYTHONPATH=tools python -m v3c examples/uart_to_spi.v3 -o out
```

writes `out/uart_to_spi.image.json` (for the loader), `.lst` (to read) and one `.hex` file per program. If anything is wrong it writes nothing
and prints one message with a code and the source line.

## Language

One statement per line, `#` starts a comment. Quantities need a unit: `1MHz`, `115200baud`, `500ns`, `24clk`.

| Statement | Meaning |
|---|---|
| `target v3_compact` | which chip (`targets/*.json`): `v3_compact`, `v3_b1`, `v21` |
| `clock 48MHz` | optional, checked against the target |
| `pin NAME number in / out / inout / opendrain` | names a pin |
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
| `program sm0 [clkdiv= / baud= ticks= in= out= set= side= jmp_pin= autopull= autopush= crc=w:poly:init timeout= ...] [far] [jmp_low] [crc_pins]` ... `.end` | a program in text |

Instructions are those of `docs/info.md` in lower case: `wait 0 pin 0 timed`, `in pins 1 [6]`, `jmp x-- loop`, `ldi y 0x2D80`, `mov pins ~x`, `crc check`,
`line rx`. `label:` marks an address; `start:` is the first instruction. `.wrap_target`, `.wrap` and `.error` mark the loop and the error handler.

## What is checked

1. Units, names, directions, widths. 2. One owner per pin and per queue end; the message names both. 3. Rates: the nearest divider must be inside the
tolerance (1 % unless given), minimum times are rounded up. 4. Program size with constants and handler. 5. A route needs a user at both ends, and its output
must be faster than an input that cannot wait. 6. A filter must be shorter than half a bit. 7. ACK bits must not go into a CRC.
Then `verify.py`, which shares no code with the compiler, reads the image back and checks it again.

| Code | Example |
|---|---|
| `E_PIN_02` | pin 15 is input-only, requested as data of s |
| `E_PIN_04` | pin 8 already used by data of spi_tx, also requested by SM0 |
| `E_ROUTE_04` | TX1 out already used by spi_tx, also requested by SM1 |
| `E_TIME_03` | 7 MHz requested, nearest legal rate 8 MHz is +14.3 % off |
| `E_STORE_01` | 66 words with the handler and constants, available 64 |
| `E_CRC_02` | ACK would be included in the protected data stream |
| `E_RATE_01` | 23041 words/s come in but only 5990 can go out |

`tools/test_v3c.py` has a wrong description for each message.

## Loading

`runtime/loader.py` does the seven steps probe, quiesce, load, configure, prepare, start, finish. It is a set of generators that yield one SPI
transaction at a time, so the same code runs in the simulation and over the ESP32 bridge (`runtime/run_image.py`). It stops before the first write if
version, profile or clock do not fit, reads every program word and every V3 setting back, and keeps the old error and status words before it clears
them. Settings of the state machines (command `02`) cannot be read back in this chip: they stay unverified until the self-test of the image runs.
Words are never sent twice: after a refusal the loader knows exactly which ones were taken.

## AI-written descriptions

A description may be written by a language model from a data sheet. It then goes through exactly the same compiler, checker and simulation. The model
never writes settings or hex itself. What a person must check is in `docs/verification.md`.
