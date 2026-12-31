# SPDX-License-Identifier: Apache-2.0
"""spi_host and prog_mem of V3.1: new commands, cut frames, SCK phase, a debugger halt in every clock, old commands against V3."""

import os
import random

import cocotb
from cocotb.triggers import FallingEdge, ReadOnly, Timer

T = 20000                                       # one clock in ps
SEED = int(os.environ.get("SEED", 1))


class Host:
    def __init__(self, dut):
        self.d = dut
        self.hi = self.lo = 4 * T
        self.on_edge = None

    async def fresh(self):
        d = self.d
        d.rst_n.value = 0
        for s in ("rev", "tx_block", "rx_block", "halted", "sm_push", "sm_pop", "host_drv", "sck", "mosi"):
            getattr(d, s).value = 0
        d.cs_n.value = 1
        d.quad_free.value = 1
        await Timer(5 * T, "ps")
        d.rst_n.value = 1
        await Timer(5 * T, "ps")

    async def start(self, r=random):
        await Timer(r.randrange(1, T), "ps")     # any phase to the clock
        self.d.cs_n.value = 0

    async def stop(self):
        await Timer(self.lo, "ps")
        self.d.cs_n.value = 1
        self.d.host_drv.value = 0
        await Timer(8 * T, "ps")

    async def clock(self):
        """One SCK. Returns MISO and pins 7:5 as they are at the rising edge."""
        await Timer(self.lo, "ps")
        q = (int(self.d.qo.value) << 1 | int(self.d.n_miso.value), int(self.d.qoe.value))
        self.d.sck.value = 1
        await Timer(self.hi, "ps")
        self.d.sck.value = 0
        return q

    async def xfer(self, data, bits=None, r=random):
        """bits: stop after so many bits."""
        await self.start(r)
        out, n = [], 0
        for b in data:
            v = 0
            for i in range(7, -1, -1):
                if n == bits:
                    break
                self.d.mosi.value = b >> i & 1
                v = v << 1 | (await self.clock())[0] & 1
                n += 1
            out.append(v)
        await self.stop()
        return out

    async def head(self, cmd, sm):
        await self.start()
        a = 0
        for b in (cmd, sm):
            for i in range(7, -1, -1):
                self.d.mosi.value = b >> i & 1
                a = a << 1 | (await self.clock())[0] & 1
        assert a == (0xFF if int(self.d.quad_free.value) else 0), "are the pins lent?"
        return a

    async def quad_write(self, sm, words, cut=None):
        self.d.host_drv.value = 1 if await self.head(0x1C, sm) else 0
        ans, n = [], 0
        for w in words:
            a = 0
            for k in (12, 8, 4, 0):
                if n == cut:
                    break
                v = w >> k & 15
                self.d.mosi.value = v & 1
                self.d.host_q.value = v >> 1
                a = a << 1 | (await self.clock())[0] & 1
                n += 1
            else:
                ans.append(a)
                continue
            break
        await self.stop()
        return ans

    async def quad_read(self, sm, blocks=1, cut=None, words=None):
        """{n, n words} blocks times. Stops after cut SCKs, or after so many words."""
        await self.head(0x1D, sm)
        got, n, counts = [], 0, []
        async def nib():
            nonlocal n
            if n == cut:
                raise StopIteration_
            n += 1
            q, oe = await self.clock()
            assert oe or not int(self.d.quad_free.value)
            return q
        try:
            for _ in range(blocks):
                c = await nib()
                counts.append(c)
                for _ in range(c):
                    w = 0
                    for _ in range(4):
                        w = w << 4 | await nib()
                    got.append(w)
                    if len(got) == words:
                        raise StopIteration_
        except StopIteration_:
            pass
        await self.stop()
        assert not int(self.d.qoe.value)
        return got, counts


class StopIteration_(Exception):
    pass


async def push(d, sm, w):
    await FallingEdge(d.clk)
    d.sm_din.value = w
    d.sm_push.value = 1 << sm
    await FallingEdge(d.clk)
    d.sm_push.value = 0


async def drain_tx(d, sm):
    out = []
    await FallingEdge(d.clk)
    while not int(d.n_te.value) >> sm & 1:
        out.append(int(d.n_txo.value) >> 16 * sm & 0xFFFF)
        d.sm_pop.value = 1 << sm
        await FallingEdge(d.clk)
        d.sm_pop.value = 0
        await FallingEdge(d.clk)
    return out


async def drain_rx(d, sm):
    out = []
    await FallingEdge(d.clk)
    while not int(d.n_re.value) >> sm & 1:
        out.append(int(d.n_rxd.value) >> 16 * sm & 0xFFFF)
        d.n_pop.value = cocotb.handle.Force(1 << sm)
        await FallingEdge(d.clk)
        d.n_pop.value = cocotb.handle.Release()
        await FallingEdge(d.clk)
    return out


