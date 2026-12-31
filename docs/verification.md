# Verification

What was checked on the submitted chip, how, and what is still weak. SIM = simulation, LOCAL = our own layout run, GITHUB = the official workflow, HW = on the FPGA board.

## The submitted chip

60 MHz, four SRAMs, commit `dd82e08` and later. The Verilog and the layout settings have not changed since that commit.

| Check | Result |
|---|---|
| Lint, Verilator `-Wall` | no message |
| Tests through the pins of the chip, 60 MHz | **192 of 192 pass** (SIM, 1 Jan 2027). 4 of them check nothing: they belong to blocks that this chip does not have |
| The same with the IHP model of the SRAM | 146 of 146 (SIM, 30 Dec, before the last 46 tests of compiler, datasheet, USB, Ethernet, reaction times and devices were written) |
| Random programs, settings and pins against a Python model, every register in every clock | equal: the two standard runs, and 12 more with other seeds (SIM) |
| Formal proofs, `formal/run.sh` | 6 of 6 pass (31 Dec 2026). Event bank and pin owner for any length, timer for 40 clocks, queue route for 20 clocks |
| Block tests, `test/unit_*/run.sh` | 8 of 8 pass (SIM, 31 Dec 2026) |
| Layout from scratch | 0 setup, hold, wiring, LVS and antenna errors (LOCAL and GITHUB). Setup reserve 1.41 ns at the slow corner, hold reserve 0.065 ns at the fast corner. **33 signals are slower than their limit and 3 loads are higher**, see [layout](shared_layout.md) |
| Tiny Tapeout precheck | pass (GITHUB), 10 of 10 (LOCAL) |
| Gate-level tests on the finished netlist | 138 pass, 2 skipped (GITHUB); 144 of 144 (LOCAL). Without wire delays: the timing rests on the static analysis |
| FPGA board, 60 MHz | [45 of 45 test cards, packet tests and memory test pass](board_results.md) (HW, 31 Dec 2026). With the block RAM of the FPGA in place of the IHP SRAM |

## The compiler

| Check | Result |
|---|---|
| Wrong descriptions, `tools/test_v3c.py` | 260 of 260 refused with the expected message |
| Damaged examples | 3,000 in each run of that test, 40,000 in one long run: no crash, and everything that was accepted passes the second checker |
| Second checker, `tools/v3c/verify.py` | reads each finished image back without using code of the compiler, and checks pins, queues, rates and limits again |
| From the text to the pins, 60 MHz | UART, SPI in all modes, I2C, USB, WS2812, DHT22, SSI, timers and routes, packets, guards, counters (SIM): `test_examples.py`, `test_usb.py`, `test_images.py`, `test_heldout.py`, `test_packets.py` |
| Parallel receiver, match with numbers, packing, replay, frame monitor, Manchester unit, line stream, counter and timer restart of an instruction | from the text to the pins (SIM): `test_units.py`, 13 tests. Ten errors were put into the compiler on purpose, one at a time: all ten were found |
| Receiving Ethernet with a program | `test_ethernet.py`, 4 tests (SIM): frames of 64 to 1518 bytes, 9.6 us apart, from a sender with its own clock (100 ppm off, every edge up to 8 ns early or late) and a CRC from zlib; 40 short frames with the same edges and up to 1000 ppm; a start in the middle of a frame, a wrong bit, a full queue; sending and receiving at once. With 10 ns some frames are lost (33 of 40 came through). As a control, the same program with one clock more or less of waiting loses most frames already at 6 ns |
| Sixteen more protocols from the text to the pins | `test_devices.py`, 16 tests (SIM), each with a model of the device: right data, and damaged data, a missing device or a clock that is off where the protocol has that. Slow protocols run up to 100 times faster than in real life: chip and model together, with the same program words |
| Examples against the programs that passed on the board | same words and settings for 19 protocols, compiled for `v31_eth60` ([list](board_results.md)). Known differences: CAN has two more words that set its output to 1 first, WS2812 has the times of the data sheet, NEC has more reserve between its two words. The infrared codes SIRC and RC5, CEC and SENT are other programs than on the board. The check needs the FPGA project |
| The Ethernet and CRC-8 packets | the settings are the same as those of `test/packet_image.py`, which passed on the board |

