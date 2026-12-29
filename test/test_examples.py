# SPDX-FileCopyrightText: © 2026 Siddhartha
# SPDX-License-Identifier: Apache-2.0
"""The example programs of the required protocols, from the text in examples/ to the pins: compiled, loaded over SPI, checked by a peer in Python.

UART in both directions, SPI controller and target in all four modes, I2C with a device that stretches the clock, and the bit times of WS2812.
"""

import cocotb
from cocotb.triggers import FallingEdge

from test_images import clk, do, example, loader
from test_v3_fabric import Peer, uart_send
from v3host import V3Host, Recorder, edges


async def begin(dut):
    host = V3Host(dut)
    await host.reset()
    return host


async def collect(host, q, n, us):
    """n words, or what came within `us`."""
    got = []
    for _ in range(int(us / 5) + 1):
        got += await do(host, loader.read(q))
        if len(got) >= n:
            break
        await host.cycles(clk(5))
    return got


@cocotb.test()
async def test_uart(dut):
    host = await begin(dut)
    host.set_ui(3, 1)
    for baud in (115200, 230400):
        bit = 1e6 / baud
        await do(host, loader.bring_up(example("uart", {"BAUD": f"{baud}baud"})))
        await host.cycles(clk(2))
        rec, data = Recorder(dut), [0x55, 0xA5, 0x00, 0xFF]
        cocotb.start_soon(uart_send(host, [0x41, 0xC3, 0xFF, 0x00], clk(bit)))
        assert await do(host, loader.push(0, data)) == 4
        await host.cycles(clk(bit * 48))
        line, rec.on = rec.pin(8), False
        got, i = [], next(k for k, v in enumerate(line) if not v)
        while i < len(line):
            bits = [line[i + clk(bit * (k + 0.5))] for k in range(10)]
            assert bits[0] == 0 and bits[9] == 1, "start and stop bit"
            got.append(sum(b << k for k, b in enumerate(bits[1:9])))
            i = next((k for k in range(i + clk(bit * 9.6), len(line)) if not line[k]), len(line))
        assert got == data, got
        assert await do(host, loader.read(1)) == [0x41, 0xC3, 0xFF, 0x00]


@cocotb.test()
async def test_spi_controller(dut):
    host = await begin(dut)
    for mode in range(4):
        high = dict(IDLE="1", ACTIVE="0", IDLE_CS="3") if mode >> 1 else {}
        await do(host, loader.bring_up(example("spi_controller_cpha1" if mode & 1 else "spi_controller", high)))
        await host.cycles(clk(15))
        seen = Slave(dut, host, mode)
        assert await do(host, loader.push(0, [1, 0xA53C, 0x0FF1])) == 3
        got = await collect(host, 0, 2, 500)
        await host.cycles(clk(20))
        seen.task.cancel()
        assert seen.frames == [[0xA53C, 0x0FF1]], (mode, seen.frames)
        assert got == [0x3CA5, 0x8001], (mode, [hex(v) for v in got])


class Slave:
    """SCK pin 8, CS pin 9, MOSI pin 10, MISO pin 16. Samples just before the edge, changes its output 100 ns after the other one."""
    def __init__(self, dut, host, mode):
        self.frames = []
        self.task = cocotb.start_soon(self.run(dut, host, mode >> 1, mode & 1, [0x3CA5, 0x8001]))

    async def run(self, dut, host, cpol, cpha, answer):
        out = [w >> k & 1 for w in answer for k in range(15, -1, -1)]
        while True:
            while int(dut.uo_out.value) >> 1 & 1:
                await FallingEdge(dut.clk)
            bits, n, old, level = [], 0, cpol, 0
            if not cpha:
                host.set_ui(4, out[0])
            while not (v := int(dut.uo_out.value)) >> 1 & 1:
                if v & 1 != old:
                    old = v & 1
                    if (old != cpol) != bool(cpha):
                        bits.append(level)
                        n += 1
                    elif n < len(out):
                        await host.cycles(clk(0.1))
                        host.set_ui(4, out[n])
                level = v >> 2 & 1
                await FallingEdge(dut.clk)
            self.frames.append([sum(b << 15 - k for k, b in enumerate(bits[i:i + 16])) for i in range(0, len(bits), 16)])


