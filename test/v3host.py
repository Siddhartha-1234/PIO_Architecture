# SPDX-FileCopyrightText: © 2026 Siddhartha
# SPDX-License-Identifier: Apache-2.0
"""The host side of the version 3 commands, and recorders for the pins. Used by the V3 tests."""

import cocotb
from cocotb.triggers import FallingEdge

import test as base
from test_v21 import FastHost
from pio_asm import (jmp, wait, in_, out, push, pull, mov, set_, pin_bases, execctrl, wrap,
                     SET_CLKDIV, SET_PINS, SET_EXECCTRL, SET_WRAP, SET_PC)

DISARM, COMMIT, ARM, ABORT, CLEAR = range(5)
OK, LOCKED, NO_ADDR, ORDER, CONFLICT, VALUE, NOT_OUT, ENDING = range(8)
HALT, STEP, CONTINUE, SNAPSHOT = range(4)
TIMER, SHIFTER, LUT, MATCH, DEADLINE, BREAK, DEBUG = 0x100, 0x200, 0x300, 0x400, 0x410, 0x500, 0x502
NONE = 31


class V3Host(FastHost):
    async def cfg(self, addr, *words):
        for i, w in enumerate(words):
            await self.xfer([0x11, addr + i >> 8, addr + i & 255, w >> 8, w & 255])

    async def get(self, addr):
        a = await self.xfer([0x12, addr >> 8, addr & 255, 0, 0])
        return a[3] << 8 | a[4]

    async def cap(self, index):
        a = await self.xfer([0x10, index, 0, 0])
        return a[2] << 8 | a[3]

    async def ctl(self, op):
        await self.xfer([0x14, op])
        return await self.get(0x8001)

    async def irq_set(self, mask):
        await self.xfer([0x13, mask])

    async def debug(self, sm, op):
        await self.xfer([0x15, sm, op])

    async def ack(self, mask):
        await self.xfer([0x16, mask >> 8, mask & 255])

    async def events(self):
        return await self.get(0x8003)

    async def start_fabric(self):
        """Commit and arm, both must succeed."""
        r = await self.ctl(COMMIT)
        assert r == OK, f"commit: result {r} at {await self.get(0x8002):04x}"
        assert await self.ctl(ARM) == OK

    async def fresh(self):
        await self.reset()
        await self.xfer([0x09, 0xE3])

    # ---- four data wires (commands 1C and 1D): MOSI or MISO is bit 0, pins 5, 6, 7 are bits 1, 2, 3
    HALF = 4

    async def q_clock(self):
        """One SCK period. Returns the four lines at the rising edge."""
        await self.cycles(self.HALF)
        q = (int(self.dut.uio_out.value) >> 5) << 1 | int(self.dut.uo_out.value) >> 7
        self.quad_oe = int(self.dut.uio_oe.value) >> 5
        self.set_ui(1, 1)
        await self.cycles(self.HALF)
        self.set_ui(1, 0)
        return q

    async def q_head(self, cmd, sm):
        """The command and the state machine on one wire. Returns the answer in the second byte: FF = go on."""
        self.set_ui(0, 0)
        a = 0
        for b in (cmd, sm):
            for i in range(7, -1, -1):
                self.set_ui(2, b >> i & 1)
                a = a << 1 | await self.q_clock() & 1
        return a & 255

    async def q_end(self):
        await self.cycles(self.HALF)
        self.set_ui(0, 1)
        self.dut.uio_in.value = 0
        await self.cycles(12)

    async def q_write(self, sm, words):
        a = await self.q_head(0x1C, sm)
        for w in words if a == 0xFF else ():
            for s in (12, 8, 4, 0):
                self.set_ui(2, w >> s & 1)
                self.dut.uio_in.value = (w >> s & 14) << 4
                await self.q_clock()
                assert self.quad_oe == 0, "the chip does not drive while the host does"
        await self.q_end()
        return a

    async def q_read(self, sm):
        a, got = await self.q_head(0x1D, sm), []
        for _ in range(await self.q_clock() if a == 0xFF else 0):
            w = 0
            for _ in range(4):
                w = w << 4 | await self.q_clock()
            got.append(w)
        await self.q_end()
        return got

    async def timer(self, t, mode=1, half=4, toggles=16, clk=NONE, sel=NONE, lead=0, hold=0, trig=1, cpol=0, cpha=0, sel_high=0):
        await self.cfg(TIMER + 16 * t, mode, half, toggles, clk, sel, lead, hold, trig, cpol | cpha << 1 | sel_high << 2)

    async def shifter(self, s, role, width, pin, src=0, queue=1, lsb=0, od=0, idle=0):
        await self.cfg(SHIFTER + 16 * s, role, width, pin, src, queue, lsb | od << 1 | idle << 2)

    async def lut(self, n, i0=0, i1=0, i2=0, i3=0, truth=0, mode=0, reset=0, irq=0):
        await self.cfg(LUT + 4 * n, i0 | i1 << 5 | i2 << 10, i3 | mode << 5 | reset << 7 | 1 << 8 | irq << 9, truth)

    async def program(self, sm, words, *settings):
        await self.load_fast(0x80 if sm else 0x40, words)
        for sel, v in ((SET_WRAP, wrap(0, len(words) - 1)), *settings, (SET_PC, 0)):
            await self.setting(sm, sel, v)


class Recorder:
    """All output pins (uo 0-6, uio 0-7, uio_oe) at every falling clock edge."""

    def __init__(self, dut):
        self.dut, self.rows, self.on = dut, [], True
        cocotb.start_soon(self.run())

    async def run(self):
        while self.on:
            await FallingEdge(self.dut.clk)
            self.rows.append((int(self.dut.uo_out.value) & 0xFF, int(self.dut.uio_out.value), int(self.dut.uio_oe.value)))

    def pin(self, n):
        return [r[0] >> (n - 8) & 1 if n >= 8 else r[1] >> n & 1 for r in self.rows]

    def oe(self, n):
        return [r[2] >> n & 1 for r in self.rows]


def edges(levels):
    """[(index, new level)] of every change."""
    return [(i, levels[i]) for i in range(1, len(levels)) if levels[i] != levels[i - 1]]
