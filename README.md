# PIO-style programmable protocol engine

The basic engine for the Jane Street Protocol Emulator ASIC entry (Tiny Tapeout, IHP sg13cmos5l, 8x4 tiles).

- `src/` holds the RTL. `tt_um_SiddMadeUp_pio.v` is the top module.
- `test/` holds the cocotb tests. Run `make -B` in `test/`.
- `docs/CODE_EXPLAINED.md` explains every file and every block of code.
- `docs/info.md` is the Tiny Tapeout datasheet page.

Version 3 (`docs/v3.md`) adds hardware that moves data by itself: timers, shifters, logic tables, word matching, deadlines, input filters, edge
capture, a queue route and a debugger. Everything is off after a reset, and then the chip behaves as version 2.1.

- `spec/abi.yaml`: the interface as data. `targets/`: the chip variants.
- `tools/v3c/`: the assembler and compiler, from one text file to a chip image. **Write your own protocol: `docs/v3c.md`.** `runtime/`: the loader.
- `examples/`: UART, SPI (controller and target, all modes), I2C, CAN, SWD, JTAG, 1-Wire, PS/2, WS2812, DHT22 and more. `test/test_examples.py` runs them on the chip code.
- `formal/`: proofs of the small blocks. `variants/`: trials that are not in the submission sources (`docs/variants.md`).
- `docs/verification.md`: what was checked, how, and what was not.

**This is version 3.1 with Ethernet at 60 MHz and the programs in SRAM.** It has 10BASE-T transmit and receive (`docs/ethernet.md`), program words with a guard, two event
counters, compare with numbers, replay of a queue, HDLC stuffing and a four-wire host link (`docs/v31.md`). The program memory is one IHP SRAM (64 x 16) for each state machine.
A taken jump costs one more clock at full speed (`docs/info.md`).

**Status (26 Dec 2026, commit `205e44d`):** local layout at 60 MHz from scratch: 40,587 cells, 54.4 % utilisation, setup slack +0.20 ns (slow corner), hold slack +0.06 ns, 0 LVS /
routing / antenna violations, gate-level tests 124/124, local Tiny Tapeout precheck 10/10. Open: 4 inputs of the SRAMs get a slower edge than the limit of the SRAM (worst 0.77 ns,
limit 0.60 ns).
GitHub: gds, precheck, gl_test, test and docs pass. **On the FPGA board (28 Dec 2026, 60 MHz, with block RAM in place of the IHP SRAM):** 44 of 45 protocol cards pass, the
program memory test passes, Ethernet 20 of 20 frames in a loop from output to input (no real cable or partner). The 45th card was a compiled image for 48 MHz only.
It now has a 60 MHz image, which passes in simulation and has not run on the board yet.

Other versions: branch `backup-main-no-sram` (60 MHz, Ethernet, no SRAM, no guards and counters), branch `v3.1` (48 MHz, guards and counters, no Ethernet; all 45 protocol cards pass on
the FPGA), branch `v3` (version 3), tag `v1`.

Status of version 3: tests 85/85 in simulation, gate-level tests 83/83, clean local layout (22 Dec 2026): 41,401 cells, 55.7 % utilisation, setup slack +6.49 ns (slow corner), hold slack +0.11 ns at 48 MHz, 0 DRC / LVS / antenna violations. On the FPGA board (22 Dec 2026): all 25 protocols and the V3 cards pass.

Before: **version 2.1** (20 Dec 2026) (simulation and a clean local layout, see docs/flow_runs.md; no FPGA run yet): fast writes, read-back of programs
and registers, reset synchroniser, side-set, autopull, and a bus check for CAN. Everything new is off after a reset.
The RTL tests pass 49/49, including `test_random.py`: random programs compared with a Python model in every clock.
Local harden of 2.1 on 20 Dec (8x4, 48 MHz): 29,298 standard cells, 40.3 % utilisation, setup slack +6.65 ns (slow corner),
hold slack +0.10 ns, 0 DRC / LVS / antenna / slew / capacitance violations, gate-level tests 48/48.

Version 2.0, commit `29221e5` (two state machines, 64 private instructions each, 48 MHz, line unit with clock recovery,
NRZI, bit stuffing and CRC). Verilator lint is clean and the RTL tests pass 35/35. Local harden on 20 Dec (8x4, 48 MHz):
29,138 standard cells, 39.6 % utilisation, setup slack +2.87 ns (slow corner), hold slack +0.11 ns, 0 DRC / LVS / antenna / slew,
gate-level tests 35/35. On the FPGA, all 25 protocol tests pass
with the RTL before the last fix (bit timer restart after a transmission); the final RTL still has to run there.

Version 1 (git tag `v1`): first local harden on 16 Dec (8x4, 50 MHz) was clean: 14,337 standard cells, 17.9 % utilisation,
setup slack +4.30 ns, hold slack +0.11 ns, 0 DRC / LVS / antenna, gate-level tests 10/10. See `docs/flow_runs.md`.
The GitHub Actions precheck has not run yet.
