# SPDX-License-Identifier: Apache-2.0
"""Colours every cell of a finished layout by the block it belongs to.

    python3 tools/layout_map.py runs/wokwi $PDK_ROOT/$PDK -o docs/layout_map

Writes PREFIX.png (needs Pillow) and PREFIX.json {size, blocks: {name: [area um2, cells, [x, y, w, h, ...]]}}, in um from the upper left corner.

How a cell gets its block: synthesis removed the borders between the modules, but the registers kept their full names (`u_v3.u_route.pend`), so these
are certain. A gate belongs to the block that most of its outputs lead to, step by step back from the registers. So the border between two blocks that share
logic is an estimate, the registers and the SRAMs are not. Fill, tap and antenna cells are left out.
"""

import argparse
import collections
import glob
import json
import re

# block, colour, text, where the text goes (part of the width and height)
BLOCKS = {
    "sm0": ("#2f6fde", "State machine 0", .71, .30), "sm1": ("#1aa6a6", "State machine 1", .90, .40), "line": ("#7a4fd0", "Line units", .875, .055),
    "queues": ("#c9b037", "Queues", .92, .75), "memory": ("#5c677d", "Program memory: four SRAMs", .50, .95), "guards": ("#e03177", "Guards", .38, .42),
    "packet": ("#d9480f", "Packet sender, CRC", .055, .30), "timers": ("#2b9348", "Timers", .055, .72), "shifters": ("#74c365", "Shifters", .495, .20),
    "tables": ("#00b4d8", "Logic tables", .20, .115), "events": ("#ff6b9d", "Edge channels", .20, .27), "route": ("#8d6e4a", "Route", .155, .61),
    "counters": ("#ff9f1c", "Counters", .205, .80), "compare": ("#8a1c4a", "Compare", .50, .585), "stream": ("#b36ae2", "Line stream", .485, .40),
    "pins": ("#111111", "Pins, filters", .24, .045), "host": ("#a3aab5", "SPI host, settings", .58, .76),
}
RULES = [(r"g_sm\[\d\]\.u_sm\.pins_in", "pins"), (r"g_sm\[\d\]\.u_sm\.u_line", "line"), (r"g_sm\[0\]\.u_sm", "sm0"), (r"g_sm\[1\]\.u_sm", "sm1"), (r"g_sm\[\d\]\.u_[tr]xq", "queues"),
         (r"u_v3\.(g_mc|u_frame_crc)", "packet"), (r"u_v3\.(u_route|moves)", "route"), (r"u_v3\.g_ln", "stream"), (r"u_v3\.(g_tim|t\w*|count$|u_dl|ddl)", "timers"),
         (r"u_v3\.g_shf", "shifters"), (r"u_v3\.g_guard", "guards"), (r"u_v3\.g_cnt", "counters"), (r"u_v3\.u_cmp", "compare"), (r"u_v3\.(u_lut|lut)", "tables"),
         (r"u_mem|imem_|rb_", "memory"), (r"u_v3\.(edges|u_ev|ev$)", "events"), (r"clknet|net\d|_\d", None), (r"u_pins|flt_len|raw_in", "pins"), (r"", "host")]
OUTPUTS = {"Q", "Q_N", "X", "Y", "GCLK", "L_HI", "L_LO", "Z"}
BARE = r"^(net\d+|_\d+_)$"


def clean(name):
    return name.strip().replace("\\", "").replace(" ", "")


def read(run):
    nl, text = (open(glob.glob(f"{run}/final/{p}")[0]).read() for p in ("nl/*.nl.v", "def/*.def"))
    size = [int(v) / 1000 for v in re.search(r"DIEAREA \( 0 0 \) \( (\d+) (\d+) \)", text).groups()]
    part = text[text.index("\nCOMPONENTS"):text.index("\nEND COMPONENTS")]
    place = {clean(m[1]): (int(m[2]) / 1000, int(m[3]) / 1000, m[4])
             for m in re.finditer(r"- (\S+) \S+ .*?(?:PLACED|FIXED) \( (-?\d+) (-?\d+) \) (\S+)", part)}
    cells = {}
    for m in re.finditer(r"^\s*(sg13cmos5l_\w+|RM_\w+)\s+(\\\S+ |\w+)\s*\((.*?)\);", nl, re.S | re.M):
        cells[clean(m[2])] = (m[1], {a: clean(b) for a, b in re.findall(r"\.(\w+)\s*\(([^()]*)\)", m[3])})
    return size, place, cells