The compiled files themselves have not run on the board, except the UART to SPI bridge (card 34).

## Protocols that were not planned

The question behind the competition is whether the chip can do a protocol that nobody thought of when it was designed. Two trials, both without a change of the Verilog:

- **SSI encoder**: chosen after the version 3 blocks were frozen. [The whole trial](heldout/README.md), with the one real mistake it found (in our loader).
- **TLC5947** LED driver: written from the TI data sheet, runs on the board (HW). No real LED driver was connected.

A third trial was about the language guide, not about a new protocol: a DHT22 program written with nothing but the guide. The first text was refused (a delay too long for one instruction),
the second one worked (SIM). DHT22 itself was not new to us: a card that only listens to the sensor existed before. The sensor times are from memory, and the same author wrote model and program.

## Errors that the checks found

| Where | What | Found by |
|---|---|---|
| Chip | "Is this queue route set up correctly" looked at the route after the commit instead of before: wrong settings were never refused | block test |
| Chip | One loop variable in two `always` blocks: two drivers for one signal | the first layout. Two simulators had not noticed it |
| Chip | Hold time at the SRAM pins missed in several layouts | timing analysis. [How it was solved](shared_layout.md) |
| CAN program | The acknowledge was 125 clocks long on a long bus: the receiver followed its own edge | bus model |
| Loader | `read()` stopped at the first empty queue and lost a word that came later in the same transfer | SSI trial |
| NEC infrared program, also the one on the board | The work between the two words took as long as the shortest pulse allows. A remote with a clock 4 % too fast was not understood when bit 16 was 0 | `test_devices.py` |
| SENT program, before it was published | A long number was taken for the start of a frame, and the text promised 5 % clock tolerance where 1 % is right | `test_devices.py` |
| Compiler example `sync_receive` | A clock edge from before the select signal added a false bit | review, then a stricter test |
| Datasheet | The bytes of the SPI example were for the old 48 MHz clock | reading. Now `test/test_datasheet.py` runs the printed bytes |
| Block tests | Three of them had not been run since the program memory moved into SRAM, and failed. The benches were out of date, not the chip | running everything again for this page |

## What is weak

- **One author for both sides.** Partners like the CAN node, PS/2 keyboard, SWD target, USB host and the sensors are models or ESP32 programs of ours. A shared misunderstanding of a protocol would not show.
  No real device, no commercial analyzer.
- **The IHP SRAM exists only as a model and in the layout.** The FPGA cannot test it.
- Formal proofs of the timer and the route stop after 40 and 20 clocks. Packing and replay of a queue are only simulated.
- Planted bugs: 41 errors were put into version 3 on purpose, and all were found in the end (below). For the blocks added later this was not done.
- The random tests do not cover the SPI command decoder. Directed tests do.
- Settings written with command `02` cannot be read back.
- During a replay the transmit queue takes no words, but the fast write command (`0C`) answers as if it had taken them, because it looks at the fill level only. The replay itself is not disturbed, and the status
  byte is right. Found on 31 Dec 2026, not repaired: the Verilog stays as it was laid out.

## Use of AI

An AI assistant (Claude) wrote most of the Verilog of versions 3 and 3.1, the Python models, the tests, the compiler, the loader, the layout settings and the documents, from plans that the team approved. In the submitted chip it
also moved the guards into SRAM, closed the timing and updated the compiler. This statement does not cover the first design of the shared packet sender (commit `fdc8030`), which Dhruv Bhavsar made.

