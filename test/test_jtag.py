# SPDX-FileCopyrightText: © 2026 Siddhartha
# SPDX-License-Identifier: Apache-2.0
"""A JTAG controller in two instructions: TCK by side-set, TDI and TMS from the queue, TDO back to the queue.

The host sends {TDI, TMS} pairs, 8 clocks per word, the first pair on the left (bit 15 = TDI, bit 14 = TMS), and reads the TDO of
16 clocks per word, the first on the left. The TAP state diagram stays in the host. A scan may have any length: the host fills
the last word with clocks in Run-Test/Idle, where TMS = 0 changes nothing. An empty queue stops the clock with TCK low, a full
receive queue stops it with TCK high; a TAP allows both for any time.
Against: two TAPs in a chain (IEEE 1149.1, all 16 states), written in Python from the standard's state diagram.
"""

import random

import cocotb
from cocotb.triggers import FallingEdge

from pio_asm import (in_, out, side, pin_bases, execctrl, wrap, ctrl, side_setting,
                     SET_CLKDIV, SET_PINS, SET_EXECCTRL, SET_WRAP, SET_CTRL, SET_SIDE)
from test import uo_bit
from test_v21 import FastHost

TMS, TDI, TCK, TDO = 8, 9, 10, 15
PROGRAM = [side(out("pins", 2), 0), side(in_("pins", 1), 1)]
#          TMS = 0, TMS = 1
NEXT = {"TLR": ("RTI", "TLR"), "RTI": ("RTI", "SelDR"), "SelDR": ("CapDR", "SelIR"), "CapDR": ("ShDR", "Ex1DR"), "ShDR": ("ShDR", "Ex1DR"),
        "Ex1DR": ("PaDR", "UpDR"), "PaDR": ("PaDR", "Ex2DR"), "Ex2DR": ("ShDR", "UpDR"), "UpDR": ("RTI", "SelDR"),
        "SelIR": ("CapIR", "TLR"), "CapIR": ("ShIR", "Ex1IR"), "ShIR": ("ShIR", "Ex1IR"), "Ex1IR": ("PaIR", "UpIR"),
        "PaIR": ("PaIR", "Ex2IR"), "Ex2IR": ("ShIR", "UpIR"), "UpIR": ("RTI", "SelDR")}


class Tap:
    """One device: IDCODE, BYPASS and a data register of any length. Registers are lists, index 0 leaves first."""

    def __init__(self, ir_len, idcode, id_ir, user_ir, user_len):
        self.state, self.ir_len, self.idcode, self.id_ir, self.user_ir = "TLR", ir_len, idcode, id_ir, user_ir
        self.ir, self.user, self.sh, self.tdo = id_ir, [0] * user_len, [], 1

    def rise(self, tms, tdi):
        s = self.state
        if s == "CapIR":
            self.sh = [1] + [0] * (self.ir_len - 1)
        elif s == "CapDR":
            self.sh = [self.idcode >> i & 1 for i in range(32)] if self.ir == self.id_ir else self.user[:] if self.ir == self.user_ir else [0]
        elif s in ("ShIR", "ShDR"):
            self.sh = self.sh[1:] + [tdi]
        self.state = NEXT[s][tms]
        if self.state == "TLR":
            self.ir = self.id_ir

    def fall(self):
        if self.state == "UpIR":
            self.ir = sum(b << i for i, b in enumerate(self.sh))
        elif self.state == "UpDR" and self.ir == self.user_ir:
            self.user = self.sh[:]
        self.tdo = self.sh[0] if self.state in ("ShIR", "ShDR") else 1


