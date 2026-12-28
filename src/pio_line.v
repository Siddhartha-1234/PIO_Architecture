// SPDX-FileCopyrightText: © 2026 Siddhartha
// SPDX-License-Identifier: Apache-2.0
//
// pio_line: the bit timer, line coder and CRC unit of one state machine.
//
// Nothing here knows a protocol. Every number is a setting of the program.
//
// Bit timer. A counter runs from 0 to BITLEN-1 system clocks and starts again.
//   At count SAMPLE it makes a "bit event". With resync on, every change of the
//   line pin puts the counter back to 0, so the sample point follows the
//   sender's clock (the chip clock itself never changes).
//
// Receive. At each bit event the line pin is sampled, NRZI is undone, and
//   stuffed bits are dropped, so there is one event per DATA bit. IN LINE,n waits
//   for n of them and shifts them in. A wrong stuff bit raises error 3.
//
// Transmit. OUT LINE,n hands over n data bits, one at a time. The next bit event puts one on
//   the pin (NRZI, and the inverse on pin+1 for a differential pair). Stuff bits
//   are inserted by themselves: the instruction then simply takes one bit time longer.
//
// Lost bits raise error 4: a received bit that nobody took in time, or a gap inside a
//   transmitted message because the next bit came too late.
//
// Bus check (v2.1, off by default). For buses with several senders (CAN). While it is on, the transmitter
//   starts each bit at count 0 and reads the line pin back at count SAMPLE, so both settings mean the same
//   as for the receiver. If the line differs from what was sent, the unit stops driving at once:
//   error 5 = a 1 was sent and a 0 came back (another sender won), error 6 = the opposite.
//   Only bits that the unit drove are compared, so the ACK slot of CAN, which the program leaves
//   alone, can be answered by a receiver. SAMPLE must be 4 or more: the pin takes 3 clocks to come back.
//
// Transmit pin (v2.1). Normally the line pin sends and receives. A transceiver has two wires: then the line pin
//   is the receive wire, and setting 11 bits 15:12 = transmit pin + 1 (pins 0..14, 0 = the line pin).
//
// HDLC stuffing (v3.1, code 3). A 0 is inserted after five 1s. A sixth received 1 raises error 3.
//
// Lease (v3.1). While ls_on is high the unit belongs to the fabric: it runs whether or not the state machine
//   does, takes its commands from the ls_ ports and ignores those of the state machine, also its reset.
//   The state machine then sees no bit events and no line errors. The unit feeds the CRC by itself:
//   with every loaded bit when sending, with every taken data bit when receiving.
//
// CRC. A serial shift register, fed with every IN LINE / OUT LINE bit in the
//   order the bits are on the wire. Polynomial, start value and residue are
//   aligned to bit 15, so any width from 1 to 16 works.

