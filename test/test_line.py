# SPDX-FileCopyrightText: © 2026 Siddhartha
# SPDX-License-Identifier: Apache-2.0
"""Tests for the bit timer, line coder and CRC unit (src/pio_line.v).

The encoders and decoders here are written from the protocol rules, bit by bit. They share no code with the RTL.
"""

import random

import cocotb
from cocotb.triggers import Timer

from pio_asm import (ldi, jmp, wait, in_, out, push, pull, mov, set_, error, wait_bit, crc_start, crc_check, line_rx, line_tx,
                     clear_events, pin_bases, execctrl, wrap, ctrl, line, crc_settings,
                     SET_PINS, SET_EXECCTRL, SET_WRAP, SET_PC, SET_CTRL, SET_ERR, SET_TLIMIT,
                     SET_BITLEN, SET_SAMPLE, SET_LINE, SET_POLY, SET_CRCINIT, SET_RESIDUE, SET_CLKDIV)
from test import Host, CLK_PS, CLOCK_HZ

USB_BIT = CLOCK_HZ // 1500000                    # clocks per low-speed USB bit: 32 at 48 MHz, 40 at 60 MHz


# ---------------------------------------------------------------- independent models
def crc16_usb(data):
    """CRC-16/USB, the usual table-free LSB-first form. Returns the 16 bits as sent (LSB of this value first)."""
    c = 0xFFFF
    for byte in data:
        c ^= byte
        for _ in range(8):
            c = (c >> 1) ^ (0xA001 if c & 1 else 0)
    return c ^ 0xFFFF


def lsb_bits(value, n):
    return [(value >> i) & 1 for i in range(n)]


def usb_levels(data_bits):
    """SYNC, PID + data, stuffed and NRZI coded. Returns D+ levels of a low-speed bus (idle J = 0)."""
    bits, ones = [], 0
    for b in [0] * 7 + [1] + lsb_bits(PID, 8) + list(data_bits):
        bits.append(b)
        ones = ones + 1 if b else 0
        if ones == 6:
            bits.append(0)
            ones = 0
    lv, levels = 0, []
    for b in bits:
        if not b:
            lv ^= 1
        levels.append(lv)
    return levels


def usb_decode(levels):
    """D+ levels after the idle J, one per bit -> data bits after SYNC. Checks stuffing."""
    last, ones, bits, skip = 0, 0, [], False
    for lv in levels:
        b = int(lv == last)
        last = lv
        if skip:
            assert b == 0, "stuff bit is 1"
            skip, ones = False, 0
            continue
        bits.append(b)
        ones = ones + 1 if b else 0
        skip = ones == 6
    assert bits[:8] == [0] * 7 + [1], f"bad SYNC {bits[:8]}"
    assert bits[8:16] == lsb_bits(PID, 8), f"bad PID {bits[8:16]}"
    return bits[16:]


async def ps(t):
    await Timer(max(2, round(t / 2) * 2), unit="ps")


class Bus:
    """uio[0] = D+, uio[1] = D-, with the level the engine drives winning over the idle J."""
    def __init__(self, dut):
        self.dut = dut
        self.set(0, 1)

    def set(self, dp, dm):
        self.dut.uio_in.value = dp | dm << 1


async def send_usb(bus, data_bits, bit_ps, jitter_ps=0, eop=True, rng=random):
    t = 0.0
    for lv in usb_levels(data_bits):
        bus.set(lv, lv ^ 1)
        j = rng.uniform(-jitter_ps, jitter_ps) if jitter_ps else 0
        await ps(bit_ps + j - t)
        t = j
    if eop:
        bus.set(0, 0)
        await ps(2 * bit_ps)
    bus.set(0, 1)
    await ps(3 * bit_ps)


# Receive a packet: skip SYNC, push every 8 bits, stop at the end of the packet, check the CRC
RX = [
    wait(1, "pin", 0),                           # 0 idle J -> K
    line_rx(),                                   # 1
    in_("line", 16),                             # 2 SYNC and the first 8 bits (the tests put a PID-like byte there)
    mov("isr", "isr"),                           # 3 (restarts the autopush count)
    crc_start(),                                 # 4
    in_("line", 1),                              # 5 data until the end of the packet
    jmp(5, "pin"),                               # 6 (settings jmp_line and jmp_inv: jump while NOT at the end)
    crc_check(),                                 # 7
    error(0),                                    # 8 packet received, CRC correct
]
PID = 0xC3


