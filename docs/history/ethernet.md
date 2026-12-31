> **Old version.** This page describes the versions 3.1 and 3.2. The submitted chip sends Ethernet frames in another way and has no Ethernet receiver. For the chip in this repository start at the [README](../../README.md).

# 10BASE-T (block `eth10`, page 0E, 60 MHz version only)

Simulated in RTL and on the layout netlist. **Nothing here has been connected to a real cable, transformer, network card or switch, and there is no FPGA result.** Layout results are in `flow_runs.md`.
A bit is 100 ns = 6 clocks, so the block works only with a 60 MHz clock (at least 100 ppm, as Ethernet asks).

## What it does
**Transmit.** Takes frames from one TX queue. First word: number of bytes (1 to 1514, without FCS). Then the bytes from the destination address on,
two in a word, low byte first on the wire (odd length: the high byte of the last word is ignored). Hardware adds 7 x 55, D5, zeros up to 60 bytes, the FCS (CRC-32),
TP_IDL (high for 300 ns) and the gap (96 bits from the end of the FCS). Idle: both outputs low. A 100 ns link pulse goes out every 17.5 ms.
- Queue empty inside a frame: the frame ends at once with a wrong FCS, `err` pulses, the underrun flag is set. The host must still deliver the rest of that frame:
  the block throws those words away and then expects the next length word.
- Length 0 or above 1514: nothing is sent, the stop flag is set and the transmitter waits for `abort` (the queue can no longer be trusted; clear it too).
- `abort` in a frame: outputs low at once, the rest is forgotten. Clear the TX queue with it, or the old words are read as lengths.

**Receive.** One input pin, taken behind two flip-flops and before the glitch filter. An edge 5 to 9 clocks after the last bit edge is the next bit, an earlier one is
the boundary between two bits, 10 clocks without a bit are the end. After 55 D5 all bytes including the 4 FCS bytes go into the RX queue, then one status word:

| Bit | Status word in the RX queue |
|---|---|
| 15 | good: nothing below is set |
| 14 | the RX queue was full, words of this frame are lost. The count and the FCS result are still right |
| 13 | FCS wrong, or the frame did not end on a byte |
| 12 | length not 64 to 1518 |
| 11 | at least one frame was missed before this word was written (it alone does not clear bit 15) |
| 10:0 | bytes received, FCS included |

The status word looks like data. The host finds it with `frame_end` (pulse when it is written) or the frame counter in the status register; it is then the newest word in the queue.
The next frame can bring its first word about 17 us after the end of this one.

**Link.** Two signs of life (link pulse or frame) make `link_ok`. It drops 87 to 105 ms after the last one.

**Not supported:** half duplex (no carrier sense before sending, no collision detection, no back-off, no jabber timer), so use a full-duplex partner: a switch port set to
10 Mbit/s full duplex by hand. The block sends plain link pulses, no auto-negotiation; a partner that negotiates normally assumes *half* duplex then
(from memory). It may then report collisions when both send at once. Also no address filter, no automatic detection of a swapped RX pair, no 100BASE-TX.
`freeze` holds back new frames only: a running frame is finished, because a line that stands still is not legal on a transformer.

## Registers
| Address | Bits |
|---|---|
| 0E00 | 0 transmit on, 1 receive on, 2 invert the receive pin, 3 each frame waits for a `kick`, 4 TX queue, 5 RX queue |
| 0E01 | 4:0 pin TX+, 9:5 pin TX-, 13:10 receive input (0-7 = pins 0-7, 8-12 = pins 15-19) |

Impossible pins (equal, or not 0 to 14) are refused at commit. Do not use pins 5 to 7: the four-wire host link borrows them. The block cannot check this.

Status register `status`: 15 link good, 14 signal on the line, 13 sending, 12 underrun, 11 stopped by a bad length, 10 bad frame received, 9 frame lost or cut by a full queue,
8 throwing a cut frame away, 7:4 zero, 3:0 frames received (counts round). 12, 10, 9 and 3:0 are cleared by `zero`; 11 by `abort`.

## Can the host keep up?
Four-wire link, SCK = 60 MHz / 8 = 7.5 MHz, 8-word queues. The line needs one word per 1.6 us = 12 SCK. Commands `1C` / `1D` need 16 / 17 SCK (first count nibble included) and then 4 SCK a word.

| Use | Calculation | Verdict |
|---|---|---|
| One direction, 8 words per transaction | 16 + 32 + 4 SCK gap = 52 of 96 SCK | holds, 54 % of the bus |
| Both directions, 8 words | 33 + 64 + 8 = 105 of 96 SCK | **does not hold** |
| Both directions, 11 words (the queue moves on during the burst) | 33 + 88 + 8 = 129 of 132 SCK; each queue is left alone for 85 SCK = 7.1 of its 8 words | only on paper: 98 % of the bus, about 1.4 us of reserve |

So: steady 10 Mbit/s in one direction yes; both directions at full rate at once **should be counted as no**, because the host may never pause for more than about 1 us.
Both ways at a lower average rate still needs the host to serve every word of a running frame in time, because the chip stores only 16 bytes per direction.

## External parts (values from memory, NOT checked against a data sheet or tried; check before building)
- RJ45 jack with 10BASE-T transformers (many 10/100 jacks have 1:1 on both sides, which suits RX; classic 10BASE-T transmitters use a step-up on TX when driven from 3.3 V).
- TX: the standard asks for 2.2 to 2.8 V peak on the 100 ohm pair. Chip pins should not drive that directly: use a fast 3.3 V buffer or line driver on TX+ and TX-, each with
  a series resistor of about 50 ohm at 1:1 (gives only about 1.6 V peak: may work on a short cable, but is below the standard). Idle is both low, 0 V differential.
  The block has no pre-emphasis and no output filter, so the signal shape does not meet the standard's templates.
- RX: 100 ohm termination across the transformer, bias to mid-supply, then a fast comparator or a 3.3 V RS-485 / LVDS receiver (at least 20 Mbit/s, short and equal delays for both edges)
  to one 3.3 V logic pin. Give it a small offset, so that a quiet line reads low; noise on a quiet line would be taken as edges.
- 60 MHz clock from a crystal oscillator within 100 ppm.

## Simulated (`python3 test/unit_eth/run_eth.py`, own Python model of the line, FCS from zlib; never a loopback)
- TX: 1, 2, 59, 60, 61, 64, 101, 1513 and 1514 bytes back to back; preamble, padding, FCS, TP_IDL, gap, idle level; decoding with the wrong Manchester polarity fails, as it must.
  Underrun with recovery, impossible length, abort, kick, link pulses (17.5 ms).
- RX: 64 to 1518 bytes, odd lengths, gaps of 9.6 and 4.7 us, +-100, 200 and 1000 ppm, inverted pin, FCS error, 34 and 1604 bytes, overflow and missed frame, each followed by a good frame; link good and lost.
- Jitter with 1518 bytes and 100 ppm: every edge moved at random by up to +-8 ns passes (4 of 4 frames), +-9 ns fails (1 of 4). The limit is half a clock per edge, because each interval is measured
  from the last edge. This also bounds unequal rise and fall delays. The standard asks a receiver for more (from memory, about +-13.5 ns), so long cables are **not** covered.
- Both directions at once.

In the whole chip (`test/test_eth.py`): a short frame sent with padding, FCS and gap; frames received with a good and a wrong FCS; impossible settings refused.

Not simulated: gate level, metastability, analogue line shapes, noise on a quiet line, `freeze`, `clear` and disarming in a frame.
