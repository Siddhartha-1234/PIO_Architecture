// SPDX-FileCopyrightText: © 2026 Siddhartha
// SPDX-License-Identifier: Apache-2.0
//
// flex_shifter: moves words between a queue and one pin, with a holding register, without a program.
//
// Clocked by a flex_timer (src 0, 1) or by the other side of the wire (src 2: event channel 0 = sample edge,
// channel 1 = launch edge, channel 2 = start of a frame).
//
// Transmit (role 1). The first bit is on the pin from the start (CPHA 0), or from the first leading edge (CPHA 1). Every
//   launch edge gives the next bit. The holding register is refilled from the queue while a word is being sent, so
//   words follow each other without a gap. If no word is there at a word boundary, "need" makes the timer wait before
//   the next clock pulse. A foreign clock cannot wait: then the under flag is set.
// Receive (role 2). One bit per sample edge. A finished word goes to the holding register, then to the queue.
//   With its own timer the sample is taken 3 clocks after the edge register: the pin needs 1 clock to go out and
//   2 clocks to come back through the synchroniser, so the bit is the one that was on the wire at the edge.
//   A foreign clock is synchronised together with the data, so there is no delay.
//   par: 2, 4 or 8 bits per sample edge from rxp. The width counts bits and is a multiple. The group keeps its bit order;
//   the first group is the high end of the word, with lsb the low end.
//
// Select of a foreign clock. sel_ok = 0: its edges do nothing. quit = select went away: the transmitter leaves the pin at the
//   idle level, bits of an incomplete word are dropped with a fault pulse, and the next frame starts with a new word. A word
//   that was put on the pin after the last bit of a frame, and that nobody has sampled, is kept for the next frame.
// Sequencer. sq_en = 0: no part in the bursts that start now (transmit), no samples (receive); the timer does not wait for this
//   shifter. With a foreign clock it may come inside a frame: it acts as a start, and the launch edge that still belongs to the
//   bit before is ignored; when it goes away the transmitter stops as with quit.
// flush: the queue was emptied. The holding register and a word that nobody has sampled go too. A word on its way ends normally.
// discarded: one pulse per held word that a disarm or an abort threw away.

