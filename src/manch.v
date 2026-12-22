// SPDX-FileCopyrightText: © 2026 Siddhartha
// SPDX-License-Identifier: Apache-2.0
//
// manch: one Manchester coder / decoder, half duplex (RC5, DALI, UNI/O style rates; half bit of 8 clocks or more).
//
// 0D00  [0] enable  [1] send  [2] listen after a sent frame (until the reply ended or a new kick)  [3] 1 = low to high (else high to low)
//       [4] LSB first  [5] open drain  [6] idle level  [7] start bit: a coded 1 that is not part of the data (added / checked and removed)
//       [8] receive: the first edge is the middle of a bit (else its beginning)  [9] send: every frame waits for a kick
//       [10] TX queue  [11] RX queue  [13:12] window around an expected edge: +- 1/4, 3/8, 1/8, 1/16 of a half bit
// 0D01  half bit in clocks
// 0D02  [3:0] bits per word - 1  [7:4] silence S: a received frame ends 3 + S half bits (plus the window) after its last bit middle;
//       a pause of 1 + S half bits follows a sent frame, and a received one of fixed length if [1] is set (counted from its last bit middle)
//       [15:8] bits per frame without the start bit, 0 = send until the queue is empty / receive until the silence
// 0D03  [4:0] output pin  [8:5] input (index into view)
// 0D04  read only: [7:0] bits of the last (or running) frame  [8] last frame had an error  [9] busy  [10] listening for a reply
//
// Words are right-aligned. A partial last word keeps every bit where it would be in a full word: MSB first it starts at bit (width - 1),
// LSB first at bit 0; the missing bits are 0. The frame length in 0D04 tells how many bits are valid.
// A frame that starts with the beginning of a bit (no [8]) must start with a half at the level that is not idle, a reply as well; a reply may
// follow the sent frame without a pause. The delay of the input filter counts against the window there.

