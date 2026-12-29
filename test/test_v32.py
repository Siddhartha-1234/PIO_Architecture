# SPDX-License-Identifier: Apache-2.0
"""V3.2. SPI management and pin tests at 60 MHz."""
from pathlib import Path
import cocotb
from test_v31 import Host31
from v3host import Recorder, edges, COMMIT, VALUE
from packet_image import ethernet, HEADER
import test_shared as shared
from pio_asm import set_, wrap, pin_bases, SET_PC, SET_WRAP, SET_PINS, SET_CLKDIV
from test_images import do, pack, compile_text, loader
from test_v3_fabric import Peer


async def toggle(h, sm, base, integer, fraction):
    await h.cfg(0x1000 + sm, fraction)
    assert await h.get(0x1000 + sm) == fraction
    await h.load_fast((sm+1) << 6, [set_("pins", 1), set_("pins", 0)])
    for sel, val in ((SET_CLKDIV, integer), (SET_PINS, pin_bases(set_base=base)),
                     (SET_WRAP, wrap(0, 1)), (SET_PC, 0)):
        await h.setting(sm, sel, val)


@cocotb.test()
async def test_v32_concurrent_eth(dut):
    """Two independent fractional PIO streams while shared Manchester sends."""
    h = Host31(dut)
    await h.fresh()
    assert (await h.xfer([10, 0]))[1] == 0x32
    assert await h.cap(9) == 60000 and await h.cap(0x11) & 0xfff == 0xee5
    await toggle(h, 0, 10, 2, 32768)
    await toggle(h, 1, 11, 3, 16384)
    image,wire = ethernet(HEADER)
    await shared.prepare(h,image,HEADER)
    await h.run(3)
    rec = Recorder(dut)
    assert await h.ctl(2)==0
    await h.cycles(5000)
    rec.on = False
    shared.check_pair(rec,wire)
    for pin, span, total in [(10, 2, 5), (11, 4, 13)]:
        t = [e[0] for e in edges(rec.pin(pin))]
        assert len(t) > 1300, (pin, len(t))
        assert all(t[i+span] - t[i] == total for i in range(len(t)-span))
        dut._log.info(f"pin {pin}: {len(t)} edges, {total} clocks per {span} intervals")


async def gpio_bits(h, bits):
    for bit in bits:
        h.dut.uio_in.value = bit
        await h.cycles(4)
        h.dut.uio_in.value = bit | 2
        await h.cycles(4)
    h.dut.uio_in.value = 0
    await h.cycles(6)


def serial(data):
    return [(b >> i) & 1 for b in data for i in range(7,-1,-1)]


async def monitor(h, ctl, length, poly, seed, expected):
    await h.cfg(0x1002, ctl, 0xA55A, 0xFFFF, length, poly & 65535, poly >> 16,
                seed & 65535, seed >> 16, expected & 65535, expected >> 16)
    await h.cfg(0, 1)


@cocotb.test()
async def test_frame_crc32(dut):
    """CRC-32/MPEG-2 check value on 123456789, including false delimiter rejection."""
    h = Host31(dut)
    await h.fresh()
    await monitor(h, 0x20B, 72, 0x04C11DB7, 0xFFFFFFFF, 0x0376E6E7)
    await h.start_fabric()
    await gpio_bits(h, serial(bytes.fromhex("A55B00")))
    assert await h.get(0x100E) == 0
    await gpio_bits(h, serial(bytes.fromhex("A55A") + b"123456789"))
    assert await h.get(0x100F) == 72
    assert await h.get(0x100E) == 3
    assert (await h.get(0x100D) << 16 | await h.get(0x100C)) == 0x0376E6E7


@cocotb.test()
async def test_frame_crc8_reject(dut):
    h = Host31(dut)
    await h.fresh()
    await monitor(h, 0x209, 72, 0x07000000, 0, 0xF5000000)
    await h.start_fabric()
    await gpio_bits(h, serial(b"123456789"))
    assert await h.get(0x100E) == 7
    assert await h.get(0x100D) == 0xF400


