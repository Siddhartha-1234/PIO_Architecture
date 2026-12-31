# SPDX-FileCopyrightText: © 2026 Siddhartha
# SPDX-License-Identifier: Apache-2.0
"""The statements for the protocol units, from the text to the pins: parallel receiver, match with numbers, replay, packing in a route,
actions of an instruction (do=), frame monitor, Manchester unit, line stream. Compiled, loaded over SPI, and checked by models in Python.
"""

import random

import cocotb
from cocotb.triggers import FallingEdge

from test_images import CHIP, compile_text, do, example, loader, pack
from v3host import V3Host, Recorder, edges

HEAD = f"target {CHIP}\npin A 8 out\npin B 9 out\npin C 10 out\npin I 15 in\npin J 16 in\npin K 17 in\n"
ECHO = "program {} \nl: pull\nmov isr osr\npush\njmp l\n.end\n"


def text(body):
    return pack(compile_text(HEAD + body), body, "test")


def registers(img):
    return {a: v for a, v in img["v3"] if v}


async def begin(dut):
    host = V3Host(dut)
    await host.reset()
    dut.uio_in.value = 0
    return host


def crc(bits, width, poly, start, inverted=False):
    """The check bits behind `bits`, highest first."""
    c, top = start, (1 << width) - 1
    for b in bits:
        c = (c << 1 & top) ^ (poly if (c >> width - 1) ^ b else 0)
    c ^= top if inverted else 0
    return [c >> i & 1 for i in range(width - 1, -1, -1)]


def msb(values, width=16):
    return [v >> i & 1 for v in values for i in range(width - 1, -1, -1)]


# ---------------------------------------------------------------- more than one pin at once
@cocotb.test()
async def test_parallel_foreign_clock(dut):
    """The example: 8 data pins, a byte every 4 clocks. Only whole words while the select is low."""
    host, img = await begin(dut), example("parallel_port")
    host.set_ui(4, 1)
    await do(host, loader.bring_up(img))
    rng = random.Random(1)

    async def strobe(data):
        for b in data:
            dut.uio_in.value = b
            host.set_ui(3, 0)
            await host.cycles(2)
            host.set_ui(3, 1)
            await host.cycles(2)
        host.set_ui(3, 0)
        await host.cycles(4)
    for n in (16, 2, 3, 6):
        await strobe([0xEE, 0x11])                           # for somebody else
        data = [rng.randrange(256) for _ in range(n)]
        host.set_ui(4, 0)
        await host.cycles(4)
        await strobe(data)
        host.set_ui(4, 1)
        await host.cycles(10)
        got = await do(host, loader.read(0))
        assert got == [data[i] << 8 | data[i + 1] for i in range(0, n - 1, 2)], (n, [hex(v) for v in got])


