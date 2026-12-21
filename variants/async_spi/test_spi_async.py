# SPDX-License-Identifier: Apache-2.0
"""Trial 15 B: words through the SCK clock domain. SCK from 3 to 90 MHz against clk = 48 MHz, any phase, aborts with SCK standing still."""

import random

import cocotb
from cocotb.clock import Clock
from cocotb.triggers import FallingEdge, RisingEdge, Timer

CLK_PS = 20834


class Chip:
    """The queues behind the crossing: 8 words each, emptied at some rate."""

    def __init__(self, dut):
        self.dut, self.q, self.got, self.every = dut, [[], []], [[], []], 1
        cocotb.start_soon(self.run())

    async def run(self):
        n = 0
        while True:
            self.dut.full.value = sum((len(q) == 8) << i for i, q in enumerate(self.q))
            await FallingEdge(self.dut.clk)                  # combinational outputs are settled
            p, w = int(self.dut.push.value), int(self.dut.word.value) if int(self.dut.push.value) else 0
            await RisingEdge(self.dut.clk)
            n += 1
            for i in (0, 1):
                if p >> i & 1:
                    assert len(self.q[i]) < 8
                    self.q[i].append(w)
                if self.q[i] and n % self.every == 0:
                    self.got[i].append(self.q[i].pop(0))


async def send(dut, half_ps, data, bits=None):
    n = 0
    dut.cs_n.value = 0
    await Timer(half_ps, "ps")
    for b in data:
        for i in range(7, -1, -1):
            if bits is not None and n == bits:
                await Timer(3 * half_ps, "ps")
                dut.cs_n.value = 1                           # cut off, SCK stays where it is (low)
                await Timer(200000, "ps")
                return
            dut.mosi.value = b >> i & 1
            await Timer(half_ps, "ps")
            dut.sck.value = 1
            await Timer(half_ps, "ps")
            dut.sck.value = 0
            n += 1
    await Timer(half_ps, "ps")
    dut.cs_n.value = 1
    await Timer(half_ps, "ps")


def frame(sm, words):
    return [0x1D, sm] + [b for w in words for b in (w >> 8, w & 255)]


@cocotb.test()
async def test_async(dut):
    dut.sck.value, dut.cs_n.value, dut.mosi.value, dut.rst_n.value, dut.full.value = 0, 1, 0, 0, 0
    cocotb.start_soon(Clock(dut.clk, CLK_PS, unit="ps").start())
    await Timer(100, "ns")
    dut.rst_n.value = 1
    chip = Chip(dut)
    r = random.Random(1)
    total = 0
    for mhz in (3, 6, 12, 24, 47.9, 48.1, 60, 75, 90):
        half = round(500000 / mhz)
        for _ in range(12):
            await Timer(r.randrange(1, 60000), "ps")
            sm = r.randrange(2)
            words = [r.randrange(0x10000) for _ in range(r.choice((1, 2, 7, 30, 60)))]
            before = len(chip.got[sm])
            await send(dut, half, frame(sm, words))
            await Timer(1000, "ns")
            assert chip.got[sm][before:] == words, f"{mhz} MHz"
            total += len(words)
        for bits in (3, 8, 15, 16, 17, 31, 32, 40, 47):      # cut off anywhere: only whole words arrive
            words = [r.randrange(0x10000) for _ in range(2)]
            before = len(chip.got[0])
            await send(dut, half, frame(0, words), bits)
            n = max(0, bits - 16) // 16
            assert chip.got[0][before:] == words[:n], (mhz, bits)
            total += n
    for other in ([0x0C, 0, 1, 2], [0x1D, 2, 1, 2], [0x1C, 0, 1, 2]):
        await send(dut, 10000, other)
    await Timer(500, "ns")
    assert int(dut.taken.value) == total and int(dut.lost.value) == 0
    # a slow consumer: words that find no place are counted, the ones before them stay in order
    chip.every = 200
    before = len(chip.got[1])
    words = list(range(40))
    await send(dut, 8000, frame(1, words))
    lost = int(dut.lost.value)
    await Timer(300, "us")
    back = chip.got[1][before:]
    assert 0 < lost < 40 and len(back) == 40 - lost, (lost, len(back))
    assert back == sorted(back) and set(back) <= set(words)
    dut._log.info(f"{total} words, up to 90 MHz SCK")
