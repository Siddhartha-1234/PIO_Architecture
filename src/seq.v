// SPDX-FileCopyrightText: © 2026 Siddhartha
// SPDX-License-Identifier: Apache-2.0
//
// seq: transaction sequencer of V3.1. 16 states of 48 stored bits, one transition per clock at most.
//
// Descriptor of state s at 0700 + 4s
//   +0  [3:0] start timer 0-3   [5:4] load counter 0/1   [6] line/CRC start   [7] frame open   [8] pulse_tx start   [9] manch start
//       [11:10] timeout preset 1-3, 0 = wait for ever     [15:12] destination after the timeout
//   +1  [0] A enabled  [4:1] A guard  [8:5] A destination  [11:9] A completion      [15:12] shifter enables
//   +2  the same for B                                                              [13:12] pin 0, [15:14] pin 1: {drive, level}
//   +3  not implemented, reads 0
// Completion: 0 none, 1 / 2 count down counter 0 / 1, 3 frame close and validate, 4 frame discard, 5 / 6 IRQ 0 / 1, 7 finish (stop).
// Control 0740: [0] enable  [1] repeat: wait for the start guard again after the end  [5:2] start state  [9:6] start guard (0 = at once)
//               [10] a fault goes to the recovery state (else it stops the sequencer)  [14:11] recovery state
//               [15] with [10]: a fault goes to the timeout destination of the present state instead
//         0741: [3:0] shifters that obey the sequencer  [8:4] pin 0  [13:9] pin 1  [14] pin 0 used  [15] pin 1 used
//
// The first clock of a state fires its entry actions and the completion of the transition before. If there was any, the guards are
// looked at from the second clock on, so that they see the result. Without actions a state can be left after one clock.
// A state with timeout preset L is left at the end of its clock L (the first clock is number 0) when no guard passed until then, L included.

