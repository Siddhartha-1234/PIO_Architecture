// SPDX-FileCopyrightText: © 2026 Siddhartha
// SPDX-License-Identifier: Apache-2.0
//
// fifo_route: moves received words of one state machine into the transmit queue of the other (V3.1, page 0C).
//
//   route[0]: RX0 -> TX1      route[1]: RX1 -> TX0      (both at once are allowed)
//
// Direct route: one word per clock, only when a word is there and a place is free, both seen before the clock edge.
// It can pack two one-byte words into one word, or unpack one word into two one-byte words.
// Validated route (one of the two): a frame of up to 32 bytes is collected in a private buffer. It goes downstream as
// a whole after its end, length, coding and CRC were checked, or not at all.
// The host cannot use the two queue ends of a route. Emptying one end empties both, the fragment and the buffer: a half
// cleared bridge would deliver old words after new ones. The words thrown away are counted.
//
// Registers (events: number in ev[63:0], 0 = none; the rising edge counts, only the error event is a level)
//   0C00 route 0, 0C01 route 1:  1:0 bytes: bit 0 = a source word carries one byte (7:0), bit 1 = a destination word does
//                                    (0 as is, 1 pack, 2 unpack, 3 one to one)
//                                2 = the high byte is first,  3 = validated,  9:4 frame end event (a partial word goes out)
//   0C02  5:0 frame open event, 11:6 coding error event, 12 = the first word opens a frame
//   0C03  0 = check the CRC, 1 = CRC reflected (bit 0 first, shifts right), 3:2 bytes to cut off at the end (0..2),
//         4 = sm_ok must be 1 when the frame ends
//   0C04  5:0 most bytes (0 = 32), 13:8 close after so many bytes (0 = off)
//   0C05  timeout from the opening, in units of 64 clocks (0 = off)
//   0C06  CRC polynomial, 0C07 start value, 0C08 value after a correct frame with its CRC (0 if the CRC is not inverted)
//         not reflected: aligned to bit 15 (07 -> 0700). Reflected: mirrored, aligned to bit 0 (1-Wire: 008C)
//   0C09  watermarks: 3:0 RX0, 7:4 RX1: attention at so many words or more. 11:8 TX0, 15:12 TX1: at fewer. 0 = off
//   0C0A  replay passes: 7:0 TX0, 15:8 TX1    0C0B  1:0 replay on for TX1, TX0 (starts when armed)
//
// fr_status: 15:8 discarded frames, 5:0 bytes of the last one
// fr_info:   13:8 bytes of the present frame, 7:6 the last word of route 1, 0 had one valid byte,
//            4:2 reason of the last discard (1 length, 2 coding, 3 timeout, 4 CRC, 5 no end, 6 sequencer, 7 buffer was busy),
//            1:0 state (0 empty, 1 collecting, 2 validating, 3 committed)

