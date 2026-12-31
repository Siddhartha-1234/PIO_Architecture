> **Old version.** This page describes V3.2 (branch `experiment/v3.2`), the version before the submitted chip. For the chip in this repository start at the [README](../../README.md).

# V3.2 GDS and timing at 60 MHz

## Choose the settings for the build environment

[The default configuration](../../src/config.json) matches [the passing GitHub build at f6511b0](https://github.com/Siddhartha-1234/PIO_Architecture/actions/runs/52311648744). Its GDS, precheck, gate tests and viewer jobs passed. It ran LibreLane 3.1.0 with IHP Ciel revision `e73adb4045731ddec21634146d536380057f6a26`. The [cfd82ec GitHub run](https://github.com/Siddhartha-1234/PIO_Architecture/actions/runs/52344362116) used the same RTL, workflow, clock and PDK. Comparing the resolved configurations showed two differences, both in post-global-route repair.

| Build | First repair | Hold target | Setup slack | Hold slack | Routing errors |
|---|---|---:|---:|---:|---:|
| GitHub f6511b0, default | Hold | 80 ps | +0.5069 ns | +0.0447 ns | 0 |
| GitHub cfd82ec, rejected | Setup | 150 ps | −0.7855 ns | +0.0362 ns | 4 |
| Local dev4, rejected | Hold | 80 ps | +0.7814 ns | −0.6051 ns | 0 |
| Local dev4, retained | Setup | 150 ps | +0.1102 ns | +0.0049 ns | 0 |

The failed cloud build had one slow-corner setup violation. The router reported shorts involving the second SRAM on Metal3 and Metal4. The passing GitHub layout used 58.2145% of the core and reported zero LVS and antenna errors. Its electrical warnings include 31 slew, 11 capacitance and 38 fanout violations. Check the reports for the exact GDS selected for release. Never mix timing or verification results from different layouts.

## Local dev4 layout

The local IHP SG13CMOS5L 8 × 4 layout used RTL from `f6511b0` with the two local overrides shown below. It includes both 64 × 16 single-port SRAM macros, guarded execution, the fractional dividers, Ethernet, and the programmable frame monitor. The top module is `tt_um_SiddMadeUp_pio`.

## What closed timing

The RTL splits the FIFO transfer count update and registers the internal PIO and line data going into the frame monitor. An internal bit takes one additional unpaused clock to reach the monitor, with throughput of one bit per clock. GPIO sampling and the Ethernet bit clock do not use that pipeline.

With hold repair before setup repair and an 80 ps hold target after global routing, extraction gave +0.7814 ns setup and −0.6051 ns hold, with 124 reported hold violations across corners. Reusing the same global routing checkpoint, we ran setup repair first and increased the hold target to 150 ps. The 16.667 ns clock constraint, corner list and RTL stayed fixed. Detailed routing, antenna repair, parasitic extraction, STA and LVS were repeated. The actual minimum slack is much smaller than the repair target.

| Extracted corner | Worst setup (ns) | Worst hold (ns) | Setup / hold violations |
|---|---:|---:|---:|
| Slow, 1.08 V, 125 °C | +0.1102 | +0.3352 | 0 / 0 |
| Typical, 1.20 V, 25 °C | +6.1967 | +0.1741 | 0 / 0 |
| Fast, 1.32 V, −40 °C | +8.1589 | +0.0049 | 0 / 0 |

The worst setup path goes from SM0 `to_cnt[4]` to `q_ext[5]`. The worst hold path runs from SM0 `pend[5]` to `x[2]`. The fast SRAM timing library supplied with this design is characterized at −55 °C. Check the timing again on the exact layout chosen for submission. A 4.94 ps hold margin can disappear with small routing changes.

## Physical checks and remaining risks

- Reported utilization was 58.6775%. Detailed routing, antenna, critical disconnected pin and LVS counts were all zero. All 231 clock gates had CLK, GCLK and GATE connected.
- The initial grid check occurs before the custom SRAM stripe extension. OpenROAD `check_power_grid` on the final database separately confirmed continuity of VPWR and VGND. Voltage drop under load is a separate question.
- The tool reported 13 slew, 7 capacitance and 74 fanout violations. In particular, SRAM 1 data input 14 reached 0.6444 ns against 0.5952 ns at the slow corner. Inspect the electrical limits before release.
- Magic extraction reported 88 `obsm4` versus `metal4` overlaps at the abstract macro obstructions, identical in the two layouts. The inherited SRAM configuration leaves full GDS DRC to the Tiny Tapeout precheck. Check that report independently of route DRC and LVS.
- The local GDS SHA-256 is `564beb4b6801a1cfb12636d61708d7206d8f748f2fdd8d14d9a610582997f39f`. A clean GitHub build is a distinct layout. These figures apply only to the local layout. FPGA and physical Ethernet tests are deferred.

## Reproduce and verify the local dev4 run

Use the repository's [GDS workflow](../../.github/workflows/gds.yaml) for a clean build. The local run used LibreLane 3.1.0.dev4, Tiny Tapeout tools `0922544e6c7f6126047c3fba720b0437fa32a1b8` in `tt/` and Ciel IHP revision `89d42ee6d2fd9b50b86a1aada6fee6673c3e6008`. With that specific local toolchain installed, run the following from the repository root. The two command-line overrides apply only to this run. Keep the repository defaults for GitHub.

```bash
export PDK=ihp-sg13cmos5l LIBRELANE_TAG=3.1.0.dev4
tt/tt_tool.py --pdk "$PDK" --create-user-config
python -m librelane --pdk-root "$PDK_ROOT" --docker-no-tty --dockerized \
  --pdk-root "$PDK_ROOT" --pdk "$PDK" --run-tag v32_clean \
  -c GRT_RESIZER_FIX_HOLD_FIRST=false -c GRT_RESIZER_HOLD_SLACK_MARGIN=0.15 \
  --hide-progress-bar src/config_merged.json
```

Check `runs/v32_clean/final/metrics.json`, the `openroad-stapostpnr/summary.rpt` step and each corner's `checks.rpt`. Require nonnegative extracted setup and hold slack with no violations in every corner. Run Tiny Tapeout precheck against that build's GDS. In a disposable checkout, copy the final `.nl.v` into `test/gate_level_netlist.v` and run the following focused functional tests.

```bash
export V3_ROOT="$PWD"
cd test
BURST=10 GAP_SCK=2 PHASE=390 OFFSET=525 PRELOAD=4 \
  make -B GATES=yes FST=-none COCOTB_TEST_MODULES=test_v32,test_eth,test_eth_duplex
python -m cocotb_tools.check_results results.xml
```

Gate simulation here checks logic with the SRAM model. The timing numbers come from static analysis with extracted parasitics.
