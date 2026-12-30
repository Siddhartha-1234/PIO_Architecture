# SPDX-FileCopyrightText: © 2026 Siddhartha
# SPDX-License-Identifier: Apache-2.0
"""A classical CAN 2.0A node on the two state machines, 500 kbit/s, against a second node written in Python.

SM1 receives every frame, checks the CRC, drives the ACK slot, checks the end of the frame and is ready for the next one.
SM0 waits for a free bus, sends, gives way in the arbitration and checks that somebody acknowledged.
IRQ flag 0 means "SM0 is sending": SM1 must not acknowledge the chip's own frame, or a missing ACK would never be seen.

What the host reads from SM1, for each frame:
    0 SOF ID[10:0] RTR 0 0      bit 15 = 0
    0 and 15 bits               as often as needed for DLC[3:0], the data bytes and the CRC, in the order of the bus
    the rest of these bits      at the right end of a word (a word 0 if there is no rest)
    verdict, bit 15 = 1         FFFE good and acknowledged, FFFF good and it was our own frame,
                                FFFC refused: no ACK was given, the words since the last verdict are worthless
What the host writes to SM0, for each frame: (number of bits up to the last data bit) - 1, then these bits, 16 per word.
SM0 answers 0000 when the frame was sent and acknowledged. After any error it stays quiet and keeps the rest of the frame in its
queue. The host resets it (command 09 01) and sends the frame again if it wants to.

Codes in the error report (command 08; SM1 keeps the last code while it goes on):
    1 the host did not take the verdict in time     2 CRC              3 stuffing           4 bit lost (the host did not read)
    5 lost the arbitration                          6 sent 0, read 1   7 form: delimiter or end of frame is not 1
    8 extended identifier, not supported            9 no ACK
Not done: error frames, error counters, overload frames, extended identifiers, joining a start bit of another node.
"""

import random

import cocotb
from cocotb.triggers import FallingEdge

from pio_asm import (jmp, wait, in_, out, push, pull, mov, irq, set_, report, wait_bit, crc_start, crc_check, line_rx, line_tx,
                     pin_bases, execctrl, wrap, ctrl, line, crc_settings, side_setting,
                     SET_CLKDIV, SET_PINS, SET_EXECCTRL, SET_WRAP, SET_PC, SET_CTRL, SET_ERR, SET_TLIMIT, SET_BITLEN, SET_SAMPLE,
                     SET_LINE, SET_POLY, SET_CRCINIT, SET_RESIDUE, SET_SIDE, ERR_TIMEOUT, ERR_CRC, ERR_STUFF, ERR_LOST, ERR_ARB, ERR_BIT)
from test import uo_bit, CLOCK_HZ
from test_v21 import FastHost

BIT = CLOCK_HZ // 500_000  # 120 clocks at 60 MHz. The delay instructions below also assume this rate.
TXD, RXD = 8, 15
ERR_FORM, ERR_EXT, ERR_ACK = 7, 8, 9
GOOD, OWN, REFUSED = 0xFFFE, 0xFFFF, 0xFFFC


def link(items, far=False):
    """Labels for a program: "name" marks an address, ("name", condition, delay) is a jump to it. Returns (words, labels)."""
    at, n = {}, 0
    for i in items:
        if isinstance(i, str):
            at[i] = n
        else:
            n += 1
    return [i if isinstance(i, int) else jmp(at[i[0]], *i[1:2], d=i[2] if len(i) > 2 else 0, far=far)
            for i in items if not isinstance(i, str)], at


