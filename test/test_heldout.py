# SPDX-FileCopyrightText: © 2026 Siddhartha
# SPDX-License-Identifier: Apache-2.0
"""The held-out peripheral: an SSI absolute encoder. Nobody planned it when the V3 blocks were fixed. No RTL was changed for it.

The encoder model is written from the usual SSI rules: position frozen by the first falling edge, one bit per rising edge, highest first,
Gray code, and a monoflop: only after 25 us without a clock edge the next reading starts with a new position.
"""

import cocotb
from cocotb.triggers import FallingEdge

from test import CLOCK_HZ
from test_images import do, example, loader
from v3host import V3Host, Recorder, edges

BITS, MONOFLOP = 13, 25 * 48                                 # clocks


class Encoder:
    def __init__(self, dut, host):
        self.dut, self.host, self.position, self.frozen, self.early = dut, host, 0, [], 0
        cocotb.start_soon(self.run())

    async def run(self):
        old, quiet, bits, delay = 1, MONOFLOP, None, []
        self.host.set_ui(3, 1)
        while not int(self.dut.uo_out.value) >> 1 & 1:        # the pin is low until the image is committed
            await FallingEdge(self.dut.clk)
        while True:
            await FallingEdge(self.dut.clk)
            clk = int(self.dut.uo_out.value) >> 1 & 1
            quiet += 1
            if clk != old:
                if not clk and bits is None:                 # first falling edge: freeze
                    self.frozen.append(self.position)
                    g = self.position ^ self.position >> 1
                    bits = [g >> k & 1 for k in range(BITS - 1, -1, -1)] + [0]
                elif clk and bits:                           # rising edge: next bit, 10 clocks (about 200 ns) later
                    delay.append([10, bits.pop(0)])
                quiet = 0
            old = clk
            for d in delay:
                d[0] -= 1
            while delay and delay[0][0] <= 0:
                self.host.set_ui(3, delay.pop(0)[1])
            if bits is not None and quiet == MONOFLOP:       # ready again
                bits = None
                self.host.set_ui(3, 1)


def gray(v):
    v ^= v >> 8
    v ^= v >> 4
    v ^= v >> 2
    return v ^ v >> 1


@cocotb.test()
async def test_ssi_encoder(dut):
    if CLOCK_HZ != 48000000:                                 # the compiler has only targets for 48 MHz (targets/)
        dut._log.warning("SKIPPED: no compiler target for this clock")
        return
    host = V3Host(dut)
    await host.reset()
    img = example("ssi_encoder")
    enc = Encoder(dut, host)
    await do(host, loader.bring_up(img))
    rec = Recorder(dut)
    got = []
    for i, pos in enumerate((0, 1, 0x1FFF, 0x1234, 0x0AAA)):
        enc.position = pos
        await host.cycles(4800 - 700)
        got += await do(host, loader.read(1))
        await host.cycles(700)
    assert len(got) >= 5 and all(w >> 13 == 1 for w in got), [hex(w) for w in got]       # the idle level comes first
    n = len(got)
    assert [gray(w & 0x1FFF) for w in got] == enc.frozen[:n], ([hex(gray(w & 0x1FFF)) for w in got], enc.frozen)
    assert {0x1FFF, 0x1234, 0x0AAA} <= set(enc.frozen[:n])
    clk = edges(rec.pin(9))
    falls = [t for t, v in clk if not v]
    first = [t for a, t in zip([-10**6, *falls], falls) if t - a > MONOFLOP][1:]       # (the recording began inside a burst)
    assert {b - a for a, b in zip(first, first[1:])} == {4800}, "one reading every 100 us, exactly"
    assert await host.events() == 0
    # what a missing encoder looks like: the line stays high, all ones
    s = await do(host, loader.finish(img))
    assert s["events"] == 0
