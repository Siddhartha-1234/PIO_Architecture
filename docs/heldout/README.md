# Held-out peripheral: SSI absolute encoder

The V3 blocks were fixed first. Then this protocol, which is on none of our lists, was described, compiled and tested. **No RTL was changed for it.**

## 1. Request, in plain words
"Read a 13-bit SSI absolute encoder every 100 us and give me the positions."

## 2. Constraints that were extracted

| Constraint | Value | From | Checked by a person? |
|---|---|---|---|
| Clock idle level | high | general SSI practice | **no: needs the data sheet of the real part** |
| First falling edge freezes the position, data changes on rising edges, highest bit first | | general SSI practice | **no** |
| Bits, code | 13, Gray | the request / common for this class | **no** |
| Clock rate | 500 kHz (typical range 100 kHz to 2 MHz) | general SSI practice | **no** |
| Rest between readings | more than 25 us (monoflop 10 to 25 us) | general SSI practice | **no** |
| Levels | real encoders use RS-422: a transceiver is needed | general SSI practice | **no** |

There was no data sheet for this exercise, so there are no page numbers. Before a real encoder is connected, a person must fill in the last column.

## 3. The description
`examples/ssi_encoder.v3`: one timer in mode 2 (clock idles high, samples on the falling edge), one receiving shifter of 14 bits, one deadline.
14 and not 13 bits: the first falling edge comes before the first data bit, so the first sample is the idle level.

Rejected alternatives: `bits=13` (loses the last bit), mode 3 (samples while the data changes), a state machine program (works, but the period
would depend on the program; the deadline has no drift).

## 4. Result (simulation)
`test/test_heldout.py`: an encoder model written from the rules above, five positions, all read right; the period is exactly 4800 clocks.
Gray to binary is done by the host. A missing encoder reads as all ones.

**The exercise found one real mistake, in our software:** `loader.read()` stopped at the first "queue empty" and lost a word that arrived later
in the same SPI transaction. The earlier tests had never read while words were arriving.

## 5. Not done
No real encoder, no board capture.
Written by an AI assistant (Claude) in one session: description, model and test. The compiler, checker and simulation that judged it are deterministic.
The same assistant wrote the model and the description, so a shared misunderstanding of SSI would not show here.
