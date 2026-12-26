# SPDX-FileCopyrightText: © 2026 Siddhartha
# SPDX-License-Identifier: Apache-2.0
"""A second, independent description of the engine: what every register must hold after every clock.

test_random.py runs random programs on the RTL and on this model and compares them in every clock.
The model is written from docs/info.md and the instruction list, one instruction at a time, not from
the structure of the Verilog. It covers everything behind the SPI interface: both state machines, the
line units, the queues, the IRQ flags and the pins. It does not model the SPI interface itself.
"""

M16 = 0xFFFF
ERR_TIMEOUT, ERR_CRC, ERR_STUFF, ERR_LOST, ERR_ARB, ERR_BIT = 1, 2, 3, 4, 5, 6


def rev16(v):
    return int(f"{v:016b}"[::-1], 2)


def count16(field):
    """Bit counts of IN and OUT: 0 and everything above 16 mean 16."""
    return field if 1 <= field <= 16 else 16


class Queue:
    def __init__(self):
        self.words = []

    def step(self, clear, push, word, pop):
        """One clock. A push into a full queue is lost, also when a word leaves in the same clock."""
        had = len(self.words)
        if clear:
            self.words = []
            return
        if pop and had:
            self.words = self.words[1:]
        if push and had < 8:
            self.words = self.words + [word]


class Line:
    """Bit timer, line coder and CRC of one state machine."""

    def __init__(self):
        self.default_settings()
        self.cnt = self.last = self.before = self.run_val = self.hold = self.rx_bit = self.crc = self.sent = 0
        self.forget_message()
        self.tx = False

    def default_settings(self):
        self.bitlen = self.sample = self.poly = self.init = self.residue = 0
        self.set_line(0)

    def set_line(self, v):
        self.pin, self.resync, self.fall_only, self.nrzi = v & 31, v >> 5 & 1, v >> 6 & 1, v >> 7 & 1
        self.stuff, self.diff, self.check, tx = v >> 8 & 3, v >> 10 & 1, v >> 11 & 1, v >> 12 & 15
        self.tx_pin = tx - 1 if tx else self.pin

    def forget_message(self):
        self.ev = self.end = self.stuff_err = self.lost = self.bus_err = self.full = False
        self.active = self.gap = self.driven = False
        self.run = 0

    def error(self):
        if self.stuff_err:
            return ERR_STUFF
        if self.lost:
            return ERR_LOST
        if self.bus_err:
            return ERR_ARB if self.sent else ERR_BIT
        return 0

    def step(self, on, pins, do):
        """One clock. do = what the instruction asked for. Returns {pin: level} for the pins it drives."""
        level = pins >> self.pin & 1
        edge = self.resync and not self.tx and level != self.before and not (self.fall_only and level)
        timer = on and self.bitlen and not edge
        start = 0 if self.check else self.sample             # transmit: with the bus check, bits start at count 0
        event = timer and self.cnt == (start if self.tx else self.sample)
        stuffed = (self.stuff == 1 and self.run == 6) or (self.stuff >= 2 and self.run == 5)      # 1 USB, 2 CAN, 3 HDLC
        stuff_level = 1 - self.run_val if self.stuff == 2 else 0
        out, was_tx, old_ev = {}, self.tx, self.ev
        load = "tx_load" in do
        send = event and self.tx and not self.bus_err and (stuffed or self.full)
        if timer and self.tx and self.check and self.cnt == self.sample and self.driven and not self.bus_err \
                and level != self.last:
            new_bus_err, self.sent = True, self.last
        else:
            new_bus_err = self.bus_err

        def ran(bit):
            if self.stuff == 2:
                self.run = self.run + 1 if self.run and bit == self.run_val and not stuffed else 1
            else:
                self.run = (self.run + 1) & 7 if bit and not stuffed else 0
            self.run_val = bit

        if "take" in do or "forget" in do:
            self.ev = False
        new_lost = self.lost or (load and self.tx and self.gap)
        new_full = self.full or load
        new_active = self.active or load
        new_gap = self.gap
        if event and not self.tx:
            bit = int(level == self.last) if self.nrzi else level
            end = bool(self.diff and not level and not pins >> ((self.pin + 1) & 31) & 1)
            ran(bit)
            if end:
                self.run = 0
            self.last = level
            if end or not stuffed:
                new_lost = new_lost or (self.active and old_ev and "take" not in do)
                self.ev, self.rx_bit, self.end = True, bit, end
                if end:
                    new_active = False
            elif bit != stuff_level:
                self.stuff_err = True
        if event and self.tx:
            if send:
                bit = stuff_level if stuffed else self.hold
                lv = (self.last if bit else 1 - self.last) if self.nrzi else bit
                out[self.tx_pin] = lv
                if self.diff:
                    out[(self.tx_pin + 1) & 31] = 1 - lv
                ran(bit)
                self.last = lv
            elif self.active and not load:
                new_gap = True
            self.driven = bool(send)
            if not stuffed:
                self.ev = True
                new_full = load
        if load:
            self.ev = False
            self.hold = do["tx_load"]
        self.lost, self.full, self.active, self.gap = new_lost, new_full, new_active, new_gap
        self.bus_err = new_bus_err

        self.cnt = 0 if not on or edge or not self.bitlen or self.cnt >= self.bitlen - 1 else self.cnt + 1
        if "rx" in do or "tx" in do:
            self.forget_message()
            self.active = "rx" in do
            self.tx = "tx" in do
            self.last = level if self.tx else 1 - level
            if self.tx or was_tx:
                self.cnt = 0
        if "crc_start" in do:
            self.crc = self.init
        elif "crc_feed" in do:
            top = self.crc >> 15 ^ do["crc_feed"]
            self.crc = (self.crc << 1 & M16) ^ (self.poly if top else 0)
        self.before = level
        return out

    def reset(self):
        self.forget_message()
        self.tx, self.cnt, self.crc = False, 0, 0


