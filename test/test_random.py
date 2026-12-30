# SPDX-FileCopyrightText: © 2026 Siddhartha
# SPDX-License-Identifier: Apache-2.0
"""Random programs with random settings, pins and host activity: the RTL against model.py, in every clock.

RTL only: it reads registers that have other names in the gate-level netlist. The programs go in through
the outputs of the SPI interface (one word per clock), because the other tests already check that interface.

    make COCOTB_TEST_MODULES=test_random SEED=7 CLOCKS=400000      a longer run with another seed
"""

import os
import random

import cocotb
from cocotb.clock import Clock
from cocotb.triggers import RisingEdge, Timer

from model import Chip

SEED = int(os.environ.get("SEED", "1"))
CLOCKS = int(os.environ.get("CLOCKS", "60000"))
V20 = bool(os.environ.get("V20"))                # only what version 2.0 has (to run this test on the old RTL)
GL = os.environ.get("GATES") == "yes"

# The probe of one state machine in tb.v, highest bits first: (name, width, value in the model)
FIELDS = [
    ("pc", 6, lambda s: s.pc), ("x", 16, lambda s: s.x), ("y", 16, lambda s: s.y),
    ("osr", 16, lambda s: s.osr), ("isr", 16, lambda s: s.isr),
    ("osr_cnt", 5, lambda s: s.osr_cnt), ("isr_cnt", 5, lambda s: s.isr_cnt),
    ("delay", 5, lambda s: s.delay), ("div", 16, lambda s: s.div), ("irq_waiting", 1, lambda s: s.irq_waiting),
    ("waited", 16, lambda s: s.waited), ("pend", 13, lambda s: s.pend), ("ln_cnt", 5, lambda s: s.ln_cnt),
    ("ln_loaded", 1, lambda s: s.ln_loaded), ("imm", 1, lambda s: s.imm), ("halted", 1, lambda s: s.halted),
    ("err", 5, lambda s: s.err), ("tx level", 4, lambda s: len(s.txq.words)), ("rx level", 4, lambda s: len(s.rxq.words)),
    ("timer", 16, lambda s: s.line.cnt), ("tx mode", 1, lambda s: s.line.tx), ("last", 1, lambda s: s.line.last),
    ("run", 3, lambda s: s.line.run), ("full", 1, lambda s: s.line.full), ("ev", 1, lambda s: s.line.ev),
    ("rx_bit", 1, lambda s: s.line.rx_bit), ("line end", 1, lambda s: s.line.end),
    ("stuff err", 1, lambda s: s.line.stuff_err), ("lost err", 1, lambda s: s.line.lost),
    ("crc", 16, lambda s: s.line.crc),
]
WIDTH = sum(f[1] for f in FIELDS)


def pack(sm):
    v = 0
    for _, width, get in FIELDS:
        v = v << width | int(get(sm))
    return v


def unpack(v):
    out, at = {}, WIDTH
    for name, width, _ in FIELDS:
        at -= width
        out[name] = v >> at & ((1 << width) - 1)
    return out


# ---------------------------------------------------------------- random material
def instruction(r):
    if r.random() < 0.1:
        return r.randrange(0x10000)                          # anything, also encodings nobody uses
    op = r.choice((0, 0, 0, 1, 2, 2, 3, 3, 3, 4, 4, 5, 5, 6, 7, 7))
    delay = r.choice((0, 0, 0, 0, 1, 2, 3, 8, 9, 11, 16, r.randrange(32)))
    arg = r.randrange(256)
    if op == 0 and r.random() < 0.3:
        arg |= 0xE0                                          # JMP !OSRE
    if op == 1:
        arg = r.choice((r.randrange(256), 0xF0, 0xE2, 0xF1, 0xE1, 0xB0 | r.randrange(8), 0x30 | r.randrange(8), 0xD0))
    if op in (2, 3):
        arg = arg & 0xE0 | r.choice((0, 1, 1, 1, 2, 3, 4, 5, 8, 8, 12, 16, 20))
        if r.random() < 0.3:
            arg = (0x80 if op == 2 else 0xE0) | arg & 0x1F   # LINE
    if op == 6 and r.random() < 0.6:
        arg = 0xC0 | r.randrange(64)                         # CRC, LINE RX / TX, LDI
    return op << 13 | delay << 8 | arg


