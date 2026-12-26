# SPDX-FileCopyrightText: © 2026 Siddhartha
# SPDX-License-Identifier: Apache-2.0
"""Tests for what version 2.1 added: fast writes, read-back, reset release, side-set, autopull and the bus check.

They use only the chip's pins, so they also run on the gate-level netlist.
"""

import random

import cocotb
from cocotb.triggers import FallingEdge, RisingEdge, Timer

import test as base
from pio_asm import (jmp, wait, in_, out, push, pull, mov, irq, set_, error, ldi, wait_bit, crc_start, line_rx, line_tx, side,
                     pin_bases, execctrl, wrap, ctrl, line, crc_settings, side_setting,
                     SET_CLKDIV, SET_PINS, SET_EXECCTRL, SET_WRAP, SET_PC, SET_CTRL, SET_ERR, SET_BITLEN, SET_SAMPLE, SET_LINE,
                     SET_POLY, SET_CRCINIT, SET_RESIDUE, SET_SIDE, ERR_LOST, ERR_ARB, ERR_BIT)
from test import Host, uo_bit


class FastHost(Host):
    """The commands 0C to 0F, and any transaction with the fastest SCK the chip allows (clk/8)."""

    async def xfer(self, data):
        slow, base.SPI_HALF = base.SPI_HALF, 4
        try:
            return await super().xfer(data)
        finally:
            base.SPI_HALF = slow

    async def write_fast(self, sm, words):
        """Returns the answers: one (on hi, on lo) pair per word."""
        a = await self.xfer([0x0C, sm] + [b for w in words for b in (w >> 8, w & 255)])
        return list(zip(a[2::2], a[3::2]))

    async def load_fast(self, addr, words):
        await self.xfer([0x0D, addr] + [b for w in words for b in (w >> 8, w & 255)])

    async def read_words(self, cmd, where, n):
        a = await self.xfer([cmd, where] + [0] * (2 * n))
        return [a[i] << 8 | a[i + 1] for i in range(2, 2 * n + 2, 2)]


@cocotb.test()
async def test_fast_write_queue(dut):
    """Command 0C: the answer says exactly which words were taken. Nothing lost, nothing twice, at any reading speed."""
    host = FastHost(dut)
    await host.reset()
    assert (await host.xfer([0x0A, 0]))[1] == 0x31
    words = [random.Random(1).randrange(0x10000) for _ in range(11)]
    got = await host.write_fast(0, words)                    # nobody reads: 8 places
    assert got == [(8 - i, 8 - i) for i in range(8)] + [(0, 0)] * 3, got
    assert await host.write_fast(2, [1, 2]) == [(0, 0), (0, 0)], "there is no state machine 2"
    assert (await host.status()) & 0b0101 == 0b0001, "only SM0's queue is full"
    # a program that sends every word back
    echo = [pull(), mov("isr", "osr"), push(), jmp(0)]
    await host.load_fast(0x00, echo)
    await host.run(1)
    assert await host.read_fast(0) == words[:8]
    for div in (1, 60, 90, 170):                             # around the speed of the host: 128 clocks per word
        await host.setting(0, SET_CLKDIV, div)
        data = [random.Random(div).randrange(0x10000) for _ in range(40)]
        todo, back, refused = list(data), [], 0
        while todo or len(back) < len(data):
            part = todo[:10]
            if part:
                a = await host.write_fast(0, part)
                refused += sum(lo == 0 for _, lo in a)
                taken = sum(lo != 0 for _, lo in a)
                assert all(lo for _, lo in a[:taken]), "nothing is taken after the first refusal"
                todo = todo[taken:]
            back += await host.read_fast(0)
        assert back == data, f"divider {div}: {len(back)} words back"
        dut._log.info(f"divider {div}: 40 words through, {refused} refused and sent again")


