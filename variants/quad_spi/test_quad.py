# SPDX-License-Identifier: Apache-2.0
"""Trial 15 A on the whole chip: command 1C, four wires. Order, refusal, cut frames, the lease of pins 5 to 7, and the gain."""

import random

import cocotb

import test as base
from pio_asm import mov, pull, push, set_, jmp, pin_bases, execctrl, SET_PINS, SET_EXECCTRL, SET_CLKDIV
from v3host import V3Host, COMMIT, OK

ECHO = [pull(), mov("isr", "osr"), push()]


async def quad(host, sm, words, half=4, cut=None):
    """Returns the 4-bit answer to each word. cut: stop after so many clocks of the four-wire part."""
    dut = host.dut
    host.set_ui(base.CS, 0)
    await host.cycles(half)
    for byte in (0x1C, sm):
        for i in range(7, -1, -1):
            host.set_ui(base.MOSI, byte >> i & 1)
            await host.cycles(half)
            host.set_ui(base.SCK, 1)
            await host.cycles(half)
            host.set_ui(base.SCK, 0)
    ans, n, leased = [], 0, None
    for w in words:
        a = 0
        for k in (12, 8, 4, 0):
            if n == cut:
                break
            v = w >> k & 15
            dut.uio_in.value = (v >> 1) << 5
            host.set_ui(base.MOSI, v & 1)
            await host.cycles(half)
            a = a << 1 | int(dut.uo_out.value) >> 7
            host.set_ui(base.SCK, 1)
            await host.cycles(half)
            host.set_ui(base.SCK, 0)
            n += 1
            leased = int(dut.uio_oe.value)
        else:
            ans.append(a)
            continue
        break
    await host.cycles(half)
    host.set_ui(base.CS, 1)
    await host.cycles(half + 4)
    return ans, leased


@cocotb.test()
async def test_four_wires(dut):
    host = V3Host(dut)
    await host.fresh()
    r = random.Random(1)
    words = [r.randrange(0x10000) for _ in range(11)]
    ans, _ = await quad(host, 0, words)
    assert ans == [8, 7, 6, 5, 4, 3, 2, 1, 0, 0, 0], ans
    await host.program(0, ECHO)
    await host.run(1)
    assert await host.read_fast(0) == words[:8]
    sent, back = [], []
    for _ in range(12):                                      # a stream in both directions
        part = [r.randrange(0x10000) for _ in range(r.randrange(1, 12))]
        ans, _ = await quad(host, 0, part)
        ok = [w for w, a in zip(part, ans) if a]
        assert all(ans[:len(ok)]) and not any(ans[len(ok):])
        sent += ok
        back += await host.read_fast(0)
    assert back == sent and len(sent) > 50
    for cut in range(1, 13):                                 # partial words never arrive
        part = [r.randrange(0x10000) for _ in range(3)]
        await quad(host, 0, part, cut=cut)
        assert await host.read_fast(0) == part[:cut // 4], cut
    # the lease: SM1 drives pins 4 to 7; while the four wires are in use the chip lets go of 5 to 7, then drives again
    await host.program(1, [set_("pindirs", 31), set_("pins", 31), jmp(2)], (SET_PINS, pin_bases(set_base=4)), (SET_EXECCTRL, execctrl(set_count=4)))
    await host.run(3)
    await host.cycles(10)
    assert int(dut.uio_oe.value) == 0xF0
    ans, leased = await quad(host, 0, [0x1234])
    assert leased == 0x10 and int(dut.uio_oe.value) == 0xF0 and await host.read_fast(0) == [0x1234]
    # a V3 image that owns one of the pins is stronger
    await host.run(0)
    await host.xfer([0x09, 0xE3])
    await host.cfg(0, 1)
    await host.timer(0, clk=9, sel=6)
    assert await host.ctl(COMMIT) == OK
    ans, leased = await quad(host, 0, [1, 2])
    assert ans == [0, 0] and leased == 0x40 and await host.events() == 0x4000
    assert (await host.read_words(0x0F, 0, 7))[6] == 0
    assert (await host.xfer([0x0A, 0]))[1] == 0x30, "the normal commands still work"


@cocotb.test()
async def test_goodput(dut):
    """Time for 8 words at the same SCK, with everything around them."""
    host = V3Host(dut)
    from cocotb.utils import get_sim_time
    res = {}
    for name in ("0C", "1C"):
        await host.fresh()
        t = get_sim_time("ns")
        if name == "0C":
            await host.write_fast(0, range(8))
        else:
            await quad(host, 0, range(8))
        res[name] = get_sim_time("ns") - t
        assert (await host.read_words(0x0F, 0, 7))[6] >> 8 == 8
    dut._log.info(f"8 words: one wire {res['0C']:.0f} ns, four wires {res['1C']:.0f} ns, {res['0C'] / res['1C']:.2f} times faster")
    print(f"Error: (not an error) goodput {res['0C']:.0f} ns -> {res['1C']:.0f} ns, x{res['0C'] / res['1C']:.2f}")
    assert res["1C"] * 2 < res["0C"]
