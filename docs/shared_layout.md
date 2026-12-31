# Shared path with four SRAMs: layout at 60 MHz

LOCAL = our own run of the Tiny Tapeout flow (LibreLane 3.1.0, the tools of the GitHub job). GITHUB = the `gds` workflow. HW = on the FPGA board.

## What was changed to make it fit

| Problem | Change | Effect |
|---|---|---|
| Guards of 64 words need 2,048 flip-flops. The unchanged design is overbooked in global routing: 7,231 overfull spots, 0 is needed | Guards in two more 64x16 SRAMs (`src/prog_mem.v`) | 518,421 um2 of cells instead of 660,756 (synthesis); 1,025 overfull spots |
| All 40 supply lines of each SRAM ran over the full chip height, with vias in every cell row | Most of them end 45 um above the SRAM (`odb_sram_stripes.py`) | 86 overfull spots |
| The remaining spots | Placement density 68 % | 5, then 0 with the settings below |
| Hold time at the SRAM pins. The SRAM needs its inputs stable for a long time after the clock edge | 1. The clock reaches the SRAMs earlier (`odb_sram_clock.py`, step `Project.ShortenSramClock`). 2. The host signals pass a register on the falling clock edge in front of the SRAM pins (`src/prog_mem.v`) | Data for the SRAM changes half a clock away from the edge that reads it |
| The router sent clock wires on detours of up to 2.7 times their length | The router keeps 2 % of the wiring free, placement still 10 % (`GRT_ADJUSTMENT` in `src/config.json`, step `Project.PlaceWithReserve`) | Hold margin before detailed wiring +0.073 ns instead of -0.057 ns |

**The falling-edge registers: no difference in behaviour was found.** A host write reaches the SRAM pins half a clock later, still before the rising edge at which the SRAM reads them. Evidence: the full test suite, also with the IHP SRAM model, and a comparison of old and new with Yosys. That comparison covers only the first 12 half clocks after a reset (longer ones ran into the time limit), so it is not a complete proof. It does find two wrong versions made on purpose.

## Result

One run from scratch with the settings in this repository (LOCAL, 30 Dec 2026, run `shsram_H`, commit `3af9a2d`, 16.667 ns):

| | This version | Chip before it (`205e44d`, V3.1 with Ethernet receive) |
|---|---|---|
| Setup reserve, slow corner (1.08 V, 125 C) | **+1.41 ns** | +0.20 ns |
| Hold reserve, fast corner (1.32 V, -40 C) | **+0.065 ns** | +0.059 ns |
| Setup and hold violations, all corners | 0 / 0 | 0 / 0 |
| Wiring errors, antenna errors, LVS errors | 0 / 0 / 0 | 0 / 0 / 0 |
| Tiny Tapeout precheck, run locally | 10 of 10 | 10 of 10 |
| SRAMs | 4 | 2 |
| Standard cells, utilisation | 44,752, 61.6 % | 40,587, 54.4 % |
| Slow signals (limit exceeded), slow corner | 33 | 4 |

All 224 supply pins of the four SRAMs are on the right net, and every supply wire there has at least 12 vias.

**GITHUB, 30 Dec 2026, commit `dd82e08`: layout, precheck and gate-level tests pass** (138 passed, 2 random tests skipped, 0 failed). Its layout has the same numbers: 0 setup and hold violations, highest clock 65.5 MHz at the slow corner (1.41 ns in reserve at 60 MHz), 33 slow signals, 3 loads over the limit.
The layout job took 4 h 23 min. A second run of the same files was stopped by GitHub's limit of 6 hours, during antenna repair. So a run can fail only because of a slow machine: start it again.

## Checks of this Verilog

| Check | Result |
|---|---|
| Chip test suite at 60 MHz, simple memory model (SIM) | 146 of 146 pass, 4 of them check nothing (blocks that this version does not have) |
| The same with the IHP SRAM model (SIM) | 146 of 146 pass, the same 4 |
| Both random tests with 6 more seeds each, IHP SRAM model (SIM) | 12 of 12 pass |
| `read_valid` looked up with the stored address, proof with Yosys | 704 of 704 points equal |
| Gate-level tests on the netlist of this layout (LOCAL) | 144 of 144 pass, 4 of them check nothing. 3 were repeated: the local test script did not give them the folder `examples` at first. The two random tests need the Verilog and are left out, as on GitHub |
| Protocol cards of the FPGA project at 60 MHz (SIM) | 38 of 38 pass; the Ethernet receive card does not apply |
| FPGA build for the Basys 3 at 60 MHz (Vivado 2026.1, LOCAL) | timing met: setup +0.315 ns, hold +0.044 ns |
| Basys 3 with an ESP32 at 60 MHz, 31 Dec 2026 (HW) | 45 of 45 protocol cards pass; packet tests pass (128 wide words, guard, Ethernet frame sent, CRC-8, TLC5947); program memory test passes, also after a reset. The FPGA uses its own RAM in place of the IHP SRAM. Without an Ethernet cable or partner |

**Test change:** the two random tests used to change the registers of the host at the falling clock edge. The chip changes them at the rising edge. With the new registers the old way gives false errors, so the tests now change them just after the rising edge. Old and new Verilog pass.

## Known weak points

- **33 slow signals at the slow corner.** 31 are at SRAM input pins (0.60 to 0.83 ns, limit 0.595), one at the enable of a clock gate and the gate that drives it (2.71 ns, limit 2.51). At the typical corner 8 are left. Above the limit the tool extrapolates the delay table, so the margin there matters. Measured on the finished layout: the SRAM address pins over the limit have at least 3.0 ns setup (slow corner) and 0.34 ns hold (fast corner) in reserve, the read enable, write enable and data pins at least 6 ns of both, the clock gate 5.9 and 0.9 ns. The wires are longer than estimated when the tool sized the drivers. The version before has 4 of them. Cure for a later layout: stronger drivers at these pins.
- 3 outputs drive slightly more load than their limit (the worst 0.349 pF, limit 0.300).
- Hold margin at the fast corner is small, as in the version before. It includes 0.25 ns of clock uncertainty.
- Magic reports overlaps in the metal around each SRAM, at the end of the supply pins. They come from the macro's own drawing and appear in the version before too. The design rule check of the precheck (KLayout, on the finished GDS) passes.

## Reproduce

`src/config.json` and the two plugin files hold every setting. No option has to be given by hand. Run the `gds` workflow, or the local flow with LibreLane 3.1.0.
