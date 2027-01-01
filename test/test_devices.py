# SPDX-FileCopyrightText: © 2026 Siddhartha
# SPDX-License-Identifier: Apache-2.0
"""Sixteen more protocols from the text in examples/ to the pins. The other side of each wire is a small model of the device, written in Python.

Compiled, loaded over SPI, and checked in both directions where the protocol has two. The first twelve programs also passed on the FPGA board. The models know the
protocol as we know it: a mistake in our understanding would be in both. No model is a real device.
"""

import cocotb
from cocotb.triggers import First, Timer, with_timeout
from cocotb.utils import get_sim_time

from test_images import do, example, loader
from v3host import V3Host


class Board:
    """Pins 0-7 with pull-ups, the device can pull them low. Pins 15-19 are driven by the device."""

    def __init__(self, dut, name, tick=None, faster=1):
        """tick: of the text, in us. faster: chip and device both run this much faster than in real life, so that a test takes seconds.
        The program counts ticks, and the tick is a constant in the text, so the program words are the same."""
        self.dut, self.host, self.low, self.line, self.ui, self.faster = dut, V3Host(dut), 0, 0xFF, {}, faster
        self.image = example(name, {"TICK": f"{tick / faster:.6f}us"} if tick else None)
        self.fresh = True

    async def begin(self, device=None):
        """Loads the program and starts the device just before it. Returns the device's task."""
        if self.fresh:
            await self.host.reset()
            for pin, v in self.ui.items():
                self.drive(pin, v)
            cocotb.start_soon(self.wires())
            self.fresh = False
        task = cocotb.start_soon(device) if device else None
        await do(self.host, loader.bring_up(self.image))
        return task

    async def us(self, t):
        await us(t / self.faster)

    async def react(self):
        await self.us(0.6)                                   # no device answers at once

    def resolve(self):
        d = self.dut
        oe, out = int(d.uio_oe.value), int(d.uio_out.value)
        assert not oe & out, "an open-drain line was driven high"
        self.line = 0xFF & ~oe & ~self.low
        d.uio_in.value = self.line

    async def wires(self):
        while True:
            self.resolve()
            await First(self.dut.uio_oe.value_change, self.dut.uio_out.value_change)

    def pull(self, pin, low):
        self.low = self.low & ~(1 << pin) | bool(low) << pin
        self.resolve()

    def drive(self, pin, v):
        self.ui[pin] = v
        self.host.set_ui(pin - 12, v)

    def level(self, pin):
        return self.line >> pin & 1 if pin < 8 else int(self.dut.uo_out.value) >> pin - 8 & 1 if pin < 15 else self.ui.get(pin, 0)

    async def wait(self, pin, level, us=5000):
        end = now() + us / self.faster
        while self.level(pin) != level:
            sig = (self.dut.uo_out,) if pin > 7 else (self.dut.uio_oe, self.dut.uio_out)
            left = end - now()
            if left <= 0:
                return False
            await First(*(s.value_change for s in sig), Timer(max(1, round(left * 1000)), "ns"))
            await Timer(1, "ns")
        return True

    async def edge(self, pin, rising, us=5000):
        return await self.wait(pin, not rising, us) and await self.wait(pin, int(rising), us)

    async def error(self, sm=0):
        return (await self.host.xfer([0x08, sm, 0, 0]))[2] & 31


async def take(b, n, limit, sm=0):
    """n words from the receive queue, or what came within `limit` us or before the program stopped with an error."""
    got, end, last = [], now() + limit, False
    while len(got) < n and not last:
        last = now() > end or await b.error(sm)
        got += await do(b.host, loader.read(sm))
        await us(2)
    return got


def now():
    return get_sim_time("ns") / 1000


async def us(t):
    await Timer(max(1, round(t * 1000)), "ns")


def msb(value, n):
    return [value >> n - 1 - i & 1 for i in range(n)]