@cocotb.test()
async def test_spi_target(dut):
    host = await begin(dut)
    for mode in range(4):
        cpol, cpha = mode >> 1, mode & 1
        host.set_ui(3, cpol)
        host.set_ui(5, 1)
        await do(host, loader.bring_up(example("spi_target_cpha1" if cpha else "spi_target", dict(LEAD="0", TRAIL="1") if cpol else {}), {0: [0x9D07, 0x7FFE]}))
        await host.cycles(clk(1))
        host.set_ui(5, 0)
        await host.cycles(clk(1))
        got, half = 0, clk(0.5)
        for b in f"{0xC35A1234:032b}":
            if not cpha:
                host.set_ui(4, int(b))
                await host.cycles(half)
                got = got << 1 | int(dut.uo_out.value) & 1
                host.set_ui(3, 1 - cpol)
                await host.cycles(half)
                host.set_ui(3, cpol)
            else:
                host.set_ui(3, 1 - cpol)
                host.set_ui(4, int(b))
                await host.cycles(half)
                got = got << 1 | int(dut.uo_out.value) & 1
                host.set_ui(3, cpol)
                await host.cycles(half)
        await host.cycles(half)
        host.set_ui(5, 1)
        assert got == 0x9D077FFE, (mode, hex(got))
        assert await do(host, loader.read(0)) == [0xC35A, 0x1234], mode


class Register:
    """An I2C device at address 50 with one register pointer. It holds SCL low for a while before every ACK. SDA uio 0, SCL uio 1."""
    def __init__(self, dut, stretch):
        self.dut, self.stretch, self.mem, self.log, self.low, self.scl_low = dut, stretch, {}, [], 0, 0
        self.rises, self.falls = [], []
        self.task = cocotb.start_soon(self.run())

    async def run(self):
        d, t, was, state, bits, ptr, reply, ack_at = self.dut, 0, 3, "idle", [], None, None, 0
        while True:
            await FallingEdge(d.clk)
            t += 1
            pull = int(d.uio_oe.value) & ~int(d.uio_out.value)
            now = 3 & ~pull & ~(self.low | (2 if t < self.scl_low else 0))
            d.uio_in.value = 0xFC | now
            sda, scl, old_sda, old_scl = now & 1, now >> 1, was & 1, was >> 1
            was = now
            if scl and old_scl and sda != old_sda:           # START or STOP
                self.log.append("P" if sda else "S")
                state, bits, reply, self.low = "idle" if sda else "address", [], None, 0
            elif scl and not old_scl:
                self.rises.append(t)
                bits.append(sda)
            elif old_scl and not scl:
                self.falls.append(t)
                if state == "idle":
                    continue
                if len(bits) == 9:
                    if reply is not None and bits[8]:        # the host wants no more
                        state, self.low = "idle", 0
                        continue
                    bits, self.low = [], 0
                    if state == "read":
                        reply = self.mem.get(ptr, 0xFF)
                        ptr += 1
                if state == "read" and reply is not None:
                    self.low = 0 if len(bits) == 8 or reply >> 7 - len(bits) & 1 else 1
                elif len(bits) == 8:
                    v = int("".join(map(str, bits)), 2)
                    self.log.append(v)
                    if state == "address" and v >> 1 != 0x50:
                        state = "idle"
                        continue
                    self.low, self.scl_low = 1, t + self.stretch
                    if state == "address":
                        state = "read" if v & 1 else "pointer"
                    elif state == "pointer":
                        ptr, state = v, "write"
                    else:
                        self.mem[ptr] = v
                        ptr += 1


def segment(bits, after=0):
    bits = bits + [1] * (16 - len(bits))
    return [after << 14 | 8, sum((1 - b) << 15 - k for k, b in enumerate(bits))]


def byte(v, after=0):
    return segment([v >> k & 1 for k in range(7, -1, -1)] + [1], after)


@cocotb.test()
async def test_i2c(dut):
    host = await begin(dut)
    dut.uio_in.value = 0xFF
    for khz, defs, stretch in ((100, {}, clk(30)), (400, dict(TICK="250ns", LOW="2", HIGH="1"), clk(10))):
        await do(host, loader.bring_up(example("i2c", defs)))
        dev = Register(dut, stretch)
        await host.cycles(clk(20))

        async def send(words, n):
            sent, got = 0, []
            while sent < len(words) or len(got) < n:         # the queue holds 8 words
                sent += await do(host, loader.push(0, words[sent:sent + 4])) if sent < len(words) else 0
                got += await do(host, loader.read(0))
            await host.cycles(clk(40))
            return got
        got = await send([0] + byte(0xA0) + byte(5) + byte(0xDE) + byte(0xAD, 1), 4)
        assert [v & 1 for v in got] == [0] * 4 and dev.mem == {5: 0xDE, 6: 0xAD}, "write: ACK for each byte"
        got = await send([0] + byte(0xA0) + byte(5, 2) + byte(0xA1) + segment([1] * 8 + [0]) + segment([1] * 9, 1), 5)
        assert [v >> 1 & 0xFF for v in got[3:]] == [0xDE, 0xAD], [hex(v) for v in got]
        assert dev.log == ["S", 0xA0, 5, 0xDE, 0xAD, "P", "S", 0xA0, 5, "S", 0xA1, "P"], dev.log
        got = await send([0] + byte(0x90, 1), 1)
        assert got[0] & 1 == 1, "nobody at address 48"
        low = min(r - max(f for f in dev.falls if f < r) for r in dev.rises if r > dev.falls[0])
        high = min(min(f for f in dev.falls if f > r) - r for r in dev.rises if r < dev.falls[-1])
        assert low >= clk(4.7 if khz == 100 else 1.3) and high >= clk(4.0 if khz == 100 else 0.6), (khz, low, high)
        dev.task.cancel()


