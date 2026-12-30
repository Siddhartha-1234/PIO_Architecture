# SPDX-FileCopyrightText: © 2026 Siddhartha
# SPDX-License-Identifier: Apache-2.0
"""PS/2 host, both directions, in one state machine. DATA and CLK are open-drain. The device makes the clock.

Device to host: start, 8 data bits (LSB first), odd parity, stop. The engine checks parity (CRC unit with 1 bit) and stop.
    The host reads a word: (word >> 7) & FF is the byte. Bit 6 (the start bit) is 0.
Host to device: the host writes send_word(byte). The engine holds CLK low for 129 us, pulls DATA low (start), lets CLK go and
    changes DATA after every falling edge. The device answers with a low DATA in the 11th clock. The host reads 0000.
    (A received word is never 0000: a byte 00 has the parity bit 1.)
Error: the host reads FFFF and finds the code in the report (command 08): 1 no clock within the time limit, 2 parity,
    7 the stop bit is 0, 9 the device did not acknowledge. The engine goes on by itself. Asking for the byte again (FE) is the host's work.
A frame that the device begins while the engine waits is received first. While the engine holds CLK low the device must wait, as PS/2 says.
"""

import random

import cocotb
from cocotb.triggers import FallingEdge

from pio_asm import (jmp, wait, in_, out, push, pull, mov, set_, report, crc_start, crc_check, pin_bases, execctrl, wrap, ctrl,
                     crc_settings, SET_CLKDIV, SET_PINS, SET_EXECCTRL, SET_WRAP, SET_PC, SET_CTRL, SET_ERR, SET_TLIMIT, SET_POLY,
                     SET_CRCINIT, SET_RESIDUE, ERR_TIMEOUT, ERR_CRC)
from test_can_node import link
from test_v21 import FastHost

DATA, CLK = 0, 1
from test import CLOCK_HZ
US = CLOCK_HZ // 1_000_000
ERR_STOP, ERR_ACK = 7, 9


def program():
    lo, hi = wait(0, "pin", 1, timed=True), wait(1, "pin", 1, timed=True)
    return link([
        "idle", mov("x", "status"), ("send", "!x"),          # something in the transmit queue
        ("idle", "pin"),                                     # CLK is still high
        crc_start(), mov("isr", "null"), set_("x", 9),       # start, 8 data bits, parity
        "bit", lo, in_("pins", 1), hi, ("bit", "x--"),
        lo, mov("osr", "pins"), hi,                          # stop
        crc_check(), out("x", 1), ("stop0", "!x"), push(), ("idle",),
        "stop0", report(ERR_STOP), ("bad",),
        "send", pull(), set_("pindirs", 1), set_("x", 3),
        "hold", mov("y", "y", d=30), ("hold", "x--"),        # CLK low for 129 us
        out("pindirs", 1, d=4), set_("pindirs", 0, d=3),     # start bit, then CLK is free (3 us for a slow rise)
        set_("x", 9),
        "out", lo, out("pindirs", 1), hi, ("out", "x--"),    # 8 data bits, parity, stop (released)
        lo, mov("osr", "pins"), hi,                          # the device's answer
        out("x", 1), ("ok", "!x"), report(ERR_ACK), ("bad",),
        "ok", mov("isr", "null"), push(), ("idle",),
        "bad", mov("osr", "null"), out("pindirs", 1), set_("pindirs", 0),       # every error: let both lines go
        mov("isr", "null", "~"), push(), wait(1, "pin", 1), ("idle",)], far=True)


def send_word(byte):
    parity = 1 - bin(byte).count("1") % 2
    return ~(byte << 1 | parity << 9 | 1 << 10) & 0x7FF      # 1 = pull the line low


def settings(at, data=DATA, limit=16000):
    poly, init, _ = crc_settings(1, 1, 0, False)
    return [(SET_CLKDIV, US), (SET_PINS, pin_bases(out_base=data, set_base=data + 1, in_base=data)),
            (SET_EXECCTRL, execctrl(set_count=1, jmp_pin=data + 1)), (SET_WRAP, wrap(0, 63)), (SET_CTRL, ctrl(long_jmp=1, err_en=1, crc_pins=1)),
            (SET_ERR, at["bad"]), (SET_TLIMIT, limit), (SET_POLY, poly), (SET_CRCINIT, init), (SET_RESIDUE, 0x8000),   # odd
            (SET_PC, 0)]


class Device:
    """A PS/2 device (a keyboard) after the usual description of the bus: it drives CLK, changes DATA in the middle of CLK high,
    reads DATA while CLK is high, gives way when the host holds CLK low, and answers a request to send."""

    def __init__(self, host, half_us=40):
        self.host, self.dut, self.half = host, host.dut, half_us * US
        self.low, self.got, self.ack, self.dead, self.held, self.queue, self.sent = [0, 0], [], True, False, 0, [], 0
        cocotb.start_soon(self._wires())
        cocotb.start_soon(self._run())

    def line(self, p):
        return 0 if self.low[p] or int(self.dut.uio_oe.value) >> p & 1 else 1

    async def _wires(self):
        run = 0
        while True:
            await FallingEdge(self.dut.clk)
            assert int(self.dut.uio_out.value) & 3 == 0, "open-drain: the chip only pulls low"
            self.dut.uio_in.value = self.line(0) | self.line(1) << 1
            if int(self.dut.uio_oe.value) >> CLK & 1:
                run += 1
            elif run:
                self.hold, run = run // US, 0                # how long the chip held the clock, in us

    async def wait(self, clocks):
        await self.host.cycles(int(clocks))

    async def pulse(self):
        self.low[CLK] = 1
        await self.wait(self.half)
        self.low[CLK] = 0
        await self.wait(self.half / 2)

    async def _run(self):
        while True:
            await self.wait(US)
            if not self.line(CLK):                           # the host holds the clock
                self.held += 1
                continue
            if not self.line(DATA) and self.held:            # request to send
                self.held = 0
                if self.dead:
                    continue
                await self.wait(self.half)
                bits = []
                for _ in range(10):
                    await self.pulse()
                    bits.append(self.line(DATA))
                    await self.wait(self.half / 2)
                self.low[DATA] = int(self.ack)
                await self.wait(self.half / 4)
                await self.pulse()
                self.low[DATA] = 0
                self.got.append((bits, self.hold))
                await self.wait(self.half)
            elif self.queue:
                self.held = 0
                bits = self.queue.pop(0)
                for b in bits:
                    self.low[DATA] = 1 - b
                    await self.wait(self.half / 2)
                    await self.pulse()
                self.low[DATA] = 0
                self.sent += 1
                await self.wait(2 * self.half)


