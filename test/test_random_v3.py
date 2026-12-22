# SPDX-FileCopyrightText: © 2026 Siddhartha
# SPDX-License-Identifier: Apache-2.0
"""Random V3 settings with random programs, pins, queue traffic, debugger commands, commits and aborts: the RTL against
model_v3.py, in every clock. RTL only, like test_random.py, and the same idea: the settings go in behind the SPI interface.

    make COCOTB_TEST_MODULES=test_random_v3 SEED=7 CLOCKS=400000
"""

import os
import random

import cocotb
from cocotb.clock import Clock
from cocotb.triggers import FallingEdge

from model_v3 import Chip3
from test_random import FIELDS, GL, pack, unpack, program, setting, instruction

SEED = int(os.environ.get("SEED", "1"))
CLOCKS = int(os.environ.get("CLOCKS", "60000"))
SKIP = GL or bool(os.environ.get("NOFAB"))
MODE = {"run": 0, "halt": 1, "step": 2}
V3 = [("live", 1), ("armed", 1), ("ending", 1), ("attn", 1), ("result", 4), ("events", 16), ("over", 8), ("moves", 32),
      ("dropped", 8), ("missed1", 8), ("missed0", 8), ("late", 8), ("lut", 4), ("t_busy", 2), ("sh_busy", 2), ("new", 2),
      ("lost", 2), ("due", 16), ("dbg1", 4), ("dbg0", 4)]


def settings_v3(r, hot):
    """A mostly sensible image: pins often shared with the programs, small numbers so that much happens."""
    s = {0: 1, 1: r.choice((0, 0, 1, 2, 1, 2, 3 if r.random() < 0.1 else 0)), 2: r.randrange(0x10000), 3: r.randrange(4), 0x502: r.choice((0, 0, 1, 2, 3))}
    for i in range(13):
        s[0x10 + i] = r.choice((0, 0, 0, 1, 2, 3, 7))
    for i in range(8):
        s[0x20 + i] = r.randrange(13) | r.choice((0x10, 0x20, 0x30, 0x50, 0x60, 0x70, 0))
    pins = r.sample(range(15), 6)
    if hot < 15 and hot not in pins:
        pins[r.randrange(6)] = hot
    widths = [r.choice((1, 2, 3, 4, 8, 8, 16)) for _ in (0, 1)]
    modes = [r.choice((0, 1, 1, 1, 1, 2, 3, 4)) for _ in (0, 1)]
    roles, src = [], []
    for k in (0, 1):
        a = [t for t in (0, 1) if modes[t] == 1] + [2]
        src.append(r.choice(a))
        roles.append(r.choice((0, 1, 1, 2, 2)))
    for t in (0, 1):
        w = [widths[k] for k in (0, 1) if src[k] == t] or [4]
        s.update({0x100 + 16 * t: modes[t], 0x101 + 16 * t: r.choice((1, 1, 2, 3, 5, 9)),
                  0x102 + 16 * t: 2 * max(w) * r.choice((1, 1, 2, 3)) if r.random() < 0.8 else 2 * r.randrange(1, 40),
                  0x103 + 16 * t: r.choice((pins[2 * t], pins[2 * t], 31)), 0x104 + 16 * t: r.choice((pins[2 * t + 1], 31)),
                  0x105 + 16 * t: r.choice((0, 0, 1, 4)), 0x106 + 16 * t: r.choice((0, 0, 1, 4)),
                  0x107 + 16 * t: r.choice((1, 1, 1, 2, 3, 4, 5, r.randrange(16))), 0x108 + 16 * t: r.randrange(8)})
    for k in (0, 1):
        s.update({0x200 + 16 * k: roles[k], 0x201 + 16 * k: widths[k], 0x202 + 16 * k: pins[4 + k] if roles[k] == 1 else r.randrange(20),
                  0x203 + 16 * k: src[k], 0x204 + 16 * k: r.randrange(2), 0x205 + 16 * k: r.randrange(8)})
    for i in range(4):
        s.update({0x300 + 4 * i: r.randrange(0x8000), 0x301 + 4 * i: r.randrange(0x800) | r.choice((0x100, 0x100, 0)), 0x302 + 4 * i: r.randrange(0x10000)})
    for m in (0x400, 0x404):
        s.update({m: r.randrange(0x10000), m + 1: r.choice((0, 1, 3, 0x81, 0xFFFF)), m + 2: r.randrange(16)})
    s.update({0x410: r.randrange(60), 0x411: 0, 0x412: r.choice((1, 2, 7, 20, 50)), 0x413: 0, 0x414: r.randrange(16)})
    return s


def busy_program(r):
    """Programs that move words, so that routes and shifters have something to do."""
    return r.choice(([0x80A0, 0xA0C7, 0x8020, 0], [0x80A0, 0xA0C7, 0x8020, 0], [0x80A0, 0xA0C7, 0x8020, 0], [0xA0C1, 0x8020, 0x0040, 0], [0x4001, 0x4001, 0x8020, 0], [0x80A0, 0x6001, 0x6001, 0x0001]))


