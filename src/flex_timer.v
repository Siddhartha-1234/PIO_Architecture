// SPDX-FileCopyrightText: © 2026 Siddhartha
// SPDX-License-Identifier: Apache-2.0
//
// flex_timer: a small timer that makes clock pulses, single delays, PWM or time stamps without a program.
//
//   mode 1 burst      select active, "lead" clocks, then "toggles" clock edges, one every "half" clocks, "hold" clocks,
//                     select idle. For SPI and for anything a shifter sends or receives.
//   mode 2 single     the clock pin is active for "half" clocks
//   mode 3 PWM        active for "half" clocks, idle for "toggles" clocks, and so on in whole periods
//   mode 4 time stamp keeps the time base at the trigger
//
// Fraction: every half period (PWM: every phase) adds "frac" / 65536 clocks to an accumulator, and a carry makes this one
// a clock longer. The accumulator starts at 0 with every burst, delay or PWM, so a single delay never changes.
// Restart (single and PWM only): the delay, or the PWM period, begins again from its first clock with the pin active. It is
// ignored in a burst, while nothing runs, and after a disarm, so it cannot hold off the end.
//
// The clock pin is only an output. Everything in the chip runs on clk with enables.
// A start that comes while the timer is busy, or while its shifters have no data or no place, is not queued:
// a level trigger (trig_lvl) simply stays there, a pulse is counted as missed.

