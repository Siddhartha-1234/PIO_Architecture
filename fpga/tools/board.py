"""Same byte transactions and waveform checks for real and simulated Basys 3."""
import argparse
import sys
import time
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parents[2]/'test'))
import packet_image as pkt
import tlc5947_program as tlc
from pio_asm import set_, pin_bases, SET_PC, SET_WRAP, SET_PINS, wrap
from la_capture import parse_dump, config_bytes, write_vcd
import la_view

CASES=('guard','ethernet','crc8','tlc5947')
CHANNELS=['CS_n','SCK','MOSI','MISO','JC1','JC2','JC3','JC4','JX1','JX2']+['JB'+str(n) for n in (1,2,3,4,7,8)]
def expect(actual,expected,name):
    if actual!=expected:
        raise ValueError(f'{name}: got {actual!r}, expected {expected!r}')

def probe(mhz):
    for frame,value,label in [([10,0],0x32,'version'),([16,9,0,0],mhz*1000,'clock kHz'),
                              ([16,17,0,0],0x0ee5,'feature word'),([16,20,0,0],64,'wide slots')]:
        response=yield frame
        expect(int.from_bytes(bytes(response[1 if len(frame)==2 else 2:]),'big'),value,label)

def clean():
    for command in ([3,0],[20,3],[20,4],[9,0xe3]):
        yield command

def check_register(addr,value):
    result=yield [18,*pkt.pair(addr),0,0]
    expect(result[-2:],pkt.pair(value),hex(addr))

def check_ram():
    for bank in (64,128):
        for n in range(0,64,8):
            data=b''.join(((bank+i)*0x9e3779b1 & 0xffffffff).to_bytes(4,'big') for i in range(n,n+8))
            yield [23,bank+n,*data]
    for bank in (64,128):
        for n in range(0,64,8):
            data=b''.join(((bank+i)*0x9e3779b1 & 0xffffffff).to_bytes(4,'big') for i in range(n,n+8))
            got=yield [24,bank+n]+[0]*32
            expect(bytes(got[2:]),data,f'bank {bank} slot {n}')

def setup(case,mhz):
    yield from clean()
    if case=='tlc5947':
        for frame in tlc.image():yield frame
        return
    if case=='guard':
        # Row 1 needs event 20 (host IRQ 0). Both SMs wait at their last address.
        for a,v in ((0x600,20),(0x611,1),(0x621,1),(0,1)):
            yield pkt.cfg(a,v)
        for sm,base in enumerate((64,128)):
            yield [23,base+63,0x10,0,*pkt.pair(set_('pins',1))]
            for sel,v in ((SET_PINS,pin_bases(set_base=10+sm)),(SET_WRAP,wrap(63,63)),(SET_PC,63)):
                yield [2,sm,sel,*pkt.pair(v)]
    else:
        if case=='ethernet':
            data=pkt.HEADER+bytes.fromhex('a53c')
            commands,_=pkt.ethernet(data,half=mhz//20)
        elif case=='crc8':
            data=bytes(int(f'{b:08b}'[::-1],2) for b in b'123456789')
            commands=pkt.packet(data,prefix=b'\x96\x5a',polynomial=0x07000000,
                                seed=0,width=8,complement=False,half=5)
        else:
            raise ValueError(case)
        for frame in commands:yield frame
        for w in pkt.words(data):yield [4,0,*pkt.pair(w)]
    yield [20,1]
    yield from check_register(0x8001,0)
    if case=='guard':
        yield [20,2]
        yield from check_register(0x8001,0)
        yield [3,3]

def launch(case):
    if case=='guard':return [19,1]
    if case=='tlc5947':return [3,1]
    return [20,2]

def trigger(case):
    return 6 if case=='guard' else 5

def validate(case,raw,mhz):
    jc=[(w>>4)&15 for w in raw]
    if case=='guard':
        transitions=[i for i,v in enumerate(jc) if v&12]
        if not transitions or transitions[0]<4 or jc[transitions[0]:]!=[12]*(len(jc)-transitions[0]):
            raise ValueError('expected both guarded outputs to rise together after the IRQ')
    elif case=='tlc5947':
        tlc.decode(jc)
    else:
        if case=='ethernet':
            _,wire=pkt.ethernet(pkt.HEADER+bytes.fromhex('a53c'))
            expected=pkt.samples(wire,half=mhz//20)
        else:
            wire=b'\x96\x5a'+bytes(int(f'{v:08b}'[::-1],2) for v in b'123456789')+b'\x2f'
            expected=pkt.samples(wire,5)
        levels=[v&3 for v in jc]
        i=next((i for i,v in enumerate(levels) if v),-1)
        if i<4 or i+len(expected)>=len(levels):raise ValueError('capture is missing frame or idle')
        for k,v in enumerate(expected):
            expect(levels[i+k],v,f'{case} sample {k}')
        if any(levels[i+len(expected):]):raise ValueError('unexpected trailing signal')

def finish(case):
    if case in ('ethernet','crc8'):
        yield from check_register(0x100e,3)
        yield from check_register(0x100f,480 if case=='ethernet' else 72)
        status=yield [18,13,4,0,0]
        expect(status[2]&3,0,'underrun or busy')

def run(link,seq):
    rx=None
    while True:
        try:frame=seq.send(rx)
        except StopIteration:return
        rx=link.xfer(frame)

def save(dest,raw,case,mhz):
    dest.mkdir(parents=True,exist_ok=True)
    stem=str(dest/case)
    Path(stem+'.bin').write_bytes(b''.join(int(x).to_bytes(2,'little') for x in raw))
    write_vcd(stem+'.vcd',raw,1000/mhz,case)
    la_view.UART_CHANNELS={}
    la_view.ALWAYS_SHOWN=list(range(8))
    la_view.write_html(stem+'.html',raw,1000/mhz,CHANNELS,case)

def main():
    ap=argparse.ArgumentParser(description=__doc__)
    ap.add_argument('--esp',required=True)
    ap.add_argument('--fpga')
    ap.add_argument('--mhz',required=True,type=int,choices=(40,60))
    ap.add_argument('--case',choices=('probe','ram','all')+CASES,default='probe')
    ap.add_argument('--out',type=Path,default=Path('captures'))
    args=ap.parse_args()
    if args.case not in ('probe','ram') and (not args.fpga or args.esp.lower()==args.fpga.lower()):
        ap.error('supply separate ESP and FPGA serial ports')
    from bridge import Bridge
    import serial
    link=Bridge(args.esp)
    safe=False
    try:
        run(link,probe(args.mhz))
        print(f'PASS probe, {args.mhz} MHz profile with 64 guarded slots per machine')
        if args.case=='probe':return
        safe=True
        if args.case in ('all','ram'):
            run(link,clean())
            run(link,check_ram())
            print('PASS 128 wide words read back')
            if args.case=='ram':return
        with serial.Serial(args.fpga,1000000,timeout=0.2) as la:
            for case in (CASES if args.case=='all' else (args.case,)):
                run(link,setup(case,args.mhz))
                la.reset_input_buffer()
                la.write(config_bytes(trigger(case),True,False,0))
                la.flush()
                time.sleep(0.10)
                link.xfer(launch(case))
                raw=parse_dump(la.read,5)
                save(args.out,raw,case,args.mhz)
                validate(case,raw,args.mhz)
                run(link,finish(case))
                print('PASS',case,args.out/(case+'.html'))
    finally:
        try:
            if safe:run(link,clean())
        finally:link.close()

if __name__=='__main__':main()