`default_nettype none

module manch (
    input  wire        clk,
    input  wire        rst_n,
    input  wire        clear,
    input  wire        cfg_we,
    input  wire [15:0] cfg_addr,
    input  wire [15:0] cfg_data,
    output wire        cfg_hit,
    output wire [15:0] cfg_word,
    output wire        bad,
    output wire [15:0] bad_at,
    input  wire        live,
    input  wire        armed,
    input  wire        abort,
    input  wire        freeze,
    input  wire        zero,
    output wire        q_sel,
    input  wire        q_empty,
    input  wire [15:0] q_data,
    output wire        q_pop,
    output wire        r_sel,
    input  wire        r_full,
    output wire        r_push,
    output wire [15:0] r_din,
    output wire [1:0]  own_tx,
    output wire [1:0]  own_rx,
    output wire        p_used,
    output wire [4:0]  p_pin,
    output wire        p_val,
    output wire        p_od,
    input  wire [12:0] view,
    input  wire        kick,
    output reg         frame_end,
    output reg         err,
    output wire        busy
);
    // ---- registers ----
    reg [13:0] ctl;
    reg [15:0] half;
    reg [15:0] fmt;
    reg [8:0]  pin;

    wire en    = ctl[0];
    wire send  = ctl[1];
    wire turn  = ctl[2];
    wire conv  = ctl[3];
    wire lsb   = ctl[4];
    wire idle  = ctl[6];
    wire sbit  = ctl[7];
    wire midst = ctl[8];

    assign cfg_hit = (cfg_addr[15:3] == 13'h01A0) && (cfg_addr[2:0] <= 3'd4);
    wire we = cfg_we && cfg_hit;
    always @(posedge clk or negedge rst_n)
        if (!rst_n) ctl <= 14'd0;
        else if (clear) ctl <= 14'd0;
        else if (we && cfg_addr[2:0] == 3'd0) ctl <= cfg_data[13:0];
    always @(posedge clk or negedge rst_n)
        if (!rst_n) half <= 16'd0;
        else if (we && cfg_addr[2:0] == 3'd1) half <= cfg_data;
    always @(posedge clk or negedge rst_n)
        if (!rst_n) fmt <= 16'd0;
        else if (we && cfg_addr[2:0] == 3'd2) fmt <= cfg_data;
    always @(posedge clk or negedge rst_n)
        if (!rst_n) pin <= 9'd0;
        else if (we && cfg_addr[2:0] == 3'd3) pin <= cfg_data[8:0];

    // ---- machine ----
    localparam IDLE = 3'd0, TX0 = 3'd1, TX1 = 3'd2, GAP = 3'd3,         // send: first half, second half, pause
               RXB  = 3'd4, RXN = 3'd5, RXM = 3'd6, RXS = 3'd7;         // receive: before / around the bit boundary, before / around the middle, silence
    // RXB: quiet, then boundary window (seg = 1); RXN: quiet; RXM: window of the middle; RXS: no more edges allowed
    reg  [2:0]  st;
    reg         seg;            // in RXB: the window is open
    reg         edged;          // the boundary edge was seen
    reg         reply;          // listening for a reply
    reg         cont;           // just sent: the first half of the reply may continue the last level
    reg         kicked;
    reg         first;          // the start bit is running
    reg         flaw;           // error in this frame
    reg  [15:0] t;
    reg  [3:0]  quiet;
    reg  [3:0]  n;              // bit in the word
    reg  [7:0]  bits;           // bits in the frame
    reg  [15:0] sh;
    reg         d_q;
    reg         out;
    reg         push;

    assign cfg_word = !cfg_hit ? 16'd0 :
                      (cfg_addr[2:0] == 3'd0) ? {2'd0, ctl} : (cfg_addr[2:0] == 3'd1) ? half :
                      (cfg_addr[2:0] == 3'd2) ? fmt : (cfg_addr[2:0] == 3'd3) ? {7'd0, pin} :
                      {5'd0, reply, busy, flaw, bits};
    assign bad    = en && ((half[15:3] == 13'd0) || (pin[8:5] > 4'd12));
    assign bad_at = (half[15:3] == 13'd0) ? 16'h0D01 : 16'h0D03;

    wire        run  = en && live;
    wire        step = !freeze;
    wire [15:0] vw   = {3'b000, view};
    wire        d    = vw[pin[8:5]];
    wire        edg  = (d != d_q);
    wire        tick = (t == 16'd0);
    wire [15:0] tol  = (ctl[13:12] == 2'd0) ? {2'd0, half[15:2]} :
                       (ctl[13:12] == 2'd1) ? {2'd0, half[15:2]} + {3'd0, half[15:3]} :
                       (ctl[13:12] == 2'd2) ? {3'd0, half[15:3]} : {4'd0, half[15:4]};
    wire [15:0] tol2 = {tol[14:0], 1'b0};

    wire [3:0]  idx     = lsb ? n : fmt[3:0] - n;
    wire        wlast   = (n == fmt[3:0]);
    wire [7:0]  bits_n  = (st == IDLE) ? 8'd1 : bits + 8'd1;     // bits still shows the frame before
    wire        flast   = (fmt[15:8] != 8'd0) && (bits_n == fmt[15:8]);

    // send
    wire tx_go   = run && armed && step && (st == IDLE) && send && !q_empty && (!ctl[9] || kicked || kick) && (!reply || kicked || kick);
    wire tx_next = run && step && (st == TX1) && tick && !first && wlast && !flast && !q_empty;
    assign q_pop = (tx_go || tx_next) && !abort && !zero;
    wire txb     = first || sh[idx];
    wire tx_end  = (st == TX1) && tick && !first && (flast || (wlast && q_empty));

    // receive
    wire hear    = run && armed && (st == IDLE) && (!send || reply) && !tx_go && edg && (d != idle);
    wire same    = run && armed && (st == IDLE) && cont && tick && !tx_go && !hear && (d != idle);
    wire rxb     = conv ? d : !d;
    wire mid     = edg && ((st == RXM) || (hear && midst));     // a data bit arrives
    wire first_i = (st == IDLE) ? sbit : first;
    wire take    = mid && !first_i;
    wire over    = (st == RXS) && !edg && tick && (quiet == 4'd0);
    wire wrong   = edg && ((st == RXN) || (st == RXB && (!seg || edged)));  // an additional transition
    wire full_f  = take && flast;
    wire short_f = over && (fmt[15:8] != 8'd0) && !flaw;
    // a full word is pushed after its last bit, an unfinished one at the end of the frame
    wire rx_part = over && (n != 4'd0);

    assign q_sel  = ctl[10];
    assign r_sel  = ctl[11];
    assign own_tx = (en && send) ? (ctl[10] ? 2'b10 : 2'b01) : 2'b00;
    assign own_rx = (en && (!send || turn)) ? (ctl[11] ? 2'b10 : 2'b01) : 2'b00;
    assign p_used = en && send;
    assign p_pin  = pin[4:0];
    assign p_val  = out;
    assign p_od   = ctl[5];
    assign busy   = (st != IDLE);
    assign r_din  = sh;
    assign r_push = push && step && !r_full;

    always @(posedge clk or negedge rst_n) begin
        if (!rst_n) begin
            st <= IDLE; seg <= 1'b0; edged <= 1'b0; reply <= 1'b0; cont <= 1'b0; kicked <= 1'b0; first <= 1'b0; flaw <= 1'b0;
            quiet <= 4'd0; n <= 4'd0; bits <= 8'd0; d_q <= 1'b0; out <= 1'b0; push <= 1'b0; frame_end <= 1'b0; err <= 1'b0;
        end else if (!run || abort || zero) begin
            st <= IDLE; n <= 4'd0; reply <= 1'b0; cont <= 1'b0; kicked <= 1'b0; push <= 1'b0; frame_end <= 1'b0; err <= 1'b0;
            out <= idle; d_q <= d;
        end else if (!step) begin
            frame_end <= 1'b0; err <= 1'b0;
            if (kick && send) kicked <= 1'b1;
        end else begin
            d_q <= d; push <= 1'b0; frame_end <= 1'b0; err <= 1'b0;
            if (tx_go) kicked <= 1'b0;
            else if (kick && send) kicked <= 1'b1;
            if (push && r_full) begin err <= 1'b1; flaw <= 1'b1; end    // word lost

            case (st)
                IDLE: begin
                    out <= idle;
                    if (tick) cont <= 1'b0;
                    if (tx_go || hear || same) begin
                        cont <= 1'b0;
                        bits <= 8'd0; flaw <= 1'b0; first <= sbit; seg <= 1'b0; edged <= 1'b0;
                    end
                    if (tx_go) begin st <= TX0; reply <= 1'b0; end
                    else if (hear && !midst) st <= RXN;
                    else if (same) st <= RXM;
                    else if (!armed) reply <= 1'b0;
                end
                TX0: begin out <= conv ? !txb : txb; if (tick) st <= TX1; end
                TX1: begin
                    out <= conv ? txb : !txb;
                    if (tick) begin
                        st <= TX0;
                        first <= 1'b0;
                        if (!first) begin bits <= bits_n; n <= wlast ? 4'd0 : n + 4'd1; end
                        if (tx_end) begin
                            frame_end <= 1'b1;
                            if (!flast && fmt[15:8] != 8'd0) begin err <= 1'b1; flaw <= 1'b1; end   // the queue ran dry
                            reply <= turn;
                            cont  <= turn && !midst;
                            st    <= turn ? IDLE : GAP;
                            quiet <= fmt[7:4];
                            n     <= 4'd0;
                        end
                    end
                end
                GAP: begin
                    out <= idle;
                    if (tick) begin if (quiet == 4'd0) st <= IDLE; else quiet <= quiet - 4'd1; end
                end
                RXB: if (!wrong) begin
                    if (edg) edged <= 1'b1;
                    if (tick) begin if (seg) st <= RXN; else seg <= 1'b1; end
                end
                RXN: if (!wrong && tick) st <= RXM;
                RXM: if (!edg && tick) begin st <= RXS; quiet <= fmt[7:4]; end
                default: begin      // RXS
                    if (edg) begin
                        if (!flaw) err <= 1'b1;
                        flaw  <= 1'b1;
                        quiet <= fmt[7:4];
                    end else if (tick) quiet <= quiet - 4'd1;
                    if (over) begin
                        st <= IDLE; n <= 4'd0; frame_end <= 1'b1; reply <= 1'b0; push <= rx_part;
                        if (short_f) begin err <= 1'b1; flaw <= 1'b1; end
                    end
                end
            endcase

            if (wrong) begin st <= RXS; quiet <= fmt[7:4]; err <= 1'b1; flaw <= 1'b1; end
            if (mid) begin
                st <= RXB; seg <= 1'b0; edged <= 1'b0; first <= 1'b0;
                if (first_i && !rxb) begin      // the start bit is not a 1
                    st <= RXS; quiet <= fmt[7:4]; err <= 1'b1; flaw <= 1'b1;
                end
                if (take) begin
                    bits <= bits_n;
                    n    <= (wlast || flast) ? 4'd0 : n + 4'd1;
                    push <= wlast || flast;
                end
                if (full_f) begin st <= send ? GAP : IDLE; quiet <= fmt[7:4]; frame_end <= 1'b1; reply <= 1'b0; end
            end
        end
    end

    // time base: clocks left in the running part, minus 1
    reg [15:0] load;
    always @(*) begin
        load = half;                                            // a half bit; the silence
        if (wrong || full_f)             load = half;
        else if (hear || mid)            load = half - tol - 16'd1;     // to the window of the first middle; of the boundary
        else if (tx_end && turn)         load = half - tol - 16'd1;     // the reply may start without an edge
        else if (st == IDLE && cont && !tx_go) load = tol2 + 16'd1;
        else if (st == RXB && !seg)      load = tol2 + 16'd1;   // the window
        else if (st == RXB)    load = half - tol2 - 16'd1;
        else if (st == RXN)    load = tol2 + 16'd1;
    end
    wire reload = tick || edg && (mid || hear || wrong || st == RXS) || tx_go;
    always @(posedge clk or negedge rst_n)
        if (!rst_n) t <= 16'd0;
        else if (run && step && (busy || hear || tx_go || cont)) t <= reload ? load - 16'd1 : t - 16'd1;

    // data word: a sent word is loaded whole, received bits are put in one by one
    wire [15:0] one   = {15'd0, rxb} << idx;
    always @(posedge clk or negedge rst_n)
        if (!rst_n) sh <= 16'd0;
        else if (q_pop) sh <= q_data;
        else if (take && run && step) sh <= ((n == 4'd0) ? 16'd0 : sh) | one;
endmodule
