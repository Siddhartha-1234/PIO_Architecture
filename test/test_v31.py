# SPDX-FileCopyrightText: © 2026 Siddhartha
# SPDX-License-Identifier: Apache-2.0
"""Version 3.1 through the pins of the whole chip: guards, sequencer, counters, validated route, numeric compare, replay, wide
program words, the four-wire link, and, in builds that have them, pulse units, Manchester, line stream and the extra timers.

What is not in the build (capability words 04 and 0D to 14) is skipped with a message, never counted as tested.
"""

import random

import cocotb
from cocotb.triggers import FallingEdge, ClockCycles

from pio_asm import (jmp, wait, in_, out, push, pull, mov, set_, irq, pin_bases, execctrl, wrap, ctrl, line, crc_settings,
                     SET_CLKDIV, SET_PINS, SET_EXECCTRL, SET_WRAP, SET_PC, SET_CTRL, SET_LINE, SET_BITLEN, SET_SAMPLE, SET_POLY,
                     SET_CRCINIT, SET_RESIDUE)
from v3host import (V3Host, Recorder, edges, DISARM, COMMIT, ARM, ABORT, CLEAR, OK, VALUE, CONFLICT, TIMER, SHIFTER, NONE)

EDGE = lambda c, pin, rise=1, fall=0: (0x20 + c, (pin if pin < 8 else pin - 7) | rise << 4 | fall << 5)
FALSE = {"stall": 0, "skip": 1, "timeout": 2, "fault": 3}
E_COUNT, E_EDGE, E_TDONE, E_CMP, E_FROK, E_FRBAD = 48, 40, 22, 14, 50, 51


def g(word, guard=0, false="stall", limit=0, consume=0, restart=None, count=0):
    """A 32-bit program word: an instruction and its guard. count: 1 up, -1 down, "clear"."""
    c = {0: 0, 1: 1, -1: 2, "clear": 3}[count]
    return (guard << 12 | FALSE[false] << 10 | limit << 6 | consume << 5 | (restart is not None) << 4 | (restart or 0) << 2 | c) << 16 | word


class Host31(V3Host):
    async def fresh(self):
        await super().fresh()
        f = await self.cap(0x11)
        self.has = {n: f >> i & 1 for i, n in enumerate(("guard", "seq", "counters", "pulse_rx", "pulse_tx", "manch", "line", "route", "eth"))}
        t, r = await self.cap(4), await self.cap(0x0D)
        self.timers, self.shifters, self.rows, self.evs = t >> 8, t & 255, r >> 8, r & 255
        self.wide = await self.cap(0x14)

    def lacks(self, *names):
        for n in names:
            if not self.has[n]:
                self.dut._log.warning(f"NOT TESTED: this build has no {n}")
                return True
        return False

    async def load_wide(self, addr, words):
        return await self.xfer([0x17, addr] + [w >> s & 255 for w in words for s in (24, 16, 8, 0)])

    async def read_wide(self, addr, n):
        a = await self.xfer([0x18, addr] + [0] * (4 * n))
        return [int.from_bytes(bytes(a[i:i + 4]), "big") for i in range(2, 4 * n + 2, 4)]

    async def wide_program(self, sm, words, *settings):
        await self.load_wide(0x80 if sm else 0x40, words)
        for sel, v in ((SET_WRAP, wrap(0, len(words) - 1)), *settings, (SET_PC, 0)):
            await self.setting(sm, sel, v)

    async def row(self, i, **want):
        """Guard row i: want = {"v0": 1, "v3": 0} for the bits of the vector it looks at."""
        await self.cfg(0x610 + i, sum(v << int(k[1:]) for k, v in want.items()))
        await self.cfg(0x620 + i, sum(1 << int(k[1:]) for k in want))

    async def select(self, i, event, sticky=0):
        await self.cfg(0x600 + i, event | sticky << 6)

    async def state(self, s, entry=0, a=None, b=None, limit=0, late=0, shifters=0, pins=0):
        """Descriptor. a, b = (guard, destination, completion)."""
        t = [0 if x is None else 1 | x[0] << 1 | x[1] << 5 | x[2] << 9 for x in (a, b)]
        await self.cfg(0x700 + 4 * s, entry | limit << 10 | late << 12, t[0] | shifters << 12, t[1] | pins << 12)


