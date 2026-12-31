# SPDX-FileCopyrightText: © 2026 Siddhartha
# SPDX-License-Identifier: Apache-2.0
"""USB low speed from the text in examples/usb_device.v3 to the pins. The chip is a mouse, this file is the PC.

The PC is written from the USB rules. It checks every answer of the chip: response time, length of each bit, stuffing, CRC and the end of the packet.
The host of the chip is the code that runs on the ESP32 of the board, fpga/esp32/pio_bridge/usb_mouse.h, compiled here for this computer. This needs gcc.
"""

import ctypes
import os
import random
import subprocess
import tempfile

import cocotb
from cocotb.triggers import First, Timer
from cocotb.utils import get_sim_time

import test as base
from test_images import ROOT, do, example, loader
from v3host import V3Host

BIT = 1000 / 1.5                                             # ns
J, K, LOW = 2, 1, 0                                          # D+ is bit 0, D- is bit 1. J = idle
PID = {"OUT": 0xE1, "IN": 0x69, "SETUP": 0x2D, "DATA0": 0xC3, "DATA1": 0x4B, "ACK": 0xD2, "NAK": 0x5A, "STALL": 0x1E}
NAME = {v: k for k, v in PID.items()}
DEVICE = bytes.fromhex("120110010000000809120100000101020001")
CONFIG = bytes.fromhex("0902220001010080320904000001030102000921100100012232000705810308000a")
ADDRESS = 5


def now():
    return get_sim_time("ns")


def lsb(v, n):
    return [v >> i & 1 for i in range(n)]


def crc(bits, width, poly):
    """The CRC of the USB rules, highest bit first on the wire."""
    c = (1 << width) - 1
    for b in bits:
        top = c >> (width - 1) ^ b
        c = (c << 1 & (1 << width) - 1) ^ (poly if top else 0)
    return lsb(c ^ (1 << width) - 1, width)[::-1]


def token(kind, address, endpoint, wrong=False):
    v = lsb(address | endpoint << 7, 11)
    c = crc(v, 5, 0x05)
    return lsb(PID[kind], 8) + v + c[:-1] + [c[-1] ^ wrong]


def data_packet(kind, data, wrong=False):
    v = [b for x in data for b in lsb(x, 8)]
    c = crc(v, 16, 0x8005)
    return lsb(PID[kind], 8) + v + c[:-1] + [c[-1] ^ wrong]


def levels(bits):
    """SYNC and bits with stuffing and NRZI: J or K for every bit time."""
    out, ones, lv = [], 0, J
    for b in lsb(0x80, 8) + bits:
        lv ^= 0 if b else 3
        out.append(lv)
        ones = ones + 1 if b else 0
        if ones == 6:
            lv, ones = lv ^ 3, 0
            out.append(lv)
    return out


class Bus:
    """The two wires, with the resistors of a low-speed device: J when nobody drives."""

    def __init__(self, dut):
        self.dut, self.pc, self.log, self.fights = dut, None, [(0, None)], 0
        self.update()
        cocotb.start_soon(self.follow())

    def drive(self, level):
        self.pc = level
        self.update()

    def update(self):
        oe, out = int(self.dut.uio_oe.value) >> 2 & 3, int(self.dut.uio_out.value) >> 2 & 3
        free = J if self.pc is None else self.pc
        self.fights += oe != 0 and self.pc is not None
        lv = out & oe | free & ~oe & 3
        self.dut.uio_in.value = lv << 2
        if lv != self.log[-1][1]:
            self.log.append((now(), lv))

    async def follow(self):
        while True:
            await First(self.dut.uio_oe.value_change, self.dut.uio_out.value_change)
            self.update()


