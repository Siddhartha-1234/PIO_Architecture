"""Pin tests for the reconfigurable Manchester path and far guards."""
import cocotb
from test_v31 import Host31,g
from v3host import Recorder, COMMIT, VALUE, OK, ARM, ABORT
from packet_image import packet, ethernet, HEADER, words, samples
from pio_asm import set_, wrap, SET_PC, SET_WRAP, SET_PINS, pin_bases

async def prepare(h, image, feed):
    for cmd in image:
        await h.xfer(cmd)
    assert await h.ctl(COMMIT)==OK, hex(await h.get(0x8002))
    await h.write_fast(0,words(feed))

def check_pair(rec,wire,half=3):
    levels=[p|(n<<1) for p,n in zip(rec.pin(8),rec.pin(9))]
    assert 3 not in levels
    start=next(i for i,v in enumerate(levels) if v)
    expected=samples(wire,half)
    for i,v in enumerate(expected):
        assert levels[start+i]==v, (i,levels[start+i],v)
    assert len(levels)>start+len(expected) and not any(levels[start+len(expected):])

@cocotb.test()
async def test_shared_tx(dut):
    h=Host31(dut)
    await h.fresh()
    assert await h.cap(0x14)==64 and await h.cap(0x11)==0xee5
    data=HEADER+b'\xa5\x3c'
    image,wire=ethernet(data)
    await prepare(h,image,data)
    rec=Recorder(dut)
    assert await h.ctl(ARM)==OK
    await h.cycles(3600)
    rec.on=False
    check_pair(rec,wire)
    assert await h.get(0x100f)==480 and await h.get(0x100e)==3
    assert not await h.get(0xd04)&0x300

@cocotb.test()
async def test_reconfigure_crc8(dut):
    # CRC-8, x^8+x^2+x+1, MSB state, bit-reversed input octets.
    h=Host31(dut)
    await h.fresh()
    data=bytes(int(f'{b:08b}'[::-1],2) for b in b'123456789')
    image=packet(data,prefix=b'\x96\x5a',polynomial=0x07000000,seed=0,width=8,complement=False,half=5)
    await prepare(h,image,data)
    rec=Recorder(dut)
    await h.ctl(ARM)
    await h.cycles(1500)
    rec.on=False
    check_pair(rec,b'\x96\x5a'+data+b'\x2f',5) # known 0xf4 reflected
    assert await h.get(0x100d)==0xf400

@cocotb.test()
async def test_packet_reject_and_underrun(dut):
    h=Host31(dut)
    await h.fresh()
    image,_=ethernet(HEADER)
    for cmd in image: await h.xfer(cmd)
    await h.cfg(0xd01,2)
    assert await h.ctl(COMMIT)==VALUE
    await h.cfg(0xd01,3)
    await h.cfg(0xd06,31)
    assert await h.ctl(COMMIT)==VALUE
    await h.cfg(0xd06,7)
    assert await h.ctl(COMMIT)==OK
    await h.write_fast(0,[0x1234])
    await h.ctl(ARM)
    await h.cycles(1500)
    assert await h.get(0xd04)&0x100 and not await h.get(0x100e)&2

@cocotb.test()
async def test_last_guard(dut):
    h=Host31(dut)
    await h.fresh()
    from test_v31 import EDGE,E_EDGE
    h.set_ui(3,0)
    await h.cfg(*EDGE(0,15))
    await h.select(0,E_EDGE,sticky=1)
    await h.row(1,v0=1)
    for sm,base in enumerate((0x40,0x80)):
        code=g(set_('pins',1),guard=1)
        await h.load_wide(base+63,[code])
        assert await h.read_wide(base+63,1)==[code]
        await h.setting(sm,SET_PINS,pin_bases(set_base=10+sm))
        await h.setting(sm,SET_WRAP,wrap(63,63))
        await h.setting(sm,SET_PC,63)
    await h.cfg(0,1)
    await h.start_fabric()
    await h.run(3)
    await h.cycles(50)
    assert int(dut.uo_out.value)&12==0
    h.set_ui(3,1)
    await h.cycles(50)
    assert int(dut.uo_out.value)&12==12

@cocotb.test()
async def test_new_peripheral(dut):
    import tlc5947_program as tlc
    h=Host31(dut)
    await h.fresh()
    for cmd in tlc.image():await h.xfer(cmd)
    rec=Recorder(dut)
    await h.run(1)
    await h.cycles(6000)
    rec.on=False
    tlc.decode([a|(b<<1)|(c<<2) for a,b,c in zip(*(rec.pin(n) for n in (8,9,10)))])

async def push(h, buf):
    assert await h.q_head(0x1C, 0) == 0xff
    taken = 0
    for word in buf:
        free = 0
        for shift in (12, 8, 4, 0):
            h.set_ui(2, word >> shift & 1)
            h.dut.uio_in.value = (word >> shift & 14) << 4
            free = free * 2 + (await h.q_clock() & 1)
            assert h.quad_oe == 0
        assert free <= 8
        if free == 0:
            break  # the rest of this CS window would be ignored
        taken += 1
    await h.q_end()
    return taken


@cocotb.test()
async def test_large_packet(dut):
    h=Host31(dut)
    await h.fresh()
    data=HEADER+bytes((37*i+19)&255 for i in range(1500))
    image,wire=ethernet(data)
    await prepare(h,image,data[:16])
    rec=Recorder(dut)
    await h.xfer([0x14,ARM])
    buf=words(data[16:])
    for _ in range(500):
        if not buf:break
        taken=await push(h,buf[:6])
        buf=buf[taken:]
    assert not buf, len(buf)
    await h.cycles(1800)
    rec.on=False
    check_pair(rec,wire)
    assert await h.get(0x100f)==1514*8 and not (await h.get(0xd04)&0x300)
