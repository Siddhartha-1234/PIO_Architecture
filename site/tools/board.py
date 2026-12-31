# SPDX-License-Identifier: Apache-2.0
"""Takes the measured signals of three board runs out of our FPGA project into board.json: python3 board.py PROTO_LAB

Each signal is a list [microseconds, level], from the first edge that also exists in the simulation. PROTO_LAB is the folder of the test cards; the Ethernet
recording is in docs/waveforms of this repository.
"""

import json
import os
import re
import sys

HERE = os.path.dirname(os.path.abspath(__file__))


def card(lab, n):
    j = json.load(open(os.path.join(lab, "dashboard", "saved_60mhz", f"board_Bench_1_{n}.json"), encoding="utf-8"))
    out = {}
    for name, parts in j["capture"]["lanes"].items():
        t, wave = 0, []
        for level, us in parts:
            wave.append([round(t, 4), level])
            t += us
        out[name.split(" ")[0]] = wave
    return out, j["time"][:10], j["capture"]["period"]


def cut(wave, zero, end):
    """The part from zero to end, times from zero."""
    first = [v for t, v in wave if t <= zero][-1]
    return [[0, first]] + [[round(t - zero, 4), v] for t, v in wave if zero < t < end]


def main(lab):
    out = {}
    w, day, step = card(lab, 24)
    start = next(t for t, v in w["SDA"] if v == 0 and t > 0)
    scl = [t for t, v in w["SCL"] if v == 1 and t > start]
    low = [t for t, v in w["SCL"] if v == 0 and t > start]
    out["i2c"] = dict(day=day, step=step, align="first rise of SCL after START", lanes={k: cut(w[k], scl[0], low[9]) for k in ("SDA", "SCL")}, length=low[9] - scl[0])
    w, day, step = card(lab, 13)
    up = [t for t, v in w["DIN"] if v == 1]
    out["ws2812"] = dict(day=day, step=step, align="first rise", lanes={"DIN": cut(w["DIN"], up[0], up[24])}, length=up[24] - up[0])
    d = json.loads(re.search(r"const D = (\{.*?\});?\n", open(os.path.join(HERE, "../../docs/waveforms/board_ethernet.html"), encoding="utf-8").read(), re.S)[1])
    us, lanes = d["period_ns"] / 1000, {}
    zero = next(i for i, s in enumerate(d["samples"]) if s >> 4 & 3)
    for name, bit in (("TXP", 4), ("TXN", 5)):
        wave = []
        for i, s in enumerate(d["samples"][zero:]):
            if not wave or wave[-1][1] != s >> bit & 1:
                wave.append([round(i * us, 4), s >> bit & 1])
        lanes[name] = wave
    out["ethernet"] = dict(day="2026-12-31", step=us, align="first edge", lanes=lanes, length=58.5)
    json.dump(out, open(os.path.join(HERE, "board.json"), "w"), separators=(",", ":"))
    print({k: (v["day"], v["length"], {n: len(w) for n, w in v["lanes"].items()}) for k, v in out.items()})


main(sys.argv[1])
