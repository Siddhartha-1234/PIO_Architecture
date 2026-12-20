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
IN_SRC = {"pins": 0, "x": 1, "y": 2, "null": 3, "line": 4, "status": 5, "isr": 6, "osr": 7}
OUT_DST = {"pins": 0, "x": 1, "y": 2, "null": 3, "pindirs": 4, "pc": 5, "isr": 6, "line": 7}
MOV_DST = {"pins": 0, "x": 1, "y": 2, "pc": 5, "isr": 6, "osr": 7}
MOV_SRC = {"pins": 0, "x": 1, "y": 2, "null": 3, "crc": 4, "status": 5, "isr": 6, "osr": 7}
MOV_OP = {"": 0, "~": 1, "::": 2, "~::": 3}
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


def jmp(addr, cond="", d=0, far=False):
    """far=True: for programs that run with ctrl(long_jmp=1). Reaches all 64 words, delay 0..15."""
    if not 0 <= addr <= (63 if far else 31):
        raise ValueError(f"jump address {addr} needs far=True and long_jmp")
    if far:
        if d > 15:
            raise ValueError(f"delay {d} does not fit: a far JMP delays 0..15")
        d |= (addr >> 5) << 4
    return _ins(0b000, d, (JMP_COND[cond] << 5) | (addr & 0x1F))


def wait(pol, src, idx, d=0, timed=False):
    """timed=True: give up after the TLIMIT setting (error 1). Not possible for "gpio"."""
    if timed and (src == "gpio" or idx > 15):
        raise ValueError("only WAIT PIN (0..15) and WAIT IRQ can be timed")
    return _ins(0b001, d, (pol << 7) | (WAIT_SRC[src] << 5) | (idx & 0x1F) | (16 if timed else 0))


def wait_change(d=0, timed=False):
    """Wait until a pin of the WATCH setting changed. X = {level, 10 zeros, pin number}."""
    return _ins(0b001, d, (1 << 7) | (3 << 5) | (16 if timed else 0))


def ldi(dst, value, d=0):
    """Load a 16-bit constant. TWO program words: use *ldi(...) in a program list."""
    if not 0 <= value <= 0xFFFF:
        raise ValueError("LDI takes a 16-bit constant")
    return [_ins(0b110, d, 0xE0 | {"x": 0, "y": 1, "isr": 2, "osr": 3}[dst]), value]


def wait_bit(d=0, timed=False):
    """Wait for the next bit event: a data bit (receive), or one bit time (transmit, or just as a clock)."""
    return _ins(0b001, d, (1 << 7) | (3 << 5) | (16 if timed else 0) | 1)


def crc_start(d=0):
    return _ins(0b110, d, 0xC0)


def crc_check(d=0):
    """Error 2 if the CRC does not equal the RESIDUE setting."""
    return _ins(0b110, d, 0xC1)


def line_rx(d=0):
    """Start receiving a message. Run it just after the first change of the line."""
    return _ins(0b110, d, 0xC2)


def line_tx(d=0):
    return _ins(0b110, d, 0xC3)


def clear_events(d=0):
    """Forget the pin changes and bit events seen so far."""
    return _ins(0b001, d, (3 << 5) | 2)


def in_(src, bits, d=0):
    return _ins(0b010, d, (IN_SRC[src] << 5) | _n(bits))


def out(dst, bits, d=0):
    return _ins(0b011, d, (OUT_DST[dst] << 5) | _n(bits))


def push(block=True, d=0, timed=False):
    return _ins(0b100, d, (0 << 7) | (int(block) << 5) | (16 if timed else 0))


def pull(block=True, d=0, timed=False):
    return _ins(0b100, d, (1 << 7) | (int(block) << 5) | (16 if timed else 0))


def mov(dst, src, op="", d=0):
    return _ins(0b101, d, (MOV_DST[dst] << 5) | (MOV_OP[op] << 3) | MOV_SRC[src])


def irq(idx, clear=False, wait_=False, d=0):
    return _ins(0b110, d, (int(clear) << 6) | (int(wait_) << 5) | (idx & 0x1F))


def error(code, d=0):
    """Stop and report a code (1..31). 0 = finished without an error."""
    if not 0 <= code <= 31:
        raise ValueError("error codes are 0..31")
    return _ins(0b110, d, 0x80 | code)


def report(code, d=0):
    """Report a code and go on. 0 takes the report back."""
    if not 0 <= code <= 31:
        raise ValueError("error codes are 0..31")
    return _ins(0b110, d, 0xA0 | code)


def set_(dst, val, d=0):
    if not 0 <= val <= 31:
        raise ValueError(f"SET value {val} does not fit in 5 bits")
    return _ins(0b111, d, (SET_DST[dst] << 5) | val)


