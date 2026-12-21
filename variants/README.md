# Trials 11 to 16

Each one is built and tested alone. None of them is in the submission sources (`src/`): a generator script writes a changed copy.
The numbers and the decision for each are in `docs/variants.md`.

| Plan item | Folder | Run |
|---|---|---|
| 11 CRC-32 | `crc32/` | `run_trial.sh crc32 crc_stream test_crc_stream crc_stream.v` |
| 12 256 words of RAM per state machine | `sram256/` | `chip_trial.sh sram256 make_sram.py test_sram "test test_line test_v21 test_random test_v3 test_v3_fabric"` |
| 13 clock gating | none: a setting of the layout flow | `SYNTH_CLOCKGATE_MIN_WIDTH`, see `docs/variants.md` |
| 14 queues with latches | `latch_fifo/` | `latch_fifo/prove.sh 3` (equivalence for any length) |
| 15 A four data wires | `quad_spi/` | `chip_trial.sh quad_spi make_quad.py test_quad "..."` |
| 15 B SCK clock domain | `async_spi/` | `run_trial.sh async_spi spi_async test_spi_async spi_async.v` |
| 16 trace memory | `trace/` | `run_trial.sh trace trace test_trace trace.v` |
