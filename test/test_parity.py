# SPDX-FileCopyrightText: © 2026 Siddhartha
# SPDX-License-Identifier: Apache-2.0
"""V3 plan item 6: parity is a CRC of width 1. A UART with 8 data bits, even or odd parity, and no extra hardware.

Sent and received exhaustively: all 256 bytes, both polarities, and every one of the 9 bits flipped.
"""

import cocotb
from cocotb.triggers import FallingEdge

from pio_asm import (jmp, wait, in_, out, push, pull, mov, set_, crc_start, crc_check, pin_bases, execctrl, wrap, ctrl, crc_settings,
                     SET_PINS, SET_EXECCTRL, SET_CTRL, SET_ERR, SET_POLY, SET_CRCINIT, SET_RESIDUE, SET_CLKDIV)
from v3host import V3Host, Recorder

EVEN, ODD = 0, 1


# The delays are on the jumps: a taken jump needs one more clock at full speed, and its delay hides it.
def sender(odd):
    return [set_("pins", 1), pull(), set_("x", 7), crc_start(), set_("pins", 0, d=7),        # start bit
            out("pins", 1), jmp(5, "x--", d=6),              # data: OUT PINS,1 feeds the CRC
            mov("pins", "crc", "~::" if odd else "::", d=7),  # the parity bit is the CRC register, bit 15
            set_("pins", 1), jmp(1, d=6)]                    # stop bit


# It has four clocks between the parity bit and the next start bit, so it goes back around the wrap (free). A wrong parity
# goes to the same last instruction (address 9): no push. ISR is cleared at the start of a byte.
RECEIVER = [wait(0, "pin", 0), crc_start(), mov("isr", "null"), set_("x", 8, d=8),           # to the centre of bit 0
            in_("pins", 1), jmp(4, "x--", d=6),              # 8 data bits and the parity bit
            crc_check(), in_("null", 7), push(), wait(1, "pin", 0)]                          # wrap to 0


def settings(odd, **k):
    poly, init, _ = crc_settings(1, 1, 0, False)
    assert poly == 0x8000 and init == 0
    return ((SET_PINS, pin_bases(**k)), (SET_CTRL, ctrl(crc_pins=1, err_en=1)), (SET_ERR, 9), (SET_POLY, poly), (SET_CRCINIT, init),
            (SET_RESIDUE, 0x8000 if odd else 0))


@cocotb.test()
async def test_parity_send(dut):
    """Every byte with both polarities: start, 8 bits, parity and stop bit on the wire."""
    host = V3Host(dut)
    for odd in (EVEN, ODD):
        await host.fresh()
        await host.program(0, sender(odd), *settings(odd, out_base=8, set_base=8))
        await host.run(1)
        rec = Recorder(dut)
        for at in range(0, 256, 8):
            n = 0
            while n < 8:
                n += sum(lo != 0 for _, lo in await host.write_fast(0, range(at + n, at + 8)))
        await host.cycles(1200)
        rec.on = False
        line, i, got = rec.pin(8), 0, []
        while i < len(line) - 88 and 1 not in line[:i + 1]:
            i += 1
        while i < len(line) - 88:
            if line[i] == 0:
                bits = [line[i + 4 + 8 * k] for k in range(11)]
                assert bits[0] == 0 and bits[10] == 1, "start and stop bit"
                got.append(sum(b << k for k, b in enumerate(bits[1:9])))
                assert (sum(bits[1:10]) & 1) == odd, f"parity of {got[-1]:02x}"
                i += 84
            i += 1
        assert got == list(range(256)), len(got)


@cocotb.test()
async def test_parity_receive(dut):
    """Right frames are delivered. A frame with any one of its 9 bits flipped is refused with error 2, and the next one is right again."""
    host = V3Host(dut)
    for odd in (EVEN, ODD):
        await host.fresh()
        host.set_ui(3, 1)
        await host.program(0, RECEIVER, *settings(odd, in_base=15))
        await host.run(1)
        good = bad = 0
        for v in range(256):
            bits = [v >> k & 1 for k in range(8)]
            bits.append(sum(bits) + odd & 1)
            for flip in [None, *range(9)] if v % 4 == odd else (None, v % 9):       # all 9 flips on every 4th byte per polarity
                b = [x ^ (k == flip) for k, x in enumerate(bits)]
                for x in [0, *b, 1]:
                    host.set_ui(3, int(x))
                    for _ in range(8):
                        await FallingEdge(dut.clk)
                good, bad = good + (flip is None), bad + (flip is not None)
            await host.cycles(4)
            assert await host.read_fast(0) == [v | bits[8] << 8], f"byte {v:02x} with its parity bit, odd {odd}"
            assert (await host.xfer([0x08, 0, 0, 0]))[2] == 0x42, "error 2 was reported, the machine runs on"
        assert good == 256 and bad > 700
