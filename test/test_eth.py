# SPDX-FileCopyrightText: © 2026 Siddhartha
# SPDX-License-Identifier: Apache-2.0
"""10BASE-T through the pins of the whole chip (Ethernet build, 60 MHz): the host fills and empties the queues over the four-wire link
while the frame is on the wire. The other end is written here from the description of the line: Manchester code, FCS from zlib.

Skipped in a build without the Ethernet block (capability word 11, bit 8).
"""

import random
import zlib

import cocotb
from cocotb.triggers import FallingEdge, RisingEdge

from test_v31 import Host31
from v3host import Recorder, OK, VALUE, CONFLICT

BIT, WORD = 6, 96                                            # clocks
TXP, TXN, RX = 8, 9, 15


def payload(n, seed):
    r = random.Random(seed)
    return bytes([0xFF] * 6 + [2, 0, 0, 0, 0, 1] + [r.randrange(256) for _ in range(n - 12)])


def fcs(data):
    return zlib.crc32(data).to_bytes(4, "little")


def words(data):
    data = data + b"\0" * (len(data) & 1)
    return [data[i] | data[i + 1] << 8 for i in range(0, len(data), 2)]


async def bench(dut, mode, pins=TXP | TXN << 5 | 8 << 10):
    host = Host31(dut)
    await host.fresh()
    if not host.has["eth"]:
        dut._log.warning("NOT TESTED: this build has no Ethernet block")
        return None
    assert await host.cap(9) == 60000, "10BASE-T needs 60 MHz"
    await host.cfg(0xE00, mode, pins)
    await host.cfg(0, 1)
    return host


def decode(plus, minus):
    """The frames on the pair: the first edge finds the bit grid, then the level in the second half of every bit is the bit."""
    out, i, n = [], 0, len(plus)
    while i < n:
        if plus[i] == minus[i]:
            assert plus[i] == 0, "idle = both low"
            i += 1
            continue
        start, bits = i, []
        while i + BIT <= n and plus[i] != minus[i]:
            cell = plus[i:i + BIT]
            if len(set(cell)) == 1:                          # no edge in the middle: the end of the frame
                break
            assert cell in ([0, 0, 0, 1, 1, 1], [1, 1, 1, 0, 0, 0]) and all(p != m for p, m in zip(plus[i:i + BIT], minus[i:i + BIT])), cell
            bits.append(cell[-1])
            i += BIT
        tail = i
        while i < n and plus[i] != minus[i]:
            i += 1
        out.append((start, bits, i - tail))
    return out


def frame(bits):
    assert len(bits) % 8 == 0 and bits[:64] == [1, 0] * 31 + [1, 1], "preamble and start"
    b = bytes(sum(v << k for k, v in enumerate(bits[i:i + 8])) for i in range(64, len(bits), 8))
    return b[:-4], b[-4:] == fcs(b[:-4])


