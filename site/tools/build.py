# SPDX-License-Identifier: Apache-2.0
"""Turns the layout and the recordings into the data files of the page.

    python3 build.py map RUN PDK                   data/map.js: every cell and every register of the finished layout
    python3 build.py rec RUN WORK NAME             data/NAME.js: one recording made by record.sh

A recording holds, for each clock: which registers of the netlist changed, and from the Verilog the running instruction and the work registers.
Both simulations must show the same pins in every clock, or nothing is written.
"""

import base64
import json
import os
import re
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
REPO, DATA = os.path.join(HERE, "..", ".."), os.path.join(HERE, "..", "data")
sys.path[:0] = [os.path.join(REPO, "tools")]
import layout_map as lm                                      # noqa: E402
from v3c.__main__ import build                               # noqa: E402

NAMES = list(lm.BLOCKS)
SITE, ROW = 0.48, 3.78                                       # um, the grid of the cells
PINS = {**{n: ("io", n) for n in range(8)}, **{n: ("uo_out", n - 8) for n in range(8, 15)}, **{n: ("ui_in", n - 12) for n in range(15, 20)}}


def varints(numbers):
    out = bytearray()
    for n in numbers:
        assert n >= 0
        while n > 127:
            out.append(n & 127 | 128)
            n >>= 7
        out.append(n)
    return base64.b64encode(bytes(out)).decode()


def save(name, var, value):
    os.makedirs(DATA, exist_ok=True)
    path = os.path.join(DATA, name + ".js")
    with open(path, "w", encoding="utf-8", newline="\n") as f:
        f.write(f"{var}={json.dumps(value, separators=(',', ':'), ensure_ascii=False)};\n")
    print(f"{path}: {os.path.getsize(path) // 1024} KB")


def registers(cells, block, place):
    """The flip-flops in rows, then the four SRAMs. This order is the numbering in all recordings."""
    ff = sorted((n for n, (k, _) in cells.items() if "dfrb" in k), key=lambda n: (place[n][1], place[n][0]))
    return ff, sorted((n for n, (k, _) in cells.items() if k.startswith("RM_")), key=lambda n: place[n][0])


def make_map(run, pdk):
    (width, height), place, cells = lm.read(run)
    block, size = lm.assign(cells), lm.sizes(pdk)

    def box(n):
        x, y, turn = place[n]
        w, h = size[cells[n][0]][::-1 if turn in ("E", "W", "FE", "FW") else 1]
        return x, height - y - h, w, h
    by = {}
    for n, b in block.items():
        if not cells[n][0].startswith("RM_"):
            x, y, w, h = box(n)
            by.setdefault(b, []).append((round(y / ROW * 16), round(x / SITE), round(w / SITE)))
    rows = sorted({y for v in by.values() for y, _, _ in v})
    packed = {}
    for b, v in by.items():
        out, last, lx = [], 0, 0
        for y, x, w in sorted(v):
            r = rows.index(y)
            lx = 0 if r != last else lx
            out += [r - last, x - lx, w]
            last, lx = r, x
        packed[b] = varints(out)
    ff, ram = registers(cells, block, place)
    regs = [(round(box(n)[0] / SITE), rows.index(round(box(n)[1] / ROW * 16)), round(box(n)[2] / SITE), NAMES.index(block.get(n, "host"))) for n in ff]
    shapes = {b: [0, 0] for b in NAMES}
    for n, b in block.items():
        _, _, w, h = box(n)
        shapes[b][0] += w * h
        shapes[b][1] += 1
    save("map", "window.MAP", dict(size=[width, height], site=SITE, row=ROW, rows=[y / 16 for y in rows], cells=packed, regs=varints([v for r in regs for v in r]),
         n=len(ff), ram=[[round(v, 1) for v in box(n)] for n in ram],
         blocks={b: dict(color=lm.BLOCKS[b][0], text=lm.BLOCKS[b][1], at=lm.BLOCKS[b][2:], area=round(shapes[b][0]), cells=shapes[b][1]) for b in NAMES}))


def vcd(path):
    """Yields ('var', id, full name) for each signal, then ('t', time) and ('v', id, value)."""
    scope = []
    with open(path) as f:
        for line in f:
            if line.startswith("$scope"):
                scope.append(line.split()[2])
            elif line.startswith("$upscope"):
                scope.pop()
            elif line.startswith("$var"):
                p = line.split()
                name = "".join(p[4:-1])                      # 'pc [5:0]' or '\u_mem.valid[62]'
                yield "var", p[3], ".".join(scope) + "." + name.lstrip("\\")
            elif line.startswith("$enddefinitions"):
                break
        for line in f:
            c = line[0]
            if c == "#":
                yield "t", int(line[1:]), None
            elif c in "01xz":
                yield "v", line[1:].strip(), line[0]
            elif c == "b":
                v, i = line[1:].split()
                yield "v", i, v


def clocks(path, want):
    """Values of the wanted signals (name without [n:0] -> key) at the end of each clock, and the time of its rising edge."""
    ids, now, tclk, t, high, out, times = {}, {}, None, 0, "x", [], []
    for kind, a, b in vcd(path):
        if kind == "var":
            n = re.sub(r"\[\d+:0\]$", "", b)
            if n == "tb.clk":
                tclk = a
            if n in want:
                ids.setdefault(a, []).append(want[n])
        elif kind == "t":
            t = a
        elif a == tclk:
            if b == "1" and high == "0":
                out.append(dict(now))                        # everything before this edge
                times.append(t)
            high = b
        elif a in ids:
            for k in ids[a]:
                now[k] = b
    return out[1:], times[:-1]                               # clock i begins at times[i], its values are out[i]


