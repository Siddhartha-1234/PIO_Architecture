# SPDX-License-Identifier: Apache-2.0
"""Statements -> image: pins, timers, shifters, queues. Every conflict names both owners. Order: fixed things first."""

from fractions import Fraction

from . import timing
from .assemble import a as enc, assemble
from .errors import V3Error
from .ir import ABI, Image, target
from .parser import clocks, frequency, integer, parse, quantity

ORDER = ("clock", "pin", "edge", "timer", "shift", "route", "lut", "match", "deadline", "filter", "attention", "reverse", "loss", "guard", "program")


def compile_text(text):
    stmts = parse(text)
    names = [s for s in stmts if s["kind"] == "target"]
    if len(names) != 1 or target(names[0]["args"][0]) is None:
        raise V3Error("E_TARGET_01", "one line 'target v3_compact' is needed (see targets/)", names[-1]["line"] if names else None)
    b = Builder(target(names[0]["args"][0]))
    for kind in ORDER:
        for s in stmts:
            if s["kind"] == kind:
                getattr(b, "do_" + kind)(s, s["args"], s["opts"], s["line"])
    b.finish()
    return b.im


class Builder:
    def __init__(self, tgt):
        self.t, self.hz = tgt, tgt["clock_hz"]
        self.im = Image(tgt)
        self.timers, self.shifters, self.edges, self.luts, self.matches = {}, {}, {}, {}, {}
        self.info = {}                                       # timer name -> what is known about its bursts
        self.outs = {}                                       # "pin 8" -> who drives it
        self.queue = {}                                      # "TX1 in" -> who uses this end
        self.loss = False
        self.source_rate = None
        self.later = []                                      # needs names that may be declared further down
        self.used = False                                    # something needs the V3 blocks

    # ---------------------------------------------------------------- helpers
    def claim(self, table, key, owner, code, line):
        if table.get(key, owner) != owner:
            raise V3Error(code, f"{key} already used by {table[key]}, also requested by {owner}", line)
        table[key] = owner

    def pin(self, name, line, out=False, owner=None):
        if name in self.im.pins:
            n, way = self.im.pins[name]
        elif name.isdigit():
            n, way = int(name), None
        else:
            raise V3Error("E_PIN_01", f"no pin '{name}'", line)
        if n > 19:
            raise V3Error("E_PIN_01", f"there is no pin {n}", line)
        if out:
            if n not in self.t["outputs"]:
                raise V3Error("E_PIN_02", f"pin {n} is input-only, requested as {owner}", line)
            if way == "in":
                raise V3Error("E_PIN_03", f"pin {n} ({name}) is declared as an input, requested as {owner}", line)
            if f"pin {n}" in self.outs:
                raise V3Error("E_PIN_04", f"pin {n} already used by {self.outs[f'pin {n}']}, also requested by {owner}", line)
            self.outs[f"pin {n}"] = owner
        return n

    def block(self, table, name, most, what, line):
        if name in table:
            raise V3Error("E_ALLOC_02", f"{what} '{name}' twice", line)
        if len(table) >= most:
            raise V3Error("E_ALLOC_01", f"{what} '{name}': all {most} are used ({', '.join(table) or 'this chip has none'}). "
                                        "A state machine could do this instead, at 2 ticks per SPI bit with side-set", line)
        table[name] = len(table)
        self.used = True
        return table[name]

    def number(self, opts, key, default, line):
        return integer(opts[key], line) if key in opts else default

    def choice(self, word, table, what, line):
        if word not in table:
            raise V3Error("E_VALUE_02", f"{what} is one of {', '.join(table)}, not '{word}'", line)
        return table[word]

    def input_no(self, n, what, line):
        if n not in self.t["inputs"]:
            raise V3Error("E_PIN_07", f"pin {n} is output-only, requested as {what}", line)
        return self.t["inputs"].index(n)

    def irq(self, o, line):
        n = self.number(o, "irq", None, line)
        if n not in (None, 0, 1):
            raise V3Error("E_VALUE_01", "irq is 0 or 1", line)
        return 0 if n is None else 1 << n

    def options(self, o, allowed, line):
        for k in o:
            if k not in allowed:
                raise V3Error("E_SYNTAX_04", f"unknown option '{k}='. Known: {', '.join(allowed)}", line)

    # ---------------------------------------------------------------- statements
    def do_clock(self, s, args, o, line):
        f = frequency(args[0], line)
        if f != self.hz:
            raise V3Error("E_TARGET_02", f"this target runs at {self.hz / 1e6:g} MHz, not {float(f) / 1e6:g} MHz", line)

    def do_pin(self, s, args, o, line):
        name, n, way = args[0], integer(args[1], line), args[2]
        if way not in ("in", "out", "opendrain", "inout"):
            raise V3Error("E_PIN_05", f"direction of pin '{name}' must be in, out, inout or opendrain", line)
        if name in self.im.pins or n in [p for p, _ in self.im.pins.values()]:
            raise V3Error("E_PIN_06", f"pin {n} or the name '{name}' is declared twice", line)
        if not 0 <= n <= 19:
            raise V3Error("E_PIN_01", f"there is no pin {n}", line)
        if way != "in" and n not in self.t["outputs"]:
            raise V3Error("E_PIN_02", f"pin {n} is input-only, requested as {name} ({way})", line)
        if way != "out":
            self.input_no(n, f"{name} ({way})", line)
        self.im.pins[name] = (n, way)

    def do_edge(self, s, args, o, line):
        i = self.block(self.edges, args[0], self.t["edges"], "edge channel", line)
        n = self.input_no(self.pin(args[1], line), f"edge '{args[0]}'", line)
        way = self.choice(args[2], {"rise": 1, "fall": 2, "both": 3}, "an edge", line)
        self.im.put(f"edge{i}", n | way << 4 | ("pending" in args) << 6, line)

    def trigger(self, name, line):
        if name in self.edges:
            return ABI["triggers"][f"edge{self.edges[name]}"]
        if name in self.luts:
            return ABI["triggers"][f"state{self.luts[name]}"]
        if name in ("never", "ready", "deadline", "other_done"):
            return ABI["triggers"][name]
        raise V3Error("E_ROUTE_02", f"nothing called '{name}' can start a timer", line)

    def do_timer(self, s, args, o, line):
        self.options(o, ("rate", "bits", "clk", "sel", "lead", "hold", "trigger", "mode", "tolerance", "time", "high", "low"), line)
        name = args[0]
        t = self.block(self.timers, name, self.t["timers"], "timer", line)
        mode = self.choice(args[1], {"burst": 1, "single": 2, "pwm": 3, "stamp": 4}, "a timer", line)
        info = self.info[name] = dict(index=t, mode=mode, bits=0)
        half = tog = lead = hold = 0
        if mode == 1:
            if "rate" not in o or "bits" not in o:
                raise V3Error("E_SYNTAX_03", "a burst timer needs rate= and bits=", line)
            tol = quantity(o.get("tolerance", "1%").replace("%", "pct"), {"pct": Fraction(1, 100)}, "a tolerance", line)
            half, real, err = timing.half_period(self.hz, frequency(o["rate"], line), tol, line)
            info["bits"] = integer(o["bits"], line)
            tog = 2 * info["bits"]
            if not 0 < tol or not 0 < tog <= 0xFFFF:
                raise V3Error("E_VALUE_01", f"{info['bits']} bits in one burst are not possible", line)
            lead = timing.at_least(clocks(o.get("lead", "0clk"), self.hz, line), 255, "lead time", line)
            hold = timing.at_least(clocks(o.get("hold", "0clk"), self.hz, line), 255, "hold time", line)
            info.update(clocks=lead + half * tog + hold)
            self.im.report.append(f"timer {name}: {float(real) / 1e6:.6g} MHz ({float(err) * 100:+.2f} %), one burst {info['clocks']} clocks "
                                  f"= {info['clocks'] / self.hz * 1e6:.3f} us")
        elif mode in (2, 3):
            v = []
            for k in ("time",) if mode == 2 else ("high", "low"):
                if k not in o:
                    raise V3Error("E_SYNTAX_03", f"a {args[1]} timer needs {k}=", line)
                v.append(timing.at_least(clocks(o[k], self.hz, line), 0xFFFF, k, line))
            if min(v) < 1:
                raise V3Error("E_TIME_01", "times must be above 0", line)
            half, tog = v[0], v[-1] if mode == 3 else 0
        spi = self.number(o, "mode", 0, line)
        if not 0 <= spi <= 3:
            raise V3Error("E_VALUE_01", "SPI mode is 0 to 3", line)
        values = dict(mode=mode, half=half, toggles=tog, lead=lead, hold=hold, flags=spi >> 1 | (spi & 1) << 1 | ("sel_high" in args) << 2,
                      clk_pin=self.pin(o["clk"], line, True, f"clock of {name}") if "clk" in o else 31,
                      sel_pin=self.pin(o["sel"], line, True, f"select of {name}") if "sel" in o else 31)
        for k, v in values.items():
            self.im.put(f"timer{t}_{k}", v, line)
        trig = o.get("trigger", "ready" if mode == 1 else "never")
        self.later.append(lambda: self.im.put(f"timer{t}_trigger", self.trigger(trig, line), line))

    def do_shift(self, s, args, o, line):
        self.options(o, ("pin", "width", "timer", "queue", "order", "idle"), line)
        name = args[0]
        i = self.block(self.shifters, name, self.t["shifters"], "shifter", line)
        role = self.choice(args[1], {"tx": 1, "rx": 2}, "a shifter", line)
        width, queue, src = self.number(o, "width", 8, line), self.number(o, "queue", 1, line), o.get("timer")
        if not 1 <= width <= self.t["shifter_width"]:
            raise V3Error("E_VALUE_01", f"width {width}: this chip shifts 1 to {self.t['shifter_width']} bits", line)
        if queue not in (0, 1):
            raise V3Error("E_VALUE_01", "queue is 0 or 1", line)
        if src == "external":
            clk = 2
            if [self.edges.get(k) for k in ("sample", "launch", "start")] != [0, 1, 2]:
                raise V3Error("E_ROUTE_03", "a foreign clock needs the first three edges, in this order: sample, launch, start", line)
        elif src in self.timers:
            inf = self.info[src]
            clk = inf["index"]
            if inf["mode"] != 1:
                raise V3Error("E_ROUTE_03", f"timer '{src}' makes no bursts", line)
            if inf["bits"] % width:
                raise V3Error("E_TIME_04", f"{inf['bits']} clock pulses per burst are not a whole number of {width}-bit words", line)
        else:
            raise V3Error("E_ROUTE_02", f"shifter '{name}' needs timer=<name of a timer> or timer=external", line)
        if "pin" not in o:
            raise V3Error("E_SYNTAX_03", "a shifter needs pin=", line)
        od = self.im.pins.get(o["pin"], (0, ""))[1] == "opendrain"
        pin = self.pin(o["pin"], line, role == 1, f"data of {name}")
        self.claim(self.queue, f"TX{queue} out" if role == 1 else f"RX{queue} in", name, "E_ROUTE_04", line)
        order = self.choice(o.get("order", "msb"), {"msb": 0, "lsb": 1}, "order", line)
        values = dict(role=role, width=width, pin=pin, clock=clk, queue=queue, order=order | od << 1 | (self.number(o, "idle", 0, line) & 1) << 2)
        for k, v in values.items():
            self.im.put(f"shifter{i}_{k}", v, line)
        self.info[name] = dict(role=role, width=width, queue=queue, timer=src, pin=pin)

    def do_route(self, s, args, o, line):
        way = {("rx0", "->", "tx1"): 1, ("rx1", "->", "tx0"): 2}.get(tuple(x.lower() for x in args))
        if way is None:
            raise V3Error("E_ROUTE_01", "possible routes: rx0 -> tx1, rx1 -> tx0", line)
        if not self.t["route"]:
            raise V3Error("E_TARGET_03", "this chip has no queue route", line)
        if self.im.regs.get(1, way) != way:
            raise V3Error("E_ROUTE_05", "routes in both directions would make a loop", line)
        self.used = True
        self.im.put("route", way, line)
        self.claim(self.queue, f"{args[0].upper()} out", "the route", "E_ROUTE_04", line)
        self.claim(self.queue, f"{args[2].upper()} in", "the route", "E_ROUTE_04", line)

    def do_lut(self, s, args, o, line):
        i = self.block(self.luts, args[0], self.t["luts"], "table", line)
        self.options(o, ("i0", "i1", "i2", "i3", "truth", "mode", "reset", "irq"), line)
        if "truth" not in o:
            raise V3Error("E_SYNTAX_03", "a table needs truth=", line)
        mode = self.choice(o.get("mode", "follow"), {"follow": 0, "set": 1, "toggle": 2, "clear": 3}, "mode", line)

        def later():
            ids = []
            for k in range(4):
                src = o.get(f"i{k}", "zero")
                v = 2 + self.luts[src] if src in self.luts else 24 + self.edges[src] if src in self.edges else ABI["lut_sources"].get(src)
                if v is None:
                    raise V3Error("E_ROUTE_02", f"nothing called '{src}' can go into a table", line)
                ids.append(v)
            self.im.put(f"lut{i}_in012", ids[0] | ids[1] << 5 | ids[2] << 10, line)
            self.im.put(f"lut{i}_in3_ctl", ids[3] | mode << 5 | (self.number(o, "reset", 0, line) & 1) << 7 | 1 << 8 | self.irq(o, line) << 9, line)
            self.im.put(f"lut{i}_truth", integer(o["truth"], line), line)
        self.later.append(later)

    def do_match(self, s, args, o, line):
        i = self.block(self.matches, args[0], self.t["matches"], "match unit", line)
        self.options(o, ("queue", "value", "mask", "irq"), line)
        self.im.put(f"match{i}_value", self.number(o, "value", 0, line), line)
        self.im.put(f"match{i}_mask", self.number(o, "mask", 0xFFFF, line), line)
        self.im.put(f"match{i}_ctl", self.number(o, "queue", 0, line) & 1 | 2 | self.irq(o, line) << 2, line)

    def do_deadline(self, s, args, o, line):
        self.options(o, ("first", "period", "timer", "irq"), line)
        if not self.t["deadlines"]:
            raise V3Error("E_TARGET_03", "this chip has no deadline unit", line)
        if "period" not in o:
            raise V3Error("E_SYNTAX_03", "deadline needs period=", line)
        self.used = True
        exact = clocks(o["period"], self.hz, line)
        period = round(exact)
        if not 0 < period < 1 << 31:
            raise V3Error("E_TIME_02", "the period must be between 1 clock and 44 s", line)
        if exact != period and "drift" not in args:
            raise V3Error("E_TIME_05", f"{o['period']} is not a whole number of clocks: the event would drift by "
                                       f"{float((period - exact) / exact) * 1e6:+.1f} ppm. Write 'drift' to accept that", line)
        first = timing.at_least(clocks(o.get("first", "0clk"), self.hz, line), (1 << 31) - 1, "first", line)
        link = o.get("timer")
        if link is not None and link not in self.timers:
            raise V3Error("E_ROUTE_02", f"no timer '{link}'", line)
        if link and self.info[link].get("clocks", 0) >= period:
            raise V3Error("E_TIME_06", f"one burst of '{link}' takes {self.info[link]['clocks']} clocks, not less than the period of {period}", line)
        for n, v in (("first_lo", first & 0xFFFF), ("first_hi", first >> 16), ("period_lo", period & 0xFFFF), ("period_hi", period >> 16),
                     ("ctl", 1 | self.timers.get(link, 0) << 1 | self.irq(o, line) << 2)):
            self.im.put("deadline_" + n, v, line)

    def do_filter(self, s, args, o, line):
        n, k = self.pin(args[0], line), integer(args[1], line)
        self.input_no(n, "a filtered input", line)
        if not 0 <= k <= 7:
            raise V3Error("E_VALUE_01", "a filter is 0 to 7 samples long", line)
        self.used = True
        self.im.put(f"filter_pin{n}", k, line)
        for name, inf in self.info.items():
            if k > 1 and inf.get("role") == 2 and inf["pin"] == n and inf["timer"] in self.timers:
                half = self.im.regs[0x101 + 16 * self.timers[inf["timer"]]]
                if half <= k + 1:
                    raise V3Error("E_TIME_07", f"the filter delays pin {n} by {k + 1} clocks, half a bit of '{name}' is only {half}", line)

    def do_attention(self, s, args, o, line):
        bits = {"rx0": 1, "rx1": 2, "tx0": 4, "tx1": 8, "events": 16, "irq": 32, "stopped": 64}
        self.used = True
        mark, room = self.number(o, "mark", 1, line), self.number(o, "room", 1, line)
        if not (1 <= mark <= 8 and 1 <= room <= 8):
            raise V3Error("E_VALUE_01", "mark and room are 1 to 8 words", line)
        self.im.put("attention", sum(self.choice(x, bits, "an attention cause", line) for x in set(args)) | mark << 8 | room << 12, line)

    def do_reverse(self, s, args, o, line):
        self.used = True
        self.im.put("reversal", sum(self.choice(x, {"rx0": 1, "rx1": 2}, "a queue", line) for x in set(args)), line)

    def do_loss(self, s, args, o, line):
        self.choice(args[0], {"detected": 1}, "loss", line)
        self.loss = True

    def do_guard(self, s, args, o, line):
        """One level per row. Row n uses event selector n-1."""
        self.options(o, ("event", "level"), line)
        row = integer(args[0], line)
        event, level = self.number(o, "event", -1, line), self.number(o, "level", 1, line)
        if self.t["name"] != "shared60" or not 1 <= row <= 7:
            raise V3Error("E_GUARD", "use shared60 and a guard row from 1 through 7", line)
        if 0x620 + row in self.im.regs or not 0 <= event < 64 or level not in (0, 1):
            raise V3Error("E_GUARD", "declare each row once with event=0..63 and level=0 or 1", line)
        self.used = True
        self.im.put(f"guard_select_{row-1}", event, line)
        self.im.put(f"guard_value_{row}", level << (row-1), line)
        self.im.put(f"guard_mask_{row}", 1 << (row-1), line)

    def do_program(self, s, args, o, line):
        who, sm, im = args[0].upper(), int(args[0][2]), self.im
        self.options(o, ("clkdiv", "baud", "ticks", "in", "out", "set", "side", "jmp_pin", "out_count", "set_count", "autopull", "autopush",
                         "out_shift", "in_shift", "timeout", "crc"), line)
        if sm in im.programs:
            raise V3Error("E_ALLOC_02", f"program {args[0]} twice", line)
        ops = [c.split(":")[-1].split()[0].lower() for _, c in s["code"] if c.split(":")[-1].split()]
        if "pull" in ops or "autopull" in o:
            self.claim(self.queue, f"TX{sm} out", who, "E_ROUTE_04", line)
        if "push" in ops or "autopush" in o:
            self.claim(self.queue, f"RX{sm} in", who, "E_ROUTE_04", line)
        far = "far" in args
        words, where, marks = assemble(s["code"], far, "side" in o, self.t["words"])
        for pc, word in enumerate(words):
            row = word >> 28
            if row and 0x620 + row not in im.regs:
                raise V3Error("E_GUARD", f"undeclared guard row {row}", where[pc])
        im.programs[sm], im.labels[sm] = words, marks["labels"]
        im.source.update({(sm, pc): no for pc, no in where.items()})
        num = {k: self.pin(o[k], line) if k in o else 0 for k in ("in", "out", "set", "side", "jmp_pin")}
        count = {"out": self.number(o, "out_count", 1, line), "set": self.number(o, "set_count", 1, line), "side": 1}
        for k in ("out", "set", "side"):                     # what a program drives must not belong to a timer or shifter
            for n in range(num[k], num[k] + count[k]) if k in o else ():
                if n not in self.t["outputs"]:
                    raise V3Error("E_PIN_02", f"pin {n} is input-only, requested as {k} pin of {who}", line)
                self.claim(self.outs, f"pin {n}", who, "E_PIN_04", line)
        div = self.number(o, "clkdiv", 1, line)
        if "baud" in o:
            ticks, rate = self.number(o, "ticks", 8, line), frequency(o["baud"], line)
            if ticks <= 0 or rate <= 0:
                raise V3Error("E_TIME_03", "positive baud and ticks required", line)
            if self.t.get("pio_fraction_bits") == 16:
                period = Fraction(self.hz) / (rate * ticks)
                q = round(period * 65536)
                if not 65536 <= q <= 0xffffffff:
                    raise V3Error("E_TIME_03", "requested PIO tick period outside 1..65535.99998 clocks", line)
                div, frac = divmod(q, 65536)
                self.used = True
                im.put(f"sm{sm}_fraction", frac, line)
                real = Fraction(self.hz * 65536, q * ticks)
                im.report.append(f"sm{sm}: Q16.16 divider {div} + {frac}/65536, instantaneous jitter below one core period")
            else:
                div = max(1, round(Fraction(self.hz) / (rate * ticks)))
                real = Fraction(self.hz, div * ticks)
            if abs(real / rate - 1) > Fraction(2, 100):
                raise V3Error("E_TIME_03", f"{o['baud']} with {ticks} ticks per bit: the nearest rate is {float(real / rate - 1) * 100:+.1f} % off, outside 2 %", line)
            im.report.append(f"{args[0]}: {float(real):.1f} baud ({float(real / rate - 1) * 100:+.2f} %), divider {div}")
            self.source_rate = (sm, real / 10)
        wt, wr = marks.get("wrap_target", (0, 0))[0], marks.get("wrap", (len(words) - 1, 0))[0]
        if wr < wt:
            raise V3Error("E_ASM_06", ".wrap comes before .wrap_target", line)
        left = {k: self.choice(o.get(k, "right"), {"right": 1, "left": 0}, k, line) for k in ("out_shift", "in_shift")}
        st = [(enc.SET_CLKDIV, div), (enc.SET_PINS, enc.pin_bases(num["out"], num["set"], num["in"])),
              (enc.SET_EXECCTRL, enc.execctrl(count["set"], num["jmp_pin"], left["out_shift"], left["in_shift"], count["out"])),
              (enc.SET_WRAP, enc.wrap(wt, wr)),
              (enc.SET_CTRL, enc.ctrl(long_jmp=far, jmp_inv="jmp_low" in args, autopush="autopush" in o, err_en="error" in marks,
                                      push_thr=self.number(o, "autopush", 16, line), crc_pins="crc_pins" in args)),
              (enc.SET_ERR, marks["error"][0] if "error" in marks else 0), (enc.SET_TLIMIT, self.number(o, "timeout", 0, line)),
              (enc.SET_SIDE, enc.side_setting(num["side"], "side" in o, 0, "autopull" in o, self.number(o, "autopull", 16, line)))]
        if "crc" in o:                                       # crc=width:polynomial:start[:inverted]
            f = o["crc"].split(":")
            st += zip((enc.SET_POLY, enc.SET_CRCINIT, enc.SET_RESIDUE), enc.crc_settings(*(integer(x, line) for x in f[:3]), len(f) > 3))
        if "crc_pins" in args:
            for no, c in s["code"]:
                body = c.split(":")
                if len(body) > 1 and "ack" in body[0].lower() and body[-1].split()[:2] == ["in", "pins"]:
                    raise V3Error("E_CRC_02", "ACK would be included in the protected data stream. Read it with JMP PIN", no)
        im.settings[sm] = st + [(enc.SET_PC, marks["labels"].get("start", 0))]
        im.run_mask |= 1 << sm

    # ---------------------------------------------------------------- the whole image
    def finish(self):
        im = self.im
        for f in self.later:
            f()
        if self.used:
            if self.t["version"] < 0x30:
                raise V3Error("E_TARGET_03", f"{self.t['name']} has no V3 blocks")
            im.put("enable", 1, None)
        if im.regs.get(1):
            self.bridge(*((0, 1) if im.regs[1] == 1 else (1, 0)))
        for sm, words in im.programs.items():
            im.report.append(f"sm{sm}: {len(words)} of {self.t['words']} words")
        im.owners = {**self.outs, **self.queue}
        for n, t in (("timers", self.timers), ("shifters", self.shifters), ("edge channels", self.edges), ("tables", self.luts), ("match units", self.matches)):
            if t:
                im.report.append(f"{n}: " + ", ".join(f"{v} = {k}" for k, v in t.items()))

    def bridge(self, src, dst):
        """Is there someone at both ends, and can the output keep up with an input that cannot be stopped?"""
        for q, text in ((f"RX{src} in", f"nothing fills RX{src}, the start of the route"), (f"TX{dst} out", f"nothing takes words from TX{dst}, the end of the route")):
            if q not in self.queue:
                raise V3Error("E_ROUTE_06", text)
        end = self.info.get(self.queue[f"TX{dst} out"])
        if not self.source_rate or self.source_rate[0] != src:
            return
        rate = self.source_rate[1]
        self.im.report.append(f"both queues hold {timing.largest_service_gap(self.t, rate, 2) * 1e6:.0f} us of input if the output stands still")
        if end and end["timer"] in self.timers:
            t = self.info[end["timer"]]
            can = Fraction(self.hz, t["clocks"] + 4) * (t["bits"] // end["width"])
            self.im.report.append(f"bridge: at most {float(rate):.0f} words/s come in, {float(can):.0f} words/s can go out")
            if can <= rate and not self.loss:
                raise V3Error("E_RATE_01", f"{float(rate):.0f} words/s come in but only {float(can):.0f} can go out, and the source cannot be stopped. "
                                           "Use a faster output, or write 'loss detected' to accept lost words")