@cocotb.test(skip=SKIP)
async def test_random_v3(dut):
    """State machines, queues, pins and every V3 block, every clock."""
    r = random.Random(SEED)
    cocotb.start_soon(Clock(dut.clk, 20834, unit="ps").start())
    dut.ena.value, dut.ui_in.value, dut.uio_in.value, dut.rst_n.value = 1, 1, 0, 0
    for _ in range(4):
        await FallingEdge(dut.clk)
    dut.rst_n.value = 1
    for _ in range(4):
        await FallingEdge(dut.clk)
    chip = Chip3()
    u = dut.user_project.u_host
    # the free running time base started with the reset
    chip.now = int(dut.user_project.u_v3.now.value)
    inputs, todo, clock, busy, quiet = 0, [], 0, 0, 0.1
    pushy = popy = 0.1
    stats = dict(commits=0, refused=0, armed=0, moves=0, bursts=0, matches=0, halts=0, faults=0, missed=0)
    last_moves, old_busy = 0, 0
    while clock < CLOCKS:
        if not todo and clock >= busy:
            hot = r.randrange(20)
            todo = [{"ctl": 0} for _ in range(r.randrange(2))] + [{}] * r.randrange(30)
            todo += [{"run": 0, "clean": 1} if r.random() < 0.3 else {"run": 0, "ctl": 3}, {"rst_sm": 3, "rst_cfg": r.randrange(4), "rst_pins": r.random() < 0.3}]
            for i in (0, 1):
                words = busy_program(r) + [0] * 60 if r.random() < 0.6 else program(r)
                todo += [{"mem": (1 << i, a, w)} for a, w in enumerate(words) if chip.sm[i].mem[a] != w]
                todo += [{"cfg": (1 << i, sel, setting(r, sel, hot))} for sel in range(16) if r.random() < 0.5]
                if words[4:] == [0] * 60:
                    todo += [{"cfg": (1 << i, 3, 0x003F)}, {"cfg": (1 << i, 4, 0)}]
            todo += [{"x": kv} for kv in settings_v3(r, hot).items()]
            if r.random() < 0.5:
                todo += [{"x": (0x500 + r.randrange(2), 0x8000 | r.randrange(8))}]
            late = r.random() < 0.3
            todo += [{"ctl": 1}] + [{}] * 18 + [{"ctl": 2}] + ([{"run": 3}] if not late else [])
            busy = clock + len(todo) + r.randrange(100, 1200)
            quiet = r.choice((0.02, 0.1, 0.5))
            pushy, popy = r.choice((0.01, 0.02, 0.1, 0.4)), r.choice((0, 0, 0.02, 0.1, 0.4))       # often one side is late
        if todo:
            host = dict(todo.pop(0))
        else:
            host = {}
            if r.random() < pushy:
                host["push"] = (r.choice((1, 2, 3)), r.randrange(0x10000))
            if r.random() < popy:
                host["pop"] = r.choice((1, 2, 3))
            k = r.random()
            if k < 0.01:
                host["irq_clr"] = r.randrange(4)
            elif k < 0.02:
                host["irq_set"] = r.randrange(4)
            elif k < 0.03:
                host["dbg"] = (r.choice((1, 2, 3)), r.choice((0, 1, 1, 2, 2, 3)))
            elif k < 0.04:
                host["ack"] = r.randrange(0x10000)
            elif k < 0.045:
                host["rst_q"] = r.randrange(1, 4)
            elif k < 0.0465:
                host["ctl"] = r.choice((0, 1, 2, 3, 4, 2, 2))
            elif k < 0.048:
                host["run"] = r.choice((0, 1, 2, 3, 3, 3))
            elif k < 0.050:
                host["x"] = (r.choice((0x500, 0x501, 0x502, 1, 0x100)), r.choice((0, 0x8001, 0x8002, 3)))
            elif k < 0.051:
                host["rst_sm"] = r.choice((1, 2, 3))
            elif k < 0.055:
                host["stamp_read"] = r.randrange(2)
        if chip.checking:                                    # over SPI nothing can arrive within these 17 clocks
            host.pop("x", None)
            host.pop("ctl", None)
        if "pop" in host:                                    # spi_host asks only for words that it announced: not in a queue
            for k in (0, 1):                                 # that belongs to a route or to a halted machine
                if (chip.live and chip.at(1) >> k & 1) or (chip.sm[k].mode == "halt" and not chip.at(0x502) & 2):
                    host["pop"] &= ~(1 << k)
        if "run" in host:
            u.run_mask.value = host["run"]
        if "mem" in host:
            u.imem_we.value, u.imem_addr.value, u.imem_data.value = host["mem"]
        if "cfg" in host:
            u.cfg_we.value, u.cfg_sel.value, u.cfg_data.value = host["cfg"]
        if "push" in host:
            u.txq_push.value, u.txq_data.value = host["push"]
        if "x" in host:
            u.x_we.value, u.x_addr.value, u.x_data.value = 1, host["x"][0], host["x"][1]
        if "stamp_read" in host:
            u.x_rd.value, u.x_addr.value = 1, 0x800C + 2 * host["stamp_read"]
        if "ctl" in host:
            u.ctl.value, u.x_op.value = 1, host["ctl"]
        if "dbg" in host:
            u.dbg_cmd.value, u.x_op.value = host["dbg"]
        if "ack" in host:
            u.ev_ack.value, u.x_data.value = 1, host["ack"]
        for name, reg in (("pop", "rxq_pop"), ("irq_clr", "irq_clr"), ("irq_set", "irq_set"), ("rst_sm", "rst_sm"),
                          ("rst_cfg", "rst_cfg"), ("rst_q", "rst_q"), ("rst_pins", "rst_pins"), ("clean", "clean")):
            if host.get(name):
                getattr(u, reg).value = int(host[name])
        chip.run = host.get("run", chip.run)
        if r.random() < quiet:
            inputs ^= r.choice((1 << r.randrange(13), 1 << r.randrange(13), r.randrange(1 << 13)))
        dut.ui_in.value = (inputs >> 8) << 3 | 1
        dut.uio_in.value = inputs & 0xFF
        before = [(sm.pc, sm.mem[sm.pc], sm.mode) for sm in chip.sm]
        chip.step(inputs, host)
        await FallingEdge(dut.clk)
        clock += 1
        where = f"seed {SEED}, clock {clock}, host {host}"
        for i, sm in enumerate(chip.sm):
            got, want = int(dut.probe_sm0.value if i == 0 else dut.probe_sm1.value), pack(sm)
            if got != want:
                g, w = unpack(got), unpack(want)
                raise AssertionError(f"{where}: SM{i} after {before[i]}: " + ", ".join(f"{k}: RTL {g[k]:x} model {w[k]:x}" for k in g if g[k] != w[k]))
        got = (int(dut.probe_flags.value), int(dut.uo_out.value) & 0x7F, int(dut.uio_out.value), int(dut.uio_oe.value))
        want = (chip.flags, chip.out >> 8 & 0x7F, chip.out & 0xFF, chip.dir & 0xFF)
        assert got == want, f"{where}: flags, uo, uio, oe = RTL {got}, model {want}"
        v, g = int(dut.probe_v3.value), {}
        for name, width in reversed(V3):
            g[name] = v & ((1 << width) - 1)
            v >>= width
        t, s = chip.timer, chip.shift
        sb = [int(sh.on_air or (chip.at(0x200 + 16 * i) == 2 and (sh.hold is not None or any(sh.pipe)))) for i, sh in enumerate(s)]
        w = dict(live=chip.live, armed=chip.armed, ending=chip.ending, attn=chip.attn, result=chip.result,
                 events=chip.flag << 9 | (chip.over != 0) << 8 | chip.pend, over=chip.over, moves=chip.moves, dropped=chip.dropped,
                 missed1=t[1].missed, missed0=t[0].missed, late=chip.late, lut=sum(b << i for i, b in enumerate(chip.lut)),
                 t_busy=sum((x.job is not None) << i for i, x in enumerate(t)), sh_busy=sb[0] | sb[1] << 1,
                 new=t[0].new | t[1].new << 1, lost=t[0].lost | t[1].lost << 1, due=chip.due_at,
                 dbg0=MODE[chip.sm[0].mode] << 2 | chip.sm[0].why, dbg1=MODE[chip.sm[1].mode] << 2 | chip.sm[1].why)
        if chip.checking and chip.check_bad:                 # the check takes 17 clocks and may find it at any of them
            assert g["result"] in (0, 4, 5, 6), f"{where}: {g['result']} during the check"
            g["result"] = w["result"]
        if w["result"] == -1:
            assert g["result"] in (4, 5, 6), f"{where}: the model refuses this image, the RTL says {g['result']}"
            g["result"] = -1
        diff = {k: (hex(g[k]), hex(int(w[k]))) for k in g if g[k] != int(w[k])}
        assert not diff, f"{where}: (RTL, model) {diff}"
        # how much really happened
        if host.get("ctl") == 1:
            stats["commits" if chip.result == 0 else "refused"] += 1
        stats["armed"] += chip.armed
        stats["moves"] += max(0, chip.moves - last_moves)
        last_moves = chip.moves
        stats["bursts"] += bin(w["t_busy"] & ~old_busy).count("1")
        old_busy = w["t_busy"]
        stats["halts"] += any(sm.mode == "halt" and b[2] != "halt" for sm, b in zip(chip.sm, before))
        stats["matches"] += chip.flag & 3 != 0
        stats["faults"] += chip.flag >> 4 & 1
        stats["missed"] = max(stats["missed"], t[0].missed, t[1].missed, chip.late)
    dut._log.info(f"seed {SEED}: {clock} clocks equal. {stats}")
    assert min(stats.values()) > 0, stats
