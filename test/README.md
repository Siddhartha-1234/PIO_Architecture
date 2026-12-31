# Tests

They run on [cocotb](https://www.cocotb.org) and Icarus Verilog. Every test here drives only the pins of the chip, as a host and its devices would. What the results mean, and what is weak: [docs/verification.md](../docs/verification.md).

```bash
python3 -m venv .venv && source .venv/bin/activate
pip install -r test/requirements.txt          # and: sudo apt install iverilog make
cd test
make -B && python -m cocotb_tools.check_results results.xml
```

`make` ends without an error even if a test fails. The second command gives the real result.

One file only: `make -B COCOTB_TEST_MODULES=test_examples`. With the IHP model of the SRAM: `make -B SRAM=yes`, with `PDK_ROOT` set.

| File | Content |
|---|---|
| `test_datasheet.py` | the two examples of the datasheet, byte for byte |
| `test_examples.py` | compiled examples to the pins: UART, SPI in all modes, I2C, WS2812, DHT22 |
| `test_usb.py` | the compiled USB device, against a PC written from the USB rules: address, descriptors, mouse reports, damaged packets. The host is the C code of the ESP32, so this test needs gcc |
| `test_units.py` | compiled statements for the units: parallel receiver, match with numbers, packing, replay, frame monitor, Manchester, line stream, `do=` |
| `test_ethernet.py` | a program receives 10 Mbit/s Ethernet from a sender with its own clock, and while the chip sends |
| `test_devices.py` | sixteen more compiled protocols, each against a model of the device: HX711, I2S, PDM, BiSS C, SHT1x, UNI/O, I3C, SD card, camera, quadrature, HDLC, four infrared and CEC codes, SENT |
| `test_latency.py` | the reaction times in `docs/architecture.md`, counted in clocks at the pins |
| `test_packets.py` | compiled packets (Ethernet frame, CRC-8), counters, guards |
| `test_images.py`, `test_heldout.py` | more compiled examples, the loader and its refusals, the SSI encoder |
| `test.py`, `test_line.py`, `test_v21.py` | host commands, instructions, errors, resets, line unit (USB and CAN coding), side-set, autopull |
| `test_v3.py`, `test_v3_fabric.py`, `test_v31.py`, `test_parity.py` | timers, shifters, tables, routes, debugger, guards, counters |
| `test_v32.py`, `test_shared.py`, `test_sram.py` | clock fraction, CRC monitor, packet sender, program memory |
| `test_can_node.py`, `test_jtag.py`, `test_ps2.py`, `test_swd.py` | whole protocols against a model of the other side |
| `test_random.py` with `model.py`, `test_random_v3.py` with `model_v3.py` | random programs, settings and pins. Every register against a Python model in every clock. Longer: `make COCOTB_TEST_MODULES=test_random SEED=7 CLOCKS=400000` |
| `unit_*/run.sh` | single blocks. Some compare with an older version of the block from git, so they need a full clone |

**Gate level.** Copy the netlist of a layout to `gate_level_netlist.v`, then `make -B GATES=yes`. The `gds` workflow does this by itself. The random tests and the compiled examples are left out there.
