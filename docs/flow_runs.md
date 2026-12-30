# Flow runs

One row per harden. Written by tt-flow-runner/scripts/flow_metrics.py.

| Date | Commit | Label | Clock MHz | Cells | Util % | Setup WS slow (ns) | Hold WS (ns) | Setup/Hold vio | DRC (magic/route) | LVS | Antenna | RTL | GL | Verdict |
|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|
| 2026-12-16 | no-git | first harden, basic PIO engine, 2 SMs (spi_host loop-variable fix) | 50.0 | 14337 | 17.9 | 4.30 | 0.11 | 0/0 | 0/0 | 0 | 0 | PASS | PASS | GREEN |
| 2026-12-20 | 4fa4bd7 | engine v2: 2 SMs x 64 words, line unit, fast read | 48.0 | 29146 | 39.6 | 2.70 | 0.11 | 0/0 | 0/0 | 0 | 0 | PASS | PASS | GREEN |
| 2026-12-20 | 4fa4bd7+config | engine v2, slow-signal fix (DESIGN_REPAIR_MAX_SLEW_PCT 60) | 48.0 | 29138 | 39.6 | 2.87 | 0.11 | 0/0 | 0/0 | 0 | 0 | PASS | PASS | GREEN |
| 2026-12-20 | fc1c385 | engine v2.1, first layout: 36 slew and 98 capacitance violations, not the final layout | 48.0 | 37263 | 46.1 | 1.44 | 0.10 | 0/0 | 0/0 | 0 | 0 | PASS | PASS | GREEN |
| 2026-12-20 | fc1c385+changes | engine v2.1, second layout (own ABC recipe, shared read port): setup fails at slow corner, 6 slew, not used | 48.0 | 29673 | 40.1 | -2.90 | 0.11 | 343/0 | 0/0 | 0 | 0 | PASS | n/a | RED |
| 2026-12-20 | fc1c385+changes | engine v2.1 FINAL: own ABC recipe, shared read port, setup margin 10.5, timing-driven placement, slew 75 | 48.0 | 29298 | 40.3 | 6.65 | 0.10 | 0/0 | 0/0 | 0 | 0 | PASS | PASS | GREEN |
| 2026-12-21 | 6a8359a | engine v3, full version (B2), RTL as in commit 6a8359a; 1 antenna violation | 48.0 | 42062 | 56.0 | 4.18 | 0.10 | 0/0 | 0/0 | 0 | 1 | PASS | PASS | GREEN |
| 2026-12-22 | 73b90b7+changes | engine v3, two flags registered, 10 rounds of antenna repair (RTL 36bd15b4071c6e65) | 48.0 | 41401 | 55.7 | 6.49 | 0.11 | 0/0 | 0/0 | 0 | 0 | PASS | PASS | GREEN |
| 2026-12-23 | f626804 | engine v3.1 with Ethernet, guards and counters off: setup reserve 6, hold margin 0.13, slew 82 (RTL ff0aa6da536f0da0) | 60.0 | 39961 | 53.6 | 0.42 | 0.09 | 0/0 | 0/0 | 0 | 0 | PASS | PASS | GREEN |
| 2026-12-26 | d70fad6 | engine v3.1 with Ethernet, no SRAM, tools of the GitHub job: setup reserve 8, hold margin 0.15, slew 82 (RTL ff0aa6da536f0da0) | 60.0 | 39432 | 53.9 | 0.32 | 0.02 | 0/0 | 0/0 | 0 | 0 | PASS | PASS | GREEN |
| 2026-12-26 | 205e44d | engine v3.1 with Ethernet, guards, counters and SRAM with a register: setup reserve 3, hold margin 0.3, slew 50 (RTL f0966f334dc76d54); DRC from the precheck | 60.0 | 40587 | 54.4 | 0.20 | 0.06 | 0/0 | 0/0 | 0 | 0 | PASS | PASS | OPEN: 4 slew |
| 2026-12-30 | 3af9a2d | shared path: packets from the line unit, guards on 64 words in 4 SRAMs, SRAM inputs on the falling clock edge, shorter SRAM clock, router reserve 2 % (RTL a65dbc5860f402ba); DRC from the precheck | 60.0 | 44752 | 61.6 | 1.41 | 0.07 | 0/0 | 0/0 | 0 | 0 | PASS | PASS | OPEN: 33 slew, 3 capacitance |
