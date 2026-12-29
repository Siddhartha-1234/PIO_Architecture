# SPDX-License-Identifier: Apache-2.0
"""Tests of the compiler alone (no simulator): python tools/test_v3c.py"""

import glob
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path[:0] = [HERE, os.path.join(HERE, "..", "runtime")]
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
]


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

    img = build(os.path.join(EX, "spi_a5.v3"))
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
    seen = 0
    good = build(os.path.join(EX, "spi_a5.v3"))
    for addr, bad in ((0, 0), (0x101, 0), (0x102, 7), (0x103, 8), (0x104, 15), (0x202, 16), (0x201, 0), (0x203, 1), (1, 3), (0x210, 1)):
        regs = [[a, bad if a == addr else v] for a, v in good["v3"]] + ([[1, bad]] if addr == 1 else [])
        seen += bool(verify.problems({**good, "v3": regs}))
    assert seen == 10, seen
    print("compiler tests passed")


if __name__ == "__main__":
    main()

if __name__ == "__main__":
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
    print("shared guard checks passed")
