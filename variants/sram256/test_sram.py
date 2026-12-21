# SPDX-License-Identifier: Apache-2.0
"""Trial 12: 256 words. Pages, page borders, wrap at 255, absolute jumps, debugging at 255, reading one machine while the other runs."""

import random

import cocotb

from pio_asm import jmp, set_, mov, push, wrap, ctrl, ldi, error, pin_bases, SET_WRAP, SET_CTRL, SET_PC, SET_ERR, SET_PINS
from v3host import V3Host, Recorder, edges, HALT, STEP, CONTINUE, BREAK

WIDE = 1 << 11


def far(addr):
    """JMP ABS: two words."""
    return [0xC0E4, addr]


async def load(host, sm, at, words):
    """Through the page register, 31 words at a time."""
    bank = 0x80 if sm else 0x40
    while words:
        n = min(31, 64 - at % 64, len(words))
        await host.xfer([0x17, at >> 6])
        await host.load_fast(bank | at & 63, words[:n])
        got = await host.read_words(0x0E, bank | at & 63, n)
        assert got == words[:n], (at, got[:3], words[:3])
        at, words = at + n, words[n:]
    await host.xfer([0x17, 0])


@cocotb.test()
async def test_pages(dut):
    host = V3Host(dut)
    await host.fresh()
    r = random.Random(1)
    a, b = [[r.randrange(0x10000) for _ in range(256)] for _ in (0, 1)]
    await load(host, 0, 0, a)
    await load(host, 1, 0, b)
    for p in range(4):
        await host.xfer([0x17, p])
        assert await host.read_words(0x0E, 0x40, 31) == a[64 * p:64 * p + 31]
        assert await host.read_words(0x0E, 0x80 | 33, 31) == b[64 * p + 33:64 * p + 64]
    await host.xfer([0x09, 0xE3])
    assert await host.read_words(0x0E, 0x40, 2) == a[:2], "page 0 after the full reset"


@cocotb.test()
async def test_whole_memory(dut):
    """X counts every instruction of a program that fills all 256 words and wraps. Its period is exactly 256 clocks."""
    host = V3Host(dut)
    await host.fresh()
    await load(host, 0, 0, [set_("pins", 1), set_("pins", 0)] + [mov("y", "y")] * 254)
    for sel, v in ((SET_WRAP, 0x00FF), (SET_CTRL, WIDE | 16 << 4), (SET_PINS, pin_bases(set_base=8)), (SET_PC, 0)):
        await host.setting(0, sel, v)
    rec = Recorder(dut)
    await host.run(1)
    await load(host, 1, 100, list(range(40)))                # the other memory is written and read meanwhile
    await host.cycles(1100)
    ups = [t for t, v in edges(rec.pin(8)) if v]
    assert len(ups) > 4 and {y - x for x, y in zip(ups, ups[1:])} == {256}, ups


@cocotb.test()
async def test_branches(dut):
    """63 to 64 and back, JMP inside a page, JMP ABS with its exact time (2 ticks), error address in page 3, breakpoint at 255."""
    host = V3Host(dut)
    await host.fresh()
    mem = [error(31)] * 256

    def put(at, *w):
        mem[at:at + len(w)] = w
    put(0, set_("x", 0), *far(62))
    put(62, set_("x", 1), set_("y", 5), set_("pins", 1), jmp(4))     # runs over the border 63/64; JMP 4 = address 68
    put(68, set_("pins", 0), *far(254))
    put(254, mov("isr", "y"), push())                        # 255, then wrap to 200
    put(200, 0xC081)                                         # ERROR 1 -> not an error address case: stops
    mem[200] = 0xC0C1                                        # CRC CHECK with a wrong CRC: raises error 2
    put(210, set_("x", 7), jmp(19))                          # page 3: 192 + 19 = 211
    await load(host, 0, 0, mem)
    for sel, v in ((SET_WRAP, 200 << 8 | 255), (SET_CTRL, WIDE | 16 << 4 | 1 << 3), (SET_ERR, 210), (14, 0x1234),
                   (SET_PINS, pin_bases(set_base=8)), (SET_PC, 0)):
        await host.setting(0, sel, v)
    await host.cfg(BREAK, 0x8000 | 255)
    rec = Recorder(dut)
    await host.run(1)
    await host.cycles(40)
    w = await host.get(0x8010)
    assert w >> 14 == 1 and w & 255 == 255, hex(w)
    e = edges(rec.pin(8))
    assert e[1][0] - e[0][0] == 2, "SET at 64, JMP at 65, SET at 68: no bubble"
    assert (await host.read_words(0x0F, 0, 11))[10] == 255
    await host.debug(0, STEP)                                # PUSH at 255, then the wrap
    assert await host.get(0x8010) & 255 == 200
    await host.debug(0, CONTINUE)
    await host.cycles(20)
    regs = await host.read_words(0x0F, 0, 11)
    assert regs[1] == 7 and regs[10] == 211 and regs[0] >> 6 & 31 == 2, "error 2 went to its handler in page 3"
    await host.cfg(0x502, 2)
    assert await host.read_fast(0) == [5]


@cocotb.test()
async def test_old_images_stay_in_page_0(dut):
    """Without wide mode the PC goes from 63 to 0, as in the chip with 64 words."""
    host = V3Host(dut)
    await host.fresh()
    await load(host, 0, 0, [set_("pins", 1), set_("pins", 0)] + [mov("y", "y")] * 62 + [set_("pins", 1)] * 192)
    for sel, v in ((SET_WRAP, wrap(5, 4)), (SET_PINS, pin_bases(set_base=8)), (SET_PC, 40)):
        await host.setting(0, sel, v)
    rec = Recorder(dut)
    await host.run(1)
    await host.cycles(300)
    ups = [t for t, v in edges(rec.pin(8)) if v]
    assert len(ups) >= 4 and {y - x for x, y in zip(ups, ups[1:])} == {64}, "0 to 4, wrap to 5, up to 63, then 0 again: never page 1"
