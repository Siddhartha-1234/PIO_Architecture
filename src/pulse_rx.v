// SPDX-FileCopyrightText: © 2026 Siddhartha
// SPDX-License-Identifier: Apache-2.0
//
// pulse_rx: two channels that measure pulses and decode them by timing windows (V3.1, page 0A).
//
// Every channel counts ticks (one every 2^presc clocks, taken from the common time base) between two edges of one
// input. An interval above the limit is invalid. The result waits in one holding register per channel; one small
// unit then stores it, compares it with the four windows one after the other (two comparators in all) and packs the
// bit. That takes 6 clocks per symbol. While the engine is not armed the same comparators look for windows that
// overlap or are upside down (17 clocks after the last write).
//
//   0A00+4c  0 enable | 3:1 mode 0 high time, 1 low time, 2 rise to rise, 3 fall to fall, 4 any edge | 7:4 view input
//            | 11:8 prescaler | 12 decode (0: raw interval to the queue) | 13 first bit is the highest | 14 to queue
//            | 15 queue
//   0A01+4c  11:0 limit in ticks | 12 the limit ends the frame (a gap, not an error) | 13 bits only after a leader
//            | 14 windows compare interval / 16 | 15 words of 8 bits
//   0A02+4c  5:0 bits per frame (0: any) | 6 store in the capture FIFO
//   0A08-0B  windows zero, one, leader, gap: {last, first}, inclusive, 0 = not used. Intervals of 256 and more
//            count as 255, so a last value of 255 means "or longer".
//   0A0C     capture FIFO, a read takes the entry: {present, channel, level after the last edge, valid, interval}
//   0A0D     {lost, error of channel 1 0, in a frame 1 0, entries}
//
// A pause above the limit after the last pulse also ends a frame: the part of a word that is there is pushed,
// right aligned.