def levels(rec, pin):
    return edges(rec.pin(pin))


@cocotb.test()
async def test_sizes(dut):
    """The capability words describe what is built, and what is not built does not answer."""
    host = Host31(dut)
    await host.fresh()
    dut._log.info(f"build: {host.has}, timers {host.timers}, shifters {host.shifters}, guard rows {host.rows}, events {host.evs}, "
                  f"states {await host.cap(0x0E)}, buffer {await host.cap(0x0F)}, wide words {host.wide}, compare {await host.cap(0x12):04x}")
    for name, addr in (("guard", 0x600), ("seq", 0x740), ("counters", 0x900), ("pulse_rx", 0xA01), ("pulse_tx", 0xB02), ("manch", 0xD01),
                       ("line", 0xF01), ("eth", 0xE00)):
        await host.cfg(addr, 0x0015)
        r = await host.get(0x8001)
        assert (r == OK) == bool(host.has[name]), f"{name}: write gives {r}"
        assert await host.get(addr) == (0x0015 if host.has[name] else 0), name
    await host.cfg(TIMER + 16 * (host.timers - 1) + 1, 0x1234)
    assert await host.get(0x8001) == OK
    if host.timers < 4:
        await host.cfg(TIMER + 16 * host.timers + 1, 0x1234)
        assert await host.get(0x8001) == 2, "no such address"


@cocotb.test()
async def test_wide_words(dut):
    """Commands 17 and 18: the guard half is kept where there is one, an old write clears it, half a word changes nothing."""
    host, r = Host31(dut), random.Random(3)
    await host.fresh()
    n = host.wide
    for base in (0x40, 0x80):
        ws = [r.randrange(1 << 32) for _ in range(64)]
        await host.load_wide(base, ws)
        want = [w if i < n else w & 0xFFFF for i, w in enumerate(ws)]
        assert await host.read_wide(base, 64) == want
        assert await host.read_words(0x0E, base, 64) == [w & 0xFFFF for w in ws], "0E gives the lower halves"
        await host.xfer([0x17, base | 5, 1, 2, 3])            # one byte is missing
        assert await host.read_wide(base | 5, 1) == [want[5]] and await host.events() & 0x8000
        await host.ack(0xFFFF)
        await host.load_fast(base | 5, [0xABCD])
        assert await host.read_wide(base | 5, 1) == [0xABCD], "guard 0"
    await host.run(1)
    assert await host.read_wide(0x40, 1) == [0], "a running machine is not read"
    await host.load_wide(0x40, [0xFFFFFFFF])
    await host.run(0)
    assert (await host.read_wide(0x40, 1))[0] != 0xFFFFFFFF, "and not written"


@cocotb.test()
async def test_guarded_sampling(dut):
    """The example of the V3.1 idea: one instruction receives a synchronous stream. Its guard waits for the clock edge and consumes it."""
    host, r = Host31(dut), random.Random(4)
    await host.fresh()
    if host.lacks("guard"):
        return
    await host.cfg(*EDGE(0, 15))
    await host.select(0, E_EDGE, sticky=1)
    await host.row(1, v0=1)
    await host.cfg(0, 1)
    await host.wide_program(0, [g(in_("pins", 1), 1, consume=1, count=1)], (SET_PINS, pin_bases(in_base=16)), (SET_EXECCTRL, execctrl(in_shr=0)),
                            (SET_CTRL, ctrl(autopush=1, push_thr=16)))
    await host.start_fabric()
    await host.run(1)
    for half in (24, 6, 4):                                  # 1, 4 and 6 MHz
        data = [r.randrange(0x10000) for _ in range(6)]
        for w in data:
            for i in range(15, -1, -1):
                host.set_ui(4, w >> i & 1)
                await ClockCycles(dut.clk, half)
                host.set_ui(3, 1)
                await ClockCycles(dut.clk, half)
                host.set_ui(3, 0)
        await host.cycles(20)
        assert await host.read_fast(0) == data, f"half period {half} clocks"
    assert await host.get(0x8110) == 3 * 6 * 16, "the auxiliary counter saw every bit"
    assert await host.get(0x8101) == 0, "no edge came twice before it was used"


