# SPDX-License-Identifier: Apache-2.0
"""Tests of the compiler alone (no simulator): python tools/test_v3c.py"""

import glob
import os
import re
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path[:0] = [HERE, os.path.join(HERE, ".."), os.path.join(HERE, "..", "runtime")]
from v3c import pack, verify                                 # noqa: E402
from v3c.__main__ import build                               # noqa: E402
from v3c.allocate import compile_text                        # noqa: E402
from v3c.errors import V3Error                               # noqa: E402

EX = os.path.join(HERE, "..", "examples")
HEAD = "target v3_compact\npin A 8 out\npin B 9 out\npin C 10 out\npin I 15 in\npin D 3 opendrain\n"
SPI = "spi_controller rate=1MHz sck=B cs=C mosi=A miso=I\n"

# text after HEAD -> the error it must give, and a piece of the message
BAD = [
    ("shift s tx pin=I timer=t\ntimer t burst rate=1MHz bits=8", "E_PIN_02", "pin 15 is input-only"),
    ("spi_controller rate=1MHz sck=15 cs=C mosi=A", "E_PIN_02", "pin 15 is input-only, requested as clock"),
    (SPI + "program sm1 out=11\npull\nout pins 1\n.end", "E_ROUTE_04", "TX1 out already used by spi_tx, also requested by SM1"),
    (SPI + "program sm0 out=A\nout pins 1\n.end", "E_PIN_04", "pin 8 already used by data of spi_tx, also requested by SM0"),
    ("spi_controller rate=7MHz sck=B cs=C mosi=A", "E_TIME_03", "7 MHz requested, nearest legal rate 8 MHz"),
    ("program sm0\n" + "nop\n" * 66 + ".end", "E_STORE_01", "66 words with the handler and constants, available 64"),
    ("program sm0 in=I crc=8:0x31:0 crc_pins\ndata: in pins 1\nack: in pins 1\n.end", "E_CRC_02", "ACK would be included"),
    ("route rx0 -> tx1\n" + SPI, "E_ROUTE_06", "nothing fills RX0"),
    ("route rx0 -> tx1\nprogram sm0 in=I\nin pins 1\npush\n.end", "E_ROUTE_06", "nothing takes words from TX1"),
    ("route rx0 -> tx1\nroute rx1 -> tx0", "E_ROUTE_05", "loop"),
    ("route rx0 -> tx0", "E_ROUTE_01", "possible routes"),
    ("timer a burst rate=1MHz bits=8\ntimer b pwm high=1us low=1us\ntimer c single time=1us", "E_ALLOC_01", "all 2 are used (a, b)"),
    ("timer a burst rate=1MHz bits=9\nshift s tx pin=A timer=a width=8", "E_TIME_04", "not a whole number"),
    ("timer a burst rate=1 bits=8", "E_UNIT_01", "needs a unit"),
    ("timer a burst bits=8", "E_SYNTAX_03", "needs rate="),
    ("timer a burst rate=1MHz bits=8 lead=10us", "E_TIME_02", "480 clocks do not fit"),
    ("shift s tx pin=A timer=zz", "E_ROUTE_02", "timer=<name of a timer>"),
    ("timer a burst rate=1MHz bits=8\nshift s tx pin=A timer=a width=17", "E_VALUE_01", "shifts 1 to 16 bits"),
    ("timer a burst rate=1MHz bits=8\nshift s rx pin=I timer=a queue=0\nshift r rx pin=3 timer=a queue=0", "E_ROUTE_04", "RX0 in already used by s"),
    ("deadline period=1.01us", "E_TIME_05", "ppm"),
    ("timer a burst rate=1MHz bits=8\ndeadline period=8us timer=a", "E_TIME_06", "not less than the period"),
    (SPI.replace("1MHz", "6MHz") + "filter I 4", "E_TIME_07", "delays pin 15 by 5 clocks"),
    ("filter A 3", "E_PIN_07", "output-only"),
    ("pin Z 20 in", "E_PIN_01", "no pin 20"),
    ("pin Z 8 out", "E_PIN_06", "twice"),
    ("pin Z 16 out", "E_PIN_02", "input-only"),
    ("pin Z 16", "E_SYNTAX_01", "needs 3 words"),
    ("pin Z 16 sideways", "E_PIN_05", "direction"),
    ("clock 50MHz", "E_TARGET_02", "48 MHz"),
    ("frobnicate 1", "E_SYNTAX_01", "unknown statement"),
    ("program sm0\nnop", "E_SYNTAX_02", ".end"),
    ("program sm0\njmp nowhere\n.end", "E_ASM_05", "no label"),
    ("program sm0\nset x 40\n.end", "E_ASM_01", "does not fit"),
    ("program sm0\nnop side 1\n.end", "E_ASM_04", "side"),
    ("program sm0\n" + "nop\n" * 40 + "e: jmp e\n.end", "E_ASM_01", "far=True"),
    ("program sm0 baud=921600baud in=I\nin pins 1\n.end", "E_TIME_03", "outside 2 %"),
    ("program sm0 speed=3\nnop\n.end", "E_SYNTAX_04", "unknown option"),
    ("edge e I up", "E_VALUE_02", "rise, fall, both"),
    ("route rx0 -> tx1\nspi_controller rate=100kHz sck=B cs=C mosi=A lead=0clk hold=0clk tolerance=5%\n"
     "program sm0 baud=230400baud in=I\nin pins 8\npush\n.end", "E_RATE_01", "cannot be stopped"),
    # instructions that are nearly right
    *[(f"program sm0 in=I\n{ins}\n.end", code, part) for ins, code, part in (
        ("set foo 1", "E_ASM_05", "no destination 'foo'"), ("in pins", "E_ASM_05", "2 are needed"), ("mov x", "E_ASM_05", "2 are needed"),
        ("wait 1 foo 0", "E_ASM_05", "no source 'foo'"), ("wait 2 pin 0", "E_ASM_05", "level is 0 or 1"), ("wait 1 pin 9 9", "E_ASM_05", "3 are needed"),
        ("wait 0 gpio 20", "E_ASM_05", "gpio 20 does not exist"), ("wait 0 pin NIX", "E_PIN_01", "no pin 'NIX'"), ("out zz 1", "E_ASM_05", "'zz'"),
        ("crc x", "E_ASM_05", "start, check"), ("push now", "E_ASM_05", "0 are needed"), ("jmp", "E_ASM_05", "1 are needed"),
        ("jmp maybe 0", "E_ASM_05", "no condition 'maybe'"), ("set x 3 junk", "E_ASM_05", "2 are needed"), ("set x y", "E_VALUE_01", "not a number"),
        ("irq 2", "E_ASM_05", "flags 0 and 1"), ("frob x", "E_ASM_05", "no instruction 'frob'"), (".warp", "E_ASM_05", "no mark"),
        ("in pins 17", "E_ASM_01", "1..16"), ("l: jmp l\nm:", "E_ASM_03", "outside"), ("a: nop\nA: nop", "E_ASM_02", "twice"),
        ("jmp 5", "E_ASM_03", "outside"), ("jmp ldi_\nldi_: ldi x 5\njmp 2", "E_ASM_03", "constant"),
        ("nop [32]", "E_ASM_08", "at most 32 ticks"), ("nop [x]", "E_ASM_07", "a time like"), ("nop [2us]", "E_ASM_08", "longer tick"),
        ("nop [30ns]", "E_TIME_08", "one tick is 20.83 ns"), ("nop [100ns-9]", "E_TIME_08", "nothing is left"),
        ("wait bit timed", "E_SYNTAX_03", "timeout="), ("crc start", "E_SYNTAX_03", "no crc="), ("", "E_ASM_03", "no instruction"))],
    # settings of a program
    *[(f"program sm0 {opts}\nnop\n.end", code, part) for opts, code, part in (
        ("tick=1us clkdiv=3", "E_SYNTAX_04", "only one"), ("tick=30ns", "E_TIME_03", "off"), ("tick=2ms", "E_TIME_02", "65535"),
        ("clkdiv=0", "E_TIME_02", "1 to 65535"), ("ticks=8", "E_SYNTAX_03", "baud="), ("nrzi", "E_SYNTAX_03", "line=PIN"),
        ("bit_rate=1MHz", "E_SYNTAX_03", "line=PIN"), ("line=I sample=70%", "E_SYNTAX_03", "bit_rate="), ("line=I bit_rate=30MHz", "E_TIME_03", "clocks"),
        ("line=I stuff=foo", "E_VALUE_02", "stuff"), ("line=I bit_rate=1MHz sample=100%", "E_VALUE_01", "sample point"),
        ("line=I stuff=hdlc", "E_TARGET_03", "HDLC"), ("line=I line_tx=I", "E_PIN_02", "line_tx"), ("side_dirs", "E_SYNTAX_03", "side="),
        ("autopull=17", "E_VALUE_01", "1 to 16"), ("crc=8", "E_SYNTAX_03", "crc=width"), ("crc=20:1:0", "E_SYNTAX_03", "1 to 16"),
        ("watch=A", "E_PIN_07", "output-only"), ("wiggle", "E_SYNTAX_01", "any of"), ("timeout=9s", "E_TIME_02", "do not fit"))],
    ("pin J 4 in\nprogram sm0 out=J\nout pins 1\n.end", "E_PIN_03", "declared as an input"),
    ("pin T 11 out\nprogram sm0 out=T\nout pins 2\n.end\nprogram sm1 set=12\nset pins 1\n.end", "E_PIN_04", "pin 12 already used by SM0"),
    ("program sm0 out=A\nnop\n.end\nprogram sm1 set=A\nset pins 1\n.end", "E_PIN_04", "pin 8 already used by SM0"),
    ("pin T 11 out twice", "E_SYNTAX_01", "shared"), ("let A = 1\nlet A = 2", "E_SYNTAX_05", "once"), ("let 5", "E_SYNTAX_05", "NAME"),
]


