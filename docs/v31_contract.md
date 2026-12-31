> Working note for the authors of the Verilog blocks (22 December 2026).

# V3.1 build contract (interfaces between the blocks)

Spec: `docs/v31_architecture.md`. V3 stays the behaviour when nothing new is configured. Verilog-2005 as in `src/`, Icarus + Yosys, Verilator -Wall clean, async reset
`negedge rst_n`, no latches, no combinational loops, no multi-driven regs. **Area is scarce:** share logic, no needless reset muxes or read-back copies,
narrow counters. Write data registers with a plain enable (`if (we) q <= d`) so that automatic clock gating can catch them (groups of 8 or more bits).

## Configuration bus (every new block owns its registers)
    input wire clk, rst_n, clear,          // clear: switches (enables, modes) to 0, data may stay
    input wire cfg_we, input wire [15:0] cfg_addr, cfg_data,   // write strobe, already allowed (not live, no SM runs); addr bit 14 already 0
    output wire cfg_hit,                   // cfg_addr is a register of this block (combinational, for reads and writes)
    output wire [15:0] cfg_word,           // its value, 0 if not hit
    output wire bad, output wire [15:0] bad_at     // settings are impossible (checked at commit)
Common run inputs: `live` (committed), `armed`, `abort` (one clock: stop, safe levels), `freeze` (stand still), `zero` (new arm: counters to 0).

| Page | Block |
|---|---|
| 00, 01, 02, 03, 05 | v3_config: global, filters, edges, 4 timers (0100+16t, reg 9 = fraction), 4 shifters (0200+16s, reg 6 = parallel: 0 serial, 1/2/3 = 2/4/8 bits), LUTs, debug |
| 0400-040F, 08xx | compare |
| 0410-0414, 0418-041C | two deadlines (v3_config) |
| 06xx | guard_unit |
| 07xx | seq |
| 09xx | gp_counters |
| 0Axx | pulse_rx |
| 0Bxx | pulse_tx |
| 0Cxx | fifo_route (routes, packing, frame buffer, watermarks, replay) |
| 0Dxx | manch |
| 0Exx | eth10 (Ethernet branch only) |
| 0Fxx | line_stream |

## Event catalogue `ev[63:0]` (L = level, P = one-clock pulse)
0 zero L, 1 one L, 2-5 LUT state L, 6/7 TX0/TX1 has a word L, 8/9 RX0/RX1 has a place L, 10-13 timer 0-3 busy L, 14-17 compare 0-3 hit P, 18/19 deadline P,
20/21 IRQ flags L, 22-25 timer done P, 26-29 shifter done P, 30/31 SM0/SM1 stopped L, 32-39 edge channel level L, 40-47 edge channel edge P, 48/49 counter terminal P,
50 frame committed P, 51 frame discarded P, 52 frame buffer not empty L, 53 frame collecting L, 54/55 pulse_rx channel symbol P, 56 pulse_rx invalid or lost P,
57 pulse_tx busy L, 58 seq finished P, 59 seq running L, 60 manch frame end P, 61/62 RX0/RX1 has a word L, 63 any fault P.

## Queue port of a block that sends (takes words of TX queue `q_sel`) or receives (fills RX queue `q_sel`)
    output wire q_sel; input wire q_empty; input wire [15:0] q_data; output wire q_pop;       // pop in the clock the word is taken
    output wire r_sel; input wire r_full;  output wire r_push; output wire [15:0] r_din;
    output wire [1:0] own_tx, own_rx      // queues used by this block while configured (the core refuses two owners)
The core already multiplexes q_empty/q_data/r_full by q_sel/r_sel.

## Pin driver of a block: `p_used, p_pin[4:0], p_val, p_od` per output (core gives them to pin_owner). Inputs: `view[12:0]` = filtered inputs, index 0-7 pins 0-7, 8-12 pins 15-19.