@cocotb.test()
async def test_fast_load_and_read_back(dut):
    """Commands 0D and 0E: all 64 words of both memories, address wrap and broadcast. Reading needs a stopped state machine."""
    host = FastHost(dut)
    await host.reset()
    r = random.Random(2)
    a, b = [r.randrange(0x10000) for _ in range(64)], [r.randrange(0x10000) for _ in range(64)]
    await host.load_fast(0x40, a)
    await host.load_fast(0x80 | 10, b[10:] + b[:10])         # starts at 10 and goes on at 0 after 63
    assert await host.read_words(0x0E, 0x40, 64) == a
    assert await host.read_words(0x0E, 0x80, 64) == b
    assert await host.read_words(0x0E, 0x00 | 62, 4) == [a[62], a[63], a[0], a[1]], "address bits 7:6 = 00 reads SM0"
    await host.load_fast(0x00 | 20, [0x1234, 0xABCD])        # both memories
    await host.write_instr(0x40 | 22, 0x5555)                # the old command, one memory
    assert await host.read_words(0x0E, 0x40 | 19, 5) == [a[19], 0x1234, 0xABCD, 0x5555, a[23]]
    assert await host.read_words(0x0E, 0x80 | 19, 5) == [b[19], 0x1234, 0xABCD, b[22], b[23]]
    # SM0 runs a program on pin 8. The host reads SM1's memory, and tries to read SM0's: that gives 0. SM0 is undisturbed
    prog = [set_("pins", 1), set_("pins", 0), jmp(0)]
    await host.load_fast(0x40, prog)
    await host.setting(0, SET_PINS, pin_bases(set_base=8))
    await host.run(1)
    await host.cycles(5)
    seen, done = [], [False]

    async def look():
        while not done[0]:
            await FallingEdge(dut.clk)
            seen.append(uo_bit(dut, 0))
    task = cocotb.start_soon(look())
    assert await host.read_words(0x0E, 0x80 | 19, 5) == [b[19], 0x1234, 0xABCD, b[22], b[23]]
    assert await host.read_words(0x0E, 0x40, 6) == [0] * 6
    assert await host.read_words(0x0E, 0x00, 2) == [0] * 2
    done[0] = True
    await task
    ones = [i for i, v in enumerate(seen) if v]
    assert {y - x for x, y in zip(ones, ones[1:])} == {4}, "reading the memory must not disturb the program"     # 3 instructions and one clock for the jump
    await host.run(2)                                        # now SM0 is stopped and SM1 runs
    assert await host.read_words(0x0E, 0x40, 6) == prog + a[3:6]
    assert await host.read_words(0x0E, 0x80, 2) == [0, 0]


@cocotb.test()
async def test_read_back_in_a_pause(dut):
    """Stop a program at any point, read all of its memory, let it run on: nothing is lost, repeated or changed."""
    host = FastHost(dut)
    await host.reset()
    r = random.Random(3)
    # sends 1, 2, 3, ... and uses a constant, a delay and the queue on the way
    prog = [set_("x", 0), *ldi("y", 0xFFFF), mov("x", "x", "~"), jmp(5, "x--"), mov("x", "x", "~"),
            mov("isr", "x"), push(), set_("pins", 1, d=2), set_("pins", 0), jmp(3)]
    words = prog + [r.randrange(0x10000) for _ in range(64 - len(prog))]
    await host.load_fast(0x00, words)
    for sm in (0, 1):
        await host.setting(sm, SET_PINS, pin_bases(set_base=8 + sm))
        await host.setting(sm, SET_CLKDIV, 1 + 2 * sm)
    got = [[], []]
    for k in range(24):
        await host.run(3)
        await host.cycles(r.randrange(1, 60))
        sm = k % 2
        await host.run(2 - sm)                               # stop this one, the other one runs on
        regs = await host.read_words(0x0F, sm, 8)
        n = r.choice((1, 2, 64))
        start = r.randrange(64)
        want = [words[(start + i) % 64] for i in range(n)]
        assert await host.read_words(0x0E, (sm + 1) << 6 | start, n) == want
        assert await host.read_words(0x0F, sm, 8) == regs, "reading the program changed a register"
        for q in (0, 1):
            got[q] += await host.read_fast(q)
    for q in (0, 1):
        assert len(got[q]) > 50 and got[q] == list(range(1, len(got[q]) + 1)), f"SM{q}: {got[q][:20]}"


