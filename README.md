# PIO-style programmable protocol engine

The basic engine for the Jane Street Protocol Emulator ASIC entry (Tiny Tapeout, IHP sg13cmos5l, 8x4 tiles).

- `src/` holds the RTL. `tt_um_SiddMadeUp_pio.v` is the top module.
- `test/` holds the cocotb tests. Run `make -B` in `test/`.
- `docs/CODE_EXPLAINED.md` explains every file and every block of code.
- `docs/info.md` is the Tiny Tapeout datasheet page.

Status (17 Dec 2026): Verilator lint is clean. RTL tests pass 11/11 (17 Dec: MISO hold-time fix in spi_host.v,
found on the FPGA). The harden below is from 16 Dec, BEFORE that fix: re-run it. First local harden (8x4, 50 MHz) was clean:
14,337 standard cells, 17.9 % utilisation, setup slack +4.30 ns, hold slack +0.11 ns, 0 DRC / LVS / antenna.
Gate-level tests pass 10/10. See `docs/flow_runs.md`. The GitHub Actions precheck has not run yet.