## Ports beyond the above
**prog_mem**: `we[1:0]` writes `wdata[31:0]` as a whole; `rdata[63:0]`; `h_data[31:0]`. Legacy writes give upper half 0.
**spi_host** adds: `imem_data[31:0]`, `rb_mem_word[31:0]`; command `17 addr {b3 b2 b1 b0}...` full-width write burst (only complete words land), `18 addr xx.. ` full-width read
(4 bytes a word, stopped machines only), `1C sm {data on 4 wires}` quad write to the TX queue and `1D sm` quad read of the RX queue. Ports `quad_in[2:0]` (= pins 7:5, raw, lines 3:1; line 0 = MOSI), `quad_out[2:0]`,
`quad_oe` (line 0 = MISO when reading). Version byte 31. Fix: a word announced by `0B`/`05` must arrive once and unchanged when the debugger halts the machine.
**guard_unit**: `ev[63:0]`; SM ports `sm_gid[7:0]`, `sm_pass[1:0]` (combinational), `sm_tid[7:0]`, `sm_limit[31:0]`, `sm_adm[1:0]`, `sm_done[1:0]`, `sm_fail[1:0]` (strobes: admitted with consume, finished, given up),
`sm_use[1:0]` (consume bit of the admitted instruction); sequencer ports `sq_gid[7:0]`, `sq_pass[1:0]`, `sq_use[1:0]` (consume the row of transition A / B now), `sq_tid[3:0]`, `sq_limit[15:0]`;
`vec[15:0]`, `over[15:0]`. Registers 0600+i selector {bit 6 sticky, 5:0 ev index}, 0610+i value, 0620+i mask, 0630+i timeout preset. Row 0 always passes. Not live: all rows pass except by id != 0, which fail.
**pio_sm** adds: `ext[15:0]` (upper half), `gid[3:0]`, `g_pass`, `tid[3:0]`, `g_limit[15:0]`, `g_adm`, `g_done`, `g_fail`, `g_use`, `tmr_restart[3:0]`, `aux_o[15:0]`, `aux_wrap`, `g_wait` (waiting for a guard).
Errors 7 = guard timeout, 8 = condition fault. Line-unit lease ports: `ls_on, ls_go_rx, ls_go_tx, ls_load, ls_bit, ls_take, ls_crc_start` in; `ls_ev, ls_rx_bit, ls_end, ls_err, ls_crc_ok, ls_crc[15:0], ls_room` out (`ls_room`: a bit can be loaded).
**flex_timer** adds `frac[15:0]`, `restart`. **deadline** unchanged, used twice (second one without its own `now`: input `now_i`, parameter `MASTER`).
**flex_shifter** adds `par[1:0]`, `rxp[7:0]` (parallel inputs, bit 0 = rxd), `sel_ok` (external clock allowed: select active), `quit` (select went away: flag a partial word, realign), `discarded` pulse, `sq_en` (sequencer enable, 1 if unused).
**v3_config** outputs `tim[4*96-1:0]` = per timer {frac, 80 old bits}, `shf[4*18-1:0]` = {par, 16 old bits}, `shf_role[7:0]`, `ddl[2*68-1:0]`, `lut_*` as now (LUT inputs 5-bit selects keep their meaning), trigger select t_trig 5 bits:
0-15 as V3, 16-31 = ev 48-63; shifter source: s_src 0/1 timers 0/1, 2 external, 3 invalid, 4/5 = timers 2/3 (3 bits, so the old 16 bits become 17: shf = {par[1:0], src2, old16}, 19 bits per shifter).
Inputs `ext_hit`, `ext_word`, `ext_bad`, `ext_bad_at`, `ext_stat[511:0]` (status words 8100-811F). Outputs `cfg_we_o`, `cfg_addr_o`, `cfg_data_o`, `clear_o`. Output-pin conflicts are checked for the timer and shifter pins AND inputs `xp_used[4:0]`, `xp_pin[24:0]` (other blocks).
**compare**: `rx_accept[1:0]`, `rx_word[31:0]`, `hit[3:0]` P, `state[3:0]` L, `irq[1:0]` P. Channels 0 and 1 keep V3 registers 0400-0402, 0404-0406; 2, 3 at 0408, 040C. Extras 0800+8c.
**gp_counters**: `ev[63:0]`, `sq_load[1:0]`, `sq_dec[1:0]`, `term[1:0]` P, `count[31:0]`.
**seq**: `pass[1:0]`, `gid[7:0]`, `use_row[1:0]`, `tid[3:0]`, `limit[15:0]`, `act[15:0]` P (0-3 start timer, 4/5 load counter 0/1, 6 line/CRC start, 7 frame open, 8 frame close and validate, 9 frame discard, 10/11 IRQ, 12 pulse_tx start, 13 manch start, 14 spare, 15 finished),
`sh_en[3:0]` L, `drv_val[1:0]`, `drv_oe[1:0]` with pin selects as pin driver, `cnt_dec[1:0]` P, `running` L, `state[3:0]`, `timeout` P. Descriptors 0700+4*state (4 words), control 0740..
**pulse_rx**: `now[15:0]`, `view`, receive queue port, `sym[1:0]` P, `invalid` P, `lost[7:0]`. **pulse_tx**: two channels, send queue port per channel (`q_*0`, `q_*1`), pin drivers ×2, `kick`, `busy`, `starved` P.
**fifo_route**: as V3 plus `rxq_data[31:0]`, `tx_din[31:0]`, `ev[63:0]`, `fr_open`, `fr_close`, `fr_drop` (sequencer), `sm_ok`, `committed` P, `discarded` P, `fr_busy`, `collecting`, `wm_attn`, `loop[1:0]` (replay switch to the TX fifos), `loop_n[15:0]`. Register 0001 (route) stays in v3_config and comes in as `route`.
**fifo** adds `loop`, `loop_n[7:0]` (0 = for ever), `loop_done` P: while `loop` is on, words are sent again in order after the last one, pushes are refused.
**manch**: queue ports, pin driver, `view`, `kick`, `frame_end` P, `err` P, `busy`. **eth10**: the same ports plus `link_ok`, `status[15:0]`.
**line_stream** (one, leases the line unit of SM0 or SM1): queue ports, `ls_*` of both machines, `frame_end` P, `err` P, `kick`.

## Corrections (19:54, these win over the text above)
- v3_config: `shf` is 4 x 19 = 76 bits: {par[1:0], src bit 2, the 16 old bits}. `tim` is 4 x 96 bits {frac[15:0], 80 old bits}, bit 4 of the trigger select is bit 68 of the 80 (first spare above t_flag).
  `ddl` is 2 x 69 bits {ctl[4:0], period, first}: ctl[4],ctl[1] = timer number bits 1,0.
- compare: contains the hit register of v3_core (`hit_q`, with input `freeze` = pause: frozen, and the output is held back during a freeze). `hit[3:0]` is the registered, freeze-gated result.
- Loop rule: every pulse in `ev` that comes from a state machine strobe goes through a flop before it reaches guard_unit. Pulses made inside blocks are flop outputs.
- Internal names probed by `test/tb.v` (`user_project.g_sm[s].u_sm.*`, `.u_txq.wp`, `.rp` ...) must stay.
- Extra ports: flex_shifter `flush`; pulse_rx `cfg_rd`; spi_host `rxq_hold[1:0]`.
- Every new block must be removable: the lead instantiates it inside `if (P_X != 0)`.