def program(r):
    words = [instruction(r) for _ in range(64)]
    if r.random() < 0.5:                                     # a short transmit or receive loop, so the line unit works
        pos = r.randrange(50)
        body = r.choice(([0xC0C3, 0xC0C0, 0x60E0 | r.randrange(1, 17), 0x60E0 | r.randrange(1, 17), 0x20E1, r.randrange(32)],
                         [0xC0C2, 0xC0C0, 0x4080 | r.randrange(1, 17), 0x4080 | r.randrange(1, 17), 0x8000, r.randrange(32)],
                         [0x80A0, 0xC0C3, 0x60E8, 0x60E8, 0x20E1, 0xC0C2, 0x4084, r.randrange(32)]))
        words[pos:pos + len(body)] = body
        if pos < 32:
            words[0] = pos
    return words


def setting(r, sel, hot=0):
    pin = r.choice((hot, hot, hot, 0, 1, 5, 7, 8, 14, 15, 19, r.randrange(32)))        # hot: settings often share a pin
    if sel == 0:
        return r.choice((0, 1, 1, 1, 1, 2, 3, 5))
    if sel == 1:
        return pin | r.choice((hot, hot, 4, 8, 30)) << 5 | r.choice((0, 3, 8, 15, 29)) << 10
    if sel == 2:
        return r.randrange(8) | pin << 3 | r.randrange(4) << 8 | r.randrange(32) << 10
    if sel == 3:
        return r.randrange(64) << 8 | r.choice((63, r.randrange(64)))
    if sel == 5:
        return r.randrange(16) | r.choice((0, 1, 7, 8, 16, r.randrange(32))) << 4 | r.randrange(4) << 9
    if sel == 7:
        return r.choice((0, 1, 2, 5, 9, 20, 40))
    if sel == 8:
        return r.choice((r.randrange(0x10000), 1 << r.randrange(13)))
    if sel == 9:
        return r.choice((0, 1, 2, 5, 8, 8, 12, 16))
    if sel == 10:
        return r.choice((0, 1, 4, 5, 6, 7))
    if sel == 11:
        return pin | r.randrange(64) << 5 | (0 if V20 else r.randrange(32) << 11)
    if sel == 15:
        return 0 if V20 else pin | r.randrange(8) << 5 | r.choice((0, 8, 8, 16, 1, 7, r.randrange(32))) << 8
    return r.randrange(0x10000)


async def after_edge(dut):
    """Just after the next rising edge: there the registers of spi_host change, which these tests overwrite. Not at the falling
    edge: prog_mem reads the host signals there, so they must be stable by then, as they are in the chip."""
    await RisingEdge(dut.clk)
    await Timer(1, unit="ns")


