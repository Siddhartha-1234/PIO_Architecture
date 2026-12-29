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
                if (constant or img["target"] != "shared60" or not 1 <= row <= 7 or
                        extension & 0xfff or not dict(img["v3"]).get(0x620 + row)):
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
