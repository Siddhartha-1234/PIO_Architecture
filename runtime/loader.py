# SPDX-License-Identifier: Apache-2.0
"""Loads a compiled image into the chip: probe, quiesce, load, configure, prepare, start, finish, recover.

Nothing here knows how the bytes travel. Every procedure is a generator that yields one SPI transaction (a list of bytes, one
CS_n assertion) and gets the answer back. run_sync() drives it with a function, for the ESP32 bridge; run_async() with a
coroutine, for the simulation. No transaction is longer than 64 bytes: the ESP32's raw command has that limit.
"""

import json
import os
import zlib

HERE = os.path.dirname(os.path.abspath(__file__))
ABI = json.load(open(os.path.join(HERE, "..", "spec", "abi.yaml"), encoding="utf-8"))
C, CTL, ST = ABI["commands"], ABI["control"], ABI["status"]
BURST = 31                                                   # words in one 0D / 0E transaction


class LoadError(Exception):
    """step: probe, quiesce, load, configure, prepare, start or finish. evidence: what the chip said before anything was cleared."""

    def __init__(self, step, text, evidence=None):
        self.step, self.evidence = step, evidence or {}
        super().__init__(f"{step}: {text}")


def run_sync(gen, xfer):
    try:
        frame = next(gen)
        while True:
            frame = gen.send(xfer(frame))
    except StopIteration as e:
        return e.value


async def run_async(gen, xfer):
    try:
        frame = next(gen)
        while True:
            frame = gen.send(await xfer(frame))
    except StopIteration as e:
        return e.value


# ---------------------------------------------------------------- single accesses
def hi_lo(v):
    return [v >> 8 & 255, v & 255]


def read_v3(addr):
    a = yield [C["v3_read"], *hi_lo(addr), 0, 0]
    return a[3] << 8 | a[4]


def write_v3(addr, value):
    yield [C["v3_write"], *hi_lo(addr), *hi_lo(value)]


def capability(i):
    a = yield [C["capability"], i, 0, 0]
    return a[2] << 8 | a[3]


def control(op, step):
    """Send a control command and read its result. Raises on anything but ok and "waits for the end"."""
    yield [C["control"], CTL[op]]
    r = yield from read_v3(ST["result"])
    if r not in (0, 7):
        at = yield from read_v3(ST["fault_address"])
        name = next((x["name"] for x in ABI["registers"] if x["addr"] == at), "?")
        raise LoadError(step, f"{op} refused: {ABI['results'][r] if r < len(ABI['results']) else r} at {at:04X} ({name})")
    return r


def snapshot(v3=True):
    """What the chip knows about itself. Reads only, nothing is cleared or popped."""
    s = {}
    a = yield [C["status"], 0]
    s["status"] = a[1]
    for sm in (0, 1):
        a = yield [C["error"], sm, 0, 0]
        s[f"error{sm}"] = a[2] << 8 | a[3]
        a = yield [C["read_registers"], sm] + [0] * 20
        s[f"registers{sm}"] = [a[i] << 8 | a[i + 1] for i in range(2, 22, 2)]
    if v3:
        for k in ("state", "result", "fault_address", "events", "moves_lo", "moves_hi", "missed", "dropped", "debug_sm0", "debug_sm1"):
            s[k] = yield from read_v3(ST[k])
    return s


# ---------------------------------------------------------------- the seven steps
def probe(img):
    a = yield [C["version"], 0]
    if a[1] not in (0x20, 0x21, 0x30, 0x31, 0x32) or a[1] < img["version"]:           # every version runs the images of the older ones
        raise LoadError("probe", f"the chip answers version {a[1]:02X}, the image is for {img['version']:02X}. Nothing was written")
    if img["version"] >= 0x30:
        want = {"abi": int(img["abi"].replace(".", ""), 10) // 10 << 8, "profile": img["profile"], "khz": img["clock_hz"] // 1000,
                "map_revision": ABI["map_revision"]}
        for name, v in want.items():
            got = yield from capability(ABI["capability"].index(name))
            newer = name in ("abi", "map_revision") and got > v and (name != "abi" or got >> 8 == v >> 8)
            if got != v and not newer:
                raise LoadError("probe", f"{name} is {got:04X}, the image needs {v:04X}. Nothing was written")
    if img.get("target") == "shared60":
        flags = yield from capability(0x11)
        wide = yield from capability(0x14)
        if flags != 0x0EE5 or wide != 64:
            raise LoadError("probe", f"Expected shared TX and 64 wide words, got {flags:04X} and {wide}. Nothing was written")
    return a[1]