class Chain:
    """TDI -> taps[0] -> taps[1] -> TDO, on the pins. Checks the clock and the setup and hold times."""

    def __init__(self, host, taps, tdo_delay=2):
        self.host, self.taps, self.delay = host, taps, tdo_delay
        self.rises, self.high, self.low, self.setup, self.hold = [], [], [], [], []
        cocotb.start_soon(self._run())

    async def _run(self):
        d, t, last, changed, pipe, edge = self.host.dut, 0, (0, 0, 0), 0, [1] * self.delay, 0
        while True:
            await FallingEdge(d.clk)
            t += 1
            now = tuple(uo_bit(d, p - 8) for p in (TCK, TMS, TDI))
            if now[1:] != last[1:]:
                changed = t
                if self.rises:
                    self.hold.append(t - self.rises[-1])
            if now[0] and not last[0]:
                self.low.append(t - edge)
                self.setup.append(t - changed)
                self.rises.append(t)
                edge, bit = t, now[2]
                for tap in self.taps:
                    out_ = tap.tdo
                    tap.rise(now[1], bit)
                    bit = out_
            elif last[0] and not now[0]:
                self.high.append(t - edge)
                edge = t
                for tap in self.taps:
                    tap.fall()
            last = now
            pipe = pipe[1:] + [self.taps[-1].tdo]
            self.host.set_ui(TDO - 12, pipe[0])


class Jtag:
    """The host side: it knows the state diagram only as the usual TMS sequences between Run-Test/Idle and the shift states."""

    def __init__(self, host):
        self.host, self.clocks = host, 0

    async def start(self, div):
        h = self.host
        await h.load_fast(0x40, PROGRAM)
        for sel, v in ((SET_CLKDIV, div), (SET_PINS, pin_bases(out_base=TMS, in_base=TDO)), (SET_EXECCTRL, execctrl(out_shr=0, in_shr=0)),
                       (SET_WRAP, wrap(0, 1)), (SET_CTRL, ctrl(autopush=1)), (SET_SIDE, side_setting(TCK, autopull=1))):
            await h.setting(0, sel, v)
        await h.run(1)

    async def clock(self, pairs):
        """[(tms, tdi)], starting and ending in Run-Test/Idle or Test-Logic-Reset. Returns the TDO of every clock."""
        n, pairs = len(pairs), pairs + [(0, 0)] * (-len(pairs) % 16)
        v = [tdi << 1 | tms for tms, tdi in pairs]
        todo = [sum(b << 14 - 2 * k for k, b in enumerate(v[i:i + 8])) for i in range(0, len(v), 8)]
        back = []
        for _ in range(100 + 4 * len(todo)):
            if todo:
                a = await self.host.write_fast(0, todo[:6])
                todo = todo[sum(lo != 0 for _, lo in a):]
            back += await self.host.read_fast(0)
            if not todo and len(back) == len(pairs) // 16:
                break
        assert len(back) == len(pairs) // 16, f"{len(back)} words of {len(pairs) // 16}"
        self.clocks += len(pairs)
        return [w >> i & 1 for w in back for i in range(15, -1, -1)][:n]

    async def reset(self):
        await self.clock([(1, 1)] * 5 + [(0, 1)])

    async def scan(self, bits, ir=False):
        """From Run-Test/Idle through one IR or DR scan and back. The first bit goes first; returns as many bits."""
        head = [(1, 0)] * (2 if ir else 1) + [(0, 0)] * 2
        tdo = await self.clock(head + [(int(i == len(bits) - 1), b) for i, b in enumerate(bits)] + [(1, 0), (0, 0)])
        return tdo[len(head):len(head) + len(bits)]


def num(bits):
    return sum(b << i for i, b in enumerate(bits))


def lsb(v, n):
    return [v >> i & 1 for i in range(n)]


async def bench(dut, div, user_len=41, tdo_delay=2):
    host = FastHost(dut)
    await host.reset()
    taps = [Tap(4, 0x1362D093, 9, 2, user_len), Tap(5, 0x120034E5, 1, 0x11, 70)]
    chain = Chain(host, taps, tdo_delay)
    j = Jtag(host)
    await j.start(div)
    return j, taps, chain


