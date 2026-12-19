# PIO-style programmable protocol engine

The basic engine for the Jane Street Protocol Emulator ASIC entry (Tiny Tapeout, IHP sg13cmos5l, 8x4 tiles).

- `src/` holds the RTL. `tt_um_SiddMadeUp_pio.v` is the top module.
- `test/` holds the cocotb tests. Run `make -B` in `test/`.
- `docs/CODE_EXPLAINED.md` explains every file and every block of code.
- `docs/info.md` is the Tiny Tapeout datasheet page.

Status (20 Dec 2026): **version 2** (two state machines, 64 private instructions each, 48 MHz, line unit with clock recovery,
NRZI, bit stuffing and CRC). Verilator lint is clean and the RTL tests pass 34/34. Version 2 has not been hardened and has not
run on the FPGA yet.

Version 1 (git tag `v1`): first local harden on 16 Dec (8x4, 50 MHz) was clean: 14,337 standard cells, 17.9 % utilisation,
setup slack +4.30 ns, hold slack +0.11 ns, 0 DRC / LVS / antenna, gate-level tests 10/10. See `docs/flow_runs.md`.
The GitHub Actions precheck has not run yet.