class Pc:
    def __init__(self, bus):
        self.bus, self.address, self.naks, self.delays, self.rng = bus, 0, 0, [], random.Random(5)
        self.end = 0

    async def play(self, seq):
        """[(level, bit times)] on an ideal time grid, then let the bus go."""
        t = now()
        for lv, n in seq:
            self.bus.drive(lv)
            t += n * BIT
            await Timer(max(1, round(t - now())), unit="ns")
        self.bus.drive(None)

    async def idle(self, bits):
        """And a random part of a bit: the two clocks have no fixed phase."""
        await Timer(round((bits + self.rng.random()) * BIT), unit="ns")

    async def packet(self, bits):
        await self.play([(lv, 1) for lv in levels(bits)] + [(LOW, 2), (J, 1)])
        self.end = now() - BIT

    async def reset(self):
        await self.play([(LOW, 60)])
        self.address = 0
        await Timer(400, unit="us")                          # a real PC waits 10 ms

    async def answer(self):
        """(name, data) of the packet of the chip, or None if there is no answer in 18 bit times."""
        first = len(self.bus.log)
        while len(self.bus.log) == first:
            if now() - self.end > 18 * BIT:
                return None
            await Timer(100, unit="ns")
        while self.bus.log[-1][1] != J or self.bus.log[-2][1] != LOW:      # until both low, then idle
            assert now() - self.bus.log[-1][0] < 8 * BIT, "the packet of the chip does not end"
            await Timer(100, unit="ns")
        seen = self.bus.log[first:]
        assert seen[0][1] == K
        self.delays.append((seen[0][0] - self.end) / BIT)
        assert 2 <= self.delays[-1] <= 7.5, f"answer after {self.delays[-1]:.1f} bit times"
        bits, ones, skip = [], 0, False
        for (t, lv), (t2, _) in zip(seen, seen[1:]):
            n = round((t2 - t) / BIT)
            assert abs((t2 - t) / BIT - n) < 0.08, f"a level lasts {(t2 - t) / BIT:.2f} bits"
            if lv == LOW:
                assert n == 2, "both lines low for two bits"
                continue
            for b in [0] + [1] * (n - 1):                    # NRZI: a change is a 0
                if skip:
                    assert b == 0, "stuff bit missing"
                else:
                    bits.append(b)
                ones = ones + 1 if b else 0
                skip = ones == 6
        assert len(bits) % 8 == 0, f"{len(bits)} bits"
        sync, pid, *data = [sum(b << i for i, b in enumerate(bits[k:k + 8])) for k in range(0, len(bits), 8)]
        assert sync == 0x80
        name = NAME[pid]
        if name.startswith("DATA"):
            data, sent = data[:-2], bits[-16:]
            assert crc([b for x in data for b in lsb(x, 8)], 16, 0x8005) == sent, "wrong CRC from the chip"
        return name, bytes(data)

    async def write(self, kind, name, data, address=None, bad_token=False, bad_data=False):
        await self.idle(3)
        await self.packet(token(kind, self.address if address is None else address, 0, bad_token))
        await self.idle(2)
        await self.packet(data_packet(name, data, bad_data))
        return await self.answer()

    async def read(self, endpoint=0, address=None, bad_token=False):
        """IN until something else than NAK comes."""
        for _ in range(80):
            await self.idle(3)
            await self.packet(token("IN", self.address if address is None else address, endpoint, bad_token))
            r = await self.answer()
            if r is None or r[0] != "NAK":
                break
            self.naks += 1
            await self.idle(20)
        if r and r[0].startswith("DATA"):
            await self.idle(2)
            await self.packet(lsb(PID["ACK"], 8))
        return r

    async def control(self, *setup):
        """A control transfer: the data that was read, or 'STALL'."""
        for _ in range(3):                                   # a PC tries three times
            r = await self.write("SETUP", "DATA0", bytes(setup))
            if r:
                break
        assert r == ("ACK", b""), r
        length, got, toggle = setup[6] | setup[7] << 8, b"", 1
        if not length:
            assert await self.read() == ("DATA1", b"")
            return b""
        while len(got) < length:
            name, data = await self.read()
            if name == "STALL":
                return name
            assert name == f"DATA{toggle}"
            got, toggle = got + data, toggle ^ 1
            if len(data) < 8:
                break
        assert await self.write("OUT", "DATA1", b"") == ("ACK", b"")
        return got


def esp32_code():
    """usb_mouse.h as a library."""
    header = os.path.abspath(os.path.join(ROOT, "fpga", "esp32", "pio_bridge", "usb_mouse.h"))
    d = tempfile.mkdtemp()
    with open(os.path.join(d, "m.c"), "w") as f:
        f.write(f'#include "{header}"\n'
                "void start(int a, int b, int c, int d) { usb_start(a, b, c, d); }\n"
                "void poll(int sm, const uint16_t *w, int n) { usb_poll(sm, w, n); }\n"
                "int move(int x, int y, int b) { return usb_move(x, y, b); }\n"
                "int take(uint8_t *p) { int n = usbOutLen; memcpy(p, usbOut, n); usbOutLen = 0; return n; }\n")
    subprocess.run(["gcc", "-std=c11", "-shared", "-fPIC", "-o", os.path.join(d, "m.so"), os.path.join(d, "m.c")], check=True)
    lib = ctypes.CDLL(os.path.join(d, "m.so"))
    lib.buf = ctypes.create_string_buffer(2048)
    return lib