@cocotb.test()
async def test_read_registers(dut):
    """Command 0F, for both state machines: every word against values the program put there."""
    host = FastHost(dut)
    await host.reset()
    dut.uio_in.value = 0x5A
    host.set_ui(3, 1)                                        # pin 15
    host.set_ui(7, 1)                                        # pin 19
    for sm in (0, 1):
        k = 0x1000 * (sm + 1)
        p = [set_("pins", 5), *ldi("osr", k + 1), out("null", 5), mov("isr", "null"), *ldi("x", k + 2), *ldi("y", k + 3),
             in_("x", 3), pull(), crc_start(), *ldi("osr", k + 4), wait(1, "irq", sm)]
        await host.load_fast(0x40 << sm, p)
        await host.setting(sm, SET_PINS, pin_bases(set_base=8))
        await host.setting(sm, SET_EXECCTRL, execctrl(set_count=3, in_shr=0))
        await host.setting(sm, SET_WRAP, wrap(0, 63))
        await host.setting(sm, SET_CRCINIT, k + 5)
        await host.write_fast(sm, [0xAAAA, 2, 3, 4][:sm + 2])
    await host.run(3)
    await host.cycles(40)
    for sm in (0, 1):
        k = 0x1000 * (sm + 1)
        w = await host.read_words(0x0F, sm, 17)
        pc = 14                                              # it waits at the WAIT IRQ
        want = [1 << 14 | 1 << 12 | pc, k + 2, k + 3, (k + 2) & 7, k + 4, 3 << 8 | 0, (sm + 1) << 8, k + 5,
                1 << 15 | 5 << 8 | 0x5A, 0b1000] + [0] * 6
        assert w == want + want[:1], f"SM{sm}: {[f'{v:04x}' for v in w]}, expected {[f'{v:04x}' for v in want]}"
    assert await host.read_words(0x0F, 2, 3) == [0, 0, 0], "there is no state machine 2"
    # stopped with an error
    await host.load_fast(0x40 | 20, [error(21)])
    await host.run(0)
    await host.setting(0, SET_PC, 20)
    w = (await host.read_words(0x0F, 0, 1))[0]
    assert w == 20, f"not running, not started: {w:04x}"
    await host.run(1)
    await host.cycles(5)
    assert (await host.read_words(0x0F, 0, 1))[0] == 1 << 15 | 1 << 12 | 21 << 6 | 20


@cocotb.test()
async def test_reset_release(dut):
    """The reset may end at any moment of the clock period. It starts at once, without waiting for a clock."""
    host = FastHost(dut)
    await host.reset()
    for k in range(12):
        await host.load_fast(0, [set_("pins", 1), set_("pindirs", 1), jmp(2)])
        for sm in (0, 1):
            await host.setting(sm, SET_PINS, pin_bases(set_base=sm * 8))
        await host.run(3)
        await host.cycles(6)
        assert int(dut.uio_oe.value) == 1 and int(dut.uio_out.value) == 1 and uo_bit(dut, 0) == 1
        await RisingEdge(dut.clk)
        await Timer(2000, unit="ps")
        dut.rst_n.value = 0
        await Timer(8000, unit="ps")                         # still before the next clock edge
        assert int(dut.uio_oe.value) == 0 and int(dut.uo_out.value) == 0, "reset must not wait for the clock"
        await host.cycles(3)
        await Timer(1 + 1736 * k, unit="ps")                 # 12 phases of the 20.8 ns period
        dut.rst_n.value = 1
        await host.cycles(4)
        # SRAM trial: the programs are in an SRAM, which a reset does not clear (after power-up it holds noise). Both state machines are
        # stopped by the reset, so nothing of it runs before the host loads a program. Earlier versions cleared the programs here.
        assert (await host.read_words(0x0E, 0x40, 3)) == [set_("pins", 1), set_("pindirs", 1), jmp(2)], "the reset keeps the programs"
        assert (await host.read_words(0x0F, 0, 1)) == [0] and await host.status() == 0


