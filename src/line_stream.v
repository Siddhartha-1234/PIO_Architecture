// SPDX-FileCopyrightText: © 2026 Siddhartha
// SPDX-License-Identifier: Apache-2.0
//
// line_stream: sends queue words through the line unit of one state machine, or receives with it, without the machine
// (V3.1, page 0F). The line unit does the bit timing, NRZI, stuffing and the CRC with its own settings 9 to 14.
//
//   0F00  0 = on,  1 = line unit of SM1,  2 = receive,  3 = queue TX1 / RX1,  4 = high bit of a word first,
//         5 = start the CRC with the frame,  6 = transmit: append the CRC, receive: a wrong CRC is an error,
//         7 = append the CRC inverted,  11:8 CRC bits - 1,  12 = start only with `kick` (otherwise as soon as it can)
//   0F01  data bits in a frame. 0 = transmit until the queue is empty, receive until the line unit sees the end
//         (receive counts the CRC bits as data, they are in the length)
//   0F02  3:0 bits in a word (0 = 16). Words are right aligned.
//
// ls_*: one bit per state machine (ls_crc 16 bits each).

`default_nettype none

module line_stream (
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
    input  wire        kick,        // start a frame

    // Queues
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

    // Line units of SM1, SM0
    output wire [1:0]  ls_on,
    output wire [1:0]  ls_go_rx,
    output wire [1:0]  ls_go_tx,
    output wire [1:0]  ls_load,
    output wire [1:0]  ls_bit,
    output wire [1:0]  ls_take,
    output wire [1:0]  ls_crc_start,
    input  wire [1:0]  ls_ev,
    input  wire [1:0]  ls_rx_bit,
    input  wire [1:0]  ls_end,
    input  wire [1:0]  ls_err,
    input  wire [1:0]  ls_crc_ok,
    input  wire [31:0] ls_crc,
    input  wire [1:0]  ls_room,

    output reg         frame_end,   // one clock
    output reg         err,         // one clock, together with frame_end
    output wire        busy
);
    reg [12:0] r_ctl;
    reg [15:0] r_len;
    reg [3:0]  r_wid;

    assign cfg_hit  = (cfg_addr[15:2] == 14'h03C0) && (cfg_addr[1:0] != 2'd3);
    assign cfg_word = !cfg_hit ? 16'd0 : cfg_addr[1] ? {12'd0, r_wid} : cfg_addr[0] ? r_len : {3'd0, r_ctl};
    always @(posedge clk or negedge rst_n) begin
        if (!rst_n)                                              r_ctl <= 13'd0;
        else if (clear)                                          r_ctl <= 13'd0;
        else if (cfg_we && cfg_hit && (cfg_addr[1:0] == 2'd0))   r_ctl <= cfg_data[12:0];
    end
    always @(posedge clk) if (cfg_we && cfg_hit && (cfg_addr[1:0] == 2'd1)) r_len <= cfg_data;
    always @(posedge clk) if (cfg_we && cfg_hit && (cfg_addr[1:0] == 2'd2)) r_wid <= cfg_data[3:0];

    wire       on    = r_ctl[0];
    wire       m     = r_ctl[1];
    wire       rx    = r_ctl[2];
    wire       msb   = r_ctl[4];
    wire [1:0] me    = {m, !m};
    assign bad    = 1'b0;           // every value of the registers is possible
    assign bad_at = 16'd0;
    assign q_sel  = r_ctl[3];
    assign r_sel  = r_ctl[3];
    assign own_tx = {r_ctl[3], !r_ctl[3]} & {2{on && !rx}};
    assign own_rx = {r_ctl[3], !r_ctl[3]} & {2{on && rx}};
    assign ls_on  = me & {2{on && live}};

    localparam [2:0] IDLE = 3'd0, WORD = 3'd1, SEND = 3'd2, WAIT = 3'd3, CRC = 3'd4, LAST = 3'd5, RECV = 3'd6, STOP = 3'd7;
    reg  [2:0]  st;
    reg  [15:0] sh;
    reg  [15:0] left;               // bits of the frame still to come
    reg  [3:0]  i;                  // bit number in the word
    reg         in_crc;             // the CRC goes out
    reg         any;                // receive: sh holds bits. transmit: the last bit is on the line
    reg         wfull;              // receive: sh is a whole word
    reg         fault;

    wire go     = on && armed && !abort && !freeze;
    wire start  = (st == IDLE) && go && (kick || !r_ctl[12]) && (rx || !q_empty);
    wire [3:0] top   = in_crc ? 4'd15 : r_wid - 4'd1;
    wire [3:0] idx   = (msb || in_crc) ? top - i : i;
    wire       w_end = in_crc ? (i == r_ctl[11:8]) : (i == top);
    wire       f_end = (r_len != 16'd0) && (left == 16'd1);

    wire send  = (st == SEND) && go && ls_room[m];
    wire tail  = (st == LAST) && go && !any && ls_ev[m];     // the last bit starts now
    wire took  = (st == RECV) && go && ls_ev[m] && !wfull;
    assign q_pop  = (st == WORD) && go && !q_empty;
    assign r_push = go && rx && any && (wfull || (st == STOP)) && !r_full;
    assign r_din  = sh;

    assign ls_go_tx     = me & {2{start && !rx}};
    assign ls_go_rx     = me & {2{start && rx}};
    assign ls_crc_start = me & {2{start && r_ctl[5]}};
    assign ls_load      = me & {2{send}};
    assign ls_bit       = me & {2{sh[idx]}};
    assign ls_take      = me & {2{took || tail}};
    assign busy         = (st != IDLE);

    wire [15:0] crc_w = m ? ls_crc[31:16] : ls_crc[15:0];

    always @(posedge clk) begin
        if (q_pop)                        sh <= q_data;
        else if ((st == CRC) && go)       sh <= crc_w ^ {16{r_ctl[7]}};
        else if (start || (go && wfull))  sh <= 16'd0;
        else if (took && !ls_end[m])      sh[idx] <= ls_rx_bit[m];
    end

    always @(posedge clk or negedge rst_n) begin
        if (!rst_n) begin
            st <= IDLE;  left <= 16'd0;  i <= 4'd0;  in_crc <= 1'b0;  any <= 1'b0;  wfull <= 1'b0;  fault <= 1'b0;
            frame_end <= 1'b0;  err <= 1'b0;
        end else if (!live || !armed || abort) begin
            st <= IDLE;  in_crc <= 1'b0;  any <= 1'b0;  wfull <= 1'b0;  fault <= 1'b0;
            frame_end <= 1'b0;  err <= 1'b0;
        end else begin
            frame_end <= 1'b0;
            err       <= 1'b0;
            if (busy && !start && ls_err[m]) fault <= 1'b1;
            if (send || (took && !ls_end[m])) begin
                left <= left - 16'd1;
                i    <= w_end ? 4'd0 : i + 4'd1;
            end
            // A whole received word leaves in one clock, or is lost
            if (go && wfull) begin
                wfull <= 1'b0;
                any   <= 1'b0;
                if (r_full) fault <= 1'b1;
            end
            case (st)
                IDLE: if (start) begin
                    st     <= rx ? RECV : WORD;
                    left   <= r_len;
                    i      <= 4'd0;
                    in_crc <= 1'b0;
                    any    <= 1'b0;
                    fault  <= 1'b0;
                end
                WORD: if (q_pop) st <= SEND;
                SEND: if (send) begin
                    if (in_crc ? w_end : (f_end || (w_end && (r_len == 16'd0) && q_empty)))
                        st <= (r_ctl[6] && !in_crc) ? WAIT : LAST;
                    else if (w_end)
                        st <= WORD;
                end
                WAIT: if (go) st <= CRC;             // the CRC now holds the last bit
                CRC: if (go) begin
                    st     <= SEND;
                    in_crc <= 1'b1;
                    i      <= 4'd0;
                end
                LAST: if (tail) any <= 1'b1;
                else if (go && ls_ev[m]) begin       // its bit time (and a stuff bit) is over
                    st        <= IDLE;
                    any       <= 1'b0;
                    frame_end <= 1'b1;
                    err       <= fault || ls_err[m];
                end
                RECV: if (took) begin
                    if (ls_end[m]) st <= STOP;
                    else begin
                        any <= 1'b1;
                        if (w_end) wfull <= 1'b1;
                        if (f_end) st <= STOP;
                    end
                end
                STOP: if (go && !wfull) begin        // a partial word, then the result
                    st        <= IDLE;
                    any       <= 1'b0;
                    frame_end <= 1'b1;
                    err       <= fault || ls_err[m] || (any && r_full) || (r_ctl[6] && !ls_crc_ok[m]);
                end
                default: st <= IDLE;
            endcase
        end
    end
endmodule
