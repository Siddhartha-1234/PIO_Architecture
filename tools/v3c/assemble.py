# SPDX-License-Identifier: Apache-2.0
"""Text assembler for the two state machines. The encoder is pio_asm.py, the one all chip tests use.

    label:   jmp x-- label [6]       wait 1 pin 0 timed      set pins 3 side 1      ldi y 0x2D80
    .wrap_target / .wrap / .error    mark the loop and the error handler
    [6]                              6 ticks more: the instruction lasts 7
    [400ns]  [2us-1]  [400ns-jump]   the instruction lasts so long, less the ticks of its neighbours
    guard=1  guard=1:consume:20us    waits until row 1 is true, uses its events up, error 7 after 20 us. Also :skip and :fault
    do=up  do=clear,restart:NAME     when the instruction is finished: moves the counter of this machine, starts timer NAME again
"""

import re
from fractions import Fraction

from . import pio_asm as a
from .errors import V3Error
from .parser import SEC, integer

ARGS = {                                                     # what may follow each instruction, for the message
    "jmp": "jmp [condition] label", "wait": "wait 0|1 gpio|pin|irq number [timed], wait bit [timed] or wait change [timed]",
    "in": "in source bits", "out": "out destination bits", "push": "push [noblock] [timed]", "pull": "pull [noblock] [timed]",
    "mov": "mov destination [~|::]source", "irq": "irq [clear|wait] number", "set": "set destination value", "ldi": "ldi destination value",
    "error": "error code", "report": "report code", "crc": "crc start|check", "line": "line rx|tx", "clear_events": "clear_events", "nop": "nop",
}


class Context:
    """What an instruction needs to know about its program."""
    def __init__(self, far=False, side=False, tick=Fraction(1), hz=1, jump=1, tolerance=Fraction(5, 100), pin=None, in_base=0, limit=None,
                 timer=None):
        self.far, self.side, self.tick, self.hz, self.jump, self.tolerance = far, side, tick, hz, jump, tolerance      # tick: in clocks
        self.pin, self.in_base = pin, in_base                # pin(name, line) -> number
        self.limit = limit                                   # limit(ticks, line) -> number of the time limit
        self.timer = timer                                   # timer(name, line) -> number of a timer that can start again
        self.starts, self.times, self.slow = set(), [], []                       # (line, wanted s, real s); lines of taken jumps that cost one clock more


def assemble(lines, ctx, limit):
    """[(line number, text)] -> words, {pc: line}, marks {wrap_target, wrap, error, labels}."""
    labels, items, marks = {}, [], {}
    pc = 0
    for no, s in lines:
        while m := re.match(r"([A-Za-z_]\w*):(?!:)\s*", s):
            if m[1].lower() in labels:
                raise V3Error("E_ASM_02", f"label '{m[1]}' twice", no)
            labels[m[1].lower()] = pc
            s = s[m.end():]
        if not s:
            continue
        if s in (".wrap_target", ".wrap", ".error"):
            if s[1:] in marks:
                raise V3Error("E_ASM_02", f"'{s}' twice", no)
            marks[s[1:]] = (pc - 1, no) if s == ".wrap" else (pc, no)
            continue
        if s[0] == ".":
            raise V3Error("E_ASM_05", f"no mark '{s}'. Known: .wrap_target, .wrap, .error, .end", no)
        items.append((pc, no, s))
        pc += 2 if s.split()[0].lower() == "ldi" else 1
    if not items:
        raise V3Error("E_ASM_03", "the program has no instruction", lines[0][0] if lines else None)
    if pc > limit:
        raise V3Error("E_STORE_01", f"{pc} words with the handler and constants, available {limit}", lines[0][0])
    words, where, ctx.starts = [], {}, {i[0] for i in items}
    for pc, no, s in items:
        try:
            text, parts = s, {}
            while m := re.search(r"\s+(guard|do)=(\S+)$", text):
                if m[1] in parts:
                    raise V3Error("E_GUARD", f"{m[1]}= twice in one instruction", no)
                parts[m[1]], text = (guard if m[1] == "guard" else actions)(m[2], ctx, no), text[:m.start()].strip()
            half = sum(parts.values())
            got = one(text, labels, ctx, no)
            got[0] |= half << 16
        except ValueError as e:
            raise V3Error("E_ASM_01", f"{s}: {e}", no) from None
        for w in got:
            where[len(words)] = no
            words.append(w)
    for name, at in [*labels.items(), *((f".{k}", v[0]) for k, v in marks.items())]:
        if not 0 <= at < len(words):
            raise V3Error("E_ASM_03", f"'{name}' points outside the program", lines[-1][0])
    marks["labels"] = labels
    return words, where, marks