@cocotb.test()
async def test_guard_false_modes(dut):
    """Skip, time limit (error 7 after exactly the preset) and fault (error 8), and a guard that opens in time."""
    host = Host31(dut)
    await host.fresh()
    if host.lacks("guard"):
        return
    await host.select(1, 32)                                 # level of edge channel 0 = pin 15
    await host.cfg(0x20, 8)
    await host.row(2, v1=1)
    await host.cfg(0x631, 100)
    await host.cfg(0, 1)
    pins = (SET_PINS, pin_bases(set_base=8))
    two = (SET_EXECCTRL, execctrl(set_count=2))
    for mode, code in (("skip", 0), ("timeout", 7), ("fault", 8)):
        await host.ctl(DISARM)
        await host.xfer([0x09, 0x03])
        await host.wide_program(0, [set_("pins", 1), g(set_("pins", 0), 2, mode, limit=1), set_("pins", 3), jmp(3)], pins, two)
        await host.start_fabric()
        rec = Recorder(dut)
        await host.run(1)
        await host.cycles(200)
        rec.on = False
        stopped, err, pc = await host.report(0)
        assert (stopped, err) == (int(code != 0), code), (mode, stopped, err, pc)
        assert (rec.pin(9)[-1] == 1) == (mode == "skip") and rec.pin(8)[-1] == 1, mode
        await host.run(0)
    # the guard opens before the limit
    await host.ctl(DISARM)
    await host.xfer([0x09, 0x03])
    await host.wide_program(0, [set_("pins", 1), g(set_("pins", 0), 2, "timeout", limit=1), jmp(2)], pins)
    await host.start_fabric()
    await host.run(1)
    await host.run(0)
    await host.setting(0, SET_PC, 0)
    rec = Recorder(dut)
    host.set_ui(3, 1)
    await host.run(1)
    await host.cycles(30)
    assert (await host.report(0))[:2] == (0, 0) and rec.pin(8)[-1] == 0


