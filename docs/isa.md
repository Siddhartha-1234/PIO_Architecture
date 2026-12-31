# Instruction set

Each of the two state machines runs its own program of up to 64 words. A word has 32 bits: the instruction (lower half) and its **guard** (upper half).
A program without guards is a list of 16-bit words, and every upper half is 0.

You normally write the text on this page and let the compiler make the words ([language guide](v3c.md)). The settings of a state machine (pins, clock divider, wrap,
error address, line unit) are in the [datasheet](info.md).

```text
 31    28 27 26 25    22 21 20 19 18 17 16 | 15  13 12     8 7            0
+--------+-----+--------+--+--+-----+-----+-------+--------+--------------+
| guard  |false| time   |C |R |timer|count| opcode| delay  | arguments    |
+--------+-----+--------+--+--+-----+-----+-------+--------+--------------+
```

## Registers of a state machine

| Name | Bits | Use |
|---|---|---|
| X, Y | 16 | work registers. `jmp x--` and `jmp y--` count down |
| OSR | 16 | output shift register: `pull` fills it, `out` empties it |
| ISR | 16 | input shift register: `in` fills it, `push` empties it |
| PC | 6 | address of the next instruction |
| TX queue, RX queue | 8 words of 16 | to and from the host |
| CRC | 1 to 16 used | [CRC unit](info.md) |

## The lower half: eight instructions

| Opcode | Instruction | Arguments, bits 7:0 |
|---|---|---|
| `000` | `jmp [condition] label` | 7:5 condition, 4:0 address |
| `001` | `wait` | 7 level, 6:5 source, 4:0 index |
| `010` | `in source n` | 7:5 source, 4:0 number of bits (0 = 16) |
| `011` | `out destination n` | 7:5 destination, 4:0 number of bits (0 = 16) |
| `100` | `push`, `pull` | 7 pull, 5 wait if full or empty, 4 with time limit |
| `101` | `mov destination, source` | 7:5 destination, 4:3 operation, 2:0 source |
| `110` | `irq`, `error`, `report`, `ldi`, CRC and line commands | see below |
| `111` | `set destination value` | 7:5 destination, 4:0 value |

### Codes

| Code | `jmp` condition | `in` source | `out` destination | `mov` destination | `mov` source | `set` destination |
|---|---|---|---|---|---|---|
| 0 | always | `pins` | `pins` | `pins` | `pins` | `pins` |
| 1 | `!x` | `x` | `x` | `x` | `x` | `x` |
| 2 | `x--` | `y` | `y` | `y` | `y` | `y` |
| 3 | `!y` | `null` | `null` | - | `null` | - |
| 4 | `y--` | `line` | `pindirs` | - | `crc` | `pindirs` |
| 5 | `x!=y` | `status` | `pc` | `pc` | `status` | - |
| 6 | `pin` | `isr` | `isr` | `isr` | `isr` | - |
| 7 | `!osre` | `osr` | `line` | `osr` | `osr` | - |

- `x--` and `y--` test for "not 0", then count down.
- `jmp pin` looks at the pin of setting 2, or at the end of the line state (setting 5).
- `!osre`: the OSR still has bits to send.
- `mov` operation: 0 as it is, 1 `~` inverted, 2 `::` bits reversed, 3 both.
- `in status`: {receive queue full, transmit queue full, transmit queue empty, IRQ 1, IRQ 0}. `mov` from `status`: all ones if the transmit queue is empty.
- `in line n` and `out line n` move bits through the line unit: it recovers or makes the bit clock and does NRZI, bit stuffing and the CRC.

### `wait`

| Source | Waits for |
|---|---|
| 0 `gpio PIN` | the level of any pin |
| 1 `pin n` | the level of the pin n places after the first input pin |
| 2 `irq n` | an IRQ flag. Waiting for 1 clears it |
| 3 events | index 0 `wait change`: one of the watched pins changed. X = {level, pin number}. Index 1 `wait bit`: the next bit of the line unit. Index 2 `clear_events`: forget what was seen, does not wait |

Bit 4 of the arguments is the time limit (`timed`) for every source except `gpio`: after the number of ticks in setting 7 comes error 1.

### Opcode `110`

| Bits 7:5 | Text | Effect |
|---|---|---|
| `000`, `001` | `irq n`, `irq wait n` | set flag n; `wait`: until somebody has cleared it |
| `010` | `irq clear n` | clear flag n |
| `100` | `error n` | stop and report code n |
| `101` | `report n` | report code n and go on |
| `110` | `crc start`, `crc check`, `line rx`, `line tx` | bits 1:0 = 0 to 3. `crc check` raises error 2 if the CRC is wrong |
| `111` | `ldi register value` | loads the next program word into X, Y, ISR or OSR (bits 1:0). Two words, two ticks |

