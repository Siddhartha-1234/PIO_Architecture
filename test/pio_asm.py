# SPDX-FileCopyrightText: © 2026 Siddhartha
# SPDX-License-Identifier: Apache-2.0
"""Instruction encoder for the PIO-style engine.

Each function returns one 16-bit instruction:
    [15:13] opcode   [12:8] delay   [7:0] arguments

This is not the full text assembler (no labels, no .wrap). The tests use it
so that programs read as instructions, not as hex.
"""

JMP_COND = {"": 0, "!x": 1, "x--": 2, "!y": 3, "y--": 4, "x!=y": 5, "pin": 6, "!osre": 7}
WAIT_SRC = {"gpio": 0, "pin": 1, "irq": 2}
IN_SRC = {"pins": 0, "x": 1, "y": 2, "null": 3, "isr": 6, "osr": 7}
OUT_DST = {"pins": 0, "x": 1, "y": 2, "null": 3, "pindirs": 4, "pc": 5, "isr": 6}
MOV_DST = {"pins": 0, "x": 1, "y": 2, "pc": 5, "isr": 6, "osr": 7}
MOV_SRC = {"pins": 0, "x": 1, "y": 2, "null": 3, "status": 5, "isr": 6, "osr": 7}
MOV_OP = {"": 0, "~": 1, "::": 2}
SET_DST = {"pins": 0, "x": 1, "y": 2, "pindirs": 4}


def _ins(op, delay, args):
    if not 0 <= delay <= 31:
        raise ValueError(f"delay {delay} does not fit in 5 bits")
    if not 0 <= args <= 0xFF:
        raise ValueError(f"arguments {args:#x} do not fit in 8 bits")
    return (op << 13) | (delay << 8) | args


def _n(bits):
    """Bit count for IN/OUT: 1..16. 16 is written as 0."""
    if not 1 <= bits <= 16:
        raise ValueError(f"bit count {bits} must be 1..16")
    return bits & 0x1F if bits < 16 else 0


def jmp(addr, cond="", d=0):
    return _ins(0b000, d, (JMP_COND[cond] << 5) | (addr & 0x1F))


def wait(pol, src, idx, d=0):
    return _ins(0b001, d, (pol << 7) | (WAIT_SRC[src] << 5) | (idx & 0x1F))


def in_(src, bits, d=0):
    return _ins(0b010, d, (IN_SRC[src] << 5) | _n(bits))


def out(dst, bits, d=0):
    return _ins(0b011, d, (OUT_DST[dst] << 5) | _n(bits))


def push(block=True, d=0):
    return _ins(0b100, d, (0 << 7) | (int(block) << 5))


def pull(block=True, d=0):
    return _ins(0b100, d, (1 << 7) | (int(block) << 5))


def mov(dst, src, op="", d=0):
    return _ins(0b101, d, (MOV_DST[dst] << 5) | (MOV_OP[op] << 3) | MOV_SRC[src])


def irq(idx, clear=False, wait_=False, d=0):
    return _ins(0b110, d, (int(clear) << 6) | (int(wait_) << 5) | (idx & 0x1F))


def set_(dst, val, d=0):
    if not 0 <= val <= 31:
        raise ValueError(f"SET value {val} does not fit in 5 bits")
    return _ins(0b111, d, (SET_DST[dst] << 5) | val)


# ---------------------------------------------------------------------------
# Settings (SPI command 0x02)
# ---------------------------------------------------------------------------
SET_CLKDIV, SET_PINS, SET_EXECCTRL, SET_WRAP, SET_PC = range(5)


def pin_bases(out_base=0, set_base=0, in_base=0):
    return (out_base & 31) | ((set_base & 31) << 5) | ((in_base & 31) << 10)


def execctrl(set_count=1, jmp_pin=0, out_shr=1, in_shr=1, out_count=1):
    return ((set_count & 7) | ((jmp_pin & 31) << 3) | (out_shr << 8) | (in_shr << 9)
            | ((out_count & 31) << 10))


def wrap(bottom, top):
    return ((bottom & 31) << 8) | (top & 31)