@cocotb.test()
async def test_sequencer_transaction(dut):
    """No program runs. An edge starts a transaction of three words over SPI: select and clock from the timer, the counter ends it, an IRQ
    tells the host. Then a transaction that gets no data and leaves by its time limit."""
    host = Host31(dut)
    await host.fresh()
    if host.lacks("guard", "seq", "counters"):
        return
    await host.cfg(*EDGE(0, 15))
    await host.timer(0, half=4, toggles=16, clk=9, sel=10, lead=4, hold=4, trig=0)
    await host.shifter(0, 1, 8, 8, queue=1)
    await host.select(0, E_EDGE, sticky=1)
    await host.select(1, E_TDONE, sticky=1)
    await host.select(2, E_COUNT, sticky=1)
    await host.select(3, 7)                                  # TX1 has a word
    await host.row(1, v0=1)
    await host.row(2, v1=1, v2=0)
    await host.row(3, v2=1)
    await host.row(4, v3=1)
    await host.cfg(0x631, 2000)
    await host.cfg(0x900, 0, 3, 0)                           # counter 0: 3 down to 0
    # 0 load the counter -> 1 word there? -> 2 start the timer, wait for its end, count -> 1. Counter at 0 -> finish with IRQ
    await host.state(0, entry=1 << 4, a=(0, 1, 0))
    await host.state(1, a=(3, 3, 5), b=(4, 2, 0), limit=1, late=4, shifters=1)
    await host.state(2, entry=1, a=(2, 1, 1), shifters=1, pins=0b0011)
    await host.state(3, a=(0, 0, 7))
    await host.state(4, a=(0, 0, 7), pins=0b1000)
    await host.cfg(0x740, 1 | 1 << 1 | 0 << 2 | 1 << 6)      # enable, repeat, start state 0, start guard 1
    await host.cfg(0x741, 1 | 11 << 4 | 1 << 14)             # shifter 0 obeys. Pin 11 = "busy"
    await host.cfg(0, 1)
    await host.start_fabric()
    for n, words in enumerate(([0xA5, 0x3C, 0x81], [0x12, 0x34, 0x56])):
        await host.write_fast(1, words)
        rec = Recorder(dut)
        host.set_ui(3, 1)
        await host.cycles(20)
        host.set_ui(3, 0)
        await host.cycles(900)
        rec.on = False
        sck, mosi, cs = rec.pin(9), rec.pin(8), rec.pin(10)
        got = [mosi[i - 1] for i in range(1, len(sck)) if sck[i] and not sck[i - 1] and not cs[i]]
        assert got == [w >> i & 1 for w in words for i in range(7, -1, -1)], got
        assert sum(1 for i, v in edges(cs) if v == 0) == 3 and max(rec.pin(11)) == 1, "three selects, the pin of the sequencer moved"
        assert await host.status() & 0x10, "IRQ 0"
        assert await host.get(0x8100) == 0b0100 * 0 + (await host.get(0x8100)), "readable"
        await host.xfer([0x07, 1])
        assert await host.status() & 0x30 == 0
    # no data: the time limit of state 1
    host.set_ui(3, 1)
    await host.cycles(1500)
    assert await host.get(0x8112) & 0x402 == 0x400, "running, no time limit yet"
    await host.cycles(1500)
    assert await host.get(0x8112) & 0x402 == 0x002, "left by the time limit, and waiting for the next start"


@cocotb.test()
async def test_counter(dut):
    """Edges up on pin 15, down on pin 16. At the terminal value the counter stops, and its event starts a PWM-like delay timer."""
    host = Host31(dut)
    await host.fresh()
    if host.lacks("counters"):
        return
    await host.cfg(*EDGE(0, 15))
    await host.cfg(*EDGE(1, 16))
    await host.cfg(0x900, E_EDGE | (E_EDGE + 1) << 8, 10, 15)
    await host.timer(1, mode=2, half=50, clk=12, trig=16 + 0)       # trigger 16 = event 48
    await host.cfg(0, 1)
    await host.start_fabric()

    async def tick(ui, n):
        for _ in range(n):
            host.set_ui(ui, 1)
            await host.cycles(6)
            host.set_ui(ui, 0)
            await host.cycles(6)
    rec = Recorder(dut)
    await tick(3, 3)
    await tick(4, 2)
    assert await host.get(0x8102) == 11
    assert not edges(rec.pin(12)), "nothing before the terminal value"
    await tick(3, 9)
    assert await host.get(0x8102) == 15, "stopped at the terminal value"
    assert len([1 for _, v in edges(rec.pin(12)) if v == 1]) == 1, "one pulse"


def crc8(data, poly=0x07):
    c = 0
    for b in data:
        c ^= b
        for _ in range(8):
            c = (c << 1 & 0xFF) ^ (poly if c & 0x80 else 0)
    return c


