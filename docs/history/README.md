# Older versions

These pages and layout reports belong to versions before the submitted chip. They are kept as the record of how the design grew. [Every layout run](../flow_runs.md) is in one table.

| Date | Version | Files |
|---|---|---|
| 16 Dec 2026 | 1: two state machines, one shared memory of 32 words | [`799d5c8`](https://github.com/Siddhartha-1234/PIO_Architecture/tree/799d5c8) |
| 19 and 20 Dec | 2 and 2.1: 64 words for each state machine, line unit, fast reads and writes, side-set | [`4fa4bd7`](https://github.com/Siddhartha-1234/PIO_Architecture/tree/4fa4bd7), [`3a9e61a`](https://github.com/Siddhartha-1234/PIO_Architecture/tree/3a9e61a) |
| 21 Dec | 3: timers, shifters, tables and a queue route that work without a program | [`94c7ff5`](https://github.com/Siddhartha-1234/PIO_Architecture/tree/94c7ff5) |
| 22 Dec | 3.1: guards and counters | [`ef3c23d`](https://github.com/Siddhartha-1234/PIO_Architecture/tree/ef3c23d) |
| 26 Dec | 3.1 with an Ethernet unit, 60 MHz, program memory in SRAM | branch [`v3.1-sram-reg`](https://github.com/Siddhartha-1234/PIO_Architecture/tree/v3.1-sram-reg) |
| 29 Dec | 3.2: clock fractions, CRC monitor | branch [`experiment/v3.2`](https://github.com/Siddhartha-1234/PIO_Architecture/tree/experiment/v3.2) |
| 30 Dec | the submitted chip: one packet sender in place of the Ethernet unit, guards on all 64 words | [`main`](https://github.com/Siddhartha-1234/PIO_Architecture/tree/main) |