# ---------------------------------------------------------------- side-set and autopull
@cocotb.test()
async def test_side_set_spi(dut):
    """An SPI controller in TWO instructions: SCK by side-set, words by autopull and autopush, no gap between words."""
    host = FastHost(dut)
    await host.reset()
    MOSI_PIN, SCK_PIN, MISO_PIN = 9, 10, 16
    await host.load_fast(0x40, [side(out("pins", 1), 0), side(in_("pins", 1), 1)])
    r = random.Random(4)
    data, answer = [r.randrange(0x10000) for _ in range(20)], [r.randrange(0x10000) for _ in range(20)]
    for sel, v in ((SET_CLKDIV, 24), (SET_PINS, pin_bases(out_base=MOSI_PIN, in_base=MISO_PIN)),
                   (SET_EXECCTRL, execctrl(out_shr=0, in_shr=0)), (SET_WRAP, wrap(0, 1)), (SET_CTRL, ctrl(autopush=1)),
                   (SET_SIDE, side_setting(SCK_PIN, autopull=1))):
        await host.setting(0, sel, v)
    bits = [w >> i & 1 for w in answer for i in range(15, -1, -1)]
    seen, rises = [], []

    async def device():
        prev, t = 0, 0
        host.set_ui(MISO_PIN - 12, bits[0])
        while True:
            await FallingEdge(dut.clk)
            t += 1
            sck = uo_bit(dut, SCK_PIN - 8)
            if sck and not prev:
                seen.append(uo_bit(dut, MOSI_PIN - 8))
                rises.append(t)
            if prev and not sck and len(seen) < len(bits):
                host.set_ui(MISO_PIN - 12, bits[len(seen)])
            prev = sck
    cocotb.start_soon(device())
    await host.write_fast(0, data[:8])
    await host.run(1)
    todo, back = data[8:], []
    while todo or len(back) < 20:                            # 768 clocks per word
        if todo:
            a = await host.write_fast(0, todo[:1])
            todo = todo[1:] if a[0][1] else todo
        back += await host.read_fast(0)
    assert seen == [w >> i & 1 for w in data for i in range(15, -1, -1)], "MOSI"
    assert back == answer, "MISO"
    assert {b - a for a, b in zip(rises, rises[1:])} == {48}, "every SCK period is 2 ticks, also between words"
    await host.cycles(200)
    assert len(rises) == 320 and uo_bit(dut, SCK_PIN - 8) == 0, "no data: the clock stops low"
    # the fastest: one tick per clock gives SCK = clk/2 = 24 MHz (sending only: an answer needs 2 clocks to come in)
    await host.run(0)
    await host.reset_sm(1)
    await host.setting(0, SET_CLKDIV, 1)
    await host.write_fast(0, data[:8])
    seen.clear()
    rises.clear()
    await host.run(1)
    await host.cycles(300)
    assert seen == [w >> i & 1 for w in data[:8] for i in range(15, -1, -1)]
    assert {b - a for a, b in zip(rises, rises[1:])} == {2}