def words(body, opts="", chip="v31_eth60", defs=None, head=""):
    im = compile_text(f"{HEAD}{head}program sm0 {opts}\n{body}\n.end", chip, defs)
    return im.programs[0], dict(im.settings[0]), im


def options():
    """What is new for the 60 MHz chip: times, constants, another target, the timer fraction, the line unit."""
    at = lambda text, chip: words(f"set x 1 [{text}]", chip=chip)[0][0] >> 8 & 31
    assert (at("400ns", "v3_compact"), at("400ns", "v31_eth60"), at("6", "v31_eth60")) == (18, 23, 6)       # 19 and 24 clocks; 6 ticks more
    assert (at("400ns-jump", "v3_compact"), at("400ns-jump", "v31_eth60"), at("400ns+2-jump-1", "v31_eth60")) == (17, 21, 22)
    assert words("nop [6us]", "tick=1us")[0][0] >> 8 & 31 == 5 and words("nop [2us-jump]", "tick=1us")[0][0] >> 8 & 31 == 0
    assert "warning" in " ".join(words("l: jmp l")[2].report) and "warning" not in " ".join(words("l: jmp l [1]")[2].report)
    assert "warning" not in " ".join(words("l: jmp l", chip="v3_compact")[2].report)
    assert words("set x N", defs={"N": "7"}, head="let N = 3\n")[0] == [0xE027] and words("set x N", head="let N = 3\n")[0] == [0xE023]
    try:
        words("nop", defs={"M": "7"})
        raise AssertionError("unknown -D accepted")
    except V3Error as e:
        assert e.code == "E_SYNTAX_05"
    for rate, half, part in (("1MHz", 30, 0), ("4MHz", 7, 32768), ("921600baud", 32, 36181), ("30MHz", 1, 0)):
        im = compile_text(HEAD + f"timer t burst rate={rate} bits=8", "v31_eth60")
        assert (im.regs[0x101], im.regs.get(0x109, 0)) == (half, part), rate
    _, st, _ = words("wait bit side 0", "line=D line_tx=A bit_rate=125kHz sample=75% stuff=hdlc nrzi check resync fall_only diff jmp_line watch=D,I "
                     "side=B side_dirs timeout=1ms tick=1us")
    assert (st[8], st[9], st[10], st[11], st[7], st[0]) == (1 << 3 | 1 << 8, 480, 360, 3 | 0x7 << 5 | 3 << 8 | 3 << 10 | 9 << 12, 1000, 60)
    assert st[5] >> 9 & 1 and st[15] >> 5 & 3 == 3