def number(v):
    return int(v, 2) if v and not set(v) - {"0", "1"} else 0


def changes(values):
    out = []
    for i, v in enumerate(values):
        if not out or out[-1][1] != v:
            out.append([i, v])
    return out


def pin(c, n):
    g = lambda s: number(c.get(s)) >> (PINS[n][1]) & 1       # noqa: E731
    if n > 7:
        return g(PINS[n][0])
    return g("uio_out") if g("uio_oe") else g("uio_in")


def recording(run, work, name):
    from recordings import RECORDINGS
    spec = RECORDINGS[name]
    _, place, cells = lm.read(run)
    ff, ram = registers(cells, None, place)
    top = "tb.user_project."
    nets = {top + cells[n][1]["Q"]: k for k, n in enumerate(ff)}
    ports = {f"tb.{p}": p for p in ("ui_in", "uio_in", "uo_out", "uio_out", "uio_oe")}
    men = {top + cells[n][1][p]: (len(ff) + k, p) for k, n in enumerate(ram) for p in ("A_MEN", "A_REN")}
    gl, tg = clocks(f"{work}/{name}_gl/test/rec.vcd", {**nets, **ports, **men})
    sig = {f"{top}g_sm[{s}].u_sm.{r}": (s, r) for s in (0, 1) for r in ("pc", "x", "y", "isr", "osr", "waiting", "g_wait", "halted", "en", "delay_cnt")}
    rtl, tr = clocks(f"{work}/{name}_rtl/test/rec.vcd", {**sig, **ports})
    n = min(len(gl), len(rtl))
    assert abs(len(gl) - len(rtl)) < 3 and tg[0] == tr[0], (len(gl), len(rtl), tg[0], tr[0])
    for i in range(1, n):
        a, b = [[number(c[i].get(p)) for p in ("uo_out", "uio_out", "uio_oe", "ui_in", "uio_in")] for c in (gl, rtl)]
        assert a == b, f"clock {i}: pins of the netlist {a}, of the Verilog {b}"
    print(f"{name}: {n} clocks, the pins are equal in every clock")
    missing = len([k for k in range(len(ff)) if k not in gl[0]])
    print(f"registers without a recorded signal: {missing} of {len(ff)}")
    flash, total = [], 0
    for i in range(1, n):
        on = [k for k in range(len(ff)) if gl[i].get(k) != gl[i - 1].get(k)]
        on += [len(ff) + k for k in range(len(ram)) if gl[i].get((len(ff) + k, "A_MEN")) == "1" == gl[i].get((len(ff) + k, "A_REN"))]
        total += len(on)
        last = 0
        flash.append(len(on))
        for k in on:
            flash.append(k - last)
            last = k
    img = build(os.path.join(REPO, "examples", name + ".v3"), "shared60")
    sms = {}
    for s in (0, 1):
        if str(s) not in img["programs"]:
            continue
        g = lambda c, r: number(c.get((s, r)))               # noqa: E731
        sms[s] = dict(pc=changes([g(c, "pc") for c in rtl[1:n]]), wait=changes([int(bool(g(c, "waiting") or g(c, "g_wait"))) for c in rtl[1:n]]),
                      **{r: changes([g(c, r) for c in rtl[1:n]]) for r in ("x", "y", "isr", "osr")},
                      lines=[img["source_map"].get(f"sm{s}:{p}") for p in range(len(img["programs"][str(s)]))], words=img["programs"][str(s)])
    lanes = [dict(name=l, pin=p, wave=changes([pin(c, p) for c in rtl[1:n]])) for l, p in spec["lanes"]]
    ns = 1000 / 60
    marks = spec["marks"]({l["name"]: l["wave"] for l in lanes}, n - 1) if "marks" in spec else []
    out = dict(name=name, title=spec["title"], text=spec["text"], clocks=n - 1, ns=ns, lanes=lanes, marks=marks, sm=sms, flash=varints(flash),
               per_clock=round(total / (n - 1), 1), source=open(os.path.join(REPO, "examples", name + ".v3"), encoding="utf-8").read(),
               result=json.load(open(f"{work}/{name}_gl/test/result.json"))["result"], sha=img["sha256"][:16], start=spec["start"], speed=spec["speed"], span=spec["span"])
    if "board" in spec:
        b = json.load(open(os.path.join(HERE, "board.json")))[name]
        zero = spec["board"]({l["name"]: l["wave"] for l in lanes})
        out["board"] = dict(day=b["day"], lanes=[dict(name=k, wave=[[round(zero + t * 60, 1), v] for t, v in w], end=round(zero + b["length"] * 60)) for k, w in b["lanes"].items()])
        for k, w in b["lanes"].items():
            mine = [c - zero for c, v in next(l["wave"] for l in lanes if l["name"] == k) if c > zero]
            off = [t * 60 - m for (t, _), m in zip(w[1:], mine)]
            print(f"board, {k}: {len(off)} edges, {min(off) / 60 * 1000:.0f} to {max(off) / 60 * 1000:.0f} ns from the simulation")
    save(name, f"(window.REC=window.REC||{{}}).{name}", out)
    print(f"{total / (n - 1):.0f} registers change in a clock, on average")


if __name__ == "__main__":
    sys.path[:0] = [HERE]
    make_map(*sys.argv[2:4]) if sys.argv[1] == "map" else recording(*sys.argv[2:5])
