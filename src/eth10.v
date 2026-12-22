// SPDX-FileCopyrightText: © 2026 Siddhartha
// SPDX-License-Identifier: Apache-2.0
//
// eth10: 10BASE-T transmitter and receiver, full duplex, for a 60 MHz clock (one bit = 6 clocks). docs/ethernet.md.
//
// TX queue, per frame: {5'd0, bytes[10:0]} (1..1514, without FCS), then the bytes, low byte of a word first. The block adds
// preamble, SFD, zeros up to 60 bytes, FCS, end of frame (TP_IDL) and the gap of 96 bits.
// RX queue, per frame: the bytes after the SFD with the FCS, then one status word
//   {good, overflow, FCS or alignment wrong, length not 64..1518, a frame was missed before this word was written, bytes[10:0]}.
//
// 0E00  0 transmit on, 1 receive on, 2 receive pin inverted, 3 every frame waits for a kick, 4 TX queue, 5 RX queue
// 0E01  4:0 pin TX+, 9:5 pin TX-, 13:10 receive input (index of raw: 0-7 pins 0-7, 8-12 pins 15-19)

`default_nettype none

module eth10 #(
    parameter LT = 20               // link pulse period = 2^LT clocks (17.5 ms), time limit of the link = 6 of them
) (
    input  wire        clk,
    input  wire        rst_n,
    input  wire        clear,
    input  wire        cfg_we,
    input  wire [15:0] cfg_addr,
    /* verilator lint_off UNUSEDSIGNAL */
    input  wire [15:0] cfg_data,
    /* verilator lint_on UNUSEDSIGNAL */
    output wire        cfg_hit,
    output wire [15:0] cfg_word,
    output wire        bad,
    output wire [15:0] bad_at,

    input  wire        live,        // committed: pins driven, link pulses run
    input  wire        armed,       // new frames may start (both directions)
    /* verilator lint_off SYMRSVDWORD */
    input  wire        abort,       // one clock: both outputs low, frame and its rest forgotten
    /* verilator lint_on SYMRSVDWORD */
    input  wire        freeze,      // no new frame starts; a running one is finished
    input  wire        zero,        // clears the sticky flags and the frame counter
    input  wire        kick,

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

    output wire [1:0]  p_used,      // 0 = TX+, 1 = TX-
    output wire [9:0]  p_pin,
    output reg  [1:0]  p_val,
    output wire [1:0]  p_od,
    input  wire [12:0] raw,         // synchronised inputs BEFORE the glitch filter

    output wire        frame_end,   // P: a received frame is complete, its status word is written now
    output wire        err,         // P: bad frame received, underrun or impossible length
    output wire        busy,        // a frame is being sent
    output reg         link_ok,
    output wire [15:0] status
);
    // ------------------------------------------------------------------ registers
    reg [5:0]  mode;
    reg [13:0] pins;
    wire hit0 = (cfg_addr == 16'h0E00);
    wire hit1 = (cfg_addr == 16'h0E01);
    assign cfg_hit  = hit0 || hit1;
    assign cfg_word = hit0 ? {10'd0, mode} : hit1 ? {2'd0, pins} : 16'd0;
    always @(posedge clk or negedge rst_n) begin
        if (!rst_n) begin
            mode <= 6'd0;
            pins <= 14'd0;
        end else begin
            if (clear)                mode <= 6'd0;
            else if (cfg_we && hit0)  mode <= cfg_data[5:0];
            if (cfg_we && hit1)       pins <= cfg_data[13:0];
        end
    end
    wire tx_en = mode[0];
    wire rx_en = mode[1];
    assign bad    = (tx_en && (pins[4:0] == pins[9:5] || pins[4:0] >= 5'd15 || pins[9:5] >= 5'd15)) ||
                    (rx_en && pins[13:10] > 4'd12);
    assign bad_at = bad ? 16'h0E01 : 16'd0;
    assign q_sel  = mode[4];
    assign r_sel  = mode[5];
    assign own_tx = {tx_en && q_sel, tx_en && !q_sel};
    assign own_rx = {rx_en && r_sel, rx_en && !r_sel};
    assign p_used = {2{tx_en}};
    assign p_pin  = pins[9:0];
    assign p_od   = 2'b00;

    // ------------------------------------------------------------------ slow counter: link pulses and link time limit
    reg [LT-1:0] slow;
    wire slow_tick = &slow;
    always @(posedge clk or negedge rst_n) begin
        if (!rst_n)     slow <= {LT{1'b0}};
        else if (!live) slow <= {LT{1'b0}};
        else            slow <= slow + {{(LT-1){1'b0}}, 1'b1};
    end

    // ------------------------------------------------------------------ transmitter
    localparam [2:0] T_IDLE = 3'd0, T_PRE = 3'd1, T_DATA = 3'd2, T_FCS = 3'd3, T_END = 3'd4, T_GAP = 3'd5, T_LINK = 3'd6;
    reg [2:0]  ts;
    reg [2:0]  tph;                 // clock in the bit, 0..5
    reg [6:0]  tn;                  // bits left in this state, minus 1
    reg [9:0]  tw;                  // words of the frame still in the queue (or to come)
    reg        todd;                // the last of them holds one byte
    reg [4:0]  tmin;                // words left to the minimum of 30
    reg [15:0] tsh;
    reg [31:0] tcrc;
    reg        drain;               // after an underrun: throw the rest of the frame away
    reg        stop;                // impossible length word: the queue is out of step, wait for abort
    reg        under;               // sticky
    reg        go;
    reg        drain_fcs;           // spoil the FCS of this frame
    reg        link_due;

    wire tx_on    = live && tx_en;
    wire tick     = (tph == 3'd5);
    wire tend     = tick && (tn == 7'd0);
    wire t_start  = tx_on && armed && !freeze && (ts == T_IDLE) && !drain && !stop && !q_empty && (go || !mode[3]);
    wire len_ok   = (q_data != 16'd0) && (q_data <= 16'd1514);
    wire t_more   = (tw != 10'd0) || (tmin != 5'd0);
    wire t_next   = tend && (ts == T_PRE || (ts == T_DATA && t_more));       // the next word starts
    wire t_take   = t_next && (tw != 10'd0) && !q_empty;
    wire t_under  = t_next && (tw != 10'd0) && q_empty;
    wire t_throw  = drain && !q_empty && tx_on;
    wire t_one    = (tw == 10'd1) && todd;                                   // only the low byte counts
    assign q_pop  = !abort && (t_start || t_take || t_throw);

    reg tbit;
    always @(*) begin
        case (ts)
            T_PRE:   tbit = tn[0] || (tn == 7'd0);                           // 1010...1011
            T_DATA:  tbit = tsh[0];
            default: tbit = ~tcrc[31] ^ drain_fcs;                           // T_FCS
        endcase
    end

    always @(posedge clk or negedge rst_n) begin
        if (!rst_n) begin
            ts <= T_IDLE; tph <= 3'd0; tn <= 7'd0; tw <= 10'd0; todd <= 1'b0; tmin <= 5'd0;
            tsh <= 16'd0; tcrc <= 32'd0; drain <= 1'b0; stop <= 1'b0; under <= 1'b0; go <= 1'b0;
            link_due <= 1'b0; drain_fcs <= 1'b0; p_val <= 2'b00;
        end else begin
            // line: high = 01, low = 10, idle = 00
            if (!tx_on || abort) p_val <= 2'b00;
            else case (ts)
                T_PRE, T_DATA, T_FCS: p_val <= ((tph < 3'd3) ^ tbit) ? 2'b01 : 2'b10;
                T_END, T_LINK:        p_val <= 2'b01;
                default:              p_val <= 2'b00;
            endcase

            if (zero)         under <= 1'b0;
            else if (t_under) under <= 1'b1;
            if (kick)                      go <= 1'b1;
            else if (t_start || !live)     go <= 1'b0;
            if (!tx_on)                    link_due <= 1'b0;
            else if (slow_tick)            link_due <= 1'b1;
            else if (ts == T_LINK)         link_due <= 1'b0;

            if (t_start) begin
                tw   <= q_data[10:1] + {9'd0, q_data[0]};
                todd <= q_data[0];
            end else if (t_take || t_throw) tw <= tw - 10'd1;

            if (t_take)      tsh <= {t_one ? 8'd0 : q_data[15:8], q_data[7:0]};
            else if (t_next) tsh <= 16'd0;                                   // padding
            else if (tick)   tsh <= {1'b0, tsh[15:1]};

            if (ts == T_PRE)                               tcrc <= 32'hFFFFFFFF;
            else if (tick && (ts == T_DATA || ts == T_FCS))
                tcrc <= {tcrc[30:0], 1'b0} ^ ((ts == T_DATA && (tcrc[31] ^ tsh[0])) ? 32'h04C11DB7 : 32'd0);

            tph <= (ts == T_IDLE || tick) ? 3'd0 : tph + 3'd1;
            if (tick) tn <= tn - 7'd1;
            case (ts)
                T_IDLE:
                    if (t_start) begin
                        if (len_ok) begin ts <= T_PRE; tn <= 7'd63; tmin <= 5'd30; drain_fcs <= 1'b0; end
                        else        stop <= 1'b1;
                    end else if (link_due) begin ts <= T_LINK; tn <= 7'd0; end
                T_PRE, T_DATA:
                    if (t_under) begin ts <= T_FCS; tn <= 7'd31; drain <= 1'b1; drain_fcs <= 1'b1; end
                    else if (t_next) begin
                        ts <= T_DATA;
                        tn <= (t_one && tmin == 5'd0) ? 7'd7 : 7'd15;
                        if (tmin != 5'd0) tmin <= tmin - 5'd1;
                    end else if (tend) begin ts <= T_FCS; tn <= 7'd31; end
                T_FCS:   if (tend) begin ts <= T_END; tn <= 7'd2; end
                T_END:   if (tend) begin ts <= T_GAP; tn <= 7'd92; end       // 3 + 93 = 96 bits
                T_LINK:  if (tend) begin ts <= T_GAP; tn <= 7'd92; end
                default: if (tend) ts <= T_IDLE;
            endcase
            if (drain && (tw == 10'd0 || (t_throw && tw == 10'd1))) drain <= 1'b0;
            if (!tx_on || abort) begin
                ts <= abort && tx_on ? T_GAP : T_IDLE;
                tph <= 3'd0; tn <= 7'd92; tw <= 10'd0; drain <= 1'b0; stop <= 1'b0; go <= 1'b0;
            end
        end
    end
    assign busy = (ts == T_PRE) || (ts == T_DATA) || (ts == T_FCS) || (ts == T_END);

    // ------------------------------------------------------------------ receiver: clock recovery
    // Every bit has an edge in its middle. Count from the last one: an edge after 1-4 clocks is the boundary between two
    // bits, one after 5-9 is the next middle, and the new level is the bit. 10 clocks without: the line is quiet.
    reg        rx0, rx1;
    reg [3:0]  rcnt;
    reg [1:0]  redges;
    wire rx_on    = live && rx_en;
    wire r_edge   = (rx0 != rx1);
    wire r_idle   = (rcnt == 4'd10);
    wire r_bit    = r_edge && (rcnt >= 4'd5);
    wire r_lost   = (rcnt == 4'd9) && !r_edge;
    wire r_linkp  = r_lost && (redges == 2'd2);
    always @(posedge clk or negedge rst_n) begin
        if (!rst_n) begin
            rx0 <= 1'b0; rx1 <= 1'b0; rcnt <= 4'd10; redges <= 2'd0;
        end else if (!rx_on) begin
            rx0 <= 1'b0; rx1 <= 1'b0; rcnt <= 4'd10; redges <= 2'd0;
        end else begin
            rx0 <= ((pins[13:10] <= 4'd12) ? raw[pins[13:10]] : 1'b0) ^ mode[2];
            rx1 <= rx0;
            if (r_bit)        rcnt <= 4'd1;
            else if (!r_idle) rcnt <= rcnt + 4'd1;
            if (r_bit)        redges <= r_idle ? 2'd1 : (redges == 2'd3) ? 2'd3 : redges + 2'd1;
        end
    end

    // ------------------------------------------------------------------ receiver: frame
    localparam [1:0] R_HUNT = 2'd0, R_DATA = 2'd1, R_TAIL = 2'd2, R_STAT = 2'd3;
    reg [1:0]  rs;
    reg [15:0] rsh;
    reg [31:0] rcrc;
    reg [3:0]  rb;                  // bit in the word
    reg [10:0] rn;                  // bytes
    reg        rword;               // a word is complete in rsh
    reg        rovf, rmiss;
    reg        rsync;                // this burst had its SFD: 55 D5 in its data is no new frame
    wire [15:0] rsh_n  = {rx0, rsh[15:1]};
    wire        r_sfd  = r_bit && !r_idle && (rsh_n == 16'hD555) && !rsync;
    wire        r_crcok = (rcrc == 32'hC704DD7B) && (rb[2:0] == 3'd0);
    wire        r_lenok = (rn >= 11'd64) && (rn <= 11'd1518);
    wire [15:0] r_stat  = {r_crcok && r_lenok && !rovf, rovf, !r_crcok, !r_lenok, rmiss, rn};
    assign r_push = !abort && !r_full && ((rs == R_DATA && rword && !rovf) || rs == R_TAIL || rs == R_STAT);
    assign r_din  = (rs == R_STAT) ? r_stat : (rs == R_TAIL) ? {8'd0, rsh[15:8]} : rsh;
    assign frame_end = r_push && (rs == R_STAT);
    always @(posedge clk or negedge rst_n) begin
        if (!rst_n) begin
            rs <= R_HUNT; rsh <= 16'd0; rcrc <= 32'd0; rb <= 4'd0; rn <= 11'd0; rword <= 1'b0; rovf <= 1'b0; rmiss <= 1'b0;
            rsync <= 1'b0;
        end else begin
            rword <= 1'b0;
            rsync <= (rsync || r_sfd) && !r_lost && rx_on;
            if (r_bit) rsh <= rsh_n;
            case (rs)
                R_HUNT: if (r_sfd && armed) begin
                    rs <= R_DATA; rcrc <= 32'hFFFFFFFF; rb <= 4'd0; rn <= 11'd0; rovf <= 1'b0;
                end
                R_DATA: begin
                    if (rword && r_full) rovf <= 1'b1;
                    if (r_bit) begin
                        rcrc  <= {rcrc[30:0], 1'b0} ^ ((rcrc[31] ^ rx0) ? 32'h04C11DB7 : 32'd0);
                        rb    <= rb + 4'd1;
                        rword <= (rb == 4'd15);
                        if (rb[2:0] == 3'd7 && rn != 11'd2047) rn <= rn + 11'd1;
                    end else if (r_lost) rs <= (rb[3] && !rovf) ? R_TAIL : R_STAT;
                end
                R_TAIL: begin                                   // the last, odd byte
                    if (r_full) rovf <= 1'b1;
                    rs <= R_STAT;
                end
                default: if (r_push) begin                      // the status word waits for a place
                    rs    <= R_HUNT;
                    rmiss <= 1'b0;
                end
            endcase
            if ((rs == R_STAT || rs == R_TAIL) && r_sfd) rmiss <= 1'b1;
            if (!rx_on || abort) begin rs <= R_HUNT; rmiss <= 1'b0; end
        end
    end

    // ------------------------------------------------------------------ link and status
    reg [2:0] quiet;                // slow ticks without a sign of the partner
    reg       seen1;
    reg       badrx, badovf;
    reg [3:0] frames;
    wire      alive = r_linkp || r_sfd;
    always @(posedge clk or negedge rst_n) begin
        if (!rst_n) begin
            quiet <= 3'd0; seen1 <= 1'b0; link_ok <= 1'b0; badrx <= 1'b0; badovf <= 1'b0; frames <= 4'd0;
        end else begin
            if (!rx_on) begin
                quiet <= 3'd0; seen1 <= 1'b0; link_ok <= 1'b0;
            end else if (alive) begin                           // the second sign in time makes the link good
                quiet <= 3'd0; seen1 <= 1'b1; link_ok <= seen1;
            end else if (slow_tick) begin
                if (quiet == 3'd5) begin seen1 <= 1'b0; link_ok <= 1'b0; end
                else quiet <= quiet + 3'd1;
            end
            if (zero) begin
                badrx <= 1'b0; badovf <= 1'b0; frames <= 4'd0;
            end else if (frame_end) begin
                frames <= frames + 4'd1;
                if (!r_stat[15]) badrx <= 1'b1;
                if (rovf || rmiss) badovf <= 1'b1;
            end
        end
    end
    assign err    = t_under || (t_start && !len_ok) || (frame_end && !r_stat[15]);
    assign status = {link_ok, !r_idle, busy, under, stop, badrx, badovf, drain, 4'd0, frames};
endmodule