`default_nettype none

module pulse_rx (
    input  wire        clk,
    input  wire        rst_n,
    input  wire        clear,
    input  wire        cfg_we,
    input  wire        cfg_rd,      // the host reads cfg_addr in this clock
    input  wire [15:0] cfg_addr,
    input  wire [15:0] cfg_data,
    output wire        cfg_hit,
    output reg  [15:0] cfg_word,
    output wire        bad,
    output wire [15:0] bad_at,
    input  wire        live,        // not used: everything runs on armed
    input  wire        armed,
    input  wire        abort,
    input  wire        freeze,
    input  wire        zero,
    input  wire [15:0] now,
    input  wire [12:0] view,
    output wire        r_sel,
    input  wire        r_full,
    output wire        r_push,
    output wire [15:0] r_din,
    output wire [1:0]  own_rx,
    output wire [1:0]  sym,         // one clock: a valid symbol or interval
    output wire        invalid,     // one clock: invalid interval, or something was lost
    output reg  [7:0]  lost
);
    localparam K_MEAS = 2'd0, K_BAD = 2'd1, K_GAP = 2'd2;

    // ---- settings ----
    reg  [15:0] ctl [0:1];
    reg  [15:0] lim [0:1];
    reg  [6:0]  frm [0:1];
    reg  [15:0] win [0:3];
    wire        page = (cfg_addr[15:4] == 12'h0A0);
    wire [3:0]  a    = cfg_addr[3:0];
    wire        ac   = a[2];
    integer     i, j, n;

    always @(posedge clk or negedge rst_n) begin
        if (!rst_n) begin
            for (i = 0; i < 2; i = i + 1) begin
                ctl[i] <= 16'd0;
                lim[i] <= 16'd0;
                frm[i] <= 7'd0;
            end
            for (i = 0; i < 4; i = i + 1) win[i] <= 16'd0;
        end else begin
            if (clear) begin
                ctl[0][0] <= 1'b0;
                ctl[1][0] <= 1'b0;
            end else if (cfg_we && page) begin
                if (!a[3] && a[1:0] == 2'd0) ctl[ac] <= cfg_data;
                if (!a[3] && a[1:0] == 2'd1) lim[ac] <= cfg_data;
                if (!a[3] && a[1:0] == 2'd2) frm[ac] <= cfg_data[6:0];
                if (a[3:2] == 2'b10) win[a[1:0]] <= cfg_data;
            end
        end
    end

    // ---- measurement, one per channel ----
    reg  [1:0]  old, ref_ok, infr, pv, ppol;
    reg  [11:0] cnt  [0:1];
    reg  [11:0] piv  [0:1];
    reg  [1:0]  kind [0:1];
    reg  [1:0]  miss;               // completed while the last result still waits
    wire [1:0]  take;               // the unit is done with the holding register
    wire [1:0]  mis_w;

    genvar g;
    generate
        for (g = 0; g < 2; g = g + 1) begin : ch
            wire        on    = armed && !abort && !zero && ctl[g][0];
            wire [15:0] vw    = {3'b000, view};
            wire        lvl   = vw[ctl[g][7:4]];
            wire        edg   = on && !freeze && (lvl != old[g]);
            wire        up    = edg && lvl;
            wire        dn    = edg && !lvl;
            wire [2:0]  mode  = ctl[g][3:1];
            wire        opens = mode[2] ? edg : (mode[0] ? dn : up);
            wire        closes = mode[2] ? edg : ((mode == 3'd0 || mode == 3'd3) ? dn : up);
            wire [14:0] slow  = 15'h7FFF << ctl[g][11:8];
            wire        tick  = !freeze && (&(now[14:0] | slow));
            wire [11:0] nxt   = cnt[g] + {11'd0, tick};
            wire        tmo   = on && tick && (cnt[g] == lim[g][11:0]) && (ref_ok[g] || infr[g]);
            wire        fin   = tmo || (closes && ref_ok[g]);
            wire        store = fin && !pv[g];
            assign mis_w[g] = fin && pv[g];
            always @(posedge clk or negedge rst_n) begin
                if (!rst_n) begin
                    old[g]    <= 1'b0;
                    ref_ok[g] <= 1'b0;
                    pv[g]     <= 1'b0;
                    ppol[g]   <= 1'b0;
                    kind[g]   <= 2'd0;
                    cnt[g]    <= 12'd0;
                    piv[g]    <= 12'd0;
                end else begin
                    if (!on || !freeze) old[g] <= lvl;
                    if (!on) ref_ok[g] <= 1'b0;
                    else if (opens) ref_ok[g] <= 1'b1;
                    else if (closes || tmo) ref_ok[g] <= 1'b0;
                    if (!on || opens || closes || tmo) cnt[g] <= 12'd0;
                    else if (tick) cnt[g] <= nxt;
                    if (!on) pv[g] <= 1'b0;
                    else if (store) pv[g] <= 1'b1;
                    else if (take[g]) pv[g] <= 1'b0;
                    if (store) begin
                        piv[g]  <= tmo ? cnt[g] : nxt;
                        ppol[g] <= lvl;
                        kind[g] <= !tmo ? K_MEAS : (ref_ok[g] && !lim[g][12]) ? K_BAD : K_GAP;
                    end
                end
            end
        end
    endgenerate

    // ---- one unit for both channels ----
    reg         s;                  // the channel
    reg  [2:0]  st;                 // 0 waits, 1-4 windows, 5 act
    reg         hit;
    reg  [1:0]  cls;
    reg  [4:0]  chk;                // window check while not armed: {done, i, k}
    reg         conf;
    reg  [5:0]  fbit [0:1];         // bits in the frame; the low part is the place in the word
    reg  [15:0] sh   [0:1];

    wire        go    = armed && !freeze;
    wire [15:0] cs    = ctl[s];
    wire [15:0] ls    = lim[s];
    wire [11:0] iv    = piv[s];
    wire [1:0]  w     = armed ? (st[1:0] - 2'd1) : chk[1:0];
    wire [15:0] wk    = win[w];
    wire [15:0] wi    = win[chk[3:2]];
    wire [7:0]  narrow = ls[14] ? iv[11:4] : ((|iv[11:8]) ? 8'hFF : iv[7:0]);
    wire [7:0]  x     = armed ? narrow : wi[7:0];
    wire        wused = (wk != 16'd0);
    wire        inwin = wused && (x >= wk[7:0]) && (x <= wk[15:8]);
    wire        same  = (chk[3:2] == chk[1:0]);

    wire act   = go && (st == 3'd5);
    wire meas  = act && (kind[s] == K_MEAS);
    wire dec   = cs[12];
    wire is_bit  = meas && dec && hit && !cls[1] && (infr[s] || !ls[13]);
    wire is_lead = meas && dec && hit && (cls == 2'd2);
    wire is_gap  = act && ((kind[s] == K_GAP) || (meas && dec && hit && (cls == 2'd3)));
    wire is_bad  = act && ((kind[s] == K_BAD) || (meas && dec && !hit));

    wire [3:0]  nbit  = {fbit[s][3] && !ls[15], fbit[s][2:0]};
    wire [15:0] base  = (nbit == 4'd0) ? 16'd0 : sh[s];
    wire [15:0] word  = cs[13] ? {base[14:0], cls[0]} : (base | ({15'd0, cls[0]} << nbit));
    wire [5:0]  fnext = fbit[s] + 6'd1;
    wire        flast = is_bit && (frm[s][5:0] != 6'd0) && (fnext == frm[s][5:0]);
    wire        wlast = (&nbit[2:0]) && (nbit[3] || ls[15]);
    wire        want  = cs[14] && ((is_bit && (flast || wlast)) || (is_gap && (nbit != 4'd0)) || (meas && !dec));
    assign r_sel  = cs[15];
    assign r_push = want && !r_full;
    assign r_din  = !dec ? {4'd0, iv} : is_gap ? sh[s] : word;
    assign take   = {act && s, act && !s};
    assign sym    = (meas && (!dec || hit)) ? {s, !s} : 2'b00;

    // capture FIFO
    reg  [14:0] cap [0:7];
    reg  [3:0]  wp, rp;
    wire [3:0]  level = wp - rp;
    wire        cwant = go && (st == 3'd1) && frm[s][6] && (kind[s] != K_GAP);
    wire        cput  = cwant && !level[3];
    wire        cget  = cfg_rd && page && (a == 4'hC) && (level != 4'd0);
    always @(posedge clk or negedge rst_n) begin
        if (!rst_n) begin
            for (j = 0; j < 8; j = j + 1) cap[j] <= 15'd0;
        end else if (cput) cap[wp[2:0]] <= {s, ppol[s], (kind[s] == K_MEAS), iv};
    end

    wire        drop   = (want && r_full) || (cwant && level[3]);
    wire [8:0]  lnext  = {1'b0, lost} + {8'd0, drop} + {8'd0, miss[0]} + {8'd0, miss[1]};
    reg  [1:0]  err;
    assign invalid = is_bad || drop || (|miss);

    always @(posedge clk or negedge rst_n) begin
        if (!rst_n) begin
            s    <= 1'b0;
            st   <= 3'd0;
            hit  <= 1'b0;
            cls  <= 2'd0;
            chk  <= 5'd0;
            conf <= 1'b0;
            miss <= 2'b00;
            infr <= 2'b00;
            err  <= 2'b00;
            lost <= 8'd0;
            wp   <= 4'd0;
            rp   <= 4'd0;
            for (n = 0; n < 2; n = n + 1) begin
                fbit[n] <= 6'd0;
                sh[n]   <= 16'd0;
            end
        end else begin
            // windows that overlap: the first value of one lies inside another
            if (cfg_we) begin
                chk  <= 5'd0;
                conf <= 1'b0;
            end else if (!armed && !chk[4]) begin
                chk <= chk + 5'd1;
                if (wi != 16'd0 && wused && (inwin != same)) conf <= 1'b1;
            end

            miss <= mis_w;
            if (cput) wp <= wp + 4'd1;
            if (cget) rp <= rp + 4'd1;
            if (drop || (|miss)) lost <= lnext[8] ? 8'hFF : lnext[7:0];
            err <= err | miss | ((is_bad || drop) ? {s, !s} : 2'b00);

            if (go) begin
                if (st == 3'd0) begin
                    s   <= !pv[0];
                    hit <= 1'b0;
                    if (|pv) st <= 3'd1;
                end else if (act) st <= 3'd0;
                else begin
                    st <= st + 3'd1;
                    if (inwin) begin
                        hit <= 1'b1;
                        cls <= w;
                    end
                end
            end
            if (is_bit) sh[s] <= word;
            if (is_bit) begin
                fbit[s] <= flast ? 6'd0 : fnext;
                infr[s] <= !flast;
            end else if (is_lead || is_gap || is_bad) begin
                fbit[s] <= 6'd0;
                infr[s] <= is_lead;
            end else if (meas && !dec) infr[s] <= 1'b1;

            if (!armed || abort || zero) begin
                st   <= 3'd0;
                infr <= 2'b00;
                miss <= 2'b00;
                fbit[0] <= 6'd0;
                fbit[1] <= 6'd0;
            end
            if (zero || clear) begin
                wp   <= 4'd0;
                rp   <= 4'd0;
                lost <= 8'd0;
                err  <= 2'b00;
            end
        end
    end

    // ---- registers, checks ----
    assign cfg_hit = page && (a[3] ? (a[2:1] != 2'b11) : (a[1:0] != 2'b11));
    always @(*) begin
        cfg_word = 16'd0;
        if (cfg_hit) begin
            if (!a[3]) begin
                case (a[1:0])
                    2'd0:    cfg_word = ctl[ac];
                    2'd1:    cfg_word = lim[ac];
                    default: cfg_word = {9'd0, frm[ac]};
                endcase
            end else if (!a[2]) cfg_word = win[a[1:0]];
            else if (!a[0])     cfg_word = (level != 4'd0) ? {1'b1, cap[rp[2:0]]} : 16'd0;
            else                cfg_word = {lost, err, infr, level};
        end
    end

    wire [1:0] en   = {ctl[1][0], ctl[0][0]};
    wire [1:0] toq  = {en[1] && ctl[1][14], en[0] && ctl[0][14]};
    wire [1:0] cbad = {en[1] && ((ctl[1][3:1] > 3'd4) || (ctl[1][7:4] > 4'd12)),
                       en[0] && ((ctl[0][3:1] > 3'd4) || (ctl[0][7:4] > 4'd12))};
    wire [1:0] lbad = {en[1] && (lim[1][11:0] == 12'd0), en[0] && (lim[0][11:0] == 12'd0)};
    wire       wbad = conf && ((en[0] && ctl[0][12]) || (en[1] && ctl[1][12]));
    wire       qbad = (&toq) && (ctl[0][15] == ctl[1][15]);
    assign own_rx = ({1'b0, toq[0]} << ctl[0][15]) | ({1'b0, toq[1]} << ctl[1][15]);
    assign bad    = (|cbad) || (|lbad) || wbad || qbad;
    assign bad_at = cbad[0] ? 16'h0A00 : lbad[0] ? 16'h0A01 : (cbad[1] || qbad) ? 16'h0A04 :
                    lbad[1] ? 16'h0A05 : wbad ? 16'h0A08 : 16'd0;

    wire _unused = &{1'b0, live, now[15], cs[11:0], ls[12:0]};
endmodule