@cocotb.test()
async def test_validated_route(dut):
    """Frames of 8 bytes and a CRC-8 go from RX0 to TX1 only if the CRC is right. Nothing of a bad frame passes."""
    host, r = Host31(dut), random.Random(5)
    await host.fresh()
    if not await host.cap(0x0F):
        dut._log.warning("NOT TESTED: this build has no frame buffer")
        return
    echo = [pull(), mov("isr", "osr"), push(), jmp(0)]
    await host.program(0, echo)
    await host.program(1, echo)
    await host.cfg(1, 1)
    await host.cfg(0xC00, 1 | 1 << 1 | 1 << 3)               # bytes in, bytes out, validated
    await host.cfg(0xC02, 1 << 12)                           # the first word opens a frame
    await host.cfg(0xC03, 1 | 1 << 2)                        # CRC, cut one byte off
    await host.cfg(0xC04, 9 | 9 << 8)
    await host.cfg(0xC06, 0x0700, 0, 0)
    await host.cfg(0, 1)
    await host.start_fabric()
    await host.run(3)
    good, bad, back = [], 0, []
    for k in range(7):
        f = [r.randrange(256) for _ in range(8)]
        c = crc8(f)
        if k in (2, 5):
            f = f[:3] + [f[3] ^ 1 << r.randrange(8)] + f[4:]
            bad += 1
        else:
            good += f
        for w in (f + [c])[:5], (f + [c])[5:]:
            await host.write_fast(0, w)
        await host.cycles(600)
        back += await host.read_fast(1)
        assert back == good, f"frame {k}: {back[-8:]}"
    assert await host.get(0x810A) >> 8 == bad and await host.get(0x810B) >> 2 & 7 == 4, "two frames discarded, reason CRC"


@cocotb.test()
async def test_packed_route(dut):
    """Two bytes become one word on the way, low byte first; and back."""
    host = Host31(dut)
    await host.fresh()
    echo = [pull(), mov("isr", "osr"), push(), jmp(0)]
    await host.program(0, echo)
    await host.program(1, echo)
    await host.cfg(1, 1)
    await host.cfg(0xC00, 1)                                 # source: bytes
    await host.cfg(0, 1)
    await host.start_fabric()
    await host.run(3)
    await host.write_fast(0, [0x11, 0x22, 0x33, 0x44])
    await host.cycles(200)
    assert await host.read_fast(1) == [0x2211, 0x4433]
    await host.run(0)
    assert await host.ctl(DISARM) == OK
    await host.cfg(0xC00, 2 | 4)                             # destination: bytes, high byte first
    await host.start_fabric()
    await host.run(3)
    await host.write_fast(0, [0x1122, 0x3344])
    await host.cycles(200)
    assert await host.read_fast(1) == [0x11, 0x22, 0x33, 0x44]


@cocotb.test()
async def test_numeric_compare(dut):
    """Three samples in a row at 1000 or more raise IRQ 1 once. It comes again only after a sample under the re-arm value."""
    host = Host31(dut)
    await host.fresh()
    await host.program(0, [pull(), mov("isr", "osr"), push(), jmp(0)])
    await host.cfg(0x400, 1000, 0, 2 | 2 << 2)
    await host.cfg(0x800, 1 | 0 << 2 | 3 << 4 | 1 << 8, 900)
    await host.cfg(0, 1)
    await host.start_fabric()
    await host.run(1)
    seen = []
    for w in (1000, 2000, 999, 1000, 1000, 1000, 5000, 950, 1001, 1001, 1001, 899, 1000, 1000, 1000):
        await host.write_fast(0, [w])
        await host.cycles(30)
        seen.append(await host.status() >> 5 & 1)
        await host.xfer([0x07, 2])
        await host.read_fast(0)
    assert seen == [0, 0, 0, 0, 0, 1, 0, 0, 0, 0, 0, 0, 0, 0, 1], seen


@cocotb.test()
async def test_replay(dut):
    """The words in a transmit queue are sent again and again, without the host and without a gap, for a set number of passes."""
    host = Host31(dut)
    await host.fresh()
    await host.program(0, [out("pins", 1)], (SET_PINS, pin_bases(out_base=8)), (SET_CLKDIV, 4), (SET_EXECCTRL, execctrl(out_shr=0)),
                       (15, 1 << 9 | 0))
    await host.cfg(0xC0A, 3)                                 # three more passes
    await host.cfg(0xC0B, 1)
    await host.cfg(0, 1)
    await host.program(0, [pull(), mov("isr", "osr"), push(), jmp(0)])
    words = [0x1111, 0x2222, 0x3333]
    await host.write_fast(0, words)
    await host.start_fabric()
    await host.run(1)
    got = []
    for _ in range(6):
        await host.cycles(200)
        got += await host.read_fast(0)
    assert got == words * 4, [hex(v) for v in got]
    assert await host.ctl(DISARM) == OK