@cocotb.test()
async def test_frame_bad_clock(dut):
    h = Host31(dut)
    await h.fresh()
    await monitor(h, 9, 8, 0x80000000, 0, 0)
    assert await h.ctl(COMMIT) == VALUE
    assert await h.get(0x8002) == 0x1002


@cocotb.test()
async def test_v32_loader(dut):
    """Compile an image for real V3.2, load it over SPI and decode the generated SPI."""
    h = Host31(dut)
    await h.reset()
    source = (Path(__file__).resolve().parent.parent/'examples'/'shared60_spi.v3').read_text()
    img = pack(compile_text(source), source, "spi")
    assert img["version"] == 0x32
    await do(h, loader.probe(img))
    await do(h, loader.quiesce(0x32))
    await do(h, loader.load(img))
    await do(h, loader.configure(img))
    await h.cycles(5)
    peer = Peer(dut, h, 0, 0, [0x3C], lsb=0)
    await do(h, loader.prepare(img, {1: [0xA5, 0x71]}))
    rec = Recorder(dut)
    await do(h, loader.start(img))
    await h.cycles(1600)
    assert peer.words() == [0xA5, 0x71] and await do(h, loader.read(1)) == [0x3C, 0x3C]
    e = edges(rec.pin(9))
    assert min(b[0]-a[0] for a,b in zip(e,e[1:])) == 30
    await do(h, loader.finish(img))
    peer.task.cancel()
    rec.on = False


@cocotb.test()
async def test_v32_compiler_fraction(dut):
    h = Host31(dut)
    await h.reset()
    source = (Path(__file__).resolve().parent.parent/'examples'/'shared60_fraction.v3').read_text()
    img = pack(compile_text(source), source, 'fraction')
    assert [0x1000, 0x8000] in img['v3']
    await do(h, loader.bring_up(img))
    rec = Recorder(dut)
    await h.cycles(2010)
    rec.on = False
    t = [i for i, _ in edges(rec.pin(10))]
    assert len(t) >= 800 and all(v-u == 5 for u,v in zip(t,t[2:]))
    assert set(v-u for u,v in zip(t,t[1:])) == {2,3}
    # a program with a whole divider afterwards must not inherit the fraction
    whole = source.replace('12000000baud', '15000000baud')
    img = pack(compile_text(whole), whole, 'whole')
    assert not [a for a, _ in img['v3'] if a in (0x1000, 0x1001)]
    await do(h, loader.bring_up(img))
    rec = Recorder(dut)
    await h.cycles(400)
    rec.on = False
    t = [i for i, _ in edges(rec.pin(10))]
    assert len(t) >= 100 and set(v-u for u,v in zip(t,t[1:])) == {2}


@cocotb.test()
async def test_v32_partial_sram(dut):
    """The host can inspect retained words. A partial reload must not execute them."""
    from test import uo_bit
    h = Host31(dut)
    await h.reset()
    old = [set_('pins', 1), set_('pins', 1), set_('pins', 1)]
    await h.load_fast(0x00, old)
    await h.reset()
    await h.load_fast(0x41, [set_('pins', 0)])
    assert await h.read_words(14, 0x40, 3) == [old[0], set_('pins', 0), old[2]]
    assert await h.read_words(14, 0x80, 3) == old
    await h.setting(0, SET_PINS, pin_bases(set_base=10))
    await h.setting(0, SET_PC, 1)
    await h.run(1)
    for _ in range(32):
        await h.cycles(1)
        assert uo_bit(dut, 2) == 0, "executed retained SET PINS after partial reload"


