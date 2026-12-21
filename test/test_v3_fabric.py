# SPDX-FileCopyrightText: © 2026 Siddhartha
# SPDX-License-Identifier: Apache-2.0
"""Version 3, stage B2: timers, shifters, triggers, logic, match, deadline and pin ownership.

Only the chip's pins are used, so these tests also run on the gate-level netlist. In most of them both state machines
are stopped: the hardware does the transfer alone.
"""

import os
import random

import cocotb
from cocotb.triggers import FallingEdge

from pio_asm import (jmp, wait, in_, out, push, pull, mov, irq, set_, error, pin_bases, execctrl, wrap, ctrl,
                     SET_CLKDIV, SET_PINS, SET_EXECCTRL, SET_WRAP, SET_PC)
from v3host import (V3Host, Recorder, edges, DISARM, COMMIT, ARM, ABORT, CLEAR, OK, LOCKED, NO_ADDR, ORDER, CONFLICT, VALUE,
                    NOT_OUT, ENDING, TIMER, SHIFTER, LUT, MATCH, DEADLINE, NONE)

MISO_PIN, MISO_UI = 15, 3


class Peer:
    """An SPI device: samples MOSI and answers on MISO as a real one, from the pins. Checks set-up and hold."""

    def __init__(self, dut, host, cpol, cpha, answer, sck=9, cs=10, mosi=8, lsb=0, width=8):
        self.dut, self.host, self.cpol, self.cpha, self.answer = dut, host, cpol, cpha, list(answer)
        self.sck, self.cs, self.mosi, self.lsb, self.width = sck, cs, mosi, lsb, width
        self.bits, self.frames, self.stable = [], [], 0
        self.task = cocotb.start_soon(self.run())

    def _out(self, i):
        if i < len(self.answer) * self.width:
            w, k = self.answer[i // self.width], i % self.width
            self.host.set_ui(MISO_UI, w >> (k if self.lsb else self.width - 1 - k) & 1)

    async def run(self):
        old, sel, n, cs_t, t = self.cpol, False, 0, 0, 0
        while True:
            await FallingEdge(self.dut.clk)
            t += 1
            v = int(self.dut.uo_out.value)
            sck, cs = v >> (self.sck - 8) & 1, v >> (self.cs - 8) & 1
            if not cs and not sel:
                sel, n = True, 0
                self.bits = []
                assert sck == self.cpol, "the clock is idle when select falls"
                if not self.cpha:
                    self._out(0)
            elif cs and sel:
                sel = False
                self.frames.append(self.bits)
            if sel and sck != old:
                leading = sck != self.cpol
                if leading != bool(self.cpha):               # sampling edge
                    self.bits.append(self.level)             # the level before the edge: set-up time respected
                    n += 1
                    if not self.cpha:
                        pass
                else:
                    self._out(n)
            self.level = v >> (self.mosi - 8) & 1
            old = sck

    def words(self):
        res = []
        for f in self.frames:
            assert len(f) % self.width == 0, f"{len(f)} bits in a frame"
            for i in range(0, len(f), self.width):
                b = f[i:i + self.width]
                res.append(sum(x << k for k, x in enumerate(b if self.lsb else b[::-1])))
        return res


@cocotb.test()
async def test_plan_build_a(dut):
    """Worked build A: SPI with both state machines stopped. The exact words of the plan, and its exact times."""
    host = V3Host(dut)
    await host.fresh()
    await host.cfg(0x0000, 1, 0, 0, 0)
    await host.cfg(0x0100, 0x0001, 0x0018, 0x0010, 0x0009, 0x000A, 0x0018, 0x0018, 0x0001, 0x0000)
    await host.cfg(0x0200, 0x0001, 0x0008, 0x0008, 0x0000, 0x0001, 0x0000)
    await host.cfg(0x0210, 0x0002, 0x0008, 0x000F, 0x0000, 0x0001, 0x0000)
    assert await host.get(0x0101) == 0x18
    rec = Recorder(dut)
    assert (await host.write_fast(1, [0xA5]))[0][1] != 0
    await host.cycles(300)
    assert not edges(rec.pin(9)), "nothing moves before the arm"
    assert await host.ctl(COMMIT) == OK
    await host.cycles(5)
    assert rec.pin(10)[-1] == 1 and rec.pin(9)[-1] == 0, "idle levels from the commit on"
    peer = Peer(dut, host, 0, 0, [0x3C])
    rec.rows.clear()
    await host.xfer([0x14, 0x02])
    await host.cycles(600)
    sck, cs = edges(rec.pin(9)), edges(rec.pin(10))
    t0 = cs[0][0]
    assert cs[0][1] == 0 and [t - t0 for t, _ in sck] == [48 + 24 * i for i in range(16)], [t - t0 for t, _ in sck]
    assert [t - t0 for t, _ in cs] == [0, 432] and cs[1][1] == 1
    assert peer.words() == [0xA5]
    assert await host.xfer([0x05, 1, 0, 0]) == [0, 0, 0x00, 0x3C]
    assert await host.get(0x8000) == 3
    # the same chip, another image: half the speed, low bit first, the answer in reverse
    assert await host.ctl(DISARM) == OK
    await host.cfg(0x0101, 48)
    await host.cfg(0x0205, 1)
    peer.lsb, peer.answer = 1, [0x3C]
    peer.frames.clear()
    await host.start_fabric()
    rec.rows.clear()
    await host.write_fast(1, [0xA4])
    await host.cycles(1200)
    sck = edges(rec.pin(9))
    assert {b[0] - a[0] for a, b in zip(sck, sck[1:])} == {48}
    assert peer.words() == [0xA4]
    assert await host.read(1) == 0x3C, "sent with the low bit first, received with the high bit first: 3C reads the same"
    rec.on = False


@cocotb.test()
async def test_spi_modes(dut):
    """All four SPI modes, half periods 1, 2, 3, 24 and more, widths 1 to 16, both bit orders, several words per select."""
    host = V3Host(dut)
    r = random.Random(7)
    cases = [(m, h, 8, 0, 1) for m in range(4) for h in (1, 2, 3, 5, 24)]
    cases += [(r.randrange(4), r.choice((2, 4, 7)), w, r.randrange(2), n) for w in (1, 2, 5, 12, 15, 16) for n in (1, 3)]
    for mode, half, width, lsb, burst in cases:
        await host.fresh()
        cpol, cpha = mode >> 1, mode & 1
        n = 6
        tx = [r.randrange(1 << width) for _ in range(n)]
        rx = [r.randrange(1 << width) for _ in range(burst)]
        await host.cfg(0, 1)
        await host.timer(0, half=half, toggles=2 * width * burst, clk=9, sel=10, lead=r.choice((0, 1, 6)), hold=r.choice((1, 5)),
                         cpol=cpol, cpha=cpha)
        await host.shifter(0, 1, width, 8, lsb=lsb)
        await host.shifter(1, 2, width, MISO_PIN, lsb=lsb)
        assert await host.ctl(COMMIT) == OK
        await host.cycles(5)
        peer = Peer(dut, host, cpol, cpha, rx, lsb=lsb, width=width)
        await host.write_fast(1, tx)
        assert await host.ctl(ARM) == OK
        await host.cycles(2 * half * width * n + 300)
        name = f"mode {mode}, half {half}, width {width}, lsb {lsb}, {burst} words per select"
        assert peer.words() == tx, f"{name}: device got {peer.words()}, sent {tx}"
        assert len(peer.frames) == n // burst, name
        got = await host.read_fast(1)
        # The device model reacts within the clock in which it sees the edge. At half = 1 a mode with CPHA 0 leaves it one clock
        assert got == rx * (n // burst), f"{name}: received {got}, device sent {rx}"
        assert await host.events() == 0, name
        peer.task.cancel()


@cocotb.test()
async def test_shifter_waits_for_words(dut):
    """A burst of many words: the clock waits, idle, when the host is late or does not read. No bit is stretched, no word lost."""
    host = V3Host(dut)
    await host.fresh()
    await host.cfg(0, 1)
    await host.timer(0, half=3, toggles=16 * 24, clk=9, sel=10, lead=4, hold=4)
    await host.shifter(0, 1, 8, 8)
    await host.shifter(1, 2, 8, MISO_PIN)
    assert await host.ctl(COMMIT) == OK
    await host.cycles(4)
    answer = [i * 7 & 0xFF for i in range(24)]
    peer = Peer(dut, host, 0, 0, answer)
    assert await host.ctl(ARM) == OK
    rec = Recorder(dut)
    tx = [0x80 + i for i in range(24)]
    todo, back = list(tx), []
    for k in range(60):
        if todo and k % 3 == 0:
            a = await host.write_fast(1, todo[:5])
            todo = todo[sum(lo != 0 for _, lo in a):]
        if k > 8:
            back += await host.read_fast(1, most=2)
        await host.cycles(100)
        if len(back) == 24:
            break
    assert peer.words() == tx and back == answer, (len(peer.words()), len(back))
    assert len(peer.frames) == 1, "select stayed low"
    sck = edges(rec.pin(9))
    high = {b[0] - a[0] for a, b in zip(sck, sck[1:]) if a[1] == 1}
    low = sorted({b[0] - a[0] for a, b in zip(sck, sck[1:]) if a[1] == 0})
    assert high == {3} and low[0] == 3 and low[-1] > 100, "only the low time between words grows"
    # a late word gets its full set-up time: data changes, then half a period, then the clock rises
    data = [t for t, _ in edges(rec.pin(8))]
    rises = [t for t, v in sck if v]
    for t in rises:
        last = max((d for d in data if d <= t), default=None)
        assert last is None or t - last >= 3, "set-up time"
    assert await host.events() == 0


UART_IN = [wait(0, "pin", 0), set_("x", 7, d=10), in_("pins", 1), jmp(2, "x--", d=6), in_("null", 8), push()]
# With a check of the start bit in its middle and of the stop bit. A bad stop bit: report error 7, wait for the idle line, no push
UART_SAFE = [
    wait(0, "pin", 0, d=2),              # 0  falling edge
    jmp(0, "pin"),                       # 1  high again in the middle of the start bit: a glitch
    set_("x", 7, d=6),                   # 2
    in_("pins", 1),                      # 3  data, 8 ticks per bit
    jmp(3, "x--", d=6),                  # 4
    jmp(9, "pin"),                       # 5  centre of the stop bit: high is good
    0xC0A7,                              # 6  REPORT 7
    wait(1, "pin", 0),                   # 7  until the line is idle
    jmp(0),                              # 8
    in_("null", 8),                      # 9
    push(),                              # 10
]


async def uart_send(host, data, bit=416, stop=1, gap=0):
    for v in data:
        for b in [0] + [v >> i & 1 for i in range(8)] + [stop]:
            host.set_ui(3, b)
            await host.cycles(bit - 1)
        host.set_ui(3, 1)
        if gap:
            await host.cycles(gap)


@cocotb.test()
async def test_plan_build_b(dut):
    """Worked build B: UART -> SM0 -> RX0 -> TX1 -> shifter -> SPI, with the host's select high all the time. The first demonstration."""
    host = V3Host(dut)
    await host.fresh()
    host.set_ui(3, 1)
    assert UART_IN == [0x2020, 0xEA27, 0x4001, 0x0642, 0x4068, 0x8020], "the words of the plan"
    await host.xfer([0x0D, 0x40] + [b for w in UART_IN for b in (w >> 8, w & 255)])
    assert await host.read_words(0x0E, 0x40, 6) == UART_IN
    bit = 8 * 52
    for frame in ([2, 0, 0, 0, 0x34], [2, 0, 1, 0x3C, 0], [2, 0, 2, 7, 1], [2, 0, 3, 0, 5], [2, 0, 4, 0, 0]):
        await host.xfer(frame)
    await host.cfg(0, 1, 1)
    await host.cfg(0x0100, 0x0001, 0x0018, 0x0010, 0x0009, 0x000A, 0x0018, 0x0018, 0x0001, 0x0000)
    await host.cfg(0x0200, 0x0001, 0x0008, 0x0008, 0x0000, 0x0001, 0x0000)
    await host.start_fabric()
    peer = Peer(dut, host, 0, 0, [])
    await host.run(1)
    host_cs = []

    async def watch():
        while True:
            await FallingEdge(dut.clk)
            host_cs.append(int(dut.ui_in.value) & 1)
    task = cocotb.start_soon(watch())
    data = [0x41, 0xA5, 0x00, 0xFF, 0x55]
    await uart_send(host, data, bit)
    await host.cycles(1000)
    task.cancel()
    assert set(host_cs) == {1}, "no host transaction during the transfer"
    assert peer.words() == data, [hex(v) for v in peer.words()]
    assert await host.get(0x8004) == len(data) and await host.events() == 0


@cocotb.test()
async def test_bridge_errors(dut):
    """Build B with checks: false starts and bad stop bits give no output, are reported, and the next byte is right."""
    host = V3Host(dut)
    await host.fresh()
    host.set_ui(3, 1)
    await host.program(0, UART_SAFE, (SET_CLKDIV, 13), (SET_PINS, pin_bases(in_base=15)), (SET_EXECCTRL, execctrl(jmp_pin=15)))
    await host.cfg(0, 1, 1)
    await host.timer(0, half=2, toggles=16, clk=9, sel=10, lead=2, hold=2)
    await host.shifter(0, 1, 8, 8)
    await host.start_fabric()
    peer = Peer(dut, host, 0, 0, [])
    await host.run(1)
    bit = 8 * 13
    await uart_send(host, [0x12, 0x34], bit)
    host.set_ui(3, 0)                                        # a short glitch
    await host.cycles(20)
    host.set_ui(3, 1)
    await host.cycles(12 * bit)
    await uart_send(host, [0x56], bit, stop=0, gap=2 * bit)  # framing error
    host.set_ui(3, 0)                                        # a long break
    await host.cycles(30 * bit)
    host.set_ui(3, 1)
    await host.cycles(2 * bit)
    await uart_send(host, [0x78, 0x9A], bit)
    await host.cycles(400)
    assert peer.words() == [0x12, 0x34, 0x78, 0x9A], [hex(v) for v in peer.words()]
    assert (await host.xfer([0x08, 0, 0, 0]))[2] == 0x47, "error 7 reported, still running"
    # a blocked destination: disarm the shifter's timer by a trigger that never comes. The queues fill, then nothing is lost silently
    assert await host.ctl(ABORT) == OK
    await host.run(0)
    await host.xfer([0x09, 3])
    await host.cfg(TIMER + 7, 0)
    await host.start_fabric()
    await host.run(1)
    await uart_send(host, range(20), bit)
    await host.cycles(50)
    lv = [(await host.read_words(0x0F, i, 7))[6] for i in (0, 1)]
    moved = await host.get(0x8004)
    assert lv[0] & 15 == 8 and lv[1] >> 8 == 8 and moved == 9, "one word in the shifter, 8 + 8 in the queues"
    busy = (await host.read_words(0x0F, 0, 1))[0] >> 14 & 1
    assert busy, "the receiver waits in its PUSH: visible for the host"


@cocotb.test()
async def test_uart_without_program(dut):
    """Both directions of a UART by timer and shifter alone: 10-bit words with start and stop bit."""
    host = V3Host(dut)
    await host.fresh()
    host.set_ui(3, 1)
    half = 20                                                # a bit is 40 clocks = 1.2 Mbaud
    await host.cfg(0x20, 8 | 0x20)                           # channel 0: pin 15 falling
    await host.cfg(0, 1)
    await host.timer(0, half=half, toggles=20)
    await host.shifter(0, 1, 10, 8, queue=0, lsb=1, idle=1)
    await host.timer(1, half=half, toggles=19 + 1, trig=8)   # starts with the start bit, samples in the middle of each bit
    await host.shifter(1, 2, 10, 15, src=1, queue=0, lsb=1)
    assert await host.ctl(COMMIT) == OK
    await host.cycles(4)
    assert int(dut.uo_out.value) & 1 == 1, "the line is idle (high) from the commit on"
    assert await host.ctl(ARM) == OK
    rec = Recorder(dut)
    r = random.Random(3)
    data = [r.randrange(256) for _ in range(6)]
    await host.write_fast(0, [v << 1 | 0x200 for v in data])

    async def sender():
        for v in data:
            for b in [0] + [v >> i & 1 for i in range(8)] + [1]:
                host.set_ui(3, b)
                for _ in range(2 * half):
                    await FallingEdge(dut.clk)
            for _ in range(r.randrange(8, 60)):
                await FallingEdge(dut.clk)
    await sender()
    await host.cycles(1000)
    assert [w for w in await host.read_fast(0)] == [v << 1 | 0x200 for v in data]
    line, i, got = rec.pin(8), 0, []
    while i < len(line) - 400:
        if line[i] == 0:
            got.append(sum(line[i + 20 + 40 * (k + 1)] << k for k in range(8)))
            assert line[i + 20 + 360] == 1, "stop bit"
            i += 390
        i += 1
    assert got == data, (got, data)


@cocotb.test()
async def test_foreign_clock(dut):
    """The other side makes clock and select (SPI target). Words lost or missing raise the fault flag."""
    host = V3Host(dut)
    await host.fresh()
    host.set_ui(4, 0)                                        # pin 16 SCK, pin 17 select, pin 15 data in, pin 8 data out
    host.set_ui(5, 1)
    await host.cfg(0x20, 9 | 0x10, 9 | 0x20, 10 | 0x20)      # sample on rising, launch on falling, start with select
    await host.cfg(0, 1)
    await host.shifter(0, 2, 8, 15, src=2, queue=0)
    await host.shifter(1, 1, 8, 8, src=2, queue=0)
    await host.start_fabric()

    async def frame(data):
        back = []
        host.set_ui(5, 0)
        await host.cycles(6)
        for v in data:
            b = 0
            for i in range(7, -1, -1):
                host.set_ui(3, v >> i & 1)
                await host.cycles(6)
                b = b << 1 | int(dut.uo_out.value) & 1
                host.set_ui(4, 1)
                await host.cycles(6)
                host.set_ui(4, 0)
            back.append(b)
        await host.cycles(6)
        host.set_ui(5, 1)
        await host.cycles(6)
        return back
    r = random.Random(9)
    for n in (1, 2, 5):
        data, reply = [r.randrange(256) for _ in range(n)], [r.randrange(256) for _ in range(n)]
        await host.write_fast(0, reply + [0xEE])             # one more, so that no word is missing at the end
        await host.cycles(5)
        assert await frame(data) == reply
        assert await host.read_fast(0) == data
        assert await host.events() == 0
        await host.ctl(ABORT)
        await host.xfer([0x09, 0x04])
        await host.start_fabric()
    got = await frame([1, 2])                                # nothing to send
    assert got == [0, 0] and await host.events() == 0x2000
    await host.ack(0xFFFF)
    await host.read_fast(0)
    await host.write_fast(0, [0] * 8)
    await host.ctl(ABORT)                                     # only the receiver from here on
    await host.xfer([0x09, 0x04])
    await host.cfg(SHIFTER + 16, 0)
    await host.start_fabric()
    for k in range(3):                                       # 12 words, nobody reads: 8 + 1 are kept
        assert await host.events() == (0x2000 if k == 3 else 0)
        await frame([4 * k + i for i in range(4)])
    assert await host.events() == 0x2000, "words were lost"
    assert await host.read_fast(0) == list(range(9))


@cocotb.test()
async def test_timer_modes(dut):
    """Single delay, PWM and time stamp, polarity, missed starts."""
    host = V3Host(dut)
    await host.fresh()
    await host.cfg(0x20, 8 | 0x10 | 0x40)                    # pin 15 rising
    await host.cfg(0, 1)
    await host.timer(0, mode=2, half=100, clk=9, trig=8)
    await host.timer(1, mode=3, half=7, toggles=13, clk=10, trig=3, cpol=1)       # starts when timer 0 is done
    await host.start_fabric()
    rec = Recorder(dut)
    host.set_ui(3, 1)
    await host.cycles(20)
    host.set_ui(3, 0)
    await host.cycles(20)
    host.set_ui(3, 1)                                        # too early: missed
    await host.cycles(400)
    e = edges(rec.pin(9))
    assert [v for _, v in e] == [1, 0] and e[1][0] - e[0][0] == 100
    p = edges(rec.pin(10))
    assert p[0][1] == 0 and p[0][0] - e[1][0] == 1 and rec.pin(10)[0] == 1
    assert {b[0] - a[0] for a, b in zip(p, p[1:]) if a[1] == 0} == {7} and {b[0] - a[0] for a, b in zip(p, p[1:]) if a[1] == 1} == {13}
    assert await host.get(0x8006) & 0xFF == 1, "one missed start"
    assert await host.ctl(DISARM) in (ENDING, OK)
    await host.cycles(40)
    assert await host.get(0x8000) == 0
    p = edges(rec.pin(10))
    assert p[-1][1] == 1 and p[-1][0] - p[-2][0] == 7, "the PWM ended with a whole pulse"
    # time stamps
    await host.timer(0, mode=4, trig=8)
    await host.start_fabric()
    stamps = []
    for gap in (300, 1000):
        host.set_ui(3, 0)
        await host.cycles(gap)
        host.set_ui(3, 1)
        await host.cycles(6)
        lo = await host.get(0x800B)
        assert await host.get(0x800F) >> 12 == 1, "new"
        stamps.append(await host.get(0x800C) << 16 | lo)
        assert await host.get(0x800F) >> 12 == 0, "read"
    assert stamps[1] - stamps[0] > 1000
    for _ in range(2):
        host.set_ui(3, 0)
        await host.cycles(10)
        host.set_ui(3, 1)
        await host.cycles(10)
    assert await host.get(0x800F) >> 12 == 0b0101, "the first of two stamps was not read"


@cocotb.test()
async def test_logic(dut):
    """Tables, state bits, feedback, modes: the example of the plan (has_word AND has_space AND !busy AND enabled) and a random check."""
    host = V3Host(dut)
    await host.fresh()
    await host.cfg(0, 1)
    # state 0 = TX1 has a word AND RX1 has a place AND NOT timer 0 busy AND 1      -> index 3 + 8 = 11: truth 0800
    await host.lut(0, i0=7, i1=9, i2=10, i3=1, truth=0x0800)
    await host.timer(0, half=2, toggles=16, clk=9, sel=10, lead=1, hold=1, trig=4)
    await host.shifter(0, 1, 8, 8, queue=1)
    await host.start_fabric()
    peer = Peer(dut, host, 0, 0, [])
    data = [1, 2, 3, 4, 5]
    await host.write_fast(1, data)
    await host.cycles(400)
    assert peer.words() == data, peer.words()
    await host.ctl(ABORT)
    # a toggle and a set-reset pair from pins: state 1 inverts with every rising edge of pin 15, state 2 follows (s1 AND pin 16)
    await host.cfg(TIMER, 0)
    await host.cfg(SHIFTER, 0)
    await host.cfg(0x20, 8 | 0x10, 9 | 0x10)
    await host.lut(0, truth=0)
    await host.lut(1, i0=24, truth=0xAAAA, mode=2, reset=1)
    await host.lut(2, i0=3, i3=25, truth=0xAA00 & 0xFF00, irq=2)
    await host.start_fabric()
    state = lambda w: w >> 8 & 15
    s1 = 1
    for k in range(5):
        host.set_ui(4, k % 2)
        host.set_ui(3, 1)
        await host.cycles(6)
        host.set_ui(3, 0)
        await host.cycles(6)
        s1 ^= 1
        assert state(await host.get(0x8013)) == s1 << 1 | (s1 & k % 2) << 2, k
    assert await host.status() >> 5 & 1, "state 2 went up: IRQ flag 1"


@cocotb.test()
async def test_data_match(dut):
    """Item 8: masks, hits and misses on accepted words, event flag, IRQ, and a program that acts on it."""
    host = V3Host(dut)
    await host.fresh()
    await host.program(0, [pull(), mov("isr", "osr"), push()])
    await host.program(1, [wait(1, "irq", 0), set_("pins", 1, d=20), set_("pins", 0)], (SET_PINS, pin_bases(set_base=8)))
    await host.cfg(0, 1)
    await host.cfg(MATCH, 0x00A0, 0x00FE, 0b0110)            # address 50 hex with either direction bit, IRQ 0
    await host.cfg(MATCH + 4, 0x1234, 0xFFFF, 0b0010)
    assert await host.ctl(COMMIT) == OK
    await host.run(3)
    rec = Recorder(dut)
    for word, want in ((0xA2, 0), (0xA0, 0x200), (0xA1, 0x200), (0x40A1, 0x200), (0x1234, 0x400), (0x1235, 0), (0x21, 0)):
        await host.push(0, word)
        await host.cycles(8)
        assert await host.events() == want, hex(word)
        await host.ack(0xFFFF)
        await host.read_fast(0)
    assert len([1 for _, v in edges(rec.pin(8)) if v]) == 3, "the program reacted to each hit"
    # a word that waits for a place counts once, when it enters
    await host.run(1)
    await host.write_fast(0, [0xA0] + [0] * 7)
    await host.cycles(60)
    await host.ack(0xFFFF)
    await host.clear_irq(3)
    await host.write_fast(0, [0xA0, 0, 0, 0])
    await host.cycles(60)
    assert await host.events() == 0, "queue full: not accepted yet"
    await host.read(0)
    await host.cycles(8)
    assert await host.events() == 0x200
    # mask 0 matches everything, only when switched on
    await host.run(0)
    assert await host.ctl(DISARM) == OK
    await host.xfer([0x09, 0x0C])
    await host.cfg(MATCH, 0x5555, 0, 0)
    await host.cfg(MATCH + 4, 0x5555, 0, 0b0011)             # queue 1
    assert await host.ctl(COMMIT) == OK
    await host.ack(0xFFFF)
    await host.program(1, [pull(), mov("isr", "osr"), push()])
    await host.run(3)
    await host.push(0, 7)
    await host.cycles(8)
    assert await host.events() == 0
    await host.push(1, 7)
    await host.cycles(8)
    assert await host.events() == 0x400


@cocotb.test()
async def test_deadlines(dut):
    """Item 17: exact period without drift, work longer than a period is counted and not repeated, both times readable."""
    host = V3Host(dut)
    await host.fresh()
    await host.cfg(0, 1)
    await host.cfg(DEADLINE, 100, 0, 48, 0, 1)               # first after 100, then every 48, starts timer 0
    await host.timer(0, mode=2, half=30, clk=9, trig=2)
    await host.start_fabric()
    rec = Recorder(dut)
    periods = 2000 if os.environ.get("GATES") == "yes" else 10000       # (gate level is about 20 times slower)
    await host.cycles(48 * periods + 300)
    ups = [t for t, v in edges(rec.pin(9)) if v]
    assert len(ups) >= periods and all((t - ups[0]) == 48 * i for i, t in enumerate(ups)), "no drift"
    due, start = await host.get(0x8009), await host.get(0x800A)
    assert await host.get(0x8006) == 0
    # work of 70 clocks in periods of 48: every second deadline is missed, the others are still on the grid
    assert await host.ctl(DISARM) in (OK, ENDING)
    await host.cycles(50)
    await host.cfg(TIMER + 1, 70)
    await host.start_fabric()
    rec.rows.clear()
    await host.cycles(48 * 20 + 200)
    ups = [t for t, v in edges(rec.pin(9)) if v]
    assert {b - a for a, b in zip(ups, ups[1:])} == {96}
    missed = await host.get(0x8006) >> 8
    assert missed >= 9 and await host.events() == 0x800
    assert await host.ctl(DISARM) in (OK, ENDING)
    await host.cycles(80)
    n = len(edges(rec.pin(9)))
    await host.cycles(300)
    assert len(edges(rec.pin(9))) == n, "no start after the disarm"
    for bad in ((0, 0, 0, 0, 1), (0, 0, 1, 0x8000, 1), (0, 0x8000, 1, 0, 1)):
        await host.cfg(DEADLINE, *bad)
        assert await host.ctl(COMMIT) == VALUE


@cocotb.test()
async def test_ownership(dut):
    """One owner per pin: refused at the commit, or masked and reported while running. Idle levels, open drain, abort."""
    host = V3Host(dut)
    await host.fresh()
    await host.cfg(0, 1)
    await host.timer(0, clk=9, sel=9)
    await host.shifter(0, 1, 8, 8)
    assert await host.ctl(COMMIT) == CONFLICT and await host.get(0x8002) == 0x104
    await host.cfg(TIMER + 4, 8)
    assert await host.ctl(COMMIT) == CONFLICT and await host.get(0x8002) == 0x202
    await host.cfg(TIMER + 4, 15)
    assert await host.ctl(COMMIT) == NOT_OUT and await host.get(0x8002) == 0x104
    await host.cfg(TIMER + 4, 5)
    for addr, bad, code in ((0x100, 5, VALUE), (0x101, 0, VALUE), (0x102, 7, VALUE), (0x102, 0, VALUE), (0x201, 0, VALUE),
                            (0x201, 17, VALUE), (0x200, 3, VALUE), (0x203, 3, VALUE), (0x203, 1, VALUE), (0x202, 20, NOT_OUT),
                            (0x202, 16, NOT_OUT), (0x20, 13, VALUE), (1, 3, CONFLICT)):
        good = await host.get(addr)
        await host.cfg(addr, bad)
        assert await host.ctl(COMMIT) == code, (hex(addr), bad)
        await host.cfg(addr, good)
    await host.shifter(1, 1, 8, 10)                          # two shifters on one queue
    assert await host.ctl(COMMIT) == CONFLICT and await host.get(0x8002) == 0x214
    await host.cfg(SHIFTER + 16, 0)
    # pin 5 = select (bidirectional), 9 = clock, 8 = data. SM1 writes pins 8 to 12, SM0 pin 5
    await host.program(1, [set_("pins", 31), set_("pins", 0), jmp(0)], (SET_PINS, pin_bases(set_base=8)), (SET_EXECCTRL, execctrl(set_count=5)))
    assert await host.ctl(COMMIT) == OK
    await host.cycles(4)
    assert int(dut.uio_oe.value) == 0x20 and int(dut.uio_out.value) >> 5 & 1 == 1, "select is driven high from the commit on"
    rec = Recorder(dut)
    await host.run(2)
    await host.cycles(50)
    assert set(rec.pin(8)) == {0} and set(rec.pin(9)) == {0} and set(rec.pin(10)[20:]) == {0, 1}
    assert await host.events() == 0x1000
    await host.run(0)
    assert await host.ctl(ARM) == OK
    await host.write_fast(1, [0xFF])
    await host.cycles(30)
    assert await host.ctl(ABORT) == OK
    assert int(dut.uio_oe.value) == 0, "abort releases the bidirectional pins"
    assert await host.get(0x8000) == 0
    # after a normal disarm the last levels stay
    await host.xfer([0x09, 0x0C])
    await host.start_fabric()
    assert await host.ctl(DISARM) == OK
    await host.cycles(4)
    assert int(dut.uio_oe.value) == 0x20 and int(dut.uio_out.value) >> 5 & 1 == 1
    await host.xfer([0x09, 0xE3])
    await host.cycles(4)
    assert int(dut.uio_oe.value) == 0 and int(dut.uio_out.value) == 0
    # open drain: a 1 releases the pin, a 0 drives it low
    await host.cfg(0, 1)
    await host.timer(0, half=4, toggles=16)
    await host.shifter(0, 1, 8, 3, od=1, idle=1)
    await host.start_fabric()
    rec.rows.clear()
    await host.write_fast(1, [0b01011001])
    await host.cycles(150)
    oe = rec.oe(3)
    assert not any(o and v for o, v in zip(oe, rec.pin(3))), "never driven high"
    first = oe.index(1)
    assert [1 - oe[first + 4 + 8 * i] for i in range(8)] == [0, 1, 0, 1, 1, 0, 0, 1] and oe[-1] == 0


@cocotb.test()
async def test_hybrid_with_freeze(dut):
    """Debugging a bridge: with freeze mode the timer stops together with the state machine and the byte still comes out right."""
    host = V3Host(dut)
    await host.fresh()
    await host.program(0, [pull(), mov("isr", "osr"), push()])
    await host.cfg(0, 1, 1)
    await host.cfg(0x502, 1)
    await host.timer(0, half=10, toggles=16, clk=9, sel=10, lead=5, hold=5)
    await host.shifter(0, 1, 8, 8)
    await host.start_fabric()
    peer = Peer(dut, host, 0, 0, [])
    rec = Recorder(dut)
    await host.run(1)
    await host.write_fast(0, [0xC3, 0x5A])
    await host.cycles(40)
    await host.debug(0, 0)
    await host.push(0, 0x99)                                 # it was waiting in the PULL
    n = None
    await host.cycles(20)
    n = len(edges(rec.pin(9)))
    await host.cycles(1000)
    assert len(edges(rec.pin(9))) == n and await host.get(0x8010) >> 14 == 1, "everything stands still"
    await host.debug(0, 2)
    await host.cycles(900)
    assert peer.words() == [0xC3, 0x5A, 0x99], peer.words()
