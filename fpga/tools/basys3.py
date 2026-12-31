"""Load shared60.bit (default) or shared40.bit into the volatile memory of a Basys 3 via Windows FTDI D2XX."""
import argparse
import ctypes as c
from pathlib import Path
import time


# Adapted from Digital_classifier/scripts/basys3_sram.py
def payload(image):
    import hashlib
    path = Path(__file__).resolve().parents[1] / "prebuilt" / (image + ".bit")
    raw = path.read_bytes()
    print(f"{path.name}, {image[-2:]} MHz")
    sums = dict(reversed(line.split()) for line in path.with_name("SHA256SUMS").read_text().splitlines())
    if hashlib.sha256(raw).hexdigest() != sums[path.name]:
        raise ValueError("Image checksum mismatch")
    pos = 13
    for key in b"abcd":
        if raw[pos] != key:
            raise ValueError("Bad .bit header")
        size = int.from_bytes(raw[pos+1:pos+3], "big")
        pos += 3
        if key == ord("b") and not raw[pos:pos+size].removeprefix(b"xc").startswith(b"7a35tcpg236"):
            raise ValueError("Wrong part")
        pos += size
    data = raw[pos+5:]
    if (raw[pos] != ord("e") or len(data) != int.from_bytes(raw[pos+1:pos+5], "big")
            or b"\xaa\x99\x55\x66" not in data[:256]):
        raise ValueError("Invalid configuration data")
    return data


class Tap:
    def __init__(self, serial):
        self.dll = c.WinDLL("ftd2xx.dll", winmode=0x800)
        self.handle = c.c_void_p()
        status = self.dll.FT_OpenEx((serial + "A").encode("ascii"), 1, c.byref(self.handle))
        if status:
            raise OSError(f"Could not open FTDI channel A (status {status})")

    def call(self, name, *args):
        status = getattr(self.dll, "FT_" + name)(self.handle, *args)
        if status:
            raise OSError(f"{name} returned {status}")

    def io(self, cmd, size=0):
        count = c.c_ulong()
        if size:
            cmd += b"\x87"
        self.call("Write", cmd, len(cmd), c.byref(count))
        if count.value != len(cmd):
            raise OSError("Incomplete FTDI write")
        if size:
            buf = c.create_string_buffer(size)
            self.call("Read", buf, size, c.byref(count))
            if count.value != size:
                raise OSError("Incomplete FTDI read")
            return buf.raw

    def identify(self):
        self.call("SetTimeouts", 3000, 3000)
        self.call("SetBitMode", 0, 0)
        self.call("SetBitMode", 0, 2)
        time.sleep(0.05)
        self.call("Purge", 3)
        # MPSSE, 6 MHz. Digilent pin directions per openFPGALoader cable.hpp.
        self.io(bytes.fromhex("8a 97 8d 85 86 04 00 80 e8 eb 82 00 60"))
        # Reset TAP, idle, Shift-DR, read IDCODE, reset and return to idle.
        reply = self.io(bytes.fromhex("4b 05 1f 4b 02 01 28 03 00 4b 05 1f"), 4)
        device = int.from_bytes(reply, "little")
        print(f"JTAG IDCODE 0x{device:08x}")
        if device & 0x0fffffff != 0x0362d093:
            raise RuntimeError("Expected XC7A35T, stopping")

    def ir(self, opcode):
        # Idle -> Shift-IR. Sample five bits, then the sixth on Exit1-IR.
        lo, hi = self.io(bytes([0x4b, 3, 3, 0x3b, 4, opcode & 31,
                                0x6b, 0, 1 | ((opcode & 32) << 2), 0x4b, 1, 1]), 2)
        return (lo >> 3) | ((hi >> 7) << 5)

    def load(self, data):
        self.ir(0x0b)  # JPROGRAM
        deadline = time.monotonic() + 3
        while not self.ir(0x3f) & 0x10:
            if time.monotonic() > deadline:
                raise TimeoutError("INIT did not rise")
        self.io(bytes.fromhex("8f 97 3a"))  # 120000 idle clocks
        self.ir(0x05)  # CFG_IN
        self.io(bytes.fromhex("4b 02 01"))
        # Configuration bytes shift MSB first, with TMS high on the last bit.
        for start in range(0, len(data)-1, 16384):
            block = data[start:min(start+16384, len(data)-1)]
            self.io(b"\x11" + (len(block)-1).to_bytes(2, "little") + block)
        self.io(bytes([0x13, 6, data[-1], 0x4b, 2, 3 | ((data[-1] & 1) << 7)]))
        self.ir(0x0c)  # JSTART
        self.io(bytes.fromhex("8f f9 00 4b 05 1f"))
        status = self.ir(0x3f)
        print(f"INIT={status >> 4 & 1} DONE={status >> 5 & 1}")
        if status & 0x33 != 0x31:
            raise RuntimeError(f"Unexpected JTAG status {status:#x}")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("mode", choices=["list", "detect", "load", "verify"])
    parser.add_argument("serial", nargs="?", help="Basys 3 USB serial without channel suffix")
    parser.add_argument("--image", choices=["shared60", "shared40"], default="shared60")
    args = parser.parse_args()
    if args.mode == "list":
        from serial.tools import list_ports
        for p in list_ports.comports():
            print(p.device, p.description, p.hwid)
        raise SystemExit()
    image = payload(args.image) if args.mode in ("verify", "load") else None
    if args.mode == "verify":
        print("Verified bitstream header, part and SHA256")
        raise SystemExit()
    if not args.serial:
        parser.error("Supply the Basys 3 board serial")
    tap = Tap(args.serial)
    try:
        tap.identify()
        if image:
            tap.load(image)
            print(f"Loaded {args.image}.bit into SRAM")
    finally:
        tap.call("Close")
