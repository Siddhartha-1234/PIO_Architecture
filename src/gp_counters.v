// SPDX-FileCopyrightText: © 2026 Siddhartha
// SPDX-License-Identifier: Apache-2.0
//
// gp_counters: two 16-bit up/down counters on the events of the chip.
//
// A step is one clock with the chosen event high (a level counts every clock). Up and down in one clock cancel each other.
// A new arm and sq_load put the load value into the counter; sq_load wins over a step.
// term: one pulse, in the first clock in which the counter shows the terminal value after a step or after sq_load.
// The next step from the terminal value: stop = ignored until the next load, reload = the load value, free = goes on, modulo 65536.
//
// Registers of counter c:
//   0900 + 8c   bits 5:0 event that counts up, bits 13:8 event that counts down (0 = none), bits 15:14 at the terminal value:
//               0 stop, 1 reload, 2 or 3 free
//   0901 + 8c   load value
//   0902 + 8c   terminal value

`default_nettype none

module gp_counters (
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
    input  wire        armed,
    input  wire        abort,
    input  wire        freeze,
    input  wire        zero,
    input  wire [63:0] ev,
    input  wire [1:0]  sq_load,
    input  wire [1:0]  sq_dec,
    output wire [1:0]  term,
    output wire [31:0] count
);
    assign cfg_hit = (cfg_addr[15:4] == 12'h090) && !cfg_addr[2] && (cfg_addr[1:0] != 2'd3);
    assign bad     = 1'b0;          // every setting is possible
    assign bad_at  = 16'd0;
    wire [31:0] rd;
    assign cfg_word = rd[15:0] | rd[31:16];

    genvar c;
    generate for (c = 0; c < 2; c = c + 1) begin : g_c
        reg  [15:0] ctl, ld, tv, cnt;
        reg         moved;
        wire        my = cfg_hit && (cfg_addr[3] == c);

        always @(posedge clk or negedge rst_n) begin
            if (!rst_n) begin
                ld <= 16'd0;
                tv <= 16'd0;
            end else begin
                if (cfg_we && my && cfg_addr[0]) ld <= cfg_data;
                if (cfg_we && my && cfg_addr[1]) tv <= cfg_data;
            end
        end
        always @(posedge clk or negedge rst_n) begin
            if (!rst_n)                                        ctl <= 16'd0;
            else if (clear)                                    ctl <= 16'd0;
            else if (cfg_we && my && (cfg_addr[1:0] == 2'd0)) ctl <= cfg_data & 16'hFF3F;
        end
        assign rd[c*16 +: 16] = {16{my}} & (cfg_addr[0] ? ld : cfg_addr[1] ? tv : ctl);

        wire up   = ev[ctl[5:0]];
        wire down = ev[ctl[13:8]] || sq_dec[c];
        wire run  = armed && !abort && !freeze;
        wire at   = (cnt == tv);
        wire step = run && (up ^ down) && !(at && (ctl[15:14] == 2'd0));
        wire load = zero || (run && (sq_load[c] || (step && at && (ctl[15:14] == 2'd1))));

        always @(posedge clk or negedge rst_n) begin
            if (!rst_n)            cnt <= 16'd0;
            else if (load || step) cnt <= load ? ld : cnt + {{15{down}}, 1'b1};
        end
        always @(posedge clk or negedge rst_n) begin
            if (!rst_n)       moved <= 1'b0;
            else if (!freeze) moved <= !zero && run && (sq_load[c] || step);
        end
        assign term[c] = moved && at && !freeze;
        assign count[c*16 +: 16] = cnt;
    end endgenerate
endmodule