## Time

- One instruction takes one **tick**. A tick is one clock (16.7 ns) or any longer time, also with a fraction ([clock divider](shared.md#clock-divider)).
- The delay field adds 0 to 31 ticks after the instruction.
- With **side-set** on (setting 15), bit 11 is the level that a chosen pin takes when the instruction starts. The delay is then 0 to 15.
- In long-jump mode (setting 5), bit 12 of a `jmp` is address bit 5: it reaches all 64 words and can delay 0 to 15 ticks, or 0 to 7 with side-set.
- An instruction that waits starts its delay after it has finished.
- **The program is in SRAM, which is read one clock ahead.** The next address and the wrap cost nothing. A taken jump, a computed jump, an error handler
  and a skipped `ldi` cost one more clock, but only if the tick is one clock and the jump has no delay.

## The upper half: guards

A guard decides whether the instruction may start. It looks at a **row**: a combination of up to eight events that you choose from 64 (pin edges, timers, queues,
counters, compare units, the end of a packet, IRQ flags; [list](v31.md#events)).

| Bits | Field | Meaning |
|---|---|---|
| 31:28 | row | 0 = always true. 1 to 7 = rows of the guard table, shared by both state machines |
| 27:26 | if the row is false | 0 wait, 1 skip the instruction, 2 wait at most the time limit (then error 7), 3 error 8 at once |
| 25:22 | time limit | one of four values, in ticks |
| 21 | C, consume | the events are used up when the instruction starts, so each one counts once |
| 20, 19:18 | R, timer | start a timer again when the instruction has finished |
| 17:16 | count | auxiliary counter: 1 up, 2 down, 3 back to 0 |

While an instruction waits for its guard, nothing of it happens, not even its side-set. The guard is asked once. After that the instruction can
wait for its own reasons (a queue, a pin) without asking again.

In the text, `guard=` writes the row, the action, the time limit and `consume`, and `do=` the timer restart and the counter ([guards in a program](v3c.md)).

## Errors

An error stops the state machine and keeps the code and the address, or jumps to the error handler (setting 5 bit 3, address in setting 6).

| Code | Cause |
|---|---|
| 1 | time limit of a `timed` instruction |
| 2 | wrong CRC |
| 3, 4 | line unit: wrong bit stuffing; a bit was lost because the program was too slow |
| 5, 6 | line unit, compared with the bus: sent 1 but read 0 (another sender won); sent 0 but read 1 |
| 7, 8 | guard: time limit; false but must be true |
| 1 to 31 | also free for `error n` and `report n` |

## Examples

Without side-set:

| Text | Word |
|---|---|
| `jmp 5` | `0005` |
| `jmp x-- 5 [6]` | `0645` |
| `wait 0 gpio 15` | `200F` |
| `wait 1 pin 0 timed` | `20B0` |
| `wait change` | `20E0` |
| `wait bit timed` | `20F1` |
| `in pins 1` | `4001` |
| `in null 8 [3]` | `4368` |
| `out pins 1` | `6001` |
| `out x 16` | `6020` |
| `out line 8` | `60E8` |
| `push` | `8020` |
| `pull noblock` | `8080` |
| `mov isr ::x` | `A0D1` |
| `mov y ~pins` | `A048` |
| `irq 1` | `C001` |
| `irq clear 0` | `C040` |
| `error 9` | `C089` |
| `crc check` | `C0C1` |
| `ldi y 1000` | `C0E1 03E8` |
| `set pins 1 [31]` | `FF01` |
| `set pindirs 0` | `E080` |

With guard row 1:

| Text | Word |
|---|---|
| `in pins 1 guard=1` | `10004001` |
| `in pins 1 guard=1:consume` | `10204001` |
| `set pins 1 guard=1:skip` | `1400E001` |
| `set pins 1 guard=1:fault` | `1C00E001` |
| `in pins 1 [2] guard=2:5` (at most 5 ticks) | `28004201` |

A whole program is in the [datasheet](info.md) (UART in seven words).

## Checked against

The decoder is `src/pio_sm.v`, the guard unit `src/guard_unit.v`. The words above were made by the compiler, and the test bench has a second encoder, `test/pio_asm.py`.
`test/test_random.py` compares random programs with a Python model of this instruction set in every clock.