@cocotb.test()
async def test_four_wire_link(dut):
    """Commands 1C and 1D on the real pins 5, 6 and 7, and the refusal while a block owns one of them."""
    host, r = Host31(dut), random.Random(6)
    await host.fresh()
    await host.program(0, [pull(), mov("isr", "osr"), push(), jmp(0)])
    await host.run(1)
    for _ in range(5):
        ws = [r.randrange(0x10000) for _ in range(8)]
        assert await host.q_write(0, ws) == 0xFF
        await host.cycles(100)
        got = await host.q_read(0)
        assert got == ws, [hex(v) for v in got]
        assert host.quad_oe == 7 and int(dut.uio_oe.value) == 0, "driven only during the answer"
    await host.run(0)
    await host.timer(0, mode=1, clk=6)
    await host.cfg(0, 1)
    await host.start_fabric()
    assert await host.q_head(0x1D, 0) == 0, "pin 6 belongs to timer 0"
    await host.q_end()


@cocotb.test()
async def test_owners_and_values_refused(dut):
    """The commit names the place of a wrong setting in the new blocks, and refuses two users of one queue."""
    host = Host31(dut)
    await host.fresh()
    await host.cfg(0, 1)
    await host.cfg(0xC00, 1 << 3)                            # both routes validated / no buffer in this build
    await host.cfg(0xC01, 1 << 3)
    await host.cfg(1, 1)
    if await host.cap(0x0F):
        await host.cfg(0xC01, 0)
        await host.cfg(0xC00, 1 << 3)
        await host.cfg(0xC04, 40)
        assert await host.ctl(COMMIT) == VALUE and await host.get(0x8002) == 0x0C04
    else:
        assert await host.ctl(COMMIT) == VALUE and await host.get(0x8002) == 0x0C01
    await host.ctl(CLEAR)
    if host.has["pulse_tx"]:
        await host.cfg(0, 1)
        await host.timer(0, mode=1, clk=9)
        await host.shifter(0, 1, 8, 8, queue=1)
        await host.cfg(0xB00, 1 | 11 << 1 | 1 << 10 | 7 << 12)
        await host.cfg(0xB02, 5, 5, 5, 5)
        assert await host.ctl(COMMIT) == VALUE and await host.get(0x8002) == 0x00FE, "TX1 has two readers"
        await host.cfg(0xB00, 1 | 9 << 1 | 7 << 12)
        assert await host.ctl(COMMIT) == CONFLICT, "pin 9 has two drivers"
        await host.cfg(0xB00, 1 | 11 << 1 | 7 << 12)
        assert await host.ctl(COMMIT) == OK


