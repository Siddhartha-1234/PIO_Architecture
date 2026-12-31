# SPDX-License-Identifier: Apache-2.0
"""What the page shows of each recording: lanes, marks over the wave, and the words around it."""


def edges(wave, level, after=-1):
    return [c for c, v in wave if v == level and c > after]


def at(wave, t):
    return [v for c, v in wave if c <= t][-1]


def ethernet_receive(w, n):
    t = edges(w["RXD"], 1)[0] - 3                            # the first half bit is low
    out = []
    for text, bits in [("preamble: 56 bits, 1010...", 56), ("start mark", 8)] + [(c, 8) for c in "Edgewise"] + [("CRC-32", 32)]:
        out.append([round(t), round(t + bits * 6), text])
        t += bits * 6
    return out


def uart(w, n):
    bit, t = 60e6 / 115200, edges(w["RX"], 0)[0]
    return [[round(t + k * bit), round(t + (k + 1) * bit), s] for k, s in enumerate(["start"] + [str(0x41 >> i & 1) for i in range(8)] + ["stop"])]


def i2c(w, n):
    scl, sda = w["SCL"], w["SDA"]
    rises = [c for c in edges(scl, 1) if c]
    falls = edges(scl, 0)
    out = [["START"]]
    out[0] = [edges(sda, 0)[0], falls[0], "START"]
    text = [f"A6 = {at(sda, rises[0] + 5)}"] + [f"A{6 - k} = {at(sda, rises[k] + 5)}" for k in range(1, 7)] + ["write", "ACK"]
    for k, s in enumerate(text):
        out.append([falls[k], falls[k + 1], s])
    out.append([rises[9], n, "STOP"])
    return out


def spi_a5(w, n):
    up, down = [c for c in edges(w["SCK"], 1) if c], [c for c in edges(w["SCK"], 0) if c]
    half = down[0] - up[0]
    return [[u - half, u + half, f"{at(w['MOSI'], u)} out, {at(w['MISO'], u)} in"] for u in up]


def ethernet(w, n):
    t, out = min(edges(w["TXP"], 1)[0], edges(w["TXN"], 1)[0]), []
    for text, size in (("preamble", 7), ("start mark", 1), ("to: everybody", 6), ("from", 6), ("type", 2), ("data", 2), ("zeros up to 60 bytes", 44), ("CRC-32", 4)):
        out.append([t, t + size * 48, text])
        t += size * 48
    return out


def ws2812(w, n):
    up = [c for c in edges(w["DIN"], 1) if c]
    ends = up[1:] + [up[-1] + 75]
    high = [min(e for e in edges(w["DIN"], 0, u)) - u for u in up]
    return [[a, b, str(int(h > 36))] for a, b, h in zip(up, ends, high)]


RECORDINGS = {
    "ethernet_receive": dict(title="Receive Ethernet", lanes=[("RXD", 15)], marks=ethernet_receive, speed=24, span=64, start=330,
                             text="The chip has no receiver for Ethernet. These 15 instructions are one. A bit lasts 6 clocks. The guard starts \"in pins\" exactly at the edge in the middle of the bit, "
                                  "and the program looks away while the edge between two bits goes by. It takes the word Edgewise and its checksum off the wire."),
    "i2c": dict(title="I2C", lanes=[("SDA", 0), ("SCL", 1)], marks=i2c, board=lambda w: [c for c in edges(w["SCL"], 1) if c][0], speed=700, span=1500, start=600,
                text="The program asks whether a device lives at address 50. Each bit takes four steps: set SDA, release SCL, wait until SCL is really high, read SDA. A slow device may hold SCL low, "
                     "and the program waits for it. In the ninth bit the device answers. The board recording comes from the same program words. There an ESP32 is the device: before the ninth bit it holds SCL low for 31 µs, and the program waits."),
    "uart": dict(title="UART", lanes=[("TX", 8), ("RX", 15)], marks=uart, speed=600, span=2600, start=0,
                 text="Two programs run at the same time. SM0 sends the byte 55 on TX, SM1 receives the letter A on RX. They share nothing, not even the clock divider. The row \"meaning\" belongs to RX."),
    "ws2812": dict(title="LED strip", lanes=[("DIN", 8)], marks=ws2812, board=lambda w: [c for c in edges(w["DIN"], 1) if c][0], speed=120, span=320, start=0,
                   text="Colour LEDs on a single wire: a long pulse is a 1, a short pulse is a 0, and 24 of them are one colour, green first. This one is orange. The board recording comes from our test program, whose pulses have slightly other lengths than this file."),
    "spi_a5": dict(title="SPI", lanes=[("CS", 10), ("SCK", 9), ("MOSI", 8), ("MISO", 15)], marks=spi_a5, speed=60, span=420, start=0,
                   text="One line of text, and no program. A timer makes the clock and the select line, two shifters move the bits. Both state machines stay dark: they are free for another protocol."),
    "ethernet": dict(title="Send Ethernet", lanes=[("TXP", 8), ("TXN", 9)], marks=ethernet, speed=120, span=200, start=0,
                     board=lambda w: min(edges(w["TXP"], 1)[0], edges(w["TXN"], 1)[0]),
                     text="The packet sender works alone. The host gives it 16 bytes. It puts the preamble in front, fills up with zeros, adds the checksum and codes every bit as an edge. "
                          "On the FPGA board both wires had their 1,050 edges in exactly the same clocks as in this simulation of the layout."),
}
