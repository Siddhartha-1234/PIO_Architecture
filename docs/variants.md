# Trials 11 to 16: numbers and decisions (21 Dec 2026)

Areas: Yosys, typical corner, before layout. None of these is in the submission sources.

| Item | Result | Decision |
|---|---|---|
| 11 CRC-32 | Works (check value CBF43926, zlib, all widths 1 to 32). 4,750 um2 for any polynomial, 2,930 um2 for CRC-32 only | Not in: no protocol of ours needs it |
| 12 256 words of SRAM per state machine | Works; the RAM is addressed with the next PC, so programs keep their timing. Two macros 56,000 um2 against 156,000 um2 for 2 x 64 words of flip-flops. Old tests: 4 differ on purpose (memory not cleared by reset, 256 in the capability table, wider breakpoints, one more register word). **The random test is not adapted yet and fails**: it writes program memory of a running machine. No layout, no timing with the macro | Best candidate for a next chip. Not in: macro placement, power and timing unproven |
| 13 clock gating (`SYNTH_CLOCKGATE_MIN_WIDTH` 8, cell `lgcp_1`) | Synthesis only: V3 465,767 instead of 537,909 um2 (-13 %), v2.1 324,590 instead of 385,659 um2 (-16 %) | Not in: clock tree, hold and wake-up untested. Fallback if area becomes a problem |
| 14 queues with latches | Proven equal to `fifo.v` for any sequence. 9,350 instead of 10,575 um2 per queue (-12 %) | Not in: small gain, hold risk |
| 15 A four data wires (command `1C`) | Works with all old tests. 8 words in 8.3 us instead of 24.3 us (2.9 times). Costs 3 pins while in use | Not in: the loader's bursts are fast enough so far |
| 15 B SCK clock domain (command `1D`) | Works from 3 to 90 MHz SCK at any phase, cut frames included. 15,800 um2, second clock to constrain. No answers while writing | Not in: same reason, and clock crossing risk |
| 16 trace memory 64 x 16 | Works. 91,400 um2 with flip-flops | Not in: too big. The FPGA has its own analyzer |
