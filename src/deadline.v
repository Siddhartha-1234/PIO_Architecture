// SPDX-FileCopyrightText: © 2026 Siddhartha
// SPDX-License-Identifier: Apache-2.0
//
// deadline: a time base and one periodic event without drift (V3 plan, item 17).
//
// The first event comes "first" clocks after arming, then one every "period" clocks, whatever happens in between.
// If the linked timer is still busy the event is counted as missed and is not repeated later: no burst to catch up.
// The counter runs down to the next event and is reloaded with the full period at that moment. That gives the same
// times as an absolute target that is moved on by one period, without a 32-bit adder and comparator.

`default_nettype none

module deadline (
    input  wire        clk,
    input  wire        rst_n,
    input  wire        armed,
    input  wire        freeze,
    input  wire        on,
    input  wire [31:0] first,
    input  wire [31:0] period,
    input  wire        busy,        // of the linked timer
    input  wire        started,     // the linked timer started
    output reg  [31:0] now,         // never stops, wraps after 89.5 s at 48 MHz
    output wire        fire,        // one-clock pulse
    output wire        late,        // ... that came while the timer was busy
    output reg  [7:0]  missed,
    output reg  [15:0] t_due,       // low half of the time of the last event
    output reg  [15:0] t_start      // ... and of the last start of the timer
);
    reg [31:0] left;
    reg        run;
    wire due  = run && !freeze && (left == 32'd0);
    assign fire = due && !busy;
    assign late = due && busy;

    always @(posedge clk or negedge rst_n) begin
        if (!rst_n) begin
            now     <= 32'd0;
            left    <= 32'd0;
            run     <= 1'b0;
            missed  <= 8'd0;
            t_due   <= 16'd0;
            t_start <= 16'd0;
        end else begin
            now <= now + 32'd1;
            if (started) t_start <= now[15:0];
            if (!armed) begin
                run    <= 1'b0;
                missed <= 8'd0;
            end else if (!run) begin
                if (on) begin
                    run  <= 1'b1;
                    left <= first;
                end
            end else if (!freeze) begin
                left <= (left == 32'd0) ? period - 32'd1 : left - 32'd1;
                if (due) t_due <= now[15:0];
                if (late && (missed != 8'hFF)) missed <= missed + 8'd1;
            end
        end
    end
endmodule
