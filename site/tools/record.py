# SPDX-License-Identifier: Apache-2.0
"""cocotb module: loads one example into the chip, plays the other side of the wire, and raises tb.rec while the interesting part runs.

record.sh runs it twice: on the netlist of the finished layout (which registers change) and on the Verilog (which instruction runs). Both runs get the same pins.
"""

import json
import os
import random
import zlib

import cocotb
from cocotb.triggers import FallingEdge, Timer

from packet_image import HEADER, words
from test_images import do, example, loader
from test_v3_fabric import Peer
from v3host import V3Host

NAME = os.environ["RECORD"]


class Wires:
    """Pins 0-7 with pull-ups. A device can pull them low."""

    def __init__(self, dut):
        self.dut, self.low = dut, 0
        cocotb.start_soon(self.run())

    async def run(self):
        while True:
            self.now()
            await FallingEdge(self.dut.clk)

    def now(self):
        oe, out = self.dut.uio_oe.value, self.dut.uio_out.value
        if oe.is_resolvable and out.is_resolvable:
            self.dut.uio_in.value = 0xFF & ~(int(oe) & ~int(out)) & ~self.low

    def level(self, pin):
        return int(self.dut.uio_in.value) >> pin & 1


async def until(dut, what, limit=20000):
    for _ in range(limit):
        if what():
            return
        await FallingEdge(dut.clk)
    raise AssertionError("nothing came")


async def ethernet_receive(dut, h, w):
    h.set_ui(3, 0)
    await do(h, loader.bring_up(example(NAME)))
    data = b"Edgewise"
    data += zlib.crc32(data).to_bytes(4, "little")
    halves = [v for b in b"\x55" * 7 + b"\xd5" + data for i in range(8) for v in (1 - (b >> i & 1), b >> i & 1)] + [1] * 6 + [0]
    dut.rec.value = 1
    await Timer(200, "ns")
    rng = random.Random(4)
    for v in halves:
        off = rng.randrange(0, 8000)                         # every edge up to 8 ns late
        await Timer(off, "ps")
        h.set_ui(3, v)
        await Timer(50_000 - off, "ps")
    await Timer(600, "ns")
    dut.rec.value = 0
    f = loader.ethernet_frame(await do(h, loader.read(0)))
    assert f["good"] and f["data"] == data, f
    return dict(result=f"{data[:8].decode()}, and the CRC-32 is right")


async def uart(dut, h, w):
    h.set_ui(3, 1)
    await do(h, loader.bring_up(example(NAME)))
    await Timer(5, "us")
    assert await do(h, loader.push(0, [0x55])) == 1
    dut.rec.value = 1
    for v in [0] + [0x41 >> i & 1 for i in range(8)] + [1]:
        h.set_ui(3, v)
        await Timer(8681, "ns")
    await Timer(4, "us")
    dut.rec.value = 0
    got = await do(h, loader.read(1))
    assert got == [0x41], got
    return dict(result="sent 55, received 41 (the letter A) at the same time")


async def i2c(dut, h, w):
    await do(h, loader.bring_up(example(NAME)))
    await Timer(20, "us")
    bits = []

    async def device():                                      # answers address 50
        n, last = 0, 1
        while True:
            await FallingEdge(dut.clk)
            scl = w.level(1)
            if scl != last:
                last = scl
                if scl:
                    bits.append(w.level(0))
                    n += 1
                else:
                    await Timer(300, "ns")
                    w.low = 1 if n == 8 else 0
    cocotb.start_soon(device())
    dut.rec.value = 1
    assert await do(h, loader.push(0, [0, 0x4008, 0x5F00])) == 3
    await Timer(118, "us")
    dut.rec.value = 0
    got = await do(h, loader.read(0))
    assert got == [0x140] and bits[:9] == [1, 0, 1, 0, 0, 0, 0, 0, 0], (got, bits)
    return dict(result="a device at address 50 answers with ACK")


async def ws2812(dut, h, w):
    img = example(NAME)
    await do(h, loader.bring_up(img))
    await Timer(3, "us")
    dut.rec.value = 1
    assert await do(h, loader.push(0, [0x44FF, 0x0000])) == 2
    await Timer(36, "us")
    dut.rec.value = 0
    return dict(result="one LED set to orange")


async def spi_a5(dut, h, w):
    peer = Peer(dut, h, 0, 0, [0x3C])
    await do(h, loader.bring_up(example(NAME)))
    dut.rec.value = 1
    assert await do(h, loader.push(1, [0xA5])) == 1
    await Timer(11, "us")
    dut.rec.value = 0
    got = await do(h, loader.read(1))
    assert got == [0x3C] and peer.frames, (got, peer.frames)
    return dict(result="sent A5, received 3C at the same time")


async def ethernet(dut, h, w):
    send = h.xfer

    async def xfer(frame):                                   # the recording begins with the command "arm"
        if list(frame) == [0x14, 2]:
            dut.rec.value = 1
        return await send(frame)
    h.xfer = xfer
    await do(h, loader.bring_up(example(NAME), {0: words(HEADER + b"\xa5\x3c")}))
    h.xfer = send
    await Timer(62, "us")
    dut.rec.value = 0
    r = await do(h, loader.packet_result())
    assert r["sent"] and r["bits"] == 480, r
    return dict(result="60 bytes and their CRC-32 sent")


@cocotb.test()
async def record(dut):
    dut.rec.value = 0
    h = V3Host(dut)
    await h.reset()
    out = await globals()[NAME](dut, h, Wires(dut))
    json.dump(out, open("result.json", "w"))
