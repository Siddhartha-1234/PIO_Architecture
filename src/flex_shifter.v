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
    input  wire        q_empty,     // transmit queue
    input  wire [15:0] q_data,
    output wire        q_pop,
    input  wire        q_full,      // receive queue
    output wire        q_push,
    output wire [15:0] q_din,
    output wire        ready,       // a burst may start
    output wire        need,        // at a word boundary, without a word or a place
    output wire        draining,
    output reg         done,        // one-clock pulse: a word was sent or received
    output reg         fault,       // one-clock pulse: a word was lost, or missing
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

    wire tx = (role == 2'd1);
    wire rx = (role == 2'd2);
    wire en = armed && !abort && !freeze;

    // ---------------------------------------------------------------- queue side
    assign q_pop  = en && tx && !hv && !q_empty;
    assign q_push = en && rx && hv && !q_full;
    assign q_din  = h;

    // ---------------------------------------------------------------- transmit
    wire launch = (cpha ? e_lead : e_trail) && !start;
    wire last_e = e_last && e_trail;                    // the burst ends here
    wire word_e = (cnt <= 5'd1);                        // no bit left after the one on the pin
    wire load   = en && tx && hv &&
                  ((start && !cpha) ||
                   (launch && !last_e && word_e) ||
                   (on_air && !cpha && (cnt == 5'd0) && !e_trail && !start));      // late: the timer is waiting
    wire [3:0]  up   = 4'd0 - width[3:0];               // 16 - width
    wire [15:0] h_al = lsb ? h : (h << up);

    assign txd = (on_air && (cnt != 5'd0)) ? (lsb ? sr[0] : sr[15]) : idle_lvl;

    // ---------------------------------------------------------------- receive
    wire smp_e  = cpha ? e_trail : e_lead;
    wire take   = en && rx && (ext ? smp_e : pipe[2]);
    wire [15:0] nx_sr = lsb ? (sr | ({15'd0, rxd} << cnt[3:0])) : {sr[14:0], rxd};
    wire full_w = take && (cnt + 5'd1 == width);
    assign draining = rx && (pipe != 3'd0);

    // ---------------------------------------------------------------- to the timer
    assign ready = tx ? hv : rx ? (!hv && !q_full) : 1'b1;
    assign need  = tx ? (word_e && !hv && (cpha || (cnt == 5'd0))) : rx ? ((ec == 5'd0) && q_full) : 1'b0;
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
        end else if (!armed || abort) begin
            hv     <= 1'b0;
            sr     <= 16'd0;
            cnt    <= 5'd0;
            ec     <= 5'd0;
            pipe   <= 3'd0;
            on_air <= 1'b0;
            done   <= 1'b0;
            fault  <= 1'b0;
        end else if (!freeze) begin
            done  <= 1'b0;
            fault <= 1'b0;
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
                if (start) begin
                    on_air <= 1'b1;
                    cnt    <= 5'd0;
                    if (!hv) fault <= 1'b1;             // only a foreign clock starts without a word
                end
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
                if (ext && on_air && e_lead && (cnt == 5'd0)) fault <= 1'b1;
            end

            if (rx) begin
                pipe <= {pipe[1:0], smp_e && !ext};
                if (start) begin
                    ec  <= 5'd0;
                    cnt <= 5'd0;
                    sr  <= 16'd0;
                end else begin
                    if (e_lead) ec <= (ec + 5'd1 == width) ? 5'd0 : ec + 5'd1;
                    if (take) begin
                        sr  <= full_w ? 16'd0 : nx_sr;
                        cnt <= full_w ? 5'd0  : cnt + 5'd1;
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
            end
        end
    end
endmodule