What decided whether something is right was never the AI: simulators, formal tools, the layout tools with their checks, and the board. Mistakes of the AI that these checks found are in the table above. More of them: a wrong mask
in the model, three errors in the CRC test cards, and four gaps in the tests that the planted bugs showed.

# Earlier versions

The rest of this page is the record of the versions before. Their numbers do not belong to the submitted chip.

## Version 3.1

**On the FPGA board (HW, 24 Dec 2026):** the 48 MHz version 3.1 (guards and counters, no Ethernet) passes all 45 protocol cards.
**The 60 MHz version with program memory in RAM (HW, 28 Dec 2026)** passes 44 of 45 protocol cards, the program memory test, and 20 of 20 Ethernet frames in a loop. The
FPGA has its own block RAM there, not the IHP SRAM. The 45th card had an image for 48 MHz only; its new 60 MHz image passes in simulation (SIM). The board results further below belong to version 3.

| Check | Result |
|---|---|
| Lint (Verilator -Wall), chip build and `V31_FULL` | clean |
| All tests through the pins, `V31_FULL` (every block built) | 121 / 121 (SIM) |
| All tests through the pins, Ethernet build at 60 MHz, clean copy of `main` (24 Dec 2026) | 124 / 124 (SIM), each test file in its own run |
| All tests through the pins, 60 MHz chip with SRAM, commit `205e44d` | 126 / 126 (SIM), with a register array and with the IHP SRAM model |
| Random tests against the model, 60 MHz chip with SRAM | equal for 60,000 clocks (SIM) |
| Layout of the 60 MHz chip with SRAM, commit `205e44d`, from scratch (LOCAL) | setup +0.20 ns (slow corner), hold +0.06 ns; 0 violations of setup, hold, LVS, routing, antenna and capacitance; 40,587 cells, 54.4 %. **4 slew violations** on SRAM inputs (worst 0.77 ns, limit 0.60 ns). Magic DRC is off for this chip; the design rules were checked with KLayout in the precheck |
| Gate-level tests on the netlist of this layout | 124 / 124 (SIM), with the IHP SRAM model. The two random tests are not part of it |
| Tiny Tapeout precheck of this layout, run locally | 10 / 10 (LOCAL) |
| All tests through the pins, chip build | 121 / 121 (SIM). Tests of blocks that the chip does not have end at once and count as passed |
| Unit tests in `test/unit_*` (route, sequencer and Manchester, shifter, timer, guard, host commands, pulses) | all pass (SIM) |
| Random test against the independent model, 9 seeds of 15,000 clocks | equal (SIM) |
| Formal (`formal/run.sh`) | no counterexample. Event bank and pin owner for any length; timer as in version 3 for 40 clocks, with any fraction and restart for 14; direct route for 20 |
| Layout of the Ethernet build at 60 MHz without SRAM, RTL of commit `f626804` (LOCAL) | setup +0.42 ns (slow corner), hold +0.09 ns; 0 violations of setup, hold, DRC, LVS, antenna, slew and capacitance; 39,961 cells, 53.6 %. The run went on from the saved steps of an earlier run with the same RTL |
| Gate-level tests on the netlist of this layout | 122 / 122 (SIM). The two random tests are not part of it; tests of missing blocks, and 6 tests without a compiler target at 60 MHz, end at once and count as passed |
| Official GitHub build | without SRAM (commit `fabff67`): failed, setup -0.63 ns. With SRAM (`205e44d`): layout, precheck and gate-level tests pass (26 Dec 2026) |

New protocol tests through the pins: a CAN node with acknowledge, arbitration loss, stuff errors and a wrong CRC (`test_can_node`), JTAG (`test_jtag`), PS/2 in
both directions (`test_ps2`), SWD (`test_swd`), HDLC and the other blocks (`test_v31`).

Errors that these checks found:

- In the chip: the check "is this queue route set up correctly" looked at the route after the commit instead of before, so wrong route settings were never refused.
- In the CAN program: the acknowledge became 125 clocks long on a long bus, because the receiver synchronised to its own edge.

