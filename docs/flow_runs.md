# Flow runs

One row per harden. Written by tt-flow-runner/scripts/flow_metrics.py.

| Date | Commit | Label | Clock MHz | Cells | Util % | Setup WS slow (ns) | Hold WS (ns) | Setup/Hold vio | DRC (magic/route) | LVS | Antenna | RTL | GL | Verdict |
|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|
| 2026-12-16 | no-git | first harden, basic PIO engine, 2 SMs (spi_host loop-variable fix) | 50.0 | 14337 | 17.9 | 4.30 | 0.11 | 0/0 | 0/0 | 0 | 0 | PASS | PASS | GREEN |
| 2026-12-20 | 4fa4bd7 | engine v2: 2 SMs x 64 words, line unit, fast read | 48.0 | 29146 | 39.6 | 2.70 | 0.11 | 0/0 | 0/0 | 0 | 0 | PASS | PASS | GREEN |
| 2026-12-20 | 4fa4bd7+config | engine v2, slow-signal fix (DESIGN_REPAIR_MAX_SLEW_PCT 60) | 48.0 | 29138 | 39.6 | 2.87 | 0.11 | 0/0 | 0/0 | 0 | 0 | PASS | PASS | GREEN |