async def read_fast(host, sm):
    """Command 0B, and CS_n goes high as soon as the queue is empty, as the ESP32 does it."""
    async def byte(v):
        got = 0
        for i in range(7, -1, -1):
            host.set_ui(base.MOSI, v >> i & 1)
            await host.cycles(4)
            got = got << 1 | int(host.dut.uo_out.value) >> base.MISO & 1
            host.set_ui(base.SCK, 1)
            await host.cycles(4)
            host.set_ui(base.SCK, 0)
        return got
    words = []
    host.set_ui(base.CS, 0)
    await host.cycles(4)
    await byte(0x0B)
    await byte(sm)
    while await byte(0) & (8 if sm else 2):
        words.append(await byte(0) << 8 | await byte(0))
    await host.cycles(4)
    host.set_ui(base.CS, 1)
    await host.cycles(300)                                   # the ESP32 needs about 5 us between two transactions
    return words


async def serve(host, lib):
    """The loop of the ESP32: send what the code wants to send, then give it what the chip has received."""
    while True:
        for sm in (0, 1):
            n = lib.take(lib.buf)
            raw = lib.buf.raw[:n]
            while raw:
                await host.xfer(list(raw[1:1 + raw[0]]))
                raw = raw[1 + raw[0]:]
            words = await read_fast(host, sm)
            lib.poll(sm, (ctypes.c_uint16 * 16)(*words), len(words))


async def begin(dut):
    host = V3Host(dut)
    await host.reset()
    bus = Bus(dut)
    img = example("usb_device")
    await do(host, loader.bring_up(img))
    lib, at = esp32_code(), img["labels"]
    lib.start(0x41 + at["0"]["tok_ep0"], *(0x81 + at["1"][x] for x in ("tok_ep0", "tok_ep1", "armed")))      # the constant is the word after the label
    task = cocotb.start_soon(serve(host, lib))
    await Timer(300, unit="us")
    return bus, Pc(bus), lib, task


async def connect(pc):
    """What a PC does with a new device, in short."""
    await pc.reset()
    assert await pc.control(0, 5, ADDRESS, 0, 0, 0, 0, 0) == b""
    await Timer(400, unit="us")                              # the device has 2 ms to take its address
    pc.address = ADDRESS
    assert await pc.control(0x80, 6, 0, 1, 0, 0, 18, 0) == DEVICE


@cocotb.test()
async def test_usb_mouse(dut):
    """The PC gives the device an address, reads its descriptors, and gets three movements of the mouse."""
    bus, pc, lib, task = await begin(dut)
    await connect(pc)
    assert await pc.control(0x80, 6, 0, 2, 0, 0, 255, 0) == CONFIG
    assert await pc.control(0, 9, 1, 0, 0, 0, 0, 0) == b""
    for k, (x, y, button) in enumerate(((5, -3, 0), (-127, 127, 1), (0, 1, 2))):
        while not lib.move(x, y, button):
            await Timer(20, unit="us")
        assert await pc.read(endpoint=1) == (f"DATA{k & 1}", bytes([button, x & 255, y & 255]))
        await Timer(60, unit="us")
    dut._log.info(f"answers after {min(pc.delays):.1f} to {max(pc.delays):.1f} bit times, {pc.naks} times NAK while the host was busy")
    assert pc.naks and not bus.fights
    task.cancel()


@cocotb.test()
async def test_usb_refuses(dut):
    """No answer to damaged packets and to another address, a STALL for an unknown request, and the device still works after that."""
    bus, pc, lib, task = await begin(dut)
    await connect(pc)
    ask = bytes([0x80, 6, 0, 1, 0, 0, 18, 0])
    assert await pc.read(address=ADDRESS + 1) is None
    assert await pc.read(bad_token=True) is None
    assert await pc.write("SETUP", "DATA0", ask, address=ADDRESS + 1) is None
    assert await pc.write("SETUP", "DATA0", ask, bad_token=True) is None
    assert await pc.write("SETUP", "DATA0", ask, bad_data=True) is None
    assert await pc.control(0x80, 6, 0, 6, 0, 0, 10, 0) == "STALL"
    assert await pc.control(*ask) == DEVICE
    assert not bus.fights
    task.cancel()