@cocotb.test()
async def test_eth_transmit(dut):
    """A frame of 101 bytes and one of 20 bytes, which the chip fills up to 60, back to back with the gap of 9.6 us."""
    host = await bench(dut, 1)
    if not host:
        return
    a, b = payload(101, 1), payload(20, 2)
    ws = [len(a)] + words(a) + [len(b)] + words(b)
    assert await host.q_write(0, ws[:8]) == 0xFF
    rec = Recorder(dut)
    t = {"now": 0, "begin": None}

    async def clock():
        while True:
            await FallingEdge(dut.clk)
            t["now"] += 1
            if t["begin"] is None and int(dut.uo_out.value) & 3:
                t["begin"] = t["now"]
    cocotb.start_soon(clock())
    await host.start_fabric()
    sent = 8

    def taken():
        """Words that the chip has fetched. The host knows the speed of the line and needs no answer."""
        if t["begin"] is None:
            return 1
        r, n = (t["now"] - t["begin"]) // BIT, 0             # bits since the first one
        for data in (a, b):
            if r >= 0:
                n += 1 + min(len(words(data)), max(0, (r - 64) // 16))
            r -= 64 + 8 * max(60, len(data)) + 32 + 96 + 4
        return n
    while sent < len(ws):
        if sent - taken() <= 4:
            await host.q_write(0, ws[sent:sent + 4])
            sent += 4
        else:
            await host.cycles(8)
    await host.cycles(BIT * 8 * 120)
    rec.on = False
    fr = decode(rec.pin(TXP), rec.pin(TXN))
    assert len(fr) == 2 and [f[2] for f in fr] == [18, 18], "each frame ends with 300 ns high"
    assert frame(fr[0][1]) == (a, True) and frame(fr[1][1]) == (b + bytes(40), True)
    gap = fr[1][0] - (fr[0][0] + len(fr[0][1]) * BIT)
    assert 96 * BIT <= gap < 110 * BIT, gap
    assert await host.get(0x8115) & 0x1800 == 0, "no underrun, no wrong length"


@cocotb.test()
async def test_eth_receive(dut):
    """Two frames from the wire, the second one 200 ppm fast with a wrong bit. The host reads while they come in."""
    host = await bench(dut, 2)
    if not host:
        return
    host.set_ui(3, 0)
    await host.start_fabric()
    a, b = payload(100, 3), bytearray(payload(75, 4))
    fb = fcs(bytes(b))
    b[30] ^= 0x10

    async def wire():
        t, edges, lv = 0.0, [], 0
        for data, bit in ((a + fcs(a), 6.0), (bytes(b) + fb, 6.0 * (1 - 2e-4))):
            bits = [1, 0] * 31 + [1, 1] + [v >> k & 1 for v in data for k in range(8)]
            for v in bits:
                edges += [(t, 1 - v), (t + bit / 2, v)]
                t += bit
            edges += [(t, 1), (t + 3 * bit, 0)]
            t += 96 * bit
        for k in range(int(t) + 10):
            await RisingEdge(dut.clk)
            while edges and edges[0][0] <= k:
                lv = edges.pop(0)[1]
            host.set_ui(3, lv)
    task, got = cocotb.start_soon(wire()), []
    while not task.done():
        got += await host.q_read(0)
    for _ in range(4):
        got += await host.q_read(0)
    wa, wb = words(a + fcs(a)), words(bytes(b) + fb)
    assert got[:len(wa)] == wa and got[len(wa)] == 0x8000 | 104, f"good frame, {hex(got[len(wa)])}"
    assert got[len(wa) + 1:-1] == wb and got[-1] == 0x2000 | 79, f"wrong FCS, {hex(got[-1])}"
    s = await host.get(0x8115)
    assert s & 15 == 2 and s & 0x8400 == 0x8400, f"two frames, link, one bad: {s:04x}"
    assert await host.get(0x8112) >> 11 & 1, "link flag"


@cocotb.test()
async def test_eth_settings(dut):
    """Impossible pins and a queue with a second owner are refused; without a cable the chip sends nothing but idle."""
    host = await bench(dut, 1, TXP | TXP << 5)
    if not host:
        return
    assert await host.ctl(1) == CONFLICT, "both outputs on one pin"
    await host.cfg(0xE01, TXP | 15 << 5)
    assert await host.ctl(1) != OK, "pin 15 is an input"
    await host.cfg(0xE01, TXP | TXN << 5)
    await host.shifter(0, 1, 8, 11, queue=0)
    await host.timer(0, clk=12)
    assert await host.ctl(1) == VALUE and await host.get(0x8002) == 0x00FE, "queue TX0 has two readers"
    await host.shifter(0, 1, 8, TXN, queue=1)
    assert await host.ctl(1) == CONFLICT, "pin 9 has two drivers"
    await host.shifter(0, 0, 0, NONE_PIN)
    assert await host.ctl(1) == OK
    await host.cycles(200)
    assert int(dut.uo_out.value) & 3 == 0


NONE_PIN = 31
