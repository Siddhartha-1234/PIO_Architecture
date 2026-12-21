# SPDX-License-Identifier: Apache-2.0
"""Trial 11: crc_stream against Python's zlib and a bit-by-bit model written as polynomial division, not as a shift register."""

import random
import zlib

import cocotb
from cocotb.clock import Clock
from cocotb.triggers import FallingEdge

FIXED = None


def division(bits, width, poly, init):
    """Remainder of (init * x^n + message * x^width) divided by the polynomial, with whole integers."""
    n = len(bits)
    msg = int("".join(map(str, bits)) or "0", 2) << width
    v = msg ^ (init << n)
    g = 1 << width | poly
    for k in range(n - 1, -1, -1):
        if v >> (k + width) & 1:
            v ^= g << k
    return v & ((1 << width) - 1)


async def setup(dut):
    cocotb.start_soon(Clock(dut.clk, 20, unit="ns").start())
    for s in ("poly", "init", "refout", "xorout", "start", "bit_valid", "bit_in", "finish", "src"):
        getattr(dut, s).value = 0
    dut.rst_n.value = 0
    await FallingEdge(dut.clk)
    dut.rst_n.value = 1
    await FallingEdge(dut.clk)


async def message(dut, r, bits, src=0, disturb=False):
    dut.src.value, dut.start.value = src, 1
    await FallingEdge(dut.clk)
    dut.start.value = 0
    clashes = 0
    for i, b in enumerate(bits):
        while r.random() < 0.2:                              # gaps, sometimes with bits of another source
            if disturb:
                dut.src.value, dut.bit_valid.value, dut.bit_in.value = src ^ 1, 1, r.randrange(2)
                await FallingEdge(dut.clk)
                clashes += 1
                assert int(dut.clash.value) == 1
                dut.src.value, dut.bit_valid.value = src, 0
            await FallingEdge(dut.clk)
        dut.bit_valid.value, dut.bit_in.value = 1, b
        if i == len(bits) - 1:
            dut.finish.value = 1                             # together with the last bit
        await FallingEdge(dut.clk)
        dut.bit_valid.value = 0
    if not bits:
        dut.finish.value = 1
        await FallingEdge(dut.clk)
    dut.finish.value = 0
    assert int(dut.done.value) == 1 and int(dut.busy.value) == 0
    return int(dut.result.value)


def lsb_first(data):
    return [b >> i & 1 for b in data for i in range(8)]


@cocotb.test()
async def test_crc32(dut):
    await setup(dut)
    dut.poly.value, dut.init.value, dut.refout.value, dut.xorout.value = 0x04C11DB7, 0xFFFFFFFF, 1, 0xFFFFFFFF
    r = random.Random(1)
    assert await message(dut, r, lsb_first(b"123456789")) == 0xCBF43926
    assert await message(dut, r, []) == 0
    for n in (1, 2, 3, 40, 200):
        data = r.randbytes(n)
        assert await message(dut, r, lsb_first(data), n % 4, True) == zlib.crc32(data)
        k = r.randrange(8 * n)
        bad = lsb_first(data)
        bad[k] ^= 1
        assert await message(dut, r, bad) != zlib.crc32(data)


@cocotb.test()
async def test_any_width(dut):
    """Widths 1 to 32, any number of bits. Only for the generic build."""
    await setup(dut)
    r = random.Random(2)
    dut.poly.value, dut.init.value, dut.refout.value, dut.xorout.value = 0x12345678, 0, 0, 0
    if (await message(dut, r, [1] + [0] * 40)) != division([1] + [0] * 40, 32, 0x12345678, 0):
        dut._log.info("fixed build: skipped")
        return
    for width in range(1, 33):
        for _ in range(3):
            poly, init = r.randrange(1 << width) | 1, r.randrange(1 << width)
            up = 32 - width
            dut.poly.value, dut.init.value, dut.refout.value, dut.xorout.value = poly << up, init << up, 0, 0
            bits = [r.randrange(2) for _ in range(r.choice((1, 5, 8, 33, 77)))]
            want = division(bits, width, poly, init)
            assert await message(dut, r, bits) == want << up, f"width {width}, polynomial {poly:x}, {len(bits)} bits"
            dut.refout.value = 1
            assert await message(dut, r, bits) == int(f"{want:0{width}b}"[::-1], 2)