@cocotb.test()
async def test_side_set_rules(dut):
    """Bit 11 drives the pin when the instruction starts, also when it waits. It wins over SET. Delays keep 15 (7 for a far JMP)."""
    host = FastHost(dut)
    await host.reset()
    await host.load_fast(0x40, [
        side(set_("pins", 0), 1),                            # 0: the same pin: side-set wins, for 1 tick
        side(set_("x", 0, d=15), 0),                         # 1: low for 16
        side(wait(1, "pin", 0), 1),                          # 2: high while it waits
        side(jmp(40, d=7, far=True), 0, far=True),           # 3: low for 8, then address 40
        side([*ldi("x", 0xFFFF)], 0)[0], 0x0800,             # 4, 5
        error(1)])
    await host.load_fast(0x40 | 40, [*side(ldi("y", 0xFFFF), 0), side(set_("x", 1, d=1), 1), side(error(0), 0)])
    for sel, v in ((SET_PINS, pin_bases(set_base=8, in_base=15)), (SET_WRAP, wrap(0, 63)), (SET_CTRL, ctrl(long_jmp=1)),
                   (SET_SIDE, side_setting(8))):
        await host.setting(0, sel, v)
    trace, done = [], [False]

    async def look():
        while not done[0]:
            await FallingEdge(dut.clk)
            trace.append(uo_bit(dut, 0))
    task = cocotb.start_soon(look())
    await host.run(1)
    await host.cycles(30)
    host.set_ui(3, 1)
    await host.cycles(60)
    done[0] = True
    await task
    runs = []
    for v in trace:
        if runs and runs[-1][0] == v:
            runs[-1][1] += 1
        else:
            runs.append([v, 1])
    # 1 tick | 16 ticks | the wait | 8 ticks of JMP and 2 of LDI (its constant must not touch the pin) | 2 ticks | low
    assert [x[0] for x in runs] == [0, 1, 0, 1, 0, 1, 0] and [runs[1][1], runs[2][1]] == [1, 16] \
        and [runs[4][1], runs[5][1]] == [10, 2], runs
    assert (await host.report(0))[:2] == (1, 0)
    # direction mode: an open-drain clock
    await host.run(0)
    await host.reset_sm(1, settings=True, pins=True)
    await host.load_fast(0x40, [side(set_("x", 0, d=3), 1), side(jmp(0, d=3), 0)])
    await host.setting(0, SET_SIDE, side_setting(2, dirs=1))
    await host.run(1)
    await host.cycles(5)
    oe = []
    for _ in range(40):
        await FallingEdge(dut.clk)
        oe.append(int(dut.uio_oe.value))
        assert int(dut.uio_out.value) == 0
    assert set(oe) == {0, 4} and sum(v == 4 for v in oe) == 20


@cocotb.test()
async def test_side_set_and_transmitter_on_one_pin(dut):
    """Who wins when several write the same pin in the same clock: side-set, then the instruction, then the line unit."""
    host = FastHost(dut)
    await host.reset()
    L = 16
    for mode in ("line", "instruction", "side"):
        await host.run(0)
        await host.reset_sm(1, settings=True, pins=True)
        # Six equal bits: OUT LINE ends with the last bit, the unit then sends a stuff bit (0) by itself. SET runs in
        # every clock around it, so it also hits the clock in which the stuff bit goes out.
        p = [set_("y", 31), pull(), line_tx(), out("line", 6)] + [jmp(4, "y--")] * (mode == "line")
        p += {"line": [], "instruction": [set_("pins", 1), jmp(4, "y--")],
              "side": [side(mov("x", "x"), 1), side(mov("x", "x"), 1)]}[mode]       # around the wrap: a jump would leave a clock out
        p = [side(w, 1) for w in p[:4]] + p[4:] if mode == "side" else p
        await host.load_fast(0x40, p + [error(0)])
        for sel, v in ((SET_PINS, pin_bases(set_base=8)), (SET_BITLEN, L), (SET_SAMPLE, 1), (SET_LINE, line(8, stuff=1)),
                       (SET_SIDE, side_setting(8) if mode == "side" else 0), (SET_WRAP, wrap(4, 5) if mode == "side" else wrap(0, 31))):
            await host.setting(0, sel, v)
        await host.write_fast(0, [0xFFFF])
        low = 0
        await host.run(1)
        while uo_bit(dut, 0) == 0:
            await FallingEdge(dut.clk)
        for _ in range(8 * L):
            await FallingEdge(dut.clk)
            low += uo_bit(dut, 0) == 0
        if mode == "line":
            assert low > 0, "the stuff bit must show"
        elif mode == "side":
            assert low == 0, f"side-set must win in every clock, {low} low"
        else:
            assert low <= 1, f"the next SET puts the pin back, {low} low"


