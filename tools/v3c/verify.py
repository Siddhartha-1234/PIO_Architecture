# SPDX-License-Identifier: Apache-2.0
"""A second reader of the image. It knows the bit layouts from docs/v3.md and shares no code with the compiler.

It rebuilds what the image means and checks the rules the chip will check, so a compiler mistake shows before a chip sees it.
"""


def decode(img):
    r = {a: v for a, v in img["v3"]}

    def g(a, d=0):
        return r.get(a, d)
    d = dict(enabled=g(0) == 1, route={0: None, 1: "rx0->tx1", 2: "rx1->tx0"}.get(g(1), "both"), timers=[], shifters=[], outputs=[])
    for t in (0x100, 0x110):
        mode = ("off", "burst", "single", "pwm", "stamp")[g(t)] if g(t) < 5 else "bad"
        d["timers"].append(dict(mode=mode, half=g(t + 1), toggles=g(t + 2), clk=g(t + 3, 31), sel=g(t + 4, 31), lead=g(t + 5), hold=g(t + 6),
                                trigger=g(t + 7), cpol=g(t + 8) & 1, cpha=g(t + 8) >> 1 & 1, sel_high=g(t + 8) >> 2 & 1))
        if mode != "off":
            d["outputs"] += [p for p in (g(t + 3, 31), g(t + 4, 31)) if p != 31]
    for s in (0x200, 0x210):
        role = ("off", "tx", "rx", "bad")[g(s)]
        d["shifters"].append(dict(role=role, width=g(s + 1), pin=g(s + 2, 31), clock=g(s + 3), queue=g(s + 4), lsb=g(s + 5) & 1,
                                  open_drain=g(s + 5) >> 1 & 1, idle=g(s + 5) >> 2 & 1, lanes=1 << g(s + 6)))
        if role == "tx":
            d["outputs"].append(g(s + 2, 31))
    d["packet"], k = None, g(0x0D05)                         # docs/shared.md: the packet sender and its CRC
    if k or g(0x1002) >> 2 & 3 == 3:
        d["packet"] = dict(on=(g(0x0D00) & 3, k >> 15, g(0x1002)) == (3, 1, 13), lsb=g(0x0D00) >> 4 & 1, queue=g(0x0D00) >> 10 & 1,
                           other=g(0x0D00) & 0x3BE4, half=g(0x0D01), word=g(0x0D02), pin=g(0x0D03), pair=k >> 14 & 1, pin_n=k >> 8 & 31,
                           prefix=k >> 5 & 7, width=(k & 31) + 1, words=g(0x0D06), bits=g(0x1005),
                           poly=g(0x1007) << 16 | g(0x1006), start=g(0x1009) << 16 | g(0x1008))
        d["outputs"] += [g(0x0D03)] + [k >> 8 & 31] * (k >> 14 & 1)
    d["counters"] = [dict(up=g(a) & 63, down=g(a) >> 8 & 63, start=g(a + 1), end=g(a + 2)) for a in (0x900, 0x908) if a in r]
    m = g(0x0D00)                                            # docs/v31.md: the other units. Bits 9 of 0D00 and 12 of 0F00 wait for a sequencer
    d["manchester"] = None if d["packet"] or not m else dict(
        on=m & 1, send=m >> 1 & 1, hears=not m >> 1 & 1 or m >> 2 & 1, waits=m >> 9 & 1, tx=m >> 10 & 1, rx=m >> 11 & 1, half=g(0x0D01), pin=g(0x0D03) & 31,
        input=g(0x0D03) >> 5)
    if d["manchester"] and m & 2:
        d["outputs"].append(g(0x0D03) & 31)
    m = g(0x1002)
    d["monitor"] = None if d["packet"] or not m else dict(
        on=m & 1, sync=m >> 1 & 1, source=m >> 2 & 3, data=m >> 5 & 15, clock=m >> 9 & 15, spare=m >> 13, mask=g(0x1004), length=g(0x1005))
    m = g(0x0F00)
    d["stream"] = None if not m else dict(on=m & 1, sm=m >> 1 & 1, receive=m >> 2 & 1, queue=m >> 3 & 1, crc=m >> 5 & 3, waits=m >> 12)
    if d["stream"]:
        line = dict(map(tuple, img["settings"].get(str(d["stream"]["sm"]), []))).get(11, 0)
        d["outputs"] += [line & 31] + [(line & 31) + 1] * (line >> 10 & 1)
    m = g(0x0800)
    d["compare"] = None if not m else dict(numbers=m & 1, how=m >> 2 & 3, count=m >> 4 & 15, rearm=m >> 8, on=g(0x0402) >> 1 & 1)
    d["replay"] = [q for q in (0, 1) if g(0x0C0B) >> q & 1]
    d["packing"] = {way: g(0x0C00 + way - 1) for way in (1, 2) if g(0x0C00 + way - 1)}
    return d


