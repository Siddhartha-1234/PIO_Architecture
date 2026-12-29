# SPDX-FileCopyrightText: © 2026 Siddhartha
# SPDX-License-Identifier: Apache-2.0
"""From source text to pins: v3c compiles, runtime/loader.py loads through SPI, a peer in Python checks the wires.

Also: spec/abi.yaml against the chip, and what the loader does when something is wrong.
"""

import os
import random
import sys

import cocotb
from cocotb.triggers import FallingEdge

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.environ.get("V3_ROOT", os.path.join(HERE, ".."))
sys.path[:0] = [os.path.join(ROOT, "tools"), os.path.join(ROOT, "runtime")]
import loader                                                # noqa: E402
from v3c.__main__ import build                               # noqa: E402
from v3c.pack import pack                                    # noqa: E402
from v3c.allocate import compile_text                        # noqa: E402
from v3host import V3Host, Recorder, edges                   # noqa: E402
from test_v3_fabric import Peer, uart_send                   # noqa: E402
from test import CLOCK_HZ                                     # noqa: E402


CHIP = {48000000: "v3_compact", 60000000: "v31_eth60"}[CLOCK_HZ]


def clk(us):
    return round(us * CLOCK_HZ / 1e6)


def example(name, defs=None, chip=CHIP):
    return build(os.path.join(ROOT, "examples", name + ".v3"), chip, defs)


def do(host, gen):
    async def xfer(frame):
        assert len(frame) <= 64, "too long for the ESP32"
        return await host.xfer(frame)
    return loader.run_async(gen, xfer)


@cocotb.test()
async def test_abi_file(dut):
    """Every register of spec/abi.yaml exists in the chip with exactly these bits, and the capability words are as in the target file."""
    host = V3Host(dut)
    await host.fresh()
    for r in loader.ABI["registers"]:
        for v in (0xFFFF, 0x5555):
            await host.cfg(r["addr"], v)
            got = await host.get(r["addr"])
            assert got == v & r["mask"], f"{r['name']}: wrote {v:04x}, reads {got:04x}, mask {r['mask']:04x}"
        await host.cfg(r["addr"], 0)
    await do(host, loader.probe(example("spi_a5")))
    assert await host.cap(loader.ABI["capability"].index("features_lo")) == 0x03FF


