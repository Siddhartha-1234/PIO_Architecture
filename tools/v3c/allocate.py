# SPDX-License-Identifier: Apache-2.0
"""Statements -> image: pins, timers, shifters, queues. Every conflict names both owners. Order: fixed things first."""

import re
from fractions import Fraction

from . import timing
from .assemble import Context, a as enc, assemble
from .errors import V3Error
from .ir import ABI, Image, target
from .parser import clocks, frequency, integer, parse, quantity

ORDER = ("clock", "pin", "edge", "timer", "shift", "route", "lut", "match", "deadline", "filter", "attention", "reverse", "loss", "guard", "program")


def compile_text(text, chip=None, defs=None):
    """chip: the name of a target that replaces the one in the text. defs: values for the constants of the 'let' lines."""
    stmts = parse(text, defs)
    names = [s for s in stmts if s["kind"] == "target"]
    chip = chip or (names[0]["args"][0] if len(names) == 1 else None)
    if chip is None or target(chip) is None:
        raise V3Error("E_TARGET_01", f"{f'no target {chip!r}: ' if chip else ''}one line 'target v31_eth60' is needed (see targets/)",
                      names[-1]["line"] if names else None)
    b = Builder(target(chip))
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
        self.shared = set()                                  # pins that both state machines may drive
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
        if args[3:] not in ([], ["shared"]):
            raise V3Error("E_SYNTAX_01", "after the direction only 'shared' may follow: both state machines drive the pin", line)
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
        if args[3:]:
            self.shared.add(n)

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
        half = tog = lead = hold = part = 0
        if mode == 1:
            if "rate" not in o or "bits" not in o:
                raise V3Error("E_SYNTAX_03", "a burst timer needs rate= and bits=", line)
            tol = quantity(o.get("tolerance", "1%").replace("%", "pct"), {"pct": Fraction(1, 100)}, "a tolerance", line)
            half, part, real, err = timing.half_period(self.hz, frequency(o["rate"], line), tol, line, self.t.get("fraction"))
            info["bits"] = integer(o["bits"], line)
            tog = 2 * info["bits"]
            if not 0 < tol or not 0 < tog <= 0xFFFF:
                raise V3Error("E_VALUE_01", f"{info['bits']} bits in one burst are not possible", line)
            lead = timing.at_least(clocks(o.get("lead", "0clk"), self.hz, line), 255, "lead time", line)
            hold = timing.at_least(clocks(o.get("hold", "0clk"), self.hz, line), 255, "hold time", line)
            info.update(clocks=lead + round((half + Fraction(part, 65536)) * tog) + hold)
            self.im.report.append(f"timer {name}: {float(real) / 1e6:.6g} MHz ({float(err) * 100:+.2f} %), one burst {info['clocks']} clocks "
                                  f"= {info['clocks'] / self.hz * 1e6:.3f} us"
                                  + (f". Half periods of {half} and {half + 1} clocks: every edge is up to {1e9 / self.hz:.3g} ns off" if part else ""))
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
        if part:
            self.im.put(f"timer{t}_fraction", part, line)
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

    def program_pins(self, who, o, line, code):
        """Bases and counts of the pins. What a program drives must not belong to a timer, a shifter or the other program."""
        num = {k: self.pin(o[k], line) if k in o else 0 for k in ("in", "out", "set", "side", "jmp_pin", "line", "line_tx")}
        count = {"out": self.number(o, "out_count", 1, line), "set": self.number(o, "set_count", 1, line), "side": 1, "line_tx": 1}
        ways = {n: (name, way) for name, (n, way) in self.im.pins.items()}
        if not (1 <= count["out"] <= 16 and 1 <= count["set"] <= 5):
            raise V3Error("E_VALUE_01", "out_count is 1 to 16, set_count 1 to 5", line)
        wide = [int(n) for _, c in code for n in re.findall(r"\bout[ ,]+(?:pins|pindirs)[ ,]+(\d+)", c.lower())]
        count["out"] = max([count["out"], *wide])            # OUT PINS n writes n pins, out_count= is only for MOV PINS
        for k in count:
            for n in range(num[k], num[k] + count[k]) if k in o else ():
                if n not in self.t["outputs"]:
                    raise V3Error("E_PIN_02", f"pin {n} is input-only, requested as {k} pin of {who}", line)
                if ways.get(n, ("", ""))[1] == "in":
                    raise V3Error("E_PIN_03", f"pin {n} ({ways[n][0]}) is declared as an input, requested as {k} pin of {who}", line)
                owner = self.outs.get(f"pin {n}")
                if n in self.shared and owner in ("SM0", "SM1") and owner != who:
                    self.outs[f"pin {n}"] = "SM0 and SM1"
                elif owner != "SM0 and SM1":
                    self.claim(self.outs, f"pin {n}", who, "E_PIN_04", line)
        return num, count

    def clock_of(self, who, o, line):
        """clkdiv=, tick=, tick_rate= or baud= with ticks= -> the divider, and the length of a tick in clocks (a fraction if the chip can)."""
        ways = [k for k in ("clkdiv", "tick", "tick_rate", "baud") if k in o]
        if len(ways) > 1:
            raise V3Error("E_SYNTAX_04", f"{' and '.join(ways)}: only one of them can set the clock", line)
        if not ways or ways == ["clkdiv"]:
            div = self.number(o, "clkdiv", 1, line)
            if not 1 <= div <= 0xFFFF:
                raise V3Error("E_TIME_02", f"divider {div}: 1 to 65535 are possible", line)
            return div, Fraction(div)
        if ways == ["baud"]:
            ticks, rate = self.number(o, "ticks", 8, line), frequency(o["baud"], line)
            exact, tol, what = Fraction(self.hz) / (rate * ticks) if rate * ticks else 0, Fraction(2, 100), f"{o['baud']} with {ticks} ticks per bit"
        else:
            exact = clocks(o["tick"], self.hz, line) if "tick" in o else Fraction(self.hz) / (frequency(o["tick_rate"], line) or 1)
            tol, what = Fraction(1, 100), f"{ways[0]}={o[ways[0]]}"
        if exact <= 0:
            raise V3Error("E_TIME_01", "the clock must be above 0", line)
        parts = 65536 if self.t.get("pio_fraction_bits") == 16 else 1
        tick = Fraction(max(parts, round(exact * parts)), parts)
        div, frac = tick.__floor__(), int(tick % 1 * 65536)
        if div > 0xFFFF:
            raise V3Error("E_TIME_02", f"{what}: divider {div}, the most is 65535", line)
        err = exact / tick - 1                               # of the rate
        if abs(err) > tol:
            raise V3Error("E_TIME_03", f"{what}: the nearest rate is {float(err) * 100:+.1f} % off, outside {float(tol) * 100:g} %", line)
        if frac:                                             # the loader clears the fraction of the program before
            self.used = True
            self.im.put(f"sm{who[2]}_fraction", frac, line)
            self.im.report.append(f"{who.lower()}: a tick is {float(tick):.6g} clocks on average, {div} or {div + 1} each time")
        if ways == ["baud"]:
            real = self.hz / (tick * ticks)
            self.im.report.append(f"{who.lower()}: {float(real):.1f} baud ({float(err) * 100:+.2f} %), divider {div}")
            self.source_rate = (int(who[2]), real / 10)
        return div, tick

    def line_settings(self, args, o, num, line):
        """The line unit: bit clock, NRZI, stuffing, bus check."""
        st, flags = [], [f for f in ("nrzi", "diff", "resync", "fall_only", "check") if f in args]
        needs = [k for k in ("bit_rate", "sample", "stuff", "line_tx") if k in o] + flags + (["jmp_line"] if "jmp_line" in args else [])
        if "line" not in o:
            if needs:
                raise V3Error("E_SYNTAX_03", f"{needs[0]} belongs to the line unit, it needs line=PIN", line)
            return st
        if "bit_rate" in o:
            rate = frequency(o["bit_rate"], line)
            exact = Fraction(self.hz) / rate if rate else 0
            n = round(exact)
            if not 2 <= n <= 0xFFFF or abs(exact / n - 1) > Fraction(1, 100):
                raise V3Error("E_TIME_03", f"bit_rate={o['bit_rate']}: a bit would be {float(exact):.4g} clocks. Whole numbers from 2 to 65535 "
                                           "within 1 % are possible", line)
            part = quantity(o.get("sample", "50%").replace("%", "pct"), {"pct": Fraction(1, 100)}, "the sample point", line)
            if not 0 < part < 1:
                raise V3Error("E_VALUE_01", "the sample point is above 0 % and below 100 %", line)
            st += [(enc.SET_BITLEN, n), (enc.SET_SAMPLE, int(n * part))]
            self.im.report.append(f"line unit: {self.hz / n:.6g} bit/s ({float(exact / n - 1) * 100:+.2f} %), sample at clock {int(n * part)} of {n}")
        elif "sample" in o:
            raise V3Error("E_SYNTAX_03", "sample= needs bit_rate=", line)
        stuff = self.choice(o.get("stuff", "none"), {"none": 0, "usb": 1, "can": 2, "hdlc": 3}, "stuff", line)
        if stuff == 3 and self.t["version"] < 0x31:
            raise V3Error("E_TARGET_03", f"{self.t['name']} has no HDLC stuffing", line)
        return st + [(enc.SET_LINE, enc.line(num["line"], stuff=stuff, tx_pin=num["line_tx"] if "line_tx" in o else None, **{f: 1 for f in flags}))]

    def do_program(self, s, args, o, line):
        who, sm, im = args[0].upper(), int(args[0][2]), self.im
        self.options(o, ("clkdiv", "tick", "tick_rate", "baud", "ticks", "tolerance", "in", "out", "set", "side", "jmp_pin", "out_count", "set_count",
                         "autopull", "autopush", "out_shift", "in_shift", "timeout", "crc", "residue", "watch", "line", "line_tx", "bit_rate",
                         "sample", "stuff"), line)
        if sm in im.programs:
            raise V3Error("E_ALLOC_02", f"program {args[0]} twice", line)
        if "ticks" in o and "baud" not in o:
            raise V3Error("E_SYNTAX_03", "ticks= needs baud=", line)
        if "side_dirs" in args and "side" not in o:
            raise V3Error("E_SYNTAX_03", "side_dirs needs side=", line)
        ops = [c.split(":")[-1].split()[0].lower() for _, c in s["code"] if c.split(":")[-1].split()]
        if "pull" in ops or "autopull" in o:
            self.claim(self.queue, f"TX{sm} out", who, "E_ROUTE_04", line)
        if "push" in ops or "autopush" in o:
            self.claim(self.queue, f"RX{sm} in", who, "E_ROUTE_04", line)
        far, (div, tick) = "far" in args, self.clock_of(who, o, line)
        num, count = self.program_pins(who, o, line, s["code"])
        tol = quantity(o.get("tolerance", "5%").replace("%", "pct"), {"pct": Fraction(1, 100)}, "a tolerance", line)
        ctx = Context(far, "side" in o, tick, self.hz, 2 if div == 1 and self.t.get("slow_jump") else 1, tol, self.pin, num["in"])
        words, where, marks = assemble(s["code"], ctx, self.t["words"])
        for pc, word in enumerate(words):
            row = word >> 28
            if row and 0x620 + row not in im.regs:
                raise V3Error("E_GUARD", f"undeclared guard row {row}", where[pc])
        im.programs[sm], im.labels[sm] = words, marks["labels"]
        im.source.update({(sm, pc): no for pc, no in where.items()})
        for no, want, real in ctx.times:
            im.report.append(f"{args[0]} line {no}: {float(want) * 1e6:g} us wanted, {float(real) * 1e6:.6g} us made ({float(real / want - 1) * 100:+.1f} %)")
        if ctx.slow:
            im.report.append(f"warning: {args[0]}: when these jumps are taken they last 2 clocks, not 1 (a delay of [1] or more hides that): "
                             f"line {', '.join(map(str, ctx.slow))}")
        wt, wr = marks.get("wrap_target", (0, 0))[0], marks.get("wrap", (len(words) - 1, 0))[0]
        if wr < wt:
            raise V3Error("E_ASM_06", ".wrap comes before .wrap_target", line)
        left = {k: self.choice(o.get(k, "right"), {"right": 1, "left": 0}, k, line) for k in ("out_shift", "in_shift")}
        limit = o.get("timeout", "0")
        limit = int(limit) if limit.isdigit() else timing.at_least(clocks(limit, self.hz, line) / div, 0xFFFF, "timeout", line)
        if limit > 0xFFFF:
            raise V3Error("E_TIME_02", f"timeout: {limit} ticks do not fit, the most is 65535", line)
        if any("timed" in c.lower().split() for _, c in s["code"]) and not limit:
            raise V3Error("E_SYNTAX_03", "an instruction is 'timed', but the program has no timeout=", line)
        st = [(enc.SET_CLKDIV, div), (enc.SET_PINS, enc.pin_bases(num["out"], num["set"], num["in"])),
              (enc.SET_EXECCTRL, enc.execctrl(count["set"], num["jmp_pin"], left["out_shift"], left["in_shift"], self.number(o, "out_count", 1, line))),
              (enc.SET_WRAP, enc.wrap(wt, wr)),
              (enc.SET_CTRL, enc.ctrl(long_jmp=far, jmp_inv="jmp_low" in args, autopush="autopush" in o, err_en="error" in marks,
                                      push_thr=self.bits(o, "autopush", line), jmp_line="jmp_line" in args, crc_pins="crc_pins" in args)),
              (enc.SET_ERR, marks["error"][0] if "error" in marks else 0), (enc.SET_TLIMIT, limit),
              (enc.SET_SIDE, enc.side_setting(num["side"], "side" in o, "side_dirs" in args, "autopull" in o, self.bits(o, "autopull", line)))]
        if "watch" in o:
            pins = [self.pin(x, line) for x in o["watch"].split(",")]
            for n in pins:
                self.input_no(n, "a watched pin", line)
            st.append((enc.SET_WATCH, enc.watch(*pins)))
        st += self.line_settings(args, o, num, line)
        if "crc" in o:                                       # crc=width:polynomial:start[:inverted]
            f = o["crc"].split(":")
            if not 3 <= len(f) <= 4 or f[3:] not in ([], ["inverted"]) or not 1 <= integer(f[0], line) <= 16:
                raise V3Error("E_SYNTAX_03", "crc=width:polynomial:start[:inverted], with a width of 1 to 16", line)
            p, i, r = enc.crc_settings(*(integer(x, line) for x in f[:3]), len(f) > 3)
            st += [(enc.SET_POLY, p), (enc.SET_CRCINIT, i), (enc.SET_RESIDUE, self.number(o, "residue", r, line))]
        elif "residue" in o or "crc" in ops or "crc_pins" in args:
            raise V3Error("E_SYNTAX_03", "the program uses the CRC, but has no crc=width:polynomial:start", line)
        if "crc_pins" in args:
            for no, c in s["code"]:
                body = c.split(":")
                if len(body) > 1 and "ack" in body[0].lower() and body[-1].split()[:2] == ["in", "pins"]:
                    raise V3Error("E_CRC_02", "ACK would be included in the protected data stream. Read it with JMP PIN", no)
        im.settings[sm] = st + [(enc.SET_PC, marks["labels"].get("start", 0))]
        im.run_mask |= 1 << sm

    def bits(self, o, key, line):
        n = self.number(o, key, 16, line)
        if not 1 <= n <= 16:
            raise V3Error("E_VALUE_01", f"{key} is 1 to 16 bits", line)
        return n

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
