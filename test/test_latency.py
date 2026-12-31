# SPDX-FileCopyrightText: © 2026 Siddhartha
# SPDX-License-Identifier: Apache-2.0
"""The table of delays in docs/architecture.md, measured at the pins of the whole chip.

A delay is counted in rising clock edges: 1 = the output changes at the first rising edge after the input changed. The input changes in the
middle of a clock here. A real input can change at any time, so the real delay is between (n - 1) and n clocks, plus the pads.
"""

import random

import cocotb
from cocotb.triggers import FallingEdge

from test_images import CHIP, compile_text, do, loader, pack
from v3host import V3Host

HEAD = f"target {CHIP}\npin A 8 out\npin B 9 out\npin I 15 in\n"

GUARD = "edge e I both\nguard 1 event=e.level\nguard 2 event=e.level level=0\n"
ANSWER = "program sm0 set=A\nset pins 1 guard=1\nset pins 0 guard=2\n.end\n"

# path from input I to output A: rising edges, description. docs/architecture.md quotes these numbers
REACTION = {
    "program with wait": (4, "program sm0 set=A\nl: wait 0 gpio I\nset pins 0\nwait 1 gpio I\nset pins 1\njmp l\n.end\n"),
    "guard": (3, GUARD + ANSWER),
    "guard behind a filter of 4": (7, "filter I 4\n" + GUARD + ANSWER),
    "edge, timer": (4, "edge e I rise\ntimer t single time=30clk clk=A trigger=e\n"),
    "edge, logic table, timer": (5, "edge e I rise\nlut q i0=e i1=zero i2=zero i3=zero truth=0xAAAA\n"
                                    "timer t single time=30clk clk=A trigger=q\n"),
}

async def begin(dut, body):
    host = V3Host(dut)
    await host.reset()
    dut.uio_in.value = 0
    host.set_ui(3, 0)
    text = HEAD + body
    await do(host, loader.bring_up(pack(compile_text(text), text, "latency")))
    await host.cycles(40)
    return host


def pin(dut, n):
    return int(dut.uo_out.value) >> (n - 8) & 1


async def rising_edges(dut, host, level=1, out=8, limit=60):
    """Changes input I in the middle of a clock and counts the rising edges until pin `out` has changed."""
    was = pin(dut, out)
    host.set_ui(3, level)
    for n in range(1, limit):
        await FallingEdge(dut.clk)
        if pin(dut, out) != was:
            return n
    raise AssertionError("no reaction")


async def reaction(dut, body, repeats=12):
    host, rng, got = await begin(dut, body), random.Random(5), set()
    for _ in range(repeats):
        got.add(await rising_edges(dut, host, 1))
        await host.cycles(rng.randrange(20, 60))
        host.set_ui(3, 0)
        await host.cycles(rng.randrange(60, 99))
    dut._log.info(f"rising edges: {sorted(got)}")
    return sorted(got)


@cocotb.test()
async def test_reaction(dut):
    """From a change of an input to the answer on an output, on five paths. The same number every time."""
    got = {name: await reaction(dut, body) for name, (_, body) in REACTION.items()}
    assert got == {name: [want] for name, (want, _) in REACTION.items()}


async def periods(dut, body, n=6):
    """Clocks between the rising edges of output A."""
    await begin(dut, "pin C 10 out\n" + body)
    at, was = [], pin(dut, 8)
    for i in range(400):
        await FallingEdge(dut.clk)
        now = pin(dut, 8)
        if now and not was:
            at.append(i)
        was = now
        if len(at) > n:
            break
    return sorted({b - a for a, b in zip(at, at[1:])})


@cocotb.test()
async def test_jump_cost(dut):
    """The wrap costs nothing, a taken jump without a delay one clock more, and nothing if it has a delay or if a tick is two clocks."""
    pair = "set pins 1\nset pins 0\n"
    got = {name: await periods(dut, body) for name, body in {
        "wrap": f"program sm0 set=A\n{pair}.end\n",
        "jump": f"program sm0 set=A\nl: {pair}jmp l\n.end\n",
        "jump [1]": f"program sm0 set=A\nl: {pair}jmp l [1]\n.end\n",
        "jump, tick of 2 clocks": f"program sm0 set=A clkdiv=2\nl: {pair}jmp l\n.end\n"}.items()}
    assert got == {"wrap": [2], "jump": [4], "jump [1]": [4], "jump, tick of 2 clocks": [6]}


@cocotb.test()
async def test_route(dut):
    """SM0 moves pin A and pushes a word in the next clock. The route takes it to SM1, which answers on pin B."""
    host = await begin(dut, "edge e I both\nguard 1 event=e.level\nguard 2 event=e.level level=0\nroute rx0 -> tx1\nloss detected\n"
                            "program sm0 set=A\nset pins 1 guard=1\npush\nset pins 0 guard=2\n.end\n"
                            "program sm1 set=B\npull\nset pins 1 [9]\nset pins 0\n.end\n")
    got = set()
    for _ in range(5):
        host.set_ui(3, 1)
        when = {}
        for i in range(60):
            await FallingEdge(dut.clk)
            for p in (8, 9):
                if pin(dut, p):
                    when.setdefault(p, i)
        got.add(when[9] - when[8])
        host.set_ui(3, 0)
        await host.cycles(40)
    dut._log.info(f"A to B: {got}")
    assert got == {4}