What is weak:

- The formal proof of the route covers only the direct route of version 3. Packing, checked frames and replay are only simulated.
- Protocol partners (CAN node, PS/2 keyboard, SWD target, JTAG chain) are models by the same author.
- No planted-bug campaign was run for the new blocks. The one of version 3 is described below.

## Version 3

Code: RTL fingerprint `36bd15b4071c6e65` (sha256 of the sha256 list of `src/*.v`).

### What was run on the final code (22 Dec 2026)

| Check | Result |
|---|---|
| Lint (Verilator -Wall), both builds (full, `V3_NO_FABRIC`) | clean |
| Tests of version 2.1, only the version number edited | 49 / 49 (SIM) |
| New tests: `test_v3` 13, `test_v3_fabric` 13, `test_random_v3` 1, `test_parity` 2, `test_images` 6, `test_heldout` 1 | 36 / 36 (SIM) |
| Compiler | 39 wrong descriptions refused with the right message, examples reproducible |
| Layout, 8x4, 48 MHz | 41,401 cells, 55.7 % used, setup +6.49 ns (slow corner), hold +0.11 ns, 0 setup, hold, slew, capacitance, antenna, DRC and LVS errors, 324 fan-out notes, 17.1 mW estimated (LOCAL) |
| Gate-level tests on the layout netlist, no wire delays | 83 / 83 |
| FPGA builds (Vivado) | V2.1 +2.35 ns, B1 +1.95 ns, full version +0.18 ns, after the fixes of 22 Dec +0.96 ns setup slack; 4,390 / 5,117 / 6,857 LUTs |

Also on this RTL: 22 of 22 protocol cards (SIM), 4 of 4 tests of the FPGA wrapper (SIM), 400,000 clocks of the random test equal (SIM).
The LUT counts are from the version before the fixes of 22 Dec.

### How far the tests can be trusted

- **Independent model.** `test/model_v3.py` describes the behaviour in another way than the Verilog (bursts as coroutines, shifters as bit lists).
  `test_random_v3.py` compares it with the RTL in every clock under random settings, programs, pins, aborts and debugger commands.
- **Planted bugs.** 41 errors were put into the RTL one by one. In the first round 4 were not noticed and the tests were made stronger. Now 40 are caught
  by simulation and 1 (the move counter during a clear) by the formal proof only.
- **Formal** (`formal/run.sh`): event bank and pin owner for any length; timer for 40 clocks with small settings; route for 20 clocks. Bounded proofs say
  nothing about later clocks.
- **Held-out protocol:** `docs/heldout/README.md`.

| Property | Where |
|---|---|
| With V3 off nothing changes | the 49 older tests and `test_random.py` |
| A route moves every word once, in order; emptying clears both ends | `test_queue_route`, `formal/route.sv` |
| A command cut off after any bit does nothing | `test_cut_frames` |
| One owner per pin, open drain never drives a 1 | `test_ownership`, `formal/events.sv` |
| An edge is never lost by a clear in the same clock | `test_edge_events`, `formal/events.sv` |
| Exact number of clock edges, no short pulse | `test_plan_build_a`, `test_spi_modes`, `formal/timer.sv` |
| No drift | `test_deadlines`: 10,000 periods, 2,000 at gate level |
| One step = one instruction, side effects once | `test_break_and_step`, `test_step_equals_running` |

### Not done, or weak

- On the FPGA board (22 Dec 2026, HW) all 25 protocols pass with version 3, and the cards for fast writes, CRC in the engine and the V3 bridge; 20 repeated runs passed. No real devices, no real PC on USB, no decoding with an independent logic analyzer.
- The model, the RTL and the tests have the same author. A shared misunderstanding of the plan would not show.
- The random test does not cover the SPI command parser; directed tests do.
- Settings written with command `02` cannot be read back.
- Gate-level tests have no wire delays; timing rests on the static analysis.
- The full FPGA build has only 0.18 ns of slack.