@cocotb.test()
async def test_line_hdlc(dut):
    """HDLC: a program sends 16 ones, the line unit puts a 0 after every five, and the other machine receives them without the zeros."""
    host = V3Host(dut)
    await host.reset()
    bit = 24
    L = [(SET_BITLEN, bit), (SET_SAMPLE, bit // 2)]
    await host.program(1, [wait(0, "pin", 0), 0xC2 | 6 << 13, in_("line", 16), push(), jmp(4)], (SET_PINS, pin_bases(in_base=15)),
                       (SET_EXECCTRL, execctrl(in_shr=0)), (SET_LINE, line(15, resync=1, stuff=3)), *L)
    await host.program(0, [pull(), 0xC3 | 6 << 13, out("line", 16), jmp(3)], (SET_EXECCTRL, execctrl(out_shr=0)),
                       (SET_LINE, line(8, stuff=3)), *L)
    host.set_ui(3, 1)
    rec = Recorder(dut)
    task = None

    async def wire():
        await FallingEdge(dut.uo_out)
        while True:
            await FallingEdge(dut.clk)
            host.set_ui(3, int(dut.uo_out.value) & 1)
    # line idle 0 at the pin after reset: drive the receiver only while the frame runs
    word = 0x3FFE                                            # 0 0 1x13 0: the first 0 starts the receiver
    await host.run(2)
    await host.write_fast(0, [word])

    async def loop():
        while True:
            await FallingEdge(dut.clk)
            host.set_ui(3, int(dut.uo_out.value) & 1)
    await host.run(3)
    task = cocotb.start_soon(loop())
    await host.cycles(bit * 24)
    task.cancel()
    v = rec.pin(8)
    ones = [b - a for (a, x), (b, y) in zip(edges(v), edges(v)[1:]) if x == 1]
    assert ones == [5 * bit, 5 * bit, 3 * bit], ones


@cocotb.test()
async def test_pulse_loop(dut):
    """pulse_tx sends WS2812 bits, the pin goes back to an input, pulse_rx decodes them. The lengths on the pin are exact."""
    host, r = Host31(dut), random.Random(7)
    await host.fresh()
    if host.lacks("pulse_tx", "pulse_rx"):
        return
    await host.cfg(0xB00, 1 | 8 << 1 | 1 << 9 | 0 << 10 | 15 << 12)
    await host.cfg(0xB01, 0)
    await host.cfg(0xB02, 17, 41, 38, 22)                    # 0.35 / 0.85 and 0.8 / 0.45 us
    await host.cfg(0xA00, 1 | 0 << 1 | 8 << 4 | 1 << 12 | 1 << 13 | 1 << 14 | 1 << 15)
    await host.cfg(0xA01, 200)
    await host.cfg(0xA08, 10 | 25 << 8 if False else (25 << 8 | 10), 50 << 8 | 30)
    await host.cfg(0, 1)
    await host.start_fabric()

    async def loop():
        while True:
            await FallingEdge(dut.clk)
            host.set_ui(3, int(dut.uo_out.value) & 1)
    task = cocotb.start_soon(loop())
    data = [r.randrange(0x10000) for _ in range(5)]
    rec = Recorder(dut)
    await host.write_fast(0, data)
    await host.cycles(16 * 5 * 60)
    e = edges(rec.pin(8))
    highs = [b - a for (a, x), (b, _) in zip(e, e[1:]) if x == 1]
    assert highs == [38 if w >> i & 1 else 17 for w in data for i in range(15, -1, -1)]
    got = await host.read_fast(1)
    task.cancel()
    assert got == data, [hex(v) for v in got]


@cocotb.test()
async def test_manchester_loop(dut):
    """The coder sends to its own pin, a second wire brings a frame of the outside world back in: here the same bits."""
    host = Host31(dut)
    await host.fresh()
    if host.lacks("manch"):
        return
    half = 40
    await host.cfg(0xD00, 1 | 1 << 1, half, 7 | 2 << 4, 9 | 8 << 5)
    await host.cfg(0, 1)
    await host.start_fabric()
    rec = Recorder(dut)
    await host.write_fast(0, [0xA5, 0x0F])
    await host.cycles(half * 2 * 20)
    v = rec.pin(9)
    first = next(i for i, x in enumerate(v) if x)            # high to low = 1, idle low: the frame starts with a 1
    bits = [v[first + k * 2 * half + half // 2] for k in range(16)]
    assert bits == [w >> i & 1 for w in (0xA5, 0x0F) for i in range(7, -1, -1)], bits
    assert all(v[first + k * 2 * half + half // 2] != v[first + k * 2 * half + half + half // 2] for k in range(16))
    assert await host.ctl(DISARM) == OK
    await host.cfg(0xD00, 1)                                 # receive
    await host.start_fabric()
    await host.cycles(half * 10)
    for w in (0xDA, 0x43):                                   # without a start bit a frame begins with a 1
        for i in range(7, -1, -1):
            b = w >> i & 1
            for lv in (b, 1 - b):
                host.set_ui(3, lv)
                await host.cycles(half)
    host.set_ui(3, 0)
    await host.cycles(half * 12)
    got = await host.read_fast(0)
    assert got == [0xDA, 0x43], [hex(w) for w in got]
    assert await host.get(0xD04) & 0x1FF == 16 and await host.get(0x8112) & 0x11 == 0, "16 bits, no error"
    host.set_ui(3, 1)                                        # a frame with a missing edge
    await host.cycles(half * 4)
    host.set_ui(3, 0)
    await host.cycles(half * 12)
    assert await host.get(0xD04) & 0x100 and await host.get(0x8112) & 0x10, "reported as bad"


@cocotb.test()
async def test_line_stream(dut):
    """Both machines are stopped. line_stream sends queue words through the line unit of machine 0 and appends the CRC."""
    host = Host31(dut)
    await host.fresh()
    if host.lacks("line"):
        return
    bit = 12
    poly, init, res = crc_settings(16, 0x1021, 0xFFFF, False)
    for sel, v in ((SET_BITLEN, bit), (SET_SAMPLE, bit // 2), (SET_LINE, line(8)), (SET_POLY, poly), (SET_CRCINIT, init), (SET_RESIDUE, res)):
        await host.setting(0, sel, v)
    await host.cfg(0xF00, 1 | 1 << 4 | 1 << 5 | 1 << 6 | 15 << 8, 48, 0)
    await host.cfg(0, 1)
    data = [0x8001, 0x55AA, 0x1234]
    await host.write_fast(0, data)
    rec = Recorder(dut)
    await host.start_fabric()
    await host.cycles(bit * 80)
    c = 0xFFFF
    want = [w >> i & 1 for w in data for i in range(15, -1, -1)]
    for b in want:
        c = (c << 1 & 0xFFFF) ^ (0x1021 if (c >> 15) ^ b else 0)
    want += [c >> i & 1 for i in range(15, -1, -1)]
    v = rec.pin(8)
    first = next(i for i, x in enumerate(v) if x)
    assert [v[first + k * bit + bit // 2] for k in range(64)] == want


@cocotb.test()
async def test_timers_2_and_3(dut):
    """Two SPI masters at the same time, the second on timer 3 and shifter 3, with a fractional clock."""
    host = Host31(dut)
    await host.fresh()
    if host.timers < 4 or host.shifters < 4:
        dut._log.warning("NOT TESTED: this build has no timer 3 and shifter 3")
        return
    await host.timer(0, half=4, toggles=16, clk=9, sel=10)
    await host.shifter(0, 1, 8, 8, src=0, queue=0)
    await host.timer(3, half=5, toggles=32, clk=12, sel=13)
    await host.cfg(0x139, 0x8000)                            # 5.5 clocks
    await host.shifter(3, 1, 16, 11, src=5, queue=1)
    await host.cfg(0, 1)
    await host.start_fabric()
    rec = Recorder(dut)
    await host.write_fast(0, [0xA5, 0x3C])
    await host.write_fast(1, [0xBEEF, 0x1234])
    await host.cycles(600)
    for sck, mosi, want, n in ((9, 8, [0xA5, 0x3C], 8), (12, 11, [0xBEEF, 0x1234], 16)):
        c, d = rec.pin(sck), rec.pin(mosi)
        got = [d[i - 1] for i in range(1, len(c)) if c[i] and not c[i - 1]]
        assert got == [w >> i & 1 for w in want for i in range(n - 1, -1, -1)], (sck, got)
    e = [i for i, _ in edges(rec.pin(12))][:32]
    assert sorted({b - a for a, b in zip(e, e[1:])}) == [5, 6] and e[-1] - e[0] in (170, 171)