@cocotb.test()
async def test_autopull_line_message(dut):
    """OUT LINE with autopull: a message longer than one word has no gap. Too late data still raises error 4."""
    host = FastHost(dut)
    await host.reset()
    L = 24
    r = random.Random(5)
    words = [r.randrange(0x10000) for _ in range(6)]
    # 12 times 8 bits = 6 words. No PULL and no !OSRE loop
    await host.load_fast(0x40, [set_("pins", 1), set_("x", 11), wait(1, "pin", 0), line_tx(), out("line", 8), jmp(4, "x--"),
                                wait_bit(), set_("pins", 1), error(0)])
    for sel, v in ((SET_PINS, pin_bases(set_base=8, in_base=15)), (SET_BITLEN, L), (SET_SAMPLE, 1), (SET_LINE, line(8)),
                   (SET_SIDE, side_setting(en=0, autopull=1))):
        await host.setting(0, sel, v)
    first = [0x8000 | words[0] & 0xFFFE] + words[1:]         # bit 0 is sent first: a 0 marks the start
    await host.write_fast(0, first)
    await host.run(1)
    await host.cycles(10)
    host.set_ui(3, 1)
    while uo_bit(dut, 0):
        await host.cycles(1)
    await host.cycles(L // 2)
    got = []
    for _ in range(96):
        got.append(uo_bit(dut, 0))
        await host.cycles(L)
    assert got == [w >> i & 1 for w in first for i in range(16)]
    assert (await host.report(0))[:2] == (1, 0)
    await host.reset_sm(1)
    await host.write_fast(0, words[:2])                      # the rest comes much too late
    await host.cycles(L * 50)
    await host.write_fast(0, words[2:])
    await host.cycles(L * 3)
    assert (await host.report(0))[:2] == (1, ERR_LOST)


@cocotb.test()
async def test_autopull_threshold(dut):
    """8-bit words by autopull, and JMP !OSRE that knows the threshold."""
    host = FastHost(dut)
    await host.reset()
    # takes 8 bits of every word, 4 at a time, and pushes after each word
    await host.load_fast(0x40, [out("x", 4), in_("x", 4), jmp(0, "!osre"), push()])
    for sel, v in ((SET_EXECCTRL, execctrl(out_shr=1, in_shr=0)), (SET_WRAP, wrap(0, 3)),
                   (SET_SIDE, side_setting(en=0, autopull=1, pull_thr=8))):
        await host.setting(0, sel, v)
    await host.run(1)
    await host.write_fast(0, [0xEE12, 0xEE34, 0xEE56])
    assert await host.read_fast(0) == [0x21, 0x43, 0x65]


# ---------------------------------------------------------------- the bus check: a CAN bus with two nodes
BIT = 96                                                     # 500 kbit/s at 48 MHz
TXD, RXD = 8, 15


def stuffed(bits):
    out_, run, last = [], 0, None
    for b in bits:
        out_.append(b)
        run = run + 1 if b == last else 1
        last = b
        if run == 5:
            out_.append(1 - b)
            last, run = 1 - b, 1
    return out_


def crc15(bits):
    c = 0
    for b in bits:
        c = (c << 1 & 0x7FFF) ^ (0x4599 if (c >> 14) ^ b else 0)
    return [c >> i & 1 for i in range(14, -1, -1)]


def frame(ident, data):
    """Standard CAN data frame up to the CRC: SOF, 11-bit identifier, RTR, IDE, r0, DLC, data, CRC."""
    b = [0] + [ident >> i & 1 for i in range(10, -1, -1)] + [0, 0, 0] + [len(data) >> i & 1 for i in (3, 2, 1, 0)]
    b += [v >> i & 1 for v in data for i in range(7, -1, -1)]
    return b + crc15(b)


class CanBus:
    """One wire, 0 wins. The chip's TXD, and a second node played by Python, both with a transceiver delay."""

    def __init__(self, host, delay=10):
        self.host, self.delay, self.other, self.trace, self.force = host, delay, 1, [], None
        cocotb.start_soon(self._run())

    async def _run(self):
        pipe = [1] * self.delay
        while True:
            await FallingEdge(self.host.dut.clk)
            chip = uo_bit(self.host.dut, TXD - 8)
            level = chip & self.other if self.force is None else self.force
            self.trace.append((chip, level))
            pipe = pipe[1:] + [level]
            self.host.set_ui(RXD - 12, pipe[0])


def packed(bits):
    bits = bits + [1] * (-len(bits) % 16)
    return [int("".join(map(str, bits[i:i + 16])), 2) for i in range(0, len(bits), 16)]


async def setup_can(host, check=1):
    """SM0 sends (compare on), SM1 receives everything on the bus, also SM0's own frames, and answers in the ACK slot."""
    tx = [set_("pins", 1), out("x", 16),                     # 0, 1: X = frame bits without CRC, minus 1
          wait(1, "irq", 0),                                 # 2: the host starts the attempt
          crc_start(), line_tx(),                            # 3, 4
          out("line", 1), jmp(5, "x--"),                     # 5, 6
          mov("osr", "crc"), out("line", 15),                # 7, 8: the CRC is aligned to bit 15, sent first
          wait_bit(), set_("pins", 1),                       # 9, 10: CRC delimiter
          set_("y", 0), wait_bit(),                          # 11, 12
          wait_bit(),                                        # 13
          error(0)]                                          # 14: sent
    await host.load_fast(0x40, tx)
    for sel, v in ((SET_PINS, pin_bases(set_base=TXD, in_base=RXD)), (SET_EXECCTRL, execctrl(out_shr=0)), (SET_WRAP, wrap(0, 63)),
                   (SET_BITLEN, BIT), (SET_SAMPLE, BIT * 3 // 4), (SET_LINE, line(RXD, stuff=2, check=check, tx_pin=TXD)),
                   (SET_SIDE, side_setting(en=0, autopull=1))):
        await host.setting(0, sel, v)
    for sel, v in zip((SET_POLY, SET_CRCINIT, SET_RESIDUE), crc_settings(15, 0x4599, 0, False)):
        await host.setting(0, sel, v)
    await host.load_fast(0x80, [wait(0, "pin", 0), line_rx(), in_("line", 16), jmp(2)])
    for sel, v in ((SET_PINS, pin_bases(in_base=RXD)), (SET_EXECCTRL, execctrl(in_shr=0)), (SET_CTRL, ctrl(autopush=1)),
                   (SET_BITLEN, BIT), (SET_SAMPLE, BIT * 3 // 4), (SET_LINE, line(RXD, resync=1, fall_only=1, stuff=2))):
        await host.setting(1, sel, v)


async def start_frame(host, bits):
    """bits without the CRC. Returns when SM0 waits for its start flag."""
    await host.run(0)
    await host.reset_sm(3, irqs=True)
    await host.setting(1, SET_PC, 0)                         # not the start address of the last attempt (60)
    await host.write_fast(0, [len(bits) - 16] + packed(bits[:-15]))
    await host.run(1)                                        # after a chip reset TXD is low, which disturbs a CAN bus:
    await host.cycles(40)                                    # first SM0 puts it high, then SM1 may listen
    await host.run(3)
    await host.cycles(40)
    await host.load_fast(0x80 | 60, [irq(0), jmp(0)])        # SM1 raises flag 0, then listens
    await host.setting(1, SET_PC, 60)


@cocotb.test()
async def test_can_sends_alone(dut):
    """Nobody disturbs: the whole frame is on the bus, correctly stuffed, no error, with separate TXD and RXD and a loop delay."""
    host = FastHost(dut)
    await host.reset()
    for delay in (2, 10, 40):                                # up to 0.9 us there and back
        host.ui |= 1 << (RXD - 12)
        bus = CanBus(host, delay)
        await setup_can(host)
        bits = frame(0x2A5, [0xFF, 0x00, 0x3C])
        await start_frame(host, bits)
        begin = len(bus.trace)
        await host.cycles(BIT * (len(stuffed(bits)) + 8))
        assert (await host.report(0))[:2] == (1, 0), f"loop delay {delay}: {await host.report(0)}"
        levels = [b for _, b in bus.trace[begin:]]
        at = levels.index(0) + BIT // 2
        assert levels[at:at + BIT * len(stuffed(bits)):BIT] == stuffed(bits)
        got = await host.read_fast(1)
        n = len(bits) // 16
        assert got[:n] == packed(bits[:16 * n]), "SM1 receives the frame of SM0 from the same bus"
        await host.reset()


@cocotb.test()
async def test_can_arbitration(dut):
    """Another node with a lower identifier: error 5 at the very bit where they differ, the chip leaves the bus alone
    from then on, and its other state machine receives the winner's frame."""
    host = FastHost(dut)
    await host.reset()
    host.ui |= 1 << (RXD - 12)
    bus = CanBus(host)
    await setup_can(host)
    mine = 0x555 | 0x400
    for bit in (10, 8, 4, 0):                                # the first bits of the identifier are sent first
        winner = mine & ~(1 << bit) if mine >> bit & 1 else None
        assert winner is not None
        win = frame(winner, [0x12, 0x34])
        await start_frame(host, frame(mine, [0xAA]))
        begin = len(bus.trace)
        while bus.trace[-1][0]:                              # both start with the same bit
            await host.cycles(1)
        for b in stuffed(win):
            bus.other = b
            await host.cycles(BIT)
        bus.other = 1
        await host.cycles(BIT * 4)
        assert (await host.report(0))[:2] == (1, ERR_ARB), f"bit {bit}: {await host.report(0)}"
        # our TXD: the same as the winner up to the lost bit, then high for ever
        chip = [c for c, _ in bus.trace[begin:]]
        at = chip.index(0) + BIT // 2
        ours = chip[at:at + BIT * len(stuffed(win)):BIT]
        lost = next(i for i, (x, y) in enumerate(zip(stuffed(frame(mine, [0xAA])), stuffed(win))) if x != y)
        assert ours == stuffed(frame(mine, [0xAA]))[:lost + 1] + [1] * (len(ours) - lost - 1), f"bit {bit}: TXD {ours}"
        levels = [v for _, v in bus.trace[begin:]]
        assert levels[at:at + BIT * len(stuffed(win)):BIT] == stuffed(win), "the winner's frame was disturbed"
        n = len(win) // 16
        assert (await host.read_fast(1))[:n] == packed(win[:16 * n]), "SM1 receives the winner"


@cocotb.test()
async def test_can_bit_errors(dut):
    """Bus stuck high: error 6. A disturbed 1 late in the frame, also in the last CRC bit: error 5. An answer in the ACK
    slot is no error. With the check off nothing is compared, as in version 2.0."""
    host = FastHost(dut)
    await host.reset()
    host.ui |= 1 << (RXD - 12)
    bus = CanBus(host)
    await setup_can(host)
    bits = next(f for f in (frame(i, [0x5A]) for i in range(0x100, 0x200)) if f[-1] == 1 and stuffed(f)[-1] == 1)
    n = len(stuffed(bits))
    ones = [i for i, b in enumerate(stuffed(bits)) if b]

    async def attempt(hit=None, stuck=None, ack=False):
        bus.force = stuck
        await start_frame(host, bits)
        while bus.trace[-1][0]:
            await host.cycles(1)
        for i in range(n + 5):
            bus.other = 0 if i == hit or (ack and i == n + 1) else 1
            await host.cycles(BIT)
        bus.force, bus.other = None, 1
        return (await host.report(0))[:2]
    assert await attempt() == (1, 0)
    assert await attempt(stuck=1) == (1, ERR_BIT)
    for hit in (ones[0], ones[len(ones) // 2], n - 1):
        assert await attempt(hit=hit) == (1, ERR_ARB), f"bit {hit} of {n}"
    assert await attempt(ack=True) == (1, 0), "the ACK slot belongs to the receivers"
    await host.setting(0, SET_LINE, line(RXD, stuff=2, check=0, tx_pin=TXD))
    assert await attempt(hit=ones[3]) == (1, 0), "check off"
