# SPDX-FileCopyrightText: © 2026 Siddhartha
# SPDX-License-Identifier: Apache-2.0
"""Ethernet frames received at 10 Mbit/s by a program: the chip has no receiver for them. examples/ethernet_receive.v3 and ethernet_loop.v3.

The sender is a model with its own clock. It moves the pin at picosecond times that have nothing to do with the clock of the chip, and its CRC
comes from zlib. Only the last test connects the chip to itself.
"""

import random
import zlib

import cocotb
from cocotb.triggers import Timer

from test_images import do, example, loader
from test_shared import check_pair
from v3host import V3Host, Recorder
import ethernet_loop                                          # from runtime/, which test_images has put into the path

BIT = 100_000                                                # ps


def with_crc(data):
    return data + zlib.crc32(data).to_bytes(4, "little")


class Line:
    """The output of a line receiver at chip pin 15. Every edge can be early or late by up to `jitter` ps."""

    def __init__(self, host, seed):
        self.host, self.rng, self.level = host, random.Random(seed), 0

    async def play(self, edges):
        now = 0
        for t, level in edges:
            await Timer(max(t - now, 1), unit="ps")
            now = max(t, now + 1)
            self.host.set_ui(3, level)

    async def frame(self, data, ppm=0, jitter=0, gap=9_600):
        """Mark, data, 300 ns high, then `gap` ns low. The first half of a bit is its inverse."""
        unit, edges, level = BIT * (1 + ppm / 1e6) / 2, [], 0
        halves = [v for b in b"\x55" * 7 + b"\xd5" + data for i in range(8) for v in (1 - (b >> i & 1), b >> i & 1)] + [1] * 6 + [0]
        for k, v in enumerate(halves):
            if v != level:
                edges.append((round(k * unit + jitter + self.rng.uniform(-jitter, jitter)), v))
                level = v
        await Timer(self.rng.randrange(1, 17_000), unit="ps")    # any phase to the clock of the chip
        await self.play(edges)
        await Timer(gap, unit="ns")

    async def link_pulse(self):
        await self.play([(1, 1), (BIT, 0)])
        await Timer(self.rng.randrange(500, 3000), unit="ns")

    def bytes(self, n):
        return bytes(self.rng.randrange(256) for _ in range(n))


async def begin(dut, seed):
    host = V3Host(dut)
    await host.reset()
    dut.uio_in.value = 0
    return host, Line(host, seed)


class FourWires:
    """A host with the four-wire link. It reads all the time, and cuts the words into frames with flag 0."""

    def __init__(self, host):
        self.host, self.frames, self.on = host, [], True
        self.task = cocotb.start_soon(self.run())

    async def run(self):
        words = []
        while self.on:
            got = await self.host.q_read(0)
            words += got
            if not got and (await self.host.xfer([0x06, 0]))[1] & 0x10:
                words += await self.host.q_read(0)
                await self.host.xfer([0x07, 1])
                self.frames.append(loader.ethernet_frame(words))
                words = []

    async def stop(self):
        self.on = False
        await self.task


@cocotb.test()
async def test_long_frames(dut):
    """The shortest and the longest legal frame, odd lengths, 9.6 us apart, 100 ppm too fast and too slow, edges up to 8 ns off. The host reads with four wires."""
    host, line = await begin(dut, 1)
    await do(host, loader.bring_up(example("ethernet_receive")))
    reader, sent = FourWires(host), []
    for n, ppm in ((64, 100), (65, -100), (1518, -100), (64, 100), (333, 100)):
        sent.append(with_crc(line.bytes(n - 4)))
        await line.frame(sent[-1], ppm, 8_000)
    await Timer(20, unit="us")
    await reader.stop()
    assert [f["data"] for f in reader.frames] == sent, [f["bits"] for f in reader.frames]
    assert all(f["good"] for f in reader.frames)


@cocotb.test()
async def test_tolerance(dut):
    """40 short frames with every edge up to 8 ns early or late, a clock up to 1000 ppm off, any phase, and link pulses between them."""
    host, line = await begin(dut, 2)
    await do(host, loader.bring_up(example("ethernet_receive")))
    for k in range(40):
        data = with_crc(line.bytes(5 + k % 7))
        if k % 4 == 0:
            await line.link_pulse()
        await line.frame(data, (-1000, -100, 0, 100, 1000)[k % 5], 8_000, 500)
        f = loader.ethernet_frame(await do(host, loader.read(0)))
        assert f["good"] and f["data"] == data, (k, data.hex(), f)


@cocotb.test()
async def test_bad_frames(dut):
    """A start in the middle of a frame gives nothing. A wrong bit, a cut byte and a host that is too slow are noticed, and the next frame is right."""
    host, line = await begin(dut, 3)
    await do(host, loader.bring_up(example("ethernet_receive")))
    await host.xfer([0x03, 0])
    await host.xfer([0x09, 1])                               # from its beginning
    late = cocotb.start_soon(line.frame(with_crc(b"\0" * 150 + line.bytes(150))))
    await Timer(30, unit="us")
    await host.xfer([0x03, 1])
    assert not late.done(), "the frame must still be running"
    await late
    assert await do(host, loader.read(0)) == []

    async def next_is_right():
        data = with_crc(line.bytes(10))
        await line.frame(data)
        f = loader.ethernet_frame(await do(host, loader.read(0)))
        assert f["good"] and f["data"] == data, f
    await next_is_right()
    data = bytearray(with_crc(line.bytes(10)))
    data[4] ^= 0x20
    await line.frame(bytes(data))
    f = loader.ethernet_frame(await do(host, loader.read(0)))
    assert not f["good"] and f["data"] == data and f["bits"] == 112
    await next_is_right()
    await line.frame(with_crc(line.bytes(60)))               # 64 bytes, and nobody reads
    words = await do(host, loader.read(0))
    words += await do(host, loader.read(0))
    assert 8 <= len(words) <= 11 and not loader.ethernet_frame(words)["good"], words
    await next_is_right()


@cocotb.test()
async def test_both_directions(dut):
    """The chip hears itself, as in the board test. Then it sends one frame while another one with a different clock comes in."""
    host, line = await begin(dut, 4)
    img = example("ethernet_loop")
    await do(host, loader.bring_up(img))
    wire, looped = Recorder(dut), [True]

    async def jumper():
        while looped[0]:
            await dut.uo_out.value_change
            await Timer(3, unit="ns")
            if looped[0]:
                host.set_ui(3, int(dut.uo_out.value) & 1)
    cocotb.start_soon(jumper())

    async def over_usb(frame):                               # the next command comes when the whole frame has passed
        answer = await host.xfer(frame)
        if frame[:2] == [0x14, 2]:
            await Timer(100, unit="us")
        return answer
    for _ in range(3):
        r = await loader.run_async(ethernet_loop.one(img, ethernet_loop.HEADER + line.bytes(2), 44), over_usb)
        assert r["good"] and r["same"] and r["bits"] == 384, r
    looped[0] = False
    wire.rows.clear()
    mine, other = line.bytes(16), with_crc(line.bytes(41))
    await do(host, loader.again(img, {0: [mine[i] | mine[i + 1] << 8 for i in range(0, 16, 2)]}, programs_first=True))
    await line.frame(other, -100, 4_000)
    wire.on = False
    got = await do(host, loader.read(1))
    got += await do(host, loader.read(1))
    f = loader.ethernet_frame(got)
    assert f["good"] and f["data"] == other, f
    check_pair(wire, b"\x55" * 7 + b"\xd5" + with_crc(mine + bytes(28)), 3)