def loading():
    """The whole load sequence against the healthy chip of --dry-run, for every example and both clocks."""
    import contextlib
    import io
    import loader
    import run_image
    for path in sorted(glob.glob(os.path.join(EX, "*.v3"))):
        for chip in ("shared60",) if re.search("shared60|v32", path) else ("v31_eth60", "shared60") if "sideset" not in path else ("v21", "v31_eth60"):
            img = build(path, chip)
            with contextlib.redirect_stdout(io.StringIO()):
                loader.run_sync(loader.bring_up(img), run_image.DryChip(img))


def fuzz(rounds):
    """Damaged examples: the compiler may accept them or refuse them, but it never crashes, and what it accepts passes the second checker."""
    import random
    r = random.Random(1)
    texts = [open(p, encoding="utf-8").read().splitlines() for p in sorted(glob.glob(os.path.join(EX, "*.v3")))]
    pool = sorted({w for t in texts for s in t for w in s.split("#")[0].split()} | {"", "0", "-1", "99999", "=", "x=", "[", "]", "[1us", ":", "0x", "1/0", "%", "~", "::"})
    refused = 0
    for _ in range(rounds):
        t = list(r.choice(texts))
        for _ in range(r.randrange(1, 4)):
            code = [i for i, s in enumerate(t) if s.split("#")[0].strip()]
            i = r.choice(code)
            w = t[i].split("#")[0].split()
            k = r.randrange(len(w))
            what = r.randrange(6)
            if what == 0:
                w[k] = r.choice(pool)
            elif what == 1:
                del w[k]
            elif what == 2:
                w.insert(k, r.choice(pool))
            elif what == 3 and "=" in w[k]:
                w[k] = w[k].split("=")[0] + "=" + r.choice(pool)
            elif what == 4:
                c = r.randrange(len(w[k]))
                w[k] = w[k][:c] + r.choice("0123456789=-:.,[]xusk%") + w[k][c + 1:]
            else:
                w = r.choice(t).split("#")[0].split()
            t[i] = " ".join(w)
        text = "\n".join(t)
        try:
            img = pack.pack(compile_text(text), text, "fuzz")
        except V3Error:
            refused += 1
            continue
        except Exception as e:
            raise AssertionError(f"{type(e).__name__}: {e} for this text:\n{text}") from e
        assert not verify.problems(img), f"{verify.problems(img)} for this text:\n{text}"
    print(f"{rounds} damaged descriptions: {refused} refused, no crash")