def rx_program():
    return link([
        "sof", wait(0, "pin", 0), line_rx(), crc_start(), mov("isr", "null"),
        in_("line", 14), mov("osr", "isr"),                  # SOF, identifier, RTR, IDE
        out("x", 1), ("std", "!x"),
        report(ERR_EXT), ("bad",),
        "std", in_("line", 1), out("x", 1),                  # reserved bit (autopush of 15 bits), X = RTR
        in_("line", 4), mov("osr", "isr"), out("y", 3),      # DLC
        ("data", "!x"), set_("y", 0), ("crc",),              # a remote frame has a DLC and no data
        "data", out("x", 1), ("byte", "!x"), set_("y", 8),   # DLC 8 to 15: 8 bytes
        "byte", ("crc", "!y"), in_("line", 8), ("byte", "y--"),
        "crc", in_("line", 15), crc_check(), push(timed=True),
        in_("status", 1), mov("x", "isr"),                   # flag 0 stays in ISR until the verdict
        wait_bit(), line_rx(),                               # CRC delimiter. LINE RX: from here on nothing is stuffed
        ("dlm", "pin"), ("form",),
        "dlm", ("own", "x--", 13), mov("x", "x", d=5),  # 6 extra clocks to start ACK
        set_("pins", 0, d=31), mov("x", "x", d=31), mov("x", "x", d=31), mov("x", "x", d=23), set_("pins", 1),      # our ACK: one bit by the count.
        "own", wait_bit(),                                   # (its edge comes back late on a long bus and moves the bit clock)
        "end", set_("y", 7),                                 # ACK delimiter and 7 bits end of frame
        "eof", line_rx(), wait_bit(), ("one", "pin"),
        "form", report(ERR_FORM), ("bad",),
        "one", ("eof", "y--"),
        mov("x", "isr"), mov("isr", "null", "~"), in_("x", 1), push(timed=True), ("sof",),
        "bad", mov("isr", "null", "~"), in_("null", 2), push(),         # every error ends here
        "idle", set_("y", 9),                                # a free bus: 10 bits of 1 (also after the start)
        "wait", line_rx(), wait_bit(), ("high", "pin"), ("idle",),
        "high", ("wait", "y--"), ("sof",)], far=True)


def tx_program():
    return link([
        "next", pull(), out("x", 16),
        "idle", set_("y", 31),                               # a free bus: 32 looks at it, 42 clocks apart = 11.2 bits
        "look", ("high", "pin"), ("idle",),
        "high", mov("y", "y", d=30), mov("y", "y", d=8), ("look", "y--"),
        irq(0), crc_start(), line_tx(),
        "bit", out("line", 1), ("bit", "x--"),
        mov("osr", "crc"), out("line", 15),
        wait_bit(), set_("pins", 1), set_("y", 7),           # CRC delimiter
        wait_bit(d=31), mov("x", "x", d=31), mov("x", "x", d=15),        # Check ACK near 2/3 of the bit, before the peer releases at 70%
        ("noack", "pin"),
        "eof", wait_bit(d=31), mov("x", "x", d=31), mov("x", "x", d=15), ("one", "pin"),
        report(ERR_FORM), ("fail",),
        "one", ("eof", "y--"),
        irq(0, clear=True), mov("isr", "null"), push(), ("next",),
        "noack", report(ERR_ACK),
        "fail", set_("pins", 1), irq(0, clear=True),         # every error: let go of the bus, SM1 may acknowledge the winner
        "stop", ("stop",)], far=True)


# ---------------------------------------------------------------- the other node: nothing here comes from the chip's side
def crc15(bits):
    c = 0
    for b in bits:
        c = (c << 1 & 0x7FFF) ^ (0x4599 if (c >> 14) ^ b else 0)
    return [c >> i & 1 for i in range(14, -1, -1)]


def head(ident, data, rtr=0, dlc=None):
    dlc = len(data) if dlc is None else dlc
    return ([0] + [ident >> i & 1 for i in range(10, -1, -1)] + [rtr, 0, 0] + [dlc >> i & 1 for i in (3, 2, 1, 0)]
            + [v >> i & 1 for v in data for i in range(7, -1, -1)])


def stuff(bits):
    o, run = [], 0
    for b in bits:
        run = run + 1 if o and o[-1] == b else 1
        o.append(b)
        if run == 5:
            o.append(1 - b)
            run = 1
    return o


def pack(bits):
    bits = bits + [1] * (-len(bits) % 16)
    return [int("".join(map(str, bits[i:i + 16])), 2) for i in range(0, len(bits), 16)]