`default_nettype none

module seq #(
    parameter NST = 16              // states: 16 or 8 (capability word 0E). With 8, bit 3 of a state number is ignored
) (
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
    input  wire        fault,       // one clock: a hardware fault
    input  wire [1:0]  pass,        // guard of transition A / B passes
    output wire [7:0]  gid,
    output wire [1:0]  use_row,
    output wire [3:0]  tid,
    input  wire [15:0] limit,
    output wire [15:0] act,
    output wire [1:0]  cnt_dec,
    output wire [3:0]  sh_en,
    output wire [1:0]  drv_used,
    output wire [9:0]  drv_pin,
    output wire [1:0]  drv_val,
    output wire [1:0]  drv_oe,
    output reg         running,
    output reg  [3:0]  state,
    output reg         timeout
);
    // ---- registers ----
    localparam SB = (NST > 8) ? 4 : 3;
    reg [15:0] d0 [0:NST-1];
    reg [15:0] d1 [0:NST-1];
    reg [15:0] d2 [0:NST-1];
    reg [15:0] ctl;
    reg [15:0] pins;

    wire desc_hit = (cfg_addr[15:6] == 10'b0000_0111_00) && ({28'd0, cfg_addr[5:2]} < NST);
    wire ctl_hit  = (cfg_addr[15:1] == 15'h03A0);
    assign cfg_hit = desc_hit || ctl_hit;

    genvar g;
    generate
        for (g = 0; g < NST; g = g + 1) begin : row
            wire we = cfg_we && desc_hit && (cfg_addr[5:2] == g);
            always @(posedge clk or negedge rst_n)
                if (!rst_n) d0[g] <= 16'd0;
                else if (we && cfg_addr[1:0] == 2'd0) d0[g] <= cfg_data;
            always @(posedge clk or negedge rst_n)
                if (!rst_n) d1[g] <= 16'd0;
                else if (we && cfg_addr[1:0] == 2'd1) d1[g] <= cfg_data;
            always @(posedge clk or negedge rst_n)
                if (!rst_n) d2[g] <= 16'd0;
                else if (we && cfg_addr[1:0] == 2'd2) d2[g] <= cfg_data;
        end
    endgenerate

    always @(posedge clk or negedge rst_n)
        if (!rst_n) ctl <= 16'd0;
        else if (clear) ctl <= 16'd0;
        else if (cfg_we && ctl_hit && !cfg_addr[0]) ctl <= cfg_data;
    always @(posedge clk or negedge rst_n)
        if (!rst_n) pins <= 16'd0;
        else if (clear) pins <= 16'd0;
        else if (cfg_we && ctl_hit && cfg_addr[0]) pins <= cfg_data;

    // One read path: the state while it runs, the address of the host otherwise (descriptors read as 0 while running).
    wire [3:0]  row_i = running ? state : cfg_addr[5:2];
    wire        _unused = &{row_i, 1'b0};
    wire [15:0] e  = d0[row_i[SB-1:0]];
    wire [15:0] ta = d1[row_i[SB-1:0]];
    wire [15:0] tb = d2[row_i[SB-1:0]];
    assign cfg_word = ctl_hit ? (cfg_addr[0] ? pins : ctl) :
                      (!desc_hit || running) ? 16'd0 :
                      (cfg_addr[1:0] == 2'd0) ? e : (cfg_addr[1:0] == 2'd1) ? ta : (cfg_addr[1:0] == 2'd2) ? tb : 16'd0;
    assign bad    = 1'b0;
    assign bad_at = 16'd0;

    // ---- machine ----
    reg         ended;              // ran once since arming
    reg         fresh;              // first clock of a state
    reg  [2:0]  comp;               // completion of the last transition
    reg  [15:0] left;
    reg  [3:0]  sh_q;
    reg  [3:0]  drv_q;

    wire on     = ctl[0] && live && armed;
    wire settle = fresh && ((e[9:0] != 10'd0) || (comp != 3'd0));
    wire idle   = !running && on && !ended && !freeze && !abort && !zero && !fault;
    wire look   = running && on && !settle && !freeze && !abort && !zero && !fault;
    wire start  = idle && pass[0];
    wire go_a   = look && ta[0] && pass[0];
    wire go_b   = look && tb[0] && pass[1] && !go_a;
    wire timed  = (e[11:10] != 2'd0);
    wire expire = look && timed && !fresh && (left == 16'd1) && !go_a && !go_b;
    wire [2:0] code = go_a ? ta[11:9] : go_b ? tb[11:9] : 3'd0;

    assign gid     = running ? {tb[4:1], ta[4:1]} : {4'd0, ctl[9:6]};
    assign use_row = {go_b, go_a || start};
    assign tid     = {2'b00, running ? e[11:10] : 2'd0};

    wire       beat = !freeze && !abort;
    wire [9:0] en_a = (running && fresh && beat) ? e[9:0] : 10'd0;
    wire [2:0] c    = beat ? comp : 3'd0;
    assign act = {c == 3'd7, 1'b0, en_a[9], en_a[8], c == 3'd6, c == 3'd5, c == 3'd4, c == 3'd3, en_a[7:0]};
    assign cnt_dec = {c == 3'd2, c == 3'd1};

    assign sh_en    = sh_q | ~pins[3:0];
    assign drv_used = pins[15:14] & {2{ctl[0]}};
    assign drv_pin  = pins[13:4];
    assign drv_val  = {drv_q[2], drv_q[0]};
    assign drv_oe   = {drv_q[3], drv_q[1]};

    always @(posedge clk or negedge rst_n) begin
        if (!rst_n) begin
            running <= 1'b0;
            state   <= 4'd0;
            ended   <= 1'b0;
            fresh   <= 1'b0;
            comp    <= 3'd0;
            sh_q    <= 4'd0;
            drv_q   <= 4'd0;
            timeout <= 1'b0;
        end else if (!on || abort || zero) begin
            running <= 1'b0;
            ended   <= abort && on && !zero;    // after an abort only a new arm starts it again
            fresh   <= 1'b0;
            comp    <= 3'd0;
            sh_q    <= 4'd0;
            drv_q   <= 4'd0;
            timeout <= 1'b0;
        end else if (!freeze || fault) begin
            timeout <= expire;
            comp    <= code;
            fresh   <= 1'b0;
            sh_q    <= running ? ta[15:12] : 4'd0;
            drv_q   <= running ? tb[15:12] : 4'd0;
            if (fault && running) begin
                running <= ctl[10];
                ended   <= !ctl[10];
                fresh   <= ctl[10];
                state   <= ctl[15] ? e[15:12] : ctl[14:11];
            end else if (start) begin
                running <= 1'b1;
                fresh   <= 1'b1;
                state   <= ctl[5:2];
            end else if (go_a || go_b || expire) begin
                if (code == 3'd7) begin
                    running <= 1'b0;
                    ended   <= !ctl[1];
                end else begin
                    state <= go_a ? ta[8:5] : go_b ? tb[8:5] : e[15:12];
                    fresh <= 1'b1;
                end
            end
        end
    end

    // time left in the state; stands still in states without a limit
    always @(posedge clk or negedge rst_n)
        if (!rst_n) left <= 16'd0;
        else if (running && timed && !freeze) left <= fresh ? limit : (left == 16'd0) ? 16'd0 : left - 16'd1;
endmodule
