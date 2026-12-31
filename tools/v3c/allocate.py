# SPDX-License-Identifier: Apache-2.0
"""Statements -> image: pins, timers, shifters, queues. Every conflict names both owners. Order: fixed things first."""

import re
from fractions import Fraction

from . import timing
from .assemble import Context, a as enc, assemble
from .errors import V3Error
from .ir import ABI, Image, target
from .parser import clocks, frequency, integer, parse, quantity
from .units import Units

ORDER = ("clock", "pin", "edge", "timer", "shift", "route", "lut", "match", "deadline", "filter", "attention", "reverse", "loss",
         "packet", "monitor", "manchester", "stream", "replay", "counter", "guard", "program")
COMPARE = {"at_least": 0, "at_most": 1, "inside": 2, "outside": 3}      # a match with numbers


def compile_text(text, chip=None, defs=None):
    """chip: the name of a target that replaces the one in the text. defs: values for the constants of the 'let' lines."""
    stmts = parse(text, defs)
    names = [s for s in stmts if s["kind"] == "target"]
    chip = chip or (names[0]["args"][0] if len(names) == 1 else None)
    if chip is None or target(chip) is None:
        raise V3Error("E_TARGET_01", f"{f'no target {chip!r}: ' if chip else ''}one line 'target shared60' is needed (see targets/)",
                      names[-1]["line"] if names else None)
    b = Builder(target(chip))
    stmts.sort(key=lambda s: not s["opts"].keys() & COMPARE.keys())      # only the first match unit can compare numbers
    for kind in ORDER:
        for s in stmts:
            if s["kind"] == kind:
                getattr(b, "do_" + kind)(s, s["args"], s["opts"], s["line"])
    b.finish()
    return b.im


