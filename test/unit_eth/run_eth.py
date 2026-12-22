#!/usr/bin/env python3
# Tests of src/eth10.v at 60 MHz against an own model of the 802.3 bit stream (FCS from zlib.crc32).
# The transmitter is decoded and the receiver is fed here, in ps. The two directions are never connected to each other.
import os, random, subprocess, sys, tempfile, zlib
HERE = os.path.dirname(os.path.abspath(__file__)); SRC = os.environ.get("ETH_SRC", os.path.join(HERE, "../../src"))
TMP = tempfile.mkdtemp(); T = 16666            # clock of the bench in ps
fails = []; QUICK = "quick" in sys.argv       # quick: stop at the first failure; full: whole jitter sweep; rate: host rate

def build(lt):
    exe = f"{TMP}/sim{lt}"
    subprocess.check_call(["iverilog", "-g2012", f"-Ptb_eth.LT={lt}", "-s", "tb_eth", "-o", exe, HERE + "/tb_eth.v", SRC + "/eth10.v"])
    return exe

def sim(exe, tx=(), edges=(), run=1000, **kw):
    d = tempfile.mkdtemp(dir=TMP)
    open(d + "/tx.txt", "w").write("".join(f"{w:04x} {n}\n" for w, n in tx))
    with open(d + "/edges.txt", "w") as f:
        t = 0
        for e, v in edges:
            f.write(f"{int(e) - t} {v}\n"); t = int(e)
    o = subprocess.run(["vvp", exe, f"+dir={d}", f"+run={run}"] + [f"+{k}={v}" for k, v in kw.items()], capture_output=True, text=True).stdout
    if "FAIL" in o: fails.append(o.strip())
    rx = [l.split() for l in open(d + "/rx.txt")]
    return open(d + "/line.txt").read(), rx

def check(name, ok, info=""):
    if QUICK and not ok: print("FAIL " + name); os._exit(1)
    print(("ok   " if ok else "FAIL ") + name, info, flush=True)
    if not ok: fails.append(name)

fcs = lambda b: zlib.crc32(b).to_bytes(4, "little")
def payload(n, seed): return random.Random(seed).randbytes(n)
def host(b, first=0, gap=0):                   # length word, then words, low byte first; the unused byte is rubbish
    p = b + (b"\xEE" if len(b) & 1 else b"")
    return [(len(b), first)] + [(p[i] | p[i + 1] << 8, gap) for i in range(0, len(p), 2)]
def bits(b): return [(x >> i) & 1 for x in b for i in range(8)]

# ---- decode the transmitter: runs of equal levels, no reference to the RTL's state
def runs(line):
    out, i = [], 0
    while i < len(line):
        j = i
        while j < len(line) and line[j] == line[i]: j += 1
        out.append((line[i], j - i, i)); i = j
    return out
def frames(line, invert=False):
    res, i = [], 0
    while True:
        while i < len(line) and line[i] == "0": i += 1
        if i >= len(line): return res
        j = i
        while j < len(line) and line[j] != "0": j += 1
        seg = line[i:j]
        if "3" in seg: raise ValueError("both outputs high")
        half = seg.replace("1", "H").replace("2", "L")
        got = []; k = 0
        while k + 6 <= len(half) and half[k:k + 6] in ("HHHLLL", "LLLHHH"):
            got.append((1 if half[k:k + 6] == "LLLHHH" else 0) ^ invert); k += 6
        res.append((i, got, half[k:])); i = j
def unframe(got):
    if got[:64] != [1, 0] * 31 + [1, 1] or len(got) % 8: return None
    g = got[64:]; return bytes(sum(g[i + k] << k for k in range(8)) for i in range(0, len(g), 8))
def good(got, b):
    f = unframe(got); return f == b.ljust(60, b"\0") + fcs(b.ljust(60, b"\0"))

# ---- feed the receiver
def wave(b, t0, bit=100000.0, jit=0, seed=1, idle=0, polarity=1, pre=7):
    r = random.Random(seed); lv = idle; e = []; t = t0
    def go(at, v):
        nonlocal lv
        if v != lv: e.append((at + r.uniform(-jit, jit), v)); lv = v
    for x in bits(b"\x55" * pre + b"\xD5" + b):
        x ^= 1 - polarity
        go(t, 1 - x); go(t + bit / 2, x); t += bit
    go(t, 1); go(t + 300000, 0)
    return e, t
def rxframes(rx):
    out, w = [], []; n_end = sum(1 for r in rx if r[0] == "E")
    ws = [int(r[1], 16) for r in rx if r[0] == "W"]
    return ws, n_end
def parse(ws, lens):                           # lens: bytes with FCS that the host expects of each frame
    out = []; i = 0
    for n in lens:
        k = (n + 1) // 2; d = b"".join(x.to_bytes(2, "little") for x in ws[i:i + k])
        out.append((d[:n], ws[i + k] if i + k < len(ws) else None)); i += k + 1
    return out, ws[i:]

exe = build(20); quick = build(12)