def main():
    n = 0
    for text, code, part in BAD:
        try:
            compile_text(HEAD + text)
        except V3Error as e:
            assert e.code == code and part in e.text, f"{text!r}\n  wanted {code} '{part}'\n  got    {e}"
            n += 1
            continue
        raise AssertionError(f"accepted: {text!r}")
    print(f"{n} wrong descriptions refused with the right message")

    for path in sorted(glob.glob(os.path.join(EX, "*.v3"))):
        a, b = build(path), build(path)
        assert a == b and pack.intact(a) and not verify.problems(a), path
        broken = {**a, "run_mask": a["run_mask"] ^ 1}
        assert not pack.intact(broken)
    print("examples: the same bytes every time, digest notices a change")

    img = build(os.path.join(EX, "spi_a5.v3"), "v3_compact")
    want = {0: 1, **{0x100 + i: v for i, v in enumerate((1, 24, 16, 9, 10, 24, 24, 1, 0))}, **{0x200 + i: v for i, v in enumerate((1, 8, 8, 0, 1, 0))},
            **{0x210 + i: v for i, v in enumerate((2, 8, 15, 0, 1, 0))}}
    assert dict(img["v3"]) == want, "build A must give exactly the words printed in the plan"
    img = build(os.path.join(EX, "uart_to_spi.v3"))
    d = verify.decode(img)
    assert d["route"] == "rx0->tx1" and d["shifters"][0]["role"] == "tx" and sorted(d["outputs"]) == [8, 9, 10]
    # the plan's own six words, as text
    text = HEAD + "program sm0 baud=115200baud in=I\nwait 0 pin 0\nset x 7 [10]\nl: in pins 1\njmp x-- l [6]\nin null 8\npush\n.end"
    im = compile_text(text)
    assert im.programs[0] == [0x2020, 0xEA27, 0x4001, 0x0642, 0x4068, 0x8020]
    assert dict(im.settings[0])[1] == 0x3C00 and dict(im.settings[0])[2] == 0x0701 and dict(im.settings[0])[3] == 0x0005 and dict(im.settings[0])[0] == 52
    # the independent reader notices damage
    options()
    loading()
    fuzz(int(os.environ.get("FUZZ", 3000)))
    seen = 0
    good = build(os.path.join(EX, "spi_a5.v3"), "v3_compact")
    for addr, bad in ((0, 0), (0x101, 0), (0x102, 7), (0x103, 8), (0x104, 15), (0x202, 16), (0x201, 0), (0x203, 1), (1, 3), (0x210, 1)):
        regs = [[a, bad if a == addr else v] for a, v in good["v3"]] + ([[1, bad]] if addr == 1 else [])
        seen += bool(verify.problems({**good, "v3": regs}))
    assert seen == 10, seen
    print("compiler tests passed")


def shared():
    """What only the shared60 chip has: guards on every word and the fraction of the clock divider."""
    sample = os.path.join(EX, "shared60_guard.v3")
    img = build(sample)
    assert pack.hexfile(img["programs"]["0"]).splitlines()[1] == "1000E001"
    with open(sample) as f:
        guarded = f.read()
    for wrong in ("guard=0", "guard=2", "guard=8"):
        try:
            compile_text(guarded.replace("guard=1", wrong))
        except V3Error as e:
            assert "E_GUARD" in str(e), e
        else:
            raise AssertionError(wrong)
    im = compile_text(HEAD + "program sm0 baud=115200baud in=I\n in pins 1\n.end", "shared60")       # 60 MHz / (8 x 115200) = 65.104167 clocks
    assert dict(im.settings[0])[0] == 65 and im.regs[0x1000] == round(0.104167 * 65536 - 0.02), im.regs
    im = compile_text(HEAD + "program sm0 tick=1us in=I\n in pins 1\n.end", "shared60")
    assert dict(im.settings[0])[0] == 60 and 0x1000 not in im.regs, "a whole number of clocks needs no fraction"


if __name__ == "__main__":
    main()
    shared()
    print("shared guard and fraction checks passed")