def guard(text, ctx, no):
    """row[:consume][:skip|:fault|:time] -> the upper half of the program word."""
    row, *more = text.split(":")
    row, mode, limit, consume = integer(row, no), None, 0, 0
    if not 1 <= row <= 7:
        raise V3Error("E_GUARD", "use guard=1 through guard=7", no)
    for x in more:
        if x == "consume" and not consume:
            consume = 1
        elif mode is None and x in ("skip", "fault"):
            mode = {"skip": 1, "fault": 3}[x]
        elif mode is None and (m := re.fullmatch(r"(\d+)|(\d+(?:\.\d+)?)(ns|us|ms|s)", x)):
            ticks = Fraction(m[1]) if m[1] else Fraction(m[2]) * SEC[m[3]] * ctx.hz / ctx.tick
            mode, limit = 2, ctx.limit(ticks, no)
        else:
            raise V3Error("E_GUARD", f"guard={text}: after the row come 'consume' and one of 'skip', 'fault' or a time like 20us, separated by ':'", no)
    return row << 12 | (mode or 0) << 10 | limit << 6 | consume << 5


def actions(text, ctx, no):
    """up, down or clear, and restart:TIMER -> the lowest five bits of the upper half."""
    count = start = None
    for x in text.split(","):
        what, _, name = x.partition(":")
        if count is None and x in ("up", "down", "clear"):
            count = {"up": 1, "down": 2, "clear": 3}[x]
        elif start is None and what == "restart" and name:
            start = 1 << 4 | ctx.timer(name, no) << 2
        else:
            raise V3Error("E_GUARD", f"do={text}: possible are one of 'up', 'down', 'clear', and 'restart:TIMER', separated by ','", no)
    return (start or 0) | (count or 0)


def delay(text, ctx, no):
    """The number in the delay field."""
    text = text.replace(" ", "")
    if re.fullmatch(r"\d+", text):
        return int(text)
    m = re.fullmatch(r"(\d+(?:\.\d+)?)(ns|us|ms|s)((?:[-+](?:\d+|jump))*)", text)
    if not m:
        raise V3Error("E_ASM_07", f"[{text}]: a delay is a number of ticks, or a time like [400ns], [2us-1], [400ns-jump]", no)
    want = Fraction(m[1]) * SEC[m[2]]
    exact = want * ctx.hz / ctx.tick
    n = max(1, round(exact))
    if abs(n / exact - 1) > ctx.tolerance:
        raise V3Error("E_TIME_08", f"[{text}]: one tick is {float(ctx.tick / ctx.hz) * 1e9:.4g} ns, the nearest time is "
                                   f"{float(n * ctx.tick / ctx.hz) * 1e9:.5g} ns, outside {float(ctx.tolerance) * 100:g} %", no)
    ctx.times.append((no, want, n * ctx.tick / ctx.hz))
    for sign, what in re.findall(r"([-+])(\d+|jump)", m[3]):
        n += (1 if sign == "+" else -1) * (ctx.jump if what == "jump" else int(what))
    if n < 1:
        raise V3Error("E_TIME_08", f"[{text}]: nothing is left for this instruction ({n} ticks)", no)
    return n - 1


