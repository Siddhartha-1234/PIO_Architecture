# SPDX-FileCopyrightText: © 2026 Siddhartha
# SPDX-License-Identifier: Apache-2.0
"""An independent description of version 3, clock by clock, for test_random_v3.py.

Written from docs/v3.md, not from the Verilog: a burst is a coroutine that waits and toggles, a shifter is a list of
bits, a queue route moves list elements. The settings are a dictionary, address -> word.
"""

import json
import os

from model import Chip, StateMachine, M16

HERE = os.path.dirname(os.path.abspath(__file__))
ABI = json.load(open(os.path.join(os.environ.get("V3_ROOT", os.path.join(HERE, "..")), "spec", "abi.yaml"), encoding="utf-8"))
BITS = {r["addr"]: r["mask"] for r in ABI["registers"]}         # the bits that exist

GONE = {0x100: 7, 0x110: 7, 0x200: 3, 0x210: 3, 0x402: 15, 0x406: 15, 0x414: 31, 0x109: 0xFFFF, 0x119: 0xFFFF, 0x206: 3, 0x216: 3, 0x301: 0x7E0, 0x305: 0x7E0, 0x309: 0x7E0, 0x30D: 0x7E0}


class Taken:
    """What a state machine sees of a queue end that a shifter uses: always empty, or always full."""

    def __init__(self, full):
        self.words = [0] * 8 if full else []


class Machine(StateMachine):
    """A state machine with the debugger in front of every new instruction."""

    def __init__(self):
        self.mode, self.why, self.req, self.skip, self.issued, self.bp = "run", 0, False, False, False, None
        super().__init__()

    def execute(self):
        fresh = not (self.waiting or self.imm or self.irq_waiting or self.ln_loaded or self.ln_cnt)
        if fresh:
            at_bp = self.bp == self.pc and not self.skip
            if self.mode == "halt":
                return
            if self.mode == "step" and self.issued:
                self.mode, self.why, self.req = "halt", 3, False
                return
            if self.mode == "run" and (self.req or at_bp):
                self.mode, self.why, self.req = "halt", 1 if self.req else 2, False
                return
            self.skip, self.issued = False, True
        super().execute()


class Timer:
    def __init__(self):
        self.stamp, self.off()
        self.stop()

    stamp = 0

    def off(self):
        self.new = self.lost = False
        self.missed = 0

    def stop(self):
        self.job, self.sclk, self.sel, self.done = None, 0, 0, False

    def burst(self, half, toggles, lead, hold):
        self.sel = 1
        for _ in range(lead):
            yield None
        k = 0
        while k < toggles:
            for _ in range(half - 1):
                yield None
            if k % 2 == 0 and self.need:                     # the clock waits at its idle level
                yield None
                while self.need:
                    yield None
                yield None                                   # and then gives a full half period again
                continue
            k += 1
            self.sclk ^= 1
            last = k == toggles
            if last and hold == 0:
                self.sel, self.done, self.job = 0, True, None
            yield ("lead" if k % 2 else "trail", last)
        for _ in range(hold - 1):
            yield None
        self.sel, self.done, self.job = 0, True, None
        yield None

    def single(self, half):
        self.sclk = 1
        for _ in range(half - 1):
            yield None
        self.sclk, self.done, self.job = 0, True, None
        yield None

    def pwm(self, high, low):
        while True:
            self.sclk = 1
            for _ in range(high - 1):
                yield None
            self.sclk = 0
            yield None
            for _ in range(low - 1):
                yield None
            if self.finish:
                self.done, self.job = True, None
                yield None
            else:
                self.sclk = 1
                yield None


class Shifter:
    def __init__(self):
        self.stop()

    def stop(self):
        self.hold, self.bits, self.on_air = None, [], False  # transmit: bits[0] is on the pin
        self.keep = self.seen = False                        # keep: a word whose frame ended before anybody sampled it
        self.got, self.leads, self.pipe = [], 0, [False] * 3
        self.done = self.fault = False