`default_nettype none

module flex_shifter (
    input  wire        clk,
    input  wire        rst_n,
    input  wire        armed,
    input  wire        abort,
    input  wire        freeze,
    input  wire [1:0]  role,        // 1 = transmit, 2 = receive
    input  wire [4:0]  width,       // 1..16
    input  wire        ext,         // clock from outside
    input  wire        lsb,         // lowest bit first
    input  wire        idle_lvl,    // transmit pin between bursts
    input  wire        cpha,
    input  wire        start,
    input  wire        e_lead,
    input  wire        e_trail,
    input  wire        e_last,
    input  wire        t_done,      // the timer has finished the burst
    input  wire        rxd,
    input  wire [1:0]  par,         // receive 1, 2, 4, 8 bits per sample
    input  wire [7:0]  rxp,         // receive pins with par != 0, the first pin is bit 0
    input  wire        sel_ok,      // foreign clock: select is active
    input  wire        quit,        // one-clock pulse: select went away
    input  wire        sq_en,       // the sequencer lets this shifter work. 1 without a sequencer
    input  wire        flush,       // the queue of this shifter is being emptied
    input  wire        q_empty,     // transmit queue
    input  wire [15:0] q_data,
    output wire        q_pop,
    input  wire        q_full,      // receive queue
    output wire        q_push,
    output wire [15:0] q_din,
    output wire        ready,       // a burst may start
    output wire        held,        // transmit: a word waits here (for the event "TX queue has a word"; ready does not tell it)
    output wire        need,        // at a word boundary, without a word or a place
    output wire        draining,
    output reg         done,        // one-clock pulse: a word was sent or received
    output reg         fault,       // one-clock pulse: a word was lost, missing or incomplete
    output reg         discarded,   // one-clock pulse: a held word was thrown away
    output wire        txd,
    output wire        busy
);
    reg  [15:0] h;                  // holding register
    reg         hv;
    reg  [15:0] sr;
    reg  [4:0]  cnt;                // transmit: bits left, with the one on the pin. Receive: bits taken
    reg  [4:0]  ec;                 // receive: leading edges in this word
    reg  [2:0]  pipe;               // sample strobes on their way
    reg         on_air;             // transmit: a burst is running
    reg         mark;               // on_air: ignore launch edges until the first sample. Not on_air: sr has an unsent word
    reg         seen;               // transmit: the bit on the pin was sampled
    reg         sq_q;

    wire tx = (role == 2'd1);
    wire rx = (role == 2'd2);
    wire en = armed && !abort && !freeze;

    wire ok    = ext ? (sel_ok && sq_en) : (tx || sq_en);
    wire lead  = e_lead  && ok;
    wire trail = e_trail && ok;
    wire late  = ext && sel_ok && sq_en && !sq_q;       // enabled inside a frame
    wire st    = (start && sq_en) || late;
    wire kept  = mark && !on_air;

    // ---------------------------------------------------------------- queue side
    assign q_pop  = en && tx && !hv && !q_empty;
    assign q_push = en && rx && hv && !q_full;
    assign q_din  = h;

    // ---------------------------------------------------------------- transmit
    wire launch = (cpha ? lead : trail) && !st && !mark && (ext || on_air);
    wire last_e = e_last && e_trail;                    // the burst ends here
    wire word_e = (cnt <= 5'd1);                        // no bit left after the one on the pin
    wire leave  = quit || (ext && on_air && !sq_en);
    wire fresh  = (cnt == width) && !seen && !lead;     // nobody has sampled a bit of this word
    wire load   = en && tx && hv && !flush && !leave &&
                  ((st && !cpha && !kept) ||
                   (launch && !last_e && word_e) ||
                   (on_air && !cpha && (cnt == 5'd0) && !trail && !st));           // late: the timer is waiting
    wire [3:0]  up   = 4'd0 - width[3:0];               // 16 - width
    wire [15:0] h_al = lsb ? h : (h << up);

    assign txd = (on_air && (cnt != 5'd0)) ? (lsb ? sr[0] : sr[15]) : idle_lvl;

    // ---------------------------------------------------------------- receive
    wire smp_e  = cpha ? trail : lead;
    wire take   = en && rx && (ext ? smp_e : pipe[2]);
    wire [3:0]  step   = {par == 2'd3, par == 2'd2, par == 2'd1, par == 2'd0};
    wire [2:0]  low    = {par == 2'd3, par[1], par != 2'd0};                    // step - 1
    // Every group goes straight to its place in the word: from below with lsb, else from above
    wire [3:0]  top    = width[3:0] - step;
    wire [3:0]  place  = lsb ? cnt[3:0] : (top - cnt[3:0]);
    wire [7:0]  bits   = {rxp[7:1], (par == 2'd0) ? rxd : rxp[0]};
    wire [15:0] put;
    genvar i;
    generate for (i = 0; i < 16; i = i + 1) begin : g_put
        wire [3:0] at = i;
        assign put[i] = bits[at[2:0] & low] && (((place ^ at) & {1'b1, ~low}) == 4'd0);
    end endgenerate
    wire [15:0] nx_sr  = sr | put;
    wire [4:0]  cnt_up = cnt + {1'b0, step};
    wire [4:0]  ec_up  = ec + {1'b0, step};
    wire full_w = take && (cnt_up == width);
    assign draining = rx && (pipe != 3'd0);

    // ---------------------------------------------------------------- to the timer
    assign ready = !sq_en || (tx ? (hv || kept) : rx ? (!hv && !q_full) : 1'b1);
    assign held  = tx && (hv || kept);
    assign need  = tx ? ((sq_en || on_air) && word_e && !hv && (cpha || (cnt == 5'd0)))
                 : rx ? (sq_en && (ec == 5'd0) && q_full) : 1'b0;
    assign busy  = on_air || (rx && (hv || (pipe != 3'd0)));

    always @(posedge clk or negedge rst_n) begin
        if (!rst_n) begin
            h      <= 16'd0;
            hv     <= 1'b0;
            sr     <= 16'd0;
            cnt    <= 5'd0;
            ec     <= 5'd0;
            pipe   <= 3'd0;
            on_air <= 1'b0;
            done   <= 1'b0;
            fault  <= 1'b0;
            mark   <= 1'b0;
            seen   <= 1'b0;
            sq_q   <= 1'b1;
            discarded <= 1'b0;
        end else if (!armed || abort) begin
            hv     <= 1'b0;
            mark   <= kept && hv;                       // two words are held: the second pulse comes in the next clock
            seen   <= 1'b0;
            sq_q   <= 1'b1;
            discarded <= hv || kept;
            sr     <= 16'd0;
            cnt    <= 5'd0;
            ec     <= 5'd0;
            pipe   <= 3'd0;
            on_air <= 1'b0;
            done   <= 1'b0;
            fault  <= 1'b0;
        end else if (freeze) begin
            discarded <= 1'b0;
            if (flush) begin
                hv <= 1'b0;
                if (kept) begin
                    mark <= 1'b0;
                    cnt  <= 5'd0;
                end
            end
        end else begin
            done  <= 1'b0;
            fault <= 1'b0;
            discarded <= 1'b0;
            sq_q  <= sq_en;
            // Holding register
            if (q_pop) begin
                h  <= q_data;
                hv <= 1'b1;
            end
            if (q_push || load) hv <= 1'b0;

            if (tx) begin
                if (cpha ? t_done : last_e) begin       // CPHA 1: the last bit is sampled by the last edge, so it stays
                    on_air <= 1'b0;                     // until select ends
                    cnt    <= 5'd0;
                end
                if (st) begin
                    on_air <= 1'b1;
                    mark   <= late && !start;
                    seen   <= 1'b0;
                    if (!kept) cnt <= 5'd0;
                    if (!hv && !kept) fault <= 1'b1;    // only a foreign clock starts without a word
                end else if (on_air && lead) begin
                    mark   <= 1'b0;
                    seen   <= 1'b1;
                end
                if (launch) seen <= 1'b0;
                if (launch) begin
                    if (!word_e) begin
                        sr  <= lsb ? {1'b0, sr[15:1]} : {sr[14:0], 1'b0};
                        cnt <= cnt - 5'd1;
                    end else begin
                        cnt <= 5'd0;
                    end
                end
                if (load) begin
                    sr  <= h_al;
                    cnt <= width;
                end
                if (cpha ? (launch && (cnt == 5'd1)) || (last_e && (cnt == 5'd1))
                         : (launch && (cnt == 5'd1))) done <= 1'b1;
                if (ext && on_air && lead && (cnt == 5'd0)) fault <= 1'b1;
                if (leave && on_air) begin
                    on_air <= 1'b0;
                    mark   <= fresh && !flush;
                    cnt    <= (fresh && !flush) ? cnt : 5'd0;
                    done   <= (cnt == 5'd1) && (seen || lead);
                    fault  <= !fresh && (cnt != 5'd0) && !((cnt == 5'd1) && (seen || lead));
                end else if (flush && (kept || (ext && on_air && fresh))) begin
                    mark   <= 1'b0;
                    cnt    <= 5'd0;
                end
            end

            if (rx) begin
                pipe <= {pipe[1:0], smp_e && !ext};
                if (st) begin
                    ec  <= 5'd0;
                    cnt <= 5'd0;
                    sr  <= 16'd0;
                end else begin
                    if (lead) ec <= (ec_up == width) ? 5'd0 : ec_up;
                    if (take) begin
                        sr  <= full_w ? 16'd0 : nx_sr;
                        cnt <= full_w ? 5'd0  : cnt_up;
                        if (full_w) begin
                            done <= 1'b1;
                            if (hv && !q_push) fault <= 1'b1;       // no place: this word is lost
                            else begin
                                h  <= nx_sr;
                                hv <= 1'b1;
                            end
                        end
                    end
                end
                if (quit) begin
                    ec   <= 5'd0;
                    cnt  <= 5'd0;
                    sr   <= 16'd0;
                    pipe <= 3'd0;
                    if (take ? !full_w : (cnt != 5'd0)) fault <= 1'b1;
                end
            end
            if (flush) hv <= 1'b0;
        end
    end
endmodule
