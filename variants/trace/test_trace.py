# SPDX-License-Identifier: Apache-2.0
"""Trial 16: the ring against a Python list of everything that was sampled. Triggers early, late, at the wrap, never; abort; re-arm."""

import random

import cocotb
from cocotb.clock import Clock
from cocotb.triggers import FallingEdge

N = 64


@cocotb.test()
async def test_trace(dut):
    cocotb.start_soon(Clock(dut.clk, 20, unit="ns").start())
    for s in ("sample", "now", "arm", "abort", "mask", "value", "edge_mode", "pre", "post", "div", "raddr"):
        getattr(dut, s).value = 0
    dut.rst_n.value = 0
    await FallingEdge(dut.clk)
    dut.rst_n.value = 1
    r = random.Random(1)
    now = 0

    async def clock():
        nonlocal now
        dut.now.value = now
        await FallingEdge(dut.clk)
        now += 1
    kinds = set()
    for case in range(400):
        post = r.choice((0, 1, 5, 31, 40, 62))
        pre = r.randrange(0, N - post)
        div = r.choice((0, 1, 1, 2, 5))
        edge = r.randrange(2)
        when = r.choice((0, 1, 3, 30, 62, 63, 64, 65, 127, 128, 200))
        dut.pre.value, dut.post.value, dut.div.value, dut.edge_mode.value = pre, post, div, edge
        dut.mask.value, dut.value.value = 0x8001, 0x8000
        dut.arm.value = 1
        dut.sample.value = 0
        await clock()
        dut.arm.value = 0
        seen, fired, t_hit, was, k = [], None, None, True, 0
        never = r.random() < 0.05
        for _ in range((when + post + 20) * max(1, div)):
            n = len(seen)
            lvl = 0x8000 if (n >= when and not never and (n - when) % 7 < 4) else r.choice((0, 0x8001, 1))
            s = lvl | r.randrange(0x4000) << 1
            dut.sample.value = s
            if fired is not None and len(seen) == fired + post + 1:
                break
            tick = k == max(1, div) - 1
            k = 0 if tick else k + 1
            if tick:
                match = s & 0x8001 == 0x8000
                if fired is None and match and not (edge and was):
                    fired, t_hit = len(seen), now
                was = match
                seen.append(s)
            assert int(dut.rdata.value) == 0, "no reading while it runs"
            await clock()
        if fired is None:
            assert int(dut.running.value) == 1 and int(dut.hit.value) == 0
            dut.abort.value = 1
            await clock()
            dut.abort.value = 0
            assert int(dut.running.value) == 0 and int(dut.frozen.value) == 0
            kinds.add("never")
            continue
        assert int(dut.frozen.value) == 1, (case, when, post)
        have = seen[-N:]
        assert int(dut.count.value) == len(have) and int(dut.t_hit.value) == t_hit
        b = int(dut.n_before.value)
        assert b == fired - (len(seen) - len(have)), (case, b, fired, len(seen))
        assert int(dut.cut.value) == (b < pre)
        for i in range(N):
            dut.raddr.value = i
            await clock()
            assert int(dut.rdata.value) == (have[i] if i < len(have) else 0), (case, i)
        kinds.add("cut" if b < pre else "wrapped" if len(seen) > N else "whole")
    assert kinds == {"never", "cut", "wrapped", "whole"}, kinds
