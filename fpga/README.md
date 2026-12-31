# Basys 3 and ESP32 lab

Use a Digilent Basys 3 (XC7A35T-1CPG236C), a classic ESP32 DevKit, five jumpers, two data USB cables and Python 3.11+. The ESP32 passes SPI commands between Python and the FPGA. A separate UART in the FPGA sends captures to the PC. The ESP32 does not generate the test waveforms.

## 1. Wire with both boards off

| ESP32 | Basys 3 | Direction |
|---|---|---|
| GPIO5 | JA1 | Chip select, active low |
| GPIO18 | JA2 | SPI clock |
| GPIO23 | JA3 | MOSI |
| GPIO19 | JA4 | MISO to ESP32 |
| GND | JA5 | Common ground |

Use the connector labels on the board. Power each board from its own USB connection and use 3.3 V logic. Leave the power pins unconnected. Remove earlier loopbacks, including JC1 to JXADC1. Disconnect peripherals from JB, JC and JXADC. JC1–JC4 are outputs in this lab. The two Manchester outputs are digital test signals. **Never connect them directly to an Ethernet cable or a network port.**

## 2. Load the FPGA without Vivado

| Image in `prebuilt/` | What it is | On a board |
|---|---|---|
| `shared60.bit` | the Verilog of this repository at 60 MHz, as the chip. Vivado 2026.1, timing met (30 Dec 2026) | **passes everything, 31 Dec 2026**: [results](../docs/board_results.md) |
| `shared40.bit` | the first version of this design at 40 MHz, with the guards in flip-flops. Built with open tools only (29 Dec 2026) | not run by us |

**Use `shared60.bit`**, and `--mhz 60` in every later command. We loaded it with the Vivado hardware manager. The two ways below load it too, but we have not tried them with this image on a board.

Run from the repository root. Choose **one** JTAG method. Close programs holding JTAG. Set the board to USB power and turn it on. These steps replace the running FPGA design until power-off.

### Windows with the existing FTDI driver

Use the included script on a Windows PC with the Digilent FTDI D2XX driver. The verify command checks the bundled image offline. List identifies the board serial. Replace BOARD_SERIAL with the Basys USB serial, omitting the final A or B channel suffix. It is different from the COM number. Detect must recognize the XC7A35T before proceeding.

```powershell
py -m pip install -r fpga/requirements.txt
py fpga/tools/basys3.py verify
py fpga/tools/basys3.py list
py fpga/tools/basys3.py detect BOARD_SERIAL
py fpga/tools/basys3.py load BOARD_SERIAL
```

Look for INIT=1 and DONE=1. Press and release the centre button and move to step 3. The script loads `shared60.bit`, after a check of its checksum. For the other image add `--image shared40`.

### Standard openFPGALoader

Use the host that owns the USB cable with a working openFPGALoader installation.

```powershell
openFPGALoader -b basys3 --detect
openFPGALoader -b basys3 fpga/prebuilt/shared60.bit
```

This loads volatile FPGA configuration. Power cycling loses it. Do not add the flash option. Press and release the centre button once after loading.

### Build your own bitstream (not needed)

**60 MHz, with Vivado:** `vivado -mode batch -source fpga/build.tcl`. Only if the timing passes, load `fpga/out/pio_test.bit`.

**40 MHz, with open tools only,** on Linux with an OpenXC7 distribution containing Yosys, nextpnr-xilinx, the Artix-7 database, fasm2frames and xc7frames2bit:

```bash
export OPENXC7_ROOT="$HOME/.local/opt/openxc7-20261218"
BOARD_MHZ=40 bash fpga/build.sh
openFPGALoader -b basys3 fpga/out/shared40.bit
```

Review the final frequency and errors in `fpga/out/shared40.route.log`. The 40 MHz profile selects a different MMCM divider, reports 40000 kHz and permits two clocks per TX half-bit. Never use the 60 MHz timing settings with the 40 MHz image.

## 3. Prepare the ESP32 and identify ports

