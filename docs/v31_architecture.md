# V3.1 architecture guide · Guarded PIO and enhanced FlexIO

**Protocol emulator ASIC · IIT Gandhinagar · 22 December 2026**

**Design status** — This document defines one proposed V3.1 architecture. All features below belong to the same design. The [V3 source](../PIO_Architecture/src/) at `94c7ff5` and [FPGA lab](../FPGA_PIO_V3/proto_lab/) at `0b12be3` are the reference implementations for V3. V3.1 has no RTL, bitstream, measured timing or silicon area result yet. The new field meanings, resource counts and examples below are design choices. The V3 loader cannot consume them.

[Architecture](#architecture) · [Resources](#resources) · [Instruction encoding](#instruction-encoding) · [Guards](#guards) · [FlexIO](#flexio) · [Routing](#routing) · [Pins and faults](#pins-and-faults) · [Host and compiler](#host-and-compiler) · [Examples](#examples) · [Protocol coverage](#protocol-coverage) · [Cost](#cost)

## Architecture

**The chip can wait for a condition, perform an operation at a controlled time and pass the result to another protocol without asking the host to copy each word.** The SPI host supplies a program, hardware settings or both. The same silicon can take on a different protocol when those settings change.

A PIO state machine (SM) follows a program counter. A guard determines when its current instruction may start. The FlexIO sequencer independently selects configured hardware actions when events occur. The router transports payloads between endpoints. These three functions can run concurrently when their resource assignments permit it.

```text
                              MANAGEMENT SPI HOST
                          program • configure • observe
                                       │
                         Host interface and readback
                                       │
               ┌───────────────────────┴───────────────────────┐
               ▼                                               ▼
       Two program memories                         Configuration memory
        64 × 32 bits each                     guards • events • resources • routes
               │                                     │                │
               ▼                                     ▼                ▼
    ┌────────────────────────┐             ┌──────────────────────────────────┐
    │ GUARDED PIO            │◄── events ─►│ ENHANCED FLEXIO                  │
    │ SM0 and SM1            │             │ Transaction sequencer            │
    │ Guard match per SM     │             │ Condition matching and routing  │
    │ PC, X, Y, ISR, OSR     │             └────────┬───────────────┬─────────┘
    │ Instructions, side-set │                      ▼               ▼
    │ Line coding, recovery  │             ┌────────────────┐ ┌────────────────┐
    └──────────┬─────────────┘             │ TIMING         │ │ DATA           │
               │                           │ Timers         │ │ Shifters       │
               │                           │ Fractional tick│ │ CRC and parity │
               │                           │ Pulse TX / RX  │ │ Manchester     │
               │                           │ Edges, counters│ │ NRZI, stuffing │
               │                           │ Deadlines      │ │ Parallel input │
               │                           │ Timestamps     │ │ Comparators    │
               │                           └────────┬───────┘ └───────┬────────┘
               │                                    └────────┬────────┘
               ▼                                             ▼
     ┌────────────────────────────────────────────────────────────────────────┐
     │ RX and TX FIFOs ↔ autonomous router ↔ packing and unpacking             │
     │ Direct word forwarding or buffered frame validation, commit or discard │
     └────────────────────────────────────────────────────────────────────────┘

        Both engines connect directly to the pin interface for bit timing
         GPIO ownership ↔ output enable / synchronization / glitch filters
                                       ↕
                                 Physical pins
```

The drawing separates control, payload and pin activity. An incoming bit reaches the selected receiver through the pin interface. Once assembled, a word enters a queue. The router can move that word to a transmitter, which generates a new waveform using its own timing. A GPIO edge, timer or side-set operation can reach a pin without passing through the router.

| Operating mode | Who controls the pins and timing? | Role of the host |
|---|---|---|
| Legacy PIO | The original eight instruction families and per-SM line units. Upper instruction halves are zero. | Loads original programs and transfers data. |
| Guarded PIO | SM0 and SM1 issue instructions when their selected conditions hold. | Defines conditions and fault policy alongside the program. |
| FlexIO only | Timers, shifters, logic and the transaction sequencer operate with both SM run bits clear. | Configures the hardware. May supply or drain payloads. No per-edge or per-phase commands. |
| Hybrid | PIO handles decisions or unusual framing. FlexIO handles regular timing, coding or capture. | Assigns resources and routes. Can remain idle during a self-contained exchange. |

FlexIO-only operation and host-independent operation are separate capabilities. A FlexIO receiver can still fill its FIFO and require a host read. A hybrid bridge can run without host traffic when its destination keeps up.

## Resources

The central counts below define the proposed full configuration. Counts with no prior dedicated block describe new hardware functions. A count of four timers does not imply four independent full-duplex links.

| Resource | V3 reference | V3.1 proposal and purpose |
|---|---|---|
| PIO | 2 SMs, each 64 × 16 | 2 SMs, each 64 × 32. Six-bit PC and 16-bit working registers retained. |
| Guard hardware | Instruction-specific tests | 16 shared guard IDs, 16 selected event inputs, two SM matchers and two sequencer condition evaluations. |
| Guard timeouts and actions | One SM time limit per SM | 16 shared timeout presets, one elapsed counter and one independent 16-bit auxiliary counter per SM. |
| Transaction control | Trigger connections | One independent 16-state sequencer, two ordered transition choices per state. Individual timers and shifters can run without it. |
| Timers and deadlines | 2 timers, 1 deadline | 4 configurable timers with integer and fractional periods, 2 periodic deadline engines. |
| Shifters | 2 serial | 4 independently assigned 1–16-bit shifters. One capture path also accepts 2, 4 or 8 simultaneous input bits. |
| Pulse processing | Edges and a latest timestamp | 2 pulse measurement/decoder channels with an 8-entry shared capture FIFO, 2 data-dependent pulse generators. |
| Events and logic | 8 edge channels, 4 four-input LUTs | Retain both, add event selection, pending flags, overflow reporting and 2 general 16-bit event counters. |
| Comparisons | 2 masked matches | 4 configurable comparison channels, each selectable as masked equality or numerical comparison with persistence and hysteresis. |
| Line processing | Two SM line units | Keep both. Expose each to a fabric stream through an exclusive owner selection. Add parity and one shared Manchester encoder/decoder. |
| Payload queues | 2 TX and 2 RX, 8 × 16 each | Retain the four queues and add packing, valid-byte information, frame boundaries and configurable service thresholds. |
| Frame storage | Direct word routing | One shared 16 × 16-bit validation buffer for a single bounded frame up to 32 bytes. |
| Physical I/O | 20 protocol pins, dedicated SPI | Unchanged pin budget and separate host bus. One system clock, nominally 48 MHz. |

**Why these counts?** A full-duplex SPI controller needs two shifters and one timer including CS. Two such links use all four shifters and both TX/RX queue pairs. Their two remaining timers can generate timing references or alarms. A second independent multistep protocol may still require PIO because there is only one transaction sequencer. The [V3 compiler experiment](resource_review/allocation.txt) ran out of shifters on the third allocation. The other proposed counts are engineering choices, without a claim of optimality.

## Instruction encoding

Each SM fetches one 32-bit word from its own memory at addresses 0–63. The low half holds the V3 instruction. The high half selects a guard, its false-condition behavior and extra actions. A guard ID references a shared condition, so several instructions can use the same condition without copying its masks.

```text
 31    28 27 26 25    22 21 20 19 18 17 16 │15  13 12     8 7            0
┌────────┬─────┬────────┬──┬──┬─────┬─────┬┴──────┬────────┬──────────────┐
│ Guard  │Mode │Timeout │ C│ R│Timer│Count│Opcode │ Delay  │ Arguments    │
│   4    │  2  │   4    │ 1│ 1│  2  │  2  │  3    │   5    │      8       │
└────────┴─────┴────────┴──┴──┴─────┴─────┴───────┴────────┴──────────────┘
           New upper half, 16 bits             V3 lower half, 16 bits
```

| Bits | Width | Field | Meaning |
|---|---:|---|---|
| 31–28 | 4 | Guard ID | 0 always passes. IDs 1–15 select programmable rows. |
| 27–26 | 2 | False behavior | 00 wait, 01 skip, 10 timed wait, 11 fault immediately. |
| 25–22 | 4 | Timeout ID | Index of a 16-bit limit in SM ticks. Used only by timed wait. |
| 21 | 1 | C, consume | Retire the positive pending events that admitted this instruction on successful completion. |
| 20 | 1 | R, restart | Restart the selected, explicitly assigned timer on successful completion. |
| 19–18 | 2 | Timer ID | Timer 0–3 when R is set. |
| 17–16 | 2 | Count | 00 unchanged, 01 increment, 10 decrement, 11 clear the SM auxiliary counter. Arithmetic wraps modulo 65,536 and raises a wrap event. |
| 15–13 | 3 | Opcode | One of the eight existing instruction families. |
| 12–8 | 5 | Delay and extensions | Existing delay, side-set and long-jump behavior. |
| 7–0 | 8 | Arguments | Existing source, destination, count, condition, literal or suboperation. |

### Existing lower half

| Opcode | Operation | Meaning of the low eight bits |
|---|---|---|
| 000 | JMP | Three condition bits and five low address bits. Long jump takes address bit 5 from bit 12. |
| 001 | WAIT | Polarity, source and index or extended condition. Includes timed wait, change, bit and clear-event encodings. |
| 010 | IN | Source and shift count. Pins, registers, line input and status are available. |
| 011 | OUT | Destination and shift count. Supports pin values, directions, registers, PC and line output. |
| 100 | PUSH/PULL | Direction, conditional and blocking behavior, plus the existing timeout option. |
| 101 | MOV | Destination, transformation and source. |
| 110 | IRQ and extensions | Flag operations, ERROR, REPORT, literal load and existing line/CRC controls. |
| 111 | SET | Three destination bits and a five-bit immediate. |

IN and OUT retain the V3 count convention where zero selects 16 bits. Instruction width does not change the data word size. Bit 11 supplies side-set when enabled. The maximum extra delay is 31 ticks normally, 15 with either side-set or a long JMP, and 7 for a long JMP with side-set. An instruction that stalls starts its post-instruction delay only after completing.

**Two-word literals.** LDI still occupies two addresses. The guard belongs to the first word. The second word supplies the low 16 bits of literal data and must have a zero high half. The decoder bypasses guard and side-set processing on that word. A skipped LDI skips both words. A successful LDI performs extra actions once when its literal lands. The proposed assembler rejects a literal crossing a wrap boundary and branches into literal data.

**Binary compatibility.** A legacy word such as `0x4001` becomes `0x00004001`. All added actions are off and guard 0 is permanently true. The legacy decoder, side-set, stalls, delays, automatic push/pull and error behavior remain available. A legacy write must clear any previous upper half at that address. Compatibility is a design requirement, not a verified V3.1 result.

## Guards

A guard answers one question on each eligible SM tick. May the prepared operation start now? Only the instruction at the current PC can issue. The guard table does not select an arbitrary instruction or execute all matching rows at once.

```text
 pin events   timer done   FIFO status   match / CRC   IRQ / LUT
     └────────────┴─────────────┴─────────────┴────────────┘
                                ▼
                 16 configured event selectors
                                │
         Guard ID ──► {value, mask} ──► compare with event vector
                                             │
                            ┌────────────────┴────────────────┐
                         matches                         false policy
                            │                                 │
                     issue V3 operation            wait / skip / fault
                            │
                    successful completion
                            │
             consume event • restart timer • update count
```

### Selection and comparison

Each of the 16 vector positions selects one signal from the event network. The selection is shared by both SMs and the sequencer for one loaded configuration. Each programmable guard contains a 16-bit value and a 16-bit care mask. Mask bit 1 means compare. Mask bit 0 means ignore. Guard 0 ignores its stored bits.

```text
pass = (guard_id == 0) OR (((events XOR value) AND mask) == 0)
```

A row expresses an AND of selected true and false conditions. A LUT can form an OR, XOR or other four-input function and supply one of the event bits. The compiler reports oversubscription if independent consumers require more than 16 distinct selected signals. Repeating an ID shares its condition. It does not duplicate an event.

| Signal class | What the guard observes | What consumption means |
|---|---|---|
| Level | Current synchronized pin level, FIFO room, timer busy, IRQ level or stable state bit | Hardware rechecks the level. Consuming a guard never clears it. |
| Pulse | A one-cycle completion or sampled edge | Visible only if sampled on an eligible tick. Use a pending flag for slower consumers. |
| Pending | A captured edge, timeout, transaction completion or comparison result | Stays set until acknowledged. Only positively matched pending sources can be consumed. |
| Captured payload | A sample or timestamp stored beside its validity flag | Payload leaves through a defined read or pop. Acknowledging an event must not silently pop a FIFO. |

### What happens when a guard is false?

| Mode | PC and timing | Visible effect |
|---|---|---|
| Wait | Hold PC and reconsider on the next eligible tick. | No side-set, FIFO access, register update, IRQ, line operation or extra action. |
| Skip | Spend one tick and advance with normal sequential wrap. Skip both addresses for LDI. | No branch, instruction delay or other operation. |
| Timed wait | Count consecutive eligible false samples. The Nth false sample raises guard timeout. | Record the failing PC, ID and event vector. Enter the SM error handler or halt. |
| Fault | First false sample raises a condition fault. | Same recovery path with a distinct cause. Useful for assertions such as required bus idle. |

A true condition wins on the last permitted tick. A limit of zero is invalid for timed wait. The timeout index is zero when unused. When timed wait is selected, index 0 names preset 0 just like any other valid index. A limit of 48 at a 48 MHz clock and SM divider 4 allows 48 evaluation ticks, nominally 4 µs. This is a relative guard budget. A wall-clock deadline continues independently of SM instruction delays.

### Admission, stalls and completion

- An instruction is eligible when its divider tick arrives, its prior delay has expired and it is running outside a debug stop. A pending guard alone never drives side-set.
- The first successful guard check admits the instruction. Remember that decision through a blocking PULL, a WAIT, a line operation, an IRQ wait or the literal of LDI. A one-cycle trigger does not have to occur again. Existing side-set and IRQ behavior applies **after admission**, including operations that assert an output before they complete.
- The guard timeout stops at admission. A subsequent instruction stall uses the existing V3 timed-operation mechanism where available. An external transaction deadline can supervise the entire exchange.
- Extra actions happen once on successful completion. An error or abort suppresses unfinished auxiliary actions. A failure cannot undo a pin transition already driven by an admitted operation. A guard on a JMP permits the branch test. Its extra actions apply even when the branch condition is false.
- A pending event reserved at admission remains associated with that operation. One newer occurrence is retained separately. Further events set an overrun flag. A new arrival wins over a same-cycle clear. Only one consumer may own a destructive acknowledgement. Other users can observe the source or take an independent capture.
- The timer restart action targets a reserved restartable timer. It cannot truncate another owner's active serial burst. The auxiliary counter is distinct from X, Y and the two general fabric counters. An unselected timer ID must be zero.

**Edge capture matters.** If a rising edge sets a pending flag at time A and MOSI changes at time B, a later `IN PINS, 1` reads the pin at execution time. The flag remembers A, not the old MOSI level. A time-critical design must capture data together with the edge in a shifter or capture register. For SPI, qualify the edge with CS at capture time so a stale edge cannot become valid during the next transaction.

### Worked 32-bit word

Suppose event bit 0 is a pending qualified clock edge, bit 1 is active selection, bit 2 is receive space and bit 7 is a fault. Guard 3 stores value `0x0007` and mask `0x0087`. It requires bits 0–2 high and bit 7 low. The remaining twelve bits do not matter.

```text
[guard 3, timed wait preset 2, consume, restart timer 1, decrement] IN PINS, 1

GUARD MODE LIMIT C R TIMER COUNT  OPCODE DELAY SOURCE COUNT
0011   10  0010  1 1   01    10     010  00000   000  00001

Upper = (3 << 12) | (2 << 10) | (2 << 6) | (1 << 5) | (1 << 4) | (1 << 2) | 2
      = 0x38B6
Lower = 0x4001
Word  = 0x38B64001
```

When the guard admits this IN, it samples one live bit. On successful completion the engine acknowledges the event, restarts timer 1 and decrements its auxiliary counter. The example assumes stable data through execution. A continuously clocked SPI link belongs on the shifter path. The instruction still has only one primary opcode.

## FlexIO

The fabric has two ways to work. Simple transfers run directly from hardware triggers. Multiphase transfers use a configurable transition table. Both operate with SM0 and SM1 stopped. A trigger can represent a pin edge, data available, room for a result, deadline, comparison, counter terminal count, LUT result or completion from another unit.

### Transaction sequencer and condition matching

One four-bit state register selects one of 16 state descriptors. Each descriptor defines the entry actions, the ongoing connection of pins and blocks, two ordered transitions, and a timeout or error destination. Actions refer to preconfigured profiles. They do not rewrite global settings while the bus is active.

| Descriptor field | Meaning |
|---|---|
| Entry action mask | Start an assigned burst, enable RX, load a count, initialize CRC, change direction or open a frame. Fires once on entry. |
| Active profile | Clock, line coding, direction, width, select polarity, drive enable and data endpoints held during the state. |
| Transition A and B | Each names a guard ID, destination state and permitted completion actions. A wins if both match. Guard 0 is unconditional. A separate enable disables an unused transition. |
| Completion actions | Latch a result, advance a count, request validation, commit or discard, raise an event or finish the transaction. |
| Timeout and fault | A bounded wait can branch to recovery. Illegal ownership and immediate abort override normal transitions. |

A state stays active when neither enabled condition passes. A self-transition explicitly repeats its entry actions. One transition is accepted per system clock. Results produced on that edge are visible to dependent state logic on a later edge. Registered feedback prevents combinational loops. Abort and hardware faults have priority over A, then B, then ordinary timeout. A valid completion at the deadline wins over timeout.

The sequencer controls a complete exchange, including command, address, dummy clocks, data direction, receive length, ACK handling and closing the frame. It has no general arithmetic instruction stream or independent program memory. A single state can start several compatible blocks. A new timer setting must be ready before an edge-critical phase begins. A transition cannot retroactively move a sample point.

### Timers, deadlines and counters

| Block | Inputs and settings | Output and purpose |
|---|---|---|
| Four timers | Trigger, half-period, edge count, lead/hold, idle polarity, sampling phase, optional chip select | Burst clock, single pulse, PWM or timestamp. A single SPI timer generates SCK and CS and controls two shifters. |
| Fractional divider per timer | Integer period plus 16-bit fractional remainder | Adds one clock whenever the fractional accumulator carries. Output stays synchronous to the system clock. Fixed-period mode bypasses the accumulator. |
| Two deadline engines | First due time, period, destination and late policy | Generate starts relative to scheduled time. A busy destination records a missed deadline and skips that occurrence. It does not shift the entire schedule. |
| Two general counters | Increment, decrement, load, clear, terminal value and event selection | Count bits, bytes, pulses, retries or position. A terminal count or overflow can drive a guard. |
| Eight edge channels | Input selection, polarity, both-edge option and pending enable | Immediate event, sticky pending state and overrun indication. A narrow pulse missed by the synchronizer cannot be recovered digitally. |
| Four logic tables | Four selected inputs, 16-bit truth table and registered output mode | Combine events, hold state, toggle, or request an IRQ. Feedback passes through a register. |

At 48 MHz, a fixed half-period of 24 clocks generates 1 MHz SCK. A 16-bit word uses 32 clock transitions. Lead, hold and inter-word behavior are separate from the clock period. Input synchronization, timer phase and pad delay all contribute to the real timing margin.

For an 8× timing tick at 921,600 baud the ideal divider is 48,000,000 / (8 × 921,600) = 6.5104167. A fractional divider can alternate intervals of six and seven system clocks. This improves the average rate while moving individual edges by a fraction of a tick relative to ideal timing. A strict equal-period peripheral should use the integer mode.

### Pulse measurement, decoding and generation

**Measurement.** Each of two channels measures high time, low time, rising-to-rising period or a selected edge interval using a common free-running time base. It stores the start timestamp and subtracts modulo the time-base width at the closing edge. An interval longer than the configured limit is invalid. The first edge establishes a reference. It cannot yield a width by itself.

**Capture.** An eight-entry shared FIFO records channel, edge polarity, measured interval and validity. Two simultaneous completions need two accepted entries or an explicit loss indication for the unaccepted sample. If full, retain unread entries, count rejected samples and flag the affected frame. Capture storage is separate from payload FIFOs.

**Decoding.** Configurable timing windows classify a duration as a zero, one, leader, gap or invalid symbol. Windows have inclusive bounds and conflicting windows are rejected. A duration mode exposes the raw interval for multilevel encodings such as SENT. Sync calibration and conversion to nibbles require additional arithmetic or an equivalent configured mapping. A binary threshold alone cannot decode all SENT symbols.

**Generation.** Two output channels select high and low durations from T0H/T0L and T1H/T1L using the current data bit. Settings include bit order, polarity, open-drain release, stop level and minimum inter-frame gap. A complete symbol is scheduled before its first edge. On starvation the engine completes that symbol and applies the configured idle or abort policy. A WS2812 stream must flag an unintended reset-length gap.

### Shifters, line processing and data checks

| Function | Behavior |
|---|---|
| Serial TX and RX | Each of four shifters has one direction, pin, width, bit order, edge, timer or external source, queue and idle level. TX prefetch and RX holding registers absorb short service gaps. Full duplex binds a pair to one clock. |
| External clock | The synchronized clock edge must be qualified by the active select. Deselect suppresses sampling, releases any bidirectional output, resets alignment and flags a partial word. External senders cannot be stalled by a full RX FIFO. |
| Parallel capture | One assigned receive path samples groups of 2, 4 or 8 inputs per qualified clock. It can gate on frame and line valid, pack two 8-bit samples per 16-bit word and mark a partial line. This proposal covers parallel input. Quad transmit would need a separate drive path. |
| NRZ, NRZI and stuffing | Select direct levels or transition coding. Configure polarity, initial level, stuffing rule, run limit, frame reset and protected regions. RX reverses the transformation and flags illegal runs. CAN and USB require different rules. |
| Manchester | Encode each bit into two half-bit levels or recover data from the expected mid-bit transition. Configure convention, phase reference and acceptable timing window. Missing or additional transitions flag a coding error. |
| CRC and parity | A reserved line unit updates a 1–16-bit CRC with configured polynomial, seed, direction, inversion and protected range. Parity supports even and odd checks. Specify whether to compare a received trailer or a final residue. CRC and parity detect corruption. They do not repair payload bits. |
| Masked and numeric comparison | Match selected bits of a word or compare a signed/unsigned value with lower and upper bounds. Support greater, less, inside and outside range. Match events feed guards, LUTs, IRQs and the sequencer. |
| Hysteresis and persistence | Require N consecutive qualifying fresh samples to assert. Re-arm at a separate threshold. Invalid samples reset the consecutive count. A stale FIFO head cannot count as multiple samples. |

A line unit leased to FlexIO runs independently of the associated SM run bit. That SM cannot issue competing line commands during the lease. The single Manchester path can process only one assigned direction at a time. Line direction changes occur at a defined symbol boundary. A payload CRC normally sees decoded, unstuffed data. Profiles explicitly select the tap and coverage to match each format.

## Routing

**The source receiver writes RX. The destination transmitter reads TX.** The router replaces a host read followed by a host write. It does not translate voltage levels or infer the meaning of a measurement.

```text
Incoming pins → receiver → RX0 → unpack → ┬→ direct word path ───────────┐
                                          └→ frame buffer → checks ──────┤
                                                            └→ discard  │
                                                                        ▼
Outgoing pins ← transmitter ← TX1 ← pack ←──────────────────── valid payload
```

The reverse route is RX1 to TX0. Both direct directions may coexist with disjoint endpoints. One validated route can reserve the frame buffer. The second route can remain direct. Each FIFO has one writer and one reader. Host, router, SM and shifter cannot compete for the same end. Status reads are non-destructive. A competing data access reports an ownership error.

### Direct forwarding and packing

- A direct route transfers a ready word only when the downstream end accepts it. It can forward the first word before the last arrives. A later fault cannot retract those bytes.
- A packer can combine two eight-bit payloads in one 16-bit word. An unpacker emits the valid bytes in configured order. With low-byte-first packing, `11 22 33` becomes `0x2211` followed by `0x0033` with only the low byte valid. No zero byte goes onto the wire.
- A frame boundary forces a partial word out. Never combine the tail of one frame with the first byte of the next. Data order inside a word is independent of the serial bit order on the pins.
- Start, end, valid-byte mask and error status travel with the word through internal storage. Legacy raw-word mode keeps both bytes valid. Byte packing alone cannot represent arbitrary bit lengths. A transaction profile supplies the last-bit count for non-byte-aligned payloads.
- Watermarks request host service before RX fills or TX empties. When configured, the dedicated MISO pin carries attention while management CS is high. Attention is a level. The host queries the reasons and drains or refills the relevant queue.

### Validated forwarding

The buffer holds an entire frame privately until its end marker, length and selected integrity checks agree. A start can be a qualified edge, a sequencer action or an explicit producer marker. The descriptor names the length limit, required end condition, timeout, trailer length and whether the trailer is forwarded. SM-generated frames need explicit begin/end metadata and a validation result associated with this frame.

| Buffer state | Data visible downstream | Architectural behavior |
|---|---|---|
| Empty | None | The assigned producer may open a frame and initialize length and CRC. |
| Collecting | None | Consume words from the source, update length and checks, and retain all valid bytes. |
| Validating | None | Latch final CRC or parity after the last protected bit. Reject missing end, excess length or coding errors. |
| Committed | Whole frame authorized | Drain in order as TX capacity permits. Hold unread data stable under backpressure. |
| Discarded | None | Record reason and byte count, invalidate partial metadata and re-arm at a defined frame start. |

Commit authorizes a complete frame. Physical transmission still takes time. A single buffer cannot receive another validated frame while draining. A non-pausable source arriving during this interval requires enough upstream storage or an explicit overrun. An abort after output starts can truncate a valid frame. It cannot roll back transmitted bits.

**Capacity example.** A nine-byte 1-Wire scratchpad fits in five packed words. Its first eight bytes are protected by the ninth CRC byte. In a profile that strips the trailer, a valid frame produces four 16-bit SPI words. A damaged final bit produces zero output clocks for that frame. The next frame starts with fresh CRC and length state. A 33-byte frame exceeds the proposed buffer even if the trailer would later be stripped.

### Flow control and throughput

A pausable controller may wait at an allowed word boundary with its clock at idle. A continuous stream must reserve enough data and space before it starts. An external clock cannot be slowed by this chip. An overrun marks the affected frame invalid and records how much was lost when that is knowable. Backpressure cannot cure a sustained mismatch between arrival rate and drain rate.

At 20,000 samples/s, an empty eight-word FIFO holding one sample per word fills in about 400 µs. Two eight-bit samples per word extend this to about 800 µs. At 4 MHz a single-bit host SPI link has a raw one-way limit of 0.5 MB/s before command overhead. An 8 MHz one-way peripheral can consume 1 MB/s. Local routing helps when the source is on-chip and the destination keeps pace.

## Pins and faults

| Physical group | Logical numbers | V3.1 use |
|---|---|---|
| `ui_in[2:0]` in ascending pin order | Host only | CS_n on 0, SCK on 1 and MOSI on 2. Mode 0 management SPI. |
| `uo_out[7]` | Host only | MISO, with optional idle attention. A shared host bus needs appropriate isolation. |
| `uio[7:0]` | 0–7 | Bidirectional digital pads with per-pin output enables. Open drain drives low or releases the line. |
| `uo_out[6:0]` | 8–14 | Dedicated outputs. No high-impedance state. Each assigned function specifies an inactive value. |
| `ui_in[7:3]` | 15–19 | Dedicated inputs. No drive permission. |

A committed configuration names a single output owner per pin, including side-set, select, direction controls and line engines. Multiple inputs may observe a pin. An open-drain source requires a bidirectional pad and an external pull-up. A bidirectional turnaround disables the previous driver before enabling another. A bus monitor compares intended and sampled values at the configured sample point after accounting for input latency. A mismatch can indicate lost arbitration, contention or incorrect timing.

Inputs pass through synchronization before event selection. The V3 filter settings 0 and 1 bypass filtering, while 2–7 require that many equal samples. At 48 MHz one clock is about 20.83 ns. A larger filter rejects more noise and delays the observed edge. Clock, data and select paths must remain aligned. Multi-bit parallel input needs a qualified sampling point with sufficient data stability across the whole bus. Independent synchronization of eight changing bits does not guarantee a coherent byte.

### Defined responses to boundary cases

These rules address [six observations on V3](review_94c7ff5/README.md). They describe desired V3.1 semantics. The V3 evidence still stands.

| Condition | V3.1 response |
|---|---|
| Clear while a word is prefetched | Invalidate queue, holding registers, prefetch and route fragments together. Stale data cannot emerge on the next trigger. |
| Disarm before transmission | Stop new work, complete any permitted active unit and count untransmitted held data as discarded. Expose the count. |
| External SPI deselection during disarm | End busy, flag any partial word, restore alignment and allow disarm to complete. |
| External clocks while deselected | Do not shift or emit a receive word. CS must qualify the sampled edge. |
| Abort with dedicated CS asserted | Force configured inactive CS and idle clock, then release bidirectional enables. Keep dedicated outputs at their defined safe levels. |
| Open drain requested on an output-only pin | Reject at commit and identify the offending assignment. |

**Fault ownership.** Preserve the first fault until acknowledged, with SM and PC or sequencer state, cause, event snapshot and affected endpoint. Keep sticky flags for later causes and saturating missed-event, dropped-frame, discarded-word and overflow counts. Error responses can report, branch to the SM error address, move the sequencer to recovery, discard the current frame or stop the affected owner. Never silently retransmit a command that may have changed a peripheral.

**Debug visibility.** Retain breakpoints, halt, single step, snapshots, register readback and host-set IRQs. Distinguish waiting for a guard from an admitted instruction stalled inside the decoder. Show current guard, matched bits, elapsed guard time, active owner, counter and frame state. Debug stops preserve pending events. A stopped SM does not stop an external sender. Abort remains available independently of instruction progress.

## Host and compiler

V3.1 retains dedicated SPI for configuration and payload service. Emulating SPI on protocol pins uses separate wires. The host can be an ESP32 or another controller. The FPGA bitstream contains the hardware. A protocol image contains its settings and program words. Loading a different compatible image does not require resynthesis.

| Image content | Meaning |
|---|---|
| Identity and requirements | ABI and map revision, required feature bits, clock assumptions, instruction width, resource counts and pin constraints. |
| Programs | Two addressable arrays of up to 64 logical 32-bit entries with entry PC, wrap, divider, pin bases, shift directions, side-set, automatic thresholds and error address. An unused SM remains stopped. |
| Conditions | Event selectors, value/mask rows, timeout presets, pending-event ownership, auxiliary actions and IRQ mapping. |
| Fabric profiles | Timer and deadline settings, line codes, pulse windows, shifter assignments, comparison limits, LUT truth tables and transition descriptors. |
| Routes and pins | Producer, consumer, packing order, frame policy, watermarks, drive permissions, idle values and safe abort behavior. |
| Runtime state | Initial payloads, which engines are armed, SM run mask, status and expected diagnostic events. |

**Compatibility contract.** V3 currently returns `0x30` for version and supports commands `01` through `16` as documented in the [V3 ABI](../PIO_Architecture/spec/abi.yaml). V3.1 requires a distinct capability profile advertising 32-bit fetch, guard depth, event count and the new data blocks. An image targeting the expanded profile must be refused on V3. The numerical IDs for new SPI commands and register offsets remain unassigned.

| Interface function | V3.1 semantics |
|---|---|
| Legacy load and readback | Existing 16-bit load and burst-load write a zero upper half. Existing reads return the lower half. Original command addressing is preserved. |
| Full-width access | A new logical write supplies address and all four bytes, most significant byte first. Stage bytes locally and update one stopped SM slot only on a complete valid word. Full readback exposes both halves. Truncated records leave the old slot intact. |
| Configuration and commit | A stopped, disarmed image can be edited. Commit validates pin and queue ownership, guard references, trigger cycles, timeouts, line leases, safe levels and descriptor consistency before enabling outputs. A rejected image stays inactive. |
| Arm and run | Arm enables the configured fabric. The run mask controls each SM separately. A zero mask is valid for a fully hardware-driven transfer. |
| Runtime service | Preserve burst reads/writes, status and capabilities, error address, IRQ set/clear, optional MISO attention, bit-reversed reads, debug and explicit event acknowledgement. |
| Disarm, abort and reset | Disarm honors safe boundaries. Abort forces the defined safe levels and invalidates unfinished frames. Reset disables the enhanced resources and clears stale instruction extensions and events. |

**Compiler behavior.** A protocol description specifies pins, timing tolerances, directions, data shape, trigger conditions and error policy. The compiler may select guarded PIO, FlexIO or a hybrid mapping. An explicit FlexIO-only request forbids silently moving work to PIO. The image includes a resource report, timing quantization, shared-resource conflicts and unsupported conditions. A host-side AI assistant can propose a description from a datasheet. The deterministic compiler and image checks remain responsible for acceptance. This description does not claim that the current V3 compiler supports V3.1.

## Examples

### Periodic sensor alarm with both SMs stopped

```text
Deadline every 50 µs → Timer 0 generates SPI clock and select
                                      │
Sensor input → RX shifter → RX1 → Compare Axxx ─┐
                              └→ Compare 5xxx ─┴→ OR LUT → Timer 1 → ALERT
```

The [V3 alarm example](resource_review/alarm.v3) already demonstrates the basic path in RTL. A simulated sensor sends 16 bits at 4 MHz. Three of six words match and generate 2 µs pulses. This uses two timers, one shifter, two masked matches, one LUT and a deadline. The host is idle during the capture. The FIFO must eventually be serviced.

V3.1 adds a numerical alternative. For a sensor reporting integer degrees, assert after three successive readings above 80 and re-arm below 75. For a sensor reporting sixteenths of a degree the thresholds become 1,280 and 1,200. The units and signedness belong to the profile.

### UART to SPI with validated forwarding

SM0 checks UART framing and marks the start and end of a bounded message. A reserved CRC unit validates its payload. RX0 feeds the frame buffer. On success the router packs the bytes into TX1. Timer 0 generates SPI select and clock. One TX shifter drives MOSI. An optional second shifter captures MISO into RX1. SM1 remains available for work that does not need the leased queue ends, line unit or pins.

The [V3 card 34](../FPGA_PIO_V3/proto_lab/lab/protocols/p34_v3_bridge.py) demonstrates direct forwarding and internal loopback. The proposed buffer changes the guarantee. A UART framing error or invalid final checksum can prevent the entire SPI transaction. The cost is waiting for the full message before the first outgoing bit.

### Two independent full-duplex SPI links

| Resource | Link A | Link B |
|---|---|---|
| Timer and shifters | T0, S0 TX, S1 RX | T1, S2 TX, S3 RX |
| SCK, CS, MOSI, MISO | Pins 8, 9, 10, 15 | Pins 11, 12, 13, 16 |
| Queues | TX0 and RX0 | TX1 and RX1 |
| PIO instructions | 0 | 0 |

Direct triggers start each link when data and receive space are available. A full RX0 pauses only the pausable controller on link A. Link B has its own timing and queues. Both SMs are free to compute or control other pins, but neither has a spare FIFO pair. Two links do not double host bandwidth.

## Protocol coverage

The 20 rows refer to the [original survey](../FPGA_PIO_V3/proto_lab/PROTOCOL_PLAN.md), [implemented cards](../FPGA_PIO_V3/proto_lab/lab/protocols/) and [dashboard limits](../FPGA_PIO_V3/proto_lab/dashboard/README.md). Each row describes a **candidate mapping** on the same architecture. No row is a V3.1 pass claim. FlexIO-only coverage requires both PIO run bits to stay clear. A host that decodes raw samples is different from a hardware decoder.

| # | Protocol and scope | Proposed fabric mapping | Boundary or remaining decision |
|---|---|---|---|
| 01 | HX711 read | Ready-low event starts 24 receive clocks. Sequencer adds 1–3 gain pulses. | Hold SCK low at stalls. Separate data clocks from gain pulses. |
| 02 | 1-Wire sensor exchange | Timed reset and presence window, open-drain slot generator, sample timer, byte packing and CRC-8. | Direction and sampling must change within a slot. A nine-byte frame fits the validation buffer. |
| 03 | SENT reception | Measure falling-edge spacing, classify intervals and pack nibbles. | The lab assumes fixed ticks. Adaptive synchronization and nibble scaling may require guarded PIO. |
| 04 | DHT22 reply | Detect leader, measure high pulse, classify bits and collect 40 bits. | The lab injects the reply. The additive checksum needs arithmetic or host checking. CRC is not a substitute. |
| 05 | DALI forward frame | Manchester RX, start detection, 16-bit shifter and stop window. | Existing case assumes a known phase and omits the backward reply. |
| 06 | UNI/O exchange | Manchester coding, open-drain turnaround, byte counter and master/slave acknowledgement states. | One shared codec must change direction without losing the first response half-bit. |
| 07 | BiSS-C read | Generate clock, find ACK and start, capture data and flags, compare inverted CRC-6. | Handle variable alignment, end timeout and readiness for the next sample. |
| 08 | RC5 infrared | Manchester RX and frame bit count. | Survey case uses a fixed toggle. Optical demodulation is external. |
| 09 | SIRC infrared | Pulse-width windows, leader recognition and 12-bit receive count. | Other frame lengths require a different descriptor. |
| 10 | NEC infrared | Detect leader and gap, decode spaces and assemble 32 bits. | Complement checks across bytes need a suitable comparison path or SM. A truncated frame must reset alignment. |
| 11 | SHT1x measurement | Start waveform, command, ACK, ready wait, data bytes, final release and CRC-8. | Long conversion times need a wall-clock deadline. The sequencer must fit the selected exchange. |
| 12 | Quadrature encoder | Retain previous A/B levels. LUTs classify direction and illegal steps. Count up or down. | Current and previous levels must be sampled coherently. Report invalid simultaneous changes. |
| 13 | WS2812B pixels | Shift data into two selectable pulse shapes and insert a reset gap after the final pixel. | Two preloaded pixels and a continuous stream have different refill demands. |
| 14 | HDMI-CEC polling header | Detect start and sample header, EOM and ACK with timing windows. | The existing case observes an injected ACK. Arbitration and active replies remain separate capabilities. |
| 15 | I²S transmit | Serial TX, continuous bit clock and a synchronized word-select output. | Word select changes one bit early. Clock and channel alignment must survive word boundaries. |
| 16 | PDM capture | Timer and RX shifter collect the survey's 64-bit burst. | Audio filtering and decimation are outside this raw capture operation. |
| 17 | I3C SDR broadcast | Sequencer controls START, address, ACK and reduced-rate broadcast command. | Existing case is open-drain only. Full dynamic addressing, drive-mode switching and arbitration are wider requirements. |
| 18 | Classical CAN sample capture | Qualified start, bit timer and four 16-bit captures. Line unit can be assigned for stuffing and CRC. | The survey compares a fixed 64-bit vector. It does not establish a live CAN controller, error confinement or arbitration. |
| 19 | SD native command | Serial output, 48-bit command, release CMD, detect reply and shift response. | Scope is initial command exchange. Variable waits need timeout handling. Continuous block transfers exceed the small frame store. |
| 20 | Parallel camera | VSYNC establishes frame start, HREF gates 8-bit samples on PCLK and packing forms 16-bit words. | The queues hold short bursts. Full image storage and sustained camera bandwidth require an external sink. |

The strongest candidates for direct hardware operation have regular clocks, a predictable number of symbols or a small set of timing windows. Data-dependent arithmetic, long transaction graphs and protocol-specific recovery can consume more condition inputs or states than the table provides. Guarded PIO remains available for these cases. A single image cannot claim all twenty mappings simultaneously.

## Cost

The wider instruction memory is the largest obvious storage change. The figures below count logical bits. They exclude address decoders, ports, interconnect, output enables, timing repair and clock distribution.

| Storage item | Calculation | Bits |
|---|---|---:|
| V3 programs | 2 × 64 × 16 | 2,048 |
| V3.1 programs | 2 × 64 × 32 | 4,096 |
| Guard table, including reserved row | 16 × (16 value + 16 mask) | 512 |
| Timeout presets | 16 × 16 | 256 |
| Frame payload buffer | 16 × 16 | 256 |
| **Additional bits for these changes alone** | **2,048 + 512 + 256 + 256** | **3,072** |

The subtotal excludes sequencer descriptors, pulse captures, metadata, new counters and all additional configuration registers. A hardwired guard 0 can remove one stored row. Sharing the guard table saves storage but requires two independent SM lookups plus the sequencer’s two condition checks in the same cycle. The two program memories remain private.

The [V3 layout](review_94c7ff5/metrics.json) used about 55.7% of a 1,208,170 µm² core. At the same core size, 65% would represent about 112,400 µm² more final cell area. This is an arithmetic comparison. It does not guarantee routability or define a required target.

The [V3 synthesis study](resource_review/README.md) estimated approximately 158,519 µm² for the existing program memories in a hierarchy-preserving map. Doubling width with the same flip-flop style could add a similar order of area. Two additional timer cores and two shifter cores together are about 31,835 µm² by that same estimate. These mapped figures cannot be added directly to placed utilization. The full design has a credible area risk even before the new routing and sequencer are counted.

**Timing and power.** A critical path can run from PC through the guard ID, table lookup, event comparison and issue control. A registered guard prefetch must invalidate stale entries on JMP, wrap, skip, error, debug resume and program changes. An extra memory cycle would change branch timing unless explicitly hidden. Clock enables can suppress unused activity. Power savings and maximum frequency remain unmeasured. The system clock target is 48 MHz with one synchronous control domain.

**What the baseline establishes.** In the [V3 SPI comparison](resource_review/timing.html), both paths passed four modes at 100 kHz in RTL. With two preloaded words the clock-edge interval at the word boundary was 14 µs for the original PIO card and 5 µs for the configured fabric. The latter used no active SM. This demonstrates the value of offloading regular timing in that workload. It does not measure V3.1 guard latency, sustained throughput or energy.

### Reference material

- [V3 program memory](../PIO_Architecture/src/prog_mem.v), [SM decoder](../PIO_Architecture/src/pio_sm.v) and [instruction encoder](../PIO_Architecture/test/pio_asm.py) define the retained low half.
- [V3 host interface](../PIO_Architecture/docs/info.md) and [fabric timing and ownership](../PIO_Architecture/docs/v3.md) describe the existing silicon interface at the reference revision.
- [Architecture survey](../Week_02_Architecture_Survey/Architecture_Pairs_Simple.md) describes Cleo's prepared operations, MatchWire's masked conditions and SPEX's timed transitions. The 32-bit encoding and resource choices here are specific to our proposal.
- [Current source review](review_94c7ff5/README.md) separates team board reports, local simulations and boundary findings. [Resource study](resource_review/README.md) contains the workload and area evidence behind this guide.