def assign(cells):
    drives, sinks = {}, collections.defaultdict(list)
    for n, (kind, pins) in cells.items():
        for a, b in pins.items():
            if kind.startswith("RM_"):                       # the inputs of an SRAM
                for net in b.strip("{}").split(",") if a not in ("A_DOUT", "A_CLK") else ():
                    sinks[net].append(n)
            elif a in OUTPUTS:
                drives[b] = n
            else:
                sinks[b].append(n)
    block, registers, named = {}, 0, 0
    for n, (kind, pins) in cells.items():
        if kind.startswith("RM_"):
            block[n] = "memory"
        elif re.search("dfrb|sdfb|dlh|dll|lgcp", kind):
            registers += 1
            net = pins.get("Q") or pins.get("Q_N") or pins.get("GCLK") or ""
            nets = [net]
            if re.match(BARE, net):                          # the name may be behind a buffer
                nets += [cells[s][1].get("X") or cells[s][1].get("Y") or "" for s in sinks[net] if re.search("buf|inv", cells[s][0])]
            name = next((x for x in nets if "." in x), None) or next((x for x in nets if not re.match(BARE, x)), net)
            b = next(b for r, b in RULES if re.match(r, re.sub(r"\[\d+\]$", "", name)))
            if b:
                block[n], named = b, named + 1
    rest = [n for n, (kind, _) in cells.items() if n not in block and not re.search("fill|decap|antenna|tap|tiehi|tielo", kind)]

    def spread(near):
        while True:
            new = {}
            for n in rest:
                c = collections.Counter(block[m] for m in near(n) if m in block) if n not in block else None
                if c:
                    new[n] = c.most_common(1)[0][0]
            if not new:
                return
            block.update(new)
    spread(lambda n: [s for a, b in cells[n][1].items() if a in OUTPUTS for s in sinks[b]])
    spread(lambda n: [drives[b] for a, b in cells[n][1].items() if a not in OUTPUTS and b in drives])
    print(f"{registers} registers, {named} with a name. {len(rest) + named} cells without fill, {len(block) - 4} with a block")
    return block


def sizes(pdk):
    out = {}
    for f in glob.glob(f"{pdk}/libs.ref/*/lef/*.lef"):
        for part in re.split(r"^MACRO ", open(f).read(), flags=re.M)[1:]:
            s = re.search(r"SIZE\s+([\d.]+)\s+BY\s+([\d.]+)", part)
            if s:
                out[part.split()[0]] = float(s[1]), float(s[2])
    return out


def main():
    p = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    p.add_argument("run")
    p.add_argument("pdk")
    p.add_argument("-o", default="layout_map")
    a = p.parse_args()
    (width, height), place, cells = read(a.run)
    block, size = assign(cells), sizes(a.pdk)
    shapes = {b: [0, 0, []] for b in BLOCKS}
    for n, b in block.items():
        x, y, turn = place[n]
        w, h = size[cells[n][0]][::-1 if turn in ("E", "W", "FE", "FW") else 1]
        shapes[b][0] += w * h
        shapes[b][1] += 1
        shapes[b][2] += [round(v, 2) for v in (x, height - y - h, w, h)]
    total = sum(s[0] for s in shapes.values())
    for b, s in sorted(shapes.items(), key=lambda i: -i[1][0]):
        s[0] = round(s[0])
        print(f"{BLOCKS[b][1]:28} {s[0]:8} um2 {100 * s[0] / total:5.1f} % {s[1]:6} cells")
    json.dump({"size": [width, height], "blocks": shapes}, open(a.o + ".json", "w"), separators=(",", ":"))
    try:
        from PIL import Image, ImageDraw, ImageFont
    except ImportError:
        return print("no Pillow: no picture")
    k = 1.2
    im = Image.new("RGB", (round(width * k), round(height * k)), "white")
    d, font = ImageDraw.Draw(im), ImageFont.load_default(20)
    for b, (_, _, r) in shapes.items():
        for x, y, w, h in zip(*[iter(r)] * 4):
            d.rectangle([x * k, y * k, (x + w) * k, (y + h) * k], fill=BLOCKS[b][0])
    for colour, text, x, y in BLOCKS.values():
        box = d.textbbox((x * im.width, y * im.height), text, font=font, anchor="mm")
        move = max(0, 10 - box[0]) - max(0, box[2] + 10 - im.width)
        d.rounded_rectangle([box[0] - 7 + move, box[1] - 5, box[2] + 7 + move, box[3] + 5], 5, fill="white", outline=colour, width=3)
        d.text((x * im.width + move, y * im.height), text, font=font, anchor="mm", fill="#16191f")
    im.save(a.o + ".png", optimize=True)


if __name__ == "__main__":
    main()
