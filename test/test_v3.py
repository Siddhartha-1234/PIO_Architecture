# SPDX-FileCopyrightText: © 2026 Siddhartha
# SPDX-License-Identifier: Apache-2.0
"""Version 3, stage B1: settings bank, filters, events, queue route, host IRQ, attention, discovery, reversal, debugger.

Only the chip's pins are used, so these tests also run on the gate-level netlist.
"""

import os
import random

import cocotb
from cocotb.triggers import FallingEdge

import test as base
from pio_asm import (jmp, wait, in_, out, push, pull, mov, irq, set_, ldi, error, pin_bases, execctrl, wrap, ctrl,
                     SET_CLKDIV, SET_PINS, SET_EXECCTRL, SET_WRAP, SET_PC, SET_CTRL, SET_TLIMIT)
from test import CLOCK_HZ
from v3host import (V3Host, Recorder, edges, DISARM, COMMIT, ARM, ABORT, CLEAR, OK, LOCKED, NO_ADDR, ORDER, CONFLICT, VALUE,
                    NOT_OUT, ENDING, HALT, STEP, CONTINUE, SNAPSHOT, BREAK, DEBUG)

NOFAB = bool(os.environ.get("NOFAB"))
ECHO = [pull(), mov("isr", "osr"), push()]

# Every setting: address -> bits that exist
MASKS = {0: 1, 1: 3, 2: 0xFFFF, 3: 3, **{0x10 + i: 7 for i in range(13)}, **{0x20 + i: 0x7F for i in range(8)},
         0x500: 0x803F, 0x501: 0x803F, 0x502: 3}
FAB = {}
for _t in (0x100, 0x110):
    FAB.update({_t + i: m for i, m in enumerate((7, 0xFFFF, 0xFFFF, 31, 31, 255, 255, 31, 7, 0xFFFF))})
for _s in (0x200, 0x210):
    FAB.update({_s + i: m for i, m in enumerate((3, 31, 31, 7, 1, 7, 3))})
for _l in range(4):
    FAB.update({0x300 + 4 * _l: 0x7FFF, 0x301 + 4 * _l: 0x07FF, 0x302 + 4 * _l: 0xFFFF})
for _m in (0x400, 0x404):
    FAB.update({_m: 0xFFFF, _m + 1: 0xFFFF, _m + 2: 15})
FAB.update({0x410: 0xFFFF, 0x411: 0xFFFF, 0x412: 0xFFFF, 0x413: 0xFFFF, 0x414: 31})
if not NOFAB:
    MASKS.update(FAB)


