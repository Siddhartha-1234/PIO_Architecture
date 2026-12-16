# SPDX-FileCopyrightText: © 2026 Siddhartha
# SPDX-License-Identifier: Apache-2.0
"""Tests for the PIO-style protocol engine.

Every test loads its program through the real SPI pins, as the RP2350 would.
Python then plays the device on the other side of the protocol pins.
"""

import os

import cocotb
from cocotb.clock import Clock
from cocotb.triggers import ClockCycles, FallingEdge, Timer

from pio_asm import (jmp, wait, in_, out, push, pull, mov, irq, set_,
                     SET_CLKDIV, SET_PINS, SET_EXECCTRL, SET_WRAP, SET_PC,
                     pin_bases, execctrl, wrap)

# SPI host pins
CS, SCK, MOSI = 0, 1, 2          # ui bits
MISO = 7                         # uo bit
SPI_HALF = int(os.environ.get("SPI_HALF", "8"))   # clocks per half SCK period (8: SCK = clk/16)

# UART programs, exactly as in ENGINE_EXPLAINED.md
UART_TX = [0xE001, 0x80A0, 0xE027, 0xE700, 0x6001, 0x0644, 0xE701]     # addresses 0..6
UART_RX = [0x2020, 0xEA27, 0x4001, 0x0649, 0x4068, 0x8020]             # addresses 7..12


class Host:
    """Plays the RP2350: drives the SPI pins and the input pins ui[3..7]."""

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
        cocotb.start_soon(Clock(self.dut.clk, 20, unit="ns").start())   # 50 MHz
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

    async def status(self):
        return (await self.xfer([0x06, 0x00]))[1]

    async def clear_irq(self, mask):
        await self.xfer([0x07, mask])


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
    # Step 2: settings (divider 54 = 115,741 baud at 50 MHz)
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
    """The transmit queue holds 4 words. A stopped SM does not take them."""
    host = Host(dut)
    await host.reset()
    await host.load(0, UART_TX)
    for i in range(4):
        assert (await host.status()) & 0x01 == 0, f"queue full after {i} pushes"
        await host.push(0, i)
    assert (await host.status()) & 0x01, "queue should be full after 4 pushes"
    await host.setting(0, SET_PINS, pin_bases(out_base=8, set_base=8))
    await host.setting(0, SET_WRAP, wrap(1, 6))
    await host.run(0b01)             # clock divider 1: 80 clocks per frame
    await host.cycles(400)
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
    half_ns = SPI_HALF * 20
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