@cocotb.test()
async def test_ws2812(dut):
    """Every high and low time against the data sheet: +-150 ns, and here +-1 clock of what the text asks for."""
    host = await begin(dut)
    data = [0xF00F, 0xA5C3]
    await do(host, loader.bring_up(example("ws2812")))
    rec = Recorder(dut)
    assert await do(host, loader.push(0, data)) == 2
    await host.cycles(clk(45))
    e = edges(rec.pin(8))
    rec.on = False
    ups = [t for t, v in e if v]
    downs = [t for t, v in e if not v]
    assert len(ups) == 32
    for k, u in enumerate(ups):
        b = data[k // 16] >> 15 - k % 16 & 1
        high = min(t for t in downs if t > u) - u
        assert abs(high - clk(0.8 if b else 0.4)) <= 1, (k, high)
        if k % 16 != 15:                                     # between two words the PULL takes some clocks more
            assert abs(ups[k + 1] - u - high - clk(0.45 if b else 0.85)) <= 1, (k, ups[k + 1] - u - high)
        elif k < 31:
            assert ups[k + 1] - u - high <= clk((0.45 if b else 0.85) + 0.15), (k, ups[k + 1] - u - high)


@cocotb.test()
async def test_dht22(dut):
    """A protocol that was in no plan, written only with docs/v3c.md: a reading, a wrong checksum (the host sees it), a sensor that stops, no sensor.
    Program and sensor run ten times faster than in reality (only the divider differs), because a reading takes 6 ms."""
    host = await begin(dut)
    dut.uio_in.value = 0xFF
    img = example("dht22")
    div = dict(img["settings"]["0"])[0]
    assert div == clk(1) and div % 10 == 0
    fast = {**img, "settings": {"0": [[k, v // 10 if k == 0 else v] for k, v in img["settings"]["0"]]}}
    await do(host, loader.bring_up(fast))
    clk10 = lambda us: clk(us / 10)
    state = dict(data=None, stop=99, wake=[])
    pulls = lambda: int(dut.uio_oe.value) & ~int(dut.uio_out.value) & 1

    async def line(level, us):
        """The sensor pulls low or lets go. The chip does not pull while the sensor answers."""
        dut.uio_in.value = 0xFE | level
        await host.cycles(clk10(us))
        assert not pulls(), "both pull the line"

    async def sensor():
        while True:
            t = 0
            while pulls():
                t += 5
                await host.cycles(clk10(5))
            if t < 900 or state["data"] is None:
                await host.cycles(clk10(5))
                continue
            state["wake"].append(t)
            await line(1, 30)
            await line(0, 80)
            await line(1, 80)
            for k, b in enumerate(b for v in state["data"] for b in f"{v:08b}"):
                if k == state["stop"]:
                    break
                await line(0, 50)
                await line(1, 70 if b == "1" else 27)
            else:
                await line(0, 50)
            dut.uio_in.value = 0xFF
    cocotb.start_soon(sensor())
    good, broken = [0x02, 0x8C, 0x01, 0x5F, 0xEE], [0xFF, 0x00, 0xAA, 0x55, 0x01]
    for data, stop, want in ((None, 99, [0xFFFF]), (good, 13, [0x02, 0xFFFF]), (broken, 99, broken), (good, 99, good)):
        state.update(data=data, stop=stop)
        assert await do(host, loader.push(0, [0])) == 1
        await host.cycles(clk10(1300 if data is None else 3000 if stop < 40 else 6800))
        got = await do(host, loader.read(0))
        assert got == want, ([hex(v) for v in got], want)
    assert sum(good[:4]) & 255 == good[4] and sum(broken[:4]) & 255 != broken[4] and min(state["wake"]) >= 1000
