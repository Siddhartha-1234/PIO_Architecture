# SPDX-License-Identifier: Apache-2.0
"""Trial 15 A: writes a copy of src/ in which the host can push words over four wires. The submission sources stay untouched.

    1C sm {hi lo}...     command and sm on MOSI as always; then 4 bits per SCK, high nibble first:
                         MOSI = bit 0 (4), uio[7:5] (pins 5, 6, 7) = bits 1..3 (5..7). One word = 4 SCK clocks.
    MISO during word n   4 bits: places left before word n. 0 = word n is refused, and with it the rest of the transaction.
Pins 5 to 7 are leased only while CS_n is low and the command is 1C. The pin unit then releases them, and a V3 image that owns
one of them blocks the command (it is ignored and raises the conflict flag). CS_n high, a reset or a cut-off frame end the lease.

usage: make_quad.py SRC DST
"""

import os
import shutil
import sys

src, dst = sys.argv[1:3]
shutil.copytree(src, dst, dirs_exist_ok=True)


def edit(name, pairs):
    p = os.path.join(dst, name)
    s = open(p, encoding="utf-8").read()
    for a, b in pairs:
        assert s.count(a) == 1, (name, s.count(a), a[:70])
        s = s.replace(a, b)
    open(p, "w", encoding="utf-8", newline="\n").write(s)


edit("spi_host.v", [
    ("    output reg  [1:0]           irq_clr,\n", """    output reg  [1:0]           irq_clr,

    // Quad write (command 1C)
    input  wire [2:0]           q_in,           // data wires 1 to 3
    input  wire                 q_free,         // no one owns these pins
    output wire                 q_lease,        // the pin unit must release them
"""),
    ("    reg [1:0] mosi_s;\n", "    reg [1:0] mosi_s;\n    reg [2:0] q_s0, q_s1;\n"),
    ("            mosi_s <= 2'b00;\n", "            mosi_s <= 2'b00;\n            q_s0   <= 3'd0;\n            q_s1   <= 3'd0;\n"),
    ("            mosi_s <= {mosi_s[0], mosi};\n", "            mosi_s <= {mosi_s[0], mosi};\n            q_s0   <= q_in;\n            q_s1   <= q_s0;\n"),
    ("    // Commands 10 to 16: number of the last byte", """    // Command 1C: from the third byte on, four bits per SCK. Its own small state, the normal parser only sees two bytes
    reg         q_on, q_stop;
    reg  [1:0]  q_n;
    reg  [11:0] q_sh;
    reg  [3:0]  q_ans;
    reg         q_new;                          // the next falling edge starts the answer for a new word
    wire        q_cmd  = (cmd == 8'h1C) && (byte_idx == 3'd1);
    wire        q_deny = !q_free;
    reg  [3:0]  q_room;                         // places in the queue of b1
    integer     qk;
    always @(*) begin
        q_room = 4'd0;
        for (qk = 0; qk < NUM_SM; qk = qk + 1)
            if (b1_onehot[qk] && !tx_block[qk]) q_room = 4'd8 - txq_level[qk*4 +: 4];
    end
    wire [15:0] q_word = {q_sh, q_s1, mosi_bit};
    wire        q_last = q_on && sck_rise && (q_n == 2'd3);
    reg         q_ok;                           // the word that is coming in now has a place
    assign q_lease = q_on;
    always @(posedge clk or negedge rst_n) begin
        if (!rst_n) begin
            q_on   <= 1'b0;
            q_stop <= 1'b0;
            q_n    <= 2'd0;
            q_sh   <= 12'd0;
            q_ans  <= 4'd0;
            q_new  <= 1'b0;
            q_ok   <= 1'b0;
        end else if (!selected) begin
            q_on   <= 1'b0;
            q_stop <= 1'b0;
            q_n    <= 2'd0;
            q_new  <= 1'b0;
        end else begin
            if (byte_done && q_cmd && !q_deny) begin
                q_on  <= 1'b1;
                q_new <= 1'b1;
            end
            if (q_on && sck_rise) begin
                q_n  <= q_n + 2'd1;
                q_sh <= q_word[11:0];
                if (q_n == 2'd3) q_new <= 1'b1;
            end
            if (q_on && sck_fall) begin
                q_new <= 1'b0;
                q_ans <= q_new ? (q_stop ? 4'd0 : q_room) : {q_ans[2:0], 1'b0};
                if (q_new) begin
                    q_ok <= (q_room != 4'd0) && !q_stop;
                    if (q_room == 4'd0) q_stop <= 1'b1;
                end
            end
        end
    end

    // Commands 10 to 16: number of the last byte"""),
    ("assign miso = selected ? tx_shift[7] : attn;", "assign miso = !selected ? attn : q_on ? q_ans[3] : tx_shift[7];"),
    ("    wire       byte_done = sck_rise && (bit_cnt == 3'd7);", "    wire       byte_done = sck_rise && (bit_cnt == 3'd7) && !q_on;"),
    ("    wire       is_x   = (cmd[7:4] != 4'd0);", "    wire       is_x   = (cmd[7:4] != 4'd0) && (cmd != 8'h1C);"),
    ("                if (((cmd == 8'h05) || (cmd == 8'h0B)) && (byte_idx == 3'd1)) denied <= |(rd_sm_onehot & rx_block);",
     "                if (((cmd == 8'h05) || (cmd == 8'h0B)) && (byte_idx == 3'd1)) denied <= |(rd_sm_onehot & rx_block);\n"
     "                if (q_cmd && q_deny) denied <= 1'b1;"),
    ("            if (x_go) begin                         // commands 10, 12", """            if (q_last && q_ok) begin               // command 1C: a whole word
                txq_push <= b1_onehot;
                txq_data <= q_word;
            end
            if (x_go) begin                         // commands 10, 12"""),
])
s = open(os.path.join(dst, "spi_host.v"), encoding="utf-8").read()
# q_on is used in byte_done above its declaration
s = s.replace("    wire [7:0] rx_byte = {shift_in, mosi_bit};", "    reg        q_on;            // command 1C: the four-wire part has begun\n    reg  [3:0] q_ans;\n    wire [7:0] rx_byte = {shift_in, mosi_bit};", 1)
s = s.replace("    reg         q_on, q_stop;\n", "    reg         q_stop;\n", 1).replace("    reg  [11:0] q_sh;\n    reg  [3:0]  q_ans;\n", "    reg  [11:0] q_sh;\n", 1)
open(os.path.join(dst, "spi_host.v"), "w", encoding="utf-8", newline="\n").write(s)

edit("tt_um_SiddMadeUp_pio.v", [
    ("        .irq_clr   (host_irq_clr),\n", "        .irq_clr   (host_irq_clr),\n        .q_in      (uio_in[7:5]),\n        .q_free    (own[7:5] == 3'd0),\n        .q_lease   (q_lease),\n"),
    ("    wire [7:0]           own_oe;\n", "    wire [7:0]           own_oe;\n    wire                 q_lease;\n    wire [7:0]           pad_oe;\n    assign uio_oe = pad_oe & ~{{3{q_lease}}, 5'd0};\n"),
    ("        .uio_oe   (uio_oe)\n", "        .uio_oe   (pad_oe)\n"),
])
