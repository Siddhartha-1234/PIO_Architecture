> **Old version.** This page describes version 1 of 16 December 2026. The instructions are still the same, most of the code is not. For the chip in this repository start at the [README](../../README.md).

# The PIO-Style Engine: Every File and Every Block Explained

> **This document describes engine v1** (commit `799d5c8`, 50 MHz, 32 shared instructions). Version 2 keeps all of it and adds
> private 64-word programs, 8-word queues, time limits, errors, reset, pin-change waits, the fast read command and the line unit
> (`pio_line.v`: bit timer, NRZI, stuffing, CRC). For v2 read `info.md` and the comments at the top of `pio_sm.v`,
> `pio_line.v` and `spi_host.v`.

This explains the code in `~/asic/PIO_architecture`, file by file and block by block.
Read `ENGINE_EXPLAINED.md` (on the Desktop) first if the words "OSR", "tick" or "wrap" are new.
This file shows how those ideas became Verilog.

Status on 16 Dec 2026:

| Check | Result |
|---|---|
| Verilator lint (`-Wall`) | clean |
| cocotb RTL tests | 11 / 11 pass (17 Dec: + SPI hold-time test, after the MISO fix) |
| SPI host link | passes at SCK = clk/16, clk/8 and clk/6 in simulation |
| Size (generic Yosys, not IHP) | about 10,300 cells, 1,282 flip-flops |
| Harden (8x4, 50 MHz, local) | clean: 14,337 std cells, 17.9 % used, setup +4.30 ns, hold +0.11 ns, 0 DRC / LVS / antenna |
| Gate-level simulation | 10 / 10 pass (16 Dec, before the MISO fix: re-run needed) |
| GitHub Actions precheck | not run yet (not a git repo yet) |

---

## Contents