class StateMachine:
    def __init__(self):
        self.mem = [0] * 64
        self.fetched = True                                  # SRAM: False in the clock after the host used this memory
        self.ir, self.iv, self.qa, self.q, self.move = 0, False, 0, 0, None   # instruction register and the word behind it
        self.loaded = False                                  # SRAM guard: no execution before the first write since the chip reset
        self.line = Line()
        self.txq, self.rxq = Queue(), Queue()
        self.start = 0
        self.frozen = False                                  # version 3: stopped together with the other machine
        self.default_settings()
        self.reset()

    # ---------------------------------------------------------------- settings
    def default_settings(self):
        for sel, v in ((0, 1), (1, 0), (2, 1 | 1 << 8 | 1 << 9 | 1 << 10), (3, 31), (5, 0), (6, 0), (7, 0), (15, 0)):
            self.setting(sel, v)
        self.watch = 0
        self.line.default_settings()

    def setting(self, sel, v):
        ln = self.line
        if sel == 0:
            self.clkdiv = v
        elif sel == 1:
            self.out_base, self.set_base, self.in_base = v & 31, v >> 5 & 31, v >> 10 & 31
        elif sel == 2:
            self.set_count, self.jmp_pin = min(v & 7, 5), v >> 3 & 31
            self.out_shr, self.in_shr, self.out_count = v >> 8 & 1, v >> 9 & 1, v >> 10 & 31
        elif sel == 3:
            self.wrap_bot, self.wrap_top = v >> 8 & 63, v & 63
        elif sel == 4:
            self.pc = self.start = v & 63
            self.move = "go"
            self.restart()
        elif sel == 5:
            self.far, self.jmp_low, self.autopush, self.err_en = v & 1, v >> 1 & 1, v >> 2 & 1, v >> 3 & 1
            self.push_thr, self.jmp_line, self.crc_pins = v >> 4 & 31 or 16, v >> 9 & 1, v >> 10 & 1
        elif sel == 6:
            self.err_addr = v & 63
        elif sel == 7:
            self.tlimit = v
        elif sel == 8:
            self.watch, self.pend = v & 0x1FFF, 0
        elif sel == 9:
            ln.bitlen = v
        elif sel == 10:
            ln.sample = v
        elif sel == 11:
            ln.set_line(v)
        elif sel == 12:
            ln.poly = v
        elif sel == 13:
            ln.init = v
        elif sel == 14:
            ln.residue = v
        elif sel == 15:
            self.side_pin, self.side_en, self.side_dir = v & 31, v >> 5 & 1, v >> 6 & 1
            self.autopull, self.pull_thr = v >> 7 & 1, v >> 8 & 31 or 16

    def restart(self):
        self.delay = self.div = self.waited = self.ln_cnt = 0
        self.irq_waiting = self.ln_loaded = self.imm = self.halted = self.waiting = False
        self.err = 0

    def reset(self):
        self.restart()
        self.pc = self.start
        self.move = "go"
        self.x = self.y = self.osr = self.isr = self.isr_cnt = self.pend = 0
        self.osr_cnt = 16
        self.imm_dst = 0
        self.line.reset()

    # ---------------------------------------------------------------- one clock
    def step(self, on, pins, changed, flags):
        """What this state machine does to the rest of the chip in one clock."""
        self.fx = {"pins": {}, "dirs": {}, "set": 0, "clr": 0, "push": None, "pop": False}
        self.pins, self.flags, self.do, self.served, self.side = pins, flags, {}, 0, None
        line_on = on and not self.halted
        tick = on and not self.frozen and (self.clkdiv <= 1 or self.div == self.clkdiv - 1)
        tick_ok = tick and bool(self.iv or self.delay)       # without an instruction the tick waits. A delay needs none
        self.old = self.pc                                   # for fetch(): the PC, the next two addresses, what the SRAM gives
        self.seq1 = self.next_pc()
        self.seq2 = self.wrap_bot if self.seq1 == self.wrap_top else (self.seq1 + 1) & 63
        self.q0, self.q1 = self.fetched and self.qa == self.pc, self.fetched and self.qa == self.seq1
        self.move = None
        self.div = 0 if not on or tick_ok else self.div if self.frozen or tick else (self.div + 1) & M16
        if tick_ok and self.delay:
            self.delay -= 1
        elif tick_ok and not self.halted:
            self.execute()
        drives = self.line.step(line_on, pins, self.do)
        drives.update(self.fx["pins"])                       # an instruction wins over the transmitter
        self.fx["pins"] = drives
        if self.side is not None:                            # side-set wins over both
            self.fx["dirs" if self.side_dir else "pins"][self.side_pin] = self.side
        if not on or "forget" in self.do:
            self.pend = 0
        else:
            self.pend = (self.pend & ~self.served) | (changed & self.watch)
        return self.fx

    def fetch(self, we, borrow):
        """The end of the clock. The next address in sequence is fetched ahead, any other change of the PC costs a clock."""
        if self.move == "go":
            a = self.pc
        elif self.move == "seq":
            a = self.seq2 if self.q1 else self.seq1
        else:
            a = self.seq1 if self.iv or self.q0 else self.old
        if self.fetched and (self.move == "seq" or not self.iv):
            self.ir = self.q
        self.iv = False if self.move == "go" or we else self.q1 if self.move == "seq" else self.iv or self.q0
        self.qa = a
        self.loaded = self.loaded or bool(we)
        self.fetched = self.loaded and not we and not borrow
        if self.fetched:
            self.q = self.mem[a]

    def next_pc(self):
        return self.wrap_bot if self.pc == self.wrap_top else (self.pc + 1) & 63

    def write(self, where, base, n, value):
        for i in range(n):
            self.fx[where][(base + i) & 31] = value >> i & 1 if i < 16 else 0

    def execute(self):
        self.waiting = False
        word = self.ir
        if self.imm:                                         # second word of LDI: data
            self.imm = False
            if self.imm_dst == 0:
                self.x = word
            elif self.imm_dst == 1:
                self.y = word
            elif self.imm_dst == 2:
                self.isr, self.isr_cnt = word, 0
            else:
                self.osr, self.osr_cnt = word, 0
            self.pc, self.move = self.next_pc(), "seq"
            return
        op, arg = word >> 13, word & 0xFF
        delay = word >> 8 & 31
        if op == 0 and self.far:
            delay &= 15
        if self.side_en:                                     # bit 11 is the side pin, the delay keeps the other bits
            self.side = delay >> 3 & 1
            delay = (delay >> 4) << 3 | delay & 7
        self.jump = None
        self.halt_now = False
        result = (self.JMP, self.WAIT, self.IN, self.OUT, self.PUSHPULL, self.MOV, self.IRQ, self.SET)[op](arg, word)
        if result == "wait":
            timed = arg >> 4 & 1 and (op == 4 or (op == 1 and arg >> 5 & 3))
            if timed and self.tlimit and self.waited == self.tlimit - 1:
                result = ERR_TIMEOUT
            else:
                self.waited = (self.waited + 1) & M16 if timed else 0
                self.waiting = True
                return
        self.waited = 0
        if isinstance(result, int):                          # an error: the instruction does not finish
            self.err = result
            self.irq_waiting, self.ln_cnt, self.ln_loaded = False, 0, False
            if self.err_en:
                self.pc, self.move = self.err_addr, "go"
            else:
                self.halted = True
            return
        if result == "again":                                # IN LINE, OUT LINE: more bits to come
            return
        self.ln_cnt, self.ln_loaded, self.irq_waiting = 0, False, False
        self.delay = delay
        if self.halt_now:
            self.halted = True
        else:
            self.pc, self.move = (self.next_pc(), "seq") if self.jump is None else (self.jump, "go")

    def far_addr(self, v):
        return v & (63 if self.far else 31)

    # ---------------------------------------------------------------- instructions
    # Each returns None (done), "wait" (not yet), "again" (one line bit done) or an error code
    def JMP(self, arg, word):
        c = arg >> 5
        if c == 0:
            yes = True
        elif c == 1:
            yes = self.x == 0
        elif c == 2:
            yes = self.x != 0
            self.x = (self.x - 1) & M16
        elif c == 3:
            yes = self.y == 0
        elif c == 4:
            yes = self.y != 0
            self.y = (self.y - 1) & M16
        elif c == 5:
            yes = self.x != self.y
        elif c == 6:
            yes = bool(self.line.end if self.jmp_line else self.pins >> self.jmp_pin & 1) != bool(self.jmp_low)
        else:
            yes = self.osr_cnt < (self.pull_thr if self.autopull else 16)
        if yes:
            self.jump = (arg & 31) | (32 if self.far and word >> 12 & 1 else 0)

    def WAIT(self, arg, word):
        want, src, idx = arg >> 7, arg >> 5 & 3, arg & 31
        if src == 0:
            return None if self.pins >> idx & 1 == want else "wait"
        if src == 1:
            return None if self.rel(16) >> (idx & 15) & 1 == want else "wait"
        if src == 2:
            if self.flags >> (idx & 1) & 1 != want:
                return "wait"
            if want:
                self.fx["clr"] |= 1 << (idx & 1)
            return None
        kind = idx & 15
        if kind == 0:
            if not self.pend:
                return "wait"
            k = (self.pend & -self.pend).bit_length() - 1    # lowest pin first
            pin = k if k < 8 else k + 7
            self.x = (self.pins >> pin & 1) << 15 | pin
            self.served = 1 << k
        elif kind == 1:
            if self.line.ev:
                self.do["take"] = 1
            if self.line.error():
                return self.line.error()
            if not self.line.ev:
                return "wait"
        elif kind == 2:
            self.do["forget"] = 1
        return None

    def rel(self, n):
        v = (self.pins >> self.in_base | self.pins << (32 - self.in_base)) & 0xFFFFFFFF
        return v & ((1 << n) - 1)

    def IN(self, arg, word):
        src, n = arg >> 5, count16(arg & 31)
        again = False
        if src == 4:
            if self.line.error():
                return self.line.error()
            if not self.line.ev:
                return "wait"
            if self.line.end:
                self.do["take"] = 1
                return None
            v, again, n = self.line.rx_bit, self.ln_cnt + 1 != n, 1
        else:
            tx, rx = len(self.txq.words), len(self.rxq.words)
            status = (rx == 8) << 4 | (tx == 8) << 3 | (tx == 0) << 2 | self.flags
            v = (self.rel(16), self.x, self.y, 0, 0, status, self.isr, self.osr)[src] & ((1 << n) - 1)
        isr = (v << 16 | self.isr) >> n & M16 if self.in_shr else (self.isr << n | v) & M16
        cnt = min(16, self.isr_cnt + n)
        if self.autopush and cnt >= self.push_thr:
            if len(self.rxq.words) == 8:
                return "wait"
            self.fx["push"], isr, cnt = isr, 0, 0
        self.isr, self.isr_cnt = isr, cnt
        if src == 4:
            self.do["take"] = 1
            self.do["crc_feed"] = v
        elif src == 0 and self.crc_pins:
            self.do["crc_feed"] = v & 1
        if again:
            self.ln_cnt += 1
            return "again"
        return None

    def OUT(self, arg, word):
        dst, n = arg >> 5, count16(arg & 31)
        if dst == 7:
            if self.line.error():
                return self.line.error()
            if self.ln_loaded:                               # the bit was handed over: wait for its start on the line
                if not self.line.ev:
                    return "wait"
                self.do["take"] = 1
                if self.ln_cnt + 1 != n:
                    self.ln_cnt += 1
                    self.ln_loaded = False
                    return "again"
                return None
            n = 1
        osr, cnt = self.osr, self.osr_cnt
        if self.autopull and cnt >= self.pull_thr:           # used up: this OUT takes its bits from the next word
            if not self.txq.words:
                return "wait"
            osr, cnt = self.txq.words[0], 0
            self.fx["pop"] = True
        if self.out_shr:
            v, self.osr = osr & ((1 << n) - 1), osr >> n
        else:
            v, self.osr = osr >> (16 - n), osr << n & M16
        self.osr_cnt = min(16, cnt + n)
        if dst == 0:
            self.write("pins", self.out_base, n, v)
            if self.crc_pins:
                self.do["crc_feed"] = v & 1
        elif dst == 1:
            self.x = v
        elif dst == 2:
            self.y = v
        elif dst == 4:
            self.write("dirs", self.out_base, n, v)
        elif dst == 5:
            self.jump = self.far_addr(v)
        elif dst == 6:
            self.isr, self.isr_cnt = v, n
        elif dst == 7:
            self.do["tx_load"] = self.do["crc_feed"] = v
            self.ln_loaded = True
            return "again"
        return None

    def PUSHPULL(self, arg, word):
        block = arg >> 5 & 1
        if arg >> 7:
            if self.txq.words:
                self.osr = self.txq.words[0]
                self.fx["pop"] = True
            elif block:
                return "wait"
            else:
                self.osr = self.x
            self.osr_cnt = 0
        else:
            if len(self.rxq.words) < 8:
                self.fx["push"] = self.isr
            elif block:
                return "wait"
            self.isr = self.isr_cnt = 0
        return None

    def MOV(self, arg, word):
        dst, how, src = arg >> 5, arg >> 3 & 3, arg & 7
        v = (self.rel(16), self.x, self.y, 0, self.line.crc, 0 if self.txq.words else M16, self.isr, self.osr)[src]
        if how >= 2:
            v = rev16(v)
        if how & 1:
            v ^= M16
        if dst == 0:
            self.write("pins", self.out_base, self.out_count, v)
        elif dst == 1:
            self.x = v
        elif dst == 2:
            self.y = v
        elif dst == 5:
            self.jump = self.far_addr(v)
        elif dst == 6:
            self.isr, self.isr_cnt = v, 0
        elif dst == 7:
            self.osr, self.osr_cnt = v, 0

    def IRQ(self, arg, word):
        kind, low, bit = arg >> 5, arg & 31, 1 << (arg & 1)
        if kind == 4:
            self.err, self.halt_now = low, True
        elif kind == 5:
            self.err = low
        elif kind == 6:
            what = arg & 3
            if what == 0:
                self.do["crc_start"] = 1
            elif what == 1:
                return ERR_CRC if self.line.crc != self.line.residue else None
            else:
                self.do["rx" if what == 2 else "tx"] = 1
        elif kind == 7:
            self.imm, self.imm_dst = True, arg & 3
        elif kind >= 2:
            self.fx["clr"] |= bit
        elif self.irq_waiting:
            if self.flags & bit:
                return "wait"
        else:
            self.fx["set"] |= bit
            if kind == 1:
                self.irq_waiting = True
                return "wait"
        return None

    def SET(self, arg, word):
        dst, v = arg >> 5, arg & 31
        if dst == 0:
            self.write("pins", self.set_base, self.set_count, v)
        elif dst == 1:
            self.x = v
        elif dst == 2:
            self.y = v
        elif dst == 4:
            self.write("dirs", self.set_base, self.set_count, v)


