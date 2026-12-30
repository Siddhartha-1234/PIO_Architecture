# SPDX-FileCopyrightText: © 2026 Siddhartha
# SPDX-License-Identifier: Apache-2.0
"""Tests for the PIO-style protocol engine.

Every test loads its program through the real SPI pins, as the RP2350 would.
Python then plays the device on the other side of the protocol pins.
"""

import os
import re

import cocotb
from cocotb.clock import Clock
from cocotb.triggers import ClockCycles, FallingEdge, Timer

from pio_asm import (jmp, wait, in_, out, push, pull, mov, irq, set_, error, report, wait_change, clear_events,
                     SET_ERR, SET_TLIMIT, SET_WATCH, ERR_TIMEOUT, watch,
                     SET_CLKDIV, SET_PINS, SET_EXECCTRL, SET_WRAP, SET_PC, SET_CTRL,
                     pin_bases, execctrl, wrap, ctrl)

# SPI host pins
CS, SCK, MOSI = 0, 1, 2          # ui bits
MISO = 7                         # uo bit
ROOT = os.environ.get("V3_ROOT", os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
CLOCK_HZ = int(re.search(r"clock_hz:\s*(\d+)", open(os.path.join(ROOT, "info.yaml"), encoding="utf-8").read()).group(1))
CLK_PS = 2 * round(5e11 / CLOCK_HZ)     # 48 MHz: 20834, 60 MHz: 16666 (even, so both clock halves are equal)
SPI_HALF = int(os.environ.get("SPI_HALF", "8"))   # clocks per half SCK period (8: SCK = clk/16)

# UART programs, exactly as in ENGINE_EXPLAINED.md
UART_TX = [0xE001, 0x80A0, 0xE027, 0xE700, 0x6001, 0x0644, 0xE701]     # addresses 0..6
UART_RX = [0x2020, 0xEA27, 0x4001, 0x0649, 0x4068, 0x8020]             # addresses 7..12


class Host:
    """Plays the RP2350: drives the SPI pins and the input pins ui[3..7]."""

    clock = None                                             # the task that makes the clock

    def __init__(self, dut):
        self.dut = dut
        self.ui = 1 << CS            # CS_n high, SCK low
        # > 0: read MISO this many ns AFTER the SCK rising edge, like a real host whose input path
        # is slower than an ideal one. 0 = read just before the edge (ideal host).
        self.sample_delay_ns = 0

    def _drive(self):
        self.dut.ui_in.value = self.ui

    def set_ui(self, bit, value):
        self.ui = (self.ui & ~(1 << bit)) | ((value & 1) << bit)
        self._drive()

    async def cycles(self, n):
        await ClockCycles(self.dut.clk, n)
        await FallingEdge(self.dut.clk)

    async def reset(self):
        if Host.clock is None or Host.clock.done():          # one clock, also if a test resets the chip a second time
            Host.clock = cocotb.start_soon(Clock(self.dut.clk, CLK_PS, unit="ps").start())
        self.dut.ena.value = 1
        self.dut.uio_in.value = 0
        self._drive()
        self.dut.rst_n.value = 0
        await self.cycles(5)
        self.dut.rst_n.value = 1
        await self.cycles(5)

    async def xfer(self, data):
        """One SPI transaction, mode 0, MSB first. Returns the bytes on MISO."""
        self.set_ui(CS, 0)
        await self.cycles(SPI_HALF)
        answer = []
        for byte in data:
            got = 0
            for i in range(7, -1, -1):
                self.set_ui(MOSI, (byte >> i) & 1)
                await self.cycles(SPI_HALF)
                if self.sample_delay_ns:
                    self.set_ui(SCK, 1)              # rising edge, host reads a little later
                    await Timer(self.sample_delay_ns, unit="ns")
                    got = (got << 1) | ((int(self.dut.uo_out.value) >> MISO) & 1)
                    await self.cycles(SPI_HALF)
                else:
                    got = (got << 1) | ((int(self.dut.uo_out.value) >> MISO) & 1)
                    self.set_ui(SCK, 1)              # rising edge: both sides sample
                    await self.cycles(SPI_HALF)
                self.set_ui(SCK, 0)
            answer.append(got)
        await self.cycles(SPI_HALF)
        self.set_ui(CS, 1)
        await self.cycles(SPI_HALF)
        return answer

    # The SPI commands ---------------------------------------------------
    async def write_instr(self, addr, instr):
        await self.xfer([0x01, addr, instr >> 8, instr & 0xFF])

    async def load(self, base, program):
        for i, instr in enumerate(program):
            await self.write_instr(base + i, instr)

    async def setting(self, sm, sel, value):
        await self.xfer([0x02, sm, sel, value >> 8, value & 0xFF])

    async def run(self, mask):
        await self.xfer([0x03, mask])

    async def push(self, sm, word):
        await self.xfer([0x04, sm, word >> 8, word & 0xFF])

    async def read(self, sm):
        a = await self.xfer([0x05, sm, 0x00, 0x00])
        return (a[2] << 8) | a[3]

    async def read_fast(self, sm, most=64):
        """Command 0B: words until a status byte shows an empty queue, in one transaction of any length."""
        words, has = [], 0x08 if sm else 0x02
        self.set_ui(CS, 0)
        await self.cycles(SPI_HALF)
        await self.bytes_([0x0B, sm])
        while (await self.bytes_([0]))[0] & has and len(words) < most:
            hi, lo = await self.bytes_([0, 0])
            words.append(hi << 8 | lo)
        self.set_ui(CS, 1)
        await self.cycles(SPI_HALF)
        return words

    async def bytes_(self, data):
        """Bytes inside a transaction (CS_n stays low)."""
        answer = []
        for byte in data:
            got = 0
            for i in range(7, -1, -1):
                self.set_ui(MOSI, (byte >> i) & 1)
                await self.cycles(SPI_HALF)
                got = (got << 1) | ((int(self.dut.uo_out.value) >> MISO) & 1)
                self.set_ui(SCK, 1)
                await self.cycles(SPI_HALF)
                self.set_ui(SCK, 0)
            answer.append(got)
        return answer

    async def status(self):
        return (await self.xfer([0x06, 0x00]))[1]

    async def clear_irq(self, mask):
        await self.xfer([0x07, mask])

    async def report(self, sm):
        """Command 08: (stopped, error code, address)."""
        a = await self.xfer([0x08, sm, 0, 0])
        assert (a[2] >> 6) & 1 == (1 if a[2] & 31 else 0), f"error bit and code disagree: {a[2]:02x}"
        return a[2] >> 7, a[2] & 31, a[3]

    async def reset_sm(self, mask, settings=False, irqs=False, pins=False):
        await self.xfer([0x09, mask | settings << 5 | irqs << 6 | pins << 7])


def uo_bit(dut, bit):
    return (int(dut.uo_out.value) >> bit) & 1


async def uart_receive_simple(host, bit, clocks_per_bit):
    """Decode one 8N1 frame from uo[bit] by sampling at the middle of each bit."""
    dut = host.dut
    while uo_bit(dut, bit) == 1:
        await host.cycles(1)
    await host.cycles(clocks_per_bit // 2)
    assert uo_bit(dut, bit) == 0, "start bit is not 0 at its middle"
    value = 0
    for i in range(8):
        await host.cycles(clocks_per_bit)
        value |= uo_bit(dut, bit) << i
    await host.cycles(clocks_per_bit)
    assert uo_bit(dut, bit) == 1, "stop bit is not 1"
    return value


async def uart_send(host, ui_bit, byte, clocks_per_bit):
    """Drive one 8N1 frame onto ui[ui_bit]."""
    bits = [0] + [(byte >> i) & 1 for i in range(8)] + [1]
    for b in bits:
        host.set_ui(ui_bit, b)
        await host.cycles(clocks_per_bit)


# ---------------------------------------------------------------------------
# Tests
# ---------------------------------------------------------------------------

@cocotb.test()
async def test_fast_read(dut):
    """Command 0B: nothing lost, nothing twice, also when the host stops early and while words keep coming."""
    host = Host(dut)
    await host.reset()
    # Each state machine pushes a counter. SM0 as fast as it can, SM1 slowly
    await host.load(0, [mov("isr", "x"), push(), jmp(3, "x--"), jmp(0)])
    await host.setting(1, SET_CLKDIV, 900)
    for sm in (0, 1):
        await host.setting(sm, SET_WRAP, wrap(0, 31))
    await host.run(3)
    nxt = {0: 0, 1: 0}

    def follow(sm, words):
        for w in words:
            assert w == nxt[sm], f"SM{sm}: {w:04x}, expected {nxt[sm]:04x}"
            nxt[sm] = (w - 1) & 0xFFFF

    for most in (40, 1, 0, 3, 2, 17):
        got = await host.read_fast(0, most)                      # stops after a status byte that announces a word
        assert len(got) == most
        follow(0, got)
        follow(0, [await host.read(0)])                          # the old command goes on at the same place
    for _ in range(6):                                           # SM1 is slower than the host: ends at an empty queue
        follow(1, await host.read_fast(1))
        await host.cycles(7000)
    assert nxt[1] != 0
    await host.run(0)
    while await host.status() & 0x02:
        follow(0, await host.read_fast(0))
    # A host that always reads a fixed length gets 00 00 for "no word"
    a = await host.xfer([0x0B, 0] + [0] * 7)
    assert a[2] & 2 == 0 and a[3:5] == [0, 0] and a[6:8] == [0, 0], a
    await host.xfer([0x0B, 5, 0, 0, 0, 0])                       # a state machine that does not exist
    follow(0, await host.read_fast(0))

@cocotb.test()
async def test_encodings(dut):
    """The encoder gives the same hex as ENGINE_EXPLAINED.md."""
    expected = {
        "SET PINS,1":      (set_("pins", 1), 0xE001),
        "PULL block":      (pull(), 0x80A0),
        "SET X,7":         (set_("x", 7), 0xE027),
        "SET PINS,0 [7]":  (set_("pins", 0, d=7), 0xE700),
        "OUT PINS,1":      (out("pins", 1), 0x6001),
        "JMP X--,4 [6]":   (jmp(4, "x--", d=6), 0x0644),
        "SET PINS,1 [7]":  (set_("pins", 1, d=7), 0xE701),
        "WAIT 0 PIN 0":    (wait(0, "pin", 0), 0x2020),
        "SET X,7 [10]":    (set_("x", 7, d=10), 0xEA27),
        "IN PINS,1":       (in_("pins", 1), 0x4001),
        "JMP X--,9 [6]":   (jmp(9, "x--", d=6), 0x0649),
        "IN NULL,8":       (in_("null", 8), 0x4068),
        "PUSH block":      (push(), 0x8020),
        "MOV X,Y":         (mov("x", "y"), 0xA022),
        "IRQ 0":           (irq(0), 0xC000),
        "SET PINDIRS,3 [7]": (set_("pindirs", 3, d=7), 0xE783),
        "WAIT 1 PIN 1":    (wait(1, "pin", 1), 0x20A1),
    }
    for name, (got, want) in expected.items():
        assert got == want, f"{name}: encoder gives {got:04X}, document says {want:04X}"
    assert UART_TX == [set_("pins", 1), pull(), set_("x", 7), set_("pins", 0, d=7),
                       out("pins", 1), jmp(4, "x--", d=6), set_("pins", 1, d=7)]


@cocotb.test()
async def test_uart_tx(dut):
    """SM0 runs the UART transmit program and sends 'A' then 'B' on uo[0]."""
    host = Host(dut)
    await host.reset()
    div = 4
    bit_clocks = 8 * div

    await host.load(0, UART_TX)
    await host.setting(0, SET_CLKDIV, div)
    await host.setting(0, SET_PINS, pin_bases(out_base=8, set_base=8))
    await host.setting(0, SET_WRAP, wrap(1, 6))
    await host.setting(0, SET_PC, 0)
    await host.run(0b01)
    await host.cycles(4 * div)
    assert uo_bit(dut, 0) == 1, "TX line must idle high after SET PINS,1"

    # Watch the line from now on: a frame starts as soon as a word is in the queue.
    async def receive_two():
        return [await uart_receive_simple(host, 0, bit_clocks) for _ in range(2)]
    rx = cocotb.start_soon(receive_two())

    # Both bytes go into the queue. The state machine sends them back to back.
    await host.push(0, 0x41)
    await host.push(0, 0x42)
    got = await rx
    dut._log.info(f"UART TX sent {[hex(b) for b in got]}")
    assert got == [0x41, 0x42], f"sent {got}, expected [0x41, 0x42]"


@cocotb.test()
async def test_uart_tx_bit_timing(dut):
    """Every bit of the UART frame is exactly 8 ticks long."""
    host = Host(dut)
    await host.reset()
    div = 3
    await host.load(0, UART_TX)
    await host.setting(0, SET_CLKDIV, div)
    await host.setting(0, SET_PINS, pin_bases(out_base=8, set_base=8))
    await host.setting(0, SET_WRAP, wrap(1, 6))
    await host.run(0b01)

    # Measure the length of every level, from the start bit on.
    async def measure():
        while uo_bit(dut, 0) == 1:
            await host.cycles(1)
        lengths, level, run = [], 0, 0
        while len(lengths) < 10:      # start + 8 data bits all alternate, then stop
            await host.cycles(1)
            run += 1
            if uo_bit(dut, 0) != level:
                lengths.append(run)
                level ^= 1
                run = 0
            if run > 100:             # stop bit: the line stays high
                lengths.append(run)
                break
        return lengths
    task = cocotb.start_soon(measure())
    await host.push(0, 0x55)          # 0101 0101: the line changes on every bit
    lengths = await task
    dut._log.info(f"level lengths in clocks: {lengths}")
    assert all(n == 8 * div for n in lengths[:9]), f"bit lengths {lengths[:9]} are not {8 * div}"


@cocotb.test()
async def test_uart_rx(dut):
    """SM1 runs the UART receive program on ui[3] (pin 15)."""
    host = Host(dut)
    await host.reset()
    host.set_ui(3, 1)                 # line idles high
    div = 4
    bit_clocks = 8 * div

    await host.load(7, UART_RX)
    await host.setting(1, SET_CLKDIV, div)
    await host.setting(1, SET_PINS, pin_bases(in_base=15))
    await host.setting(1, SET_WRAP, wrap(7, 12))
    await host.setting(1, SET_PC, 7)
    await host.run(0b10)
    await host.cycles(20)

    assert (await host.status()) & 0x08 == 0, "no data expected yet"
    for byte in (0x41, 0xC3):
        await uart_send(host, 3, byte, bit_clocks)
    await host.cycles(bit_clocks)

    st = await host.status()
    assert st & 0x08, f"status {st:#04x}: SM1 should have received data"
    # IN shifts right, so the 8 data bits arrive in the top half of ISR.
    # IN NULL,8 then moves them to the bottom half before PUSH.
    for byte in (0x41, 0xC3):
        word = await host.read(1)
        dut._log.info(f"UART RX word {word:#06x}")
        assert word == byte, f"read {word:#06x}, expected {byte:#06x}"
    assert (await host.status()) & 0x08 == 0, "receive queue should be empty now"


@cocotb.test()
async def test_full_uart_document_example(dut):
    """The SPI byte sequence of ENGINE_EXPLAINED.md part 4.3, with TX looped back to RX."""
    host = Host(dut)
    await host.reset()

    async def loopback():
        while True:
            await FallingEdge(dut.clk)
            host.set_ui(3, uo_bit(dut, 0))      # wire uo[0] (TX) to ui[3] (RX)
    cocotb.start_soon(loopback())

    # Step 1: program
    for b in ([0x01, 0x00, 0xE0, 0x01], [0x01, 0x01, 0x80, 0xA0], [0x01, 0x02, 0xE0, 0x27],
              [0x01, 0x03, 0xE7, 0x00], [0x01, 0x04, 0x60, 0x01], [0x01, 0x05, 0x06, 0x44],
              [0x01, 0x06, 0xE7, 0x01], [0x01, 0x07, 0x20, 0x20], [0x01, 0x08, 0xEA, 0x27],
              [0x01, 0x09, 0x40, 0x01], [0x01, 0x0A, 0x06, 0x49], [0x01, 0x0B, 0x40, 0x68],
              [0x01, 0x0C, 0x80, 0x20]):
        await host.xfer(b)
    # Step 2: settings (divider 54, any clock: TX and RX share it)
    for b in ([0x02, 0x00, 0x00, 0x00, 0x36], [0x02, 0x00, 0x01, 0x01, 0x08],
              [0x02, 0x00, 0x03, 0x01, 0x06], [0x02, 0x00, 0x04, 0x00, 0x00],
              [0x02, 0x01, 0x00, 0x00, 0x36], [0x02, 0x01, 0x01, 0x3C, 0x00],
              [0x02, 0x01, 0x03, 0x07, 0x0C], [0x02, 0x01, 0x04, 0x00, 0x07]):
        await host.xfer(b)
    # Step 3: start SM0 first, so it drives the TX line high (idle).
    # All pins reset to 0. If SM1 started at the same time, it would see the
    # low TX line as a start bit and receive garbage.
    await host.xfer([0x03, 0x01])
    await host.xfer([0x03, 0x03])
    # Step 4: send "A"
    await host.xfer([0x04, 0x00, 0x00, 0x41])

    # One frame = 10 bits x 8 ticks x 54 clocks = 4,320 clocks
    await host.cycles(5000)
    st = (await host.xfer([0x06, 0x00]))[1]
    assert st & 0x08, f"status {st:#04x}: SM1 should have received data"
    answer = await host.xfer([0x05, 0x01, 0x00, 0x00])
    dut._log.info(f"read back bytes {answer}")
    assert answer[2:] == [0x00, 0x41], f"chip answered {answer[2:]}, expected [0x00, 0x41]"


@cocotb.test()
async def test_spi_master(dut):
    """A new protocol with no RTL change: SM0 becomes an SPI master (mode 0, MSB first)."""
    host = Host(dut)
    await host.reset()

    MOSI_PIN, SCK_PIN, MISO_PIN = 9, 10, 16       # uo[1], uo[2], ui[4]
    program = [
        pull(),                      # 0: wait for a word
        set_("x", 7),                # 1: 8 bits
        out("pins", 1),              # 2: MOSI = next bit (SCK is low)
        set_("pins", 1, d=1),        # 3: SCK high
        in_("pins", 1),              # 4: sample MISO
        set_("pins", 0),             # 5: SCK low
        jmp(2, "x--"),               # 6: next bit
        push(),                      # 7: received byte to the host
    ]
    await host.load(0, program)
    await host.setting(0, SET_CLKDIV, 2)
    await host.setting(0, SET_PINS, pin_bases(out_base=MOSI_PIN, set_base=SCK_PIN, in_base=MISO_PIN))
    await host.setting(0, SET_EXECCTRL, execctrl(set_count=1, out_shr=0, in_shr=0))
    await host.setting(0, SET_WRAP, wrap(0, 7))

    # Python SPI slave (mode 0): answers 0x3C, records MOSI.
    slave = {"tx": 0x3C, "rx": 0, "edges": 0}

    async def spi_slave():
        sck_prev = 0
        host.set_ui(MISO_PIN - 12, (slave["tx"] >> 7) & 1)
        bit = 7
        while True:
            await FallingEdge(dut.clk)
            sck = uo_bit(dut, SCK_PIN - 8)
            if sck and not sck_prev:                                  # rising: sample MOSI
                slave["rx"] = (slave["rx"] << 1) | uo_bit(dut, MOSI_PIN - 8)
                slave["edges"] += 1
            if not sck and sck_prev and bit > 0:                       # falling: next MISO bit
                bit -= 1
                host.set_ui(MISO_PIN - 12, (slave["tx"] >> bit) & 1)
            sck_prev = sck
    cocotb.start_soon(spi_slave())

    await host.run(0b01)
    await host.push(0, 0xA500)       # OUT shifts left: the byte goes in the top half
    await host.cycles(400)

    assert slave["edges"] == 8, f"saw {slave['edges']} SCK rising edges, expected 8"
    assert slave["rx"] == 0xA5, f"slave received {slave['rx']:#04x}, expected 0xa5"
    word = await host.read(0)
    assert word == 0x003C, f"master received {word:#06x}, expected 0x003c"


@cocotb.test()
async def test_i2c_start_open_drain(dut):
    """SET PINDIRS drives I2C lines open-drain and makes a START condition on uio[1:0]."""
    host = Host(dut)
    await host.reset()
    program = [
        set_("pindirs", 0, d=7),     # both released: SCL=1, SDA=1
        set_("pindirs", 1, d=7),     # SDA low, SCL high: START
        set_("pindirs", 3, d=7),     # both low
        jmp(3),                      # stay here
    ]
    await host.load(0, program)
    await host.setting(0, SET_CLKDIV, 2)
    await host.setting(0, SET_PINS, pin_bases(set_base=0))
    await host.setting(0, SET_EXECCTRL, execctrl(set_count=2))

    # Model the pull-up resistors: a line is 0 only when the chip drives it.
    # Start watching before the SM runs, so the idle state is seen too.
    seen = []
    async def watch():
        for _ in range(600):
            await host.cycles(1)
            oe = int(dut.uio_oe.value) & 0b11
            out_v = int(dut.uio_out.value) & 0b11
            assert out_v == 0, "open-drain: the output value must stay 0"
            scl = 0 if oe & 0b10 else 1
            sda = 0 if oe & 0b01 else 1
            if not seen or seen[-1] != (scl, sda):
                seen.append((scl, sda))
    task = cocotb.start_soon(watch())
    await host.run(0b01)
    await task
    dut._log.info(f"(SCL, SDA) sequence: {seen}")
    assert seen == [(1, 1), (1, 0), (0, 0)], f"sequence {seen} is not idle, START, low"


@cocotb.test()
async def test_registers_mov_irq(dut):
    """SET, MOV (copy, invert, bit reverse), PUSH and IRQ flags."""
    host = Host(dut)
    await host.reset()
    program = [
        set_("x", 21),               # 0: X = 0x0015
        mov("isr", "x"),             # 1
        push(),                      # 2: -> 0x0015
        set_("y", 5),                # 3
        mov("isr", "y", "~"),        # 4
        push(),                      # 5: -> ~5 = 0xFFFA
        mov("isr", "x", "::"),       # 6
        push(),                      # 7: -> reverse(0x0015) = 0xA800
        irq(0),                      # 8: raise flag 0
        jmp(9),                      # 9: stay here
    ]
    await host.load(0, program)
    await host.run(0b01)
    await host.cycles(50)

    st = await host.status()
    assert st & 0x02, f"status {st:#04x}: SM0 should have data"
    assert st & 0x10, f"status {st:#04x}: IRQ 0 should be set"
    for want in (0x0015, 0xFFFA, 0xA800):
        word = await host.read(0)
        assert word == want, f"read {word:#06x}, expected {want:#06x}"
    await host.clear_irq(0b01)
    assert (await host.status()) & 0x10 == 0, "IRQ 0 should be clear"


@cocotb.test()
async def test_jmp_conditions_and_wait(dut):
    """JMP !X, X!=Y, PIN and WAIT GPIO, by pushing a marker for each branch taken."""
    host = Host(dut)
    await host.reset()
    program = [
        set_("x", 3),                # 0
        set_("y", 3),                # 1
        jmp(4, "x!=y"),              # 2: not taken (X == Y)
        set_("x", 0),                # 3
        jmp(6, "!x"),                # 4: taken (X == 0)
        set_("y", 31),               # 5: skipped
        mov("isr", "y"),             # 6: push Y: 3 means the skip worked
        push(),                      # 7
        wait(1, "gpio", 17),         # 8: wait for pin 17 (ui[5]) to go high
        jmp(11, "pin"),              # 9: JMP PIN (pin 17): taken
        set_("y", 31),               # 10: skipped
        mov("isr", "y", "~"),        # 11: push ~3 = 0xFFFC
        push(),                      # 12
        jmp(13),                     # 13: stay here
    ]
    await host.load(0, program)
    await host.setting(0, SET_EXECCTRL, execctrl(jmp_pin=17))
    await host.run(0b01)
    await host.cycles(50)

    assert await host.read(0) == 0x0003
    st = await host.status()
    assert st & 0x02 == 0, "the SM must still be waiting for pin 17"
    host.set_ui(5, 1)                # pin 17 = ui[5]
    await host.cycles(50)
    word = await host.read(0)
    assert word == 0xFFFC, f"read {word:#06x}, expected 0xfffc"


@cocotb.test()
async def test_queue_full_and_stop(dut):
    """The transmit queue holds 8 words. A stopped SM does not take them."""
    host = Host(dut)
    await host.reset()
    await host.load(0, UART_TX)
    for i in range(8):
        assert (await host.status()) & 0x01 == 0, f"queue full after {i} pushes"
        await host.push(0, i)
    assert (await host.status()) & 0x01, "queue should be full after 8 pushes"
    await host.setting(0, SET_PINS, pin_bases(out_base=8, set_base=8))
    await host.setting(0, SET_WRAP, wrap(1, 6))
    await host.run(0b01)             # clock divider 1: 80 clocks per frame
    await host.cycles(800)
    assert (await host.status()) & 0x01 == 0, "running SM should have drained the queue"


@cocotb.test()
async def test_spi_read_hold_time(dut):
    """MISO must hold each bit until the falling edge, also between bytes.

    Found on the FPGA with an ESP32 host (17 Dec 2026): the next reply byte was loaded ~60 ns after
    the 8th RISING edge, so a host reading slightly after the edge got the last bit of the high byte
    wrong (0xCB34 read as 0xCA34). The host here reads at 0-95 % of the half period after the edge.
    """
    host = Host(dut)
    await host.reset()
    echo = [pull(), mov("isr", "osr"), push()]          # every pushed word comes straight back
    await host.load(0, echo)
    await host.setting(0, SET_WRAP, wrap(0, 2))
    await host.setting(0, SET_PC, 0)
    await host.run(0b01)
    words = [0xCB34, 0x5DA2, 0xED12, 0x0100, 0x0180, 0xFF00, 0x7F7F, 0x8080, 0x0B62, 0xAAAA, 0x5555]
    half_ns = SPI_HALF * CLK_PS / 1000
    for frac in (0, 0.25, 0.5, 0.75, 0.95):
        host.sample_delay_ns = round(frac * half_ns)
        bad = []
        for w in words:
            await host.push(0, w)
            got = await host.read(0)
            if got != w:
                bad.append(f"{w:04X}->{got:04X}")
        dut._log.info(f"host reads MISO {host.sample_delay_ns:3d} ns after SCK rises: "
                      f"{len(bad)} wrong {bad}")
        assert not bad, f"reading {host.sample_delay_ns} ns after the edge: {bad}"


@cocotb.test()
async def test_private_memory_and_far_jumps(dut):
    """Each SM runs its own program from its own 64 words. A far JMP crosses address 32 both ways."""
    host = Host(dut)
    await host.reset()

    def program(marker):                  # 0 -> 40 -> 20 -> 62, 63 -> wrap to 10 -> push -> stay
        p = [set_("x", 31)] * 64          # any address run by mistake makes X wrong
        p[0] = jmp(40, far=True)
        p[40] = set_("x", marker)
        p[41] = jmp(20, far=True, d=15)
        p[20] = jmp(62, far=True)
        p[62] = mov("isr", "x")
        p[63] = push()
        p[10] = mov("isr", "pins")        # wrapped from 63 to 10
        p[11] = mov("isr", "x", "~")
        p[12] = push()
        p[13] = jmp(13, far=True)
        return p
    for sm, marker in ((0, 5), (1, 9)):
        await host.load((sm + 1) << 6, program(marker))
        await host.setting(sm, SET_CTRL, ctrl(long_jmp=1))
        await host.setting(sm, SET_WRAP, wrap(10, 63))
    await host.run(0b11)
    await host.cycles(120)
    for sm, marker in ((0, 5), (1, 9)):
        got = [await host.read(sm), await host.read(sm)]
        assert got == [marker, 0xFFFF ^ marker], f"SM{sm}: {got}"
    # Address bits 7:6 = 00 writes both memories (what every v1 loader does)
    await host.run(0)
    await host.load(0, [set_("y", 7), mov("isr", "y"), push(), jmp(3)])
    for sm in (0, 1):
        await host.setting(sm, SET_PC, 0)
    await host.run(0b11)
    await host.cycles(40)
    assert [await host.read(0), await host.read(1)] == [7, 7]


@cocotb.test()
async def test_jmp_without_long_mode_is_v1(dut):
    """Without the setting, JMP keeps its 31-tick delay and a 5-bit address."""
    host = Host(dut)
    await host.reset()
    await host.load(0, [set_("pins", 1), jmp(2, d=31), set_("pins", 0), jmp(3)])
    await host.setting(0, SET_PINS, pin_bases(set_base=8))
    seen = []

    async def watch():
        while uo_bit(dut, 0) == 0:
            await host.cycles(1)
        n = 0
        while uo_bit(dut, 0) == 1:
            await host.cycles(1)
            n += 1
        seen.append(n)
    t = cocotb.start_soon(watch())
    await host.run(0b01)
    await t
    assert seen == [33], f"pin high for {seen} clocks, expected 1 + 32"


@cocotb.test()
async def test_timeout_stops_and_reports(dut):
    """A timed WAIT or PULL gives up after exactly TLIMIT ticks. Without a handler the SM stops with code 1."""
    host = Host(dut)
    await host.reset()
    assert (await host.xfer([0x0A, 0]))[1] == 0x32, "design version"
    for name, instr in (("WAIT PIN", wait(1, "pin", 0, timed=True)), ("PULL", pull(timed=True)),
                        ("WAIT IRQ", wait(1, "irq", 1, timed=True)), ("WAIT CHANGE", wait_change(timed=True))):
        await host.run(0)
        await host.reset_sm(3, settings=True, irqs=True, pins=True)
        await host.load(0, [set_("pins", 1), instr, set_("pins", 0), jmp(3)])
        await host.setting(0, SET_PINS, pin_bases(set_base=8, in_base=17))
        await host.setting(0, SET_TLIMIT, 1500)
        await host.setting(0, SET_CLKDIV, 2)
        await host.run(1)
        await host.cycles(1800)                       # 900 ticks, and reading the report takes ~500 clocks
        assert await host.report(0) == (0, 0, 1), f"{name}: stopped too early"
        assert (await host.status()) & 0x40 == 0
        await host.cycles(1400)
        assert await host.report(0) == (1, ERR_TIMEOUT, 1), f"{name}: no timeout: {await host.report(0)}"
        assert (await host.status()) & 0xC0 == 0x40, "status bit 6 = SM0 needs attention"
        assert uo_bit(dut, 0) == 1, f"{name}: the program must not go on"
    # The same WAIT without the timed bit waits for ever, whatever TLIMIT says
    await host.run(0)
    await host.reset_sm(3, settings=True)
    await host.load(0, [wait(1, "pin", 0), jmp(1)])
    await host.setting(0, SET_PINS, pin_bases(in_base=17))
    await host.setting(0, SET_TLIMIT, 20)
    await host.run(1)
    await host.cycles(500)
    assert await host.report(0) == (0, 0, 0)


@cocotb.test()
async def test_timeout_is_exact_and_not_early(dut):
    """The awaited level in the last allowed tick still counts. One tick later is an error."""
    host = Host(dut)
    await host.reset()
    results = {}
    for limit_extra in (0, 1):
        await host.run(0)
        await host.reset_sm(3, settings=True, pins=True)
        # SM1 raises pin 9 exactly 50 ticks after both SMs start; SM0 waits for it
        await host.load(0x40, [wait(1, "pin", 0, timed=True), error(0)])
        await host.load(0x80, [jmp(1, d=19), jmp(2, d=29), set_("pins", 1), jmp(3)])
        await host.setting(0, SET_PINS, pin_bases(in_base=9))
        await host.setting(1, SET_PINS, pin_bases(set_base=9))
        await host.setting(0, SET_TLIMIT, 50 + limit_extra + 1)
        await host.run(3)
        await host.cycles(200)
        results[limit_extra] = await host.report(0)
    # SET runs in tick 50 (0-based), the pin reads 1 from tick 51 on: 52 waits see it, 51 do not
    assert results[1] == (1, 0, 1), f"limit 52: {results[1]}"
    assert results[0] == (1, ERR_TIMEOUT, 0), f"limit 51: {results[0]}"


@cocotb.test()
async def test_error_handler_recovers(dut):
    """With an error address the program can report, clean up and run again by itself."""
    host = Host(dut)
    await host.reset()
    program = [
        wait(1, "pin", 0, timed=True),       # 0 normal work: wait for pin 17
        set_("x", 21),                       # 1
        mov("isr", "x"),                     # 2
        push(),                              # 3
        error(0),                            # 4 done, no error
        report(17),                          # 5 ERROR ADDRESS: our own code
        jmp(0, "y--"),                       # 6 retry while Y > 0
        error(18),                           # 7 give up
    ]
    for pin_late, want, words in ((True, (1, 17, 4), [21]), (False, (1, 18, 7), [])):
        await host.run(0)
        host.set_ui(5, 0)
        await host.reset_sm(1, settings=True)
        await host.load(0, program)
        await host.setting(0, SET_PINS, pin_bases(in_base=17))
        await host.setting(0, SET_CTRL, ctrl(err_en=1))
        await host.setting(0, SET_ERR, 5)
        await host.setting(0, SET_TLIMIT, 2000)
        await host.setting(0, SET_PC, 0)
        await host.run(1)
        await host.cycles(100)
        if pin_late:
            await host.cycles(1000)
            st = await host.report(0)
            assert st[0] == 0, "still running"
            host.set_ui(5, 1)
        await host.cycles(2600)
        st = await host.report(0)
        if pin_late:
            assert st[0] == 1 and st[1] in (0, 17), st
            assert await host.read(0) == 21
        else:
            assert st == want, f"{st}, expected {want} (Y starts at 0: no retry)"


@cocotb.test()
async def test_error_codes_and_retry_loop(dut):
    """ERROR n stops with any code. A retry counter in Y works with REPORT."""
    host = Host(dut)
    await host.reset()
    for code in (0, 1, 2, 31):
        await host.run(0)
        await host.reset_sm(1, settings=True)
        await host.load(0, [error(code), set_("pins", 1), jmp(2)])
        await host.setting(0, SET_PINS, pin_bases(set_base=8))
        await host.run(1)
        await host.cycles(30)
        assert await host.report(0) == (1, code, 0), f"code {code}: {await host.report(0)}"
        assert uo_bit(dut, 0) == 0
    await host.run(0)
    await host.reset_sm(1, settings=True)
    program = [set_("y", 3), set_("x", 0),                        # 0, 1
               wait(1, "pin", 0, timed=True),                     # 2
               error(0),                                          # 3
               mov("isr", "y"), push(),                           # 4, 5 error address: log the try
               jmp(2, "y--"), error(9)]                           # 6, 7
    await host.load(0, program)
    await host.setting(0, SET_PINS, pin_bases(in_base=17))
    await host.setting(0, SET_CTRL, ctrl(err_en=1))
    await host.setting(0, SET_ERR, 4)
    await host.setting(0, SET_TLIMIT, 40)
    await host.run(1)
    await host.cycles(400)
    assert (await host.report(0))[:2] == (1, 9)
    assert [await host.read(0) for _ in range(4)] == [3, 2, 1, 0]


@cocotb.test()
async def test_empty_one_queue(dut):
    """Command 09 bits 2, 3 empty the queues of one SM. The program runs on, the other SM keeps its words."""
    host = Host(dut)
    await host.reset()
    await host.load(0, [mov("isr", "null", "~"), push(), pull(), set_("pins", 1), mov("isr", "osr"), push(), pull(), jmp(7)])
    for sm in (0, 1):
        await host.setting(sm, SET_PINS, pin_bases(set_base=8 + sm))
    for victim in (0, 1):
        await host.reset_sm(3, pins=True)
        await host.run(3)
        await host.cycles(20)                                        # both wait at the first PULL, one word in each RX queue
        await host.run(0)
        for sm in (0, 1):
            await host.push(sm, 0x1111)                              # an old word that nobody wants any more
        await host.xfer([0x09, 4 << victim])
        st = await host.status()
        assert st & 0x0A == (0x08 if victim == 0 else 0x02), f"{st:02x}: only SM{victim}'s receive queue is empty"
        await host.run(3)
        await host.cycles(20)
        assert [uo_bit(dut, 0), uo_bit(dut, 1)] == [victim == 1, victim == 0], "the other SM went on with its word"
        await host.push(victim, 0x2222)
        await host.cycles(20)
        assert await host.read(victim) == 0x2222, "the program was not restarted and takes the new word"
        assert [await host.read(1 - victim) for _ in range(2)] == [0xFFFF, 0x1111]
        await host.run(0)


@cocotb.test()
async def test_reset_one_sm(dut):
    """Command 09 clears one SM and its queues. The program, the settings and the other SM stay."""
    host = Host(dut)
    await host.reset()
    # SM1 toggles pin 9 for ever. SM0 counts in X and fills its queue, starting at address 8
    await host.load(0x80, [set_("pins", 1, d=4), set_("pins", 0, d=4)])
    await host.setting(1, SET_PINS, pin_bases(set_base=9))
    await host.setting(1, SET_WRAP, wrap(0, 1))
    await host.load(0x48, [mov("isr", "x", "~"), push(), jmp(8, "x--"), jmp(8)])
    await host.setting(0, SET_PC, 8)
    edges = []

    async def watch_sm1():
        last, t = uo_bit(dut, 1), 0
        while True:
            await host.cycles(1)
            t += 1
            v = uo_bit(dut, 1)
            if v != last:
                edges.append(t)
                last = v
    await host.run(3)
    await host.cycles(50)
    w = cocotb.start_soon(watch_sm1())
    for _ in range(3):
        assert await host.read(0) == 0xFFFF, "first word after a (re)start is ~0"
        assert await host.read(0) == 0x0000
        await host.push(0, 0x1234)
        await host.reset_sm(1)
        await host.cycles(60)
    await host.run(2)
    await host.reset_sm(1)
    assert (await host.status()) & 0x03 == 0, "both SM0 queues must be empty"
    w.cancel()
    gaps = {b - a for a, b in zip(edges, edges[1:])}
    assert gaps == {5}, f"resetting SM0 disturbed SM1: gaps {gaps}"
    # After an error the reset alone restarts it
    await host.load(0x48, [pull(), error(5)])
    await host.run(3)
    await host.push(0, 1)
    await host.cycles(30)
    assert await host.report(0) == (1, 5, 9)
    await host.reset_sm(1)
    assert await host.report(0) == (0, 0, 8)
    await host.push(0, 1)
    await host.cycles(30)
    assert await host.report(0) == (1, 5, 9)
    # bit 7 releases the pins, bit 5 restores the settings
    await host.load(0x40, [set_("pindirs", 1), set_("pins", 1), error(0)])
    await host.setting(0, SET_PC, 0)
    await host.cycles(30)
    assert int(dut.uio_oe.value) & 1 == 1
    await host.run(0)
    await host.reset_sm(3, settings=True, irqs=True, pins=True)
    assert int(dut.uio_oe.value) == 0 and int(dut.uio_out.value) == 0 and int(dut.uo_out.value) & 0x7F == 0
    assert await host.report(0) == (0, 0, 0)


@cocotb.test()
async def test_autopush(dut):
    """IN pushes by itself at the threshold. A full queue delays the IN and loses nothing."""
    host = Host(dut)
    await host.reset()
    await host.load(0, [in_("x", 4), jmp(0, "x--"), jmp(0)])      # X = 0, FFFF, FFFE, ... low 4 bits each
    await host.setting(0, SET_EXECCTRL, execctrl(in_shr=0))
    await host.setting(0, SET_CTRL, ctrl(autopush=1, push_thr=8))
    await host.run(1)
    await host.cycles(400)                                        # queue full, SM stalled in IN
    got = [await host.read(0) for _ in range(20)]
    nib = [(-i) & 15 for i in range(40)]                          # 0, F, E, D, ...
    want = [nib[2 * i] << 4 | nib[2 * i + 1] for i in range(20)]
    assert got == want, f"{[hex(g) for g in got]}"
    # 16-bit threshold, shifting right, with a PUSH in between that restarts the count
    await host.run(0)
    await host.reset_sm(1, settings=True)
    await host.load(0, [set_("x", 21), in_("x", 5), push(), in_("x", 8), in_("x", 8), error(0)])
    await host.setting(0, SET_CTRL, ctrl(autopush=1, push_thr=16))
    await host.run(1)
    await host.cycles(40)
    assert [await host.read(0), await host.read(0)] == [21 << 11, 21 << 8 | 21]
    assert (await host.status()) & 2 == 0


@cocotb.test()
async def test_pin_change_events(dut):
    """WAIT CHANGE reports which pin changed and how, lowest pin first, and remembers the others."""
    host = Host(dut)
    await host.reset()
    dut.uio_in.value = 0
    # Both SMs run the same program: send every event to the host
    await host.load(0, [wait_change(), mov("isr", "x"), push(), jmp(0)])
    await host.setting(0, SET_WATCH, watch(0, 3, 7, 15))
    await host.setting(1, SET_WATCH, watch(*range(8), *range(15, 20)))
    await host.run(3)
    await host.cycles(20)
    ev = lambda pin, level: level << 15 | pin
    dut.uio_in.value = 0b10001001                                 # pins 0, 3, 7 rise together
    host.set_ui(3, 1)                                             # and pin 15
    await host.cycles(40)
    for sm in (0, 1):
        assert [await host.read(sm) for _ in range(4)] == [ev(0, 1), ev(3, 1), ev(7, 1), ev(15, 1)]
    dut.uio_in.value = 0b10000001 | 0b00000100                    # 3 falls, 2 rises (only SM1 watches pin 2)
    host.set_ui(7, 1)                                             # pin 19: only SM1
    await host.cycles(40)
    assert await host.read(0) == ev(3, 0)
    assert (await host.status()) & 2 == 0
    assert [await host.read(1) for _ in range(3)] == [ev(2, 1), ev(3, 0), ev(19, 1)]
    # Every one of the 13 pins, both directions
    for pin in [*range(8), *range(15, 20)]:
        for level in (None, None):
            if pin < 8:
                v = int(dut.uio_in.value) ^ (1 << pin)
                dut.uio_in.value = v
                lv = (v >> pin) & 1
            else:
                lv = ((host.ui >> (pin - 12)) & 1) ^ 1
                host.set_ui(pin - 12, lv)
            await host.cycles(12)
            got = await host.read(1)
            assert got == ev(pin, lv), f"pin {pin}: {got:04x}"
            if pin in (0, 3, 7, 15):
                assert await host.read(0) == ev(pin, lv)


@cocotb.test()
async def test_pin_change_jump_table(dut):
    """Each watched pin starts its own code (MOV PC,X). Changes during that code are not lost."""
    host = Host(dut)
    await host.reset()
    dut.uio_in.value = 0
    p = [error(30)] * 64
    p[1], p[2], p[4] = jmp(40, far=True), jmp(44, far=True), jmp(48, far=True)      # table: pin 1, 2, 4
    p[32] = wait_change()
    p[33] = mov("pc", "x")
    for at, marker in ((40, 11), (44, 12), (48, 14)):
        p[at] = set_("y", marker, d=31)                           # slow handler: 64 ticks
        p[at + 1] = mov("isr", "y", d=31)
        p[at + 2] = push()
        p[at + 3] = jmp(32, far=True)
    await host.load(0x40, p)
    await host.setting(0, SET_CTRL, ctrl(long_jmp=1))
    await host.setting(0, SET_WRAP, wrap(0, 63))
    await host.setting(0, SET_WATCH, watch(1, 2, 4))
    await host.setting(0, SET_PC, 32)
    await host.run(1)
    await host.cycles(10)
    dut.uio_in.value = 0b00010000                                 # pin 4 first
    await host.cycles(20)
    dut.uio_in.value = 0b00010110                                 # pins 1 and 2 while pin 4's code runs
    await host.cycles(300)
    assert [await host.read(0) for _ in range(3)] == [14, 11, 12]
    assert (await host.report(0))[:2] == (0, 0)
    # CLEAR EVENTS forgets what happened before it
    await host.run(0)
    await host.reset_sm(1)
    await host.load(0x40 + 10, [set_("y", 1, d=31), clear_events(), wait_change(), mov("isr", "x"), push(), error(0)])
    await host.setting(0, SET_PC, 10)
    await host.run(1)
    dut.uio_in.value = 0                                          # seen during the SET delay: forgotten
    await host.cycles(60)
    assert (await host.status()) & 2 == 0
    dut.uio_in.value = 0b00000100
    await host.cycles(20)
    assert await host.read(0) == 0x8002


@cocotb.test()
async def test_jmp_pin_low(dut):
    """With jmp_inv, JMP PIN jumps while the pin is low."""
    host = Host(dut)
    await host.reset()
    for inv in (0, 1):
        for level in (0, 1):
            await host.run(0)
            await host.reset_sm(1, settings=True)
            host.set_ui(5, level)
            await host.load(0, [jmp(2, "pin"), error(1), error(2)])
            await host.setting(0, SET_EXECCTRL, execctrl(jmp_pin=17))
            await host.setting(0, SET_CTRL, ctrl(jmp_inv=inv))
            await host.run(1)
            await host.cycles(20)
            assert (await host.report(0))[1] == (2 if level ^ inv else 1), f"inv {inv} level {level}"