def units(d, img):
    """Rules for the units that only the shared60 chip has."""
    p, m, f, s, c = [], d["manchester"], d["monitor"], d["stream"], d["compare"]
    if (m or f or s or c or d["replay"] or d["packing"] or any(x["lanes"] > 1 for x in d["shifters"])) and img["target"] != "shared60":
        p.append("a unit that only shared60 has")
    if m and (not m["on"] or m["waits"] or m["half"] < (8 if m["hears"] else 3) or m["input"] > 12):
        p.append("the Manchester unit has impossible values")
    if f and (not f["on"] or f["spare"] or not f["length"] or f["sync"] and not f["mask"] or f["source"] == 2 and (f["data"] == f["clock"] or max(f["data"], f["clock"]) > 12)):
        p.append("the frame monitor has impossible values")
    if f and f["source"] < 2 and str(f["source"]) not in img["settings"]:
        p.append("the frame monitor listens to a state machine that does nothing")
    if s:
        st = dict(map(tuple, img["settings"].get(str(s["sm"]), [])))
        if not s["on"] or s["waits"] or s["receive"] or s["crc"] not in (0, 3) or st.get(9, 0) < 2 or st.get(10, 0) >= st.get(9, 0) or s["crc"] and not st.get(12):
            p.append("the line stream has impossible values")
    if c and (not c["on"] or not c["numbers"] or c["rearm"] and c["how"] > 1):
        p.append("the match with numbers has impossible values")
    fills = {1: 1, 2: 0}                                     # the route fills this transmit queue
    ways = {None: 0, "rx0->tx1": 1, "rx1->tx0": 2}.get(d["route"], 0)
    if any(way != ways or v & 3 not in (1, 2) or v & 8 or v >> 4 and v & 3 != 1 for way, v in d["packing"].items()):
        p.append("packing without a route, or in an impossible form")
    if fills.get(ways) in d["replay"]:
        p.append("replay of a queue that the route fills")
    for x in d["shifters"]:
        if x["lanes"] > 1 and (x["role"] != "rx" or x["width"] % x["lanes"] or x["pin"] + x["lanes"] - 1 not in range(x["lanes"] - 1, 8) and
                               x["pin"] not in range(15, 21 - x["lanes"])):
            p.append("a parallel receiver with impossible pins or width")
    takes = [x["queue"] for x in d["shifters"] if x["role"] == "tx"] + [x["queue"] for x in (d["packet"], s) if x] + [m["tx"] for _ in "1" if m and m["send"]]
    gives = [x["queue"] for x in d["shifters"] if x["role"] == "rx"] + [m["rx"] for _ in "1" if m and m["hears"]]
    if len(set(takes)) != len(takes) or len(set(gives)) != len(gives):
        p.append("two units on one queue")
    return p


