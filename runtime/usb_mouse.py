# SPDX-License-Identifier: Apache-2.0
"""The chip as a USB mouse: loads examples/usb_device.v3, and the ESP32 supplies descriptors and movements.

    python -m v3c examples/usb_device.v3 -o out
    python runtime/usb_mouse.py out/usb_device.image.json --port COM18              the ESP32 plays the PC as well
    python runtime/usb_mouse.py out/usb_device.image.json --port COM18 --pc 60      a real PC on the bus, for 60 seconds

Two more wires for the first one: GPIO 4 to D+ (chip pin 2, JB3 on the Basys 3) and GPIO 13 to D- (chip pin 3, JB4).
For a real PC take these two wires away, and connect D+, D- and GND of a USB cable and 1.5 kOhm from D- to 3.3 V. NEVER the 5 V wire: it destroys the chip.
"""

import argparse
import json
import sys
import time

import loader
from run_image import bridge_folder

ADDRESS, MOVES = 5, [(0, 5, -3), (1, -127, 127), (0, 127, 127), (2, 0, 1)]        # buttons, x, y


def constants(img):
    """Addresses of the four words that hold the token of our address. A label is at the first word of an ldi, the constant is the second."""
    at = img["labels"]
    return [0x41 + at["0"]["tok_ep0"], *(0x81 + at["1"][name] for name in ("tok_ep0", "tok_ep1", "armed"))]


def expected():
    return [f"report DATA{k % 2} " + bytes([b, x & 255, y & 255]).hex() for k, (b, x, y) in enumerate(MOVES)]


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("image")
    ap.add_argument("--port", required=True)
    ap.add_argument("--pc", type=int, metavar="SECONDS", help="a real PC is connected")
    ap.add_argument("--lab", default=bridge_folder(), help="folder with bridge.py")
    o = ap.parse_args()
    img = json.load(open(o.image, encoding="utf-8"))
    sys.path.insert(0, o.lab)
    from bridge import Bridge
    b = Bridge(o.port)
    loader.run_sync(loader.bring_up(img), b.xfer)
    numbers = " ".join(str(a) for a in constants(img))
    if o.pc:
        print("Plug the USB cable in now. The pointer should move in circles. 'config 1' = the PC has accepted the mouse.")
        b.ser.write(f"usb {o.pc * 1000} {numbers}\n".encode())
        end, rest = time.time() + o.pc + 3, b""
        while time.time() < end:
            *lines, rest = (rest + b.ser.read(256)).split(b"\n")
            for line in lines:
                print(line.decode(errors="replace").strip())
            if any(x.strip() == b"ok" or x.startswith(b"err") for x in lines):
                break
        b.run(0)
        return 0
    b.dev("usbh", 4000, ADDRESS, len(MOVES))
    lines = b.cmd(f"usb 3500 {numbers} " + " ".join(f"{k},{x},{y}" for k, x, y in MOVES), timeout=8) + b.devwait(2000)
    b.run(0)
    print("\n".join(lines))
    got = [line[5:].lower() for line in lines if line.startswith("usbh report")]
    good = got == [x.lower() for x in expected()] and not any(line.startswith("usbh error") for line in lines)
    print("PASS: the PC got all movements" if good else f"FAIL: expected {expected()}")
    return 0 if good else 1


if __name__ == "__main__":
    sys.exit(main())