def speed(h, r):
    h.hi = h.lo = 4 * T + r.choice((0, 0, r.randrange(1, T), r.randrange(1, 3 * T)))


@cocotb.test()
async def old_commands(dut):
    """Random V3 commands, cut anywhere, machines pushing and popping: every output equal to V3 in every clock."""
    h, r = Host(dut), random.Random(SEED)
    await h.fresh()
    run = True

    async def machines():
        while run:
            await FallingEdge(dut.clk)
            dut.sm_push.value = r.randrange(4) if r.random() < 0.01 else 0
            dut.sm_pop.value = r.randrange(4) if r.random() < 0.01 else 0
            dut.sm_din.value = r.randrange(0x10000)
            if r.random() < 0.02:
                dut.status.value = r.randrange(256)
    m = cocotb.start_soon(machines())
    seen = {}
    for _ in range(int(os.environ.get("N", 1500))):
        speed(h, r)
        await FallingEdge(dut.clk)
        for s in ("rev", "tx_block", "rx_block", "halted"):
            getattr(dut, s).value = r.choice((0, 0, r.randrange(4)))
        c = r.choice([x for x in range(0x17) if x not in (0x0A,)] + [0x19, 0x1A, 0x1B, 0x1E, 0x20, 0x57, 0xFF])
        seen[c] = seen.get(c, 0) + 1
        b1 = r.choice((0, 1, 1, 2, r.randrange(256)))
        data = [c, b1] + [r.randrange(256) for _ in range(r.choice((0, 1, 1, 2, 2, 3, 3, 4, 9, 20)))]
        await h.xfer(data, bits=r.choice((None, None, r.randrange(1, 8 * len(data) + 1))), r=r)
        assert int(dut.diffs.value) == 0, ([hex(x) for x in data], int(dut.vn.value) ^ int(dut.vo.value))
    run = False
    await m
    assert int(dut.upper.value) == 0 and len(seen) >= 28
    for m in range(2):                                       # both memories end the same
        for a in range(64):
            assert int(dut.n_mem.g_mem[m].mem[a].value) == int(dut.o_mem.g_mem[m].mem[a].value)
    assert (await h.xfer([0x0A, 0]))[1] == 0x32


