> **Old version.** This page describes V3.2, the version before the submitted chip. The submitted chip has no Ethernet receiver. For the chip in this repository start at the [README](../../README.md).

# V3.2 simultaneous Ethernet transmit and receive

The digital Ethernet block has eight 16-bit FIFO words in each direction. A 10 Mbit/s wire uses one 16-bit word per 1.6 µs, or 96 cycles at 60 MHz. A full FIFO holds only 12.8 µs. Management SPI uses 7.5 MHz with four data wires in the payload phase. Both directions share this link.

## What failed

The earlier standalone test (`run_eth.py`) estimates host time and allows a queue operation as soon as a word is available. The new full-chip test (`test_eth_duplex.py`) drives the SPI pins and reads the actual response. A write includes a free-space response per word. A read starts with a count of zero through eight. Reading a longer burst can require several count nibbles, including a zero while another word is arriving.

An important failure occurs when the read ends at the first zero. At an RX offset of 288 core clocks the host collected 15 of the expected 760 words and status 0x0601 indicated a bad frame and overflow. The transmitter still produced a valid frame. Raising CS forced the host to pay for the next command header before it could collect more receive data.

## The host change

1. Preload a length word and four payload words. Enable TX and RX together. The simulation times the host service schedule from the first observed TX activity.
2. Start the first write at clock 525. Schedule another pair of transfers every 960 clocks for 10-word bursts.
3. Send 0x1C and SM0 over MOSI, then one 16-bit word per four SCK. Observe MISO credit. If the reported credit is zero the word was refused. Retry in the next burst.
4. Release CS and allow the two-SCK turnaround budget including CS hold. Use 0x1D with SM0 to read the peer frame.
5. When the returned count is zero, keep CS low if the schedule has time for one count and at least one word, five SCK. Read the next count. Finish the transaction in time for the next scheduled write.
6. Check the received bytes, FCS, status word and sticky errors. Decode the transmitted pair independently and compare against the original payload and a CRC from Python zlib.

No chip logic changed. This algorithm is a simulation host. A physical host would need deterministic scheduling, accurate knowledge of frame start and hardware support for changing direction during an SPI transaction. The experiment aligns stimulus to the chip clock. It gives no margin guarantee for asynchronous SPI, oscillator drift, software jitter or a physical cable.

## Single-frame results

Each test sends an independent 1,514-byte frame in each direction before FCS. The transmitter accepts 758 words including the length. The receiver returns 760 words including FCS and status.

| Burst size | Gap in SCK | Stop on empty | Retry in time remaining |
|---|---:|---:|---:|
| 8 | 4 | 0/1 | 0/1 |
| 10 | 4 | 0/1 | 0/1 |
| 10 | 2 | 6/12 | 12/12 |
| 11 | 4 | 1/3 | 3/3 |

The matched 10-word, two-SCK comparison used RX start offsets 0, 96, 195, 288, 320, 390, 480, 576, 672, 768, 864 and 959 core clocks. The 11-word comparison used 0, 195 and 390. Single-case rows use offset zero. At 10 words, two 16-clock headers plus 80 payload clocks and four gap clocks use 116 out of 120 SCK. Only four remain for all the read count nibbles. At a four-SCK gap none are left. A longer burst alone cannot guarantee progress because the FIFO can refuse words.

## Reproduce in the configured environment

Run from the V3.2 test directory. The first command deliberately reproduces a failure. Keep the two results in separate XML files.

~~~bash
source ~/ttsetup/env.sh
POLL_EMPTY=0 PHASE=288 make -B SRAM=yes FST=-none COCOTB_TEST_MODULES=test_eth_duplex COCOTB_RESULTS_FILE=first_zero.xml
POLL_EMPTY=1 PHASE=288 make -B SRAM=yes FST=-none COCOTB_TEST_MODULES=test_eth_duplex COCOTB_RESULTS_FILE=retry.xml
~~~

The experiments are optional and separate from the original 135-case inventory. Each experiment requires the 60 MHz V3.2 Ethernet configuration.

## Back-to-back full-size frames

The train test (`test_eth_train.py`) overlaps the last three TX payload words with the next packet's length and first four data words. It adds two receive service windows during the gap and next preamble to collect FCS and status. The peer supplies an exact 576-clock gap. TX uses 577 clocks including its idle-state transition.

At offsets 0, 288 and 959, three frames per direction passed each time. A separate 12-frame run at offset 288 received 9,120 words exactly, with valid transmitted FCS, all expected bytes in both directions and no overflow or underrun. Status 0x800C reports link and 12 frames. This is a finite RTL test through the quad SPI pins with the IHP memory model. A physical peer, continuous traffic with arbitrary host pauses and clock drift remain unverified.

~~~bash
# From test/
FRAMES=12 PHASE=288 make -B SRAM=yes FST=-none COCOTB_TEST_MODULES=test_eth_train
~~~