`default_nettype none

module pio_line (
    input  wire        clk,
    input  wire        rst_n,
    input  wire        clr_i,       // state machine reset: forget everything except the settings
    input  wire        rst_cfg,     // settings back to their defaults
    input  wire        en_i,        // the state machine runs

    input  wire [31:0] pins_in,
    output reg  [31:0] pin_mask,    // pins driven by the transmitter in this cycle
    output reg  [31:0] pin_val,

    // From the state machine, one-cycle strobes
    input  wire        ev_take_i,   // WAIT BIT, IN LINE or OUT LINE used the event
    input  wire        ev_forget_i, // CLEAR EVENTS
    input  wire        go_rx_i,     // LINE RX: start receiving with this bit
    input  wire        go_tx_i,     // LINE TX: start transmitting
    input  wire        tx_load_i,   // OUT LINE: the next bit to send
    input  wire        tx_bit_i,
    input  wire        crc_start_i, // CRC START
    input  wire        crc_feed_i,  // one bit for the CRC
    input  wire        crc_bit_i,
    output wire        monitor_start, monitor_feed, monitor_bit,

    // To the state machine
    output wire        ev_o,        // a bit event waits
    output reg         rx_bit,      // the data bit of that event
    output reg         line_end,    // both lines of the pair were low at that event (USB: end of packet)
    output wire        stuff_err_o,
    output wire        lost_err_o,
    output wire        bus_err_o,   // the line did not follow the transmitter
    output reg         bus_sent,    // the level it had sent
    output reg  [15:0] crc,
    output wire        crc_ok,

    // Lease to the fabric (version 3.1). The results rx_bit, line_end, crc and crc_ok are shared.
    input  wire        ls_on,
    input  wire        ls_go_rx,
    input  wire        ls_go_tx,
    input  wire        ls_load,     // hand over ls_bit for sending
    input  wire        ls_bit,
    input  wire        ls_take,     // the bit event was used
    input  wire        ls_crc_start,
    output wire        ls_ev,
    output wire        ls_err,
    output wire        ls_room,     // sending, and a bit can be loaded

    // Settings 9..14
    input  wire        cfg_we,
    input  wire [3:0]  cfg_sel,
    input  wire [15:0] cfg_data
);

    // ------------------------------------------------------------------
    // Settings
    // ------------------------------------------------------------------
    reg [15:0] bitlen;       // 9:  system clocks per bit (0 = timer off)
    reg [15:0] sample;       // 10: clock inside the bit at which it is sampled or driven
    reg [4:0]  pin;          // 11, bits 4:0   the line pin
    reg        resync;       // 11, bit 5      restart the counter on every change of the pin
    reg        fall_only;    // 11, bit 6      ... only when it falls (CAN)
    reg        nrzi;         // 11, bit 7      0 = change, 1 = no change
    reg [1:0]  stuff;        // 11, bits 9:8   0 = none, 1 = a 0 after six 1s (USB), 2 = the opposite after five equal (CAN),
                         //                3 = a 0 after five 1s (HDLC)
    reg        diff;         // 11, bit 10     pin+1 carries the inverse
    reg        check;        // 11, bit 11     compare every sent bit with the line
    reg [3:0]  tx_sel;       // 11, bits 15:12 transmit pin + 1 (0 = the line pin)
    reg [15:0] poly;         // 12: CRC polynomial, aligned to bit 15
    reg [15:0] crc_init;     // 13: CRC start value
    reg [15:0] residue;      // 14: CRC value after a correct message including its CRC

    // ------------------------------------------------------------------
    // State
    // ------------------------------------------------------------------
    reg [15:0] cnt;
    reg        tx_mode;
    reg        last;         // line level at the previous bit
    reg        lvl_d;        // line level one clock ago
    reg [2:0]  run;          // stuffing: 1s in a row (USB, HDLC) or equal bits in a row (CAN)
    reg        run_val;      // CAN: the value of those equal bits
    reg        full;         // transmit: a bit waits for its bit event
    reg        hold;
    reg        active;       // receive: inside a message. Transmit: at least one bit was handed over
    reg        gap;          // transmit: a bit time passed without a bit
    reg        driven;       // transmit: the bit that is on the line now came from this unit

    reg        ev, stuff_err, lost_err, bus_err;

    // Who commands the unit: the state machine, or the fabric that leased it
    wire en        = ls_on || en_i;
    wire clr       = clr_i && !ls_on;
    wire ev_take   = ls_on ? ls_take : ev_take_i;
    wire ev_forget = ev_forget_i && !ls_on;
    wire go_rx     = ls_on ? ls_go_rx : go_rx_i;
    wire go_tx     = ls_on ? ls_go_tx : go_tx_i;
    wire tx_load   = ls_on ? ls_load : tx_load_i;
    wire tx_bit    = ls_on ? ls_bit : tx_bit_i;
    assign monitor_start = ls_on ? ls_crc_start : crc_start_i;
    assign monitor_feed = ls_on ? (ls_load || (ls_take && ev && !line_end && !tx_mode)) : crc_feed_i;
    assign monitor_bit = ls_on ? (ls_load ? ls_bit : rx_bit) : crc_bit_i;
    wire crc_start = monitor_start;
    wire crc_feed = monitor_feed;
    wire crc_bit = monitor_bit;

    assign ev_o        = ev && !ls_on;
    assign stuff_err_o = stuff_err && !ls_on;
    assign lost_err_o  = lost_err && !ls_on;
    assign bus_err_o   = bus_err && !ls_on;
    assign ls_ev       = ev;
    assign ls_err      = stuff_err || lost_err || bus_err;
    assign ls_room     = tx_mode && !full;

    wire lvl     = pins_in[pin];
    wire lvl2    = pins_in[pin + 5'd1];
    wire changed = resync && !tx_mode && (lvl != lvl_d) && !(fall_only && lvl);
    wire timing  = en && (bitlen != 16'd0) && !changed;
    wire at_smp  = timing && (cnt == sample);
    wire at_zero = timing && (cnt == 16'd0);
    wire hit     = (tx_mode && check) ? at_zero : at_smp;

    // Transmit pin, and the comparison of the sent bit with the line
    wire [4:0] tpin = (tx_sel == 4'd0) ? pin : {1'b0, tx_sel} - 5'd1;
    wire mismatch   = at_smp && tx_mode && check && driven && !bus_err && (lvl != last);

    // Stuffing: is the bit at this event a stuff bit?
    wire stuff_now = ((stuff == 2'd1) && (run == 3'd6)) || (stuff[1] && (run == 3'd5));
    wire stuff_bit = (stuff == 2'd2) ? ~run_val : 1'b0;

    // Receive: the bit on the line
    wire se0   = diff && !lvl && !lvl2;
    wire rx_b  = nrzi ? (lvl == last) : lvl;

    // Transmit: the bit to put on the line, if any
    wire tx_now = hit && tx_mode && (stuff_now || full) && !bus_err;
    wire tx_b   = stuff_now ? stuff_bit : hold;
    wire tx_lvl = nrzi ? (tx_b ? last : ~last) : tx_b;

    always @(*) begin
        pin_mask = 32'd0;
        pin_val  = 32'd0;
        if (tx_now) begin
            pin_mask[tpin] = 1'b1;
            pin_val[tpin]  = tx_lvl;
            if (diff) begin
                pin_mask[tpin + 5'd1] = 1'b1;
                pin_val[tpin + 5'd1]  = ~tx_lvl;
            end
        end
    end

    // The run counter after bit b went over the line
    wire       b       = tx_mode ? tx_b : rx_b;
    reg  [2:0] nx_run;
    always @(*) begin
        if (stuff == 2'd2) nx_run = ((run != 3'd0) && (b == run_val) && !stuff_now) ? run + 3'd1 : 3'd1;
        else               nx_run = (b && !stuff_now) ? run + 3'd1 : 3'd0;
    end

    assign crc_ok = (crc == residue);

    always @(posedge clk or negedge rst_n) begin
        if (!rst_n) begin
            bitlen    <= 16'd0;
            sample    <= 16'd0;
            pin       <= 5'd0;
            resync    <= 1'b0;
            fall_only <= 1'b0;
            nrzi      <= 1'b0;
            stuff     <= 2'd0;
            diff      <= 1'b0;
            check     <= 1'b0;
            tx_sel    <= 4'd0;
            poly      <= 16'd0;
            crc_init  <= 16'd0;
            residue   <= 16'd0;
            cnt       <= 16'd0;
            tx_mode   <= 1'b0;
            last      <= 1'b0;
            lvl_d     <= 1'b0;
            run       <= 3'd0;
            run_val   <= 1'b0;
            full      <= 1'b0;
            hold      <= 1'b0;
            ev        <= 1'b0;
            rx_bit    <= 1'b0;
            line_end  <= 1'b0;
            stuff_err <= 1'b0;
            lost_err  <= 1'b0;
            active    <= 1'b0;
            gap       <= 1'b0;
            driven    <= 1'b0;
            bus_err   <= 1'b0;
            bus_sent  <= 1'b0;
            crc       <= 16'd0;
        end else begin
            lvl_d <= lvl;

            // Bit timer
            if (!en || changed)               cnt <= 16'd0;
            else if (cnt >= bitlen - 16'd1)   cnt <= 16'd0;
            else                              cnt <= cnt + 16'd1;
            if (bitlen == 16'd0)              cnt <= 16'd0;

            if (ev_take || ev_forget) ev <= 1'b0;
            if (tx_load) begin
                full   <= 1'b1;
                hold   <= tx_bit;
                active <= 1'b1;
                if (tx_mode && gap) lost_err <= 1'b1;
            end

            if (hit && !tx_mode) begin
                last    <= lvl;
                run     <= se0 ? 3'd0 : nx_run;
                run_val <= rx_b;
                if (se0 || !stuff_now) begin
                    ev       <= 1'b1;                 // a data bit (or the end of the packet)
                    rx_bit   <= rx_b;
                    line_end <= se0;
                    if (active && ev && !ev_take) lost_err <= 1'b1;
                    if (se0) active <= 1'b0;
                end else if (rx_b != stuff_bit) begin
                    stuff_err <= 1'b1;
                end
            end
            if (hit && tx_mode) begin
                if (tx_now) begin
                    last    <= tx_lvl;
                    run     <= nx_run;
                    run_val <= tx_b;
                end
                if (!tx_now && active && !tx_load) gap <= 1'b1;
                if (!stuff_now) begin
                    ev <= 1'b1;                       // ready for the next bit
                    if (!tx_load) full <= 1'b0;
                end
            end

            if (hit && tx_mode) driven <= tx_now;
            if (mismatch) begin
                bus_err  <= 1'b1;
                bus_sent <= last;
            end

            // An event from before this bit was handed over says nothing about it
            if (tx_load) ev <= 1'b0;

            // LINE RX / LINE TX start a message: no bits in a row yet, no old events
            if (go_rx || go_tx) begin
                tx_mode   <= go_tx;
                run       <= 3'd0;
                ev        <= 1'b0;
                full      <= 1'b0;
                stuff_err <= 1'b0;
                lost_err  <= 1'b0;
                active    <= go_rx;
                gap       <= 1'b0;
                driven    <= 1'b0;
                bus_err   <= 1'b0;
                line_end  <= 1'b0;
                // Receive starts just after the first change, so the level before it was the opposite one
                last      <= go_tx ? lvl : ~lvl;
                // After transmitting, the counter did not follow the line: this message's first change
                // has just passed, so start the bit here. (Found on the FPGA: without this, a receiver
                // that had just sent something lost the first bit of about 1 message in 10.)
                if (go_tx || tx_mode) cnt <= 16'd0;
            end

            // CRC
            if (crc_start)     crc <= crc_init;
            else if (crc_feed) crc <= {crc[14:0], 1'b0} ^ ((crc[15] ^ crc_bit) ? poly : 16'd0);

            if (clr) begin
                cnt       <= 16'd0;
                tx_mode   <= 1'b0;
                run       <= 3'd0;
                full      <= 1'b0;
                ev        <= 1'b0;
                line_end  <= 1'b0;
                stuff_err <= 1'b0;
                lost_err  <= 1'b0;
                active    <= 1'b0;
                gap       <= 1'b0;
                driven    <= 1'b0;
                bus_err   <= 1'b0;
                crc       <= 16'd0;
            end

            if (cfg_we) begin
                case (cfg_sel)
                    4'd9:  bitlen <= cfg_data;
                    4'd10: sample <= cfg_data;
                    4'd11: begin
                        pin       <= cfg_data[4:0];
                        resync    <= cfg_data[5];
                        fall_only <= cfg_data[6];
                        nrzi      <= cfg_data[7];
                        stuff     <= cfg_data[9:8];
                        diff      <= cfg_data[10];
                        check     <= cfg_data[11];
                        tx_sel    <= cfg_data[15:12];
                    end
                    4'd12: poly     <= cfg_data;
                    4'd13: crc_init <= cfg_data;
                    4'd14: residue  <= cfg_data;
                    default: ;
                endcase
            end
            if (rst_cfg) begin
                bitlen    <= 16'd0;
                sample    <= 16'd0;
                pin       <= 5'd0;
                resync    <= 1'b0;
                fall_only <= 1'b0;
                nrzi      <= 1'b0;
                stuff     <= 2'd0;
                diff      <= 1'b0;
                check     <= 1'b0;
                tx_sel    <= 4'd0;
                poly      <= 16'd0;
                crc_init  <= 16'd0;
                residue   <= 16'd0;
            end
        end
    end

endmodule
