# PIO-style programmable protocol engine

The basic engine for the Jane Street Protocol Emulator ASIC entry (Tiny Tapeout, IHP sg13cmos5l, 8x4 tiles).

- `src/` holds the RTL. `tt_um_SiddMadeUp_pio.v` is the top module.
- `test/` holds the cocotb tests. Run `make -B` in `test/`.
- `docs/CODE_EXPLAINED.md` explains every file and every block of code.
- `docs/info.md` is the Tiny Tapeout datasheet page.

Status (20 Dec 2026): **version 2.1** (simulation and a clean local layout, see docs/flow_runs.md; no FPGA run yet): fast writes, read-back of programs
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
