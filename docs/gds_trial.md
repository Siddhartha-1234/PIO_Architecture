# Manual GDS trial for Siddhartha

The [gds workflow](../.github/workflows/gds.yaml) is manual. Running it spends GitHub Actions minutes. This repository is private. A collaborator with write access can run it here, or use a separate private copy containing the hidden .github directory. Keep this experiment separate from the upstream design until the trade-off is measured.

1. In Actions, choose the latest main revision. Confirm the compiler and ASIC RTL tests, wrapper matrix and documentation jobs. Save the SHA. Read the test exclusions in [results](results.md).
2. Select **gds → Run workflow → main**. The Tiny Tapeout ttihp27a action builds an 8×4 IHP SG13CMOS5L design at 16.667 ns. It uses [info.yaml](../info.yaml), [config.json](../src/config.json), the two 64×16 SRAM macros and the supplied power-stripe plugin. Leave BOARD40 and FPGA_GUARD_RAM undefined. Keep timing and physical checks enabled.
3. After the GDS job, follow precheck and gate-level tests separately. Download the submission archive, GDS logs, precheck reports, gate test XML and console log. Save the PDK revision, LibreLane version, Git SHA, run link and bitstream SHA with the measurements.
4. Compare with the original [V3.2 branch](https://github.com/Siddhartha-1234/PIO_Architecture/tree/experiment/v3.2) using the same flow and corners. Compare synthesized cell area, routed utilization, setup and hold across corners, route DRC, LVS, antenna, precheck, slew, capacitance and fanout. Check SRAM power connectivity and both macro placements. A green workflow alone does not resolve electrical warnings.
5. Review the guard at address 63, both RAMs, bad packet rejection, FIFO starvation, CRC-8, Ethernet FCS, fractional timing and TLC5947 in the gate results. Check exclusions in the console. Reproduce failures at the same commit. If the placement fails, inspect congestion near SRAM and the upper guard storage. If timing fails, save the paths and corner before changing constraints or RTL.

## Decision to take back to the team

There are 1,792 extra guard storage bits in standard cells. Removing the Ethernet unit might not offset that cost. The trial gives up dedicated receive, link maintenance and simultaneous dedicated packet handling. Require physical FPGA evidence and decide whether TX-only coverage is sufficient before considering a merge. A 60 MHz RTL run and the 40 MHz FPGA image establish different things. Neither closes ASIC timing. No automatic upload to the competition or push to the upstream project is included.