@cocotb.test()
async def test_jtag_idcode(dut):
    """Reset the TAPs, read both IDCODEs without touching the instruction register. TCK 4 MHz, setup and hold half a period."""
    j, taps, chain = await bench(dut, 6)
    for t in taps:
        t.state = "ShIR"                                     # anywhere: five clocks with TMS = 1 must be enough
    await j.reset()
    assert [t.state for t in taps] == ["RTI"] * 2
    ids = await j.scan([1] * 64)
    assert (num(ids[:32]), num(ids[32:])) == (taps[1].idcode, taps[0].idcode), f"{num(ids):016x}"
    period = [b - a for a, b in zip(chain.rises, chain.rises[1:])]
    assert min(period) == 12 and min(chain.high) >= 6 and min(chain.low[1:]) >= 6, "TCK at most 4 MHz"
    assert min(chain.setup) >= 5 and min(chain.hold) >= 5, (min(chain.setup), min(chain.hold))
    dut._log.info(f"JTAG: {len(PROGRAM)} words, IDCODEs {num(ids[32:]):08X} {num(ids[:32]):08X}, setup {min(chain.setup)}, hold {min(chain.hold)} clocks")


@cocotb.test()
async def test_jtag_scans(dut):
    """IR and DR scans of 1 to 200 bits with TDO capture: capture values, bypass, a register written and read back in both devices."""
    for div, delay in ((6, 2), (6, 3), (24, 6)):
        j, taps, _ = await bench(dut, div, tdo_delay=delay)
        r = random.Random(div + delay)
        await j.reset()
        assert await j.scan(lsb(0x1F, 5) + lsb(0xF, 4), ir=True) == [1, 0, 0, 0, 0, 1, 0, 0, 0], "the capture values"
        assert (taps[0].ir, taps[1].ir) == (0xF, 0x1F)
        for n in (1, 2, 15, 16, 17, 31, 33, 200):            # both in bypass: the data comes out two bits later
            data = [r.randrange(2) for _ in range(n)]
            assert await j.scan(data) == ([0, 0] + data)[:n], f"bypass, {n} bits"
        await j.scan(lsb(0x11, 5) + lsb(2, 4), ir=True)      # the first bits end in the last device
        a, b = [[r.randrange(2) for _ in range(n)] for n in (41, 70)]
        assert await j.scan(b + a) == [0] * 111
        assert (taps[0].user, taps[1].user) == (a, b)
        assert await j.scan([0] * 111) == b + a, "read back"
        await j.scan(lsb(0x1F, 5) + lsb(9, 4), ir=True)      # one IDCODE, the other in bypass
        assert num((await j.scan([0] * 33))[1:]) == taps[0].idcode
        await dut_reset(j)


async def dut_reset(j):
    await j.host.run(0)


@cocotb.test()
async def test_jtag_slow_host(dut):
    """The host makes a pause in the middle of a scan, on either queue: the clock stops, no bit is lost."""
    j, taps, chain = await bench(dut, 6)
    await j.reset()
    n = 16 * 14 - 5                                          # 14 words back: more than the queue holds
    pairs = [(1, 0), (0, 0), (0, 0)] + [(int(i == n - 1), i % 3 == 0) for i in range(n)] + [(1, 0), (0, 0)]
    v = [int(tdi) << 1 | tms for tms, tdi in pairs]
    words = [sum(b << 14 - 2 * k for k, b in enumerate(v[i:i + 8])) for i in range(0, len(v), 8)]
    begin, todo = len(chain.rises), words
    while todo:                                              # nobody reads
        a = await j.host.write_fast(0, todo[:3])
        todo = todo[sum(lo != 0 for _, lo in a):]
        await j.host.cycles(700)
        if len(chain.rises) - begin == 16 * 9:               # it stands still: 8 words and the last bit of the ninth
            break
    assert len(chain.rises) - begin == 16 * 9 and uo_bit(dut, TCK - 8) == 1
    back = []
    while len(back) < 14:
        back += await j.host.read_fast(0)
        if todo:
            a = await j.host.write_fast(0, todo[:3])
            todo = todo[sum(lo != 0 for _, lo in a):]
    bits = [w >> i & 1 for w in back for i in range(15, -1, -1)][3:3 + n]
    assert num(bits[:32]) == taps[1].idcode and num(bits[32:64]) == taps[0].idcode
    assert bits[64:] == [int(i % 3 == 0) for i in range(n - 64)]