def quiesce(version):
    """Keep the evidence of the last run, then stop and clean everything."""
    s = yield from snapshot(version >= 0x30)
    yield [C["run"], 0]
    yield [C["reset"], 0xE3]
    return s


def load(img):
    if version_v3(img):
        yield from control("clear", "load")
    for sm, words in img["programs"].items():
        bank = 0x80 if sm == "1" else 0x40
        wide = any(word > 0xffff for word in words)
        if wide and img.get("target") != "shared60":
            raise LoadError("load", "guarded programs require the shared60 target")
        width = 4 if wide else 2
        burst = 62 // width                                  # leave two bytes for opcode and address
        wr, rd = (C["load_wide"], C["read_wide"]) if wide else (C["fast_load"], C["read_program"])
        for at in range(0, len(words), burst):
            part = words[at:at + burst]
            for attempt in (1, 2):
                yield [wr, bank | at] + [b for w in part for b in w.to_bytes(width, "big")]
                a = yield [rd, bank | at] + [0] * (width * len(part))
                got = [int.from_bytes(a[i:i+width], "big") for i in range(2, 2 + width * len(part), width)]
                if got == part:
                    break
            else:
                pc = next(i for i, (x, y) in enumerate(zip(got, part)) if x != y)
                raise LoadError("load", f"sm{sm} address {at + pc}: wrote {part[pc]:04X}, reads {got[pc]:04X}, twice")


def version_v3(img):
    return bool(img["v3"])


def configure(img):
    for sm, settings in img["settings"].items():
        for sel, v in settings:                              # no read-back in the chip: these stay unverified
            yield [C["setting"], int(sm), sel, *hi_lo(v)]
    if not version_v3(img):
        return
    for a, v in img["v3"]:
        yield from write_v3(a, v)
        r = yield from read_v3(ST["result"])
        if r:
            raise LoadError("configure", f"{a:04X} = {v:04X} refused: {ABI['results'][r]}")
    for a, v in img["v3"]:
        got = yield from read_v3(a)
        if got != v:
            raise LoadError("configure", f"{a:04X}: wrote {v:04X}, reads {got:04X}")
    yield from control("commit", "configure")


def prepare(img, preload):
    """preload: {queue: words} for transmit queues that belong to the host."""
    if version_v3(img):
        s = yield from read_v3(ST["state"])
        if s & 3 != 1:
            raise LoadError("prepare", f"not committed (state {s:04X})")
        yield [C["clear_events"], 0xFF, 0xFF]
    for q, words in (preload or {}).items():
        if f"TX{q} in" in img["owners"]:
            raise LoadError("prepare", f"TX{q} belongs to {img['owners'][f'TX{q} in']}, the host cannot fill it")
        taken = yield from push(q, words)
        if taken != len(words):
            raise LoadError("prepare", f"TX{q} took only {taken} of {len(words)} words")


def start(img, programs_first=False):
    """programs_first: the programs already run when the units start. Without it they come one command later, over USB some milliseconds:
    too late for a program that has to see the beginning of the packet."""
    if programs_first:
        yield [C["run"], img["run_mask"]]
    if version_v3(img):
        yield from control("arm", "start")
        s = yield from read_v3(ST["state"])
        if s & 3 != 3:
            raise LoadError("start", f"not armed (state {s:04X})")
    if img["run_mask"] and not programs_first:
        yield [C["run"], img["run_mask"]]