@cocotb.test()
async def test_discovery(dut):
    """Item 5: version and capability table."""
    host = V3Host(dut)
    await host.reset()
    assert (await host.xfer([0x0A, 0]))[1] == 0x32
    want = [0x0310, 0x0202, 0x0040, 0x2008, None, 0x0404, 0x0D08, 0x03FF, 0x0039, CLOCK_HZ // 1000, 0x0002, 0x0010, 0x0002]
    got = [await host.cap(i) for i in range(13)]
    assert got[4] in (0x0202, 0x0303, 0x0404)                # the size words (04 and 0D to 14): test_v31.py
    want[4] = got[4]
    assert got == want and await host.cap(0x15) == 0, [hex(v) for v in got]


@cocotb.test()
async def test_settings_bank(dut):
    """Every setting keeps its value, reads back at both addresses, and nothing else exists. Locked after the commit."""
    host = V3Host(dut)
    await host.fresh()
    r = random.Random(1)
    values = {}
    for a in MASKS:
        values[a] = r.randrange(0x10000)
        await host.cfg(a, values[a])
        assert await host.get(0x8001) == OK
    for a, m in MASKS.items():
        got = await host.get(a)
        assert got == values[a] & m, f"{a:04x}: {got:04x}, wrote {values[a]:04x}, mask {m:04x}"
    for a in list(MASKS)[::5]:
        assert await host.get(0x4000 + a) == values[a] & MASKS[a]
    for a in (0x4, 0x1D, 0x28, 0x503, 0x10A, 0x207, 0x303, 0x403, 0x415, 0x4000, 0x8000, 0x1010, 0x80, 0x140, *(() if await host.cap(0x11) & 0x100 else (0xE00,))):
        await host.cfg(a, 0xFFFF)
        assert await host.get(0x8001) == NO_ADDR and await host.get(0x8002) == a, hex(a)
    assert await host.get(0) == values[0] & 1
    assert await host.ctl(CLEAR) == OK
    # all switches are off (data bits behind them may keep their value)
    for a in list(MASKS):
        gone = {**{x: 0xFFFF for x in MASKS if x < 0x100 or x >= 0x500}, 0x100: 7, 0x110: 7, 0x200: 3, 0x210: 3, 0x402: 15, 0x406: 15,
                0x414: 31, 0x109: 0xFFFF, 0x119: 0xFFFF, 0x206: 3, 0x216: 3, **{0x301 + 4 * i: 0x7E0 for i in range(4)}}.get(a, 0)
        assert await host.get(a) & gone == 0, hex(a)
    # the order of the control commands
    assert await host.ctl(ARM) == ORDER
    assert await host.ctl(COMMIT) == ORDER, "bit 0 of word 0 is off"
    await host.cfg(0, 1)
    await host.run(1)
    await host.cfg(1, 1)
    assert await host.get(0x8001) == LOCKED, "a state machine runs"
    assert await host.ctl(COMMIT) == LOCKED
    await host.run(0)
    assert await host.ctl(COMMIT) == OK and await host.get(0x8000) == 1
    await host.cfg(1, 1)
    assert await host.get(0x8001) == LOCKED and await host.get(1) == 0
    assert await host.ctl(CLEAR) == LOCKED and await host.get(0) == 1
    assert await host.ctl(COMMIT) == ORDER
    assert await host.ctl(ARM) == OK and await host.get(0x8000) == 3
    assert await host.ctl(ARM) == ORDER
    assert await host.ctl(DISARM) == OK and await host.get(0x8000) == 0
    await host.start_fabric()
    await host.xfer([0x09, 0x63])                            # not the full reset
    assert await host.get(0x8000) & 3 == 3
    await host.xfer([0x09, 0xE3])
    assert await host.get(0x8000) == 0 and await host.get(0) == 0


@cocotb.test()
async def test_cut_frames(dut):
    """A new command cut off after any number of bits does nothing except raise the frame error flag. Also: too long, unknown."""
    host = V3Host(dut)
    await host.fresh()
    await host.cfg(0, 1)
    await host.cfg(2, 0x1234)

    async def cut(data, bits):
        host.set_ui(base.CS, 0)
        await host.cycles(4)
        for i in range(bits):
            host.set_ui(base.MOSI, data[i // 8] >> (7 - i % 8) & 1)
            await host.cycles(4)
            host.set_ui(base.SCK, 1)
            await host.cycles(4)
            host.set_ui(base.SCK, 0)
        await host.cycles(4)
        host.set_ui(base.CS, 1)
        await host.cycles(6)

    for data in ([0x11, 0, 2, 0xAB, 0xCD], [0x13, 3], [0x14, 1], [0x15, 0, 0], [0x16, 0x80, 0], [0x10, 0, 0, 0], [0x12, 0, 2, 0, 0]):
        for bits in range(8 * len(data)):
            await host.ack(0xFFFF)
            await cut(data, bits)
            ev = await host.events()
            assert ev == (0x8000 if bits >= 8 else 0), f"{data[0]:02x} after {bits} bits: events {ev:04x}"
            if bits % 7 == 0 or bits == 8 * len(data) - 1:
                assert await host.get(2) == 0x1234 and await host.get(0x8000) == 0
                assert await host.status() & 0x30 == 0
    await host.ack(0xFFFF)
    await host.xfer([0x11, 0, 2, 0x55, 0xAA, 0x99])          # one byte too many: the setting is written, the flag is raised
    assert await host.get(2) == 0x55AA and await host.events() == 0x8000
    await host.ack(0x8000)
    assert await host.events() == 0
    await host.xfer([0x17, 1, 2])
    assert await host.events() == 0x8000


@cocotb.test()
async def test_host_sets_irq(dut):
    """Item 3: the host sets a flag while the programs run. Set wins over a clear in the same clock; two sets are one."""
    host = V3Host(dut)
    await host.fresh()
    await host.program(0, [set_("x", 0), wait(1, "irq", 1), in_("null", 16), mov("isr", "x", "~"), push(), jmp(1)],
                       (SET_CTRL, ctrl()))
    await host.run(1)
    await host.irq_set(1)
    assert await host.status() & 0x32 == 0x10, "flag 0 is not the one the program waits for"
    await host.irq_set(2)
    assert await host.status() & 0x32 == 0x12, "flag 1 was taken by the program, which answered"
    await host.irq_set(3)
    await host.irq_set(1)
    assert await host.status() & 0x30 == 0x10
    await host.clear_irq(1)
    assert await host.status() & 0x30 == 0
    assert await host.read_fast(0) == [0xFFFF] * 2
    # a program that clears flag 0 in every clock never beats the host: with "set wins" the flag is seen for one clock
    await host.run(0)
    await host.program(0, [irq(0, clear=True)])
    await host.program(1, [wait(1, "irq", 0), push()])
    await host.run(3)
    for n in range(1, 6):
        await host.irq_set(1)
        await host.cycles(4)
        assert len(await host.read_fast(1)) == 1, "every host set was seen"


@cocotb.test()
async def test_attention(dut):
    """Item 4: MISO shows the attention level while CS is high. Transactions are not disturbed."""
    host = V3Host(dut)
    await host.fresh()
    miso = lambda: int(dut.uo_out.value) >> 7
    await host.program(0, ECHO)
    await host.run(1)
    await host.push(0, 5)
    await host.cycles(6)
    assert miso() == 0, "off after a reset"
    await host.run(0)
    await host.read(0)
    await host.cfg(0, 1, 0, 0x0301)                          # receive queue 0, at least 3 words
    assert await host.ctl(COMMIT) == OK
    await host.run(1)
    for n in range(1, 6):
        await host.push(0, n)
        await host.cycles(8)
        assert miso() == int(n >= 3), n
    for n in range(1, 6):
        assert await host.read(0) == n, "the reply is right although MISO was high before CS fell"
        await host.cycles(6)
        assert miso() == int(5 - n >= 3)
    await host.run(0)
    # the other causes, one at a time
    for mask, act, undo in ((0x7004, None, None),
                            (0x0010, lambda: host.xfer([0x17]), lambda: host.ack(0xFFFF)),
                            (0x0020, lambda: host.irq_set(2), lambda: host.clear_irq(2)),
                            (0x0040, lambda: host.program(0, [error(3)]), lambda: host.xfer([0x09, 1]))):
        await host.ctl(DISARM)
        await host.run(0)
        await host.cfg(2, mask)
        assert await host.ctl(COMMIT) == OK
        await host.cycles(6)
        if act is None:                                      # room for at least 7 words in transmit queue 0
            assert miso() == 1
            await host.write_fast(0, [1])
            await host.cycles(6)
            assert miso() == 1
            await host.write_fast(0, [2])
            await host.cycles(6)
            assert miso() == 0
            await host.xfer([0x09, 0x04])
            await host.cycles(6)
            assert miso() == 1
            continue
        assert miso() == 0, hex(mask)
        await act()
        if mask == 0x40:
            await host.run(1)
        await host.cycles(8)
        assert miso() == 1, hex(mask)
        assert (await host.xfer([0x0A, 0]))[1] == 0x32
        await host.run(0)
        await undo()
        await host.cycles(6)
        assert miso() == 0, hex(mask)


@cocotb.test()
async def test_reversed_read(dut):
    """Item 10: 16 one-hot words with 05 and 0B, per queue. The queue itself is not changed."""
    host = V3Host(dut)
    await host.fresh()
    for sm in (0, 1):
        await host.program(sm, ECHO)
    await host.cfg(0, 1, 0, 0, 1)                            # queue 0 only
    assert await host.ctl(COMMIT) == OK
    await host.run(3)
    words = [1 << i for i in range(16)] + [0x00A5, 0x1234]
    rev = lambda v: int(f"{v:016b}"[::-1], 2)
    for k in range(0, 18, 6):
        for sm in (0, 1):
            await host.write_fast(sm, words[k:k + 6])
        await host.cycles(40)
        for sm in (0, 1):
            f = rev if sm == 0 else (lambda v: v)
            assert await host.read(sm) == f(words[k])
            assert await host.read_fast(sm) == [f(w) for w in words[k + 1:k + 6]]
    assert rev(0x00A5) == 0xA500


def filtered(raw, n):
    """Independent model of the filter: what the engine sees, clock by clock."""
    if n < 2:
        return list(raw)
    q, run, seen = raw[0], 0, []
    for v in raw:
        seen.append(q)
        run = run + 1 if v != q else 0
        if run == n:
            q, run = v, 0
    return seen


@cocotb.test()
async def test_glitch_filter(dut):
    """Item 1: every length on several pins, random pulses, compared in every clock. Neighbour pins do not disturb each other."""
    host = V3Host(dut)
    await host.fresh()
    r = random.Random(5)
    # one instruction per clock: pin 8 = the watched input
    await host.program(0, [mov("pins", "pins")])
    for pin, index in ((0, 0), (7, 7), (15, 8), (19, 12)):
        for n in range(8):
            await host.run(0)
            await host.ctl(DISARM)
            for i in range(13):
                await host.cfg(0x10 + i, n if i == index else r.randrange(8))
            await host.cfg(0, 1)
            assert await host.ctl(COMMIT) == OK
            await host.setting(0, SET_PINS, pin_bases(out_base=8, in_base=pin))
            await host.setting(0, SET_EXECCTRL, execctrl(out_count=1))
            await host.setting(0, SET_PC, 0)
            await host.run(1)

            def drive(v):
                if pin < 8:
                    dut.uio_in.value = r.randrange(256) & ~(1 << pin) | v << pin
                else:
                    host.set_ui(pin - 12, v)
            drive(0)
            await host.cycles(20)
            sent, got, v = [0] * 12, [], 0
            while len(sent) < 400:
                v ^= 1
                sent += [v] * r.choice((1, 1, 2, 2, 3, 4, 5, 6, 7, 8, 9, 12))
            for v in sent:
                drive(v)
                await FallingEdge(dut.clk)
                got.append(int(dut.uo_out.value) & 1)
            want = filtered(sent, n)
            # 2 clocks synchroniser + 1 clock output register, seen at the end of the clock
            assert got[2:] == want[:-2], f"pin {pin} N={n}: first difference at {[i for i in range(len(want) - 2) if got[i + 2] != want[i]][:3]}"


@cocotb.test()
async def test_filter_example_of_the_plan(dut):
    """The 11 samples printed in the V3 plan. With a registered output the change shows at sample 10 (the plan prints 9)."""
    seen = filtered([0, 1, 1, 1, 0, 1, 1, 1, 1, 1, 1], 4)
    assert seen == [0] * 9 + [1, 1]


@cocotb.test()
async def test_edge_events(dut):
    """Pending flags, overrun, clear, and an edge while the program is busy with something else."""
    host = V3Host(dut)
    await host.fresh()
    # channel 0: pin 15 rising. 1: pin 15 falling. 2: pin 0 both. 3: pin 19 rising, no flag. 7: pin 7 falling
    await host.cfg(0x20, 8 | 0x10 | 0x40, 8 | 0x20 | 0x40, 0 | 0x30 | 0x40, 12 | 0x10)
    await host.cfg(0x27, 7 | 0x20 | 0x40)
    await host.cfg(0, 1)

    async def pulse(bit):
        host.set_ui(bit, 1)
        await host.cycles(5)
        host.set_ui(bit, 0)
        await host.cycles(5)
    await pulse(3)
    assert await host.events() == 0, "not armed"
    await host.start_fabric()
    host.set_ui(3, 1)
    await host.cycles(5)
    assert await host.events() == 0x01
    host.set_ui(3, 0)
    await host.cycles(5)
    assert await host.events() == 0x03
    await host.ack(1)
    assert await host.events() == 0x02
    await pulse(3)
    assert await host.events() == 0x103 and await host.get(0x8012) & 0xFF == 2, "second falling edge: overrun of channel 1 only"
    await host.ack(2)
    assert await host.events() == 1
    await pulse(7)
    assert await host.events() == 1, "channel 3 keeps no flag"
    dut.uio_in.value = 0x81
    await host.cycles(5)
    dut.uio_in.value = 0x01
    await host.cycles(5)
    assert await host.events() == 0x85
    await host.ack(0xFFFF)
    # an edge in every clock around the clear: nothing is lost
    for phase in range(16):
        host.set_ui(3, 0)
        await host.cycles(4)
        await host.ack(0xFFFF)
        task = cocotb.start_soon(host.ack(1))
        await host.cycles(4 + 3 * 64 - 12 + phase)           # around the end of the last byte
        dut.uio_in.value = 0
        await task
        dut.uio_in.value = 1
        await host.cycles(6)
        assert await host.events() & 4, phase
    assert await host.ctl(DISARM) == OK


@cocotb.test()
async def test_queue_route(dut):
    """Item 2: RX0 -> TX1 (and the other way), with all pressure patterns: every word once, in order. The host is kept out."""
    host = V3Host(dut)
    for way in (1, 2):
        a, b = (0, 1) if way == 1 else (1, 0)
        await host.fresh()
        await host.cfg(0, 1, 3)
        assert await host.ctl(COMMIT) == CONFLICT and await host.get(0x8002) == 1
        await host.cfg(1, way)
        assert await host.ctl(COMMIT) == OK
        await host.program(a, ECHO)
        await host.program(b, ECHO)
        assert await host.write_fast(b, [0xDEAD, 1]) == [(0, 0)] * 2, "no credit"
        assert await host.events() == 0x4000, "refused: the route owns this queue"
        await host.push(b, 0xBEEF)
        await host.ack(0xFFFF)
        assert await host.ctl(ARM) == OK
        r = random.Random(way)
        sent, back = [], []
        for div_a, div_b in ((1, 1), (1, 300), (300, 1), (90, 100)):
            await host.run(0)
            await host.setting(a, SET_CLKDIV, div_a)
            await host.setting(b, SET_CLKDIV, div_b)
            await host.run(3)
            todo = [r.randrange(0x10000) for _ in range(30)]
            sent += todo
            for _ in range(200):
                if todo:
                    ans = await host.write_fast(a, todo[:6])
                    todo = todo[sum(lo != 0 for _, lo in ans):]
                back += await host.read_fast(b)
                if len(back) == len(sent):
                    break
        assert back == sent, f"{len(sent)} in, {len(back)} out"
        assert await host.get(0x8004) == len(sent) and await host.get(0x8005) == 0
        assert await host.events() == 0
        # a stopped receiver: 8 + 8 + the machine's own registers fill up, nothing is lost
        await host.run(1 << a)
        words = list(range(100, 120))
        todo = list(words)
        for _ in range(6):
            ans = await host.write_fast(a, todo[:8])
            todo = todo[sum(lo != 0 for _, lo in ans):]
        assert await host.xfer([0x05, a, 0, 0]) == [0, 0, 0, 0] and (await host.events()) == 0x4000
        st = await host.status()
        assert not st >> (2 * a + 1) & 1 and st >> (2 * b) & 1, "for the host: nothing to read, no place"
        # emptying one end empties both, and the loss is counted
        lv = [(await host.read_words(0x0F, i, 7))[6] for i in (0, 1)]
        assert lv[a] & 15 == 8 and lv[b] >> 8 == 8
        await host.run(0)
        await host.xfer([0x09, 0x04 << b])
        lv = [(await host.read_words(0x0F, i, 7))[6] for i in (0, 1)]
        assert lv[a] & 15 == 0 and lv[b] >> 8 == 0
        assert await host.get(0x800F) & 0xFF == 16
        moves = await host.get(0x8004)
        assert await host.ctl(ABORT) == OK
        await host.run(1 << a)
        await host.write_fast(a, [1, 2, 3])
        await host.cycles(50)
        assert await host.get(0x8004) == moves, "nothing moves after the abort"


PROG = [set_("x", 3), *ldi("y", 0xBEE5), pull(), mov("isr", "y"), push(), set_("pins", 1, d=4), jmp(0)]
#       0             1, 2              3       4                5       6                      7


@cocotb.test()
async def test_break_and_step(dut):
    """Item 9: stop before an instruction, step through stalls, literals and delays, every side effect exactly once."""
    host = V3Host(dut)
    await host.fresh()
    st = lambda w: (w >> 14, w >> 12 & 3, w >> 11 & 1, w >> 9 & 1, w & 63)       # state, reason, waiting, fresh, pc
    dbg = lambda sm=0: host.get(0x8010 + sm)
    await host.program(0, PROG, (SET_PINS, pin_bases(set_base=8)))
    await host.cfg(BREAK, 0x8003)
    await host.run(1)
    await host.cycles(10)
    assert st(await dbg()) == (1, 2, 0, 1, 3), "stopped at 3 by the breakpoint, the LDI is complete"
    regs = await host.read_words(0x0F, 0, 3)
    assert regs[1:] == [3, 0xBEE5]
    assert await host.read_words(0x0E, 0x40, 8) == PROG, "the program of a stopped machine can be read"
    await host.debug(0, STEP)                                # the PULL has no data
    await host.cycles(50)
    w = st(await dbg())
    assert (w[0], w[2], w[4]) == (2, 1, 3), "stepping, waiting"
    await host.push(0, 0x7777)
    await host.push(0, 0x8888)
    await host.cycles(10)
    assert st(await dbg()) == (1, 3, 0, 1, 4)
    regs = await host.read_words(0x0F, 0, 7)
    assert regs[4] == 0x7777 and regs[6] >> 8 == 1, "exactly one word taken"
    await host.debug(0, STEP)
    await host.debug(0, STEP)                                # MOV, PUSH
    assert st(await dbg())[4] == 6 and (await host.read_words(0x0F, 0, 7))[6] == 0x0101
    assert int(dut.uo_out.value) & 1 == 0
    assert await host.read(0) == 0 and await host.events() == 0x4000, "the received word stays for the debugger"
    await host.debug(0, STEP)                                # SET with a delay
    await host.cycles(8)
    assert st(await dbg()) == (1, 3, 0, 1, 7) and int(dut.uo_out.value) & 1 == 1
    await host.debug(0, CONTINUE)                            # round the loop: the breakpoint works again
    await host.cycles(30)
    assert st(await dbg()) == (1, 2, 0, 1, 3)
    await host.debug(0, CONTINUE)                            # and is ignored once
    await host.cycles(30)
    assert st(await dbg()) == (1, 2, 0, 1, 3) and (await host.read_words(0x0F, 0, 7))[6] == 0x0002
    await host.cfg(BREAK, 0)
    await host.debug(0, CONTINUE)
    await host.cycles(30)
    assert st(await dbg())[0] == 0
    assert await host.read_fast(0) == [0xBEE5] * 2
    await host.debug(0, HALT)                                # it is waiting inside the PULL: stops after that
    await host.cycles(20)
    assert st(await dbg())[0] == 0
    await host.push(0, 1)
    await host.cycles(10)
    assert st(await dbg()) == (1, 1, 0, 1, 4)
    # step over the two words of an LDI, and step into an error
    await host.run(0)
    await host.xfer([0x09, 0xE3])
    await host.program(0, [*ldi("x", 0x1234), error(9), jmp(0)])
    await host.debug(0, HALT)
    await host.run(1)
    assert st(await dbg()) == (1, 1, 0, 1, 0)
    await host.debug(0, STEP)
    assert st(await dbg()) == (1, 3, 0, 1, 2) and (await host.read_words(0x0F, 0, 2))[1] == 0x1234
    await host.debug(0, STEP)
    w = await dbg()
    assert w >> 10 & 1 and (await host.xfer([0x08, 0, 0, 0]))[2:] == [0xC9, 2]


@cocotb.test()
async def test_step_equals_running(dut):
    """A program run in single steps ends with the same registers, queue and pins as the same program run freely."""
    prog = [set_("x", 5), pull(), out("pins", 3), in_("osr", 7), jmp(2, "x--", d=2), push(), mov("y", "isr", "~"), irq(1),
            in_("y", 9), jmp(9)]
    res = []
    for step in (False, True):
        host = V3Host(dut)
        await host.fresh()
        await host.program(1, prog, (SET_PINS, pin_bases(out_base=9)), (SET_CLKDIV, 3))
        await host.write_fast(1, [0xA5C3])
        if step:
            await host.debug(1, HALT)
        await host.run(2)
        if step:
            for _ in range(5 + 3 * 5 + 4):
                await host.debug(1, STEP)
            await host.debug(1, CONTINUE)
        await host.cycles(400)
        res.append((await host.read_words(0x0F, 1, 8), int(dut.uo_out.value) & 0x7F, await host.status(), await host.read_fast(1)))
    assert res[0] == res[1], res


@cocotb.test()
async def test_freeze_mode(dut):
    """The other state machine stands still while one is stopped, and goes on as if nothing had happened."""
    host = V3Host(dut)
    await host.fresh()
    await host.program(0, [set_("x", 0), jmp(1)])
    await host.program(1, [jmp(0, "x--")])                   # X counts down once per clock
    for freeze in (0, 1):
        await host.cfg(DEBUG, freeze)
        await host.debug(0, HALT)
        await host.run(3)
        a = (await host.read_words(0x0F, 1, 2))[1]
        await host.cycles(100)
        b = (await host.read_words(0x0F, 1, 2))[1]
        assert (a == b) == bool(freeze)
        host.set_ui(3, 1 - freeze)
        await host.cycles(5)
        assert await host.get(0x8010) >> 8 & 1, "the outside world moved meanwhile"
        await host.debug(0, CONTINUE)
        await host.cycles(5)
        assert (await host.read_words(0x0F, 1, 2))[1] != b
        await host.run(0)
        await host.xfer([0x09, 3])
    t0 = await host.get(0x8007)
    hi = await host.get(0x8008)
    t1 = await host.get(0x8007)
    assert 0 < t1 - t0 < 2000 and hi == 0
