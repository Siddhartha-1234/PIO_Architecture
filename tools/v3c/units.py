# SPDX-License-Identifier: Apache-2.0
"""Statements for the protocol units of the shared60 chip: replay, frame monitor, Manchester coder, line stream.

The chip has units that wait for a start signal of the sequencer. The sequencer is not in this chip, so nothing here uses that signal.
"""

import re
from fractions import Fraction

from . import timing
from .assemble import a as enc
from .errors import V3Error
from .parser import frequency, integer, quantity


def residue(width, poly, inverted):
    """What a CRC register holds after a good frame with its own CRC behind it: 0, or a constant if the CRC is sent inverted."""
    c = 0
    for _ in range(width if inverted else 0):
        c = c << 1 & (1 << width) - 1 ^ (0 if c >> width - 1 else poly)
    return c


class Units:
    # ---------------------------------------------------------------- replay
    def do_replay(self, s, args, o, line):
        """replay tx0 passes=4 / forever: the words that wait in the queue at the start are sent again and again"""
        self.options(o, ("passes",), line)
        self.has("replay", "replay of a transmit queue", line)
        q = self.choice(args[0].lower(), {"tx0": 0, "tx1": 1}, "a queue for replay", line)
        if args[1:] not in ([], ["forever"]) or bool(args[1:]) == ("passes" in o):
            raise V3Error("E_SYNTAX_03", "replay needs passes= or the word 'forever'", line)
        n = self.number(o, "passes", 2, line)
        if not 2 <= n <= 256:
            raise V3Error("E_VALUE_01", "passes= is 2 to 256. Without replay the words are sent once", line)
        if q in self.replays:
            raise V3Error("E_ALLOC_02", f"replay of TX{q} twice", line)
        if f"TX{q} in" in self.queue:
            raise V3Error("E_ROUTE_04", f"TX{q} is filled by {self.queue[f'TX{q} in']}, but during replay the queue takes no words", line)
        self.replays[q] = 0 if args[1:] else n - 1
        self.im.put("replay_count", sum(v << 8 * k for k, v in self.replays.items()), line)
        self.im.put("replay_on", sum(1 << k for k in self.replays), line)
        self.im.report.append(f"replay: the host fills TX{q} before the start (at most {self.t['queue_depth']} words). They are sent "
                              f"{'until the stop' if args[1:] else f'{n} times'}")

    # ---------------------------------------------------------------- frame monitor
    def do_monitor(self, s, args, o, line):
        """monitor NAME from=sm0/sm1/pins bits= crc= [sync= data= clock= edge=]: checks the CRC of a frame that somebody else receives"""
        self.options(o, ("from", "data", "clock", "edge", "bits", "crc", "sync"), line)
        self.has("monitor", "frame monitor", line)
        name = args[0]
        if self.packets or self.monitors or args[1:]:
            other = [*self.packets, *self.monitors]
            raise V3Error("E_ALLOC_01", f"monitor '{' '.join(args)}': the chip has one 32-bit CRC unit" + (f", '{other[0]}' uses it" if other else ", and it has one name"), line)
        for k in ("from", "bits", "crc"):
            if k not in o:
                raise V3Error("E_SYNTAX_03", f"a monitor needs {k}=", line)
        src = self.choice(o["from"], {"sm0": 0, "sm1": 1, "pins": 2}, "from", line)
        width, poly, first, inverted = self.crc_of(o["crc"], 32, line)
        bits = self.number(o, "bits", 0, line)
        if not 1 <= bits <= 0xFFFF - width:
            raise V3Error("E_VALUE_01", f"bits={bits}: data bits in front of the CRC, 1 to {0xFFFF - width}", line)
        if (src == 2) != ("data" in o and "clock" in o) or src != 2 and o.keys() & {"data", "clock", "edge"}:
            raise V3Error("E_SYNTAX_03", "from=pins needs data=PIN and clock=PIN, from=sm0 and from=sm1 take the bits of that state machine", line)
        ctl = 1 | src << 2
        if src == 2:
            d, c = (self.input_no(self.pin(o[k], line), f"{k} of {name}", line) for k in ("data", "clock"))
            if d == c:
                raise V3Error("E_PIN_04", "data= and clock= are the same pin", line)
            ctl |= self.choice(o.get("edge", "rise"), {"rise": 0, "fall": 1}, "edge", line) << 4 | d << 5 | c << 9
        else:
            self.tapped[src] = name
            self.later.append(lambda: self.tap(src, name, line))
        if "sync" in o:
            if not re.fullmatch(r"(?:[0-9a-fA-F]{2}){1,2}", o["sync"]):
                raise V3Error("E_VALUE_01", "sync= is 1 or 2 bytes in hex, highest bit first on the wire, like sync=A55A", line)
            ctl |= 2
            self.im.put("monitor_pattern", int(o["sync"], 16), line)
            self.im.put("monitor_mask", (1 << 4 * len(o["sync"])) - 1, line)
        self.monitors[name] = 0
        left, good = 32 - width, residue(width, poly, inverted)
        self.im.put("monitor_ctl", ctl, line)
        self.im.put("monitor_length", bits + width, line)
        for reg, v in (("poly", poly), ("init", first), ("residue", good)):
            self.im.put(f"monitor_{reg}_lo", v << left & 0xFFFF, line)
            self.im.put(f"monitor_{reg}_hi", v << left >> 16, line)
        self.im.report.append(f"monitor {name}: " + (f"waits for {o['sync']} (at least 16 bits), then " if "sync" in o else "") + f"{bits} data bits and a CRC of {width} bits. "
                              + ("It checks one frame for each start (arm)" if src == 2 else f"Every 'crc start' of sm{src} begins a new frame"))

    def tap(self, sm, name, line):
        if sm not in self.im.programs and sm not in self.leased:
            raise V3Error("E_ROUTE_06", f"monitor '{name}' takes the bits of sm{sm}, but there is no program or stream on it", line)

    # ---------------------------------------------------------------- Manchester coder and decoder
    def do_manchester(self, s, args, o, line):
        """manchester NAME tx/rx pin= rate= [width= bits= order= one= idle= start_bit first= silence= window= queue= reply= rx_queue=]"""
        self.options(o, ("pin", "rate", "width", "bits", "order", "one", "idle", "first", "silence", "window", "queue", "reply", "rx_queue", "tolerance"), line)
        self.has("manchester", "Manchester unit for the compiler", line)
        name, send = args[0], self.choice(args[1], {"tx": 1, "rx": 0}, "a Manchester unit", line)
        if self.packets or self.manchesters or args[2:] not in ([], ["start_bit"]):
            other = [*self.packets, *self.manchesters]
            raise V3Error(*(("E_ALLOC_01", f"manchester '{name}': the chip has one Manchester unit, '{other[0]}' uses it") if other else
                            ("E_SYNTAX_01", "after tx or rx only 'start_bit' may follow")), line)
        for k in ("pin", "rate"):
            if k not in o:
                raise V3Error("E_SYNTAX_03", f"a Manchester unit needs {k}=", line)
        turn, start = "reply" in o, bool(args[2:])
        if not send and (turn or "rx_queue" in o) or send and not turn and o.keys() & {"rx_queue", "window", "first"}:
            raise V3Error("E_SYNTAX_04", "reply= is for tx: it listens on that pin after each frame. rx_queue=, first= and window= of a tx belong to the reply", line)
        width, bits, quiet = self.number(o, "width", 8, line), self.number(o, "bits", 0, line), self.number(o, "silence", 0, line)
        idle, first = self.number(o, "idle", 0, line), self.number(o, "first", 1, line)
        if not (1 <= width <= 16 and 0 <= bits <= 255 and 0 <= quiet <= 15 and idle in (0, 1) and first in (0, 1)) or start and not first:
            raise V3Error("E_VALUE_01", "possible are width 1 to 16, bits 0 to 255, silence 0 to 15 half bits, idle 0 or 1, first 0 or 1 (a start bit is a 1)", line)
        tol = quantity(o.get("tolerance", "1%").replace("%", "pct"), {"pct": Fraction(1, 100)}, "a tolerance", line)
        half, _, real, err = timing.half_period(self.hz, frequency(o["rate"], line), tol, line)
        if half < (3 if send and not turn else 8):
            raise V3Error("E_TIME_03", f"half a bit would be {half} clocks. Sending needs 3, receiving 8 (at most {self.hz / 16e6:g} Mbit/s)", line)
        rise = self.choice(o.get("one", "rise"), {"rise": 1, "fall": 0}, "one", line)
        order = self.choice(o.get("order", "msb"), {"msb": 0, "lsb": 1}, "order", line)
        window = self.choice(o.get("window", "1/4"), {"1/4": 0, "3/8": 1, "1/8": 2, "1/16": 3}, "window", line)
        queue, back = self.queue_no(o, "queue", line), self.queue_no(o, "rx_queue", line)
        hears = not send or turn
        middle = hears and (first ^ rise) == idle            # the first half of the first bit looks like the idle line: the first edge is in the middle
        od, pins = False, 0
        if send:
            od = self.im.pins.get(o["pin"], (0, ""))[1] == "opendrain"
            pins = self.pin(o["pin"], line, True, f"data of {name}")
            self.claim(self.queue, f"TX{queue} out", name, "E_ROUTE_04", line)
        if hears:
            pins |= self.input_no(self.pin(o["reply" if send else "pin"], line), f"input of {name}", line) << 5
            back = back if send else queue
            self.claim(self.queue, f"RX{back} in", name, "E_ROUTE_04", line)
        self.manchesters[name] = 0
        self.im.put("mc_control", 1 | send << 1 | turn << 2 | rise << 3 | order << 4 | od << 5 | idle << 6 | start << 7 | middle << 8
                    | (queue << 10 if send else 0) | (back << 11 if hears else 0) | window << 12, line)
        self.im.put("mc_half", half, line)
        self.im.put("mc_format", width - 1 | quiet << 4 | bits << 8, line)
        self.im.put("mc_pins", pins, line)
        self.im.report.append(f"manchester {name}: {float(real) / 1e6:.6g} Mbit/s ({float(err) * 100:+.2f} %), a frame is "
                              + (f"{bits} bits" if bits else "every word in the queue" if send and not turn else "all words in the queue, a received one ends with silence"))
        if turn:
            self.im.report.append(f"warning: manchester {name}: after a frame it listens until a reply ends. If none comes, the next frame waits for a new start (arm)")

    # ---------------------------------------------------------------- queue words through the line unit of a state machine
    def do_stream(self, s, args, o, line):
        """stream NAME tx sm=0 pin= bit_rate= [width= bits= order= queue= stuff= crc=] [nrzi] [diff]"""
        self.options(o, ("sm", "pin", "bit_rate", "width", "bits", "order", "queue", "stuff", "crc"), line)
        self.has("stream", "line stream", line)
        name = args[0]
        if args[1] == "rx":
            raise V3Error("E_TARGET_03", "a stream can only send: its receiver begins at the start (arm) and not with a frame, and this chip has no unit "
                                         "that could start it. Receive with a program and 'line rx'", line)
        self.choice(args[1], {"tx": 1}, "a stream", line)
        if self.streams or not set(args[2:]) <= {"nrzi", "diff"}:
            raise V3Error("E_ALLOC_01" if self.streams else "E_SYNTAX_01", "the chip has one line stream. After tx may follow nrzi and diff", line)
        for k in ("pin", "bit_rate"):
            if k not in o:
                raise V3Error("E_SYNTAX_03", f"a stream needs {k}=", line)
        sm, queue = self.queue_no(o, "sm", line), self.queue_no(o, "queue", line)
        width, bits = self.number(o, "width", 16, line), self.number(o, "bits", 0, line)
        if not (1 <= width <= 16 and 0 <= bits <= 0xFFFF):
            raise V3Error("E_VALUE_01", "width is 1 to 16 bits of a word, bits 0 to 65535 bits in a frame (0: until the queue is empty)", line)
        pin = self.pin(o["pin"], line, True, f"data of {name}")
        pins = [pin] + ([self.pin(str(pin + 1), line, True, f"inverted data of {name}")] if "diff" in args else [])
        if any(way == "opendrain" for n, way in self.im.pins.values() if n in pins):
            raise V3Error("E_PIN_05", "a stream drives both levels, it cannot use an open-drain pin", line)
        self.claim(self.queue, f"TX{queue} out", name, "E_ROUTE_04", line)
        opts = {"line": o["pin"], **{k: o[k] for k in ("bit_rate", "stuff") if k in o}}
        st = self.line_settings(args[2:], opts, {"line": pin}, line)
        if dict(st)[enc.SET_BITLEN] < 3:
            raise V3Error("E_TIME_03", f"bit_rate={o['bit_rate']}: a stream needs 3 clocks for a bit, at most {self.hz / 3e6:g} Mbit/s", line)
        ctl = 1 | sm << 1 | queue << 3 | self.choice(o.get("order", "msb"), {"msb": 1, "lsb": 0}, "order", line) << 4
        if "crc" in o:
            w, poly, first, inverted = self.crc_of(o["crc"], 16, line)
            p, i, r = enc.crc_settings(w, poly, first, inverted)
            st += [(enc.SET_POLY, p), (enc.SET_CRCINIT, i), (enc.SET_RESIDUE, r)]
            ctl |= 1 << 5 | 1 << 6 | inverted << 7 | w - 1 << 8
        self.streams[name], self.leased[sm] = 0, (name, st, pins)
        self.im.put("stream_control", ctl, line)
        self.im.put("stream_bits", bits, line)
        self.im.put("stream_width", width & 15, line)
        self.im.report.append(f"stream {name}: uses the line unit of sm{sm}. A frame is " + (f"{bits} bits" if bits else "sent until the queue is empty")
                              + (" and the CRC" if "crc" in o else "") + ". The pin is low before the first bit, unless a program sets it")
        self.im.report.append(f"stream {name}: a word lasts {width * dict(st)[enc.SET_BITLEN] / self.hz * 1e6:.3g} us. Inside a frame the next one must be there in time: "
                              "fill the queue before the start, or push faster than that. A gap is an error (more_events, bit 5)")

        def later():
            if sm not in self.im.programs:
                if pin < 8:
                    raise V3Error("E_PIN_05", f"pin {pin} is an input until a program switches it. Use a pin from 8 to 14, or add a program on sm{sm} "
                                              "with 'set pindirs 1'", line)
                self.im.settings[sm] = st
        self.later.append(later)

    def beside_stream(self, sm, o, args, code, line):
        """A program may run on the machine whose line unit is lent to a stream, but not use that unit. Returns the settings of the stream."""
        if sm not in self.leased:
            return []
        used = [c for _, c in code if re.search(r"\b(?:in|out)[ ,]+line\b|\bwait[ ,]+bit\b|^(?:\w+:\s*)*(?:line|crc)\b", c.lower())]
        if used or o.keys() & {"line", "crc"} or "crc_pins" in args:
            raise V3Error("E_ALLOC_01", f"sm{sm}: its line unit and CRC belong to the stream '{self.leased[sm][0]}'"
                                        + (f", but the program says '{used[0]}'" if used else ", line=, crc= and crc_pins are not possible"), line)
        return self.leased[sm][1]