def one(s, labels, ctx, no):
    d, level = 0, None
    if m := re.search(r"\[([^\]]*)\]\s*$", s):
        d, s = delay(m[1], ctx, no), s[:m.start()].strip()
    if m := re.search(r"\bside\s+(\S+)\s*$", s, re.I):
        if m[1] not in ("0", "1"):
            raise V3Error("E_ASM_04", f"side {m[1]}: a side value is 0 or 1", no)
        level, s = int(m[1]), s[:m.start()].strip()
    if m := re.search(r"\b(guard|do)=\S+", s):
        raise V3Error("E_ASM_05", f"{m[0]} belongs to the end of the line, behind the delay and the side value", no)
    if (level is not None) != bool(ctx.side):
        raise V3Error("E_ASM_04", "with side= every instruction needs 'side 0' or 'side 1', without it none may have one", no)
    raw = s.replace(",", " ").split()
    op, args = raw[0].lower() if raw else "", raw[1:]
    if op not in ARGS:
        raise V3Error("E_ASM_05", f"no instruction '{op}'. Known: {', '.join(ARGS)}", no)

    def bad(why):
        return V3Error("E_ASM_05", f"{s}: {why}. Form: {ARGS[op]}", no)

    def flag(word):
        low = [x.lower() for x in args]
        if word in low:
            del args[low.index(word)]
            return True
        return False

    def count(n):
        if len(args) != n:
            raise bad(f"{len(args)} words after '{op}', {n} are needed")

    def key(x, table, what):
        if x.lower() not in table:
            raise bad(f"no {what} '{x}', one of {', '.join(k for k in table if k)}")
        return x.lower()
    most = (15 if ctx.far and op == "jmp" else 31) >> (level is not None)
    if d > most:
        ns = float((most + 1) * ctx.tick / ctx.hz) * 1e9
        raise V3Error("E_ASM_08", f"{s}: this instruction can last at most {most + 1} ticks = {ns:.5g} ns here, {d + 1} are asked. "
                                  "Put a 'nop [...]' behind it, or use a longer tick", no)
    k = {"d": d}
    if op == "jmp":
        if len(args) not in (1, 2):
            count(1)
        cond, dest = ("", args[0]) if len(args) == 1 else (key(args[0], a.JMP_COND, "condition"), args[1])
        if dest.lower() in labels:
            at = labels[dest.lower()]
        elif re.fullmatch(r"\d+|0x[0-9a-fA-F]+", dest):
            at = int(dest, 0)
            if at not in ctx.starts:
                raise V3Error("E_ASM_03", f"jump to {at}: that is outside the program, or the constant of an ldi", no)
        else:
            raise V3Error("E_ASM_05", f"no label '{dest}'", no)
        res = a.jmp(at, cond, far=ctx.far, **k)
        if not d and ctx.jump > 1:
            ctx.slow.append(no)
    elif op == "wait":
        timed = flag("timed")
        if len(args) == 1 and args[0].lower() in ("change", "bit"):
            res = (a.wait_change if args[0].lower() == "change" else a.wait_bit)(timed=timed, **k)
        else:
            count(3)
            src = key(args[1], a.WAIT_SRC, "source")
            if args[0] not in ("0", "1"):
                raise bad("the level is 0 or 1")
            if re.fullmatch(r"\d+", args[2]) or src == "irq":
                n = integer(args[2], no)
            else:
                n = ctx.pin(args[2], no) - (ctx.in_base if src == "pin" else 0)
            if not 0 <= n <= (19 if src == "gpio" else 1 if src == "irq" else 15):
                raise bad(f"{src} {n} does not exist (for 'pin' the number counts from in=)")
            res = a.wait(int(args[0]), src, n, timed=timed, **k)
    elif op in ("in", "out"):
        count(2)
        res = (a.in_ if op == "in" else a.out)(key(args[0], a.IN_SRC if op == "in" else a.OUT_DST, "source" if op == "in" else "destination"),
                                               integer(args[1], no), **k)
    elif op in ("push", "pull"):
        timed, noblock = flag("timed"), flag("noblock")
        count(0)
        res = getattr(a, op)(block=not noblock, timed=timed, **k)
    elif op == "mov":
        count(2)
        how = next((p for p in ("~::", "::", "~") if args[1].startswith(p)), "")
        res = a.mov(key(args[0], a.MOV_DST, "destination"), key(args[1][len(how):], a.MOV_SRC, "source"), how, **k)
    elif op == "irq":
        clear, wait_ = flag("clear"), flag("wait")
        count(1)
        n = integer(args[0], no)
        if n not in (0, 1):
            raise bad("there are only the flags 0 and 1")
        res = a.irq(n, clear=clear, wait_=wait_, **k)
    elif op in ("set", "ldi"):
        count(2)
        table = a.SET_DST if op == "set" else {"x": 0, "y": 1, "isr": 2, "osr": 3}
        res = (a.set_ if op == "set" else a.ldi)(key(args[0], table, "destination"), integer(args[1], no), **k)
    elif op in ("error", "report"):
        count(1)
        res = getattr(a, op)(integer(args[0], no), **k)
    elif op in ("crc", "line"):
        count(1)
        table = {"start": a.crc_start, "check": a.crc_check} if op == "crc" else {"rx": a.line_rx, "tx": a.line_tx}
        res = table[key(args[0], table, "action")](**k)
    else:
        count(0)
        res = a.clear_events(**k) if op == "clear_events" else a.mov("y", "y", **k)
    if level is not None:
        res = a.side(res, level, far=ctx.far and op == "jmp")
    return res if isinstance(res, list) else [res]
