# SPDX-License-Identifier: Apache-2.0
"""Text -> statements with line numbers, and units -> exact fractions.

    name key=value ... flag ...          one statement per line, # starts a comment
    program sm0 key=value ... / .end     instructions between the two lines
    let NAME = value                     a constant; -D NAME=value on the command line replaces it
Templates (spi_controller, uart_tx, uart_rx) are expanded here into plain resources.
"""

import re
from fractions import Fraction

from .errors import V3Error

HZ = {"hz": 1, "khz": 1000, "mhz": 1000000, "baud": 1, "mbaud": 1000000, "kbaud": 1000}
SEC = {"s": Fraction(1), "ms": Fraction(1, 1000), "us": Fraction(1, 10**6), "ns": Fraction(1, 10**9)}
FLAGS = ("far", "jmp_low", "jmp_line", "crc_pins", "side_dirs", "nrzi", "diff", "resync", "fall_only", "check")
KNOWN = {
    "target": 1, "clock": 1, "pin": 3, "timer": 2, "shift": 2, "route": 3, "filter": 2, "edge": 3, "lut": 1, "match": 1,
    "deadline": 0, "attention": 0, "reverse": 1, "spi_controller": 0, "uart_tx": 0, "uart_rx": 0,
    "loss": 1, "guard": 1, "packet": 1, "counter": 1, "replay": 1, "monitor": 1, "manchester": 2, "stream": 2,
}


def integer(text, line):
    try:
        return int(text, 0)
    except ValueError:
        raise V3Error("E_VALUE_01", f"'{text}' is not a number", line) from None


def quantity(text, table, what, line):
    m = re.fullmatch(r"([0-9]+(?:\.[0-9]+)?)([a-zA-Z]+)", text)
    if not m or m[2].lower() not in table:
        raise V3Error("E_UNIT_01", f"'{text}' needs a unit, one of {', '.join(table)}, for {what}", line)
    return Fraction(m[1]) * table[m[2].lower()]


def clocks(text, hz, line):
    """A time as a fraction of clocks: 500ns, 10us or 24clk."""
    m = re.fullmatch(r"([0-9]+)clk", text)
    return Fraction(int(m[1])) if m else quantity(text, SEC, "a time", line) * hz


def frequency(text, line):
    return quantity(text, HZ, "a frequency", line)


def parse(text, defs=None):
    out, prog, const, defs = [], None, {}, dict(defs or {})
    for no, raw in enumerate(text.splitlines(), 1):
        s = raw.split("#")[0].split(";")[0].strip()
        if not s:
            continue
        if re.match(r"let\b", s):
            m = re.fullmatch(r"let\s+([A-Za-z_]\w*)\s*=\s*(\S+)", s)
            if not m or m[1] in const:
                raise V3Error("E_SYNTAX_05", "a constant is written once, as 'let NAME = value'", no)
            const[m[1]] = defs.pop(m[1], m[2])
            continue
        s = re.sub(r"[A-Za-z_]\w*", lambda m: const.get(m[0], m[0]), s) if const else s
        if prog is not None:
            if s == ".end":
                out.append(prog)
                prog = None
            else:
                prog["code"].append((no, s))
            continue
        w = s.split()
        opts = dict(x.split("=", 1) for x in w[1:] if "=" in x)
        args = [x for x in w[1:] if "=" not in x]
        st = {"kind": w[0], "args": args, "opts": opts, "line": no}
        if w[0] == "program":
            if not args or args[0] not in ("sm0", "sm1") or not set(args[1:]) <= set(FLAGS):
                raise V3Error("E_SYNTAX_01", f"program needs sm0 or sm1, then any of {', '.join(FLAGS)}", no)
            prog = {**st, "code": []}
        elif w[0] not in KNOWN:
            raise V3Error("E_SYNTAX_01", f"unknown statement '{w[0]}'", no)
        elif len(args) < KNOWN[w[0]]:
            raise V3Error("E_SYNTAX_01", f"'{w[0]}' needs {KNOWN[w[0]]} words after it", no)
        else:
            out.append(st)
    if prog is not None:
        raise V3Error("E_SYNTAX_02", "program without .end", prog["line"])
    if defs:
        raise V3Error("E_SYNTAX_05", f"-D {next(iter(defs))}: the file has no line 'let {next(iter(defs))} = ...'")
    return [x for st in out for x in expand(st)]


def need(st, *keys):
    for k in keys:
        if k not in st["opts"]:
            raise V3Error("E_SYNTAX_03", f"{st['kind']} needs {k}=", st["line"])
    return [st["opts"][k] for k in keys]


def expand(st):
    """Named templates become timers, shifters and edges. Nothing else knows these names."""
    o, ln = st["opts"], st["line"]
    new = lambda kind, args, **opts: {"kind": kind, "args": args, "opts": {k: v for k, v in opts.items() if v is not None}, "line": ln}
    if st["kind"] == "spi_controller":
        rate, sck, cs = need(st, "rate", "sck", "cs")
        width, words = o.get("width", "8"), integer(o.get("words", "1"), ln)
        name = o.get("name", "spi")
        res = [new("timer", [name, "burst"], rate=rate, bits=str(integer(width, ln) * words), clk=sck, sel=cs, mode=o.get("mode", "0"),
                   lead=o.get("lead", "500ns"), hold=o.get("hold", "500ns"), trigger=o.get("trigger", "ready"), tolerance=o.get("tolerance"))]
        if "mosi" in o:
            res.append(new("shift", [name + "_tx", "tx"], pin=o["mosi"], width=width, timer=name, queue=o.get("queue", "1"), order=o.get("order", "msb")))
        if "miso" in o:
            res.append(new("shift", [name + "_rx", "rx"], pin=o["miso"], width=width, timer=name, queue=o.get("rx_queue", o.get("queue", "1")), order=o.get("order", "msb")))
        return res
    if st["kind"] == "uart_tx":                              # the host writes byte*2 + 200 hex: start bit 0, data, stop bit 1
        baud, pin = need(st, "baud", "pin")
        return [new("timer", ["uart_tx", "burst"], rate=baud, bits="10", trigger="ready", tolerance=o.get("tolerance", "2%")),
                new("shift", ["uart_tx_s", "tx"], pin=pin, width="10", timer="uart_tx", queue=o.get("queue", "0"), order="lsb", idle="1")]
    if st["kind"] == "uart_rx":                              # samples start bit, data and stop bit in their centres
        baud, pin = need(st, "baud", "pin")
        return [new("edge", ["uart_start", pin, "fall"]),
                new("timer", ["uart_rx", "burst"], rate=baud, bits="10", trigger="uart_start", tolerance=o.get("tolerance", "2%")),
                new("shift", ["uart_rx_s", "rx"], pin=pin, width="10", timer="uart_rx", queue=o.get("queue", "0"), order="lsb")]
    return [st]