def side(ins, level, far=False):
    """The same instruction with a side-set value (for programs that run with side_setting()).
    Every instruction of such a program needs one. The delay is then 0..15, or 0..7 for a JMP with far=True.
    Also takes the two words of an LDI."""
    if isinstance(ins, (list, tuple)):
        return [side(ins[0], level), *ins[1:]]
    if far and ins >> 13:
        raise ValueError("far=True is for JMP")
    d = ins >> 8 & (15 if far else 31)
    if d > (7 if far else 15):
        raise ValueError(f"delay {d} does not fit next to a side-set value")
    top = ins & 0x1000 if far else (d >> 3) << 12
    return ins & 0xE0FF | top | int(bool(level)) << 11 | (d & 7) << 8


# ---------------------------------------------------------------------------
# Settings (SPI command 0x02)
# ---------------------------------------------------------------------------
SET_CLKDIV, SET_PINS, SET_EXECCTRL, SET_WRAP, SET_PC, SET_CTRL, SET_ERR, SET_TLIMIT, SET_WATCH = range(9)
SET_BITLEN, SET_SAMPLE, SET_LINE, SET_POLY, SET_CRCINIT, SET_RESIDUE, SET_SIDE = range(9, 16)
ERR_TIMEOUT, ERR_CRC, ERR_STUFF, ERR_LOST = 1, 2, 3, 4          # error codes the hardware raises by itself
ERR_ARB, ERR_BIT = 5, 6                         # bus check: sent 1 and read 0, sent 0 and read 1


def pin_bases(out_base=0, set_base=0, in_base=0):
    return (out_base & 31) | ((set_base & 31) << 5) | ((in_base & 31) << 10)


def execctrl(set_count=1, jmp_pin=0, out_shr=1, in_shr=1, out_count=1):
    return ((set_count & 7) | ((jmp_pin & 31) << 3) | (out_shr << 8) | (in_shr << 9)
            | ((out_count & 31) << 10))


def wrap(bottom, top):
    return ((bottom & 63) << 8) | (top & 63)


def ctrl(long_jmp=0, jmp_inv=0, autopush=0, err_en=0, push_thr=16, jmp_line=0, crc_pins=0):
    if not 1 <= push_thr <= 16:
        raise ValueError("push_thr must be 1..16")
    return int(long_jmp) | int(jmp_inv) << 1 | int(autopush) << 2 | int(err_en) << 3 | push_thr << 4 | int(jmp_line) << 9 | int(crc_pins) << 10


def line(pin, resync=0, fall_only=0, nrzi=0, stuff=0, diff=0, check=0, tx_pin=None):
    """SET_LINE. stuff: 0 none, 1 = USB (a 0 after six 1s), 2 = CAN (the opposite after five equal bits).
    check: compare every sent bit with the line at SAMPLE (errors 5 and 6).
    tx_pin: transmit on this pin (0..14) instead of on `pin`, for a transceiver with two wires."""
    if tx_pin is not None and not 0 <= tx_pin <= 14:
        raise ValueError(f"pin {tx_pin} is not an output")
    return (pin | int(resync) << 5 | int(fall_only) << 6 | int(nrzi) << 7 | stuff << 8 | int(diff) << 10
            | int(check) << 11 | (0 if tx_pin is None else tx_pin + 1) << 12)


def side_setting(pin=0, en=1, dirs=0, autopull=0, pull_thr=16):
    """SET_SIDE. en: every instruction writes `pin` with its side() value (dirs: its direction).
    autopull: OUT fetches the next word by itself after pull_thr bits."""
    if not 1 <= pull_thr <= 16:
        raise ValueError("pull_thr must be 1..16")
    return pin | int(en) << 5 | int(dirs) << 6 | int(autopull) << 7 | pull_thr << 8


def crc_settings(width, poly, init, invert):
    """(POLY, CRCINIT, RESIDUE) for a CRC of 1..16 bits whose bits are sent highest power first.
    invert: the sender sends the complement (USB). The residue is what is left after message + CRC."""
    sh = 16 - width
    p, i = poly << sh & 0xFFFF, init << sh & 0xFFFF
    r = 0
    if invert:                              # the complement adds a 1 to every CRC bit: run 1s through a zero CRC
        for _ in range(width):
            r = (r << 1 & 0xFFFF) ^ (p if not r >> 15 else 0)
    return p, i, r


def watch(*pins):
    """Mask for SET_WATCH from engine pin numbers (0-7 and 15-19; 8-14 are outputs)."""
    m = 0
    for p in pins:
        if not (0 <= p <= 7 or 15 <= p <= 19):
            raise ValueError(f"pin {p} is not an input")
        m |= 1 << (p if p <= 7 else p - 7)
    return m
