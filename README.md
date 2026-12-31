# PIO shared-path experiment

This independent variant of [V3.2 at ea49311](https://github.com/Siddhartha-1234/PIO_Architecture/tree/ea49311) asks whether two programmable machines and one configurable Manchester and CRC path can replace the transmit demonstration in the dedicated Ethernet unit. Start with the [Basys 3 and ESP32 lab](fpga/README.md), [results](docs/results.md), [layout at 60 MHz](docs/shared_layout.md) and [manual ASIC trial](docs/gds_trial.md).

| Resource | Original V3.2 | Experiment |
|---|---|---|
| Program store per machine | 64 × 16 SRAM | Same |
| Optional upper 16 bits | Addresses 0–7, in flip-flops | Addresses 0–63, in a second 64 × 16 SRAM |
| Guard table | 8 rows | Same 8 rows, including unconditional row 0 |
| Timing | 60 MHz and two fractional dividers | Same ASIC setting, separate 40 MHz board profile |
| Ethernet | Dedicated TX and RX | Software sets prefix, length, fill and FCS on a reusable transmitter. No Ethernet RX or link pulses. |

```text
Host SPI ──┬─► program SRAM + guard extensions ─► SM0 and SM1 ─► pins
           ├─► configurable timers, shifters, events and FIFO routing
           └─► TX FIFO ─► prefix / data / fill ─► Manchester ─► pins
                              └─► shared CRC ─► trailer ─┘
```

The 10 Mbit/s result is a digital waveform test. Change the settings to send a different frame with CRC-8. Then replace the PIO program to drive a 24-channel TLC5947 without a peripheral-specific RTL change. All three run on the same build. See [registers and instruction layout](docs/shared.md).

## Write your own protocol

One text file per protocol, compiled for this chip with `python -m v3c FILE.v3 --target shared60` (in `tools/`). The guide is `docs/v3c.md`, programs for UART, SPI, I2C,
CAN, SWD, JTAG, 1-Wire, PS/2, WS2812, DHT22, TLC5947 and for sending Ethernet frames are in `examples/`.

## Reproduce in Linux

Install Python 3.11+, make, Icarus Verilog and its VPI utilities. Run from the repository root.

```bash
python3 -m venv .venv
source .venv/bin/activate
python -m pip install -r test/requirements.txt
python tools/test_v3c.py
python test/unit_frame/run_crc.py
(cd test && make -B && python -m cocotb_tools.check_results results.xml)
for f in 40 60; do
  (cd fpga/sim && BOARD_MHZ=$f SAVE_WAVES="$PWD/../../captures/sim$f" make -B && python -m cocotb_tools.check_results results.xml) || exit 1
done
```

For a shorter run set `COCOTB_TEST_MODULES=test_shared,test_sram,test_v32` on the test make command. With the IHP PDK installed, export PDK_ROOT and add `SRAM=yes` for the functional foundry models. Review skipped and early-return cases in the log alongside the XML.

The FPGA setup adapts [Siddhartha's board project](https://github.com/Siddhartha-1234/FPGA_PIO_archichecture/tree/6592ae2). Older documents retained here describe upstream builds. Use this README and the linked experiment guides for the actual pinout, capabilities and results. The GDS workflow requires a manual start. No change to the original project is needed to try this experiment.
