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
                                  open_drain=g(s + 5) >> 1 & 1, idle=g(s + 5) >> 2 & 1))
        if role == "tx":
            d["outputs"].append(g(s + 2, 31))
    d["packet"], k = None, g(0x0D05)                         # docs/shared.md: the packet sender and its CRC
    if g(0x0D00) or k or g(0x1002):
        d["packet"] = dict(on=(g(0x0D00) & 3, k >> 15, g(0x1002)) == (3, 1, 13), lsb=g(0x0D00) >> 4 & 1, queue=g(0x0D00) >> 10 & 1,
                           other=g(0x0D00) & 0x3BE4, half=g(0x0D01), word=g(0x0D02), pin=g(0x0D03), pair=k >> 14 & 1, pin_n=k >> 8 & 31,
                           prefix=k >> 5 & 7, width=(k & 31) + 1, words=g(0x0D06), bits=g(0x1005),
                           poly=g(0x1007) << 16 | g(0x1006), start=g(0x1009) << 16 | g(0x1008))
        d["outputs"] += [g(0x0D03)] + [k >> 8 & 31] * (k >> 14 & 1)
    d["counters"] = [dict(up=g(a) & 63, down=g(a) >> 8 & 63, start=g(a + 1), end=g(a + 2)) for a in (0x900, 0x908) if a in r]
    return d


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
                if (constant or img["target"] != "shared60" or not 1 <= row <= 7 or extension & 0x1f or not table.get(0x620 + row) or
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