@cocotb.test()
async def wide_program(dut):
    h, r = Host(dut), random.Random(SEED)
    await h.fresh()
    d = dut
    model = [[0] * 64, [0] * 64]

    async def check(where):
        for m in range(2):
            k = d.n_mem.g_mem[m]                           # the word is stored in two halves
            got = [int(k.g_xram.ext[a].value) << 16 | int(k.mem[a].value) for a in range(64)]
            assert got == model[m], where

    def word_bytes(ws):
        return [w >> k & 255 for w in ws for k in (24, 16, 8, 0)]
    for sel in (0, 1, 2):                                    # bursts of 64, reading back with 18 and 0E
        ws = [r.getrandbits(32) for _ in range(64)]
        speed(h, r)
        await h.xfer([0x17, sel << 6] + word_bytes(ws))
        for m in range(2):
            if sel in (0, m + 1):
                model[m] = list(ws)
        await check(sel)
        for m in range(2):
            a = await h.xfer([0x18, (m + 1) << 6] + [0] * 260)
            assert a[2:] == word_bytes(model[m] + model[m][:1])
            a = await h.xfer([0x0E, (m + 1) << 6 | 5] + [0] * 20)
            assert a[2:] == [w >> k & 255 for w in model[m][5:15] for k in (8, 0)]
    await h.xfer([0x01, 0x43, 0x12, 0x34])
    await h.xfer([0x0D, 0x44, 1, 2, 3, 4])
    model[0][3:6] = [0x1234, 0x0102, 0x0304]
    await check("16 bits")
    assert int(d.bads.value) == 0 and int(d.denies.value) == 0
    for cmd in (0x17, 0x18):
        for cut in range(1, 81):
            speed(h, r)
            ws = [r.getrandbits(32) for _ in range(2)]
            b = int(d.bads.value)
            a = await h.xfer([cmd, 0x80 | 62] + word_bytes(ws), bits=cut)
            n = max(0, cut - 16) // 32
            if cmd == 0x17:
                model[1][62:62 + n] = ws[:n]
            elif cut % 8 == 0:
                assert a[2:cut // 8] == word_bytes(model[1][62:])[:max(0, cut // 8 - 2)]
            await check((cmd, cut))
            assert int(d.bads.value) - b == (cut >= 8 and not (cut >= 16 and (cut - 16) % 32 == 0)), (cmd, cut)
    await h.xfer([0x03, 1])                                  # machine 0 runs
    ws = [r.getrandbits(32)]
    await h.xfer([0x17, 7] + word_bytes(ws))
    model[1][7] = ws[0]
    await check("running")
    assert int(d.denies.value) == 1
    assert not any(await h.xfer([0x18, 7] + [0] * 8))
    d.halted.value = 1                                       # ... and is halted by the debugger
    await h.xfer([0x17, 7] + word_bytes(ws))
    model[0][7] = ws[0]
    await check("halted")
    assert (await h.xfer([0x18, 7] + [0] * 4))[2:] == word_bytes(ws)
    assert int(d.denies.value) == 1


@cocotb.test()
async def quad_write(dut):
    h, r = Host(dut), random.Random(SEED)
    await h.fresh()
    d = dut
    ws = [r.randrange(0x10000) for _ in range(11)]
    assert await h.quad_write(0, ws) == [8, 7, 6, 5, 4, 3, 2, 1, 0, 0, 0]
    assert await drain_tx(d, 0) == ws[:8]
    for cut in range(0, 49):
        for sm in (0, 1):
            speed(h, r)
            ws = [r.randrange(0x10000) for _ in range(12)]
            b = int(d.bads.value)
            await h.quad_write(sm, ws, cut=cut)
            assert await drain_tx(d, sm) == ws[:min(8, cut // 4)], cut
            assert int(d.bads.value) - b == (cut % 4 != 0)
    sent, back, run = [], [], True                           # a machine that takes words all the time

    async def machine():
        while run:
            await Timer(r.randrange(1, 60) * T, "ps")
            await FallingEdge(d.clk)
            if not int(d.n_te.value) & 1:
                back.append(int(d.n_txo.value) & 0xFFFF)
                d.sm_pop.value = 1
                await FallingEdge(d.clk)
                d.sm_pop.value = 0
    m = cocotb.start_soon(machine())
    for _ in range(80):
        speed(h, r)
        ws = [r.randrange(0x10000) for _ in range(r.randrange(1, 25))]
        a = await h.quad_write(0, ws)
        n = sum(1 for x in a if x)
        assert all(a[:n]) and not any(a[n:])
        sent += ws[:n]
    run = False
    await m
    assert back + await drain_tx(d, 0) == sent and len(sent) > 500
    assert int(d.denies.value) == 0
    d.tx_block.value = 1
    assert await h.quad_write(0, [1, 2]) == [0, 0]
    d.tx_block.value = 0
    d.quad_free.value = 0
    d.sm_pop.value = 0
    assert await h.quad_write(0, [1, 2]) == [0, 0]           # the pins belong to a V3 block: refused
    assert int(d.denies.value) == 2 and int(d.n_te.value) == 3 and int(d.lost.value) == 0
    d.quad_free.value = 1
    assert await h.quad_write(7, [1, 2]) == [0, 0]           # no such machine
    assert int(d.clashes.value) == 0


@cocotb.test()
async def quad_read(dut):
    h, r = Host(dut), random.Random(SEED)
    await h.fresh()
    d = dut
    for cut in list(range(0, 38)) * 2:                       # stop after every SCK: only whole words leave the queue
        speed(h, r)
        sm = r.randrange(2)
        ws = [r.randrange(0x10000) for _ in range(8)]
        for w in ws:
            await push(d, sm, w)
        b = int(d.bads.value)
        got, _ = await h.quad_read(sm, blocks=5, cut=cut)
        n = min(8, max(0, cut - 1) // 4)
        assert got == ws[:n]
        assert int(d.bads.value) - b == (1 <= cut <= 32 and (cut - 1) % 4 != 0), cut
        rest, c = await h.quad_read(sm)
        assert rest == ws[n:] and c == [8 - n], (cut, rest, c)
    d.rev.value = 1
    await push(d, 0, 0x8001 | 0x0100)
    assert (await h.quad_read(0))[0] == [0x8081]
    d.rev.value = 0
    sent, got, run = [], [], True

    async def machine():
        while run:
            await Timer(r.randrange(20, 90) * T, "ps")
            await FallingEdge(d.clk)
            if not int(d.n_rf.value) & 2:
                w = r.randrange(0x10000)
                sent.append(w)
                await push(d, 1, w)
    m = cocotb.start_soon(machine())
    for _ in range(120):
        speed(h, r)
        g, _ = await h.quad_read(1, blocks=r.randrange(1, 12), words=r.choice((None, r.randrange(1, 9))), cut=r.choice((None, r.randrange(1, 60))))
        got += g
    run = False
    await m
    got += (await h.quad_read(1, blocks=3))[0]
    assert got == sent and len(sent) > 300, (len(got), len(sent))
    assert int(d.denies.value) == 0 and int(d.clashes.value) == 0
    await push(d, 0, 5)
    d.rx_block.value = 1
    assert await h.quad_read(0) == ([], [0])
    d.rx_block.value = 0
    d.quad_free.value = 0
    assert await h.quad_read(0) == ([], [0])
    assert int(d.denies.value) == 2
    d.quad_free.value = 1
    assert await h.quad_read(0) == ([5], [1])


async def halt_run(h, cmd, off):
    """4 words in the queue; the debugger halts machine 0 off clocks after CS_n falls and lets go later."""
    d = h.d
    await h.fresh()
    d.live.value = 1
    ws = [0x1111 * (i + 1) for i in range(4)]
    for w in ws:
        await push(d, 0, w)

    async def halt():
        await FallingEdge(d.cs_n)
        for _ in range(off):
            await FallingEdge(d.clk)
        d.rx_block.value = 1
    t = cocotb.start_soon(halt())

    async def one():
        if cmd == 0x05:
            a = await h.xfer([5, 0, 0, 0])
            w = a[2] << 8 | a[3]
            return [w] if w else []                          # the test words are never 0
        if cmd == 0x0B:
            await h.start()
            out = []
            async def byte(b):
                v = 0
                for i in range(7, -1, -1):
                    d.mosi.value = b >> i & 1
                    v = v << 1 | (await h.clock())[0] & 1
                return v
            for b in (0x0B, 0):
                await byte(b)
            for _ in range(3):
                word = await byte(0) & 2
                w = await byte(0) << 8
                w |= await byte(0)
                if word:
                    out.append(w)
            await h.stop()
            return out
        return (await h.quad_read(0, blocks=3))[0]
    got = await one()
    await t
    d.rx_block.value = 0
    await Timer(3 * T, "ps")
    for _ in range(4 if cmd == 5 else 2):
        got += await one() if cmd != 5 or not int(d.n_re.value) & 1 else []
    assert got == ws, (hex(cmd), off, [hex(x) for x in got])


@cocotb.test()
async def halt_while_promised(dut):
    h = Host(dut)
    for cmd, last in ((0x1D, 330), (0x0B, 400), (0x05, 270)):
        v3 = 0
        for off in range(120, last):
            await halt_run(h, cmd, off)
            v3 += int(dut.diffs.value) != 0
        dut.live.value = 0
        dut._log.info(f"command {cmd:02X}: right for a halt in each of {last - 120} clocks, V3 behaves differently in {v3} of them")


@cocotb.test()
async def short_high(dut):
    """Commands 10, 12, 0E, 0F, 18 with SCK high for only 3 clocks. (2 are too few to read back a program: it is in an SRAM.)"""
    h, r = Host(dut), random.Random(SEED)
    await h.fresh()
    h.hi = 3 * T
    ws = [r.getrandbits(32) for _ in range(4)]
    await h.xfer([0x17, 0] + [w >> k & 255 for w in ws for k in (24, 16, 8, 0)])
    for _ in range(60):
        a = r.randrange(0x10000)
        v = a ^ 0x5AC3
        assert (await h.xfer([0x12, a >> 8, a & 255, 0, 0]))[3:] == [v >> 8, v & 255]
        v = (0xC000 | a & 255) ^ 0x5AC3
        assert (await h.xfer([0x10, a & 255, 0, 0]))[2:] == [v >> 8, v & 255]
        assert (await h.xfer([0x18, 0] + [0] * 16))[2:] == [w >> k & 255 for w in ws for k in (24, 16, 8, 0)]
        q = [r.randrange(0x10000) for _ in range(5)]
        assert await h.quad_write(1, q) == [8, 7, 6, 5, 4] and await drain_tx(dut, 1) == q
        for w in q:
            await push(dut, 1, w)
        assert (await h.quad_read(1, blocks=2))[0] == q
    assert int(dut.bads.value) == 0


@cocotb.test()
async def rate(dut):
    """SCK = clk/8. Goodput, and 10 Mbit/s at 48 MHz (one word every 76.8 clocks) without a break."""
    h, d = Host(dut), dut
    await h.fresh()
    sent, lost0, run = [], int(d.lost.value), True

    async def machine(ps, n):
        for i in range(n):
            t = cocotb.utils.get_sim_time("ps")
            w = (i * 40503) & 0xFFFF
            sent.append(w)
            await push(d, 0, w)
            await Timer(round(ps - (cocotb.utils.get_sim_time("ps") - t)), "ps")
    from cocotb.utils import get_sim_time
    for clocks, blocks, chunk in ((76.8, 100000, 400), (76.8, 1, 0), (42, 100000, 400)):
        sent.clear()
        m = cocotb.start_soon(machine(clocks * T, 400))
        got = []
        while len(got) < 400:                               # one long frame, or a new frame for every block
            got += (await h.quad_read(0, blocks=blocks, words=chunk or None))[0]
        await m
        assert got == sent and int(d.lost.value) == lost0, (clocks, len(got))
        dut._log.info(f"received a word every {clocks} clocks, {'one frame' if chunk else 'one frame a block'}: nothing lost")