@cocotb.test()
async def test_parallel_own_clock(dut):
    """2, 4 and 8 pins with the clock of a timer, both orders."""
    host, rng = await begin(dut), random.Random(2)
    for lanes, order in ((2, "msb"), (4, "lsb"), (4, "msb"), (8, "lsb")):
        img = text(f"edge go I rise\ntimer t burst rate=5MHz bits={32 // lanes} clk=A lead=200ns trigger=go\n"
                   f"shift s rx pin=0 pins={lanes} width=16 timer=t queue=1 order={order}\n")
        host.set_ui(3, 0)
        await do(host, loader.bring_up(img))
        groups = [rng.randrange(1 << lanes) for _ in range(32 // lanes)]
        dut.uio_in.value = groups[0]
        host.set_ui(3, 1)
        old, i = 0, 0
        for _ in range(400):
            await FallingEdge(dut.clk)
            now = int(dut.uo_out.value) & 1
            if old and not now:                              # mode 0: the next group after the falling edge
                i += 1
                dut.uio_in.value = groups[i] if i < len(groups) else 0
            old = now
        half = 16 // lanes
        want = [sum(v << lanes * (k if order == "lsb" else half - 1 - k) for k, v in enumerate(groups[p:p + half])) for p in (0, half)]
        got = await do(host, loader.read(1))
        assert i == len(groups) and got == want, (lanes, order, [hex(v) for v in got], [hex(v) for v in want])


# ---------------------------------------------------------------- numbers
@cocotb.test()
async def test_threshold(dut):
    """The example with an SPI converter: one alarm after three samples at the limit, the next one only after a sample below the lower limit."""
    host, img = await begin(dut), example("threshold")
    values = [29999, 30000, 30001, 29999, 30000, 40000, 65535, 29000, 30000, 30000, 30000, 27999, 30000, 30000, 30000, 100]
    wire = {"n": 0, "word": 0}

    async def converter():
        cs, sck = 1, 0
        while True:
            await FallingEdge(dut.clk)
            v = int(dut.uo_out.value)
            if cs and not v >> 1 & 1:
                wire["word"] = values[wire["n"]] if wire["n"] < len(values) else 0
                wire["n"] += 1
            elif sck and not v & 1:
                wire["word"] = wire["word"] << 1 & 0xFFFF
            cs, sck = v >> 1 & 1, v & 1
            host.set_ui(3, wire["word"] >> 15)
    await do(host, loader.bring_up(img))
    cocotb.start_soon(converter())
    rec, got = Recorder(dut), []
    while len(got) < len(values):
        got += await do(host, loader.read(0))
        await host.cycles(500)
    rec.on = False
    assert got[:len(values)] == values, got
    alarm, cs = edges(rec.pin(10)), [i for i, v in edges(rec.pin(9)) if not v]
    assert [v for _, v in alarm] == [1, 0, 1, 0], alarm
    assert [sum(c < i for c in cs) for i, v in alarm if v] == [7, 15], "the alarms belong to samples 7 and 15"
    assert alarm[1][0] - alarm[0][0] == alarm[3][0] - alarm[2][0] == 600, "10 us"


@cocotb.test()
async def test_compare_kinds(dut):
    """The four comparisons, with and without signs, against a model."""
    host, rng = await begin(dut), random.Random(3)
    hand = {0: 1, 0x400: 1000, 0x402: 2 | 2 << 2, 0x800: 1 | 3 << 4 | 1 << 8, 0x801: 900}       # test_numeric_compare in test_v31.py
    assert registers(text("match m queue=0 at_least=1000 count=3 rearm=900 irq=1")) == hand
    cases = [("at_least=-5 signed", lambda v: v >= -5, None), ("at_most=300 count=2 rearm=400", lambda v: v <= 300, lambda v: v >= 400),
             ("inside=-20..20 signed count=2", lambda v: -20 <= v <= 20, None), ("outside=100..200", lambda v: not 100 <= v <= 200, None),
             ("at_least=40000 rearm=39990", lambda v: v >= 40000, lambda v: v < 39990)]
    for opts, fits, again in cases:
        signed, need = "signed" in opts, 2 if "count=2" in opts else 1
        await do(host, loader.bring_up(text(f"match m queue=0 {opts} irq=1\n" + ECHO.format("sm0"))))
        near = [int(x) for x in opts.split()[0].split("=")[1].split("..")] + [399, 400, 39990] * bool(again)
        on, row, seen, want = False, 0, [], []
        for _ in range(16):
            v = rng.choice(near) + rng.choice((-1, 0, 0, 1)) if rng.random() < 0.8 else rng.randrange(-0x8000, 0x8000) if signed else rng.randrange(0x10000)
            before = on
            if on:
                on = not again(v) if again else fits(v)
                row = 0
            else:
                row = row + 1 if fits(v) else 0
                on = row >= need
            want.append(on and not before)
            await host.write_fast(0, [v & 0xFFFF])
            await host.cycles(30)
            seen.append(bool(await host.status() >> 5 & 1))
            await host.clear_irq(2)
            await host.read_fast(0)
        assert seen == want and any(want), (opts, seen, want)


# ---------------------------------------------------------------- queues
@cocotb.test()
async def test_waveform(dut):
    """The example repeats three words without a gap. With passes=3 they are sent three times, no more."""
    host = await begin(dut)
    words = [0xF0F0, 0x8001, 0x1234]
    await do(host, loader.bring_up(example("waveform", {"RATE": "6MHz"}), {0: words}))
    rec = Recorder(dut)
    await host.cycles(10 * 48 * 5)
    rec.on = False
    v = rec.pin(8)
    bits = [v[i] for i in range(edges(v)[0][0] % 10 + 5, len(v), 10)]
    once = msb(words)
    at = next(k for k in range(48) if bits[:48] == once[k:] + once[:k])
    assert all(b == once[(at + i) % 48] for i, b in enumerate(bits)), bits
    img = text("replay tx1 passes=3\nprogram sm1 out=A side=B out_shift=left autopull=16 tick=100ns\nout pins 1 side 0\nnop side 1\n.end")
    host = await begin(dut)
    rec = Recorder(dut)
    await do(host, loader.bring_up(img, {1: words}))
    await host.cycles(48 * 12 * 5)
    rec.on = False
    clock, data = rec.pin(9), rec.pin(8)
    assert [data[i] for i, up in edges(clock) if up] == once * 3
    # During a replay the queue takes no words and the status says full. (The fast write command answers "taken" all the same: docs/verification.md)
    await do(host, loader.push(1, [0xFFFF]))
    assert await host.status() >> 2 & 1 and await host.get(0x8006) == 0
    rec = Recorder(dut)
    await host.cycles(200)
    rec.on = False
    assert not edges(rec.pin(9)), "nothing more is sent"


@cocotb.test()
async def test_packing(dut):
    """Bytes become words on the way, an odd one leaves at the end of the frame; and words become bytes."""
    host = await begin(dut)
    both = ECHO.format("sm0") + ECHO.format("sm1") + "edge stop I rise\n"
    for route, words, want, late in (
            ("pack end=stop", [0x11, 0x22, 0x33, 0x44, 0x55], [0x2211, 0x4433], [0x0055]),
            ("pack high_first end=stop", [0x11, 0x22, 0x33], [0x1122], [0x3300]), ("pack", [0x11, 0x22, 0x33], [0x2211], []),
            ("unpack", [0x2211, 0x4433], [0x11, 0x22, 0x33, 0x44], []), ("unpack high_first", [0x2211, 0x4433], [0x22, 0x11, 0x44, 0x33], [])):
        host.set_ui(3, 0)
        await do(host, loader.bring_up(text(f"route rx0 -> tx1 {route}\n" + both)))
        await host.write_fast(0, words)
        await host.cycles(200)
        assert await do(host, loader.read(1)) == want, route
        host.set_ui(3, 1)
        await host.cycles(60)
        assert await do(host, loader.read(1)) == late, route


# ---------------------------------------------------------------- actions of an instruction
@cocotb.test()
async def test_pulse_watch(dut):
    """ALIVE stays high while pulses come within the time, and the chip counts them."""
    host, img = await begin(dut), example("pulse_watch", {"HOLD": "2us"})
    await do(host, loader.bring_up(img))
    rec = Recorder(dut)

    async def pulse(gap):
        host.set_ui(3, 1)
        await host.cycles(5)
        host.set_ui(3, 0)
        await host.cycles(gap - 5)
    for gap in (100,) * 6 + (300,) + (150,) * 3:
        await pulse(gap)
    await host.cycles(300)
    rec.on = False
    e = edges(rec.pin(8))
    long = [b[0] - a[0] for a, b in zip(e[::2], e[1::2])]
    assert len(long) == 4 and abs(long[0] - 720) < 8 and all(n == 122 for n in long[1:]), (long, "7 pulses hold it, then one for each. The program starts the timer 2 clocks after the edge")
    assert await do(host, loader.read_v3(loader.ST["sm0_count"])) == 10
    img = text("program sm0\nset x 4\nl: jmp x-- l do=up\nnop do=down\nh: jmp h\n.end\nprogram sm1\nset x 4\nl: jmp x-- l do=up\nnop do=clear\nldi x 5 do=up\nh: jmp h\n.end")
    await do(host, loader.bring_up(img))
    await host.cycles(60)
    assert [await do(host, loader.read_v3(loader.ST[f"sm{i}_count"])) for i in (0, 1)] == [4, 1]


# ---------------------------------------------------------------- the frame monitor
async def clocked(host, bits):
    for b in bits:
        host.set_ui(4, b)
        await host.cycles(4)
        host.set_ui(3, 1)
        await host.cycles(4)
        host.set_ui(3, 0)


@cocotb.test()
async def test_frame_check(dut):
    """The example shows GOOD for a right frame and BAD for one wrong bit, after a false start pattern."""
    host, img = await begin(dut), example("frame_check")
    data = msb(b"12345678", 8)
    for wrong in (None, 0, 40, 71):
        frame = data + crc(data, 8, 0x07, 0)
        if wrong is not None:
            frame[wrong] ^= 1
        await do(host, loader.bring_up(img))
        await clocked(host, msb([0xA55B, 0x00A5, 0x5AFF], 16)[:24] + msb([0xA55A]) + frame[:-1])
        await host.cycles(30)
        assert int(dut.uo_out.value) >> 1 & 3 == 0, "not before the last bit"
        await clocked(host, frame[-1:])
        await host.cycles(30)
        assert int(dut.uo_out.value) >> 1 & 3 == (1 if wrong is None else 2), wrong
        r = await do(host, loader.monitor_result())
        assert r == dict(ok=wrong is None, synced=True, done=True, wrong=wrong is not None, bits=72), r


@cocotb.test()
async def test_monitor_of_a_program(dut):
    """A program receives, the monitor checks a CRC-32 of the same bits: twice the width of the CRC unit of the program. Every 'crc start' is a new frame."""
    host = await begin(dut)
    img = text("edge tick I rise\nguard 1 event=tick\nmonitor fcs from=sm0 bits=32 crc=32:0x04C11DB7:0xFFFFFFFF:inverted\n"
               "counter good up=fcs.done down=fcs.error end=1000\n"
               "program sm0 in=J in_shift=left autopush=16 crc=16:0x1021:0 crc_pins\nstart:\nset x 31\nset y 31\ncrc start\n"
               "a: in pins 1 guard=1\njmp x-- a\nb: in pins 1 guard=1\njmp y-- b\n.end")
    assert dict(img["v3"])[0x100B] == 0xC704 and dict(img["v3"])[0x100A] == 0xDD7B, "the known constant of CRC-32"
    await do(host, loader.bring_up(img))
    for n, wrong in enumerate((False, True, False, False)):
        words = [0x1234 + n, 0xFF00]
        frame = msb(words)
        frame += crc(frame, 32, 0x04C11DB7, 0xFFFFFFFF, True)
        frame[7] ^= wrong
        await clocked(host, frame)
        await host.cycles(20)
        r = await do(host, loader.monitor_result()) if n == 3 else None          # reading in the middle of the clocks is not possible here
        got = await do(host, loader.read(0))
        assert len(got) == 4 and (got[:2] == words) != wrong, got
    assert r is not None
    assert await do(host, loader.read_v3(loader.ST["counter0"])) == 3, "four frames, one of them wrong: 4 up, 1 down in the same clock as an up"


# ---------------------------------------------------------------- Manchester code
def halves(bits, rise):
    return [b if k == rise else 1 - b for b in bits for k in (0, 1)]


@cocotb.test()
async def test_dali(dut):
    """The example at a higher rate: start bit and 16 bits go out, the answer of 8 bits comes in, then the next frame."""
    host, img, half = await begin(dut), example("dali", {"RATE": "500kbaud"}), 60
    host.set_ui(3, 1)
    await do(host, loader.bring_up(img))
    for request, answer in (([0x01, 0x90], 0xC5), ([0xFE, 0x55], 0x00)):
        rec = Recorder(dut)
        assert await do(host, loader.push(0, request)) == 2
        await host.cycles(half * 34 + 600)
        v = rec.pin(8)
        rec.on = False
        first = edges(v)[0][0]
        assert v[0] == 1 and [v[first + k * half + half // 2] for k in range(36)] == halves([1] + msb(request, 8), 1) + [1, 1], "idle is high"
        await host.cycles(half * 3)
        for lv in halves([1] + msb([answer], 8), 1):
            host.set_ui(3, lv)
            await host.cycles(half + random.Random(answer).choice((-5, 5)))
        host.set_ui(3, 1)
        await host.cycles(half * 9)
        assert await do(host, loader.read(0)) == [answer]
        r = await do(host, loader.manchester_result())
        assert r == dict(bits=8, wrong=False, busy=False, listening=False), r


@cocotb.test()
async def test_manchester_receive(dut):
    """Every combination of idle level, code and first bit: the compiler decides if the first edge is the beginning or the middle of a bit."""
    host, half = await begin(dut), 16
    for n in range(8):
        idle, rise, first = n & 1, n >> 1 & 1, n >> 2
        order = ("msb", "lsb")[(n ^ n >> 1) & 1]
        img = text(f"manchester m rx pin=I rate=1.875MHz width=8 idle={idle} one={('fall', 'rise')[rise]} first={first} order={order} queue=1 "
                   + ("bits=16" if n & 1 else ""))
        host.set_ui(3, idle)
        await do(host, loader.bring_up(img))
        for w in (0x2B3A, 0x7F01):
            bits = [first] + msb([w])[1:]
            for lv in halves(bits, rise):
                host.set_ui(3, lv)
                await host.cycles(half)
            host.set_ui(3, idle)
            await host.cycles(half * 6)
            got = await do(host, loader.read(1))
            want = [sum(b << (k if order == "lsb" else 7 - k) for k, b in enumerate(bits[p:p + 8])) for p in (0, 8)]
            assert got == want, (idle, rise, first, order, [hex(v) for v in got], [hex(v) for v in want])
            assert not (await do(host, loader.manchester_result()))["wrong"]


# ---------------------------------------------------------------- the line stream
def unstuff(bits, n):
    """The first n data bits. Behind them the line does not change, which would be ones without end."""
    out, ones = [], 0
    for b in bits:
        if len(out) == n:
            break
        if ones == 5:
            assert b == 0, "stuff bit"
            ones = 0
            continue
        out.append(b)
        ones = ones + 1 if b else 0
    return out


@cocotb.test()
async def test_nrzi_frame(dut):
    """The example: two frames from one queue. NRZI, stuffing and CRC are checked by a receiver in Python."""
    frames = [[0x7FFF, 0xFC1F, 0x55AA], [0x0001, 0xF83F, 0xFFFF]]
    for rate, clocks in (("5MHz", 12), ("20MHz", 3)):
        host, img = await begin(dut), example("nrzi_frame", {"RATE": rate})
        rec = Recorder(dut)
        await do(host, loader.bring_up(img, {0: frames[0]}))
        await host.cycles(clocks * 100)
        end = len(rec.rows)
        await do(host, loader.push(0, frames[1]))            # SPI needs 128 clocks for a word
        await host.cycles(clocks * 100)
        rec.on = False
        v = rec.pin(8)
        late = await do(host, loader.read_v3(loader.ST["more_events"])) >> 5 & 1
        assert late == (clocks * 16 < 128), "a word that comes too late is reported"
        for part, frame in ((v[:end], frames[0]), (v[end:], frames[1]))[:1 if late else 2]:
            at = edges(part)[0][0]                           # the first bit is a 0: a change
            lv = [1 - part[at]] + [part[i] for i in range(at + clocks // 2, at + clocks * 80, clocks)]
            got = unstuff([int(a == b) for a, b in zip(lv, lv[1:])], 64)
            want = msb(frame)
            want += crc(want, 16, 0x1021, 0xFFFF)
            assert got == want, (rate, frame)


@cocotb.test()
async def test_stream_kinds(dut):
    """A pair, lowest bit first, bytes, an inverted CRC-8, and the shortest bits. Then a pin that a program has switched on, with idle high."""
    for rate, clocks in (("20MHz", 3), ("15MHz", 4), ("1MHz", 60)):
        host = await begin(dut)                              # both pins low
        img = text(f"stream s tx diff sm=1 pin=A bit_rate={rate} width=8 order=lsb queue=1 crc=8:0x07:0xFF:inverted\ncounter n up=s.done end=9\n")
        rec = Recorder(dut)
        data = [0x81, 0x3C, 0xFF, 0x00, 0x55]
        await do(host, loader.bring_up(img, {1: data}))
        await host.cycles(clocks * 60)
        rec.on = False
        a, b = rec.pin(8), rec.pin(9)
        at = edges(b)[0][0] if edges(b)[0][0] < edges(a)[0][0] else edges(a)[0][0]
        want = [w >> i & 1 for w in data for i in range(8)]
        want += crc(want, 8, 0x07, 0xFF, True)
        got = [(a[at + k * clocks + clocks // 2], b[at + k * clocks + clocks // 2]) for k in range(48)]
        assert got == [(x, 1 - x) for x in want], (rate, got)
        assert await do(host, loader.read_v3(loader.ST["counter0"])) == 1
        assert await do(host, loader.read_v3(loader.ST["more_events"])) & 1 << 5 == 0, "no error of the line unit"
    img = text("pin X 3 inout\nstream s tx sm=0 pin=X bit_rate=5MHz bits=16\nprogram sm0 set=X\nset pins 1\nset pindirs 1\nh: jmp h\n.end")
    host = await begin(dut)
    rec = Recorder(dut)
    await do(host, loader.bring_up(img))
    await host.cycles(50)
    await do(host, loader.push(0, [0x5A0F]))
    await host.cycles(300)
    rec.on = False
    v, oe = rec.pin(3), rec.oe(3)
    on = edges(oe)
    assert len(on) == 1 and v[on[0][0]] == 1, "high before the direction changes"
    at = next(i for i, lv in edges(v) if not lv)
    assert [v[at + k * 12 + 6] for k in range(16)] == msb([0x5A0F])