class Node:
    """The bus (0 wins, a transceiver delay to and from every node) and a second CAN node with its own bit clock."""

    def __init__(self, host, delay=10, ppm=0):
        self.host, self.delay, self.bit = host, delay, BIT * (1 + ppm / 1e6)
        self.acks, self.queue, self.sent, self.heard = True, [], [], []
        self.trace, self.hit, self.force = [], None, None    # hit: (clocks after a frame's start, length) of a disturbance
        self.t0, self.acked_slot = None, []
        cocotb.start_soon(self._run())

    def send(self, bits, gap=11):
        """Raw bus bits after `gap` recessive bits. The result goes to self.sent."""
        self.queue.append((bits, gap))

    async def _run(self):
        pipe, idle, tx, rx, drive, now = [1] * self.delay, 0, None, None, 1, 0
        while True:
            await FallingEdge(self.host.dut.clk)
            now += 1
            chip = uo_bit(self.host.dut, TXD - 8)
            level = chip & drive if self.force is None else self.force
            self.trace.append((chip, drive, level))
            pipe = pipe[1:] + [level]
            self.host.set_ui(RXD - 12, pipe[0])
            seen = level
            # sending: bit k from start + k bits, compared at 70 %
            if tx is None:
                idle = idle + 1 if seen else 0
                if self.queue and idle >= self.queue[0][1] * self.bit:
                    bits, _ = self.queue.pop(0)
                    tx = dict(bits=bits, t=now, k=-1, back=[])
                    self.trace_at = len(self.trace)
            if tx is not None:
                k = int((now - tx["t"]) / self.bit)
                if k >= len(tx["bits"]):
                    drive = 1
                    self.sent.append(tx["back"])
                    tx, rx, idle = None, None, 0
                else:
                    drive = tx["bits"][k]
                    if k != tx["k"] and now - tx["t"] >= (k + 0.7) * self.bit:
                        tx["k"] = k
                        tx["back"].append(seen)
                continue
            # receiving: resynchronised by every falling edge, samples at 70 %
            if rx is None:
                if not seen and idle == 0 and getattr(self, "ready", True):
                    rx = dict(t=now, k=0, raw=[], last=0, body=None, n=0, bad=False, end=None, ones=0)
                continue
            if rx["last"] and not seen and drive:
                rx["t"], rx["k"] = now, 0
            rx["last"] = seen
            at = (now - rx["t"]) / self.bit
            if rx["end"] is not None:                        # after the CRC: delimiter, ACK slot, delimiter, 7 bits
                ph = len(rx["raw"]) - rx["end"]
                if ph == 1 and at >= rx["k"]:                # the ACK slot begins
                    drive = 0 if self.acks and not rx["bad"] else 1
                elif ph != 1 or at < rx["k"]:
                    drive = 1
            if at >= rx["k"] + 0.7:
                rx["k"] += 1
                rx["raw"].append(seen)
                self._bit(rx, seen)
                if rx.get("done"):
                    rx, drive = None, 1

    def _bit(self, rx, b):
        raw = rx["raw"]
        if rx["end"] is not None:
            ph = len(raw) - rx["end"]
            if ph == 2:
                rx["slot"] = b
            elif b == 0:
                rx["bad"] = True
            if ph == 10:
                self.heard.append((None if rx["bad"] else rx["body"], rx["slot"]))
                rx["done"] = True
            return
        if len(raw) >= 6 and len(set(raw[-6:])) == 1:        # six equal bits: broken off
            rx["ones"] = 1
        if rx["ones"]:
            rx["ones"] = rx["ones"] + 1 if b else 1
            if rx["ones"] > 11:
                self.heard.append(("broken", 1))
                rx["done"] = True
            return
        # undo the stuffing of everything so far
        body, run, skip = [], 0, False
        for i, v in enumerate(raw):
            if skip:
                skip, run = False, 1
                continue
            run = run + 1 if i and raw[i - 1] == v else 1
            body.append(v)
            skip = run == 5
        if len(body) >= 19 and not skip:
            dlc = min(8, int("".join(map(str, body[15:19])), 2))
            n = 19 + (0 if body[12] else 8 * dlc) + 15
            if len(body) == n:
                rx["body"], rx["end"] = body[:n - 15], len(raw)
                rx["bad"] = crc15(body[:n - 15]) != body[n - 15:]


def on_wire(bits, bad_crc=False):
    """A whole frame of the other node. It leaves the ACK slot recessive."""
    c = crc15(bits)
    if bad_crc:
        c[7] ^= 1
    return stuff(bits + c) + [1] * 10


