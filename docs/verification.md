> Historical reference from the upstream project. For this experiment use the [shared transmitter guide](shared.md) and [current results](results.md).

# Verification

SIM = simulation, LOCAL = our own layout run, HW = on the FPGA board.

## Compiler and example programs (29 Dec 2026)

| Check | Result |
|---|---|
| Wrong descriptions, `tools/test_v3c.py` | 148 of 148 refused with the expected message (31 Dec 2026) |
| Packets, counters and guards from the text to the pins, 60 MHz, `test_packets.py` | 6 of 6 (SIM). The settings of the Ethernet frame and of the CRC-8 packet are the same as in `test/packet_image.py`, which passed on the FPGA board. The compiled versions have not run on the board. Not part of the gate-level tests |
| Damaged examples, same file | 60,000 random ones: no crash, and everything accepted passes the second checker |
| Examples against the programs that passed on the board (`compiler/tests/test_cards.py`, needs the FPGA repository) | same words and settings at 48 and 60 MHz for UART, SPI (all modes, both roles), I2C, 1-Wire, PS/2, JTAG and SWD. Known differences: CAN has two more words that set its output to 1 before anything else, WS2812 has the times of the data sheet |
| From the text to the pins, 60 MHz, `test_images.py`, `test_heldout.py`, `test_examples.py` | 13 of 13 (SIM). `test_examples.py` is not part of the gate-level tests |
| A protocol from no plan: DHT22 | written only with `docs/v3c.md`. The first text was refused (a delay too long for one instruction), the second one worked. Sensor times from memory, model and program by the same author: no proof for a real sensor |

## Version 3.1

**On the FPGA board (HW, 24 Dec 2026):** the 48 MHz version (branch `v3.1`: guards and counters, no Ethernet) passes all 45 protocol cards.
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
| Official GitHub build | without SRAM (commit `fabff67`): failed, setup -0.63 ns. With SRAM: running on 26 Dec 2026, no result yet |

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

### Use of AI

The RTL of versions 3 and 3.1, the model, tests, compiler, loader and documents were written by an AI assistant (Claude) from a plan approved by the team. What
judged them is deterministic: simulators, formal tools, the layout flow and its checks. Mistakes that these checks found in the AI's own work: a word lost in
`loader.read()`, three errors in the CRC cards, a wrong mask in the model, and four gaps in the tests.