def problems(img):
    d, p = decode(img), []
    if img["v3"] and not d["enabled"]:
        p.append("the enable word is missing")
    if d["route"] == "both":
        p.append("routes in both directions")
    if len(set(d["outputs"])) != len(d["outputs"]):
        p.append(f"one pin has two owners: {sorted(d['outputs'])}")
    if any(not 0 <= x <= 14 for x in d["outputs"]):
        p.append(f"a pin that cannot be an output: {sorted(d['outputs'])}")
    for i, t in enumerate(d["timers"]):
        if t["mode"] == "bad" or (t["mode"] in ("burst", "single", "pwm") and not t["half"]) or \
                (t["mode"] == "burst" and (t["toggles"] % 2 or not t["toggles"])):
            p.append(f"timer {i} has impossible values")
    for i, s in enumerate(d["shifters"]):
        if s["role"] != "off" and (not 1 <= s["width"] <= 16 or s["clock"] > 2 or
                                   (s["clock"] < 2 and d["timers"][s["clock"]]["mode"] != "burst")):
            p.append(f"shifter {i} has impossible values")
    a, b = d["shifters"]
    if a["role"] != "off" and (a["role"], a["queue"]) == (b["role"], b["queue"]):
        p.append("both shifters on one queue")
    q = d["packet"]
    if q:
        if not q["on"] or not q["lsb"] or q["other"] or q["half"] < 3 or q["word"] != 15 or q["prefix"] > 4 or not q["bits"] or \
                not 1 <= q["words"] <= (q["bits"] + 15) // 16:
            p.append("the packet sender has impossible values")
        if (q["poly"] | q["start"]) & (1 << 32 - q["width"]) - 1:
            p.append("polynomial or start value of the packet are longer than its CRC")
        if ("tx", q["queue"]) in [(s["role"], s["queue"]) for s in d["shifters"]]:
            p.append("packet and shifter on one queue")
    p += units(d, img)
    if any(c["start"] == c["end"] or not (c["up"] or c["down"]) for c in d["counters"]):
        p.append("a counter that never moves")
    if (q or d["counters"]) and img["target"] != "shared60":
        p.append("this chip has no packet sender and no counters")
    for sm, words in img["programs"].items():
        st, n = {k: v for k, v in img["settings"][sm]}, len(words)
        if not 0 < n <= 64:
            p.append(f"sm{sm}: {n} words")
        if not st[3] >> 8 & 63 <= st[3] & 63 < n or st[4] >= n or (st[5] >> 3 & 1 and st[6] >= n):
            p.append(f"sm{sm}: wrap, start or error address outside the program")
        far, constant = st[5] & 1, False
        for pc, w in enumerate(words):
            extension, w = w >> 16, w & 0xffff
            if extension:
                row = extension >> 12
                table = dict(img["v3"])
                limited, use = extension >> 10 & 3 == 2, extension >> 5 & 1
                wanted = table.get(0x610 + row, 0) & table.get(0x620 + row, 0)
                kept = sum(1 << i for i in range(8) if table.get(0x600 + i, 0) >> 6 & 1)
                again = extension >> 4 & 1
                if (extension >> 2 & 3 and not again) or (again and (extension >> 3 & 1 or d["timers"][extension >> 2 & 1]["mode"] not in ("single", "pwm"))):
                    p.append(f"sm{sm}: a timer that cannot be started again at {pc}")
                if not row and not constant and img["target"] == "shared60" and not extension & 0xffe0:
                    extension = 0                            # only actions, no guard
                if extension and (constant or img["target"] != "shared60" or not 1 <= row <= 7 or not table.get(0x620 + row) or
                        (extension >> 6 & 15 and not limited) or (limited and not table.get(0x630 + (extension >> 6 & 15))) or
                        (use and not wanted & kept)):
                    p.append(f"sm{sm}: invalid guard at {pc}")
            if constant:
                constant = False
                continue
            constant = w >> 13 == 6 and w >> 5 & 7 == 7
            at = w & 31 | (w >> 12 & 1) << 5 if far else w & 31
            if w >> 13 == 0 and at >= n:
                p.append(f"sm{sm}: the jump at {pc} goes to {at}, outside the program")
        if img["settings"][sm][-1][0] != 4:
            p.append(f"sm{sm}: the start address must be written last")
    return p
