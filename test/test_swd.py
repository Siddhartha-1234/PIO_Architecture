# SPDX-FileCopyrightText: © 2026 Siddhartha
# SPDX-License-Identifier: Apache-2.0
"""Serial Wire Debug (ARM ADIv5) in three instructions: SWCLK by side-set, direction and value of SWDIO from the queue, SWDIO back.

The host sends {drive, value} pairs, 8 clocks per word, the first pair on the left, and reads the line of 16 clocks per word. The
packets (request, turnaround, ACK, data, parity) stay in the host. An empty queue stops the clock with SWCLK low, which SWD allows.
Because the direction comes from the queue, the reply to a WAIT or a FAULT costs no program either: the host always sends the clocks
of one packet part, looks at the ACK and then sends the rest.
Against: a debug port written in Python from the packet description, which checks parity, turnaround and that nobody fights for the line.
"""

import random

import cocotb
from cocotb.triggers import FallingEdge

from pio_asm import (in_, out, side, pin_bases, execctrl, wrap, ctrl, side_setting,
                     SET_CLKDIV, SET_PINS, SET_EXECCTRL, SET_WRAP, SET_CTRL, SET_SIDE)
from test import uo_bit
from test_v21 import FastHost

SWDIO, SWCLK = 3, 10
PROGRAM = [side(out("pindirs", 1), 0), side(out("pins", 1), 0), side(in_("pins", 1, d=1), 1)]
OK, WAIT, FAULT = 1, 2, 4
IDCODE = 0x2BA01477


def lsb(value, n):
    return [value >> i & 1 for i in range(n)]


class Port:
    """A debug port. It samples on the rising edge and changes its output on the rising edge, a few clocks later."""

    def __init__(self, host, delay=3):
        self.host, self.delay = host, delay
        self.regs = {4: 0, 8: 0, 12: 0xDEADBEEF}
        self.fights, self.parity_errors, self.writes, self.answers = 0, 0, [], []
        self.ones, self.selected, self.state, self.bits, self.high, self.low = 0, False, "off", [], [], []
        cocotb.start_soon(self._run())

    async def _run(self):
        d, last, t, edge, drive, pipe = self.host.dut, 0, 0, 0, None, [None] * self.delay
        while True:
            await FallingEdge(d.clk)
            t += 1
            clk = uo_bit(d, SWCLK - 8)
            theirs = int(d.uio_oe.value) >> SWDIO & 1
            pipe = pipe[1:] + [drive]
            mine = pipe[0]
            if theirs and mine is not None:
                self.fights += 1
            level = int(d.uio_out.value) >> SWDIO & 1 if theirs else 1 if mine is None else mine       # pull-up
            d.uio_in.value = level << SWDIO
            if clk and not last:
                self.low.append(t - edge)
                edge = t
                drive = self.rise(level)
            elif last and not clk:
                self.high.append(t - edge)
                edge = t
            last = clk

    def rise(self, b):
        """One clock. Returns what the port drives after this edge (None = nothing)."""
        self.ones = self.ones + 1 if b else 0
        if self.ones >= 50 and self.state in ("off", "idle", "dead"):
            self.state, self.bits = "reset", []
            return None
        s = self.state
        if s in ("off", "dead"):
            return None
        if s == "reset":                                     # the first 0 after the line reset, then two idle clocks are enough
            if not b:
                self.state = "idle"
            return None
        if s == "idle":
            if b:
                self.state, self.bits = "request", [1]
            return None
        self.bits.append(b)
        n = len(self.bits)
        if s == "request" and n == 8:
            _, ap, rd, a2, a3, par, stop, park = self.bits
            if par != ap ^ rd ^ a2 ^ a3 or stop or not park:
                self.state = "dead"                          # a bad request gets no answer until the next line reset
                return None
            self.rd, self.addr = rd, a2 << 2 | a3 << 3
            self.ack = self.answers.pop(0) if self.answers else OK
            word = IDCODE if self.addr == 0 else self.regs[self.addr]
            self.out = lsb(self.ack, 3) + (lsb(word, 32) + [bin(word).count("1") & 1] if rd and self.ack == OK else [])
            self.state, self.bits = "answer", []
            return None                                      # turnaround clock
        if s == "answer":
            if self.out:
                return self.out.pop(0)
            self.state, self.bits = ("write", []) if self.ack == OK and not self.rd else ("turn", [])
            return None                                      # the next clock is the turnaround, then the host drives
        if s == "turn":
            self.state = "idle"
            return None
        if s == "write" and n == 33 + 1:
            data = sum(v << i for i, v in enumerate(self.bits[1:33]))
            if bin(data).count("1") & 1 != self.bits[33]:
                self.parity_errors += 1
            elif self.addr:
                self.regs[self.addr] = data
                self.writes.append((self.addr, data))
            self.state = "idle"
        return None


