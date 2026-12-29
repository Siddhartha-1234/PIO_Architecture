"""Shared by the ESP32 host and RTL tests. All protocol constants live here."""
import zlib

def pair(w):
    return [w >> 8, w & 255]

def cfg(address, word):
    return [0x11, *pair(address), *pair(word)]

def words(data):
    return [int.from_bytes(data[i:i+2], 'little') for i in range(0,len(data),2)]

def packet(data, *, prefix=b'', total=None, polynomial=0x04c11db7, seed=0xffffffff,
           width=32, complement=True, half=3):
    if total is None:
        total = len(data)
    if len(prefix) not in range(0,9,2) or not 1 <= len(data) <= total <= 8191 or not 1 <= width <= 32:
        raise ValueError('unsupported packet geometry')
    # Source 3. CRC state MSB is emitted first, after processing the LSB-first stream.
    protected = [13,0,0,8*total,polynomial & 65535,polynomial>>16,seed & 65535,seed>>16]
    trailer = 0xc000 | (int(complement)<<13) | 9<<8 | (len(prefix)//2)<<5 | (width-1)
    tx = [0x1b, half, 15, 8, 0, trailer, (len(data)+1)//2, *words(prefix)]
    return ([cfg(0x1002+i,v) for i,v in enumerate(protected)] +
            [cfg(0xd00+i,v) for i,v in enumerate(tx) if i!=4] + [cfg(0,1)])

HEADER = bytes.fromhex('ffffffffffff 020000000001 88b5')
PREAMBLE = b'\x55'*7 + b'\xd5'

def ethernet(data,half=3):
    if not 14 <= len(data) <= 1514:
        raise ValueError('14..1514 bytes before FCS')
    body=data.ljust(60,b'\0')
    return packet(data,prefix=PREAMBLE,total=len(body),half=half),PREAMBLE+body+zlib.crc32(body).to_bytes(4,'little')

def samples(wire,half=3):
    # Two digital output levels 01 and 10. No special marker between fields.
    return [v for b in wire for k in range(8) for v in ((2,1) if b>>k&1 else (1,2)) for _ in range(half)]