class Chip:
    """Both state machines, the IRQ flags and the pins."""

    def __init__(self):
        self.sm = [StateMachine(), StateMachine()]
        self.out = self.dir = 0                              # 20 pins
        self.flags = 0
        self.sync = [0, 0, 0]                                # inputs 1, 2 and 3 clocks ago: {ui[7:3], uio[7:0]}
        self.run = 0

    def step(self, inputs, host):
        """One clock. inputs = {ui[7:3], uio[7:0]} just before the edge. host = what the SPI interface asks for:
        mem (sm mask, address, word), cfg (sm mask, setting, value), push (mask, word), pop, irq_clr,
        rst_sm, rst_cfg, rst_q (masks), rst_pins."""
        seen = self.sync[1]
        pins = seen & 0xFF | self.out & 0x7F00 | (seen >> 8) << 15
        changed = self.sync[1] ^ self.sync[2]
        fx = [sm.step(bool(self.run >> i & 1), pins, changed, self.flags) for i, sm in enumerate(self.sm)]
        out, dirs, fset, fclr = self.out, self.dir, 0, host.get("irq_clr", 0)
        for f in fx:                                         # the higher state machine wins
            for pin, v in f["pins"].items():
                out = out & ~(1 << pin) | v << pin
            for pin, v in f["dirs"].items():
                dirs = dirs & ~(1 << pin) | v << pin
            fset |= f["set"]
            fclr |= f["clr"]
        self.out, self.dir = (0, 0) if host.get("rst_pins") else (out & 0xFFFFF, dirs & 0xFFFFF)
        self.flags = self.flags & ~fclr | fset
        self.sync = [inputs, self.sync[0], self.sync[1]]
        push = host.get("push", (0, 0))
        for i, (sm, f) in enumerate(zip(self.sm, fx)):
            clear = (host.get("rst_sm", 0) | host.get("rst_q", 0)) >> i & 1
            sm.txq.step(clear, push[0] >> i & 1, push[1], f["pop"])
            sm.rxq.step(clear, f["push"] is not None, f["push"], host.get("pop", 0) >> i & 1)
            if "cfg" in host and host["cfg"][0] >> i & 1:
                sm.setting(*host["cfg"][1:])
            if host.get("rst_sm", 0) >> i & 1:
                sm.reset()
            if host.get("rst_cfg", 0) >> i & 1:
                sm.default_settings()
                sm.pc = sm.start = 0
                sm.move = "go"
            if "mem" in host and host["mem"][0] >> i & 1:
                sm.mem[host["mem"][1]] = host["mem"][2]
            sm.fetch((host["mem"][0] if "mem" in host else 0) >> i & 1, host.get("borrow", 0) >> i & 1)
