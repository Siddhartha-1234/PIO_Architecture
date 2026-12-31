# SPDX-License-Identifier: Apache-2.0
"""The chip sends Ethernet frames at 10 Mbit/s and receives them again over one wire (examples/ethernet_loop.v3).

    python -m v3c examples/ethernet_loop.v3 -o out
    python runtime/ethernet_loop.py out/ethernet_loop.image.json --port COM18

The wire goes from TX+ (chip pin 8, JC1 on the Basys 3) to the receive pin (chip pin 15, JXADC1). Take every other wire off these two pins first:
two outputs on one wire can damage them.
It proves the line code, the receiving program and the CRC at 10 Mbit/s. Sender and receiver share one clock here, and there is no cable or transformer.
"""

import argparse
import json
import random
import sys

import loader
from run_image import bridge_folder

HEADER = bytes.fromhex("ffffffffffff02000000000188b5")          # to all, from a local address, type for experiments


def one(img, data, length):
    """Sends `data` and zeros up to `length` bytes, and returns what came back. After loader.bring_up()."""
    words = [data[i] | data[i + 1] << 8 for i in range(0, len(data), 2)]
    yield from loader.again(img, {0: words}, programs_first=True)
    got, want = [], (length + 5) // 2 + 1                       # with the CRC, then the number of bits
    for _ in range(50):
        got += yield from loader.read(1)
        if len(got) >= want:
            break
    r = loader.ethernet_frame(got)
    r["same"] = r["data"][:-4] == data + bytes(length - len(data))
    return r


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("image")
    ap.add_argument("--port", required=True)
    ap.add_argument("--repeat", type=int, default=100)
    ap.add_argument("--lab", default=bridge_folder(), help="folder with bridge.py")
    o = ap.parse_args()
    img = json.load(open(o.image, encoding="utf-8"))
    sys.path.insert(0, o.lab)
    from bridge import Bridge
    b = Bridge(o.port)
    length = next(v for a, v in img["v3"] if a == 0x1005) // 8     # protected bytes of the packet sender
    count = 2 * next(v for a, v in img["v3"] if a == 0x0D06)
    loader.run_sync(loader.bring_up(img), b.xfer)                # nothing to send yet: only the receiver starts
    good = 0
    for n in range(o.repeat):
        data = (HEADER + n.to_bytes(2, "big") + random.randbytes(count))[:count]
        r = loader.run_sync(one(img, data, length), b.xfer)
        ok = r["good"] and r["same"]
        good += ok
        if not ok:
            print(f"frame {n + 1}: sent {data.hex()} and zeros, got {r['bits']} bits: {r['data'].hex()}" if r["bits"] else f"frame {n + 1}: nothing came back")
    b.run(0)
    print(f"{good} of {o.repeat} frames of {length + 4} bytes came back with a right CRC" + (": PASS" if good == o.repeat else ": FAIL"))
    return good != o.repeat


if __name__ == "__main__":
    sys.exit(main())
