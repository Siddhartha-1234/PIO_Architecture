> **Old version.** This page describes V3.2 (branch `experiment/v3.2`) and the versions before it. File paths in it are from that time. For the chip in this repository start at the [README](../../README.md).

# PIO V3.2 · 60 MHz programmable protocol engine

[Architecture and registers](v32.md) · [Fractional divider example](../../examples/v32_fraction.v3) · [60 MHz SPI example](../../examples/spi_a5_60.v3) · [Integration tests](../../test/test_v32.py) · [Full-duplex host scheduling](duplex.md)

The default ASIC build combines compact guards and SRAM with the original digital 10BASE-T accelerator. V3.2 adds fractional PIO timing, a frame detector and a programmable 32-bit serial CRC monitor. The independent Manchester codec and line streamer are enabled beside Ethernet. SPI command 0A returns 32 hex. Use compiler target `v32_eth60`.

The [V3.2 GDS and timing report](v32_physical.md) compares both 60 MHz layouts. The defaults target GitHub’s LibreLane 3.1.0 build. Use the documented overrides for local 3.1.0.dev4 runs. This development build is based on upstream 4d7fec6. Physical results and FPGA counts for the earlier revisions below belong to those revisions only.

## Original project overview

The basic engine for the Jane Street Protocol Emulator ASIC entry (Tiny Tapeout, IHP sg13cmos5l, 8x4 tiles).

- `src/` holds the RTL. `tt_um_SiddMadeUp_pio.v` is the top module.
- `test/` holds the cocotb tests. Run `make -B` in `test/`.
- `docs/CODE_EXPLAINED.md` explains every file and every block of code.
- `docs/info.md` is the Tiny Tapeout datasheet page.

Version 3 (`docs/v3.md`) adds hardware that moves data by itself: timers, shifters, logic tables, word matching, deadlines, input filters, edge
capture, a queue route and a debugger. Everything is off after a reset, and then the chip behaves as version 2.1.

- `spec/abi.yaml`: the interface as data. `targets/`: the chip variants.
- `tools/v3c/`: the compiler from a protocol description to a chip image (`docs/v3c.md`). `runtime/`: the loader. `examples/`: descriptions.
- `formal/`: proofs of the small blocks. `variants/`: trials that are not in the submission sources (`docs/variants.md`).
- `docs/verification.md`: what was checked, how, and what was not.

## Upstream V3.1 history

**V3.1 with Ethernet at 60 MHz and SRAM.** It has 10BASE-T transmit and receive (`docs/ethernet.md`), program words with a guard, two event
counters, compare with numbers, replay of a queue, HDLC stuffing and a four-wire host link (`docs/v31.md`). The program memory is one IHP SRAM (64 x 16) for each state machine.
A taken jump costs one more clock at full speed (`docs/info.md`).

**Status (26 Dec 2026, commit `205e44d`):** local layout at 60 MHz from scratch: 40,587 cells, 54.4 % utilisation, setup slack +0.20 ns (slow corner), hold slack +0.06 ns, 0 LVS /
routing / antenna violations, gate-level tests 124/124, local Tiny Tapeout precheck 10/10. Open: 4 inputs of the SRAMs get a slower edge than the limit of the SRAM (worst 0.77 ns,
limit 0.60 ns). **This version has not run on the FPGA board yet.**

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