`default_nettype none

module flex_timer (
    input  wire        clk,
    input  wire        rst_n,
    input  wire        armed,
    input  wire        abort,       // stop now
    input  wire        ending,      // disarm asked for: no new start, PWM stops at the end of its period
    input  wire        freeze,      // the debugger holds the engine
    input  wire [2:0]  mode,
    input  wire [15:0] half,
    input  wire [15:0] toggles,
    input  wire [7:0]  lead,
    input  wire [7:0]  hold,
    input  wire [15:0] frac,        // 0 = no fraction
    input  wire        restart,     // one clock
    input  wire        trig,
    input  wire        trig_lvl,
    input  wire        ready,       // linked shifters can start
    input  wire        wait_word,   // linked shifters need service before the next leading edge
    input  wire        draining,    // a linked receiver has not taken its last sample yet
    input  wire [31:0] now,
    input  wire        cap_read,    // the host has read the time stamp
    output wire        busy,
    output wire        start,       // one clock: a burst, delay or PWM begins with the next clock
    output wire        e_lead,      // one clock: leading edge (1st, 3rd, ... toggle)
    output wire        e_trail,
    output wire        e_last,      // ... and it is the last edge of the burst
    output reg         done,        // one-clock pulse
    output reg         sclk,        // active high, polarity is applied by pin_owner
    output reg         sel,         // active high
    output reg  [7:0]  missed,
    output wire [31:0] stamp,       // (in this mode the two counters are free, they keep the time stamp)
    output reg         cap_new,
    output reg         cap_lost
);
    localparam IDLE = 2'd0, LEAD = 2'd1, RUN = 2'd2, HOLD = 2'd3;
    reg [1:0]  st;
    reg [15:0] cnt;
    reg [15:0] left;                // edges still to come
    reg        held;                // the clock waits for a word

    wire burst  = (mode == 3'd1);
    wire single = (mode == 3'd2);
    wire pwm    = (mode == 3'd3);
    wire capt   = (mode == 3'd4);
    assign stamp = {left, cnt};
    wire run_ok = armed && !abort && !freeze;

    assign busy  = (st != IDLE);
    wire   can   = !busy && !draining && ready && !ending;
    assign start = run_ok && trig && can && (burst || single || pwm);

    wire zero    = run_ok && (cnt == 16'd0);
    wire at_edge = burst && (st == RUN) && zero;
    wire pause   = at_edge && !sclk && wait_word;
    wire go      = at_edge && !pause && !held;
    assign e_lead  = go && !sclk;
    assign e_trail = go && sclk;
    assign e_last  = go && (left == 16'd1);

    // The next value of the counter. One subtractor for all cases: a loaded value counts from "minus one", or from the
    // value itself when the fraction carries
    wire        again = restart && run_ok && !ending && (st == RUN) && (single || pwm);
    reg  [15:0] acc;
    wire [16:0] sum   = {1'b0, acc} + {1'b0, frac};
    wire        fresh = again || (st == IDLE) || (st == LEAD);      // the first half period
    reg         ld, half_ld;
    reg  [15:0] base;
    always @(*) begin
        ld      = 1'b0;
        half_ld = 1'b1;
        base    = half;
        case (st)
            IDLE: begin
                ld = start;
                if (burst && (lead != 8'd0)) begin
                    base    = {8'd0, lead};
                    half_ld = 1'b0;
                end
            end
            LEAD: ld = zero;
            RUN: begin
                ld = again || (zero && !single && !pause);
                if (pwm && sclk && !again) base = toggles;
                if (burst && !held && (left == 16'd1) && (hold != 8'd0)) begin
                    base    = {8'd0, hold};
                    half_ld = 1'b0;
                end
            end
            default: ;
        endcase
    end
    wire        longer = half_ld && !fresh && sum[16];
    wire        dec    = ld ? !longer : (busy && (cnt != 16'd0));
    wire [15:0] cnt_nx = (ld ? base : cnt) - {15'd0, dec};

    wire miss = run_ok && trig && !trig_lvl && !can && (burst || single || pwm);

    always @(posedge clk or negedge rst_n) begin
        if (!rst_n) begin
            st       <= IDLE;
            cnt      <= 16'd0;
            acc      <= 16'd0;
            left     <= 16'd0;
            held     <= 1'b0;
            sclk     <= 1'b0;
            sel      <= 1'b0;
            done     <= 1'b0;
            missed   <= 8'd0;
            cap_new  <= 1'b0;
            cap_lost <= 1'b0;
        end else if (!armed || abort) begin
            st       <= IDLE;
            held     <= 1'b0;
            sclk     <= 1'b0;
            sel      <= 1'b0;
            done     <= 1'b0;
            missed   <= 8'd0;
            cap_new  <= 1'b0;
            cap_lost <= 1'b0;
        end else begin
            done <= 1'b0;
            if (miss && (missed != 8'hFF)) missed <= missed + 8'd1;
            if (cap_read) begin
                cap_new  <= 1'b0;
                cap_lost <= 1'b0;
            end
            if (capt && trig && !freeze) begin
                cap_new <= 1'b1;
                if (cap_new && !cap_read) cap_lost <= 1'b1;
            end
            if (capt) begin
                if (trig && !freeze) {left, cnt} <= now;
            end else if (!freeze) begin
                cnt <= cnt_nx;
                if (ld && half_ld) acc <= fresh ? frac : sum[15:0];
                case (st)
                    IDLE: if (start) begin
                        left <= toggles;
                        if (burst) begin
                            sel <= 1'b1;
                            st  <= (lead == 8'd0) ? RUN : LEAD;
                        end else begin
                            sclk <= 1'b1;
                            st   <= RUN;
                        end
                    end
                    LEAD: if (zero) st <= RUN;
                    RUN: if (again) begin
                        sclk <= 1'b1;
                    end else if (zero) begin
                        if (single) begin
                            sclk <= 1'b0;
                            st   <= IDLE;
                            done <= 1'b1;
                        end else if (pwm) begin
                            sclk <= !sclk;
                            if (!sclk && (ending || (trig_lvl && !trig))) begin
                                sclk <= 1'b0;
                                st   <= IDLE;
                                done <= 1'b1;
                            end
                        end else if (pause) begin
                            held <= 1'b1;               // clock idle until the word is there
                        end else if (held) begin
                            held <= 1'b0;               // then a full half period of set-up time
                        end else begin
                            sclk <= !sclk;
                            left <= left - 16'd1;
                            if (left == 16'd1) begin
                                sclk <= 1'b0;
                                if (hold == 8'd0) begin
                                    st   <= IDLE;
                                    sel  <= 1'b0;
                                    done <= 1'b1;
                                end else begin
                                    st <= HOLD;
                                end
                            end
                        end
                    end
                    default: if (zero) begin
                        st   <= IDLE;
                        sel  <= 1'b0;
                        done <= 1'b1;
                    end
                endcase
            end
        end
    end
endmodule