# ---------------------------------------------------------------- the host side
async def start(dut, delay=10, ppm=0, **k):
    assert CLOCK_HZ == 60_000_000, "this CAN program is timed for the V3.2 Ethernet profile"
    host = FastHost(dut)
    host.ui |= 1 << (RXD - 12)
    await host.reset()
    rx, rl = rx_program()
    tx, tl = tx_program()
    assert len(rx) <= 64 and len(tx) <= 63
    await host.load_fast(0x40, tx)
    await host.load_fast(0x80, rx)
    poly = list(zip((SET_POLY, SET_CRCINIT, SET_RESIDUE), crc_settings(15, 0x4599, 0, False)))
    pins = pin_bases(set_base=TXD, in_base=RXD)
    for sm, conf in ((0, [(SET_EXECCTRL, execctrl(out_shr=0, jmp_pin=RXD)), (SET_WRAP, wrap(0, 63)),
                          (SET_CTRL, ctrl(long_jmp=1, err_en=1)), (SET_ERR, tl["fail"]),
                          (SET_LINE, line(RXD, stuff=2, check=1, tx_pin=TXD)), (SET_SIDE, side_setting(en=0, autopull=1)), (SET_PC, 0)]),
                     (1, [(SET_EXECCTRL, execctrl(in_shr=0, jmp_pin=RXD)), (SET_WRAP, wrap(0, 63)),
                          (SET_CTRL, ctrl(long_jmp=1, autopush=1, push_thr=15, err_en=1)), (SET_ERR, rl["bad"]), (SET_TLIMIT, 2 * BIT),
                          (SET_LINE, line(RXD, resync=1, fall_only=1, stuff=2)), (SET_PC, rl["idle"])])):
        for sel, v in [(SET_PINS, pins), (SET_BITLEN, BIT), (SET_SAMPLE, BIT * 3 // 4)] + poly + conf:
            await host.setting(sm, sel, v)
    # TXD is 0 after a reset. One SET makes it 1 before the node joins the bus
    await host.load_fast(0x40 | 63, [set_("pins", 1)])
    await host.setting(0, SET_PC, 63)
    await host.setting(0, SET_WRAP, wrap(0, 62))
    await host.run(1)
    await host.cycles(4)
    await host.run(0)
    await host.setting(0, SET_PC, 0)
    node = Node(host, delay, ppm)
    await host.run(3)
    await host.cycles(14 * BIT)                              # a node must see a free bus before it takes part
    return host, node


class Reader:
    """Collects SM1's words and cuts them into frames: [(bits up to the last data bit, or None, verdict)]."""

    def __init__(self, host):
        self.host, self.words, self.frames = host, [], []

    async def poll(self):
        for w in await self.host.read_fast(1):
            if w >> 15:
                self.frames.append((self.decode() if w != REFUSED else None, w))
                self.words = []
            else:
                self.words.append(w)

    def decode(self):
        first, rest = self.words[0], self.words[1:]
        bits = [first >> i & 1 for i in range(14, -1, -1)]
        dlc = rest[0] >> 11
        n = 4 + (0 if first >> 2 & 1 else 8 * min(dlc, 8)) + 15
        assert len(rest) == n // 15 + 1, (n, rest)
        for w in rest[:-1]:
            bits += [w >> i & 1 for i in range(14, -1, -1)]
        bits += [rest[-1] >> i & 1 for i in range(n % 15 - 1, -1, -1)]
        assert crc15(bits[:-15]) == bits[-15:], "the host's own CRC"
        return bits[:-15]

    async def until(self, n, bits=400):
        for _ in range(bits // 4):
            await self.poll()
            if len(self.frames) >= n:
                break
            await self.host.cycles(2 * BIT)
        assert len(self.frames) == n, f"{len(self.frames)} frames, expected {n}: {self.frames} {self.words}, {await self.host.report(1)}"
        return self.frames


def own_ack(node, begin):
    """Where the chip pulled the bus low, as (start, length) in clocks after `begin`."""
    low, o = None, []
    for i, (chip, _, _) in enumerate(node.trace[begin:]):
        if not chip and low is None:
            low = i
        if chip and low is not None:
            o.append((low, i - low))
            low = None
    return o


async def receive_and_ack(dut, delay, ppm):
    """Every length, remote frames, DLC above 8, both ends of the clock tolerance: data right, ACK in the slot of the sender."""
    dut._log.info(f"CAN node: SM1 {len(rx_program()[0])} words, SM0 {len(tx_program()[0])} words")
    r = random.Random(7)
    crc_stuffed = next(h for h in (head(i, [i & 255]) for i in range(2048)) if len(set(crc15(h)[-5:])) == 1 and stuff(h + crc15(h))[-1] != crc15(h)[-1]
                       and stuff(h + crc15(h))[-2] == crc15(h)[-1])
    crc_ones = next(h for h in (head(i, [i & 255]) for i in range(2048)) if stuff(h + crc15(h))[-5:] == [0, 1, 1, 1, 1])
    cases = [head(r.randrange(2048), [r.randrange(256) for _ in range(n)]) for n in range(9)]
    cases += [head(0x123, [], rtr=1, dlc=5), head(0x7EF, list(range(8)), dlc=13), head(0, [0] * 8), head(0x7EF, [255] * 8), crc_stuffed, crc_ones]
    host, node = await start(dut, delay, ppm)
    rd = Reader(host)
    for k, h in enumerate(cases):
        begin = len(node.trace)
        node.send(on_wire(h))
        fr = await rd.until(k + 1)
        assert fr[k] == (h, GOOD), f"case {k}, delay {delay}: {fr[k]}, sent {h}"
        await host.cycles(3 * BIT)
        back, want = node.sent[-1], on_wire(h)
        want[-9] = 0                                     # the ACK slot
        assert back == want, f"case {k}: the bus did not carry the frame and one ACK bit"
        (at, length), = own_ack(node, begin)
        late = at + begin - node.trace_at - (len(want) - 9) * node.bit
        assert -0.1 * BIT < late < 0.6 * BIT and 0.8 * BIT < length < 1.35 * BIT, (late, length)
    dut._log.info(f"loop delay {delay}, clock {ppm} ppm: {len(cases)} frames, last ACK {late:.0f} clocks after the slot began, {length} long")


@cocotb.test()
async def test_can_receive_and_ack(dut):
    await receive_and_ack(dut, 10, 0)


@cocotb.test()
async def test_can_receive_and_ack_slow_node(dut):
    await receive_and_ack(dut, 2, 4000)


@cocotb.test()
async def test_can_receive_and_ack_fast_node_long_bus(dut):
    await receive_and_ack(dut, 40, -4000)


@cocotb.test()
async def test_can_refuses_bad_frames(dut):
    """Wrong CRC, broken stuffing, extended identifier, disturbed end of frame: refused, no ACK (except where the frame was good up to
    the ACK), the code is reported, and the next good frame is received and acknowledged."""
    host, node = await start(dut)
    rd, good, n = Reader(host), head(0x155, [1, 2, 3]), 0
    broken = on_wire(good)
    broken[20:27] = [0] * 7
    ext = stuff([0] + [1, 0] * 5 + [1, 1, 1] + [0, 1] * 9 + [0, 0, 0] + [0, 0, 0, 1] + [1, 0] * 4 + [0, 1] * 7 + [1]) + [1] * 10
    eof = on_wire(good)
    eof[-4] = 0
    delim = on_wire(head(0x155, [1, 2, 3]))
    delim[-10] = 0
    for name, wire, code, acks in (("CRC", on_wire(good, bad_crc=True), ERR_CRC, 0), ("stuffing", broken, ERR_STUFF, 0),
                                   ("extended", ext, ERR_EXT, 0), ("CRC delimiter", delim, ERR_FORM, 0), ("end of frame", eof, ERR_FORM, 1)):
        begin = len(node.trace)
        node.send(wire)
        n += 1
        fr = await rd.until(n)
        assert fr[-1] == (None, REFUSED), f"{name}: {fr[-1]}"
        assert (await host.report(1))[:2] == (0, code), f"{name}: {await host.report(1)}"
        await host.cycles(BIT * 40)
        assert len(own_ack(node, begin)) == acks, f"{name}: ACK {own_ack(node, begin)}"
        node.send(on_wire(good))
        n += 1
        fr = await rd.until(n)
        assert fr[-1] == (good, GOOD) and node.sent[-1][-9] == 0, f"after {name}: {fr[-1]}"


@cocotb.test()
async def test_can_back_to_back(dut):
    """Twelve frames with the smallest pause, 3 bits. A bad one among them costs only itself. Then a host that does not read."""
    host, node = await start(dut)
    rd, r = Reader(host), random.Random(8)
    hs = [head(r.randrange(2048), [r.randrange(256) for _ in range(r.randrange(9))]) for _ in range(12)]
    for k, h in enumerate(hs):
        node.send(on_wire(h, bad_crc=k == 5), 11 if k == 0 else 3)
    fr = await rd.until(12, 3000)
    assert fr == [(h, GOOD) if k != 5 else (None, REFUSED) for k, h in enumerate(hs)]
    assert [s[-9] for s in node.sent] == [int(k == 5) for k in range(12)], "ACK slots"
    # nobody reads for four frames: a frame that does not fit is refused, and afterwards the node works again
    for h in hs[:4]:
        node.send(on_wire(h), 3)
    while len(node.sent) < 16:
        await host.cycles(4 * BIT)
    await rd.poll()
    await host.cycles(15 * BIT)
    await rd.poll()
    assert (await host.report(1))[1] in (ERR_TIMEOUT, ERR_LOST)
    seen = rd.frames[12:]
    assert seen and all(f in hs[:4] if v == GOOD else v == REFUSED for f, v in seen) and seen[-1][1] == REFUSED, seen
    k = len(rd.frames)
    node.send(on_wire(hs[1]))
    assert (await rd.until(k + 1))[-1] == (hs[1], GOOD)


async def result(host, rd, bits=300):
    """The end of a transmission: "sent", or the error code."""
    for _ in range(bits):
        await rd.poll()
        if await host.read_fast(0) == [0]:
            return "sent"
        stopped, code, _ = await host.report(0)
        if code:
            return code
    return None


async def transmit_and_ack_check(dut, delay):
    """An acknowledged frame is reported as sent. Without an ACK: code 9, although SM1 hears the frame too. Then it is sent again."""
    host, node = await start(dut, delay)
    rd, r, n = Reader(host), random.Random(9), 0
    for size in (0, 3, 8, 1):
        h = head(r.randrange(2048), [r.randrange(256) for _ in range(size)])
        await host.write_fast(0, [len(h) - 1] + pack(h))
        assert await result(host, rd) == "sent", f"{size} bytes: {await host.report(0)}"
        n += 1
        assert node.heard[-1] == (h, 0), f"the other node heard {node.heard[-1]}"
        await host.cycles(BIT * 4)
        assert (await rd.until(n))[-1] == (h, OWN), "SM1 receives our own frame and knows it"
    h, node.acks = head(0x2A5, [0x5A, 0xFF]), False
    await host.write_fast(0, [len(h) - 1] + pack(h))
    assert await result(host, rd) == ERR_ACK
    await host.cycles(BIT * 14)
    n += 1
    assert node.heard[-1] == (h, 1), "nobody may acknowledge, our own receiver neither"
    assert (await rd.until(n))[-1] == (h, OWN)
    node.acks = True
    await host.reset_sm(1)
    await host.write_fast(0, [len(h) - 1] + pack(h))
    assert await result(host, rd) == "sent" and node.heard[-1] == (h, 0)
    # bus stuck at 1: the first 0 does not appear
    node.force = 1
    await host.write_fast(0, [len(h) - 1] + pack(h))
    assert await result(host, rd) == ERR_BIT
    assert uo_bit(dut, 0) == 1, "it let go of the bus"


@cocotb.test()
async def test_can_transmit_and_ack_check(dut):
    await transmit_and_ack_check(dut, 2)


@cocotb.test()
async def test_can_transmit_and_ack_check_long_bus(dut):
    await transmit_and_ack_check(dut, 40)


@cocotb.test()
async def test_can_arbitration_node(dut):
    """Both nodes start together. The lower identifier of the other node wins: code 5, and the chip ACKNOWLEDGES the winner's
    frame. Then it sends its own frame again. SM0 also waits while the bus is busy."""
    host, node = await start(dut)
    rd, n = Reader(host), 0
    mine = head(0x555, [0xAA, 0x55])
    for bit in (10, 4, 0):
        win = head(0x555 & ~(1 << bit), [0x12, 0x34, bit])
        await host.cycles(BIT * 14)
        await host.write_fast(0, [len(mine) - 1] + pack(mine))
        node.ready = False                                   # the other node starts with our start bit
        while uo_bit(dut, 0):
            await host.cycles(1)
        node.send(on_wire(win), 0)
        assert await result(host, rd) == ERR_ARB, f"bit {bit}: {await host.report(0)}"
        n += 1
        assert (await rd.until(n))[-1] == (win, GOOD), f"bit {bit}: {rd.frames[-1]}"
        await host.cycles(BIT * 2)
        want = on_wire(win)
        want[-9] = 0
        assert node.sent[-1] == want, "the winner's frame was disturbed or not acknowledged"
        node.ready = True
        await host.reset_sm(1)
        await host.write_fast(0, [len(mine) - 1] + pack(mine))
        assert await result(host, rd) == "sent"
        n += 1
        assert node.heard[-1] == (mine, 0) and (await rd.until(n))[-1] == (mine, OWN)
    # a busy bus: the frame waits, nothing collides
    win = head(0x700, [1] * 8)
    node.send(on_wire(win))
    await host.cycles(BIT * 30)
    await host.write_fast(0, [len(mine) - 1] + pack(mine))
    assert await result(host, rd) == "sent"
    fr = await rd.until(n + 2)
    assert fr[-2:] == [(win, GOOD), (mine, OWN)], "first the running frame, then ours"