class Chip3(Chip):
    def __init__(self):
        super().__init__()
        self.sm = [Machine(), Machine()]
        self.set = {}
        self.live = self.armed = self.ending = self.attn = False
        self.checking, self.check_bad = 0, False
        self.result = 0
        self.q, self.streak = [0] * 13, [0] * 13             # glitch filters
        self.seen = 0                                        # the inputs as seen one clock ago
        self.hits_before, self.wrong_before = [False, False], False      # both are used one clock after they happen
        self.pend = self.over = self.flag = 0
        self.moves = self.dropped = 0
        self.timer, self.shift = [Timer(), Timer()], [Shifter(), Shifter()]
        self.lut = [0] * 4
        self.left, self.running, self.late, self.due_at, self.now = 0, False, 0, 0, 0

    def at(self, a):
        return self.set.get(a, 31 if a in (0x103, 0x104, 0x113, 0x114, 0x202, 0x212) else 0)

    # ---------------------------------------------------------------- the check at the commit
    def refused(self):
        at, outputs = self.at, []
        for t in (0x100, 0x110):
            mode = at(t)
            if mode > 4 or (mode in (1, 2, 3) and not at(t + 1)) or (mode in (1, 3) and not at(t + 2)) or (mode == 1 and at(t + 2) & 1):
                return True
            outputs += [at(t + i) for i in (3, 4) if mode and at(t + i) != 31]
        for s in (0x200, 0x210):
            role = at(s)
            if role == 3 or (role and not (1 <= at(s + 1) <= 16 and at(s + 2) <= 19 and at(s + 3) < 3
                                           and (at(s + 3) == 2 or at(0x100 + 16 * at(s + 3)) == 1))):
                return True
            outputs += [at(s + 2)] if role == 1 else []
            if role == 1 and at(s + 5) >> 1 & 1 and at(s + 2) > 7:
                return True                                  # open drain on a pin that is only an output (version 3.1)
        same = at(0x200) and at(0x200) == at(0x210) and at(0x204) == at(0x214)
        late = at(0x414) & 1 and (not (at(0x412) | at(0x413)) or at(0x413) >> 15 or at(0x411) >> 15)
        return bool(same or late or max(outputs, default=0) > 14 or len(set(outputs)) < len(outputs) or at(1) == 3
                    or any(at(0x20 + c) & 15 > 12 for c in range(8)))

    # ---------------------------------------------------------------- one clock
    def step(self, inputs, host):
        at, live, armed = self.at, self.live, self.armed
        raw = self.sync[1]
        # the glitch filters
        view = 0
        for i in range(13):
            n, v = at(0x10 + i) if live else 0, raw >> i & 1
            if n < 2:
                view |= v << i
                self.q[i], self.streak[i] = v, 0
            else:
                view |= self.q[i] << i
                self.streak[i] = self.streak[i] + 1 if v != self.q[i] else 0
                if self.streak[i] == n:
                    self.q[i], self.streak[i] = v, 0
        pins = view & 0xFF | self.out & 0x7F00 | (view >> 8) << 15
        changed, last = view ^ self.seen, self.seen
        self.seen = view
        ctl, clean = host.get("ctl"), host.get("clean", 0)
        abort = clean or ctl == 3
        halted = [sm.mode == "halt" for sm in self.sm]
        frozen = at(0x502) & 1 and any(halted)
        modes = [sm.mode for sm in self.sm]
        route = at(1) if live else 0
        role = [at(0x200) if live else 0, at(0x210) if live else 0]
        que = [at(0x204), at(0x214)]
        tx_of = {que[s]: s for s in (0, 1) if role[s] == 1}   # queue -> shifter
        rx_of = {que[s]: s for s in (0, 1) if role[s] == 2}
        txq, rxq = [sm.txq for sm in self.sm], [sm.rxq for sm in self.sm]
        level_tx, level_rx = [len(q.words) for q in txq], [len(q.words) for q in rxq]
        sh_busy = [sh.on_air or (at(0x200 + 16 * s) == 2 and (sh.hold is not None or any(sh.pipe))) for s, sh in enumerate(self.shift)]
        flags, err = self.flags, [sm.err != 0 or sm.halted for sm in self.sm]
        stopped = [sm.halted or h for sm, h in zip(self.sm, halted)]

        # the state machines
        fx = []
        for i, sm in enumerate(self.sm):
            if i in tx_of:
                sm.txq = Taken(False)
            if i in rx_of:
                sm.rxq = Taken(True)
            sm.frozen = bool(frozen and not halted[i])
            fx.append(sm.step(bool(self.run >> i & 1), pins, changed, flags))
            sm.txq, sm.rxq = txq[i], rxq[i]

        # edges
        pulse = [0] * 8
        level = [view >> min(at(0x20 + c) & 15, 13) & 1 for c in range(8)]
        for c in range(8):
            f, before = at(0x20 + c), last >> min(at(0x20 + c) & 15, 13) & 1
            pulse[c] = int(bool(armed and ((f & 0x10 and level[c] and not before) or (f & 0x20 and not level[c] and before))))
        ack = host.get("ack", 0)
        hits = sum(pulse[c] << c for c in range(8) if at(0x20 + c) & 0x40)
        events = self.flag << 9 | (self.over != 0) << 8 | self.pend

        # what the fabric shows on its pins now
        outs = {}
        if live:
            for t, tm in enumerate(self.timer):
                a = 0x100 + 16 * t
                if at(a):
                    outs[at(a + 3)] = (tm.sclk ^ at(a + 8) & 1, 0)
                    outs[at(a + 4)] = (tm.sel ^ 1 ^ at(a + 8) >> 2 & 1, 0)
            outs.pop(31, None)
            for s, sh in enumerate(self.shift):
                if role[s] == 1:
                    order = at(0x205 + 16 * s)
                    v = sh.bits[0] if sh.on_air and sh.bits else order >> 2 & 1
                    outs[at(0x202 + 16 * s)] = (v, order >> 1 & 1)

        # deadline
        dl = at(0x414)
        link = dl >> 1 & 1
        go = armed and not abort
        due = self.running and not frozen and self.left == 0
        busy = [tm.job is not None for tm in self.timer]
        fire, late = due and not busy[link], due and busy[link]

        # logic: inputs are the values of this clock
        word = [level_tx[k] > 0 or (armed and k in tx_of and self.shift[tx_of[k]].hold is not None) for k in (0, 1)]
        accept, entering = [False, False], [0, 0]            # filled below for the match units

        # shifters and timers
        ready, need, drain = [True, True], [False, False], [False, False]
        users = {0: [], 1: []}
        cph = [0, 0]
        for s, sh in enumerate(self.shift):
            r, src = at(0x200 + 16 * s), at(0x203 + 16 * s)
            if r and src < 2:
                users[src].append(s)
                cph[s] = at(0x108 + 16 * src) >> 1 & 1
            if r == 1:
                ready[s] = sh.hold is not None
                need[s] = sh.hold is None and (len(sh.bits) <= 1 if cph[s] else not sh.bits)
            elif r == 2:
                ready[s] = sh.hold is None and level_rx[que[s]] < 8
                need[s] = sh.leads == 0 and level_rx[que[s]] == 8
                drain[s] = any(sh.pipe)
        done_t, done_s = [tm.done for tm in self.timer], [sh.done for sh in self.shift]
        started, edge = [False, False], [None, None]
        for t, tm in enumerate(self.timer):
            a = 0x100 + 16 * t
            mode, sel = at(a), at(a + 7)
            is_level = sel == 1 or 4 <= sel <= 7
            trig = (sel == 1 or (sel == 2 and fire and link == t) or (sel == 3 and done_t[1 - t]) or
                    (4 <= sel <= 7 and self.lut[sel - 4]) or (sel >= 8 and pulse[sel - 8]))
            if not armed or abort:
                tm.stop()
                tm.off()
                continue
            tm.done = False
            if host.get("stamp_read") == t:
                was_new, tm.new, tm.lost = tm.new, False, False
            else:
                was_new = tm.new
            if frozen:
                continue
            if mode == 4 and trig:
                tm.stamp = self.now
                tm.lost = tm.lost or (was_new and host.get("stamp_read") != t)
                tm.new = True
            tm.need = any(need[s] for s in users[t])
            tm.finish = self.ending or (is_level and not trig)
            can = not busy[t] and all(ready[s] and not drain[s] for s in users[t]) and not self.ending
            if tm.job is not None:
                edge[t] = next(tm.job)
            if trig and mode in (1, 2, 3):
                if can:
                    started[t] = True
                    tm.job = {1: lambda: tm.burst(at(a + 1), at(a + 2), at(a + 5), at(a + 6)), 2: lambda: tm.single(at(a + 1)),
                              3: lambda: tm.pwm(at(a + 1), at(a + 2))}[mode]()
                    # what a start does is visible one clock later, the first wait begins there
                    if mode == 1:
                        tm.sel = 1
                    else:
                        tm.sclk = 1
                elif not is_level:
                    tm.missed = min(tm.missed + 1, 255)

        # a cleared queue (version 3.1) takes the word that waits in the shifter with it. A route clears both its ends
        cleared = host.get("rst_sm", 0) | host.get("rst_q", 0)
        flushed = [bool(cleared >> k & 1 or (cleared and route >> (1 - k) & 1)) for k in (0, 1)]
        # select of a foreign clock (version 3.1): channel 2 begins a frame, channel 3 on the same input, other edge, ends it
        e2, e3 = at(0x22), at(0x23)
        framed = e2 & 15 == e3 & 15 and (e2 >> 4 & 3, e3 >> 4 & 3) in ((1, 2), (2, 1))
        selected, leave = not framed or level[2] == (e2 >> 4 & 1), framed and pulse[3]

        pops, puts, faults = set(), {}, 0
        for s, sh in enumerate(self.shift):
            r, base = at(0x200 + 16 * s), 0x200 + 16 * s
            width, src, order = at(base + 1), at(base + 3), at(base + 5)
            faults |= sh.fault
            if not armed or abort:
                sh.stop()
                continue
            flush = r == 1 and flushed[que[s]]
            if frozen:
                if flush:
                    sh.hold = None
                    if sh.keep:
                        sh.keep, sh.bits = False, []
                continue
            sh.done = sh.fault = False
            if src == 2:
                start, lead, trail, last_edge, ended = pulse[2], pulse[0] and selected, pulse[1] and selected, False, False
            else:
                src &= 1
                start, lead, trail = started[src], edge[src] and edge[src][0] == "lead", edge[src] and edge[src][0] == "trail"
                last_edge, ended = trail and edge[src][1], done_t[src]
            if r == 1:
                old, bits, air, kept, gone = sh.hold, sh.bits, sh.on_air, sh.keep, src == 2 and leave
                untouched = len(bits) == width and not sh.seen and not lead
                if old is None and level_tx[que[s]]:
                    pops.add(que[s])
                    sh.hold = txq[que[s]].words[0]
                fresh = [(old >> i & 1) for i in range(width)] if old is not None else None
                if fresh and not order & 1:
                    fresh = fresh[::-1]
                shiftnow = (lead if cph[s] else trail) and not start and not kept
                if src == 2 and air and lead and not bits:
                    sh.fault = True
                if start and old is None and not kept:
                    sh.fault = True
                if len(bits) == 1 and (shiftnow or (cph[s] and last_edge)):
                    sh.done = True
                if ended if cph[s] else last_edge:
                    sh.on_air, sh.bits = False, []
                elif shiftnow:
                    sh.bits = bits[1:]
                if start:
                    sh.on_air, sh.bits, sh.keep, sh.seen = True, bits if kept else [], False, False
                elif air and lead:
                    sh.seen = True
                if shiftnow:
                    sh.seen = False
                load = fresh and not flush and not gone and ((start and not cph[s] and not kept) or (shiftnow and not last_edge and len(bits) <= 1) or
                                  (air and not cph[s] and not bits and not trail and not start))
                if load:
                    sh.bits, sh.hold = fresh, None
                if gone and air:
                    sh.on_air, sh.keep = False, untouched and not flush
                    sh.bits = bits if sh.keep else []
                    sh.done = len(bits) == 1 and bool(sh.seen)
                    sh.fault = not untouched and bool(bits) and not sh.done
                elif flush and (kept or (src == 2 and air and untouched)):
                    sh.keep, sh.bits = False, []
                if flush:
                    sh.hold = None
            elif r == 2:
                sample = trail if cph[s] else lead
                take = sample if src == 2 else sh.pipe[2]
                sh.pipe = [bool(sample and src != 2), sh.pipe[0], sh.pipe[1]]
                put = sh.hold is not None and level_rx[que[s]] < 8
                if put:
                    puts[que[s]], sh.hold = sh.hold, None
                if start:
                    sh.got, sh.leads = [], 0
                else:
                    if lead:
                        sh.leads = 0 if sh.leads + 1 == width else sh.leads + 1
                    if take:
                        sh.got = sh.got + [pins >> at(base + 2) & 1]
                        if len(sh.got) == width:
                            v = 0
                            for i, b in enumerate(sh.got):
                                v |= b << (i if order & 1 else width - 1 - i)
                            sh.done, sh.got = True, []
                            if sh.hold is None:
                                sh.hold = v
                            else:
                                sh.fault = True
                if src == 2 and leave:
                    sh.fault = bool(sh.got) or sh.fault
                    sh.got, sh.leads = [], 0

        # words that enter the receive queues, and the match units
        for k in (0, 1):
            v = puts.get(k) if k in rx_of else fx[k]["push"]
            if v is not None and level_rx[k] < 8:
                accept[k], entering[k] = True, v
        match = [bool(live and at(0x402 + 4 * m) & 2 and accept[at(0x402 + 4 * m) & 1] and
                      not (entering[at(0x402 + 4 * m) & 1] ^ at(0x400 + 4 * m)) & at(0x401 + 4 * m)) for m in (0, 1)]
        if frozen:
            match = [False, False]                           # kept until the freeze ends
        else:
            match, self.hits_before = self.hits_before, match
        if clean:
            self.hits_before = [False, False]

        # tables
        common = {0: 0, 1: 1, 6: word[0], 7: word[1], 8: level_rx[0] < 8, 9: level_rx[1] < 8, 10: busy[0], 11: busy[1],
                  12: match[0], 13: match[1], 14: fire, 15: flags & 1, 16: flags >> 1, 17: done_t[0], 18: done_t[1],
                  19: done_s[0], 20: done_s[1], 21: stopped[0], 22: stopped[1], 23: level_rx[0] > 0,
                  **{2 + i: self.lut[i] for i in range(4)}}
        irq3, new_lut = 0, list(self.lut)
        for i in range(4):
            c = at(0x300 + 4 * i) | at(0x301 + 4 * i) << 15
            if not armed:
                new_lut[i] = c >> 22 & 1
                continue
            if not c >> 23 & 1 or frozen:
                continue
            index = 0
            for k in range(4):
                src = c >> 5 * k & 31
                index |= int(bool(common[src] if src < 24 else (pulse if k < 2 else level)[src - 24])) << k
            f, old = at(0x302 + 4 * i) >> index & 1, self.lut[i]
            new_lut[i] = {0: f, 1: old | f, 2: old ^ f, 3: old & ~f & 1}[c >> 20 & 3]
            if new_lut[i] and not old:
                irq3 |= c >> 24 & 3
        for m in (0, 1):
            irq3 |= at(0x402 + 4 * m) >> 2 & 3 if match[m] else 0
        irq3 |= dl >> 2 & 3 if fire else 0
        self.lut = new_lut

        # deadline, for the next clock
        self.late = 0 if not go else min(self.late + late, 255)
        if due and go:
            self.due_at = self.now & M16
        if not go:
            self.running = False
        elif not self.running:
            self.running, self.left = bool(dl & 1), at(0x410) | at(0x411) << 16
            if not dl & 1:
                self.left = 0
        elif not frozen:
            self.left = (at(0x412) | at(0x413) << 16) - 1 if self.left == 0 else self.left - 1
        self.now = (self.now + 1) & 0xFFFFFFFF

        # pins
        out, dirs, fset, fclr, wrote = self.out, self.dir, irq3 | host.get("irq_set", 0), host.get("irq_clr", 0), set()
        for f in fx:
            for pin, v in f["pins"].items():
                out = out & ~(1 << pin) | v << pin
                wrote |= {pin}
            for pin, v in f["dirs"].items():
                dirs = dirs & ~(1 << pin) | v << pin
                wrote |= {pin} if pin < 8 else set()
            fset |= f["set"]
            fclr |= f["clr"]
        for pin, (v, od) in outs.items():
            out = out & ~(1 << pin) | (v and not od) << pin
            if pin < 8:
                dirs = dirs & ~(1 << pin) | (not abort and not (od and v)) << pin
        self.out, self.dir = (0, 0) if host.get("rst_pins") else (out & 0xFFFFF, dirs & 0xFFFFF)
        self.flags = self.flags & ~fclr | fset
        self.sync = [inputs, self.sync[0], self.sync[1]]

        # attention
        mask, blocked_rx = at(2), [bool(route >> k & 1 or (halted[k] and not at(0x502) & 2)) for k in (0, 1)]
        blocked_tx = [bool(route >> 1 & 1), bool(route & 1)]
        mark, room = mask >> 8 & 15 or 1, mask >> 12 or 1
        why = [not blocked_rx[k] and level_rx[k] >= mark for k in (0, 1)] + \
              [not blocked_tx[k] and 8 - level_tx[k] >= room for k in (0, 1)] + [events != 0, flags != 0, any(err) or any(halted)]
        self.attn = bool(live and any(w and mask >> i & 1 for i, w in enumerate(why)))

        # queues
        clears = host.get("rst_sm", 0) | host.get("rst_q", 0)
        moving = armed and not abort and not frozen and not clears
        push = host.get("push", (0, 0))
        arm_now = ctl == 2 and live and not armed and not clean
        heads = [q.words[0] if q.words else None for q in rxq]
        lost = 0
        clear_tx, clear_rx = [clears >> k & 1 for k in (0, 1)], [clears >> k & 1 for k in (0, 1)]
        move = [False, False]
        for k in (0, 1):                                     # route k: RXk -> TX(1-k)
            if route >> k & 1:
                move[k] = bool(moving and level_rx[k] and level_tx[1 - k] < 8)
                if clears:
                    clear_rx[k] = clear_tx[1 - k] = 1
                    lost = level_rx[k] + level_tx[1 - k]
        for k in (0, 1):
            put, w = (move[1 - k], heads[1 - k]) if blocked_tx[k] else (push[0] >> k & 1, push[1])
            txq[k].step(clear_tx[k], put, w, k in pops if k in tx_of else fx[k]["pop"])
            rxq[k].step(clear_rx[k], accept[k], entering[k], move[k] or (host.get("pop", 0) >> k & 1 and not blocked_rx[k]))
        if arm_now or clean:
            self.moves = self.dropped = 0
        else:
            self.moves += any(move)
            self.dropped = min(self.dropped + lost, 255)

        # event flags
        trespass, self.wrong_before = self.wrong_before, bool(wrote & set(outs)) and not clean
        news = match[0] | match[1] << 1 | late << 2 | trespass << 3 | faults << 4
        if clean or arm_now:
            self.pend = self.over = 0
        else:
            self.over = self.over & ~ack | hits & self.pend & ~ack
            self.over &= 0xFF
            self.pend = (self.pend & ~ack | hits) & 0xFF
        self.flag = 0 if clean else self.flag & ~(ack >> 9) | news

        # settings, commit, arm, debugger
        idle = not any(busy) and not any(sh_busy)
        was_live = live
        if clean:
            self.live = self.armed = self.ending = False
            self.result = self.checking = 0
        else:
            if self.checking:
                self.checking -= 1
                if not self.checking:
                    self.live, self.result = not self.check_bad, -1 if self.check_bad else 0      # -1: any refusal
            if self.ending and idle:
                self.live = self.armed = self.ending = False
                self.result = 0
            if "x" in host:
                self.result = 1 if (live or self.run & 3) and not 0x500 <= host["x"][0] <= 0x502 else 0
            if ctl == 0:
                if self.armed:                               # (not if it has just ended)
                    self.ending, self.result = True, 7
                else:
                    self.live, self.result = False, 0
            elif ctl == 1:                                   # version 3.1: the pins are checked one after the other, 17 clocks
                self.checking = 0
                if live or self.run & 3 or not at(0) & 1:
                    self.result = 1 if not live and self.run & 3 else 3
                else:
                    self.checking, self.result = 17, 0
                    self.check_bad = bool(self.refused())
            elif ctl == 2:
                self.result = 0 if arm_now else 3
                self.armed = self.armed or arm_now
            elif ctl == 3:
                self.live = self.armed = self.ending = False
                self.result = 0
            elif ctl == 4:
                self.result = 1 if live else 0
        if clean or (ctl == 4 and not was_live):
            for a in list(self.set):
                self.set[a] = 0 if a < 0x100 or a >= 0x500 else self.set[a] & ~GONE.get(a, 0)
        elif "x" in host:
            a, v = host["x"]
            if (not was_live and not self.run & 3) or 0x500 <= a <= 0x502:
                self.set[a] = v & BITS[a]
        for i, sm in enumerate(self.sm):
            if host.get("rst_sm", 0) >> i & 1 and modes[i] == "step":
                sm.mode = "halt"
            if host.get("dbg", (0, 0))[0] >> i & 1:
                op = host["dbg"][1]
                if op == 0 and modes[i] == "run":
                    sm.req = True
                elif op == 1 and modes[i] == "halt":
                    sm.mode, sm.issued = "step", False
                elif op == 2:
                    sm.mode, sm.req, sm.skip = "run", False, modes[i] == "halt"
            if clean:
                sm.mode, sm.why, sm.req, sm.skip, sm.issued = "run", 0, False, False, False
            bp = at(0x500 + i)
            sm.bp = bp & 63 if bp >> 15 else None

        for i, sm in enumerate(self.sm):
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