def packet_result():
    """After a packet: what the chip says about it. Read it before finish()."""
    unit = yield from read_v3(ABI["packet_status"]["unit"])
    flags = yield from read_v3(ABI["packet_status"]["flags"])
    bits = yield from read_v3(ABI["packet_status"]["bits"])
    hi = yield from read_v3(ABI["packet_status"]["crc_hi"])
    lo = yield from read_v3(ABI["packet_status"]["crc_lo"])
    return dict(sent=flags & 3 == 3 and not unit & 0x300, busy=bool(unit & 0x200), ran_dry=bool(unit & 0x100), bits=bits, crc_state=hi << 16 | lo)


def monitor_result():
    """What the frame monitor has seen: ok only after a whole frame with the right CRC."""
    flags = yield from read_v3(ABI["packet_status"]["flags"])
    bits = yield from read_v3(ABI["packet_status"]["bits"])
    return dict(ok=flags & 6 == 2, synced=bool(flags & 1), done=bool(flags & 2), wrong=bool(flags & 4), bits=bits)


def manchester_result():
    """The last frame of the Manchester unit, or the running one."""
    v = yield from read_v3(ABI["packet_status"]["unit"])
    return dict(bits=v & 255, wrong=bool(v & 0x100), busy=bool(v & 0x200), listening=bool(v & 0x400))


def ethernet_frame(words):
    """One frame as ethernet_receive.v3 puts it into the queue: the bytes, two in a word, then the number of bits. good: the CRC-32 at the end is right."""
    bits = words[-1] if words else 0
    data = b"".join(w.to_bytes(2, "little") for w in words[:-1])[:bits // 8]
    good = bits >= 40 and bits % 8 == 0 and len(words) == (bits + 15) // 16 + 1 and zlib.crc32(data[:-4]) == int.from_bytes(data[-4:], "little")
    return dict(good=good, bits=bits, data=data)


def again(img, preload, tries=100, programs_first=False):
    """The next packet with the same settings: each arm sends one. Programs stand still in between and then go on where they were."""
    yield from control("disarm", "finish")
    for _ in range(tries):
        s = yield from read_v3(ST["state"])
        if not s & 3:
            break
    else:
        raise LoadError("finish", "the last packet did not end")
    if img["run_mask"]:
        yield [C["run"], 0]
    yield from control("commit", "configure")
    yield from prepare(img, preload)
    yield from start(img, programs_first)


def finish(img, tries=100):
    """Wait until the last burst has ended, then disarm and stop. The caller has stopped the source and drained the queues."""
    if version_v3(img):
        yield from control("disarm", "finish")
        for _ in range(tries):
            s = yield from read_v3(ST["state"])
            if not s & 3:
                break
        else:
            ev = yield from abort(img)
            raise LoadError("finish", "the last burst did not end, aborted. The output is incomplete", ev)
    s = yield from snapshot(version_v3(img))
    yield [C["run"], 0]
    return s


def abort(img):
    s = yield from snapshot(version_v3(img))
    yield [C["run"], 0]
    if version_v3(img):
        yield [C["control"], CTL["abort"]]
    return s


# ---------------------------------------------------------------- data, only for queue ends that belong to the host
def push(q, words):
    """Returns how many words were taken: the accepted ones are always the first ones. Never sent twice."""
    n = 0
    for at in range(0, len(words), BURST):
        part = words[at:at + BURST]
        a = yield [C["fast_push"], q] + [b for w in part for b in hi_lo(w)]
        ok = sum(1 for i in range(len(part)) if a[3 + 2 * i])
        n += ok
        if ok < len(part):
            break
    return n


def read(q, most=20):
    """The words of a receive queue. The fast read pops exactly the words it announces."""
    a = yield [C["fast_read"], q] + [0] * (3 * min(most, 20))
    words = []
    for i in range(2, len(a) - 2, 3):
        if a[i] & (0x08 if q else 0x02):                     # no "break" at an empty one: a word that arrives later in this
            words.append(a[i + 1] << 8 | a[i + 2])           # transaction is announced, and popped, too
    return words


def bring_up(img, preload=None):
    """Steps 1 to 6. Returns the evidence of the previous run."""
    v = yield from probe(img)
    old = yield from quiesce(v)
    yield from load(img)
    yield from configure(img)
    yield from prepare(img, preload)
    yield from start(img)
    return old