@cocotb.test()
async def test_image_spi(dut):
    """Build A from its source, then another rate, bit order and mode by changing only the text."""
    host = V3Host(dut)
    await host.reset()
    text = open(os.path.join(ROOT, "examples", "spi_a5.v3"), encoding="utf-8").read()
    for change, mode, lsb, half in (((), 0, 0, clk(0.5)), ((("rate=1MHz", "rate=4MHz mode=3 order=lsb"),), 3, 1, CLOCK_HZ // 8000000)):      # 60 MHz: 7 and 8 clocks in turn
        t = text
        for a, b in change:
            t = t.replace(a, b)
        img = pack(compile_text(t, CHIP), t, "spi")
        await do(host, loader.probe(img))
        await do(host, loader.quiesce(0x30))
        await do(host, loader.load(img))
        await do(host, loader.configure(img))
        await host.cycles(5)
        peer = Peer(dut, host, mode >> 1, mode & 1, [0x3C], lsb=lsb)
        await do(host, loader.prepare(img, {1: [0xA5, 0x71]}))
        rec = Recorder(dut)
        await do(host, loader.start(img))
        await host.cycles(clk(25))
        assert peer.words() == [0xA5, 0x71] and await do(host, loader.read(1)) == [0x3C, 0x3C]
        sck = edges(rec.pin(9))
        gaps = [b[0] - a[0] for a, b in zip(sck, sck[1:])]
        assert min(gaps) == half
        if CLOCK_HZ % 8000000 and half < 10:                 # the timer fraction: 7.5 clocks are 7 and 8, never anything else inside a byte
            inside = [g for g in gaps if g < 3 * half]
            assert set(inside) == {half, half + 1} and abs(sum(inside) / len(inside) - CLOCK_HZ / 8e6) < 0.1, gaps
        s = await do(host, loader.finish(img))
        assert s["state"] == 0 and s["events"] == 0
        peer.task.cancel()
        rec.on = False


@cocotb.test()
async def test_image_bridge(dut):
    """Build B from its source: 115200 baud in, SPI out, no host transaction in between."""
    host = V3Host(dut)
    await host.reset()
    host.set_ui(3, 1)
    img = example("uart_to_spi")
    await do(host, loader.bring_up(img))
    peer = Peer(dut, host, 0, 0, [])
    data, BIT = [0x41, 0xA5, 0x00, 0xFF], clk(1e6 / 115200)
    await uart_send(host, data, BIT)
    await uart_send(host, [0x33], BIT, stop=0, gap=clk(19))      # framing error: not passed on
    await uart_send(host, [0x7E], BIT)
    await host.cycles(clk(15))
    assert peer.words() == data + [0x7E], [hex(v) for v in peer.words()]
    s = await do(host, loader.finish(img))
    assert s["moves_lo"] == 5 and s["error0"] >> 8 & 0x1F == 7


@cocotb.test()
async def test_image_uart_loop(dut):
    """The UART without a program, its output wired to its input."""
    host = V3Host(dut)
    await host.reset()
    host.set_ui(3, 1)
    img = example("uart_loop")
    r = random.Random(1)
    data = [r.randrange(256) for _ in range(8)]
    await do(host, loader.bring_up(img))

    async def wire():
        while True:
            await FallingEdge(dut.clk)
            host.set_ui(3, int(dut.uo_out.value) & 1)
    task = cocotb.start_soon(wire())
    await host.cycles(10)
    assert await do(host, loader.push(0, [v << 1 | 0x200 for v in data])) == 8
    await host.cycles(8 * clk(10.4))
    got = await do(host, loader.read(0))
    task.cancel()
    assert [v >> 1 & 0xFF for v in got] == data and all(v & 0x201 == 0x200 for v in got)


@cocotb.test()
async def test_image_sensor(dut):
    """A sample every 10 us from a sensor model, exact start times, the alarm on the top bit, attention at 4 words."""
    host = V3Host(dut)
    await host.reset()
    img = example("sensor_poll")
    samples = [0x1234, 0x7FFF, 0x0001, 0x8001, 0x5555, 0xAAAA]
    await do(host, loader.probe(img))
    await do(host, loader.quiesce(0x30))
    await do(host, loader.load(img))
    await do(host, loader.configure(img))
    await host.cycles(4)
    k = [0]

    class Sensor(Peer):
        def _out(self, i):
            if i == 0:
                self.answer = [samples[k[0] % len(samples)]]
                k[0] += 1
            super()._out(i)
    Sensor(dut, host, 0, 0, [0], width=16)
    rec = Recorder(dut)
    await do(host, loader.prepare(img, None))
    await do(host, loader.start(img))
    t_irq = None
    for _ in range(clk(62)):
        await FallingEdge(dut.clk)
    falls = [t for t, v in edges(rec.pin(10)) if not v]
    assert len(falls) >= 6 and {b - a for a, b in zip(falls, falls[1:])} == {clk(10)}, falls
    assert rec.rows[-1][0] >> 7 == 1, "attention"
    assert (await host.status()) >> 4 & 1, "alarm"
    got = await do(host, loader.read(1))
    assert got[:6] == samples, [hex(v) for v in got]


@cocotb.test()
async def test_loader_refuses(dut):
    """Wrong chip, wrong profile, a damaged image: nothing starts, the message says where, and the chip stays usable."""
    host = V3Host(dut)
    await host.reset()
    img = example("spi_a5")

    async def fails(gen, step, part):
        try:
            await do(host, gen)
        except loader.LoadError as e:
            assert e.step == step and part in str(e), e
            return e
        raise AssertionError("accepted")
    await fails(loader.bring_up({**img, "v3": []} | {"version": 0x32}), "probe", "version 31")
    await fails(loader.bring_up({**img, "profile": 1}), "probe", "profile is 0002")
    assert await host.get(0x100) == 0, "nothing was written"
    regs = [[a, 9 if a == 0x202 else v] for a, v in img["v3"]]
    e = await fails(loader.bring_up({**img, "v3": regs}), "configure", "two owners")
    assert "0202" in str(e) and await host.get(0x8000) & 3 == 0 and int(dut.uio_oe.value) == 0
    b = example("uart_to_spi")
    await fails(loader.bring_up(b, {1: [5]}), "prepare", "TX1 belongs to the route")
    # an old image without V3 blocks runs on the new chip
    await do(host, loader.bring_up(example("spi_sideset", chip="v21")))
    assert await do(host, loader.push(0, [0x1234, 0x5678])) == 2
    await host.cycles(200)
    assert len(await do(host, loader.read(0))) == 2
    # and the right image still works after all this
    await do(host, loader.bring_up(img, {1: [0x5A]}))
    await host.cycles(clk(10.4))
    assert len(await do(host, loader.read(1))) == 1