class Builder(Units):
    def __init__(self, tgt):
        self.t, self.hz = tgt, tgt["clock_hz"]
        self.im = Image(tgt)
        self.timers, self.shifters, self.edges, self.luts, self.matches = {}, {}, {}, {}, {}
        self.packets, self.counters, self.monitors, self.manchesters, self.streams = {}, {}, {}, {}, {}
        self.leased = {}                                     # state machine -> (name, settings, pins) of the stream that uses its line unit
        self.replays = {}                                    # queue -> passes that follow the first one, 0 = for ever
        self.tapped = {}                                     # state machine -> monitor that reads its CRC bits
        self.per_word = 1                                    # words that leave a route for each word that goes in
        self.selected, self.limits, self.pulsed = [], [], set()   # guards: events in use, time limits, rows with a sticky event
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
        if n > 19:
            raise V3Error("E_PIN_01", f"there is no pin {n}, requested as {what}", line)
        if n not in self.t["inputs"]:
            raise V3Error("E_PIN_07", f"pin {n} is output-only, requested as {what}", line)
        return self.t["inputs"].index(n)

    def irq(self, o, line):
        n = self.number(o, "irq", None, line)
        if n not in (None, 0, 1):
            raise V3Error("E_VALUE_01", "irq is 0 or 1", line)
        return 0 if n is None else 1 << n

    def has(self, key, what, line):
        if not self.t.get(key):
            raise V3Error("E_TARGET_03", f"{self.t['name']} has no {what}, use shared60", line)
        self.used = True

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
        first, _, part = name.partition(".")
        if part and first in {"done": {**self.packets, **self.manchesters, **self.streams, **self.monitors}, "end": self.counters,
                              "sync": self.monitors, "error": self.monitors}.get(part, ()):
            return self.event(name, line)[0] - 32            # triggers 16 to 31 are the events 48 to 63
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
        self.options(o, ("pin", "pins", "width", "timer", "queue", "order", "idle"), line)
        name, lanes = args[0], self.number(o, "pins", 1, line)
        i = self.block(self.shifters, name, self.t["shifters"], "shifter", line)
        role = self.choice(args[1], {"tx": 1, "rx": 2}, "a shifter", line)
        width, queue, src = self.number(o, "width", 8, line), self.number(o, "queue", 1, line), o.get("timer")
        if not 1 <= width <= self.t["shifter_width"]:
            raise V3Error("E_VALUE_01", f"width {width}: this chip shifts 1 to {self.t['shifter_width']} bits", line)
        if queue not in (0, 1):
            raise V3Error("E_VALUE_01", "queue is 0 or 1", line)
        if lanes not in (1, 2, 4, 8) or lanes > 1 and role != 2 or width % lanes:
            raise V3Error("E_VALUE_01", f"pins={lanes} width={width}: a receiver takes 1, 2, 4 or 8 pins at once, and the width is a multiple", line)
        if src == "external":
            clk = 2
            if [self.edges.get(k) for k in ("sample", "launch", "start")] != [0, 1, 2]:
                raise V3Error("E_ROUTE_03", "a foreign clock needs the first three edges, in this order: sample, launch, start", line)
        elif src in self.timers:
            inf = self.info[src]
            clk = inf["index"]
            if inf["mode"] != 1:
                raise V3Error("E_ROUTE_03", f"timer '{src}' makes no bursts", line)
            if inf["bits"] * lanes % width:
                raise V3Error("E_TIME_04", f"{inf['bits']} clock pulses per burst are not a whole number of {width}-bit words"
                                           + (f" from {lanes} pins" if lanes > 1 else ""), line)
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
        if lanes > 1:
            self.has("parallel", "receiver for more than one pin at once", line)
            for n in range(pin, pin + lanes):
                self.input_no(n, f"pin {n - pin} of the {lanes} data pins of {name}", line)
            self.im.put(f"shifter{i}_parallel", {2: 1, 4: 2, 8: 3}[lanes], line)
        self.info[name] = dict(role=role, width=width, queue=queue, timer=src, pin=pin, lanes=lanes)

    def do_route(self, s, args, o, line):
        """route rx0 -> tx1 [pack/unpack [high_first] [end=event]]"""
        self.options(o, ("end",), line)
        way = {("rx0", "->", "tx1"): 1, ("rx1", "->", "tx0"): 2}.get(tuple(x.lower() for x in args[:3]))
        flags = sorted(args[3:])
        if way is None or flags not in ([], ["pack"], ["unpack"], ["high_first", "pack"], ["high_first", "unpack"]) or "end" in o and "pack" not in flags:
            raise V3Error("E_ROUTE_01", "possible routes: rx0 -> tx1, rx1 -> tx0, then 'pack' (two bytes into one word) "
                                         "or 'unpack', with 'high_first', and for pack end=EVENT", line)
        if not self.t["route"]:
            raise V3Error("E_TARGET_03", "this chip has no queue route", line)
        if 1 in self.im.regs:
            raise V3Error("E_ROUTE_05", "routes in both directions would make a loop" if self.im.regs[1] != way else "this route is declared twice", line)
        self.used = True
        self.im.put("route", way, line)
        if flags:
            self.has("packing", "packing in a route", line)
            pack = "pack" in flags
            self.per_word = Fraction(1, 2) if pack else 2
            value = (1 if pack else 2) | ("high_first" in flags) << 2
            if pack and "end" not in o:
                self.im.report.append("route: an odd last byte waits in the chip until the next one comes. end=EVENT sends it alone")
            self.later.append(lambda: self.im.put(f"route{way - 1}_packing", value | (self.event(o["end"], line)[0] if "end" in o else 0) << 4, line))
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
        if o.keys() & COMPARE.keys():
            return self.compare(i, args, o, line)
        if args[1:]:
            raise V3Error("E_SYNTAX_01", f"'{args[1]}' belongs to a match with numbers: at_least=, at_most=, inside= or outside=", line)
        self.options(o, ("queue", "value", "mask", "irq", *COMPARE), line)
        self.im.put(f"match{i}_value", self.number(o, "value", 0, line), line)
        self.im.put(f"match{i}_mask", self.number(o, "mask", 0xFFFF, line), line)
        self.im.put(f"match{i}_ctl", self.number(o, "queue", 0, line) & 1 | 2 | self.irq(o, line) << 2, line)

    def compare(self, i, args, o, line):
        """match NAME at_least=n / at_most=n / inside=a..b / outside=a..b [signed] [count=] [rearm=]"""
        self.options(o, ("queue", "irq", "count", "rearm", *COMPARE), line)
        self.has("numeric_matches", "match unit for numbers", line)
        if i >= self.t["numeric_matches"]:
            raise V3Error("E_ALLOC_01", f"match '{args[0]}': only {self.t['numeric_matches']} match unit of this chip can compare numbers", line)
        how = [k for k in COMPARE if k in o]
        if len(how) != 1 or args[1:] not in ([], ["signed"]):
            raise V3Error("E_SYNTAX_04", f"a match with numbers has one of {', '.join(f'{k}=' for k in COMPARE)}, and may have 'signed'", line)
        least, most = (-0x8000, 0x7FFF) if args[1:] else (0, 0xFFFF)
        (how,), ends = how, o[how[0]].split("..")
        if len(ends) != (1 if COMPARE[how] < 2 else 2):
            raise V3Error("E_VALUE_01", f"{how}={o[how]}: at_least= and at_most= need one number, inside= and outside= two, like 100..200", line)
        ends = [integer(x, line) for x in ends]
        times, again = self.number(o, "count", 1, line), self.number(o, "rearm", None, line)
        if not all(least <= x <= most for x in ends + [again] * (again is not None)) or ends != sorted(ends):
            raise V3Error("E_VALUE_01", f"the numbers are {least} to {most}, and in a range the smaller one comes first", line)
        if not 1 <= times <= 15:
            raise V3Error("E_VALUE_01", "count is 1 to 15 words in a row", line)
        if again is not None and not (how == "at_least" and again <= ends[0] or how == "at_most" and again > ends[0]):
            raise V3Error("E_VALUE_01", "rearm= is for at_least= (not above it) or for at_most= (above it)", line)
        low, high = {"at_least": (ends[0], 0), "at_most": (0, ends[0])}.get(how, ends)
        self.im.put(f"match{i}_value", low & 0xFFFF, line)
        self.im.put(f"match{i}_mask", high & 0xFFFF, line)
        self.im.put(f"match{i}_ctl", self.queue_no(o, "queue", line) | 2 | self.irq(o, line) << 2, line)
        self.im.put(f"compare{i}_mode", 1 | len(args[1:]) << 1 | COMPARE[how] << 2 | times << 4 | (again is not None) << 8, line)
        if again is not None:
            self.im.put(f"compare{i}_rearm", again & 0xFFFF, line)
        after = "a word that does not fit" if again is None else f"a word below {again}" if how == "at_least" else f"a word of {again} or more"
        self.im.report.append(f"match {args[0]}: after {times} word{'s' * (times > 1)} in a row, once. Again only after {after}")

    def queue_no(self, o, key, line):
        if (n := self.number(o, key, 0, line)) not in (0, 1):
            raise V3Error("E_VALUE_01", f"{key} is 0 or 1", line)
        return n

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
            if k > 1 and inf.get("role") == 2 and inf["pin"] <= n < inf["pin"] + inf["lanes"] and inf["timer"] in self.timers:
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

    def event(self, word, line):
        """The number of an event, and whether it lasts one clock only. A name of the description, a fixed name, or a number."""
        first, _, part = word.partition(".")
        own = {"": ((self.edges, 40), (self.luts, 2), (self.matches, 14)), "level": ((self.edges, 32),), "busy": ((self.timers, 10),),
               "done": ((self.timers, 22), (self.shifters, 26), (self.packets, 60), (self.manchesters, 60), (self.streams, 60), (self.monitors, 55)),
               "end": ((self.counters, 48),), "sync": ((self.monitors, 54),), "error": ((self.monitors, 56),)}
        if part == "done" and first in {**self.streams, **self.manchesters, **self.packets} and self.streams and (self.manchesters or self.packets):
            raise V3Error("E_ROUTE_02", f"'{word}': a stream and a Manchester frame or packet end with the same event, the chip cannot tell them apart", line)
        found = [base + table[first] for table, base in own.get(part, ()) if first in table]
        if not found and word in ABI["guard_events"]:
            found = [ABI["guard_events"][word]]
        if not found and word.isdigit():
            found = [int(word)]
            if found[0] > 63:
                raise V3Error("E_GUARD", f"event {word}: there are 0 to 63", line)
        if not found:
            raise V3Error("E_ROUTE_02", f"no event '{word}'. Names: an edge, NAME.level (edge), NAME.done (timer, shifter, packet, monitor, manchester, "
                                        f"stream), NAME.sync, NAME.error (monitor), NAME.busy (timer), NAME.end (counter), a table, a match, {', '.join(ABI['guard_events'])}", line)
        return found[0], found[0] in ABI["pulse_events"]

    def do_guard(self, s, args, o, line):
        """guard ROW event=a,!b [sticky]: true while a is there and b is not. sticky: a one-clock event is kept until an instruction consumes it."""
        self.options(o, ("event", "level"), line)
        row, level = integer(args[0], line), self.number(o, "level", 1, line)
        if not self.t.get("guard_rows") or not 1 <= row < self.t["guard_rows"]:
            raise V3Error("E_GUARD", "use shared60 and a guard row from 1 through 7", line)
        if 0x620 + row in self.im.regs or "event" not in o or level not in (0, 1) or args[1:] not in ([], ["sticky"]):
            raise V3Error("E_GUARD", "declare each row once, as 'guard ROW event=name,!name [level=0/1] [sticky]'", line)
        self.used, value, mask = True, 0, 0
        for word in o["event"].split(","):
            want = level ^ word.startswith("!")
            number, pulse = self.event(word.lstrip("!"), line)
            keep = "sticky" in args and pulse and want
            if (number, keep) not in self.selected:
                if len(self.selected) == self.t["guard_events"]:
                    raise V3Error("E_ALLOC_01", f"'{word}': all {self.t['guard_events']} places for events of guards are used", line)
                self.im.put(f"guard_select_{len(self.selected)}", number | keep << 6, line)
                self.selected.append((number, keep))
            bit = 1 << self.selected.index((number, keep))
            if mask & bit:
                raise V3Error("E_GUARD", f"'{word}' is twice in one row", line)
            value, mask = value | bit * want, mask | bit
            if keep:
                self.pulsed.add(row)
            elif pulse and not want:
                self.im.report.append(f"guard {row}: '{word}' lasts one clock, only in that clock is the row false. To act on it use another row with 'sticky'")
            elif pulse:
                self.im.report.append(f"guard {row}: '{word}' lasts one clock. It only counts while an instruction is waiting for it ('sticky' keeps it)")
        if "sticky" in args and row not in self.pulsed:
            raise V3Error("E_GUARD", "sticky is for events that last one clock (an edge, .done, .end), not for levels", line)
        self.im.put(f"guard_value_{row}", value, line)
        self.im.put(f"guard_mask_{row}", mask, line)

    def running_timer(self, name, line):
        """do=restart:NAME. The chip ignores a restart in a burst and in a time stamp."""
        if name not in self.timers:
            raise V3Error("E_ROUTE_02", f"no timer '{name}' that could be started again", line)
        if self.info[name]["mode"] not in (2, 3):
            raise V3Error("E_GUARD", f"timer '{name}': only a 'single' or a 'pwm' timer can be started again", line)
        return self.timers[name]

    def guard_limit(self, ticks, line):
        """The place of a time limit. The chip has four, both programs share them."""
        n = timing.at_least(ticks, 0xFFFF, "the time limit of a guard", line)
        if n < 1:
            raise V3Error("E_TIME_01", "the time limit of a guard must be above 0", line)
        if n not in self.limits:
            if len(self.limits) == self.t.get("guard_limits", 0):
                raise V3Error("E_ALLOC_01", f"more than {len(self.limits)} different time limits of guards", line)
            self.im.put(f"guard_limit_{len(self.limits)}", n, line)
            self.limits.append(n)
        return self.limits.index(n)

    def do_counter(self, s, args, o, line):
        """counter NAME up=event down=event start=0 end=10 then=stop/reload/free"""
        self.options(o, ("up", "down", "start", "end", "then"), line)
        if not self.t.get("counters"):
            raise V3Error("E_TARGET_03", f"{self.t['name']} has no event counters for the compiler, use shared60", line)
        if args[1:] or "end" not in o or not ("up" in o or "down" in o):
            raise V3Error("E_SYNTAX_03", "a counter needs up= or down= (or both), and end=", line)
        i = self.block(self.counters, args[0], self.t["counters"], "counter", line)
        first, last = self.number(o, "start", 0, line), self.number(o, "end", 0, line)
        if not (0 <= first <= 0xFFFF and 0 <= last <= 0xFFFF) or first == last:
            raise V3Error("E_VALUE_01", "start and end are 0 to 65535 and not equal", line)
        then = self.choice(o.get("then", "stop"), {"stop": 0, "reload": 1, "free": 2}, "then", line)
        self.im.put(f"counter{i}_start", first, line)
        self.im.put(f"counter{i}_end", last, line)

        def later():
            step = {}
            for k in ("up", "down"):
                step[k], pulse = self.event(o[k], line) if k in o else (0, True)
                if not pulse:
                    self.im.report.append(f"warning: counter {args[0]}: '{o[k]}' is a level, it counts every clock while it is high")
            self.im.put(f"counter{i}_control", step["up"] | step["down"] << 8 | then << 14, line)
        self.later.append(later)

    def crc_of(self, text, most, line):
        """width:polynomial:start[:inverted] as plain numbers."""
        f = text.split(":")
        if not 3 <= len(f) <= 4 or f[3:] not in ([], ["inverted"]) or not 1 <= integer(f[0], line) <= most:
            raise V3Error("E_SYNTAX_03", f"crc=width:polynomial:start[:inverted], with a width of 1 to {most}", line)
        width, poly, first = (integer(x, line) for x in f[:3])
        if not (0 <= poly < 1 << width and 0 <= first < 1 << width):
            raise V3Error("E_VALUE_01", f"polynomial and start value have at most {width} bits", line)
        return width, poly, first, len(f) > 3

    def do_packet(self, s, args, o, line):
        """prefix, data from a queue, zeros up to the length, CRC. Manchester coded, on one pin or a pair."""
        self.options(o, ("pin", "pin_n", "rate", "bytes", "data", "prefix", "crc", "queue", "one", "tolerance"), line)
        name = args[0]
        if not self.t.get("packet"):
            raise V3Error("E_TARGET_03", f"{self.t['name']} has no packet sender, use shared60", line)
        if self.packets or args[1:]:
            raise V3Error("E_ALLOC_01", f"packet '{' '.join(args)}': the chip has one packet sender, and it has one name", line)
        for k in ("pin", "rate", "bytes", "crc"):
            if k not in o:
                raise V3Error("E_SYNTAX_03", f"a packet needs {k}=", line)
        total, queue = self.number(o, "bytes", 0, line), self.number(o, "queue", 0, line)
        data = self.number(o, "data", total, line)
        if not 1 <= data <= total <= 8191:
            raise V3Error("E_VALUE_01", f"bytes={total} data={data}: possible is 1 <= data <= bytes <= 8191", line)
        if queue not in (0, 1):
            raise V3Error("E_VALUE_01", "queue is 0 or 1", line)
        prefix = o.get("prefix", "")
        if not re.fullmatch(r"(?:[0-9a-fA-F]{4}){0,4}", prefix):
            raise V3Error("E_VALUE_01", "prefix= is 0, 2, 4, 6 or 8 bytes in hex, in the order in which they are sent, like prefix=5555D5D5", line)
        prefix = bytes.fromhex(prefix)
        width, poly, first, inverted = self.crc_of(o["crc"], 32, line)
        tol = quantity(o.get("tolerance", "1%").replace("%", "pct"), {"pct": Fraction(1, 100)}, "a tolerance", line)
        half, _, real, err = timing.half_period(self.hz, frequency(o["rate"], line), tol, line)
        if half < 3:
            raise V3Error("E_TIME_03", f"half a bit would be {half} clocks, the packet sender needs 3 or more (at most {self.hz / 6e6:g} Mbit/s)", line)
        pins = []
        for k in ("pin", "pin_n"):
            if k in o:
                if self.im.pins.get(o[k], (0, ""))[1] == "opendrain":
                    raise V3Error("E_PIN_05", f"pin '{o[k]}' is open-drain, a packet needs a pin that drives both levels", line)
                pins.append(self.pin(o[k], line, True, f"{'inverted ' if k == 'pin_n' else ''}data of {name}"))
        self.claim(self.queue, f"TX{queue} out", name, "E_ROUTE_04", line)
        self.packets[name], self.used = 0, True
        rise = self.choice(o.get("one", "rise"), {"rise": 1, "fall": 0}, "one", line)
        left = 32 - width                                    # the chip wants polynomial and start value at the upper end
        for reg, v in (("mc_control", 1 | 1 << 1 | rise << 3 | 1 << 4 | queue << 10), ("mc_half", half), ("mc_format", 15), ("mc_pins", pins[0]),
                       ("packet_control", 1 << 15 | (len(pins) - 1) << 14 | inverted << 13 | (pins[1] if pins[1:] else 0) << 8 | len(prefix) // 2 << 5 | width - 1),
                       ("packet_source_words", (data + 1) // 2),
                       *((f"packet_prefix{i}", prefix[2 * i] | prefix[2 * i + 1] << 8) for i in range(len(prefix) // 2)),
                       ("monitor_ctl", 13), ("monitor_length", 8 * total), ("monitor_poly_lo", poly << left & 0xFFFF), ("monitor_poly_hi", poly << left >> 16),
                       ("monitor_init_lo", first << left & 0xFFFF), ("monitor_init_hi", first << left >> 16)):
            self.im.put(reg, v, line)
        bits = 8 * (len(prefix) + total) + width
        self.im.report.append(f"packet {name}: {float(real) / 1e6:.6g} Mbit/s ({float(err) * 100:+.2f} %), {len(prefix)} bytes in front, {data} from TX{queue}, "
                              f"{total - data} zeros, CRC of {width} bits: {bits * 2 * half / self.hz * 1e6:.2f} us. One packet for each arm")
        if data > 2 * self.t["queue_depth"]:
            self.im.report.append(f"warning: packet {name}: TX{queue} holds {2 * self.t['queue_depth']} bytes, {data} are needed. The host must refill it while the packet "
                                  f"runs, one word every {32 * half / self.hz * 1e6:.2f} us. If it is late, the packet ends without a CRC")

    def program_pins(self, who, o, line, code):
        """Bases and counts of the pins. What a program drives must not belong to a timer, a shifter or the other program."""
        num = {k: self.pin(o[k], line) if k in o else 0 for k in ("in", "out", "set", "side", "jmp_pin", "line", "line_tx")}
        count = {"out": self.number(o, "out_count", 1, line), "set": self.number(o, "set_count", 1, line), "side": 1, "line_tx": 1}
        ways = {n: (name, way) for name, (n, way) in self.im.pins.items()}
        if not (1 <= count["out"] <= 16 and 1 <= count["set"] <= 5):
            raise V3Error("E_VALUE_01", "out_count is 1 to 16, set_count 1 to 5", line)
        for k, what in (("out", r"\b(?:out|mov)[ ,]+(?:pins|pindirs)\b"), ("set", r"\bset[ ,]+(?:pins|pindirs)\b")):
            for no, c in code if k not in o else ():
                if re.search(what, c.lower()):
                    raise V3Error("E_PIN_08", f"'{c}': the program has no {k}=, so it does not say which pin that is", no)
        wide = [int(n) for _, c in code for n in re.findall(r"\bout[ ,]+(?:pins|pindirs)[ ,]+(\d+)", c.lower())]
        count["out"] = max([count["out"], *wide])            # OUT PINS n writes n pins, out_count= is only for MOV PINS
        for k in count:
            for n in range(num[k], num[k] + count[k]) if k in o else ():
                if n not in self.t["outputs"]:
                    raise V3Error("E_PIN_02", f"pin {n} is input-only, requested as {k} pin of {who}", line)
                if ways.get(n, ("", ""))[1] == "in":
                    raise V3Error("E_PIN_03", f"pin {n} ({ways[n][0]}) is declared as an input, requested as {k} pin of {who}", line)
                owner = self.outs.get(f"pin {n}")
                if n in self.leased.get(int(who[2]), ("", [], []))[2]:
                    continue                                 # the program may set the level and direction of the pin of its own stream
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
        lent = self.beside_stream(sm, o, args, s["code"], line)
        if sm in self.tapped and not lent and not ("line" in o or "crc_pins" in args):
            raise V3Error("E_ROUTE_06", f"monitor '{self.tapped[sm]}' gets no bits: sm{sm} needs line= or crc_pins", line)
        far, (div, tick) = "far" in args, self.clock_of(who, o, line)
        num, count = self.program_pins(who, o, line, s["code"])
        tol = quantity(o.get("tolerance", "5%").replace("%", "pct"), {"pct": Fraction(1, 100)}, "a tolerance", line)
        ctx = Context(far, "side" in o, tick, self.hz, 2 if div == 1 and self.t.get("slow_jump") else 1, tol, self.pin, num["in"], self.guard_limit,
                      self.running_timer)
        words, where, marks = assemble(s["code"], ctx, self.t["words"])
        for pc, word in enumerate(words):
            row = word >> 28
            if word >> 16 & 31:
                self.has("guard_actions", "actions with do=", where[pc])
            if row and 0x620 + row not in im.regs:
                raise V3Error("E_GUARD", f"undeclared guard row {row}", where[pc])
            if word >> 21 & 1 and row not in self.pulsed:
                raise V3Error("E_GUARD", f"guard {row} has no sticky event that could be consumed", where[pc])
        for row in sorted({w >> 28 for w in words} & self.pulsed):
            if not any(w >> 28 == row and w >> 21 & 1 for w in words):
                im.report.append(f"warning: {args[0]}: no instruction consumes the event of guard {row}: after the first time it is always true")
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
        im.settings[sm] = st + lent + [(enc.SET_PC, marks["labels"].get("start", 0))]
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
        for n, t in (("timers", self.timers), ("shifters", self.shifters), ("edge channels", self.edges), ("tables", self.luts), ("match units", self.matches),
                     ("counters", self.counters)):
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
        hold = timing.queue_time(self.t["queue_depth"], rate) + timing.queue_time(self.t["queue_depth"], rate * self.per_word)
        self.im.report.append(f"both queues hold {float(hold) * 1e6:.0f} us of input if the output stands still")
        rate *= self.per_word                                # words that have to go out
        if end and end["timer"] in self.timers:
            t = self.info[end["timer"]]
            can = Fraction(self.hz, t["clocks"] + 4) * (t["bits"] // end["width"])
            self.im.report.append(f"bridge: at most {float(rate):.0f} words/s come in{' after packing' if self.per_word != 1 else ''}, "
                                  f"{float(can):.0f} words/s can go out")
            if can <= rate and not self.loss:
                raise V3Error("E_RATE_01", f"{float(rate):.0f} words/s come in but only {float(can):.0f} can go out, and the source cannot be stopped. "
                                           "Use a faster output, or write 'loss detected' to accept lost words")
