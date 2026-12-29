"""la_capture.py: record a waveform from the Basys 3's built-in logic analyzer (fpga_la.v).

It arms the analyzer, waits for the trigger and receives the recording over the Basys 3's
USB-UART. It writes capture.html (waveform page with decoded SPI/UART bytes, opens in your
browser) and capture.vcd (the same data for GTKWave, PulseView or Surfer).

Setup (once):   py -m pip install pyserial
Examples:
    py la_capture.py --port COM7                         (trigger: CS_n falls = the ESP32 starts talking)
    py la_capture.py --port COM7 --trigger uart_tx       (trigger: UART TX start bit)
    py la_capture.py --port COM7 --now --div 49          (record now, 1 sample per us)
Find the port in Windows Device Manager > Ports (COM & LPT) > "USB Serial Port (COMx)".
"""

import argparse
import os
import sys
import time
import webbrowser

import la_view

# Channel names, in the order of the probes in basys3_pio_top.v
CHANNELS = [
    "cs_n", "sck", "mosi", "miso",                    # 0-3: SPI from/to the ESP32
    "JC1", "JC2", "JC3", "JC4",         # 4-7: JC pins 1-4
    "uart_rx_pin15", "pin16",                         # 8-9: JXADC pins 1-2
    "pin0", "pin1", "pin2", "pin3", "pin4", "pin5",   # 10-15: JB
]
ALIASES = {"uart_tx": 4, "uart_rx": 8}
CLOCK_NS = 1000 / 60   # 60 MHz


def channel_index(name):
    if name.isdigit():
        return int(name)
    if name in ALIASES:
        return ALIASES[name]
    return CHANNELS.index(name)


def config_bytes(trigger, rising, now, div):
    cfg = (trigger & 0x0F) | (0x10 if rising else 0) | (0x20 if now else 0)
    return bytes([0xA5, cfg, div & 0xFF])


def parse_dump(stream_read, timeout_s):
    """Read 55 AA, depth_log2, then the samples. stream_read(n) returns up to n bytes."""
    start = time.time()
    window = b""
    while True:
        b = stream_read(1)
        if b:
            window = (window + b)[-2:]
            if window == b"\x55\xaa":
                break
        elif time.time() - start > timeout_s:
            raise TimeoutError("no trigger seen (no data from the FPGA)")
    depth_log2 = stream_read(1)[0]
    depth = 1 << depth_log2
    raw = b""
    while len(raw) < 2 * depth:
        chunk = stream_read(2 * depth - len(raw))
        if not chunk:
            raise TimeoutError(f"recording stopped after {len(raw)} of {2 * depth} bytes")
        raw += chunk
    return [raw[2 * i] | (raw[2 * i + 1] << 8) for i in range(depth)]


def write_vcd(path, samples, period_ns, trigger_name):
    pre = len(samples) // 8
    ids = [chr(33 + i) for i in range(len(CHANNELS))]
    with open(path, "w") as f:
        f.write(f"$comment Basys 3 fpga_la capture. Trigger ({trigger_name}) at {pre * period_ns} ns $end\n")
        f.write("$timescale 1 ns $end\n$scope module basys3 $end\n")
        for i, name in enumerate(CHANNELS):
            f.write(f"$var wire 1 {ids[i]} {name} $end\n")
        f.write("$upscope $end\n$enddefinitions $end\n#0\n$dumpvars\n")
        prev = samples[0]
        for i in range(len(CHANNELS)):
            f.write(f"{(prev >> i) & 1}{ids[i]}\n")
        f.write("$end\n")
        for n, s in enumerate(samples[1:], start=1):
            changed = s ^ prev
            if changed:
                f.write(f"#{round(n * period_ns)}\n")
                for i in range(len(CHANNELS)):
                    if (changed >> i) & 1:
                        f.write(f"{(s >> i) & 1}{ids[i]}\n")
            prev = s
        f.write(f"#{round(len(samples) * period_ns)}\n")
    return pre * period_ns


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--port", required=True, help="Basys 3 USB serial port, for example COM7")
    ap.add_argument("--trigger", default="cs_n", help="channel name or number (default cs_n)")
    ap.add_argument("--rising", action="store_true", help="trigger on a rising edge (default: falling)")
    ap.add_argument("--now", action="store_true", help="record at once, no trigger")
    ap.add_argument("--div", type=int, default=0,
                    help="one sample per div+1 clocks at --mhz")
    ap.add_argument("--out", default="capture", help="file name without extension (.vcd and .html)")
    ap.add_argument("--baud", type=int, default=115741,
                    help="UART baud rate to decode (default 115741 = divider 54 at 50 MHz)")
    ap.add_argument("--no-open", action="store_true", help="do not open the browser")
    ap.add_argument("--timeout", type=float, default=60.0, help="seconds to wait for the trigger")
    ap.add_argument("--mhz", type=int, choices=(40,60), default=60)
    args = ap.parse_args()

    import serial   # pyserial

    trig = channel_index(args.trigger)
    period_ns = (1000/args.mhz) * (args.div + 1)
    with serial.Serial(args.port, 1_000_000, timeout=0.5) as ser:
        ser.reset_input_buffer()
        ser.write(config_bytes(trig, args.rising, args.now, args.div))
        what = "now" if args.now else f"{'rising' if args.rising else 'falling'} edge on {CHANNELS[trig]}"
        print(f"Armed: trigger = {what}, 1 sample per {period_ns} ns. Waiting (LED 15 is on)...")
        samples = parse_dump(ser.read, args.timeout)
    vcd, page = args.out + ".vcd", args.out + ".html"
    write_vcd(vcd, samples, period_ns, CHANNELS[trig])
    la_view.write_html(page, samples, period_ns, CHANNELS, CHANNELS[trig], args.baud)
    print(f"Got {len(samples)} samples ({len(samples) * period_ns / 1000:.1f} us). Wrote {page} and {vcd}")
    if not args.no_open:
        webbrowser.open("file:///" + os.path.abspath(page).replace(os.sep, "/"))


if __name__ == "__main__":
    try:
        main()
    except (TimeoutError, ValueError) as e:
        sys.exit(f"Error: {e}")