`default_nettype none

module fifo_route #(
    parameter FB = 32               // bytes of the frame buffer: 32, 16, or 0 = no validated route (capability word 0F)
) (
    input  wire        clk,
    input  wire        rst_n,
    input  wire        clear,       // switches off
    input  wire        cfg_we,
    input  wire [15:0] cfg_addr,
    input  wire [15:0] cfg_data,
    output wire        cfg_hit,
    output wire [15:0] cfg_word,
    output wire        bad,
    output wire [15:0] bad_at,

    input  wire        zero,        // counters back to 0, no old frame
    input  wire        live,        // committed
    input  wire        armed,
    input  wire        go,          // armed and not frozen
    input  wire [1:0]  route,       // stable while the fabric is committed
    input  wire [1:0]  route_set,   // the same setting before the commit, for the check
    input  wire [63:0] ev,
    input  wire        fr_open,     // sequencer
    input  wire        fr_close,
    input  wire        fr_drop,
    input  wire        sm_ok,

    input  wire [1:0]  rx_empty,
    input  wire [1:0]  tx_full,
    input  wire [7:0]  rx_level,
    input  wire [7:0]  tx_level,
    input  wire [31:0] rxq_data,    // the first word of RX1, RX0
    input  wire [1:0]  clr_in,      // the host empties the queues of these state machines
    output wire [1:0]  rx_pop,
    output wire [1:0]  tx_push,
    output wire [31:0] tx_din,      // for TX1, TX0
    output wire [1:0]  rx_clr,      // empty these receive queues as well
    output wire [1:0]  tx_clr,
    output wire [1:0]  loop,        // replay
    output wire [15:0] loop_n,

    output reg         committed,   // one clock each
    output reg         discarded,
    output wire        fr_busy,     // the buffer is not empty
    output wire        collecting,
    output reg         wm_attn,
    output wire [15:0] fr_status,
    output wire [15:0] fr_info,
    output reg  [31:0] moves,
    output reg  [7:0]  dropped
);
    // ------------------------------------------------------------------
    // Registers
    // ------------------------------------------------------------------
    reg [9:0]  r_rt0, r_rt1;
    reg [12:0] r_ev;
    reg [4:0]  r_chk;
    reg [13:0] r_len;
    reg [15:0] r_to, r_poly, r_init, r_res, r_wm, r_rep;
    reg [1:0]  r_loop;

    assign cfg_hit = (cfg_addr[15:4] == 12'h0C0) && (cfg_addr[3:0] < 4'd12);
    wire   we      = cfg_we && cfg_hit;
    reg [15:0] rd_word;
    always @(*) begin
        case (cfg_addr[3:0])
            4'd0:    rd_word = {6'd0, r_rt0};
            4'd1:    rd_word = {6'd0, r_rt1};
            4'd2:    rd_word = {3'd0, r_ev};
            4'd3:    rd_word = {11'd0, r_chk};
            4'd4:    rd_word = {2'd0, r_len};
            4'd5:    rd_word = r_to;
            4'd6:    rd_word = r_poly;
            4'd7:    rd_word = r_init;
            4'd8:    rd_word = r_res;
            4'd9:    rd_word = r_wm;
            4'd10:   rd_word = r_rep;
            default: rd_word = {14'd0, r_loop};
        endcase
    end
    assign cfg_word = cfg_hit ? rd_word : 16'd0;

    always @(posedge clk or negedge rst_n) begin
        if (!rst_n) begin
            r_rt0 <= 10'd0;  r_rt1 <= 10'd0;  r_ev <= 13'd0;  r_chk <= 5'd0;  r_len <= 14'd0;
            r_to  <= 16'd0;  r_wm  <= 16'd0;  r_loop <= 2'd0;
        end else if (clear) begin
            r_rt0 <= 10'd0;  r_rt1 <= 10'd0;  r_ev <= 13'd0;  r_chk <= 5'd0;  r_len <= 14'd0;
            r_to  <= 16'd0;  r_wm  <= 16'd0;  r_loop <= 2'd0;
        end else if (we) begin
            case (cfg_addr[3:0])
                4'd0:    r_rt0  <= cfg_data[9:0];
                4'd1:    r_rt1  <= cfg_data[9:0];
                4'd2:    r_ev   <= cfg_data[12:0];
                4'd3:    r_chk  <= cfg_data[4:0];
                4'd4:    r_len  <= cfg_data[13:0];
                4'd5:    r_to   <= cfg_data;
                4'd9:    r_wm   <= cfg_data;
                4'd11:   r_loop <= cfg_data[1:0];
                default: ;
            endcase
        end
    end
    always @(posedge clk) if (we && (cfg_addr[3:0] == 4'd6))  r_poly <= cfg_data;
    always @(posedge clk) if (we && (cfg_addr[3:0] == 4'd7))  r_init <= cfg_data;
    always @(posedge clk) if (we && (cfg_addr[3:0] == 4'd8))  r_res  <= cfg_data;
    always @(posedge clk) if (we && (cfg_addr[3:0] == 4'd10)) r_rep  <= cfg_data;

    wire [1:0] one_in  = {r_rt1[0], r_rt0[0]};
    wire [1:0] one_out = {r_rt1[1], r_rt0[1]};
    wire [1:0] hi1st   = {r_rt1[2], r_rt0[2]};
    wire [1:0] val_set = {r_rt1[3], r_rt0[3]} & route;
    wire [1:0] val     = (FB != 0) ? val_set : 2'b00;
    wire       von     = (val != 2'b00);
    wire       first_w = r_ev[12];
    wire       crc_on  = r_chk[0];
    wire       refl    = r_chk[1];
    wire [1:0] cut     = r_chk[3:2];
    wire [5:0] limit   = (r_len[5:0] == 6'd0) ? FB[5:0] : r_len[5:0];
    wire [5:0] fix_n   = r_len[13:8];

    wire [1:0] chk_v = {r_rt1[3], r_rt0[3]} & route_set;        // `route` is still 0 at the commit
    wire bad_two = (chk_v == 2'b11);
    wire bad_len = (r_len[5:0] > FB[5:0]) || (fix_n > limit);
    wire bad_fb  = (FB == 0) && (chk_v != 2'b00);
    wire bad_cut = (cut == 2'd3);
    assign bad    = bad_fb || bad_two || ((chk_v != 2'b00) && (bad_len || bad_cut));
    assign bad_at = !bad ? 16'd0 : (bad_two || bad_fb) ? 16'h0C01 : bad_len ? 16'h0C04 : 16'h0C03;

    assign loop   = r_loop & {2{armed}};
    assign loop_n = r_rep;

    // ------------------------------------------------------------------
    // Events. One clock of delay: a word pushed in the clock of its event is then visible in the queue
    // ------------------------------------------------------------------
    wire [1:0] hit   = route & {2{|clr_in}};
    wire       reset = zero || !live;
    wire [2:0] e_now = {ev[r_ev[5:0]], ev[r_rt1[9:4]], ev[r_rt0[9:4]]};
    reg  [2:0] e_old;
    reg  [1:0] end_q;
    reg        open_q;
    reg        err_q;
    wire [2:0] rise  = (e_now & ~e_old) | {fr_open, {2{fr_close}} & (val | {2{!von}})};
    wire       e_err = ev[r_ev[11:6]];

    localparam [1:0] EMPTY = 2'd0, COLLECT = 2'd1, CHECK = 2'd2, DRAIN = 2'd3;
    localparam [2:0] R_LEN = 3'd1, R_CODE = 3'd2, R_TIME = 3'd3, R_CRC = 3'd4, R_END = 3'd5, R_DROP = 3'd6, R_OVER = 3'd7;

    reg  [1:0] st;
    reg        open_p;              // a frame wants to start
    reg        late;                // trouble in the next frame while the buffer was busy
    reg  [2:0] why, last_why;
    reg  [5:0] cnt, last_cnt, rd;
    reg  [3:0] bitc;
    reg  [21:0] tick;
    reg  [15:0] crc;
    reg  [7:0] n_bad;
    reg  [1:0] part;                // the last word pushed by this route had one valid byte

    reg  [1:0] end_p;               // the frame ends after `left` more words
    reg  [3:0] left0, left1;
    reg  [1:0] half;                // pack: a byte waits.  unpack: the first byte is gone
    reg  [7:0] frag0, frag1;

    wire       v    = val[1];               // which route is the validated one
    wire       vone = one_in[v];
    wire       vhi  = hi1st[v];
    wire [15:0] head = v ? rxq_data[31:16] : rxq_data[15:0];

    wire [1:0] at_end = {end_p[1] && (left1 == 4'd0), end_p[0] && (left0 == 4'd0)};
    wire [1:0] have   = {2{go}} & route & ~hit & ~rx_empty & ~at_end;

    // ------------------------------------------------------------------
    // Direct routes
    // ------------------------------------------------------------------
    wire [1:0] room  = {!tx_full[0], !tx_full[1]};              // at the end of route 1, route 0
    wire [1:0] pack  = one_in & ~one_out;
    wire [1:0] unpk  = one_out & ~one_in;
    wire [1:0] flush = {2{go}} & route & ~val & ~hit & at_end & pack & half & room;
    wire [1:0] d_pop  = have & ~val & ((pack & ~half) | (room & ~(unpk & ~half)));
    wire [1:0] d_push = (have & ~val & room & ~(pack & ~half)) | flush;

    // ------------------------------------------------------------------
    // Frame buffer
    // ------------------------------------------------------------------
    wire       two      = !vone && !((fix_n != 6'd0) && (cnt + 6'd1 == fix_n)); // this word brings two bytes
    wire [5:0] cnt_up   = cnt + (two ? 6'd2 : 6'd1);
    wire [5:0] cnt_nx   = (cnt >= 6'd61) ? 6'd61 : cnt_up;
    wire       v_have   = have[v] && von;
    wire       w_done   = !crc_on || (why != 3'd0) || (bitc == {two, 3'b111});
    wire       take     = (st == COLLECT) && v_have && w_done;
    // Words outside a frame are thrown away, unless a frame is just starting
    wire       stray    = (st == EMPTY) && v_have && !first_w && !open_p && !open_q && !rise[2];
    wire [1:0] f_pop    = {v, !v} & {2{take || stray}};
    wire       time_up  = (r_to != 16'd0) && (tick[21:6] == r_to);
    wire       f_hit    = von && hit[v];

    wire       byte_no  = bitc[3] ^ vhi;
    wire [7:0] c_byte   = (byte_no && !vone) ? head[15:8] : head[7:0];
    wire       c_bit    = refl ? c_byte[bitc[2:0]] : c_byte[~bitc[2:0]];
    wire       c_fb     = c_bit ^ (refl ? crc[0] : crc[15]);
    wire [15:0] crc_nx  = (refl ? {1'b0, crc[15:1]} : {crc[14:0], 1'b0}) ^ (r_poly & {16{c_fb}});

    localparam MW = (FB == 0) ? 1 : FB/2;       // words
    localparam MB = (FB == 32) ? 4 : (FB == 16) ? 3 : 1;
    reg  [15:0] mem [0:MW-1];
    wire [1:0] half_we  = {2{take && ({26'd0, cnt} < FB)}} & (vone ? {cnt[0] ^ vhi, !(cnt[0] ^ vhi)} : 2'b11);
    wire [15:0] mem_d   = {vone ? head[7:0] : head[15:8], head[7:0]};
    genvar g;
    generate
        for (g = 0; g < MW; g = g + 1) begin : g_mem
            always @(posedge clk) if (half_we[0] && ({28'd0, cnt[4:1]} == g)) mem[g][7:0]  <= mem_d[7:0];
            always @(posedge clk) if (half_we[1] && ({28'd0, cnt[4:1]} == g)) mem[g][15:8] <= mem_d[15:8];
        end
    endgenerate

    wire [5:0] n_out   = cnt - {4'd0, cut};
    wire [5:0] rd_1    = rd + 6'd1;
    wire       single  = (rd_1 == n_out);                       // one byte is left
    wire [5:0] rd_nx   = one_out[v] ? rd_1 : rd + 6'd2;
    wire       f_last  = single || (rd_nx == n_out);
    wire       f_push  = (st == DRAIN) && go && room[v] && !f_hit;
    wire [15:0] m_word = mem[(FB == 0) ? {MB{1'b0}} : rd[MB:1]];
    wire [7:0] m_byte  = (rd[0] ^ vhi) ? m_word[15:8] : m_word[7:0];
    wire [15:0] f_word = one_out[v] ? {8'd0, m_byte} :
                         {m_word[15:8] & {8{!(single && !vhi)}}, m_word[7:0] & {8{!(single && vhi)}}};

    // ------------------------------------------------------------------
    // Queue ends
    // ------------------------------------------------------------------
    wire [1:0]  push = d_push | ({v, !v} & {2{f_push}});        // by route
    assign rx_pop  = d_pop | f_pop;
    assign tx_push = {push[0], push[1]};
    assign rx_clr  = hit;
    assign tx_clr  = {hit[0], hit[1]};

    wire [15:0] d_word0, d_word1;
    wire [7:0]  b0 = at_end[0] ? 8'd0 : rxq_data[7:0];          // second byte of a packed word
    wire [7:0]  b1 = at_end[1] ? 8'd0 : rxq_data[23:16];
    assign d_word0 = pack[0] ? (hi1st[0] ? {frag0, b0} : {b0, frag0}) :
                     unpk[0] ? {8'd0, (half[0] ^ hi1st[0]) ? rxq_data[15:8]  : rxq_data[7:0]}   : rxq_data[15:0];
    assign d_word1 = pack[1] ? (hi1st[1] ? {frag1, b1} : {b1, frag1}) :
                     unpk[1] ? {8'd0, (half[1] ^ hi1st[1]) ? rxq_data[31:24] : rxq_data[23:16]} : rxq_data[31:16];
    assign tx_din = {val[0] ? f_word : d_word0, val[1] ? f_word : d_word1};

    // a frame end counts for the validated route only when it can belong to a frame
    wire       new_open = open_q && von;
    wire       cut_off  = new_open && (st == COLLECT) && !end_q[v] && !end_p[v];   // a start without an end before
    wire       v_end_ok = (st == COLLECT) || open_p || first_w;
    wire [1:0] end_ok   = route & (~val | {2{v_end_ok}});
    wire [1:0] end_set  = (end_q & end_ok) | ({v, !v} & {2{cut_off}});
    wire       f_closed = (st == COLLECT) && at_end[v];
    wire       f_forget = (st == EMPTY) && at_end[v] && !open_p;                    // an end without a frame
    wire [1:0] end_done = (at_end & ~val & (~(pack & half) | flush)) | (val & {2{go && (f_closed || f_forget)}});

    always @(posedge clk) if (d_pop[0] && pack[0] && !half[0]) frag0 <= rxq_data[7:0];
    always @(posedge clk) if (d_pop[1] && pack[1] && !half[1]) frag1 <= rxq_data[23:16];
    always @(posedge clk) begin
        if (end_set[0] && !end_p[0]) left0 <= rx_level[3:0] - {3'd0, rx_pop[0]};
        else if (rx_pop[0])          left0 <= left0 - 4'd1;
        if (end_set[1] && !end_p[1]) left1 <= rx_level[7:4] - {3'd0, rx_pop[1]};
        else if (rx_pop[1])          left1 <= left1 - 4'd1;
    end

    always @(posedge clk or negedge rst_n) begin
        if (!rst_n) begin
            err_q <= 1'b0;  e_old <= 3'd0;  end_q <= 2'd0;  open_q <= 1'b0;  end_p <= 2'd0;  half <= 2'd0;  part <= 2'd0;
        end else if (reset) begin
            err_q <= 1'b0;  e_old <= e_now; end_q <= 2'd0;  open_q <= 1'b0;  end_p <= 2'd0;  half <= 2'd0;  part <= 2'd0;
        end else begin
            e_old  <= e_now;
            end_q  <= rise[1:0] & ~hit;
            open_q <= rise[2] && !f_hit;
            err_q  <= e_err && !f_hit;
            end_p  <= ((end_p & ~end_done) | end_set) & ~hit;
            half   <= (half ^ ((d_pop & pack) | flush | (d_push & unpk))) & ~hit;
            part   <= (part & ~push) | flush | ({v, !v} & {2{f_push && single && !one_out[v]}});
        end
    end

    // ------------------------------------------------------------------
    // Frame states
    // ------------------------------------------------------------------
    wire       crc_bad = crc_on && (crc != r_res);
    wire       short_f = (cnt <= {4'd0, cut}) || ((fix_n != 6'd0) && (cnt != fix_n));
    wire [2:0] verdict = (why != 3'd0) ? why : short_f ? R_LEN : (e_err || (r_chk[4] && !sm_ok)) ? R_CODE :
                         crc_bad ? R_CRC : 3'd0;
    wire       start   = (st == EMPTY) && von && go && !f_hit && (open_p || (first_w && have[v]));
    wire       kill    = (st == COLLECT) && go && (fr_drop || time_up);

    always @(posedge clk) begin
        if (start)                                                               crc <= r_init;
        else if ((st == COLLECT) && v_have && crc_on && (why == 3'd0))           crc <= crc_nx;
    end

    always @(posedge clk or negedge rst_n) begin
        if (!rst_n) begin
            st <= EMPTY;  open_p <= 1'b0;  late <= 1'b0;  why <= 3'd0;  last_why <= 3'd0;  cnt <= 6'd0;  last_cnt <= 6'd0;
            rd <= 6'd0;   bitc <= 4'd0;    tick <= 22'd0; n_bad <= 8'd0;  committed <= 1'b0;  discarded <= 1'b0;
        end else begin
            committed <= 1'b0;
            discarded <= 1'b0;
            if (new_open) open_p <= 1'b1;
            if (((st == CHECK) || (st == DRAIN)) &&
                ((e_err && (open_p || first_w)) || (new_open && open_p))) late <= 1'b1;
            if (end_q[v] && end_p[v] && (open_p || first_w)) late <= 1'b1;
            case (st)
                EMPTY: if (start) begin
                    st     <= COLLECT;
                    open_p <= new_open;
                    late   <= 1'b0;
                    why    <= late ? R_OVER : (e_err || err_q) ? R_CODE : 3'd0;
                    cnt    <= 6'd0;
                    bitc   <= 4'd0;
                    tick   <= 22'd0;
                end
                COLLECT: begin
                    if (go && (r_to != 16'd0)) tick <= tick + 22'd1;
                    if (v_have) bitc <= w_done ? 4'd0 : bitc + 4'd1;
                    if (take) begin
                        cnt <= cnt_nx;
                        if ((why == 3'd0) && (cnt_nx > limit)) why <= R_LEN;
                        if ((fix_n != 6'd0) && (cnt_nx >= fix_n)) st <= CHECK;
                    end
                    if ((e_err || err_q) && (why == 3'd0)) why <= R_CODE;
                    if (cut_off && (why == 3'd0)) why <= R_END;
                    if (go && f_closed) st <= CHECK;
                    if (kill) begin
                        st <= CHECK;
                        if (why == 3'd0) why <= fr_drop ? R_DROP : R_TIME;
                    end
                end
                CHECK: begin
                    rd <= 6'd0;
                    if (verdict == 3'd0) begin
                        st        <= DRAIN;
                        committed <= 1'b1;
                    end else begin
                        st        <= EMPTY;
                        discarded <= 1'b1;
                        last_why  <= verdict;
                        last_cnt  <= cnt;
                        if (n_bad != 8'hFF) n_bad <= n_bad + 8'd1;
                    end
                end
                default: if (f_push) begin
                    rd <= rd_nx;
                    if (f_last) st <= EMPTY;
                end
            endcase
            if (reset || f_hit) begin
                st        <= EMPTY;
                open_p    <= 1'b0;
                late      <= 1'b0;
                committed <= 1'b0;
                discarded <= 1'b0;
            end
            if (zero) begin
                last_why <= 3'd0;
                last_cnt <= 6'd0;
                n_bad    <= 8'd0;
            end
        end
    end

    assign fr_busy    = (st != EMPTY);
    assign collecting = (st == COLLECT);
    assign fr_status  = {n_bad, 2'd0, last_cnt};
    assign fr_info    = {2'd0, cnt, part, 1'b0, last_why, st};

    // ------------------------------------------------------------------
    // Counters and watermarks
    // ------------------------------------------------------------------
    wire [4:0] lost0 = hit[0] ? {1'b0, rx_level[3:0]} + {1'b0, tx_level[7:4]} : 5'd0;
    wire [4:0] lost1 = hit[1] ? {1'b0, rx_level[7:4]} + {1'b0, tx_level[3:0]} : 5'd0;
    wire [1:0] lostf = hit & pack & half & ~val;
    wire [5:0] in_buf = (st == DRAIN) ? n_out - rd : (st == EMPTY) ? 6'd0 : cnt;       // bytes
    wire [5:0] lostb = f_hit ? (one_out[v] ? in_buf : {1'b0, in_buf[5:1]} + {5'd0, in_buf[0]}) : 6'd0;
    wire [8:0] sum   = {1'b0, dropped} + {4'd0, lost0} + {4'd0, lost1} + {3'd0, lostb} +
                       {8'd0, lostf[0]} + {8'd0, lostf[1]} + {8'd0, stray};

    wire wm_now = ((r_wm[3:0]   != 4'd0) && (rx_level[3:0] >= r_wm[3:0]))   ||
                  ((r_wm[7:4]   != 4'd0) && (rx_level[7:4] >= r_wm[7:4]))   ||
                  (tx_level[3:0] < r_wm[11:8]) || (tx_level[7:4] < r_wm[15:12]);

    always @(posedge clk or negedge rst_n) begin
        if (!rst_n) begin
            moves   <= 32'd0;
            dropped <= 8'd0;
            wm_attn <= 1'b0;
        end else begin
            wm_attn <= live && wm_now;
            if (zero) begin
                moves   <= 32'd0;
                dropped <= 8'd0;
            end else begin
                // High bits increment once on a double push or a carry.
                // Keep the late route decision out of the incrementer.
                if (^push) moves[0] <= ~moves[0];
                if ((&push) || ((|push) && moves[0]))
                    moves[31:1] <= moves[31:1] + 31'd1;
                dropped <= sum[8] ? 8'hFF : sum[7:0];
            end
        end
    end
endmodule