# 1 transmit: lengths, back to back, gap
ls = [1, 2, 59, 60, 61, 64, 101, 1513, 1514]; fr = [payload(n, n) for n in ls]
line, _ = sim(exe, sum((host(b) for b in fr), []), run=sum((max(n, 60) + 40) * 48 for n in ls) + 3000)
f = frames(line)
check("tx lengths " + str(ls), len(f) == len(ls) and all(good(g[1], b) for g, b in zip(f, fr)))
check("tx end of frame high 300 ns", all(set(g[2]) == {"H"} and len(g[2]) >= 18 for g in f), [len(g[2]) for g in f][:4])
gaps = [f[i + 1][0] - (f[i][0] + 6 * len(f[i][1])) for i in range(len(f) - 1)]
check("tx gap at least 576 clocks", min(gaps) >= 576, (min(gaps), max(gaps)))
check("tx inverted decode is refused", not any(good(g[1], b) for g, b in zip(frames(line, True), fr)))

# 2 underrun, then a good frame
a, b = payload(300, 5), payload(80, 6); h = host(a, 0, 0); h[60] = (h[60][0], 3000)
line, rx = sim(exe, h + host(b), run=60000); f = frames(line)
u = f[0][1][64:]; ub = bytes(sum(u[i + k] << k for k in range(8)) for i in range(0, len(u), 8))
check("tx underrun: bad FCS sent, flagged, next frame good", len(f) == 2 and ub[:-4] == a[:len(ub) - 4] and fcs(ub[:-4]) != ub[-4:] and good(f[1][1], b)
      and any(r[0] == "X" for r in rx) and int(rx[-1][1], 16) & 0x1000, f"cut after {len(ub) - 4} bytes")
# 3 impossible length, abort, kick
line, rx = sim(exe, [(2000, 0)] + host(b), run=9000); check("tx impossible length stops", not frames(line) and int(rx[-1][1], 16) & 0x0800)
line, rx = sim(exe, host(a) + [(x, y + (12000 if i == 0 else 0)) for i, (x, y) in enumerate(host(b))], run=40000, ab=3000)
f = frames(line); check("tx abort: silent at once, later frames", line[3002] == "0" and line[3300] == "0", f"{len(f)} bursts")
line, rx = sim(exe, host(b), run=9000, mode="b", kk=2500); f = frames(line)
check("tx kick mode", len(f) == 1 and good(f[0][1], b) and 2500 <= f[0][0] < 2510, f[0][0] if f else None)
# 4 link pulses (real period)
line, _ = sim(exe, run=2200000); r = [x for x in runs(line) if x[0] != "0"]
check("tx link pulses", len(r) == 2 and all(x[:2] == ("1", 6) for x in r) and 8 < (r[1][2] - r[0][2]) * T / 1e9 < 24, f"{(r[1][2] - r[0][2]) * T / 1e9:.1f} ms" if len(r) > 1 else r)

# 5 receive
def rxrun(frs, gap=9.6e6, pol=1, spoil=None, idle=0, start=2e6, ex=exe, **kw):
    e = []; t = start; bit = kw.pop("bit", 1e5); jit = kw.pop("jit", 0)
    for i, d in enumerate(frs):
        w, t = wave(d, t, bit=bit, jit=jit, seed=i + 7, idle=idle if i == 0 else 0, polarity=pol); e += w; t += gap
    return sim(ex, edges=e, run=int(t / T) + 200, **kw)
def rxgood(frs, **kw):
    _, rx = rxrun(frs, **kw); ws, n = rxframes(rx); p, rest = parse(ws, [len(x) for x in frs])
    return n == len(frs) and not rest and all(d == x and s == 0x8000 | len(x) for (d, s), x in zip(p, frs))
full = lambda n, s: (lambda q: q + fcs(q))(payload(n, s))
fr = [full(n, n + 50) for n in (60, 61, 1514, 1513, 60, 99, 60)]
check("rx lengths, gap 9.6 us", rxgood(fr))
check("rx gap 4.7 us", rxgood(fr, gap=4.7e6))
check("rx idle level high before the first frame", rxgood(fr[:2], idle=1))
check("rx inverted pin without the invert bit gets nothing", rxframes(rxrun(fr[:2], pol=0)[1])[0] == [])
check("rx inverted pin with the invert bit", rxgood(fr[:2], pol=0, mode="7", idle=1))
for ppm in (-1000, -200, -100, 100, 200, 1000):
    check(f"rx {ppm} ppm", rxgood([full(1514, 9), full(61, 8)], bit=1e5 * (1 - ppm * 1e-6)))
lim = {}
for j in ((2, 4, 6, 7, 8, 9, 10, 12, 15) if "full" in sys.argv else (8,)):
    lim[j] = sum(rxgood([full(1514, 90 + s)], jit=j * 1000, bit=1e5 * (1 + 1e-4), start=2e6 + 3331 * s) for s in range(4))
print("     rx 1518 bytes, every edge moved at random by up to +-N ns, good of 4:", lim)
check("rx jitter +-8 ns on every edge", all(lim[j] == 4 for j in lim if j <= 8))
x = bytearray(fr[0]); x[20] ^= 4
def stat(frs, **kw):
    ws, n = rxframes(rxrun(frs, **kw)[1]); p, rest = parse(ws, [len(y) for y in frs]); return [s for _, s in p], rest