Install the Espressif ESP32 board package (tested compile with 3.3.6). In Arduino IDE open [pio_bridge.ino](esp32/pio_bridge/pio_bridge.ino) with both headers in its directory, select ESP32 Dev Module and upload to the ESP32. This replaces its sketch. Close the serial monitor. With Arduino CLI and that core installed, the equivalent steps are

```powershell
py -m pip install -r fpga/requirements.txt
py -m serial.tools.list_ports -v
arduino-cli compile --fqbn esp32:esp32:esp32 fpga/esp32/pio_bridge
arduino-cli upload -p COM6 --fqbn esp32:esp32:esp32 fpga/esp32/pio_bridge
```

Install pyserial even when using the IDE. Replace COM6 with the ESP32 port and COM7 with the Basys USB UART port. Identify them by plugging in one at a time. Linux users can use python3 and /dev/ttyUSB devices. The ESP32 uses 115200 baud. The FPGA analyzer uses 1000000 baud.

## 4. Probe first, then run the suite

```powershell
py fpga/tools/board.py --esp COM6 --mhz 60 --case probe
py fpga/tools/board.py --esp COM6 --fpga COM7 --mhz 60 --case all --out captures
```

The probe reads version 0x32, the clock, feature word 0x0EE5 and 64 wide addresses. The full run overwrites volatile programs and resets configuration between examples. Save any existing work first. To repeat a single test, replace `all` with a case name.

| Case | Pass criterion |
|---|---|
| ram | Writes and reads a unique 32-bit pattern at all 128 addresses. No capture required. |
| guard | Both machines stall at slot 63. A host IRQ releases both and JC3 and JC4 rise together. |
| ethernet | JC1 and JC2 show opposite levels during 576 bits. Check 8 bytes of prefix, 60 bytes of padded data and 4 bytes of FCS in 57.6 µs. |
| crc8 | The same JC outputs carry a new prefix, the check vector 123456789 and CRC 0xF4 in the selected bit order. |
| tlc5947 | JC1 is serial data, JC2 clocks 24 values from 23 down to 0, and JC3 latches once after 288 rising edges. |

Open the four HTML files under captures. Zoom with the mouse wheel and drag to pan. The BIN files hold little-endian 16-bit samples and VCD files open in GTKWave. There are 8192 samples with 1024 before the trigger. The first four channels are management SPI. JC1–JC4 are the internal output signals. For physical timing check the connector with a scope or independent analyzer. The onboard recorder shares the design clock and cannot verify absolute frequency.

## 5. Run a compiled example

Any text in [examples](../examples) can be compiled and loaded over the same ESP32. This one sends the LED driver pattern on JC1 to JC3 again, now from the text:

```powershell
$env:PYTHONPATH="tools"
py -m v3c examples/tlc5947.v3 -o captures
py runtime/run_image.py captures/tlc5947.image.json --port COM6
```

**USB:** `examples/usb_device.v3` makes the chip a USB mouse. Two more wires, GPIO4 to JB3 and GPIO13 to JB4, and the ESP32 is the PC: `py runtime/usb_mouse.py captures/usb_device.image.json --port COM6`.

Chip pins 8 to 14 are JC1 to JC4 and JC7 to JC9, pins 0 to 7 are JB, pins 15 to 19 are JXADC. The loader reads the program and most settings back and stops at a difference. The compiled examples ran in simulation. On a board we have only tried one of them, the UART to SPI bridge.

## Troubleshooting and evidence

- Port busy or no reply from the ESP32 — close Serial Monitor, check COM numbers, USB cables and the sketch. For a mismatch on probe, check JA orientation, ground, the bitstream and clock selection.
- Probe passes but capture times out — check the second UART. LED15 means armed, LED14 means sending. Reset once and retry the individual case. A capture covers only the trigger window. Earlier SPI uploads can be outside it.
- Unexpected samples — save the failed HTML, VCD and console output before retrying. Verify no jumper or device drives an output. Compare with the [recordings of our board](../docs/board_results.md).
- Record the Git revision, bitstream SHA-256, board clock, ESP32 core version and console output with the captures. Keep failures. A digital frame on JC does not demonstrate Ethernet reception, link integrity or interoperability.
