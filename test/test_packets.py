# SPDX-License-Identifier: Apache-2.0
"""Packets, counters and guards from the text in examples/ to the pins: compiled, loaded over SPI, checked at the pins.

The settings of the two packets must also be exactly those of packet_image.py, which ran on the FPGA board.
"""

import cocotb

import tlc5947_program as tlc
from packet_image import HEADER, PREAMBLE, ethernet, packet, words
from test_images import do, example, loader
from test_shared import check_pair
from v3host import V3Host, Recorder, edges

DATA = HEADER + b"\xa5\x3c"
DIGITS = bytes(int(f"{b:08b}"[::-1], 2) for b in b"123456789")


def registers(img):
    return {a: v for a, v in img["v3"] if v}


def reference(image):
    return {c[1] << 8 | c[2]: c[3] << 8 | c[4] for c in image if c[3] or c[4]}


async def begin(dut):
    host = V3Host(dut)
    await host.reset()
    return host


async def send(dut, host, gen, wire, half, cycles):
    """What the pair of pins shows from the arm on."""
    rec = Recorder(dut)
    await do(host, gen)
    await host.cycles(cycles)
    rec.on = False
    check_pair(rec, wire, half)
    return await do(host, loader.packet_result())


@cocotb.test()
async def test_ethernet_text(dut):
    """The frame of the example, a second one after another arm, and a queue that runs dry."""
    host, img = await begin(dut), example("ethernet")
    image, wire = ethernet(DATA)
    assert registers(img) == reference(image)
    r = await send(dut, host, loader.bring_up(img, {0: words(DATA)}), wire, 3, 3700)
    assert r["sent"] and not r["busy"] and not r["ran_dry"] and r["bits"] == 480, r
    other = bytes(range(16))
    r = await send(dut, host, loader.again(img, {0: words(other)}), ethernet(other)[1], 3, 3700)
    assert r["sent"] and r["bits"] == 480, r
    await do(host, loader.again(img, {0: words(other)[:3]}))
    await host.cycles(2000)
    r = await do(host, loader.packet_result())
    assert r["ran_dry"] and not r["sent"], r
    s = await do(host, loader.finish(img))
    assert s["state"] & 3 == 0


@cocotb.test()
async def test_crc8_text(dut):
    host, img = await begin(dut), example("packet_crc8")
    assert registers(img) == reference(packet(DIGITS, prefix=b"\x96\x5a", polynomial=0x07000000, seed=0, width=8, complement=False, half=5))
    r = await send(dut, host, loader.bring_up(img, {0: words(DIGITS)}), b"\x96\x5a" + DIGITS + b"\x2f", 5, 1200)
    assert r["sent"] and r["crc_state"] >> 24 == 0xF4, r


@cocotb.test()
async def test_packet_and_program(dut):
    """The program waits for the end of the packet. Without data there is no packet, and it stops with error 7 after 1 ms."""
    host, img = await begin(dut), example("packet_then_flag")
    rec = Recorder(dut)
    await do(host, loader.bring_up(img, {0: [0x1234, 0x5678]}))
    await host.cycles(3000)
    rec.on = False
    busy, done, tx = (edges(rec.pin(n)) for n in (10, 11, 8))
    assert [v for _, v in busy] == [1, 0] and [v for _, v in done] == [1, 0], (busy, done)
    assert done[1][0] - done[0][0] == 60, "1 us"
    assert 0 <= done[0][0] - tx[-1][0] < 40, (tx[-1], done)
    await do(host, loader.finish(img))
    await do(host, loader.bring_up(img))
    await host.cycles(57500)                                 # 1 ms = 60000 clocks. Reading the error takes about 500
    assert (await host.report(1))[1] == 0, "not before 1 ms"
    await host.cycles(2500)
    assert (await host.report(1))[1] == 7


@cocotb.test()
async def test_counter_text(dut):
    host, img = await begin(dut), example("pulse_counter", {"END": "5"})
    await do(host, loader.bring_up(img))
    rec = Recorder(dut)

    async def pulse(ui, n):
        for _ in range(n):
            host.set_ui(ui, 1)
            await host.cycles(7)
            host.set_ui(ui, 0)
            await host.cycles(7)
    await pulse(3, 4)
    await pulse(4, 2)
    await pulse(3, 2)
    assert await do(host, loader.read_v3(loader.ST["counter0"])) == 4 and not any(rec.pin(10)), "4 up, 2 down, 2 up"
    await pulse(3, 1)
    await host.cycles(10)
    assert rec.pin(10)[-1] == 1
    await pulse(3, 3)
    assert await do(host, loader.read_v3(loader.ST["counter0"])) == 5, "it stops at the end"


@cocotb.test()
async def test_sync_text(dut):
    """One instruction receives 6 MHz. Clock edges while the select line is high do not count."""
    host, img = await begin(dut), example("sync_receive")
    host.set_ui(5, 1)
    await do(host, loader.bring_up(img))
    data = [0xA5C3, 0x0001, 0x8000, 0x7E3D]

    async def bits(values):
        for v in values:
            host.set_ui(4, v)
            await host.cycles(5)
            host.set_ui(3, 1)
            await host.cycles(5)
            host.set_ui(3, 0)
    for w in data:
        await bits([1, 0, 1])                                # for somebody else
        host.set_ui(5, 0)
        await host.cycles(5)
        await bits([w >> i & 1 for i in range(15, -1, -1)])
        await host.cycles(5)
        host.set_ui(5, 1)
        await host.cycles(5)
    await host.cycles(20)
    got = await do(host, loader.read(0))
    assert got == data, [hex(v) for v in got]


@cocotb.test()
async def test_tlc5947_text(dut):
    """The same words as the Python program that ran on the board, and 24 channels in order at the pins."""
    host, img = await begin(dut), example("tlc5947")
    assert img["programs"]["0"] == [c[2] << 8 | c[3] for c in tlc.image() if c[0] == 1]
    rec = Recorder(dut)
    await do(host, loader.bring_up(img))
    await host.cycles(6000)
    rec.on = False
    tlc.decode([a | b << 1 | c << 2 for a, b, c in zip(*(rec.pin(n) for n in (8, 9, 10)))])
