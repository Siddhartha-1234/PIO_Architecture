# SPDX-FileCopyrightText: © 2026 Siddhartha
# SPDX-License-Identifier: Apache-2.0
"""SRAM program memory: the guard against random power-up content.

The SRAM is not cleared by a reset and holds random values after power-up. A state machine whose memory was not written
since the reset must execute nothing, even when the host starts it. The first write to its memory releases it.
In gate-level simulation the SRAM model starts as X: without the guard the X reaches the pins and the status word.
"""

import os

import cocotb
from cocotb.triggers import RisingEdge

from test_v21 import FastHost
from pio_asm import set_, jmp, mov, wrap, pin_bases, SET_PINS, SET_WRAP, SET_CLKDIV

GL = os.environ.get("GATES") == "yes"


def known(v):
    return v.is_resolvable


@cocotb.test()
async def test_unloaded_machine_waits(dut):
    """Started without a program: no instruction runs, the pins stay off and known. After a load it runs."""
    host = FastHost(dut)
    await host.reset()

    ticks = [0, 0]                                       # executed instructions per machine (RTL only: names are gone in GL)

    async def count(sm):
        u = dut.user_project.g_sm[sm].u_sm
        while True:
            await RisingEdge(dut.clk)
            if known(u.tick_ok.value) and int(u.tick_ok.value):
                ticks[sm] += 1

    if not GL:
        for sm in (0, 1):
            cocotb.start_soon(count(sm))

    await host.run(3)                                    # both started, nothing written since the reset
    for _ in range(50):
        await host.cycles(4)
        for name in ("uio_oe", "uio_out", "uo_out"):
            assert known(getattr(dut, name).value), f"{name} is unknown: the random program reached the pins"
        assert int(dut.uio_oe.value) == 0 and int(dut.uio_out.value) == 0, "an unloaded machine drives a pin"
    for sm in (0, 1):
        w = (await host.read_words(0x0F, sm, 1))[0]
        assert w & 63 == 0, f"SM{sm}: PC {w & 63}, the unloaded machine moved"
    assert ticks == [0, 0], f"executed instructions without a program: {ticks}"

    # the first write releases machine 0; machine 1 stays unloaded
    await host.run(0)
    await host.load_fast(0x40, [set_("pins", 1), set_("pindirs", 1), jmp(2)])
    await host.setting(0, SET_PINS, pin_bases(set_base=0))
    await host.run(3)
    await host.cycles(8)
    assert int(dut.uio_oe.value) & 1 == 1 and int(dut.uio_out.value) & 1 == 1, "the loaded machine does not run"
    w = (await host.read_words(0x0F, 1, 1))[0]
    assert w & 63 == 0, f"SM1: PC {w & 63}, the unloaded machine moved"
    if not GL:
        assert ticks[0] > 0 and ticks[1] == 0, f"executed instructions: {ticks}"


@cocotb.test()
async def test_cost_of_a_jump(dut):
    """At full speed the next address and the wrap cost nothing, a taken jump one clock. A delay on the jump or a slower tick hides it."""
    host = FastHost(dut)
    await host.reset()
    blink = [set_("pins", 1), set_("pins", 0)]
    for name, prog, top, div, period in (
            ("wrap", blink, 1, 1, 2),
            ("wrap over four words", blink + [mov("x", "x")] * 2, 3, 1, 4),
            ("jump", blink + [jmp(0)], 31, 1, 4),
            ("jump with delay 1", blink + [jmp(0, d=1)], 31, 1, 4),
            ("jump with delay 5", blink + [jmp(0, d=5)], 31, 1, 8),
            ("jump not taken", blink + [jmp(9, "!x"), mov("y", "y")], 3, 1, 4),
            ("jump to the next address", blink + [jmp(3), mov("y", "y")], 3, 1, 5),
            ("jump at half speed", blink + [jmp(0)], 31, 2, 6),
            ("computed jump", blink + [mov("pc", "null")], 31, 1, 4)):
        await host.run(0)
        await host.reset_sm(1, settings=True, pins=True)
        await host.load_fast(0x40, prog)
        for sel, v in ((SET_PINS, pin_bases(set_base=8)), (SET_WRAP, wrap(0, top)), (SET_CLKDIV, div)):
            await host.setting(0, sel, v)
        if "not taken" in name:                              # X = 1, so !X is false
            await host.load_fast(0x40 | 40, [set_("x", 1), jmp(0)])
            await host.setting(0, 4, 40)
        await host.run(1)
        await host.cycles(12)
        seen = []
        for _ in range(10 * period):
            await host.cycles(1)
            seen.append(int(dut.uo_out.value) & 1)
        up = [i for i in range(1, len(seen)) if seen[i] and not seen[i - 1]]
        assert {b - a for a, b in zip(up, up[1:])} == {period}, f"{name}: {seen}, expected one pulse every {period} clocks"
