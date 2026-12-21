# Verification of version 3

SIM = simulation, LOCAL = our own layout run, HW = on the FPGA board. Code: RTL fingerprint `36bd15b4071c6e65` (sha256 of the sha256 list of `src/*.v`).

## What was run on the final code (22 Dec 2026)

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
| No drift | `test_deadlines`: 10,000 periods, 2,000 at gate level |
| One step = one instruction, side effects once | `test_break_and_step`, `test_step_equals_running` |

## Not done, or weak

- On the FPGA board (22 Dec 2026, HW) all 25 protocols pass with version 3, and the cards for fast writes, CRC in the engine and the V3 bridge; 20 repeated runs passed. No real devices, no real PC on USB, no decoding with an independent logic analyzer.
- The model, the RTL and the tests have the same author. A shared misunderstanding of the plan would not show.
- The random test does not cover the SPI command parser; directed tests do.
- Settings written with command `02` cannot be read back.
- Gate-level tests have no wire delays; timing rests on the static analysis.
- The full FPGA build has only 0.18 ns of slack.

## Use of AI

The RTL of version 3, the model, tests, compiler, loader and documents were written by an AI assistant (Claude) from a plan approved by the team. What
judged them is deterministic: simulators, formal tools, the layout flow and its checks. Mistakes that these checks found in the AI's own work: a word lost in
`loader.read()`, three errors in the CRC cards, a wrong mask in the model, and four gaps in the tests.
