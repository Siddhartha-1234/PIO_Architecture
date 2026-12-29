# SPDX-License-Identifier: Apache-2.0
"""Text assembler for the two state machines. The encoder is test/pio_asm.py, the one all tests use.

    label:   jmp x-- label [6]       wait 1 pin 0 timed      set pins 3 side 1      ldi y 0x2D80
    .wrap_target / .wrap / .error    mark the loop and the error handler
"""

import os
import re
import sys

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "..", "test"))
import pio_asm as a                                          # noqa: E402

from .errors import V3Error                                  # noqa: E402
from .parser import integer                                  # noqa: E402

CRC_OPS = {"start": a.crc_start, "check": a.crc_check}


def assemble(lines, far, side_on, limit):
    """[(line number, text)] -> words, {pc: line}, marks {wrap_target, wrap, error, labels}."""
    labels, items, marks = {}, [], {}
    pc = 0
    for no, s in lines:
        while m := re.match(r"([A-Za-z_]\w*):\s*", s):
            if m[1] in labels:
                raise V3Error("E_ASM_02", f"label '{m[1]}' twice", no)
            labels[m[1]] = pc
            s = s[m.end():]
        if not s:
            continue
        if s in (".wrap_target", ".wrap", ".error"):
            marks[s[1:]] = (pc - 1, no) if s == ".wrap" else (pc, no)
            continue
        items.append((pc, no, s))
        pc += 2 if s.split()[0].lower() == "ldi" else 1
    words, where = [], {}
    for pc, no, s in items:
        try:
            guard = re.search(r"\s+guard=(\S+)$", s)
            if guard:
                row = integer(guard[1], no)
                if not 1 <= row <= 7:
                    raise V3Error("E_GUARD", "use guard=1 through guard=7", no)
                s = s[:guard.start()].strip()
            got = one(s, labels, far, side_on, no)
            if guard:
                got[0] |= row << 28
        except ValueError as e:
            raise V3Error("E_ASM_01", f"{s}: {e}", no) from None
        for w in got:
            where[len(words)] = no
            words.append(w)
    if len(words) > limit:
        raise V3Error("E_STORE_01", f"{len(words)} words with the handler and constants, available {limit}", lines[0][0])
    for name, at in labels.items():
        if at >= len(words):
            raise V3Error("E_ASM_03", f"label '{name}' points behind the last instruction", lines[-1][0])
    marks["labels"] = labels
    return words, where, marks


def one(s, labels, far, side_on, no):
    delay, level = 0, None
    if m := re.search(r"\[(\d+)\]\s*$", s):
        delay, s = int(m[1]), s[:m.start()].strip()
    if m := re.search(r"\bside\s+([01])\s*$", s):
        level, s = int(m[1]), s[:m.start()].strip()
    if (level is not None) != bool(side_on):
        raise V3Error("E_ASM_04", "with side= every instruction needs 'side 0' or 'side 1', without it none may have one", no)
    w = s.replace(",", " ").lower().split()
    timed = "timed" in w
    w = [x for x in w if x != "timed"]
    op, args = w[0], w[1:]
    k = {"d": delay}

    def num(x):
        return integer(x, no)
    if op == "jmp":
        cond, dest = ("", args[0]) if len(args) == 1 else (args[0], args[1])
        orig = {x.lower(): v for x, v in labels.items()}
        if dest not in orig and not re.fullmatch(r"\d+|0x[0-9a-f]+", dest):
            raise V3Error("E_ASM_05", f"no label '{dest}'", no)
        at = orig[dest] if dest in orig else num(dest)
        if cond not in a.JMP_COND:
            raise V3Error("E_ASM_05", f"no condition '{cond}'", no)
        res = a.jmp(at, cond, far=far, **k)
    elif op == "wait" and args[0] == "change":
        res = a.wait_change(timed=timed, **k)
    elif op == "wait" and args[0] == "bit":
        res = a.wait_bit(timed=timed, **k)
    elif op == "wait":
        res = a.wait(num(args[0]), args[1], num(args[2]), timed=timed, **k)
    elif op == "in":
        res = a.in_(args[0], num(args[1]), **k)
    elif op == "out":
        res = a.out(args[0], num(args[1]), **k)
    elif op in ("push", "pull"):
        res = getattr(a, op)(block="noblock" not in args, timed=timed, **k)
    elif op == "mov":
        how = next((p for p in ("~::", "::", "~") if args[1].startswith(p)), "")
        res = a.mov(args[0], args[1][len(how):], how, **k)
    elif op == "irq":
        res = a.irq(num(args[-1]), clear="clear" in args, wait_="wait" in args, **k)
    elif op == "set":
        res = a.set_(args[0], num(args[1]), **k)
    elif op == "ldi":
        res = a.ldi(args[0], num(args[1]), **k)
    elif op in ("error", "report"):
        res = getattr(a, op)(num(args[0]), **k)
    elif op == "crc":
        res = CRC_OPS[args[0]](**k)
    elif op == "line":
        res = {"rx": a.line_rx, "tx": a.line_tx}[args[0]](**k)
    elif op == "clear_events":
        res = a.clear_events(**k)
    elif op == "nop":
        res = a.mov("y", "y", **k)
    else:
        raise V3Error("E_ASM_05", f"no instruction '{op}'", no)
    if level is not None:
        res = a.side(res, level, far=far and op == "jmp")
    return res if isinstance(res, list) else [res]