class Swd:
    """The host side."""

    def __init__(self, host):
        self.host = host

    async def start(self, div):
        h = self.host
        await h.load_fast(0x40, PROGRAM)
        for sel, v in ((SET_CLKDIV, div), (SET_PINS, pin_bases(out_base=SWDIO, in_base=SWDIO)), (SET_EXECCTRL, execctrl(out_shr=0, in_shr=0)),
                       (SET_WRAP, wrap(0, 2)), (SET_CTRL, ctrl(autopush=1)), (SET_SIDE, side_setting(SWCLK, autopull=1))):
            await h.setting(0, sel, v)
        await h.run(1)

    async def clock(self, pairs):
        """[(drive, value)]: whole words of 16 clocks. Returns the line at every rising edge."""
        assert len(pairs) % 16 == 0
        words, back = [], []
        for i in range(0, len(pairs), 8):
            words.append(sum((d << 1 | v) << 14 - 2 * k for k, (d, v) in enumerate(pairs[i:i + 8])))
        while words or len(back) < len(pairs):
            if words:
                await self.host.write_fast(0, words[:4])
                words = words[4:]
            for w in await self.host.read_fast(0):
                back += [w >> k & 1 for k in range(15, -1, -1)]
        return back

    async def line_reset(self):
        """Out of JTAG: 51 ones or more, the code E79E, ones again, then idle."""
        one, seq = [(1, 1)] * 56, [(1, b) for b in lsb(0xE79E, 16)]
        await self.clock(one + seq + one + [(1, 0)] * 16)

    async def packet(self, ap, rd, addr, data=0, bad_parity=0, bad_request=0):
        """One transfer. (ACK, data or None, parity right)"""
        a2, a3 = addr >> 2 & 1, addr >> 3 & 1
        req = [1, ap, rd, a2, a3, ap ^ rd ^ a2 ^ a3 ^ bad_request, 0, 1]
        # 4 idle clocks, request, turnaround, ACK = 16 clocks: then the host decides
        got = await self.clock([(1, 0)] * 4 + [(1, b) for b in req] + [(0, 0)] * 4)
        ack = got[13] | got[14] << 1 | got[15] << 2
        if ack == OK and rd:
            got = await self.clock([(0, 0)] * 34 + [(1, 0)] * 14)             # data, parity, turnaround, idle
            v = sum(b << i for i, b in enumerate(got[:32]))
            return ack, v, got[32] == bin(v).count("1") & 1
        if ack == OK:
            par = bin(data).count("1") & 1 ^ bad_parity
            await self.clock([(0, 0)] + [(1, b) for b in lsb(data, 32) + [par]] + [(1, 0)] * 14)
        else:
            await self.clock([(0, 0)] * 1 + [(1, 0)] * 15)
        return ack, None, True


async def begin(dut, div):
    host = FastHost(dut)
    await host.reset()
    port, swd = Port(host), Swd(host)
    await swd.start(div)
    await swd.line_reset()
    return host, port, swd


@cocotb.test()
async def test_swd_registers(dut):
    """Read the identification, write and read registers, Nobody drives against the other."""
    host, port, swd = await begin(dut, 3)
    assert await swd.packet(0, 1, 0) == (OK, IDCODE, True)
    r = random.Random(11)
    for _ in range(4):
        a, v = r.choice((4, 8)), r.randrange(1 << 32)
        assert (await swd.packet(0, 0, a, v))[0] == OK
        assert port.writes[-1] == (a, v)
        assert await swd.packet(0, 1, a) == (OK, v, True)
    assert port.fights == 0 and port.parity_errors == 0
    dut._log.info(f"SWCLK low {min(port.low[1:])} clocks or more, high {set(port.high)} clocks: "
                  f"{48 / (min(port.low[1:]) + min(port.high)):.1f} MHz")


@cocotb.test()
async def test_swd_wait_fault_errors(dut):
    """WAIT and FAULT end the packet after the ACK, a wrong parity is refused by the port, a bad request gets no answer until the
    next line reset."""
    host, port, swd = await begin(dut, 6)
    port.answers = [WAIT, FAULT, OK]
    assert [(await swd.packet(0, 1, 0))[0] for _ in range(2)] == [WAIT, FAULT]
    assert await swd.packet(0, 1, 0) == (OK, IDCODE, True)
    await swd.packet(0, 0, 4, 0x12345678, bad_parity=1)
    assert port.parity_errors == 1 and port.writes == []
    assert (await swd.packet(0, 1, 0, bad_request=1))[0] == 7, "nobody drives the line: the pull-up"
    assert (await swd.packet(0, 1, 0))[0] == 7
    await swd.line_reset()
    assert await swd.packet(0, 1, 0) == (OK, IDCODE, True)
    assert port.fights == 0