async def setup_rx(host, sm=0, resync=1):
    await host.load((sm + 1) << 6, RX)
    for sel, v in ((SET_PINS, pin_bases(in_base=0)), (SET_WRAP, wrap(0, 31)), 
                   (SET_CTRL, ctrl(autopush=1, push_thr=16, jmp_line=1, jmp_inv=1, err_en=0)),
                   (SET_BITLEN, USB_BIT), (SET_SAMPLE, USB_BIT // 2), (SET_LINE, line(0, resync=resync, nrzi=1, stuff=1, diff=1))):
        await host.setting(sm, sel, v)
    for sel, v in zip((SET_POLY, SET_CRCINIT, SET_RESIDUE), crc_settings(16, 0x8005, 0xFFFF, True)):
        await host.setting(sm, sel, v)


async def receive(host, n, sm=0):
    assert n % 2 == 0
    words = [await host.read(sm) for _ in range(n // 2)]
    return [b for w in words for b in (w & 255, w >> 8)]


@cocotb.test()
async def test_rx_usb_coding(dut):
    """Random packets with long runs of 1s, sender clock off by up to +-1.5 %, with edge jitter."""
    host = Host(dut)
    await host.reset()
    bus = Bus(dut)
    await setup_rx(host)
    rng = random.Random(1)
    packets = [[0xFF] * 6, [0x00] * 6, [0x7E, 0xFC, 0x3F, 0xFF], [0x80, 0x01]] + \
              [[rng.choice((0xFF, 0x7F, 0xFE, rng.randrange(256))) for _ in range(rng.choice((2, 4, 6, 8, 10)))] for _ in range(26)]
    for k, data in enumerate(packets):
        ppm = (0, 15000, -15000)[k % 3]
        await host.reset_sm(1)
        await host.run(1)
        await host.cycles(5 + k)                 # any phase between the two clocks
        await ps(rng.randrange(CLK_PS))
        bits = [b for v in data for b in lsb_bits(v, 8)] + lsb_bits(crc16_usb(data), 16)
        await send_usb(bus, bits, USB_BIT * CLK_PS * (1 + ppm / 1e6), jitter_ps=60000, rng=rng)
        assert await host.report(0) == (1, 0, 8), f"packet {k} {bytes(data).hex()} at {ppm} ppm: {await host.report(0)}"
        assert await receive(host, 2) == [0x80, PID], "SYNC and PID"
        want = data + [crc16_usb(data) & 255, crc16_usb(data) >> 8]
        got = await receive(host, len(want))
        assert got == want, f"packet {k}: {bytes(got).hex()} != {bytes(want).hex()}"


@cocotb.test()
async def test_receive_after_transmit(dut):
    """A state machine that has just sent something receives the next message at ANY phase of its free-running timer."""
    host = Host(dut)
    await host.reset()
    bus = Bus(dut)
    data = [0x12, 0x34]
    bits = [b for v in data for b in lsb_bits(v, 8)] + lsb_bits(crc16_usb(data), 16)
    await setup_rx(host)
    await host.setting(0, SET_PINS, pin_bases(out_base=8, set_base=8, in_base=0))
    await host.load(0x40 + 20, [line_tx(), wait_bit(), wait_bit(), jmp(0)])      # leaves the timer in transmit mode
    await host.setting(0, SET_PC, 20)
    for k in range(40):
        await host.reset_sm(1)
        await host.run(1)
        await host.cycles(4 * USB_BIT + k)                                       # every phase of the 32-clock bit
        await send_usb(bus, bits, USB_BIT * CLK_PS)
        assert await host.report(0) == (1, 0, 8), f"phase {k}: {await host.report(0)}"
        assert await receive(host, 2) == [0x80, PID], f"phase {k}"
        assert await receive(host, 4) == data + [crc16_usb(data) & 255, crc16_usb(data) >> 8]
        await host.run(0)


@cocotb.test()
async def test_rx_errors(dut):
    """A flipped bit gives error 2, seven 1s in a row error 3, and both stop the program."""
    host = Host(dut)
    await host.reset()
    bus = Bus(dut)
    await setup_rx(host)
    data = [0x12, 0xA5, 0x77, 0x0E]
    good = [b for v in data for b in lsb_bits(v, 8)] + lsb_bits(crc16_usb(data), 16)
    bit = USB_BIT * CLK_PS
    for flip in range(0, len(good), 3):
        await host.reset_sm(1)
        await host.run(1)
        bits = list(good)
        bits[flip] ^= 1
        await send_usb(bus, bits, bit)
        assert (await host.report(0))[:2] == (1, 2), f"bit {flip} flipped: {await host.report(0)}"
    # no stuff bit after six 1s
    await host.reset_sm(1)
    levels = usb_levels([0, 1, 0])               # ends on some level; hold it for 9 bits = 1s without stuffing
    for lv in levels + [levels[-1]] * 9:
        bus.set(lv, lv ^ 1)
        await ps(bit)
    assert (await host.report(0))[:2] == (1, 3), await host.report(0)

@cocotb.test()
async def test_resync_is_needed(dut):
    """Over a long message a 1.5 % clock error is fatal without resync and harmless with it."""
    host = Host(dut)
    await host.reset()
    bus = Bus(dut)
    data = [0x5A, 0x00, 0x33, 0xCC, 0x0F, 0x96]
    bits = [b for v in data for b in lsb_bits(v, 8)] + lsb_bits(crc16_usb(data), 16)
    ok = {}
    for resync in (1, 0):
        await host.reset_sm(3, settings=True)
        await setup_rx(host, resync=resync)
        await host.run(1)
        await send_usb(bus, bits, USB_BIT * CLK_PS * 1.015)
        ok[resync] = (await host.report(0))[:2] == (1, 0)
        await host.run(0)
    assert ok == {1: True, 0: False}, ok


# Transmit: the host gives words of 16 bits, LSB first; X = bits - 1. Then CRC, EOP, idle J, release
def hold(levels, clocks):
    """SET PINS for exactly so many clocks (one instruction can wait 32)."""
    return [set_("pins", levels, d=min(32, clocks - k) - 1) for k in range(0, clocks, 32)]


def tx_program():
    return [
        pull(),                                  # 0 number of data bytes
        out("x", 16),                            # 1
        set_("pins", 2),                         # 2 J (D+ 0, D- 1), then drive
        set_("pindirs", 3),                      # 3
        line_tx(),                               # 4
        *ldi("osr", PID << 8 | 0x80),            # 5, 6 SYNC and PID
        out("line", 16),                         # 7
        crc_start(),                             # 8
        jmp(13),                                 # 9
        jmp(12, "!osre"),                        # 10 another byte in this word
        pull(),                                  # 11
        out("line", 8),                          # 12
        jmp(10, "x--"),                          # 13
        mov("osr", "crc", "~::"),                # 14 the CRC, inverted, highest power first
        out("line", 16),                         # 15
        wait_bit(),                              # 16 the last bit has been there for one bit time
        *hold(0, 2 * USB_BIT),                   # 17 SE0 for two bits
        *hold(2, USB_BIT),                       # J for one bit
        set_("pindirs", 0),                      # release the bus
    ]


async def setup_tx(host, sm=1):
    await host.load((sm + 1) << 6, tx_program())
    for sel, v in ((SET_PINS, pin_bases(out_base=0, set_base=0, in_base=0)), (SET_EXECCTRL, execctrl(set_count=2)),
                   (SET_WRAP, wrap(0, len(tx_program()) - 1)), (SET_CTRL, ctrl()),
                   (SET_BITLEN, USB_BIT), (SET_SAMPLE, USB_BIT // 2), (SET_LINE, line(0, nrzi=1, stuff=1, diff=1))):
        await host.setting(sm, sel, v)
    for sel, v in zip((SET_POLY, SET_CRCINIT, SET_RESIDUE), crc_settings(16, 0x8005, 0xFFFF, True)):
        await host.setting(sm, sel, v)


async def capture(dut, host, done):
    """(clock, D+, D-) at every change while the engine drives the pair."""
    rec, t, last = [], 0, None
    while not done[0]:
        await host.cycles(1)
        t += 1
        oe, o = int(dut.uio_oe.value) & 3, int(dut.uio_out.value) & 3
        v = (o & 1, o >> 1) if oe == 3 else None
        if v != last:
            rec.append((t, v))
            last = v
    return rec


def segments(rec):
    return [(v, rec[i + 1][0] - t) for i, (t, v) in enumerate(rec[:-1])]


@cocotb.test()
async def test_tx_usb_coding(dut):
    """The transmitted waveform, measured clock by clock: every bit 32 clocks, right data, CRC and EOP."""
    host = Host(dut)
    await host.reset()
    await setup_tx(host)
    rng = random.Random(2)
    packets = [[0xFF] * 8, [0x00] * 8, [0x7E, 0x3F]] + [[rng.choice((255, 127, rng.randrange(256))) for _ in range(rng.choice((2, 4, 6, 8)))] for _ in range(12)]
    for data in packets:
        done = [False]
        await host.run(0)                        # the whole packet must be in the queue before it starts
        await host.push(1, len(data))
        for i in range(0, len(data), 2):
            await host.push(1, data[i] | data[i + 1] << 8)
        cap = cocotb.start_soon(capture(dut, host, done))
        await host.run(2)
        await host.cycles(USB_BIT * (len(data) * 10 + 60))
        done[0] = True
        segs = [s for s in segments(await cap) if s[0] is not None]
        assert segs[0][0] == (0, 1), "starts from J"
        assert segs[-1][0] == (0, 1) and segs[-2][0] == (0, 0), f"ends with SE0 and J: {segs[-3:]}"
        assert segs[-2][1] == 2 * USB_BIT, f"SE0 lasts {segs[-2][1]} clocks"
        assert USB_BIT - 2 <= segs[-1][1] <= USB_BIT + 4, f"J after SE0 lasts {segs[-1][1]} clocks"
        levels = []
        body = segs[1:-2]
        for k, ((dp, dm), n) in enumerate(body):
            assert dp != dm, "D+ and D- must be opposite during data"
            extra = n % USB_BIT
            # only the last data bit may be a few clocks longer: SE0 is written by an instruction
            assert extra == 0 or (k == len(body) - 1 and extra <= 4), f"segment {k}: {n} clocks"
            levels += [dp] * (n // USB_BIT)
        bits = usb_decode(levels)
        want = [b for v in data for b in lsb_bits(v, 8)] + lsb_bits(crc16_usb(data), 16)
        assert bits == want, f"{bytes(data).hex()}: wrong bits"


@cocotb.test()
async def test_tx_to_rx_on_one_chip(dut):
    """SM1 sends, SM0 receives the same wires."""
    host = Host(dut)
    await host.reset()

    async def wires():
        while True:
            await host.cycles(1)
            oe, o = int(dut.uio_oe.value) & 3, int(dut.uio_out.value) & 3
            dut.uio_in.value = (o & oe) | (2 & ~oe)      # released: idle J
    cocotb.start_soon(wires())
    await host.cycles(4)
    await setup_tx(host)
    await setup_rx(host)
    for data in ([0xFF, 0xFF, 0x00, 0xC3], [0x12, 0x34]):
        await host.run(1)
        await host.push(1, len(data))
        for i in range(0, len(data), 2):
            await host.push(1, data[i] | data[i + 1] << 8)
        await host.run(3)
        await host.cycles(USB_BIT * (len(data) * 10 + 60))
        assert await host.report(0) == (1, 0, 8), await host.report(0)
        assert await receive(host, 2) == [0x80, PID]
        assert (await receive(host, len(data) + 2))[:len(data)] == data
        await host.reset_sm(1)


def can_stuff(bits):
    out_, run, last = [], 0, None
    for b in bits:
        out_.append(b)
        run = run + 1 if b == last else 1
        last = b
        if run == 5:
            out_.append(1 - b)
            last, run = 1 - b, 1
    return out_


@cocotb.test()
async def test_can_coding_both_ways(dut):
    """Stuffing after five equal bits, no NRZI, one wire, sample point at 75 %, resync on falling edges only."""
    host = Host(dut)
    await host.reset()
    L = 96                                       # 500 kbit/s at 48 MHz
    rng = random.Random(3)
    msgs = [[0] * 16, [0] + [1] * 15, [0, 1] * 8] + [[0] + [rng.choice((0, 0, 0, 1)) for _ in range(15)] for _ in range(8)]
    rx = [wait(0, "pin", 0), line_rx(), in_("line", 16), jmp(2)]
    await host.load(0x40, rx)
    for sel, v in ((SET_PINS, pin_bases(in_base=15)), (SET_EXECCTRL, execctrl(in_shr=0)), (SET_CTRL, ctrl(autopush=1)),
                   (SET_BITLEN, L), (SET_SAMPLE, L * 3 // 4), (SET_LINE, line(15, resync=1, fall_only=1, stuff=2))):
        await host.setting(0, sel, v)
    tx = [set_("pins", 1), pull(), line_tx(), out("line", 16), wait_bit(), wait_bit(), jmp(0)]
    await host.load(0x80, tx)
    for sel, v in ((SET_PINS, pin_bases(set_base=8)), (SET_EXECCTRL, execctrl(out_shr=0)), (SET_BITLEN, L), (SET_SAMPLE, 1), (SET_LINE, line(8, stuff=2))):
        await host.setting(1, sel, v)
    host.set_ui(3, 1)
    await host.run(3)
    for k, m in enumerate(msgs):
        word = int("".join(map(str, m)), 2)
        # receive, sender 1 % off
        await host.reset_sm(1)
        await host.cycles(7)
        for b in can_stuff(m):
            host.set_ui(3, b)
            await ps(L * CLK_PS * (1 + (0.01, -0.01)[k % 2]))
        host.set_ui(3, 1)
        await host.cycles(30)
        assert await host.read(0) == word, f"CAN rx {k}"
        # transmit: sample the pin in the middle of each bit
        await host.push(1, word)
        while (int(dut.uo_out.value) & 1) == 1:
            await host.cycles(1)
        await host.cycles(L // 2)
        seen = []
        for _ in can_stuff(m):
            seen.append(int(dut.uo_out.value) & 1)
            await host.cycles(L)
        assert seen == can_stuff(m), f"CAN tx {k}: {seen} != {can_stuff(m)}"
        await host.cycles(4 * L)


@cocotb.test()
async def test_bit_timer_as_metronome(dut):
    """WAIT BIT gives an exact period, however many instructions run in between (no drift)."""
    host = Host(dut)
    await host.reset()
    # toggles pin 8; the two halves have very different instruction counts
    await host.load(0x40, [wait_bit(), set_("pins", 1), set_("y", 9), jmp(3, "y--"), wait_bit(), set_("pins", 0), jmp(0)])
    await host.setting(0, SET_PINS, pin_bases(set_base=8))
    await host.setting(0, SET_WRAP, wrap(0, 6))
    await host.setting(0, SET_BITLEN, 37)
    await host.setting(0, SET_SAMPLE, 0)
    await host.run(1)
    t, last, edges = 0, 0, []
    while len(edges) < 40:
        await host.cycles(1)
        t += 1
        v = int(dut.uo_out.value) & 1
        if v != last:
            edges.append(t)
            last = v
    edges = edges[1:]                            # the first one may have come before we looked
    assert {b - a for a, b in zip(edges, edges[1:])} == {37}


@cocotb.test()
async def test_crc_widths_on_pins(dut):
    """The CRC also follows IN PINS,1. Checked against published check values for "123456789"."""
    host = Host(dut)
    await host.reset()
    # name, width, poly, init, reflected, xorout, check value of the CRC catalogue
    table = [("CRC-16/IBM-3740", 16, 0x1021, 0xFFFF, False, 0, 0x29B1), ("CRC-16/XMODEM", 16, 0x1021, 0, False, 0, 0x31C3),
             ("CRC-16/MODBUS", 16, 0x8005, 0xFFFF, True, 0, 0x4B37), ("CRC-16/USB", 16, 0x8005, 0xFFFF, True, 1, 0xB4C8),
             ("CRC-15/CAN", 15, 0x4599, 0, False, 0, 0x059E), ("CRC-8/SMBUS", 8, 0x07, 0, False, 0, 0xF4),
             ("CRC-8/MAXIM-DOW", 8, 0x31, 0, True, 0, 0xA1), ("CRC-7/MMC", 7, 0x09, 0, False, 0, 0x75),
             ("CRC-5/USB", 5, 0x05, 0x1F, True, 1, 0x19)]
    for name, width, poly, init, refl, xorout, want in table:
        await host.run(0)
        await host.reset_sm(1, settings=True)
        p = [crc_start(), wait(1, "pin", 1), in_("pins", 1), wait(0, "pin", 1), jmp(1)]
        await host.load(0x40, p)
        await host.load(0x40 + 20, [mov("isr", "crc"), push(), crc_check(), error(0)])
        await host.setting(0, SET_PINS, pin_bases(in_base=0))
        await host.setting(0, SET_CTRL, ctrl(crc_pins=1))
        pol, ini, res = crc_settings(width, poly, init, xorout)
        for sel, v in ((SET_POLY, pol), (SET_CRCINIT, ini), (SET_RESIDUE, res)):
            await host.setting(0, sel, v)
        await host.run(1)
        bits = [b for ch in b"123456789" for b in (lsb_bits(ch, 8) if refl else lsb_bits(ch, 8)[::-1])]

        async def clock_in(bs):
            for b in bs:
                dut.uio_in.value = b
                await host.cycles(4)
                dut.uio_in.value = b | 2
                await host.cycles(4)
            dut.uio_in.value = 0
            await host.cycles(6)
        await clock_in(bits)
        await host.setting(0, SET_PC, 20)
        await host.cycles(10)
        raw = (await host.read(0)) >> (16 - width)
        value = int(f"{raw:0{width}b}"[::-1], 2) if refl else raw
        value ^= (1 << width) - 1 if xorout else 0
        assert value == want, f"{name}: {value:X}, catalogue says {want:X}"
        # message + CRC leaves the residue; one wrong bit does not
        for wrong in (0, 1):
            await host.setting(0, SET_PC, 0)
            tail = lsb_bits(want, width) if refl else lsb_bits(want, width)[::-1]
            tail = [t ^ (wrong and i == 0) for i, t in enumerate(tail)]
            await clock_in(bits + tail)
            await host.setting(0, SET_PC, 22)
            await host.cycles(10)
            assert (await host.report(0))[:2] == (1, 2 if wrong else 0), f"{name}, wrong = {wrong}"


@cocotb.test()
async def test_ldi_and_status(dut):
    """LDI loads any 16-bit constant, also ones that look like instructions. IN STATUS shows queues and flags."""
    host = Host(dut)
    await host.reset()
    values = [0xFFFF, 0x0000, 0xC09F, 0xE001]    # 0xC09F would be ERROR 31, 0xE001 SET PINS,1
    p = [*ldi("x", values[0]), mov("isr", "x"), push(), *ldi("y", values[1], d=3), mov("isr", "y"), push(),
         *ldi("isr", values[2]), push(), *ldi("osr", values[3]), mov("isr", "osr"), push(), error(0)]
    await host.load(0x40, p)
    await host.setting(0, SET_PINS, pin_bases(set_base=8))
    await host.run(1)
    await host.cycles(60)
    assert [await host.read(0) for _ in range(4)] == values
    assert (await host.report(0))[:2] == (1, 0)
    assert int(dut.uo_out.value) & 1 == 0, "a constant must never run as an instruction"
    from pio_asm import irq
    await host.run(0)
    await host.reset_sm(1, irqs=True)
    await host.load(0x40, [mov("isr", "null"), in_("status", 5), push(), irq(1), pull(), mov("isr", "null"), in_("status", 5), push(), error(0)])
    await host.setting(0, SET_EXECCTRL, execctrl(in_shr=0))
    await host.push(0, 1)
    await host.run(1)
    await host.cycles(30)
    assert [await host.read(0), await host.read(0)] == [0b00000, 0b00110]


@cocotb.test()
async def test_lost_bits_are_reported(dut):
    """Error 4: the receiver was too slow, or the transmitter ran out of data inside a message."""
    host = Host(dut)
    await host.reset()
    bus = Bus(dut)
    await setup_rx(host)
    await host.run(1)
    data = [0x55] * 20                           # 11 words: 8 fit in the queue, then the program is stuck in its push
    bits = [b for v in data for b in lsb_bits(v, 8)] + lsb_bits(crc16_usb(data), 16)
    await send_usb(bus, bits, USB_BIT * CLK_PS)
    for _ in range(2):                           # room again: the program goes on and finds out
        await host.read(0)
    assert (await host.report(0))[:2] == (1, 4), await host.report(0)
    await host.run(0)
    await setup_tx(host)
    await host.push(1, 6)
    await host.push(1, 0x1234)                   # two bytes are there, the next four come much too late
    await host.run(2)
    await host.cycles(USB_BIT * 60)
    assert (await host.report(1))[:2] == (0, 0)
    await host.push(1, 0x5678)
    await host.cycles(100)
    assert (await host.report(1))[:2] == (1, 4), await host.report(1)