@cocotb.test()
async def test_v32_old_guards(dut):
    """Guards of a program from before the reset, and guards under a narrow write, are gone: in the readback and in execution."""
    from test import uo_bit
    from test_v31 import g
    h = Host31(dut)
    await h.reset()
    old = g(set_('pins', 0), guard=1)                             # row 1 of the guard table never passes here
    for base in (0x40, 0x80):
        await h.load_wide(base, [old] * 64)
        assert await h.read_wide(base, 64) == [old] * 64
        await h.load_fast(base + 20, [set_('pins', 0)])           # a narrow write clears its guard, the neighbours keep theirs
        assert await h.read_wide(base + 19, 3) == [old, set_('pins', 0), old]
    await h.reset()
    slots = (0, 7, 8, 31, 62, 63)
    for sm, base in enumerate((0x40, 0x80)):
        for slot in slots:
            await h.load_fast(base + slot, [set_('pins', 1)])
        words = await h.read_wide(base, 64)
        assert [w >> 16 for w in words] == [0] * 64, "a guard survived the reset"
        assert all(words[s] == set_('pins', 1) for s in slots)
        await h.setting(sm, SET_PINS, pin_bases(set_base=10 + sm))
        await h.setting(sm, SET_WRAP, wrap(63, 62))
        await h.setting(sm, SET_PC, 62)
    await h.run(3)
    await h.cycles(30)
    assert uo_bit(dut, 2) == 1 and uo_bit(dut, 3) == 1, "an old guard blocks the new program"


@cocotb.test()
async def test_v32_internal_crc_tap(dut):
    """Monitor a real line-stream transfer without taking another queue or pin."""
    from pio_asm import SET_LINE, SET_BITLEN, SET_SAMPLE, line
    h = Host31(dut)
    await h.fresh()
    for sel, value in ((SET_LINE, line(8)), (SET_BITLEN, 12), (SET_SAMPLE, 6)):
        await h.setting(0, sel, value)
    await monitor(h, 1, 16, 0x80000000, 0, 0x80000000)
    await h.cfg(0xF00, 1 | 1 << 4 | 1 << 5, 16, 0)
    await h.write_fast(0, [0x8003])
    await h.start_fabric()
    await h.cycles(400)
    assert await h.get(0x100F) == 16
    assert await h.get(0x100E) == 3
    assert await h.get(0x100D) == 0x8000


@cocotb.test()
async def test_v32_guard_on_bad_frame(dut):
    """CRC failure wakes an already-running SM via sticky event 56. No SPI during the frame."""
    from test_v31 import g
    from test import uo_bit
    h = Host31(dut)
    await h.fresh()
    await monitor(h, 0x209, 8, 0x80000000, 0, 0)
    await h.select(0, 56, sticky=1)
    await h.row(1, v0=1)
    await h.wide_program(1, [g(set_('pins', 1), 1, consume=1)], (SET_PINS, pin_bases(set_base=10)))
    await h.start_fabric()
    await h.run(2)
    await gpio_bits(h, [0] * 7)
    assert uo_bit(dut, 2) == 0
    await gpio_bits(h, [1])
    await h.cycles(8)
    assert uo_bit(dut, 2) == 1
    assert await h.get(0x100e) == 7


@cocotb.test()
async def test_compiled_far_guard(dut):
    """Compile all 64 slots, read back both halves over SPI and release slot 63 with IRQ0."""
    h = Host31(dut)
    await h.reset()
    source = (Path(__file__).resolve().parent.parent/'examples'/'shared60_guard.v3').read_text()
    source = source.split('    set pins 1')[0] + '    nop\n'*62 + '    set pins 1 guard=1\n.end\n'
    img = pack(compile_text(source), source, 'guard63')
    assert len(img["programs"]["0"]) == 64
    assert img["programs"]["0"][63] == 0x1000E001
    await do(h, loader.bring_up(img))
    await h.cycles(150)
    assert not int(dut.uo_out.value) & 4
    await h.xfer([0x13, 1])
    rec = Recorder(dut)
    await h.cycles(170)
    rec.on = False
    assert 1 in rec.pin(10)