@cocotb.test(skip=GL)
async def test_random_programs(dut):
    """Every register of both state machines, every pin, every clock."""
    r = random.Random(SEED)
    r2 = random.Random(SEED + 1)                             # its own, so that old seeds still give the same programs
    cocotb.start_soon(Clock(dut.clk, 20834, unit="ps").start())
    dut.ena.value = 1
    dut.ui_in.value = 1
    dut.uio_in.value = 0
    dut.rst_n.value = 0
    for _ in range(4):
        await after_edge(dut)
    dut.rst_n.value = 1
    for _ in range(4):
        await after_edge(dut)
    chip = Chip()
    u = dut.user_project.u_host
    inputs, todo, clock, ran, seen, errors = 0, [], 0, [0, 0], set(), set()
    busy, quiet, moved = 0, 0.1, [0, 0]
    borrowed = 0
    while clock < CLOCKS:
        # ------------------------------------------------ what the host does in this clock
        if not todo and clock >= busy:                       # a new program
            mask = r.choice((1, 2, 3, 3))
            todo = [{"run": chip.run & ~mask}, {"rst_sm": mask, "rst_cfg": mask * r.randrange(2), "rst_pins": r.random() < 0.2}]
            hot = r.randrange(20)
            for i in (0, 1):
                if mask >> i & 1:
                    todo += [{"mem": (1 << i, a, w)} for a, w in enumerate(program(r))]
                    todo += [{"cfg": (1 << i, sel, setting(r, sel, hot))} for sel in range(16) if r.random() < 0.8]
            todo += [{"run": 3}]
            busy = clock + len(todo) + r.randrange(100, 900)
            quiet = r.choice((0.02, 0.1, 0.5))
        if todo:
            host = todo.pop(0)
        else:
            host = {}
            if r.random() < 0.06:
                host["push"] = (r.choice((1, 2)), r.choice((r.randrange(0x10000), 0xFFFF, 0)))
            if r.random() < 0.05:
                host["pop"] = r.choice((1, 2))
            k = r.random()
            if k < 0.03:
                host["irq_clr"] = r.randrange(4)
            elif k < 0.033:
                host["rst_q"] = r.randrange(1, 4)
            elif k < 0.035:
                host["run"] = r.choice((0, 1, 2, 3, 3, 3))
            elif k < 0.037:
                sel = r.choice((4, 4, 4, 8, 0, 5))
                host["cfg"] = (r.choice((1, 2)), sel, setting(r, sel))
            elif k < 0.039:
                host["mem"] = (r.choice((1, 2, 3)), r.randrange(64), instruction(r))
            elif k < 0.0395:
                host["rst_sm"] = r.choice((1, 2, 3))
            for i in (0, 1):                                 # send on what has stopped or waits for a long time
                if clock - moved[i] > 40 and r.random() < 0.08 and not {"cfg", "rst_sm"} & set(host):
                    host["cfg"] = (1 << i, 4, r.randrange(64))
        if "run" in host:
            u.run_mask.value = host["run"]
        if "mem" in host:
            u.imem_we.value, u.imem_addr.value, u.imem_data.value = host["mem"]
        if "cfg" in host:
            u.cfg_we.value, u.cfg_sel.value, u.cfg_data.value = host["cfg"]
        if "push" in host:
            u.txq_push.value, u.txq_data.value = host["push"]
        for name, reg in (("pop", "rxq_pop"), ("irq_clr", "irq_clr"), ("rst_sm", "rst_sm"), ("rst_cfg", "rst_cfg"),
                          ("rst_q", "rst_q"), ("rst_pins", "rst_pins")):
            if host.get(name):
                getattr(u, reg).value = int(host[name])
        chip.run = host.get("run", chip.run)
        # command 0E: the host borrows the read port of a stopped state machine. With the SRAM that machine then waits one clock
        which = r2.choice((0, 1, 2)) & ~chip.run
        if which:
            u.rb_mem_sel.value, u.wr_addr.value = which, r2.randrange(64)
            borrowed += 1
            host["borrow"] = which
        # ------------------------------------------------ the pins
        if r.random() < quiet:
            inputs ^= r.choice((1 << r.randrange(13), 1 << r.randrange(13), r.randrange(1 << 13)))
        if quiet < 0.1 and r.random() < 0.7:                 # often the world reads back what the chip drives
            inputs = inputs & ~0xFF | chip.out & 0xFF
        dut.ui_in.value = (inputs >> 8) << 3 | 1
        dut.uio_in.value = inputs & 0xFF
        before = [(sm.pc, sm.mem[sm.pc], sm.imm) for sm in chip.sm]
        chip.step(inputs, host)
        await after_edge(dut)
        clock += 1
        # ------------------------------------------------ compare
        for i, sm in enumerate(chip.sm):
            got, want = int(dut.probe_sm0.value if i == 0 else dut.probe_sm1.value), pack(sm)
            if got != want:
                g, w = unpack(got), unpack(want)
                diff = ", ".join(f"{k}: RTL {g[k]:x} model {w[k]:x}" for k in g if g[k] != w[k])
                raise AssertionError(f"seed {SEED}, clock {clock}, SM{i} after {before[i][0]}: {before[i][1]:04x}"
                                     f" (constant: {before[i][2]}): {diff}")
            errors.add(sm.err if sm.err < 7 else 0)
            if sm.pc != before[i][0]:
                ran[i] += 1
                moved[i] = clock
                seen.add(before[i][1] & 0xE0E0)
            if sm.rxq.words:
                head = int(dut.probe_rx.value) >> (16 * i) & 0xFFFF
                assert head == sm.rxq.words[0], f"seed {SEED}, clock {clock}, SM{i}: RX word {head:04x} != {sm.rxq.words[0]:04x}"
        got = (int(dut.probe_flags.value), int(dut.uo_out.value) & 0x7F, int(dut.uio_out.value), int(dut.uio_oe.value))
        want = (chip.flags, chip.out >> 8 & 0x7F, chip.out & 0xFF, chip.dir & 0xFF)
        assert got == want, (f"seed {SEED}, clock {clock}: IRQ flags, uo, uio, uio_oe = RTL {got}, model {want};"
                             f" SM0 {before[0][1]:04x}, SM1 {before[1][1]:04x}")
    dut._log.info(f"seed {SEED}: {clock} clocks equal, {ran[0]} + {ran[1]} instructions, {len(seen)} of 64 kinds,"
                  f" errors {sorted(errors)}, {borrowed} read-backs")
    assert borrowed > 100
    assert min(ran) > clock // 50, f"too little ran: {ran}"