def frame(byte):
    bits = [byte >> i & 1 for i in range(8)]
    return [0] + bits + [1 - sum(bits) % 2, 1]


async def bench(dut, half_us=40, limit=16000):
    host = FastHost(dut)
    await host.reset()
    dut.uio_in.value = 3
    words, at = program()
    assert len(words) <= 64
    dev = Device(host, half_us)
    await host.load_fast(0x40, words)
    for sel, v in settings(at, limit=limit):
        await host.setting(0, sel, v)
    await host.run(1)
    return host, dev


async def words(host, n, ms=4):
    got = []
    for _ in range(ms * 20):
        got += await host.read_fast(0)
        if len(got) >= n:
            break
        await host.cycles(50 * US)
    return got


async def receive(dut, half):
    """Bytes from the device at 16.7 kHz and 10 kHz, one after the other."""
    dut._log.info(f"PS/2: {len(program()[0])} words")
    host, dev = await bench(dut, half)
    data = [0x00, 0xFF, 0x1C, 0xF0] + random.Random(half).sample(range(256), 4)
    dev.queue += [frame(b) for b in data]
    got = await words(host, 8, 20)
    assert [w >> 7 & 0xFF for w in got] == data and all(not w >> 6 & 1 for w in got), [f"{w:04x}" for w in got]
    assert (await host.report(0))[:2] == (0, 0)
    await host.run(0)


@cocotb.test()
async def test_ps2_receive(dut):
    await receive(dut, 30)


@cocotb.test()
async def test_ps2_receive_slow(dut):
    await receive(dut, 50)


@cocotb.test()
async def test_ps2_receive_errors(dut):
    """Wrong parity, stop bit 0, a device that stops in the middle: each gives FFFF and its code, and the next byte is right again."""
    host, dev = await bench(dut, 30, limit=300)
    for name, bits, code in (("parity", None, ERR_CRC), ("stop", None, ERR_STOP), ("cut", None, ERR_TIMEOUT)):
        f = frame(0x35)
        if name == "parity":
            f[4] ^= 1
        elif name == "stop":
            f[10] = 0
        else:
            f = f[:6]
        dev.queue.append(f)
        assert await words(host, 1) == [0xFFFF], name
        assert (await host.report(0))[:2] == (0, code), name
        dev.queue.append(frame(0xA7))
        assert [w >> 7 & 0xFF for w in await words(host, 1)] == [0xA7], f"after {name}"


async def send(dut, half):
    """Host to device: request to send, data, odd parity, stop and ACK, then the device's answer FA. Three bytes in the queue."""
    host, dev = await bench(dut, half)
    for b in (0xED, 0x00, 0xFF):
        await host.push(0, send_word(b))
        assert await words(host, 1) == [0], f"{b:02x}: not acknowledged, {await host.report(0)}"
        assert dev.got[-1][0] == frame(b)[1:], f"{b:02x}: the device read {dev.got[-1]}"
        assert 100 <= dev.got[-1][1] <= 160, f"CLK was held for about {dev.got[-1][1]} us"
        dev.queue.append(frame(0xFA))
        assert [w >> 7 & 0xFF for w in await words(host, 1)] == [0xFA]
    for b in (1, 2, 3):
        await host.push(0, send_word(b))
    assert await words(host, 3, 12) == [0, 0, 0] and [g[0] for g in dev.got[-3:]] == [frame(b)[1:] for b in (1, 2, 3)]
    await host.run(0)


@cocotb.test()
async def test_ps2_send(dut):
    await send(dut, 30)


@cocotb.test()
async def test_ps2_send_slow(dut):
    await send(dut, 50)


@cocotb.test()
async def test_ps2_send_errors(dut):
    """No ACK, and no device at all: FFFF, code 9 and 1, both lines free again. Then it works."""
    host, dev = await bench(dut, 30, limit=300)
    dev.ack = False
    await host.push(0, send_word(0xF4))
    assert await words(host, 1) == [0xFFFF] and (await host.report(0))[:2] == (0, ERR_ACK)
    dev.ack, dev.dead = True, True
    await host.push(0, send_word(0xF4))
    assert await words(host, 1) == [0xFFFF] and (await host.report(0))[:2] == (0, ERR_TIMEOUT)
    await host.cycles(10 * US)
    assert int(dut.uio_oe.value) & 3 == 0, "the lines are free"
    dev.dead, dev.held = False, 0
    await host.push(0, send_word(0xF4))
    assert await words(host, 1) == [0] and dev.got[-1][0] == frame(0xF4)[1:]