s, rest = stat([bytes(x), fr[1]]); check("rx FCS error, then good", s == [0x2000 | 64, 0x8000 | 65] and not rest, [hex(q) for q in s])
s, rest = stat([full(30, 3), fr[1]]); check("rx runt, then good", s == [0x1000 | 34, 0x8000 | 65], [hex(q) for q in s])
s, rest = stat([full(1600, 3), fr[1]]); check("rx too long, then good", s == [0x1000 | 1604, 0x8000 | 65], [hex(q) for q in s])
# overflow: the host stops for a while in the first of three frames
_, rx = rxrun([full(200, 1), full(61, 2)], sa=3000, sb=9000); ws, n = rxframes(rx)
i = [k for k, w in enumerate(ws) if w & 0x4000 and w & 0x7ff == 204]; tail = lambda w: b"".join(x.to_bytes(2, "little") for x in w)[:65]
check("rx overflow flagged, next frame good", n == 2 and len(i) == 1 and ws[-1] == 0x8000 | 65 and tail(ws[-34:-1]) == full(61, 2) and i[0] == len(ws) - 35, [hex(ws[k]) for k in i])
_, rx = rxrun([full(200, 1), full(61, 2), full(61, 3)], sa=3000, sb=14000); ws, n = rxframes(rx)
check("rx frame missed while the queue was full, flagged", n == 2 and ws[-35] == 0x4800 | 204 and ws[-1] == 0x8000 | 65 and tail(ws[-34:-1]) == full(61, 3), [hex(w) for w in (ws[-35], ws[-1])])
trap = b"\x11" * 200 + b"\x55\x55\x55\xD5" * 20 + b"\x22" * 300; trap += fcs(trap)
_, rx = rxrun([full(200, 1), trap, full(61, 3)], sa=3000, sb=18000); ws, n = rxframes(rx)
check("rx 55 D5 inside a missed frame starts nothing", n == 2 and ws[-35] == 0x4800 | 204 and ws[-1] == 0x8000 | 65 and tail(ws[-34:-1]) == full(61, 3), [n, len(ws)])
check("rx 55 D5 inside a good frame", rxgood([trap, full(61, 3)]))
# link: pulses 100 ns, time limits scaled (period 4096 clocks)
P = 4096 * T; e = []
for i in range(5): e += [(1e6 + i * P, 1), (1e6 + i * P + 1e5, 0)]
_, rx = sim(quick, edges=e, run=4096 * 14); l = [r for r in rx if r[0][0] == "L"]
check("rx link good after 2 pulses, lost 5-6 periods after the last", [r[0] for r in l] == ["L1", "L0"] and 5 <= (int(l[1][1]) * T - e[-1][0]) / P <= 6.1, l)
_, rx = sim(quick, edges=[(1e6 + i * P, (i + 1) & 1) for i in range(12)], run=4096 * 14); check("rx single edges are no link pulses", not [r for r in rx if r[0][0] == "L"])
# 6 both directions at once, and a host that needs 1.0 word time per word
fr = [full(1514, 40), full(777, 41)]; tf = [payload(1514, 42), payload(333, 43)]
e = []; t = 2e6
for i, d in enumerate(fr): w, t = wave(d, t); e += w; t += 9.6e6
line, rx = sim(exe, sum((host(b) for b in tf), []), e, run=int(t / T) + 200, rgap=90); ws, n = rxframes(rx); p, _ = parse(ws, [len(q) for q in fr]); f = frames(line)
check("both directions at once", [d for d, _ in p] == fr and all(s >> 15 for _, s in p) and len(f) == 2 and all(good(g[1], b) for g, b in zip(f, tf)))
# 7 host rate: full-size frames without a pause. Host model in tb_eth.v (calculated times, not the real spi_host)
fr = [full(1514, 60), full(1514, 61)]; tf = [payload(1514, 62), payload(1514, 63)]
def rate(n, g, both, off):
    e = []; t = 2e6 + off * T
    if both & 1:
        for i, d in enumerate(fr): w, t = wave(d, t); e += w; t += 9.6e6
    line, rx = sim(exe, sum((host(b) for b in tf), []) if both & 2 else [], e, run=155000, bn=n, bg=g); ws, k = rxframes(rx); p, _ = parse(ws, [len(q) for q in fr]); f = frames(line)
    return (not both & 1 or [d for d, _ in p] == fr) and (not both & 2 or len(f) == 2 and all(good(q[1], b) for q, b in zip(f, tf)))
if "rate" in sys.argv:
    for g in (4,):
        print("     host rate, both ways, gap %d SCK, words per transaction: good of 2 phases" % g, {n: sum(rate(n, g, 3, o) for o in (0, 390)) for n in (8, 10, 11, 12)}, flush=True)
print("FAILED: " + str(fails) if fails else "ALL PASS"); sys.exit(bool(fails))
