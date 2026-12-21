# Verification of version 3

SIM = simulation, LOCAL = our own layout run, HW = on the FPGA board. Code: RTL fingerprint `eb8baa8e23c7ff06` (sha256 of the sha256 list of `src/*.v`).

## What was run on the final code (21 Dec 2026)

| Check | Result |
|---|---|
| Lint (Verilator -Wall), both builds (full, `V3_NO_FABRIC`) | clean |
| Tests of version 2.1, only the version number edited | 49 / 49 (SIM) |
| New tests: `test_v3` 13, `test_v3_fabric` 13, `test_random_v3` 1, `test_parity` 2, `test_images` 6, `test_heldout` 1 | 36 / 36 (SIM) |
| Compiler | 39 wrong descriptions refused with the right message, examples reproducible |
| Layout, 8x4, 48 MHz | 42,062 cells, 56.0 % used, setup +4.18 ns (slow corner), hold +0.10 ns, 0 setup, hold, slew, capacitance, DRC and LVS errors, **1 antenna violation**, 327 fan-out notes, 17.0 mW estimated (LOCAL) |
| Gate-level tests on the layout netlist, no wire delays | 83 / 83 |
| FPGA builds (Vivado) | V2.1 +2.35 ns, B1 +1.95 ns, full version +0.18 ns setup slack; 4,390 / 5,117 / 6,857 LUTs |

Run on the RTL shortly before the last cleanup or on the same RTL: 18 of 18 protocol cards, 3 new cards with the CRC in the engine, 4 of 4 tests of the
FPGA wrapper, random test with 15 seeds of 60,000 clocks.

## How far the tests can be trusted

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
| No drift | `test_deadlines`: 2,000 periods |
| One step = one instruction, side effects once | `test_break_and_step`, `test_step_equals_running` |

## Not done, or weak

- **Nothing of version 3 has run on the board.** No real devices, no real PC on USB, no decoding with an independent logic analyzer.
- The model, the RTL and the tests have the same author. A shared misunderstanding of the plan would not show.
- The random test does not cover the SPI command parser; directed tests do.
- The plan asks for 10,000 deadline periods; the test runs 2,000.
- Settings written with command `02` cannot be read back.
- Gate-level tests have no wire delays; timing rests on the static analysis.
- The full FPGA build has only 0.18 ns of slack.

## Use of AI

The RTL of version 3, the model, tests, compiler, loader and documents were written by an AI assistant (Claude) from a plan approved by the team. What
judged them is deterministic: simulators, formal tools, the layout flow and its checks. Mistakes that these checks found in the AI's own work: a word lost in
`loader.read()`, three errors in the CRC cards, a wrong mask in the model, and four gaps in the tests.
