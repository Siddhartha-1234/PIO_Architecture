# SPDX-FileCopyrightText: © 2026 Siddhartha
# SPDX-License-Identifier: Apache-2.0
"""The two worked examples of docs/info.md, byte for byte as they are printed there."""

import os
import re
from pathlib import Path

import cocotb
from cocotb.triggers import FallingEdge

from v3host import V3Host

INFO = Path(os.environ.get("V3_ROOT", Path(__file__).resolve().parents[1])) / "docs" / "info.md"


def commands(number):
    """Every `01 23 ...` of an example, in order."""
    text = INFO.read_text(encoding="utf-8").split(f"### Example {number}:")[1]
    text = re.split(r"^##", text, flags=re.M)[0]
    return [bytes.fromhex(c) for c in re.findall(r"`((?:[0-9A-F]{2} )+[0-9A-F]{2})`", text)]


@cocotb.test()
async def test_uart_bytes(dut):
    host = V3Host(dut)
    await host.reset()
    cmds = commands(1)
    assert len(cmds) == 7, cmds
    for c in cmds[:-1]:
        await host.xfer(c)
    await host.cycles(200)                      # the first tick: the program sets the line to 1
    assert int(dut.uo_out.value) & 1, "the line is idle"
    sent = cocotb.start_soon(host.xfer(cmds[-1]))
    for _ in range(5000):
        await FallingEdge(dut.clk)
        if not int(dut.uo_out.value) & 1:
            break
    else:
        raise AssertionError("no start bit")
    bit, got = 8 * 65, []
    await host.cycles(bit // 2)
    for _ in range(10):
        got.append(int(dut.uo_out.value) & 1)
        await host.cycles(bit)
    await sent
    assert got == [0] + [ord("A") >> i & 1 for i in range(8)] + [1], got


@cocotb.test()
async def test_spi_bytes(dut):
    host = V3Host(dut)
    await host.reset()
    cmds = commands(2)
    seen, answer = [], 0x3C

    async def device():
        """Takes MOSI at the rising edge and changes MISO at the falling one."""
        old, times, t = 0, [], 0
        host.set_ui(3, answer >> 7)
        while len(seen) < 8:
            await FallingEdge(dut.clk)
            t += 1
            v = int(dut.uo_out.value)
            if v >> 1 & 1 and not old:
                assert not v >> 2 & 1, "select is low during the clock"
                seen.append(v & 1)
                times.append(t)
            if old and not v >> 1 & 1:
                host.set_ui(3, answer >> 7 - len(seen) & 1)
            old = v >> 1 & 1
        return [b - a for a, b in zip(times, times[1:])]

    task = cocotb.start_soon(device())
    for c in cmds[:-1]:
        await host.xfer(c)
    periods = await task
    await host.cycles(200)
    back = await host.xfer(cmds[-1])
    assert sum(b << 7 - i for i, b in enumerate(seen)) == 0xA5, seen
    assert set(periods) == {60}, f"1 MHz is 60 clocks, not {periods}"
    assert back[-1] == answer, back
