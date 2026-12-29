"""TI TLC5947 LED driver demo. A serial program only, no dedicated RTL.
https://www.ti.com/lit/ds/symlink/tlc5947.pdf
"""
from pio_asm import (jmp, mov, out, set_, SET_PINS, SET_EXECCTRL, SET_PC, SET_WRAP, SET_CLKDIV,
                     execctrl, pin_bases, wrap)
from packet_image import pair

def image():
    # JC1 data, JC2 SCLK and JC3 XLAT. Write channel 23 first down to channel 0.
    # The 12-bit test value equals the channel number. X counts bits, Y counts channels.
    program=[set_('pins',0), set_('y',23), mov('osr','y'), out('null',4),
             set_('x',11), out('pins',1), set_('pins',1), set_('pins',0),
             jmp(5,'x--'), jmp(2,'y--'), set_('pins',2,d=3), set_('pins',0), jmp(12)]
    settings=[(SET_PINS,pin_bases(out_base=8,set_base=9)),
              (SET_EXECCTRL,execctrl(set_count=2,out_shr=0)),(SET_CLKDIV,3),
              (SET_WRAP,wrap(0,12)),(SET_PC,0)]
    return ([[1,0x40+i,*pair(w)] for i,w in enumerate(program)] +
            [[2,0,s,*pair(v)] for s,v in settings])

def decode(samples):
    bits=[]
    latches=[]
    for before,now in zip(samples,samples[1:]):
        if now&2 and not before&2:
            if now&4 or (now^before)&1: raise ValueError('data setup or XLAT during shift')
            bits.append(now&1)
        if now&4 and not before&4: latches.append(len(bits))
    if len(bits)!=288 or latches!=[288]:raise ValueError((len(bits),latches))
    values=[int(''.join(map(str,bits[i:i+12])),2) for i in range(0,288,12)]
    if values!=list(range(23,-1,-1)): raise ValueError(values)
    return values
