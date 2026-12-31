# SPDX-License-Identifier: Apache-2.0
"""Load a compiled image over the ESP32 bridge.

    python runtime/run_image.py out/spi_a5.image.json --port COM18 --push 1:A5,71 --read 1
    ... --dry-run            print the SPI transactions, no hardware
    ... --bytes 0:68656C6C6F data for a packet, in the order in which it is sent
"""

import argparse
import json
import os
import sys
import time

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path[:0] = [HERE, os.path.join(HERE, ".."), os.path.join(HERE, "..", "tools")]      # v3c is beside runtime/, or in tools/
import loader                                                # noqa: E402
from v3c.pack import intact                                  # noqa: E402


def bridge_folder():
    """bridge.py is in fpga/tools of the chip repository, or in the protocol lab beside the compiler."""
    here = os.path.join(HERE, "..", "fpga", "tools")
    return here if os.path.exists(os.path.join(here, "bridge.py")) else os.path.join(HERE, "..", "..", "fpga", "proto_lab", "lab")


class DryChip:
    """Answers as a healthy chip would, so that the whole sequence can be shown without one."""

    def __init__(self, img):
        self.img, self.v3, self.mem, self.state = img, {}, {}, 0

    def __call__(self, f):
        print(" ".join(f"{b:02X}" for b in f))
        a, cmd = [0] * len(f), f[0]
        word = None
        if cmd == 0x0A:
            a[1] = self.img["version"]
        elif cmd == 0x10:
            word = {0: 0x0300, 9: self.img["clock_hz"] // 1000, 10: loader.ABI["map_revision"], 12: self.img["profile"],
                    **({0x11: 0x0EE5, 0x14: 64} if self.img["target"] == "shared60" else {})}.get(f[1], 0)
            a[2:4] = [word >> 8, word & 255]
        elif cmd == 0x11:
            self.v3[f[1] << 8 | f[2]] = f[3] << 8 | f[4]
        elif cmd == 0x12:
            at = f[1] << 8 | f[2]
            word = self.state if at == 0x8000 else self.v3.get(at, 0)
            a[3:5] = [word >> 8, word & 255]
        elif cmd == 0x14:
            self.state = {1: 1, 2: 3}.get(f[1], 0)
        elif cmd == 0x0D:
            self.mem.update({f[1] + i: f[2 + 2 * i:4 + 2 * i] for i in range(len(f) // 2 - 1)})
        elif cmd == 0x0E:
            for i in range(len(f) // 2 - 1):
                a[2 + 2 * i:4 + 2 * i] = self.mem.get(f[1] + i, [0, 0])
        elif cmd == 0x17:
            self.mem.update({f[1] + i: f[2 + 4 * i:6 + 4 * i] for i in range(len(f) // 4)})
        elif cmd == 0x18:
            for i in range(len(f) // 4):
                a[2 + 4 * i:6 + 4 * i] = self.mem.get(f[1] + i, [0] * 4)
        elif cmd == 0x0C:
            a = [8] * len(f)
        return a


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("image")
    ap.add_argument("--port")
    ap.add_argument("--lab", default=bridge_folder(), help="folder with bridge.py")
    ap.add_argument("--dry-run", action="store_true")
    ap.add_argument("--push", action="append", default=[], metavar="QUEUE:HEX,HEX", help="words to send before the start")
    ap.add_argument("--bytes", action="append", default=[], metavar="QUEUE:HEX", help="the same as bytes: two in a word, the first one low")
    ap.add_argument("--read", type=int, action="append", default=[], metavar="QUEUE", help="read this queue at the end")
    ap.add_argument("--wait", type=float, default=0.2, help="seconds to run")
    o = ap.parse_args()
    img = json.load(open(o.image, encoding="utf-8"))
    if not intact(img):
        return "the image file is damaged (its digest does not fit)"
    if o.dry_run:
        xfer = DryChip(img)
    else:
        if not o.port:
            return "give --port, or --dry-run"
        sys.path.insert(0, o.lab)
        from bridge import Bridge
        xfer = Bridge(o.port).xfer
    preload = {int(q): [int(w, 16) for w in ws.split(",")] for q, ws in (p.split(":") for p in o.push)}
    for q, text in (p.split(":") for p in o.bytes):
        data = bytes.fromhex(text)
        preload.setdefault(int(q), []).extend(int.from_bytes(data[i:i + 2], "little") for i in range(0, len(data), 2))
    packet = any(a == 0x0D05 and v >> 15 for a, v in img["v3"])
    try:
        old = loader.run_sync(loader.bring_up(img, preload), xfer)
        print("state before the load:", {k: v for k, v in old.items() if v and not k.startswith("reg")})
        time.sleep(0 if o.dry_run else o.wait)
        for q in o.read:
            print(f"RX{q}:", " ".join(f"{w:04X}" for w in loader.run_sync(loader.read(q), xfer)))
        if packet and not o.dry_run:
            r = loader.run_sync(loader.packet_result(), xfer)
            print("packet:", "sent" if r["sent"] else "NOT sent" if not r["ran_dry"] else "stopped, the queue ran dry", r)
        for i in (0, 1):
            if not o.dry_run and any(a == 0x900 + 8 * i for a, _ in img["v3"]):
                print(f"counter {i}:", loader.run_sync(loader.read_v3(loader.ST[f"counter{i}"]), xfer))
            if not o.dry_run and any(w >> 16 & 3 for w in img["programs"].get(str(i), [])):
                print(f"sm{i} counted:", loader.run_sync(loader.read_v3(loader.ST[f"sm{i}_count"]), xfer))
        if not packet and not o.dry_run and any(a == 0x1002 and v for a, v in img["v3"]):
            print("monitor:", loader.run_sync(loader.monitor_result(), xfer))
        if not packet and not o.dry_run and any(a == 0x0D00 and v for a, v in img["v3"]):
            print("manchester:", loader.run_sync(loader.manchester_result(), xfer))
        end = loader.run_sync(loader.finish(img), xfer)
        print("state at the end:", {k: v for k, v in end.items() if v and not k.startswith("reg")})
    except loader.LoadError as e:
        return f"{e}\nevidence: {e.evidence}"
    return 0


if __name__ == "__main__":
    sys.exit(main())