0. [How to run it](#0-how-to-run-it)
1. [The big picture](#1-the-big-picture)
2. [Project files that are not Verilog](#2-project-files-that-are-not-verilog)
3. [`tt_um_SiddMadeUp_pio.v`: the top module](#3-tt_um_siddmadeup_piov-the-top-module)
4. [`spi_host.v`: how the RP2350 talks to the chip](#4-spi_hostv-how-the-rp2350-talks-to-the-chip)
5. [`prog_mem.v`: the program memory](#5-prog_memv-the-program-memory)
6. [`pio_pins.v`: the pin unit](#6-pio_pinsv-the-pin-unit)
7. [`fifo.v`: the queues](#7-fifov-the-queues)
8. [`pio_sm.v`: the state machine](#8-pio_smv-the-state-machine)
9. [The tests](#9-the-tests)
10. [Differences from ENGINE_EXPLAINED.md](#10-differences-from-engine_explainedmd)
11. [Honest list: what is weak, untested or missing](#11-honest-list-what-is-weak-untested-or-missing)

---

## 0. How to run it

```bash
cd ~/asic/PIO_architecture
ttenv                                   # load the TT tools (your alias)

# Lint: finds width mistakes, unused signals, missing cases
verilator --lint-only -Wall -Isrc src/*.v --top-module tt_um_SiddMadeUp_pio

# RTL tests
cd test
make -B
python -m cocotb_tools.check_results results.xml

# Run the tests with a faster SPI clock (clocks per half SCK period)
SPI_HALF=4 make -B

# Look at the waveforms
gtkwave tb.fst        # or: surfer tb.fst
```

### Files

```
PIO_architecture/
├── info.yaml                  Tiny Tapeout project description (8x4 tiles, pinout, source list)
├── README.md
├── docs/
│   ├── info.md                TT datasheet page
│   └── CODE_EXPLAINED.md      this file
├── src/
│   ├── tt_um_SiddMadeUp_pio.v top module: connects every block
│   ├── spi_host.v             SPI slave + command decoder (RP2350 side)
│   ├── prog_mem.v             32 x 16-bit program memory
│   ├── pio_sm.v               one state machine (instantiated twice)
│   ├── pio_pins.v             protocol pin unit
│   ├── fifo.v                 queue (same file as the UART/SPI/USB projects)
│   └── config.json            LibreLane settings (from the TT template)
└── test/
    ├── tb.v                   Verilog wrapper around the top module
    ├── Makefile               cocotb build rules
    ├── pio_asm.py             instruction encoder
    └── test.py                the 10 tests
```

---

## 1. The big picture

### 1.1 The blocks and the wires between them

```
                 ui[0] CS_n ─┐
                 ui[1] SCK  ─┤
                 ui[2] MOSI ─┤
                 uo[7] MISO ◄┤
                             │
                     ┌───────┴────────┐
                     │   spi_host     │  command bytes → strobes
                     └─┬───┬───┬───┬──┘
       imem_we/addr/data│   │   │   │ rxq_pop
                        │   │   │   └───────────────────────────┐
         ┌──────────────▼┐  │cfg_we, run_mask       txq_push    │
         │   prog_mem    │  │                         │         │
         │  32 x 16 bit  │  │                         │         │
         └──┬────────┬───┘  │                         │         │
       instr│  instr │      │                         │         │
         ┌──▼────┐ ┌─▼─────┐│         ┌──────┐        │  ┌──────▼┐
         │ SM 0  │ │ SM 1  │◄─────────┤ TXQ0 │◄───────┤  │ RXQ0  │
         │pio_sm │ │pio_sm │ PULL     └──────┘        │  └──▲────┘
         │       │ │       ├─PUSH─────────────────────┼─────┘
         └──┬────┘ └──┬────┘          (same again for SM 1: TXQ1, RXQ1)
   pin writes│        │pin writes
         ┌──▼─────────▼──┐
         │   pio_pins    │  pin_out / pin_dir registers + input synchroniser
         └──┬─────┬────┬─┘
            │     │    │
       uio[7:0] uo[6:0] ui[7:3]
       pins 0-7 pins 8-14 pins 15-19
```

### 1.2 One clock for everything

Every flip-flop in the design uses `clk` (50 MHz). Nothing runs on SCK.
The SPI pins are **sampled** with `clk`, like the UART RX line in your `uart_rx.v`.
One clock domain removes a whole class of bugs (clock-domain crossing).
The cost is speed: SCK must be much slower than `clk` (see 4.3).

### 1.3 Two Verilog habits used everywhere

**Habit 1: combinational blocks use `=`, registers use `<=`.**

```verilog
always @(*) begin          // combinational: "what would the next value be?"
    nx_x = x;              // blocking "=": the line below sees this value at once
    if (something) nx_x = x - 1;
end

always @(posedge clk or negedge rst_n) begin   // register: "store it on the clock edge"
    if (!rst_n) x <= 0;
    else        x <= nx_x;                     // non-blocking "<="
end
```

**Habit 2: "default first, then override".** In every `always @(*)` block, the first lines give every
output a default value. The `case` below changes only what it needs. Without the defaults, a signal that
is not assigned in some branch becomes a **latch**. Latches are bad in this flow, and lint warns about them.

**Habit 3: packed buses for "one per state machine".** Verilog-2005 cannot pass an array through a port.
So two 16-bit values become one 32-bit bus:

```verilog
wire [NUM_SM*16-1:0] sm_instr;      // NUM_SM = 2 → 32 bits
sm_instr[s*16 +: 16]                // the 16 bits of state machine s
                                    // s = 0 → bits 15:0,  s = 1 → bits 31:16
```

`[start +: width]` means "`width` bits, starting at bit `start`, going up".

---

## 2. Project files that are not Verilog

### 2.1 `info.yaml`

Tiny Tapeout reads this file to build the chip.

| Field | Value | Why |
|---|---|---|
| `tiles` | `"8x4"` | The largest size the competition allows. |
| `top_module` | `tt_um_SiddMadeUp_pio` | Must start with `tt_um_` and match the Verilog module name. |
| `source_files` | the 6 `.v` files | The flow synthesises only the files listed here. |
| `clock_hz` | 50000000 | Documentation only. The real timing target is in `config.json`. |
| `pinout` | `HOST_CS_N`, `PIN15`, ... | Goes on the datasheet. Must match the RTL. |

If you add a `.v` file, add it in **two** places: `info.yaml` and `PROJECT_SOURCES` in `test/Makefile`.

### 2.2 `src/config.json`

This is a copy of the TT template, unchanged. The line that matters is `"CLOCK_PERIOD": 20` (20 ns = 50 MHz).
The harden checks timing against this value.

### 2.3 `.github/`, `.devcontainer/`, `.vscode/`, `LICENSE`, `.gitignore`

These are copied from your `spi_protocol` project. The GitHub workflows (`gds.yaml`, `test.yaml`, `docs.yaml`)
run the harden, the tests and the docs check when you push. `.gitignore` keeps `runs/`, `sim_build/`,
`results.xml` and `tt/` out of git.

The folder is **not** a git repository yet. Run `git init` when you want to push it.

---

## 3. `tt_um_SiddMadeUp_pio.v`: the top module

The top module has almost no logic. It connects the blocks, and it holds two small things: the status byte
and the IRQ flags.

### 3.1 The ports

```verilog
module tt_um_SiddMadeUp_pio (
    input  wire [7:0] ui_in,     // dedicated inputs
    output wire [7:0] uo_out,    // dedicated outputs
    input  wire [7:0] uio_in,    // bidirectional: value on the pad
    output wire [7:0] uio_out,   // bidirectional: value we drive
    output wire [7:0] uio_oe,    // bidirectional: 1 = we drive the pad
    input  wire       ena,
    input  wire       clk,
    input  wire       rst_n
);
```

Every Tiny Tapeout design has exactly these 8 ports. How we use them:

| Pins | Use |
|---|---|
| `ui[0]`, `ui[1]`, `ui[2]` | SPI from the RP2350: CS_n, SCK, MOSI |
| `uo[7]` | SPI to the RP2350: MISO |
| `uio[0..7]` | protocol pins 0..7 (in or out, chosen by the program) |
| `uo[0..6]` | protocol pins 8..14 (out only) |
| `ui[3..7]` | protocol pins 15..19 (in only) |

### 3.2 `localparam NUM_SM = 2`

The number of state machines. The `generate` loop (3.5) makes one state machine and two queues for each.
`spi_host`, `prog_mem` and `pio_pins` are written for any `NUM_SM`.

Honest limit: the **status byte** (3.3) is written for exactly 2. To go to 4, widen the status
(for example, a second status command). `run_mask` is 8 bits, so up to 8 state machines can be started.

### 3.3 The status byte

```verilog
wire [7:0] status = {2'b00, irq_flags,
                     ~rxq_empty[1], txq_full[1],
                     ~rxq_empty[0], txq_full[0]};
```

`{a, b, c}` joins bits, with the first item at the top. So the bits are:

| Bit | 7 | 6 | 5 | 4 | 3 | 2 | 1 | 0 |
|---|---|---|---|---|---|---|---|---|
| Meaning | 0 | 0 | IRQ 1 | IRQ 0 | SM1 has RX data | SM1 TX full | SM0 has RX data | SM0 TX full |

Example: status `0x0A` = `0000 1010` means both state machines have received data, and no queue is full.

### 3.4 The three single blocks: `spi_host`, `prog_mem`, `pio_pins`

```verilog
spi_host #(.NUM_SM(NUM_SM)) u_host ( .cs_n(ui_in[0]), .sck(ui_in[1]), .mosi(ui_in[2]), .miso(miso), ... );
prog_mem #(.NUM_SM(NUM_SM)) u_mem  ( .we(imem_we), .waddr(imem_addr), .wdata(imem_data),
                                     .raddr(sm_pc), .rdata(sm_instr) );
pio_pins #(.NUM_SM(NUM_SM)) u_pins ( .ui_hi(ui_in[7:3]), .uio_in(uio_in), ... );
```

`#(.NUM_SM(NUM_SM))` passes the parameter into the block. `u_host` is the instance name. It appears in
waveforms as `tb.user_project.u_host`.

### 3.5 The `generate` loop: one state machine and two queues per copy

```verilog
genvar s;
generate
    for (s = 0; s < NUM_SM; s = s + 1) begin : g_sm
        fifo #(.W(16), .DEPTH_LOG2(2)) u_txq ( .push(host_txq_push[s]), .din(host_txq_data),
                                              .pop(txq_pop[s]), .dout(txq_dout[s*16 +: 16]), ... );
        fifo #(.W(16), .DEPTH_LOG2(2)) u_rxq ( .push(rxq_push[s]), .din(rxq_din[s*16 +: 16]),
                                              .pop(host_rxq_pop[s]), .dout(rxq_dout[s*16 +: 16]), ... );
        pio_sm u_sm ( .en(run_mask[s]), .pc_o(sm_pc[s*5 +: 5]), .instr(sm_instr[s*16 +: 16]), ... );
    end
endgenerate
```

A `generate for` loop **copies hardware**. It is not a loop that runs in time. With `NUM_SM = 2`, the result
is `g_sm[0].u_sm` and `g_sm[1].u_sm`: two real state machines, side by side on the silicon.

Who pushes and who pops:

| Queue | Pushed by | Popped by |
|---|---|---|
| `u_txq` (transmit) | the host (SPI command 04) | the state machine (`PULL`) |
| `u_rxq` (receive) | the state machine (`PUSH`) | the host (SPI command 05) |

`W=16, DEPTH_LOG2=2` gives 4 words of 16 bits each.

### 3.6 The IRQ flags

```verilog
always @(*) begin
    irq_set_any = 2'b00;
    irq_clr_any = host_irq_clr;
    for (k = 0; k < NUM_SM; k = k + 1) begin
        irq_set_any = irq_set_any | sm_irq_set[k*2 +: 2];
        irq_clr_any = irq_clr_any | sm_irq_clr[k*2 +: 2];
    end
end

always @(posedge clk or negedge rst_n) begin
    if (!rst_n) irq_flags <= 2'b00;
    else        irq_flags <= (irq_flags & ~irq_clr_any) | irq_set_any;
end
```

There are 2 flags, shared by all state machines and the host.

- The first block ORs together every request. Any state machine can set a flag. Any state machine, or the
  host (command 07), can clear one.
- The second block stores the flags. `(flags & ~clr) | set` means: clear first, then set. So if a set and a
  clear come in the same cycle, **set wins**.

Example: SM0 runs `IRQ 0` → `sm_irq_set[1:0] = 01` → on the next edge `irq_flags = 01` → status bit 4 = 1.
The RP2350 sends `07 01` → `host_irq_clr = 01` → `irq_flags = 00`.

### 3.7 The outputs and the unused input

```verilog
assign uo_out = {miso, uo_pins};                        // uo[7] = MISO, uo[6:0] = pins 14..8
wire _unused = &{ena, run_mask[7:NUM_SM], 1'b0};
```

`ena` is 1 while the design is selected. The template ignores it, and so does this design. The `_unused` wire tells lint
"I know these are not used". The `&{..., 1'b0}` makes the result a constant 0, so synthesis removes it.

---

## 4. `spi_host.v`: how the RP2350 talks to the chip

This block is an SPI **slave** (the RP2350 is the master). It turns bytes into actions: "write this
instruction", "push this word", and so on.

### 4.1 The command list (top of the file)

| Bytes the RP2350 sends | What happens |
|---|---|
| `01 addr hi lo` | program memory[`addr`] = `{hi, lo}` |
| `02 sm sel hi lo` | setting `sel` of state machine `sm` = `{hi, lo}` |
| `03 mask` | bit *n* of `mask` = 1 → state machine *n* runs, 0 → it stops |
| `04 sm hi lo` | push `{hi, lo}` into the transmit queue of `sm` |
| `05 sm 00 00` | chip answers `hi`, `lo` (one word from the receive queue of `sm`) on the two `00` bytes |
| `06 00` | chip answers the status byte on the `00` byte |
| `07 mask` | clear the IRQ flags whose bit is 1 |

### 4.2 Block 1: synchronise the pins and find the SCK edges

```verilog
always @(posedge clk or negedge rst_n) begin
    ...
    sck_s  <= {sck_s[1:0], sck};      // 3 flops
    cs_s   <= {cs_s[0], cs_n};        // 2 flops
    mosi_s <= {mosi_s[0], mosi};      // 2 flops
end

wire selected  = ~cs_s[1];
wire sck_rise  = selected &  sck_s[1] & ~sck_s[2];
wire sck_fall  = selected & ~sck_s[1] &  sck_s[2];
wire mosi_bit  = mosi_s[1];
```

- **Why synchronise:** SCK, CS_n and MOSI come from the RP2350. They change at any time, not on our clock
  edge. If a flop samples a signal while it changes, the flop can go **metastable** (neither 0 nor 1 for a
  short time). Two flops in a row make this very unlikely. It is the same trick as in `uart_rx.v`.
- **Why 3 flops for SCK:** `sck_s[1]` is the synchronised SCK now. `sck_s[2]` is the same signal one clock
  earlier. "Now 1, before 0" = a **rising edge**. That needs the third flop.
- **Why MOSI has only 2 flops:** `mosi_s[1]` has the same delay as `sck_s[1]`. So when `sck_rise` fires,
  `mosi_bit` is the MOSI value from the moment SCK rose. Both are delayed by the same 2 clocks, so they stay
  lined up.
- The reset value of `cs_s` is `11` (not selected). Otherwise the chip would think a command had started
  just after reset.

Waveform (one rising SCK edge, `clk` = 20 ns):

```
 clk       _/‾\_/‾\_/‾\_/‾\_/‾\_/‾\_
 SCK pin   ____/‾‾‾‾‾‾‾‾‾‾‾‾‾‾‾‾‾‾‾‾
 sck_s[0]  ______/‾‾‾‾‾‾‾‾‾‾‾‾‾‾‾‾‾‾
 sck_s[1]  __________/‾‾‾‾‾‾‾‾‾‾‾‾‾‾
 sck_s[2]  ______________/‾‾‾‾‾‾‾‾‾‾
 sck_rise  __________/‾‾‾\__________   ← 1 for exactly one clock
```

### 4.3 Block 2: assembling a byte

```verilog
reg [2:0]  bit_cnt;     // bits received in the current byte
reg [6:0]  shift_in;    // the first 7 bits of the current byte
wire [7:0] rx_byte   = {shift_in, mosi_bit};
wire       byte_done = sck_rise && (bit_cnt == 3'd7);
...
if (sck_rise) begin
    shift_in <= rx_byte[6:0];
    bit_cnt  <= bit_cnt + 3'd1;
end
```

On each rising edge, the new MOSI bit enters at the bottom and the old bits move up. MSB first.

Example: the RP2350 sends `0x06` = `0000 0110`.

| Rising edge | MOSI | `shift_in` after | `bit_cnt` after |
|---|---|---|---|
| 1 | 0 | `000 0000` | 1 |
| 2 | 0 | `000 0000` | 2 |
| 3 | 0 | `000 0000` | 3 |
| 4 | 0 | `000 0000` | 4 |
| 5 | 0 | `000 0000` | 5 |
| 6 | 1 | `000 0001` | 6 |
| 7 | 1 | `000 0011` | 7 |
| 8 | 0 | (`rx_byte` = `0000 0110` = **0x06**, `byte_done` = 1) | 0 (3 bits wrap 7 → 0) |

**Trick:** on the 8th edge the code does not wait for `shift_in` to update. It uses
`rx_byte = {shift_in, mosi_bit}` directly. So the complete byte is ready **in the same clock** as
`byte_done`.

### 4.4 Block 3: which byte of the command is this?

```verilog
if (byte_done) begin
    if (byte_idx != 3'd7) byte_idx <= byte_idx + 3'd1;
    case (byte_idx)
        3'd0: ...   // command byte
        3'd1: ...
        ...
```

`byte_idx` counts the bytes since CS_n fell: 0 is the command, 1 is the first argument, and so on.
It stops at 7, so extra bytes do nothing. When CS_n goes high, `byte_idx`, `bit_cnt` and `tx_shift` go back
to 0, ready for the next command.

What happens at each byte:

| `byte_idx` | Action |
|---|---|
| 0 | store `cmd`. If `cmd` = `06`, load the status byte into `tx_shift` (it goes out on the next byte). |
| 1 | store `b1`. `03` → `run_mask = rx_byte`. `07` → clear IRQ flags. `05` → read a word from the receive queue (see 4.6). |
| 2 | store `b2`. `05` → load the low byte of the word into `tx_shift`. |
| 3 | store `b3`. `01` → write program memory. `04` → push into a transmit queue. |
| 4 | `02` → write a setting. |

Example: `01 05 06 44`. At byte 3, `imem_we = 1`, `imem_addr = b1[4:0] = 5`,
`imem_data = {b2, rx_byte} = {0x06, 0x44} = 0x0644`. Address 5 now holds `JMP X--, 4 [6]`.

### 4.5 Block 4: one-clock strobes

```verilog
// Strobes last one clock cycle
imem_we  <= 1'b0;
cfg_we   <= {NUM_SM{1'b0}};
txq_push <= {NUM_SM{1'b0}};
rxq_pop  <= {NUM_SM{1'b0}};
irq_clr  <= 2'b00;
```

At the top of every clock, these signals are set back to 0. A later line in the same block can set one to 1.
In Verilog, **the last `<=` to a signal in a block wins**. So a strobe is 1 for exactly one clock: one SPI
command gives exactly one memory write or one queue push.

`run_mask` is **not** in this list. It is a level, not a strobe, and keeps its value until the next `03` command.

### 4.6 Block 5: reading a receive queue (command 05)

```verilog
generate
    for (s = 0; s < NUM_SM; s = s + 1) begin : g_sel
        assign rd_sm_onehot[s] = (rx_byte == s);   // command 05: the byte arriving now
        assign b1_onehot[s]    = (b1 == s);        // commands 02 and 04: stored byte 1
    end
endgenerate

always @(*) begin
    rd_word_r = 16'd0;  rd_valid_r = 1'b0;
    for (k = 0; k < NUM_SM; k = k + 1)
        if (rd_sm_onehot[k] && !rxq_empty[k]) begin
            rd_word_r  = rxq_data[k*16 +: 16];
            rd_valid_r = 1'b1;
        end
end
```

- `rd_sm_onehot` has one bit per state machine. Bit *k* is 1 when the byte just received equals *k*.
  For `05 01`, `rd_sm_onehot = 10`.
- The `always @(*)` loop is a **multiplexer**. It picks the front word of the named queue. If that queue is
  empty, the word is 0 and `rd_valid` is 0.
- At byte 1: `tx_shift <= rd_word[15:8]` (high byte goes out next), `rd_lo <= rd_word[7:0]` (kept for later),
  and the queue is popped, **only** if it had data.
- At byte 2: `tx_shift <= rd_lo`.

So for `05 01 00 00`, MISO carries: `00` (nothing yet), `00` (nothing yet), **hi**, **lo**.

`b1_onehot` is used the same way at bytes 3 and 4: `txq_push <= b1_onehot` (command 04) and
`cfg_we <= b1_onehot` (command 02). Only the named state machine gets the strobe.

**A bug the harden found here.** The first version wrote these two strobes with a `for (k = ...)` loop
inside the clocked block, and the combinational read mux used the **same** `integer k`. Icarus and Verilator
accepted it, and all RTL tests passed. Yosys did not: one variable assigned in two `always` blocks has two
drivers, and the copy in the clocked block became a 32-bit register driven by constants. LibreLane stopped at
"2 Yosys check errors". Rules: never share a loop variable between `always` blocks, and prefer a `generate`
decode over a `for` loop inside a clocked block.

Honest note: if the queue is empty, the chip answers `00 00`, the same as a real word `0x0000`.
Read the status byte (bit 1 or bit 3) first.

### 4.7 Block 6: MISO, the answer path

```verilog
assign miso = selected ? tx_shift[7] : 1'b0;
...
if (sck_fall) begin
    if (tx_load) begin                       // first falling edge after a byte ended:
        tx_shift <= tx_next;                 //   the next reply byte goes on MISO now
        tx_load  <= 1'b0;
    end else if (bit_cnt != 3'd0) begin      // every other falling edge: next bit
        tx_shift <= {tx_shift[6:0], 1'b0};
    end
end
...
if (byte_done) begin                         // 8th RISING edge of a byte
    tx_next <= 8'h00;  tx_load <= 1'b1;      // reply for the next byte: 00 unless set below
    ...  tx_next <= status / rd_word[15:8] / rd_lo;
end
```

SPI mode 0: the master reads MISO on the **rising** edge of SCK. So MISO may change **only on falling
edges**, half a period away from any read. That includes the change from one byte to the next.

- `tx_shift[7]` is always on the MISO pin.
- On each falling edge inside a byte, `tx_shift` moves left by one, so the next bit comes out.
- When a byte ends (`byte_done`, on a rising edge), the next reply byte is only **prepared** in `tx_next`.
  It goes on MISO at the **next falling edge**. Until then the last bit of the previous byte stays valid.

**Why (a bug found on the FPGA, 17 Dec 2026).** The first version wrote the next reply byte straight into
`tx_shift` at `byte_done`. The chip sees SCK edges 2–3 clocks late, so MISO changed about **60 ns after the
rising edge** where the host reads the previous byte's last bit. A host that reads exactly at the edge (the
original simulation) never noticed. The ESP32 reads a little later and got the next byte's first bit instead:
`0xCB34` was read as `0xCA34`. Only the last bit of the high byte of command 05 was affected, and only when it
differed from the first bit of the low byte. The fix gives that bit a hold time of half an SCK period.
`test_spi_read_hold_time` reads 11 words with the host sampling at 0–95 % of the half period after the edge:
the old code fails (9 wrong words from 80 ns on), the fixed code passes.

Example: `06 00`, status = `0x0A`:

```
 byte:          |-------- 06 (command) --------|-------- 00 (dummy) ---------|
 SCK rising:     1  2  3  4  5  6  7  8          1  2  3  4  5  6  7  8
 tx_next:                               0A (prepared at the 8th rising edge)
 tx_shift:      00000000 ..............00 ↓0A  0A→14→28→50→A0→40→80→00
 MISO (bit 7):   0  0  0  0  0  0  0  0          0  0  0  0  1  0  1  0  = 0x0A
                                         ^ falling edge after the 8th rising edge: tx_shift = tx_next
```

**Speed limit.** The chip sees an SCK edge about 2–3 clocks after it happens (synchroniser), and MISO changes
1 clock after that. The master reads MISO half an SCK period later. In simulation with ideal wires, all tests
pass at SCK = clk/16, clk/8 and clk/6 (8.3 MHz at 50 MHz). Faster was not tried. The real pads and the board
add delay, so the rule is **SCK at or below clk/8 (6.25 MHz)**. Loading a full 32-instruction program takes 128 bytes ≈ 0.2 ms at that speed,
which is fine.

---

## 5. `prog_mem.v`: the program memory

```verilog
reg [15:0] mem [0:31];          // 32 words of 16 bits

always @(posedge clk or negedge rst_n) begin
    if (!rst_n) begin
        for (i = 0; i < 32; i = i + 1) mem[i] <= 16'h0000;   // 0x0000 = JMP 0
    end else if (we) begin
        mem[waddr] <= wdata;
    end
end

generate
    for (s = 0; s < NUM_SM; s = s + 1) begin : g_rd
        assign rdata[s*16 +: 16] = mem[raddr[s*5 +: 5]];
    end
endgenerate
```

- **Storage:** `reg [15:0] mem [0:31]` is an array of 32 registers. Synthesis makes **512 flip-flops**
  (32 × 16).
- **Reset:** every word becomes `0x0000`. Decoded, that is `JMP 0` (opcode 000, always, address 0). A state
  machine started with an empty memory just loops at address 0 and does nothing harmful.
- **Write port:** one, used by the host (command 01).
- **Read ports:** one per state machine. `mem[raddr]` with a variable index becomes a **32-to-1
  multiplexer**, 16 bits wide. The read is **combinational**: when the PC changes, the new instruction
  appears in the same clock.

Honest notes:

1. **Size.** This block alone is about 2,750 generic cells: 512 flops plus two 32-to-1 muxes. That is about a
   quarter of the chip.
2. **SRAM later.** A real SRAM macro gives the data **one clock after** the address. This design expects it
   in the **same** clock. Swapping in an SRAM changes the state machine: it would have to fetch the next
   instruction one cycle early. That is not a one-file change. Decide before January.
3. The memory can be written while a state machine runs. The state machine then runs the new instruction at
   its next tick. Stop the state machines (`03 00`) before you load a program.

---

## 6. `pio_pins.v`: the pin unit

This block owns the 20 protocol pins. The state machines **ask** to write pins. This block decides and stores.

### 6.1 The pin map

| Pin number in a program | Chip pin | Direction |
|---|---|---|
| 0–7 | `uio[0]`–`uio[7]` | set by the program (`SET PINDIRS` / `OUT PINDIRS`) |
| 8–14 | `uo[0]`–`uo[6]` | always output |
| 15–19 | `ui[3]`–`ui[7]` | always input |
| 20–31 | (none) | read as 0, writes are ignored |

The state machines use **32 virtual pins** (0..31) because a 5-bit pin number can name 32 pins. Only 0..19 exist.

### 6.2 The registers

```verilog
reg [19:0] pin_out;     // the value each pin drives
reg [19:0] pin_dir;     // 1 = drive (only used for pins 0..7)
```

One value and one direction for each pin. Both reset to 0: every pin low, every `uio` pin an input.

### 6.3 Merging the write requests

```verilog
always @(*) begin
    nx_out = {12'd0, pin_out};
    nx_dir = {12'd0, pin_dir};
    for (s = 0; s < NUM_SM; s = s + 1) begin
        nx_out = (nx_out & ~pin_mask[s*32 +: 32]) | (pin_val[s*32 +: 32] & pin_mask[s*32 +: 32]);
        nx_dir = (nx_dir & ~dir_mask[s*32 +: 32]) | (dir_val[s*32 +: 32] & dir_mask[s*32 +: 32]);
    end
end
```

Each state machine sends a **mask** (which pins it writes) and a **value**. The formula
`(old & ~mask) | (val & mask)` means: "where mask is 1, take the new value. Where mask is 0, keep the old one."

Example: pin_out = `...0000 0000`, SM0 writes pin 8 = 1:
`mask = 1 << 8`, `val = 1 << 8` → bit 8 becomes 1, every other bit stays.

The loop applies SM0 first, then SM1. So if both write the same pin in the same clock, **SM1 wins**. Same rule
as the RP2040.

### 6.4 The input synchroniser

```verilog
sync1 <= {ui_hi, uio_in};       // ui[7:3] and uio[7:0]: 13 bits
sync2 <= sync1;
```

Two flops per input pin, for the same metastability reason as 4.2. Cost: a state machine sees an input
change **2 clocks late**. At 50 MHz that is 40 ns, much shorter than a UART bit (8.7 µs at 115,200 baud).

### 6.5 What the state machines read

```verilog
assign pins_in = {12'd0, sync2[12:8], pin_out[14:8], sync2[7:0]};
//                20-31   15-19       8-14           0-7
```

Pins 8..14 are outputs only, so their "input" is our own output value. A program can read back what it drives.

### 6.6 The outputs

```verilog
assign uo_pins = pin_out[14:8];   // → uo[6:0]
assign uio_out = pin_out[7:0];
assign uio_oe  = pin_dir[7:0];    // 1 = the chip drives the uio pad
```

**Open-drain (I2C).** Keep `pin_out` = 0 and switch `pin_dir`. Direction 1 drives the wire low. Direction 0
releases it, and the pull-up resistor pulls it high. `test_i2c_start_open_drain` (9.4.3) checks this.

---

## 7. `fifo.v`: the queues

This is the same file as in your UART, SPI and USB projects (ported from Dhruv's repo). `PROTOCOLS_EXPLAINED.md`
explains it line by line. What matters here:

- It is used 4 times: one transmit and one receive queue per state machine, each with `W=16, DEPTH_LOG2=2`
  (4 words of 16 bits).
- `dout` is **combinational**: it always shows the oldest word. So `PULL` can take the word and pop it in the
  **same** clock: `nx_osr = txq_data` and `txq_pop = 1` together.
- A push to a full queue is **ignored** (`if (push && !full)`). The host must check the status byte (bit 0 or
  bit 2) before it pushes. `test_queue_full_and_stop` (9.4.3) checks the "full" bit.

---

## 8. `pio_sm.v`: the state machine

This is the heart of the chip, and the biggest file (484 lines). It is instantiated twice.

### 8.1 The ports

| Port | Direction | Meaning |
|---|---|---|
| `en` | in | 1 = run. From `run_mask[s]`. |
| `pc_o` | out | Address to read from program memory. |
| `instr` | in | The instruction at that address (same clock). |
| `pins_in` | in | All 32 virtual pins, synchronised. |
| `pin_mask`, `pin_val` | out | Pin values to write this clock. |
| `dir_mask`, `dir_val` | out | Pin directions to write this clock. |
| `txq_data`, `txq_empty`, `txq_pop` | in/in/out | Transmit queue: front word, empty flag, "take it". |
| `rxq_data`, `rxq_full`, `rxq_push` | out/in/out | Receive queue: word (= ISR), full flag, "store it". |
| `irq_flags`, `irq_set`, `irq_clr` | in/out/out | The 2 shared IRQ flags. |
| `cfg_we`, `cfg_sel`, `cfg_data` | in | A setting write from the host (command 02). |

### 8.2 The opcodes

```verilog
localparam OP_JMP  = 3'b000;   localparam OP_OUT  = 3'b011;   localparam OP_IRQ  = 3'b110;
localparam OP_WAIT = 3'b001;   localparam OP_PP   = 3'b100;   localparam OP_SET  = 3'b111;
localparam OP_IN   = 3'b010;   localparam OP_MOV  = 3'b101;
```

`localparam` is a named constant. `OP_PP` covers both PUSH and PULL. Bit 7 of the instruction tells them apart.

### 8.3 The settings (configuration registers)

The host writes these with `02 sm sel hi lo`. `{hi, lo}` is the 16-bit value.

| `sel` | Name | Bits of `{hi, lo}` | Reset value | Meaning |
|---|---|---|---|---|
| 0 | `clkdiv` | 15:0 | 1 | One tick every `clkdiv` clocks. 0 and 1 both mean every clock. |
| 1 | pin bases | 4:0 `out_base`, 9:5 `set_base`, 14:10 `in_base` | 0, 0, 0 | First pin for OUT/MOV, for SET, for IN/WAIT PIN. |
| 2 | exec control | 2:0 `set_count`, 7:3 `jmp_pin`, 8 `out_shr`, 9 `in_shr`, 14:10 `out_count` | `0x0701` | See below. |
| 3 | wrap | 12:8 `wrap_bot`, 4:0 `wrap_top` | 0, 31 | After `wrap_top`, go to `wrap_bot`. |
| 4 | PC | 4:0 | – | Jump now. Also clears the delay, the divider counter and any IRQ wait. |

Setting 2 in detail:

| Field | Meaning | Reset |
|---|---|---|
| `set_count` | How many pins `SET PINS` / `SET PINDIRS` touch (1 to 5). | 1 |
| `jmp_pin` | Which pin (absolute number) `JMP PIN` tests. | 0 |
| `out_shr` | 1 = OSR shifts right (LSB goes out first, UART). 0 = shifts left (MSB first, SPI). | 1 |
| `in_shr` | 1 = ISR shifts right (new bits enter at the top). 0 = shifts left (new bits enter at the bottom). | 1 |
| `out_count` | How many pins `MOV PINS` writes. | 1 |

Example: `02 00 01 01 08`. sm = 0, sel = 1, value = `0x0108` = `0000 0001 0000 1000`:
`out_base` = bits 4:0 = `01000` = 8. `set_base` = bits 9:5 = `01000` = 8. `in_base` = 0.
So OUT and SET both start at pin 8 = `uo[0]`.

### 8.4 The run-time registers

```verilog
reg [4:0]  pc;           // program counter
reg [15:0] x, y;         // scratch registers / loop counters
reg [15:0] osr, isr;     // output and input shift registers
reg [4:0]  osr_cnt;      // bits shifted out of OSR since the last PULL (16 = empty)
reg [4:0]  delay_cnt;    // ticks left in the current delay
reg [15:0] div_cnt;      // clock divider counter
reg        irq_waiting;  // an "IRQ wait" instruction set its flag and now waits
```

`assign rxq_data = isr;`: the receive queue always sees ISR. `PUSH` only says **when** to store it.

### 8.5 Timing: tick and exec

```verilog
wire tick = en && ((clkdiv <= 16'd1) || (div_cnt == clkdiv - 16'd1));
wire exec = tick && (delay_cnt == 5'd0);
```

- `tick` is 1 for one clock every `clkdiv` clocks, only while the state machine is enabled.
- `exec` is 1 on a tick when no delay is left. **Only then** does an instruction run.

Example: `clkdiv` = 3, program `SET PINS,0 [1]` then `SET PINS,1`.

```
 clk edge:     0   1   2   3   4   5   6   7   8
 div_cnt:      0   1   2   0   1   2   0   1   2
 tick:         .   .   1   .   .   1   .   .   1
 delay_cnt:    0   0   0   1   1   1   0   0   0
 exec:         .   .   1   .   .   .   .   .   1
 runs:                SET PINS,0 [1]             SET PINS,1
                      (delay_cnt = 1)  (tick: 1 → 0)
 pin:          ?   ?   ?   0   0   0   0   0   0   → 1 after edge 8
```

`SET PINS,0 [1]` takes 2 ticks (1 + delay 1) = 6 clocks. **Every instruction takes 1 + delay ticks, except
one that stalls.** That rule is why the timing is exact.

### 8.6 The instruction fields

```verilog
wire [2:0] op    = instr[15:13];
wire [4:0] delay = instr[12:8];
wire [2:0] a_hi  = instr[7:5];
wire [4:0] a_lo  = instr[4:0];

wire [4:0]  nbits = ((a_lo == 5'd0) || (a_lo > 5'd16)) ? 5'd16 : a_lo;
wire [15:0] nmask = (nbits == 5'd16) ? 16'hFFFF : ((16'h0001 << nbits) - 16'h0001);
```

Example: `0x0644` = `000 00110 010 00100` → `op = 000` (JMP), `delay = 6`, `a_hi = 010` (X--), `a_lo = 4`
(address).

`nbits` is the bit count for `IN` and `OUT`. 0 means 16 (as in PIO, where 0 means 32). Values 17–31 are
clamped to 16, because the registers are only 16 bits.

`nmask` has `nbits` ones at the bottom. `nbits = 3` → `(1 << 3) - 1` = `0000 0000 0000 0111`.

### 8.7 Helper functions

```verilog
function [31:0] rotl32(input [31:0] v, input [4:0] s);
    rotl32 = (v << s) | (v >> (6'd32 - {1'b0, s}));
endfunction
```

**Rotate left** by `s`. Bits that fall off the top come back at the bottom. Used to move a pin write to its
base pin. Example: write 1 pin at base 8 → `rotl32(32'h1, 8)` = `0x0000_0100` = bit 8.
Why rotate and not shift: with base 30 and 4 pins, PIO wraps to pins 30, 31, 0, 1. Rotation gives the same.

`6'd32 - s` uses 6 bits on purpose: with 5 bits, 32 does not fit.

- `rotr32`: rotate right. Used for `pins_rel` (8.8).
- `rev16`: reverses the bit order (bit 0 ↔ bit 15). Used by `MOV x, ::y`. `0x0015` → `0xA800`.
- `lowmask32(n)`: `n` ones at the bottom, for "write `n` pins".

### 8.8 Two helper signals

```verilog
wire [31:0] pins_rel    = rotr32(pins_in, in_base);
wire [4:0]  pc_next_seq = (pc == wrap_top) ? wrap_bot : pc + 5'd1;
```

- `pins_rel` turns the pins so that **bit 0 = pin `in_base`**. Then `IN PINS, 1` simply takes bit 0. Example:
  `in_base = 15`, so `pins_rel[0]` = pin 15 = `ui[3]`. The UART RX program says `WAIT 0 PIN 0`, and it watches
  `ui[3]`.
- `pc_next_seq` is the next address when nothing jumps. This is the **wrap**. UART TX has wrap 1..6: after
  address 6 the PC goes to 1, not 7. `SET PINS,1` at address 0 therefore runs only once. The loop costs
  **no** instruction and **no** tick.

### 8.9 The execute block: one big `always @(*)`

This block answers one question: **"If the instruction at PC runs now, what will every register be after it?"**
It does not change anything. It computes `nx_...` ("next") values. The register block (8.12) stores them only
when `exec` is 1 and `stall` is 0.

Step 1, defaults: the instruction changes nothing, and the PC goes to `pc_next_seq`.

```verilog
stall = 1'b0;  nx_pc = pc_next_seq;  nx_x = x;  nx_y = y;  nx_osr = osr;  nx_isr = isr;  ...
```

Step 2, `case (op)`: each opcode overrides only what it changes. Each one is explained below.

#### JMP (`000`)

| Bits 7:5 | Condition | Jump when | Also |
|---|---|---|---|
| `000` | (always) | always | |
| `001` | `!X` | X = 0 | |
| `010` | `X--` | X ≠ 0 | X = X − 1, **always** (also when X = 0) |
| `011` | `!Y` | Y = 0 | |
| `100` | `Y--` | Y ≠ 0 | Y = Y − 1, always |
| `101` | `X!=Y` | X ≠ Y | |
| `110` | `PIN` | pin `jmp_pin` = 1 | |
| `111` | `!OSRE` | `osr_cnt` < 16 (OSR not empty) | |

```verilog
3'b010: begin cond = (x != 16'd0); nx_x = x - 16'd1; end
...
if (cond) nx_pc = a_lo;
```

The test uses the **old** X and the decrement still happens. This is how PIO works. With `SET X,7` the loop
body runs 8 times: X = 7, 6, 5, 4, 3, 2, 1 → jump. X = 0 → no jump, and X becomes `0xFFFF` (harmless,
the next `SET X` overwrites it).

#### WAIT (`001`)

| Bit 7 | Bits 6:5 | Bits 4:0 |
|---|---|---|
| value to wait for | `00` absolute pin, `01` pin relative to `in_base`, `10` IRQ flag, `11` reserved | pin or flag number |

```verilog
if (wait_val != a_hi[2]) stall = 1'b1;
else if (a_hi[1:0] == 2'b10 && a_hi[2]) irq_clr[a_lo[0]] = 1'b1;
```

If the pin does not have the wanted value: **stall**. The PC stays. The instruction runs again on the next
tick, and again, until the pin changes. `WAIT 1 IRQ n` also clears the flag when it sees it (PIO does the same),
so two state machines can hand over work.

Example: `0x2020` = `001 00000 0 01 00000` = `WAIT 0 PIN 0`. Wait until pin `in_base + 0` is 0 (a UART start bit).

#### IN (`010`)

| Bits 7:5 | Source |
|---|---|
| `000` | pins (from `in_base`) |
| `001` / `010` | X / Y |
| `011` | NULL (zeros) |
| `110` / `111` | ISR / OSR |

Bits 4:0 = how many bits (0 = 16).

```verilog
data = src & nmask;
if (in_shr) begin  in_tmp = {data, isr} >> nbits;  nx_isr = in_tmp[15:0];  end
else        begin  nx_isr = (isr << nbits) | data;                          end
```

Shift right (`in_shr = 1`): put the new bits on top of ISR, as one 32-bit word, and shift right by `nbits`.
The new bits land at the top of ISR, and the oldest bits fall off the bottom.

Example, `IN PINS, 1` with pin = 1 and ISR = `0x0000`:
`{0x0001, 0x0000} >> 1` = `0x0000_8000` → ISR = `0x8000`. The bit entered at the top.

After 8 of these, the received byte sits in ISR bits 15:8. That is why the UART RX program ends with
`IN NULL, 8` (`0x4068`): it shifts in 8 zeros, so the byte moves down to bits 7:0. Then `PUSH` sends `0x0041`,
not `0x4100`.

#### OUT (`011`)

| Bits 7:5 | Destination |
|---|---|
| `000` | pins (from `out_base`, `nbits` pins) |
| `001` / `010` | X / Y |
| `011` | NULL (bits are thrown away) |
| `100` | pin directions |
| `101` | PC (a computed jump) |
| `110` | ISR |
| `111` | EXEC: **not supported** (does nothing) |

```verilog
if (out_shr) begin data = osr & nmask;             nx_osr = osr >> nbits; end   // LSB first
else         begin data = osr >> (5'd16 - nbits);  nx_osr = osr << nbits; end   // MSB first
cnt_sum    = {1'b0, osr_cnt} + {1'b0, nbits};
nx_osr_cnt = (cnt_sum > 6'd16) ? 5'd16 : cnt_sum[4:0];
```

- Shift right: take the **lowest** `nbits` bits, then shift OSR right. OSR = `0x0041`, `OUT PINS,1` → pin = 1,
  OSR = `0x0020`.
- Shift left: take the **highest** `nbits` bits, then shift left. OSR = `0xA500`, `OUT PINS,1` → pin = 1
  (bit 15), OSR = `0x4A00`. The SPI master test uses this.
- `osr_cnt` counts the bits used. It stops at 16 (= empty). `JMP !OSRE` reads it.

#### PUSH / PULL (`100`)

| Bit 7 | Bit 6 | Bit 5 | Bits 4:0 |
|---|---|---|---|
| 1 = PULL, 0 = PUSH | not used | 1 = block | not used |

PULL:

| Transmit queue | `block` | Result |
|---|---|---|
| has data | – | OSR = front word, pop it, `osr_cnt` = 0 |
| empty | 1 | **stall** (wait for the host) |
| empty | 0 | OSR = X (PIO's rule: a default value) |

PUSH:

| Receive queue | `block` | Result |
|---|---|---|
| has room | – | store ISR, ISR = 0 |
| full | 1 | **stall** (wait for the host to read) |
| full | 0 | the data is lost, ISR = 0 |

Example: `0x80A0` = `100 00000 1 0 1 00000` = `PULL block`.

#### MOV (`101`)

| Bits 7:5 destination | Bits 4:3 operation | Bits 2:0 source |
|---|---|---|
| `000` pins (`out_count` pins from `out_base`) | `00` copy | `000` pins |
| `001` X | `01` invert (`~`) | `001` X |
| `010` Y | `10` bit-reverse (`::`) | `010` Y |
| `101` PC | `11` copy | `011` NULL |
| `110` ISR | | `101` STATUS: `0xFFFF` if the transmit queue is empty, else 0 |
| `111` OSR (and `osr_cnt` = 0) | | `110` ISR |
| `011`, `100`: nothing (EXEC not supported) | | `111` OSR |

Example: `0xA022` = `101 00000 001 00 010` = `MOV X, Y`.

#### IRQ (`110`)

| Bit 6 | Bit 5 | Bit 0 |
|---|---|---|
| 1 = clear the flag | 1 = set, then wait until it is cleared | which flag (0 or 1) |

```verilog
if (a_hi[1])            irq_clr[a_lo[0]] = 1'b1;                    // IRQ CLEAR n
else if (irq_waiting) begin                                          // 2nd tick onward
    if (irq_flags[a_lo[0]]) begin stall = 1'b1; nx_irq_waiting = 1'b1; end
end else begin                                                       // 1st tick
    irq_set[a_lo[0]] = 1'b1;
    if (a_hi[0]) begin stall = 1'b1; nx_irq_waiting = 1'b1; end      // IRQ WAIT n
end
```

`IRQ WAIT` needs **two** phases: set the flag once, then wait. The `irq_waiting` register remembers that the
flag is already set, so it is not set again on every tick.

#### SET (`111`)

| Bits 7:5 | Destination | Bits 4:0 |
|---|---|---|
| `000` | pins (`set_count` pins from `set_base`) | value 0–31 |
| `001` / `010` | X / Y | |
| `100` | pin directions | |

Example: `0xE783` = `111 00111 100 00011` = `SET PINDIRS, 3 [7]`. With `set_count` = 2 and `set_base` = 0,
pins 0 and 1 become outputs. For I2C that pulls SDA and SCL low.

### 8.10 One shared rotator for pin writes

```verilog
wr_mask32 = rotl32(lowmask32(wr_cnt), wr_base);
wr_val32  = rotl32({16'd0, wr_data}, wr_base);
pin_mask  = wr_pins ? wr_mask32 : 32'd0;   pin_val = wr_val32;
dir_mask  = wr_dirs ? wr_mask32 : 32'd0;   dir_val = wr_val32;
```

OUT, MOV and SET can all write pins or directions. They do not write them directly. Each one fills in
`wr_pins`/`wr_dirs`, `wr_base`, `wr_cnt` and `wr_data`, and this single piece of code places the bits.

Why: the first version had its own pair of rotators (mask and value) in every branch that writes pins.
Only one instruction runs at a time, so all but one pair were always idle. Sharing them cut the state machine from about 4,870 to about 3,750
generic cells (−23 %). In hardware, every `rotl32(...)` you **write** is a separate circuit, even if only one
"runs".

### 8.11 Side effects only on `exec`

```verilog
if (!exec) begin
    pin_mask = 32'd0;  dir_mask = 32'd0;  txq_pop = 1'b0;  rxq_push = 1'b0;
    irq_set  = 2'b00;  irq_clr  = 2'b00;
end
```

The execute block computes values on **every** clock. This block makes sure that only a real execution has
an effect outside the state machine. Without it, `PULL` would pop the queue on every clock between ticks.

Stalled instructions also produce no side effects. The only stalled side effect is `IRQ WAIT`'s first
`irq_set`, which is exactly what we want.

### 8.12 The register block

```verilog
if (!en || tick) div_cnt <= 16'd0;
else             div_cnt <= div_cnt + 16'd1;

if (tick && delay_cnt != 5'd0) begin
    delay_cnt <= delay_cnt - 5'd1;               // still in the delay of the last instruction
end else if (exec) begin
    irq_waiting <= nx_irq_waiting;
    if (!stall) begin
        pc <= nx_pc;  x <= nx_x;  y <= nx_y;  osr <= nx_osr;  isr <= nx_isr;
        osr_cnt <= nx_osr_cnt;
        delay_cnt <= delay;                      // start this instruction's delay
    end
end

if (cfg_we) begin
    case (cfg_sel) ... endcase                   // host settings, written last so they win
end
```

Three things happen here:

1. **Divider:** count clocks, and go back to 0 on each tick. Hold at 0 while stopped.
2. **Delay or execute:** a tick with delay left only counts the delay down. A tick with no delay left runs the
   instruction. On a stall, nothing changes and the delay does **not** start. The delay starts only after the
   instruction completes. Example: `WAIT 0 PIN 0 [3]` waits for the pin, **then** waits 3 more ticks.
3. **Settings:** written last in the block, so a settings write wins over execution in the same clock.
   Setting 4 (PC) also clears `delay_cnt`, `div_cnt` and `irq_waiting`, so the jump is clean.

### 8.13 A full trace: UART TX sends "A" (`clkdiv` = 1, so 1 tick = 1 clock)

Program: wrap 1..6, `out_base = set_base = 8`.

| Tick | PC | Instruction | Pin 8 after | OSR after | X after | Note |
|---|---|---|---|---|---|---|
| 0 | 0 | `SET PINS,1` | 1 | 0000 | 0 | line idles high |
| 1 | 1 | `PULL block` | 1 | 0000 | 0 | queue empty: **stall** |
| … | 1 | `PULL block` | 1 | | | host pushes `0x0041` |
| t | 1 | `PULL block` | 1 | 0041 | 0 | pop |
| t+1 | 2 | `SET X,7` | 1 | 0041 | 7 | |
| t+2 | 3 | `SET PINS,0 [7]` | **0** | 0041 | 7 | start bit, 8 ticks |
| t+10 | 4 | `OUT PINS,1` | **1** | 0020 | 7 | data bit 0 |
| t+11 | 5 | `JMP X--,4 [6]` | 1 | 0020 | 6 | jump, 7 ticks |
| t+18 | 4 | `OUT PINS,1` | **0** | 0010 | 6 | data bit 1 |
| … | | | | | | 6 more bits |
| t+66 | 4 | `OUT PINS,1` | **0** | 0000 | 0 | data bit 7 |
| t+67 | 5 | `JMP X--,4 [6]` | 0 | 0000 | FFFF | X was 0: no jump |
| t+74 | 6 | `SET PINS,1 [7]` | **1** | | | stop bit, 8 ticks |
| t+82 | 1 | `PULL block` | 1 | | | wrap: back to address 1 |

Every bit is exactly 8 ticks. The test `test_uart_tx_bit_timing` measures this on the pin: 24 clocks per bit
at `clkdiv` = 3.

---

## 9. The tests

### 9.1 `test/tb.v`

A Verilog wrapper. It instantiates `tt_um_SiddMadeUp_pio` as `user_project`, makes `reg`s for the inputs so
Python can drive them, and dumps every signal to `tb.fst` for the waveform viewer. Same as the template, with
the module name changed.

### 9.2 `test/Makefile`

The template Makefile with one change:

```make
PROJECT_SOURCES = tt_um_SiddMadeUp_pio.v spi_host.v prog_mem.v pio_sm.v pio_pins.v fifo.v
```

`make -B` builds with Icarus and runs every `@cocotb.test()` in `test.py`. `GATES=yes` runs the same tests on
the gate-level netlist after a harden.

### 9.3 `test/pio_asm.py`: the instruction encoder

One Python function per instruction. Each one builds the 16 bits:

```python
def _ins(op, delay, args):
    return (op << 13) | (delay << 8) | args

def jmp(addr, cond="", d=0):
    return _ins(0b000, d, (JMP_COND[cond] << 5) | (addr & 0x1F))
```

`jmp(4, "x--", d=6)` → `(0 << 13) | (6 << 8) | (2 << 5) | 4` = `0x0644`.

It checks ranges: a delay over 31, or a SET value over 31, raises an error instead of producing wrong bits.
It also has helpers for settings: `pin_bases(out_base=8, set_base=8)` → `0x0108`.

Honest note: this is an **encoder**, not the text assembler. It has no labels, no `.wrap` and no `.program`.
The real assembler (reading `uart_tx.asm`) is still to do. The competition requires it.

### 9.4 `test/test.py`

#### 9.4.1 The `Host` class

It plays the RP2350.

- `xfer(bytes)` does one SPI transaction in mode 0: CS_n low, then for each bit: set MOSI, wait half a
  period, read MISO, raise SCK, wait, lower SCK. CS_n high at the end. It returns the bytes read on MISO.
- `write_instr`, `load`, `setting`, `run`, `push`, `read`, `status`, `clear_irq` each build one command.
  `read(1)` sends `05 01 00 00` and joins the last two answer bytes.
- `SPI_HALF` (clocks per half SCK period) comes from the environment, default 8. So
  `SPI_HALF=4 make -B` runs every test at a faster SPI clock.
- Inputs change on the **falling** edge of `clk`, so they are never sampled while they change.

#### 9.4.2 The helpers

- `uart_receive_simple`: watches a `uo` pin, finds the start bit, samples the middle of each bit, and checks
  the stop bit.
- `uart_send`: drives a UART frame onto a `ui` pin.

#### 9.4.3 The 10 tests

| Test | What it proves |
|---|---|
| `test_encodings` | The encoder gives the **same hex** as `ENGINE_EXPLAINED.md`, for 17 instructions. |
| `test_uart_tx` | SM0 with the UART TX program sends `0x41` then `0x42` back to back on `uo[0]`. |
| `test_uart_tx_bit_timing` | Every bit (start, 8 data, stop) is exactly 8 ticks = 24 clocks at divider 3. |
| `test_uart_rx` | SM1 receives `0x41` and `0xC3` on `ui[3]`. The status byte and the read-back words are right. |
| `test_full_uart_document_example` | The SPI byte sequence of `ENGINE_EXPLAINED.md` part 4.3, divider 54 (115,741 baud), TX looped back to RX. The chip answers `00 41`. |
| `test_spi_master` | **A protocol the chip was not designed for, with no RTL change.** An 8-instruction program makes SM0 an SPI master (MOSI `uo[1]`, SCK `uo[2]`, MISO `ui[4]`). A Python SPI slave receives `0xA5` and answers `0x3C`. Checks 8 SCK edges. |
| `test_i2c_start_open_drain` | `SET PINDIRS` with `set_count` = 2 gives open-drain I2C lines and a correct START: (SCL, SDA) goes (1,1) → (1,0) → (0,0). The output value stays 0. |
| `test_registers_mov_irq` | `SET`, `MOV` copy / invert / bit-reverse, `PUSH`, the `IRQ` flag in the status byte, and command `07`. |
| `test_jmp_conditions_and_wait` | `JMP X!=Y` (not taken), `JMP !X` (taken), `WAIT 1 GPIO 17` (waits for `ui[5]`), `JMP PIN`. |
| `test_queue_full_and_stop` | The transmit queue is full after 4 pushes. A stopped state machine does not drain it. A running one does. |

Two bugs that the tests found **in the tests** (not the RTL), and why they matter:

1. The first `test_uart_tx` started to watch the line **after** the push command. The state machine started the
   frame **during** the command, so the test missed the start bit. Fix: start the line monitor **before** the
   push (`cocotb.start_soon`). Lesson: with exact-timing hardware, the testbench must already be listening.
2. The first I2C test started to watch after the state machine had already left the idle state. Same fix.

One problem the tests found **in the document**: see 10.2.

---

## 10. Differences from ENGINE_EXPLAINED.md

`ENGINE_EXPLAINED.md` was written before the code. These points changed. That file is now updated to match,
except Part 5, which describes the planned software (assembler, golden model, `tbkit` models). Section 11 below
gives the real status of that software.

### 10.1 UART receive needs one more instruction

ISR shifts right, so after 8 `IN PINS, 1` the byte sits in ISR bits 15:8. The old document said `PUSH` gives
`0x0041`. The hardware gives `0x4100`. The fix is in the **program**, not the silicon: add `IN NULL, 8`
(`0x4068`) before `PUSH`. The RX program is now 6 instructions at addresses 7–12, with wrap 7..12.

| Address | Instruction | Hex |
|---|---|---|
| 7 | `WAIT 0 PIN 0` | `2020` |
| 8 | `SET X, 7 [10]` | `EA27` |
| 9 | `IN PINS, 1` | `4001` |
| 10 | `JMP X--, 9 [6]` | `0649` |
| 11 | `IN NULL, 8` | `4068` |
| 12 | `PUSH block` | `8020` |

### 10.2 Start SM0 before SM1 (a real-board problem)

Every pin resets to 0. So `uo[0]` (TX) is **low** until SM0 runs `SET PINS, 1`. If SM1 starts at the same moment
and its RX line is connected to our TX, SM1 sees the low line as a start bit and receives garbage. The test
caught this: it read `0x82` instead of `0x41`.

On a real board this also matters for any UART device on our TX pin. From reset until the program runs, it sees
a low line, which a UART reads as a "break". Rule: send `03 01` (start SM0, TX goes high) **before** `03 03`.
A better fix for later is a host command that sets the initial pin values before any state machine starts.

### 10.3 New things that the old document did not have

- **Setting 2 (exec control):** `set_count`, `jmp_pin`, shift directions and `out_count`. The I2C example
  needs `set_count` = 2: send `02 00 02 07 02` first.
- **Command 07:** clear IRQ flags.
- **`JMP X--` always decrements**, also when X is 0. The old document said it decrements only when it jumps.

### 10.4 Area: bigger than the estimate

The old document said "about 1,500 cells" per extra state machine. Generic Yosys synthesis gives:

| Block | Generic cells | Flip-flops |
|---|---|---|
| one `pio_sm` (without queues) | about 3,750 | 152 |
| `prog_mem` | about 2,750 | 512 |
| `spi_host` | about 440 | 141 |
| `pio_pins` | about 95 | 49 |
| **whole chip** (2 SMs, 4 queues) | **about 10,300** | **1,282** |

Measured with 4 state machines (`NUM_SM = 4` in a temporary copy): **about 19,800 generic cells and 1,874
flip-flops**. So each extra state machine costs about 4,700 cells: the state machine, its 2 queues, and one more
program-memory read port (`prog_mem` grows from about 2,750 to about 4,900 cells with 4 ports).

Generic Yosys cells are **not** IHP standard cells, and they say nothing about placement or wiring. Only a
harden gives the real utilisation. But the ratio is what matters for the 2-or-4 decision: 4 state machines
nearly **double** the chip.

---

## 11. Honest list: what is weak, untested or missing

**Not done yet:**

1. **Timing margin is smaller than in the earlier projects.** The first harden (16 Dec) met 50 MHz with
   +4.30 ns setup slack at the slow corner: the slowest path takes about 16 ns of the 20 ns clock (UART had
   +14 ns, SPI +11 ns). Anything added to the execute path (novelty logic, 4 state machines) eats this margin.
   If it runs out, the first fix is a register after the program-memory read.
2. **Only the local harden is done.** The official precheck runs in GitHub Actions, which needs the git repo.
3. **No golden model.** The tests check protocol results, not tick-by-tick agreement with an independent model.
4. **No text assembler.** `pio_asm.py` only encodes single instructions (9.3).
5. **No `docs/` ISA document** in the form the competition wants. This file and `ENGINE_EXPLAINED.md` are the
   start of one.

**Features in the RTL that no test covers yet:**

- `IRQ WAIT` (set, then wait for a clear)
- `OUT PC`, `MOV PC`, `OUT PINDIRS`, `OUT ISR`
- `MOV STATUS`, `MOV PINS`
- `PULL noblock` (OSR = X) and `PUSH noblock` (data lost)
- `WAIT IRQ`
- `JMP !OSRE`, `JMP Y--`, `JMP !Y`
- Both state machines writing the **same** pin in the same clock (SM1 should win)
- A settings write while the state machine runs

**Design limits (choices made on purpose for the basic version):**

- **No side-set.** PIO can change a pin "for free" in the delay field of any instruction. We use all 5 bits for
  delay. Without side-set, the SPI master needs a separate `SET` for each SCK edge, so it is slower.
- **No autopush / autopull.** The program must say `PUSH` and `PULL` itself. This costs one instruction each time.
- **`OUT EXEC` / `MOV EXEC` are not supported.** They do nothing.
- **"OSR empty" means 16 bits used.** There is no settable threshold. For 8-bit data, `JMP !OSRE` is true until
  16 bits have gone out.
- **16-bit registers.** A loop counter can go up to 65,535. A `SET` value can only be 0–31, so bigger counts need
  `PULL` + `OUT X` or `MOV`.
- **Only 32 instructions** for both state machines together. UART TX + RX already uses 13.
- **The program memory is flops, not SRAM** (5, note 2).
- **The status byte is written for 2 state machines** (3.2).

**What this version proves, and what it does not:**

It proves the basic idea works: one piece of silicon ran UART TX, UART RX, an SPI master and an I2C START,
each loaded over SPI, with no RTL change. It does **not** yet do anything PIO cannot do. That is the novelty
work you planned for this week.
