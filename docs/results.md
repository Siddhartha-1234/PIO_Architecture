# First tests of the shared packet sender (29 December 2026)

These are the numbers of the design study, before the guards moved into SRAM. The current results are in [verification](verification.md), [layout](shared_layout.md) and [board tests](board_results.md).

## Digital tests

| Check | Observation |
|---|---|
| Icarus with IHP functional SRAM models, 60 MHz | 18/18 focused tests passed, including guard slot 63 on both machines, fractional timing, CRC, loader, memory and shared TX. |
| Mapped functional simulation | 18/18 on the IHP synthesized netlist including compilation and SPI readback at slot 63. No routed delays. |
| Regression of the study at commit 74374c7 | 128 exercised passes out of 138 named cases. Six old 48 MHz compiler cases returned early. Four others require absent sequencer, validation buffer, pulse or extra timer/shifter hardware. The later compiler change adds a separate guard test. |
| Independent CRC polynomial checks | 256/256 across widths 1–32, four lengths and two outcomes. |
| Compiler | Compiler suite passed. The shared60 target checks the clock, features and guard capacity. |
| Ethernet TX | Minimum frame plus 1,514-byte body with timed quad SPI refills at 60 MHz passed sample comparison. The Python reference computes FCS with zlib. |
| Basys wrapper | 2/2 scenarios passed at 40 MHz and 2/2 at 60 MHz. Each profile exercised all 128 wide addresses, four waveform cases and reconfiguration without board reset. |
| ESP32 | The bridge sketch compiled for esp32:esp32:esp32 with core 3.3.6. No device was flashed. |

The 40 MHz [guard](waveforms/sim_guard.html), [Ethernet](waveforms/sim_ethernet.html), [CRC-8](waveforms/sim_crc8.html) and [TLC5947](waveforms/sim_tlc5947.html) HTML files are **simulated**. Download and open locally. The tests use clock model stubs, drive SPI and UART trigger commands, check the output pins and replay all 8192 samples from the analyzer RAM through the host parser. They stop the UART dump early. Serial transport, ESP32 wiring and physical pin timing require the [board procedure](../fpga/README.md).

## ASIC synthesis estimate

The same local 60 MHz IHP synthesis configuration produced the following standard-cell estimates. Both reports exclude the area of the two identical 64×16 SRAM macros.

| Source | Standard-cell area in µm² | Resettable flip-flops (dfrbpq_1) |
|---|---:|---:|
| Original V3.2 | 541,073 | 4,864 |
| Shared path | 645,045 | 6,578 |

The net increase is **19.2%**. The extra 112 guard halves add 1,792 stored bits plus selection logic, outweighing the removal of the dedicated block. The shared path design synthesized with zero unmapped cells. See the reports of the [baseline](synthesis/baseline.rpt) and the [new design](synthesis/shared.rpt). Routed utilization, timing and DRC must be measured separately. This is the version with guards in flip-flops. See below for the one with guards in SRAM.

## Guards in SRAM (follow-up)

The comparison suggested above was made: the guard halves are now in two more 64×16 SRAMs. Synthesis with the tools and settings of the GitHub job (LibreLane 3.1.0), standard cells without the macros:

| Version | Standard cells in µm² | Resettable flip-flops | SRAM macros (15,240 µm² each) | Sum in µm² |
|---|---:|---:|---:|---:|
| V3.1 (commit 205e44d, guards on 8 words, Ethernet unit) | 477,475 | 4,266 | 2 | 507,956 |
| Shared path, guards in flip-flops | 660,756 | 6,617 | 2 | 691,237 |
| Shared path, guards in SRAM | 518,421 | 4,537 | 4 | 579,383 |

These are synthesis numbers. Placement, routing and timing are in [shared_layout.md](shared_layout.md).

## FPGA implementation

OpenXC7 20261218 with seed 1 estimated 49.46 MHz after routing the 60 MHz profile, which missed timing. A separate 40 MHz image reached an estimated 49.60 MHz with seven unsupported XDC warnings and zero route errors. See [route excerpt](../fpga/prebuilt/route.txt) and [SHA-256](../fpga/prebuilt/SHA256SUMS). This is an open-source timing estimate. Later, Vivado 2026.1 met 60 MHz with the guards in block RAM (setup +0.315 ns, hold +0.044 ns), and that build passed on the board: see [shared_layout.md](shared_layout.md).

At 40 MHz, two clocks per half-bit give a 50 ns half-bit. At 60 MHz, three clocks give the same interval. The board test preloads the short frame. Sustaining the long frame requires a faster source than the PC serial bridge. The digital transmit checks exclude cable signaling, link pulses, RX, traffic scheduling, line-driver circuitry and network interoperability.