def number(bits):
    return int("".join(map(str, bits)), 2)


def words(bits, invert=False):
    """Bits, first one highest, as words of 16."""
    bits = [b ^ invert for b in bits]
    return [number((bits[i:i + 16] + [0] * 16)[:16]) for i in range(0, len(bits), 16)]


def crc(bits, width, poly, start=0):
    c = start
    for b in bits:
        c = (c << 1 & (1 << width) - 1) ^ (poly if c >> width - 1 ^ b else 0)
    return c


async def both(b, data, n, sm=0, limit=60000):
    """Sends words and reads n words at the same time, as a host must when a frame is longer than the queues."""
    got, stop = [], now() + limit
    while (data or len(got) < n) and now() < stop:
        if data:
            data = data[await do(b.host, loader.push(sm, data)):]
        got += await do(b.host, loader.read(sm))
        await us(20)
    return got


# ---------------------------------------------------------------- the chip makes the clock
@cocotb.test()
async def test_hx711(dut):
    b, samples, seen = Board(dut, "hx711", 1, 5), [0x123456, 0xFEDCBA, 0x7FFFFF, 0x800001], []

    async def device():
        for s in samples:
            b.drive(16, 1)
            await b.us(100)
            b.drive(16, 0)                                   # ready
            n = 0
            while n < 25:
                await b.wait(9, 1)
                up = now()
                await b.react()
                n += 1
                b.drive(16, s >> 24 - n & 1 if n < 25 else 1)
                await b.wait(9, 0)
                assert (now() - up) * b.faster < 50, "the HX711 would go to sleep"
            seen.append(n)
        assert not await b.wait(9, 1, 200), "a 26th clock would choose another gain"
    b.drive(16, 1)
    task = await b.begin(device())
    got = await take(b, 8, 6000)
    await with_timeout(task, 1000, "us")
    assert [h << 8 | v & 255 for h, v in zip(got[::2], got[1::2])] == samples, [hex(v) for v in got]
    assert seen == [25] * 4


@cocotb.test()
async def test_pdm(dut):
    b, bits = Board(dut, "pdm", 1, 5), []
    acc = 0
    for _ in range(64):                                      # 70 % ones, as a sigma-delta converter makes them
        acc += 7
        bits.append(int(acc >= 10))
        acc -= 10 * bits[-1]
    b.drive(16, 0)

    async def device():
        for v in bits:
            await b.edge(9, True)
            await b.react()
            b.drive(16, v)
    await b.begin(device())
    got = await take(b, 4, 2000)
    assert got == words(bits), [hex(v) for v in got]
    assert not await b.edge(9, True, 100), "stops after 64 bits"


