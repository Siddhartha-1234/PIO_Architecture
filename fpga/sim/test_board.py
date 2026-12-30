"""Drive the actual Basys wrapper and replay the Python bench's SPI frames."""
import cocotb
from cocotb.triggers import FallingEdge,ClockCycles
import board,os
MHZ=int(os.environ["BOARD_MHZ"])
from pathlib import Path

async def xfer(d,frame):
    await ClockCycles(d.sys,6)
    d.cs.value=0
    result=[]
    for data in frame:
        rx=0
        for shift in range(7,-1,-1):
            d.mosi.value=(data>>shift)&1
            await ClockCycles(d.sys,5)
            rx=(rx<<1)|int(d.miso.value)
            d.sck.value=1
            await ClockCycles(d.sys,5)
            d.sck.value=0
        result.append(rx)
    await ClockCycles(d.sys,6)
    d.cs.value=1
    await ClockCycles(d.sys,8)
    return result

async def run(d,seq):
    rx=None
    while True:
        try:frame=seq.send(rx)
        except StopIteration:return
        rx=await xfer(d,frame)

async def serial_byte(d,b):
    for level in [0]+[(b>>i)&1 for i in range(8)]+[1]:
        d.rx.value=level
        await ClockCycles(d.sys,MHZ)

async def capture(d,raw):
    for _ in range(7000):
        await FallingEdge(d.sys)
        raw.append((int(d.jc.value)&15)<<4)

@cocotb.test()
async def board_suite(d):
    await ClockCycles(d.sys,80)
    d.btnC.value=0
    await ClockCycles(d.sys,20)
    await run(d,board.probe(MHZ))
    await run(d,board.clean())
    await run(d,board.check_ram())
    for case in board.CASES:
        await run(d,board.setup(case,MHZ))
        for b in board.config_bytes(board.trigger(case),True,False,0):
            await serial_byte(d,b)
        await ClockCycles(d.sys,1200)
        assert int(d.led.value)&0x8000,case
        raw=[]
        task=cocotb.start_soon(capture(d,raw))
        await xfer(d,board.launch(case))
        await task
        board.validate(case,raw,MHZ)
        await run(d,board.finish(case))
        await ClockCycles(d.sys,3000)
        assert int(d.led.value)&0x4000,case
        # Once the ring is full, waddr is the oldest sample. Read the same
        # chronological data that the UART sends and exercise the host parser.
        from io import BytesIO
        la=d.b.u_la
        start=int(la.waddr.value)
        samples=[int(la.mem[(start+i)%8192].value) for i in range(8192)]
        packet=bytes([85,170,13])+b''.join(w.to_bytes(2,'little') for w in samples)
        trace=board.parse_dump(BytesIO(packet).read,1)
        assert (trace[1024] >> board.trigger(case)) & 1
        board.validate(case,trace,MHZ)
        if os.environ.get('SAVE_WAVES'):
            board.save(Path(os.environ['SAVE_WAVES']),trace,'sim_'+case,MHZ)
        d._log.info('PASS %s, pins and captured ring',case)
        # End UART dump without simulating 16k bytes. Use the actual reset input.
        d.btnC.value=1
        await ClockCycles(d.sys,10)
        d.btnC.value=0
        await ClockCycles(d.sys,20)


@cocotb.test()
async def consecutive_images(d):
    """The physical script changes images without pressing the reset button."""
    d.btnC.value=1
    await ClockCycles(d.sys,20)
    d.btnC.value=0
    await ClockCycles(d.sys,20)
    await run(d,board.probe(MHZ))
    for case in (*board.CASES, 'ethernet'):
        await run(d,board.setup(case,MHZ))
        raw=[]
        task=cocotb.start_soon(capture(d,raw))
        await xfer(d,board.launch(case))
        await task
        board.validate(case,raw,MHZ)
        await run(d,board.finish(case))
    await run(d,board.clean())