@cocotb.test()
async def test_i2s(dut):
    b, data, seen = Board(dut, "i2s", 1, 5), [0x1234, 0xA5F0, 0x8001, 0x7FFE, 0xFFFF, 0x0000], []

    async def device():
        while len(seen) < 16 * len(data):
            await b.edge(8, True)
            seen.append((b.level(9), b.level(10)))
    task = await b.begin(device())
    assert await do(b.host, loader.push(0, data)) == len(data)
    await with_timeout(task, 4000, "us")
    assert words([d for _, d in seen]) == data
    side = [w for w, _ in seen]                              # WS changes with the last bit of the word before
    assert side == [(i + 1) // 16 % 2 for i in range(len(side))], side


@cocotb.test()
async def test_biss_c(dut):
    b = Board(dut, "biss_c", 1, 5)

    async def device(bits):
        n = 0
        while n < 4 + len(bits):                             # loading the program can look like a request: after 100 us of silence it is ready again
            b.drive(16, 1)
            await b.edge(9, False)
            n = 0
            while await b.edge(9, True, 100):
                await b.react()
                n += 1                                       # 2 clocks "busy", the start bit, then CDS and the data
                b.drive(16, 0 if n < 3 else 1 if n == 3 else bits[n - 4] if n - 4 < len(bits) else 0)
            await b.us(20)
        b.drive(16, 1)
    b.drive(16, 1)
    for position, wrong in ((0x2ABCDEF, None), (1, 0), (0x3FFFFFF, None), (0x1555555, 25), (0x2ABCDEF, 30), (0, None)):
        data = msb(position, 26) + [1, 1]
        frame = data + msb(crc(data, 6, 0x03) ^ 0x3F, 6)
        sent = [v ^ (i == wrong) for i, v in enumerate(frame)]
        task = await b.begin(device([0] + sent))
        got, code = await take(b, 3, 300), await b.error()
        await with_timeout(task, 2000, "us")
        full = words([0] + sent)[:2]
        assert got == (full + [number(sent[-3:])] if wrong is None else full), (hex(position), wrong, got)
        assert code == (0 if wrong is None else 2), (wrong, code)


# ---------------------------------------------------------------- one or two open-drain lines
@cocotb.test()
async def test_sht1x(dut):
    b, seen = Board(dut, "sht1x", 1, 5), []

    async def device(reading, damage):
        while True:                                          # start: DATA falls and rises while SCK is high
            await b.wait(0, 0)
            if b.level(9):
                break
            await b.wait(0, 1)
        await b.edge(9, True)
        assert await b.wait(0, 1) and b.level(9), "the second half of the start"
        await b.wait(9, 0)
        command = 0
        for _ in range(8):
            await b.edge(9, True)
            command = command << 1 | b.level(0)
        seen.append(command)
        check = crc(msb(command, 8) + msb(reading, 16), 8, 0x31)
        await b.wait(9, 0)
        await b.react()
        b.pull(0, 1)                                         # heard
        await b.edge(9, False)
        await b.react()
        b.pull(0, 0)
        await b.us(300)                                      # measuring
        answer = msb(reading, 16) + msb(check, 8)[::-1]
        answer = [v ^ (i == damage) for i, v in enumerate(answer)]
        for i in range(0, 24, 8):
            for v in answer[i:i + 8]:
                b.pull(0, not v)
                await b.edge(9, False)
                await b.react()
            b.pull(0, 0)
            await b.wait(9, 1)
            assert b.level(0) == (i == 16), "the chip answers after the first two bytes only"
            await b.edge(9, False)
            await b.react()
    for command, reading, damage, want in ((3, 0x18CA, None, 0), (3, 0x18CA, 11, 2), (5, 0x0631, None, 0), (3, 0x18CA, 20, 2), (3, 0, "nobody", 8)):
        task = await b.begin(device(reading, damage) if damage != "nobody" else None)
        assert await do(b.host, loader.push(0, [command << 8])) == 1
        got = await take(b, 1, 300)
        assert await b.error() == want
        assert got == ([] if want else [reading]), (damage, got)
        if task:
            await with_timeout(task, 1000, "us")
    assert seen == [3, 3, 5, 3]


@cocotb.test()
async def test_unio(dut):
    """Reads three bytes of an 11AA010 from address 10: standby pulse, start header, address, command, two address bytes, data."""
    b, memory, half = Board(dut, "unio", 1, 10), [0xA5, 0x3C, 0x00, 0xFF], 5
    send = [1] * 16 + [0]
    place = {}

    def code(bits):
        return [h for v in bits for h in ((0, 1) if v else (1, 0))]
    send += code(msb(0x55, 8) + [1]) + [1, 1]
    for name, v in (("device", 0xA0), ("read", 0x03), ("high", 0), ("low", 0x10)):
        send += code(msb(v, 8) + [1])
        place[name] = len(send)
        send += [1, 1]
    for i in range(3):
        place[i] = len(send)
        send += [1] * 16 + code([i < 2])
        place["s" + str(i)] = len(send)
        send += [1, 1]
    send += [1] * (-len(send) % 16)
    heard = []

    async def device():
        await b.wait(0, 1)
        begin = now()
        await b.wait(0, 0)
        assert (now() - begin) * b.faster > 600, "standby pulse"
        t0 = now()

        async def at(k):
            await us(t0 + k * half - now())

        async def listen(k, n):
            v = []
            for i in range(n):
                await at(k + 2 * i + 0.5)
                first = b.level(0)
                await at(k + 2 * i + 1.5)
                assert b.level(0) != first, "Manchester code"
                v.append(b.level(0))
            return v

        async def say(k, halves):
            for i, h in enumerate(halves):
                await at(k + i)
                await b.us(1)
                b.pull(0, not h)
            await at(k + len(halves))
            b.pull(0, 0)
        k = 1
        heard.append(number((await listen(k, 9))[:8]))
        k += 20
        for _ in range(4):
            heard.append(number((await listen(k, 9))[:8]))
            await say(k + 18, (0, 1))                        # "heard it"
            k += 20
        i, more = heard[4] - 0x10, 1
        while more:
            await say(k, code(msb(memory[i], 8)))
            more = (await listen(k + 16, 1))[0]
            await say(k + 18, (0, 1))
            k, i = k + 20, i + 1
        heard.append(i)
    task = await b.begin(device())
    data = words(send)
    got = await both(b, data, len(data))
    await with_timeout(task, 1000, "us")
    assert heard == [0x55, 0xA0, 0x03, 0x00, 0x10, 3], heard
    bits = [v for w in got for v in msb(w, 16)]
    assert [number(bits[place[i] + 1:place[i] + 17:2]) for i in range(3)] == memory[:3]
    assert all(bits[place[k]:place[k] + 2] == [0, 1] for k in place if isinstance(k, str)), "every answer of the memory"


@cocotb.test()
async def test_i3c(dut):
    """The example of the text: broadcast address, then RSTDAA with its parity bit."""
    b, seen = Board(dut, "i3c", 1, 2), {}

    async def device(answers):
        await b.wait(0, 0)
        assert b.level(1), "START: SDA falls while SCL is high"
        head = []
        for _ in range(8):
            await b.edge(1, True)
            head.append(b.level(0))
        await b.wait(1, 0)
        await b.react()
        b.pull(0, answers)
        await b.edge(1, False)
        await b.react()
        b.pull(0, 0)
        rest = []
        for _ in range(9):
            await b.edge(1, True)
            rest.append(b.level(0))
        await b.edge(1, True)
        stop = not b.level(0) and await b.wait(0, 1) and b.level(1)
        seen.update(head=number(head), command=number(rest[:8]), parity=sum(rest) & 1, stop=stop)
    for answers in (1, 0):
        task = await b.begin(device(answers))
        assert await do(b.host, loader.push(0, [0x0008, 0x0300, 0x8008, 0xF900])) == 4
        got = await take(b, 2, 1000)
        await with_timeout(task, 1000, "us")
        assert seen == dict(head=0xFC, command=0x06, parity=1, stop=1), seen
        assert got == [0xFC << 1 | (not answers), 0x06 << 1 | 1], [hex(v) for v in got]


def command(index, argument):
    head = [0, 1] + msb(index, 6) + msb(argument, 32)
    return head + msb(crc(head, 7, 0x09), 7) + [1]


@cocotb.test()
async def test_sd_card(dut):
    """Wakes a card up: 96 clocks, CMD0, CMD8, CMD55, ACMD41. The words of the example text are the same as here."""
    b, seen = Board(dut, "sd_card", 1, 10), []
    answers = {8: 0x1AA, 55: 0x120, 41: 0xC0FF8000}

    async def device():
        idle = 0
        while len(seen) < 4:
            await b.edge(8, True, 50000)
            if b.level(0):
                idle += 1
                continue
            bits = [0]
            while len(bits) < 48:
                await b.edge(8, True)
                bits.append(b.level(0))
            if not seen:
                assert idle >= 74, "a card needs 74 clocks before the first command"
            assert bits[1] == 1 and crc(bits[:40], 7, 0x09) == number(bits[40:47]) and bits[47], "CRC-7"
            index = number(bits[2:8])
            seen.append((index, number(bits[8:40])))
            if index:
                head = [0, 0] + msb(index if index != 41 else 63, 6) + msb(answers[index], 32)
                reply = head + (msb(crc(head, 7, 0x09), 7) if index != 41 else [1] * 7) + [1]
                await b.edge(8, False)
                await b.edge(8, False)
                await b.react()
                for v in reply:
                    b.pull(0, not v)
                    await b.edge(8, False)
                    await b.react()
                b.pull(0, 0)
    task = await b.begin(device())
    send = [0, 0, 0, 0] * 2
    assert crc(command(0, 0)[:40], 7, 0x09) << 1 | 1 == 0x95, "known value from the SD specification"
    wake = [0] + words(command(0, 0), True) + [47] + words(command(8, 0x1AA), True)
    assert wake == [0, 0xBFFF, 0xFFFF, 0xFF6A, 0x2F, 0xB7FF, 0xFFFE, 0x5578], "the example in the text"
    got = await both(b, send + wake, 3)
    for c in (command(55, 0), command(41, 0x40FF8000)):
        got += await both(b, [47] + words(c, True), 3)
    await with_timeout(task, 1000, "us")
    assert seen == [(0, 0), (8, 0x1AA), (55, 0), (41, 0x40FF8000)], seen
    assert got[:3] == [0x0800, 0x0001, 0xAA13]
    for k, index in enumerate((8, 55, 63)):
        bits = [v for w in got[3 * k:3 * k + 3] for v in msb(w, 16)]
        assert number(bits[2:8]) == index and number(bits[8:40]) == list(answers.values())[k]


# ---------------------------------------------------------------- the device makes the clock
@cocotb.test()
async def test_camera(dut):
    b, picture = Board(dut, "camera"), [0x10 * r + 0x23 * c + 1 & 0xFF for r in range(2) for c in range(6)]

    async def pixel(v, half=0.1):                            # 5 MHz
        b.low = ~v & 0xFF
        b.resolve()
        await us(half)
        b.drive(15, 1)
        await us(half)
        b.drive(15, 0)
    for p in (15, 16, 17):
        b.drive(p, 0)
    await b.begin()
    b.drive(16, 1)
    await pixel(0x77)                                        # the end of an old picture
    b.drive(16, 0)
    b.drive(17, 1)
    await us(2)
    b.drive(17, 0)
    await us(2)
    for r in range(2):
        await pixel(0xAA)                                    # between the lines
        b.drive(16, 1)
        for v in picture[6 * r:6 * r + 6]:
            await pixel(v)
        b.drive(16, 0)
        await pixel(0x55)
    got = await take(b, 6, 50)
    assert got == [picture[i] << 8 | picture[i + 1] for i in range(0, 12, 2)], [hex(v) for v in got]


@cocotb.test()
async def test_quadrature(dut):
    b, state, position = Board(dut, "quadrature"), 0, 0
    b.drive(15, 0)
    b.drive(16, 0)
    await b.begin()
    ring = [0, 2, 3, 1]                                      # A + 2 x B, forward

    async def where():
        await us(2)
        got = await do(b.host, loader.read(0))
        got = (got + await do(b.host, loader.read(0)))[-1]
        return got - 0x10000 if got > 0x7FFF else got
    for steps in (41, -60, 7, 0, -1):
        for _ in range(abs(steps)):
            state = ring[(ring.index(state) + (1 if steps > 0 else -1)) % 4]
            b.drive(15, state & 1)
            b.drive(16, state >> 1)
            await us(0.5)
        position += steps
        assert await where() == position, (steps, position)
    assert not (await b.host.xfer([0x06, 0]))[1] & 0x10
    state ^= 3                                               # both at once: a step was lost
    b.host.set_ui(3, state & 1)
    b.host.set_ui(4, state >> 1)
    await us(1)
    assert await where() == position and (await b.host.xfer([0x06, 0]))[1] & 0x10, "flag 0, and the position stays"


FLAG = [0, 1, 1, 1, 1, 1, 1, 0]


def fcs(data):
    c = 0xFFFF
    for v in data:
        for i in range(8):
            c = c >> 1 ^ (0x8408 if (c ^ v >> i) & 1 else 0)
    return [~c & 255, ~c >> 8 & 255]


def stuffed(data):
    out, run = [], 0
    for v in (v >> i & 1 for v in data for i in range(8)):
        out.append(v)
        run = run + 1 if v else 0
        if run == 5:
            out.append(0)
            run = 0
    return out


@cocotb.test()
async def test_hdlc(dut):
    """Both directions at the same time. Received: good, wrong FCS, broken off, good. Two frames share one flag."""
    b, a, c, e = Board(dut, "hdlc"), [0xFF, 0x03, 0x7E, 0x1F], [0x55, 0xAA], [0x01, 0xFC, 0x3F]
    bad = fcs(c)
    bad[0] ^= 0x10
    wire = (FLAG + stuffed(a + fcs(a)) + FLAG + stuffed(c + bad) + FLAG + stuffed([0x42]) + [1] * 9 + FLAG + FLAG + stuffed(e + fcs(e)) + FLAG)
    b.drive(15, 1)
    await b.begin()

    async def other_side():
        await us(50)
        for v in wire:
            b.drive(15, v)
            await us(9.98)                                   # its clock is 0.2 % fast
        b.drive(15, 1)
    line, on = [], [True]

    async def listen():
        await b.wait(8, 0, 2000)
        await us(5)
        while on[0]:
            line.append(b.level(8))
            await us(10)
    send = [0x7E, 0xFF, 0x00, 0x5A]
    bits = [v >> i & 1 for v in send for i in range(8)]
    cocotb.start_soon(listen())
    task = cocotb.start_soon(other_side())
    assert await do(b.host, loader.push(0, [len(bits) - 1] + words(bits))) == 3
    got = []
    while not task.done():
        got += await do(b.host, loader.read(1))
        await us(40)
    await us(50)
    got += await do(b.host, loader.read(1))
    on[0] = False
    frames, data = [], []
    for w in got:
        if w & 255:
            frames.append((data if w == 3 else data[:-2], w))
            data = []
        else:
            data.append(w >> 8)
    assert frames == [(a, 1), (c, 2), ([0x42] if len(frames[2][0]) else [], 3), (e, 1)], frames
    want = FLAG + stuffed(send + fcs(send)) + FLAG
    assert line[:len(want)] == want and set(line[len(want):]) == {1}
    assert len(await do(b.host, loader.read(0))) == 1, "told the host once"


# ---------------------------------------------------------------- receivers of pulses
async def pulses(b, first, times, pin=15):
    level = first
    for t in times:
        b.drive(pin, level)
        await b.us(t)
        level ^= 1
    b.drive(pin, level)


def nec(address, order, stop=32):
    data = [address, ~address & 255, order, ~order & 255]
    out = [9000, 4500]
    for i in range(stop):
        out += [562.5, 1687.5 if data[i // 8] >> i % 8 & 1 else 562.5]
    return out + [562.5]


@cocotb.test()
async def test_nec(dut):
    """A frame, the repeat code, a short flash, a broken frame, and remotes with a clock 4 % off."""
    b = Board(dut, "nec", 56.25, 100)
    b.drive(15, 1)
    await b.begin()
    await b.us(1000)
    for times, want in ((nec(0x34, 0xA2), [0xCB34, 0x5DA2]), ([9000, 2250, 562.5], [0xFFFF]), ([1000], []), (nec(0x12, 0x40, 20), []),
                        ([t * 1.04 for t in nec(0x10, 0x55)], [0xEF10, 0xAA55]), ([t * 0.96 for t in nec(0xFF, 0)], [0x00FF, 0xFF00])):
        await pulses(b, 0, times)
        await b.us(10000)
        assert await do(b.host, loader.read(0)) == want, (len(times), want)


@cocotb.test()
async def test_sirc(dut):
    b = Board(dut, "sirc", 60, 100)
    b.drive(15, 1)
    await b.begin()
    await b.us(1000)
    for speed in (1, 1.1, 0.9):
        for value in (5 << 7 | 21, 0xFFF, 0, 1 << 11):
            times = [2400, 600] + [t for i in range(12) for t in (1200 if value >> i & 1 else 600, 600)]
            await pulses(b, 0, [t * speed for t in times[:-1]])
            await b.us(10000)
            assert await do(b.host, loader.read(0)) == [value], (speed, value)


@cocotb.test()
async def test_rc5(dut):
    b = Board(dut, "rc5", 88.9, 100)
    b.drive(15, 1)
    await b.begin()
    for speed in (1, 1.015, 0.985):
        for value in (0x3000 | 5 << 6 | 12, 0x3FFF, 0x3000, 0x3AAA)[:4 if speed == 1 else 2]:
            for v in msb(value, 14):                         # light (low) in the second half is a 1
                for h in ((1, 0) if v else (0, 1)):
                    b.drive(15, h)
                    await b.us(889 * speed)
            b.drive(15, 1)
            await b.us(10000)
            assert await do(b.host, loader.read(0)) == [value], (speed, hex(value))


@cocotb.test()
async def test_cec(dut):
    """A poll of one block, then a message of three blocks."""
    b = Board(dut, "cec", 50, 100)
    b.drive(15, 1)
    await b.begin()
    await b.us(1000)
    for blocks in ([0x40], [0x4F, 0x82, 0x10], [0x05, 0x44, 0x41]):
        want = [v << 2 | (i == len(blocks) - 1) << 1 | (i == 1) for i, v in enumerate(blocks)]
        times = [3700, 800]
        for w in want:
            for v in msb(w, 10):
                times += [600, 1800] if v else [1500, 900]
        await pulses(b, 0, times)
        await b.us(10000)
        assert await do(b.host, loader.read(0)) == want, blocks


@cocotb.test()
async def test_sent(dut):
    """Starts in the middle of a frame, then frames without a pause, a disturbance, and sensors with a clock 1 % off."""
    b, frames = Board(dut, "sent", 1, 5), [[0, 1, 2, 3, 4, 5, 6, 7], [15] * 8, [0] * 8, [8, 15, 0, 14, 1, 13, 2, 12], [3, 3, 3, 0, 15, 0, 15, 9]]
    b.drive(15, 1)
    await b.begin()
    await b.us(1000)

    async def frame(numbers, speed=1, begin=True):
        for t in ([168] if begin else []) + [36 + 3 * n for n in numbers]:
            await pulses(b, 0, [9 * speed, (t - 9) * speed])
    for speed in (1, 1.01, 0.99):
        sent = frames + frames[:2]
        reader = cocotb.start_soon(both(b, [], 2 * len(sent), limit=1500))
        await frame([7, 15, 9], speed, begin=False)          # the program starts too late for this one
        for f in frames:
            await frame(f, speed)
        await pulses(b, 0, [9, 300, 3, 40])                  # a sensor stops and starts
        for f in frames[:2]:
            await frame(f, speed)
        await pulses(b, 0, [9])
        await b.us(300)
        got = await reader
        want = [w for f in sent for w in words([v for n in f for v in msb(n, 4)])]
        assert got == want, (speed, " ".join(f"{v:04X}" for v in got))
