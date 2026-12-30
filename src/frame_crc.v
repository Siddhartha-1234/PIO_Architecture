// SPDX-License-Identifier: Apache-2.0
// V3.2 shared serial monitor. It has no pin drivers and consumes no FIFO.
// Sample one accepted PIO/line bit, or synchronized GPIO data on a clock edge.
// CRC polynomials, seeds and expected remainders are left aligned in 32 bits.
`default_nettype none
module frame_crc (
    input wire clk, rst_n, clear, cfg_we,
    input wire [15:0] cfg_addr, cfg_data,
    output wire cfg_hit, bad,
    output wire [15:0] bad_at,
    output reg [15:0] cfg_word,
    input wire armed, abort, pause, zero,
    input wire [12:0] view, view_old,
    // Source 3 takes the protected bits from the same Manchester encoder.
    input wire tx_feed, tx_bit,
    output wire tx_enable,
    output wire [15:0] tx_length,
    output wire [31:0] tx_result,
    input wire [1:0] feed, serial_bit, start,
    output reg [31:0] sm_frac,
    output reg sync_event, done_event, error_event
);
    reg [15:0] ctrl, pattern, mask, length;
    reg [31:0] poly, seed, residue;
    reg [31:0] crc;
    reg [14:0] history;
    reg [15:0] count;
    reg [3:0] fill;
    reg synced, done, wrong;
    wire [3:0] index = cfg_addr[3:0];
    assign cfg_hit = cfg_addr[15:4] == 12'h100;
    wire [3:0] pin_d = ctrl[8:5], pin_c = ctrl[12:9];
    wire external = ctrl[3:2] == 2'd2;
    wire sm = ctrl[2];
    wire serial_tx = ctrl[3:2] == 3;
    assign tx_enable = ctrl[0] && serial_tx;
    assign tx_result = crc;
    assign tx_length = length;
    wire invalid = (length == 0) || (serial_tx && ctrl[1]) || (ctrl[15:13] != 0) ||
                   (external && ((pin_d > 12) || (pin_c > 12) || (pin_d == pin_c)));
    assign bad = ctrl[0] && invalid;
    assign bad_at = (length == 0) ? 16'h1005 : 16'h1002;
    wire [15:0] pins = {3'd0, view}, previous = {3'd0, view_old};
    wire sample_pin = (pins[pin_c] != previous[pin_c]) && (previous[pin_c] == ctrl[4]);
    // Register the monitor tap only. The SM and line unit still consume a
    // bit each clock. Keep START, valid and data aligned across a pause.
    reg tap_start, tap_valid, tap_bit;
    always @(posedge clk or negedge rst_n) begin
        if (!rst_n) begin
            tap_start <= 0;
            tap_valid <= 0;
            tap_bit <= 0;
        end else if (clear || abort || zero || !armed || !ctrl[0]) begin
            tap_start <= 0;
            tap_valid <= 0;
            tap_bit <= 0;
        end else if (!pause) begin
            tap_start <= start[sm];
            tap_valid <= feed[sm];
            tap_bit <= serial_bit[sm];
        end
    end
    wire sample = serial_tx ? tx_feed : external ? sample_pin : tap_valid;
    wire bit_in = serial_tx ? tx_bit : external ? pins[pin_d] : tap_bit;
    wire [15:0] shifted = {history, bit_in};
    wire [31:0] updated = {crc[30:0],1'b0} ^ ((crc[31] ^ bit_in) ? poly : 32'd0);
    wire restart = !serial_tx && !external && tap_start;

    always @(*) begin
        case (index)
            0: cfg_word = sm_frac[15:0];
            1: cfg_word = sm_frac[31:16];
            2: cfg_word = ctrl;
            3: cfg_word = pattern;
            4: cfg_word = mask;
            5: cfg_word = length;
            6: cfg_word = poly[15:0];
            7: cfg_word = poly[31:16];
            8: cfg_word = seed[15:0];
            9: cfg_word = seed[31:16];
            10: cfg_word = residue[15:0];
            11: cfg_word = residue[31:16];
            12: cfg_word = crc[15:0];
            13: cfg_word = crc[31:16];
            14: cfg_word = {13'd0,wrong,done,synced};
            default: cfg_word = count;
        endcase
    end
    always @(posedge clk or negedge rst_n) begin
        if (!rst_n) begin
            sm_frac <= 0; ctrl <= 0; pattern <= 0; mask <= 0; length <= 0;
            poly <= 0; seed <= 0; residue <= 0;
        end else if (clear) begin
            sm_frac <= 0; ctrl <= 0; pattern <= 0; mask <= 0; length <= 0;
            poly <= 0; seed <= 0; residue <= 0;
        end else if (cfg_we && cfg_hit) begin
            case (index)
                0: sm_frac[15:0] <= cfg_data;
                1: sm_frac[31:16] <= cfg_data;
                2: ctrl <= cfg_data;
                3: pattern <= cfg_data;
                4: mask <= cfg_data;
                5: length <= cfg_data;
                6: poly[15:0] <= cfg_data;
                7: poly[31:16] <= cfg_data;
                8: seed[15:0] <= cfg_data;
                9: seed[31:16] <= cfg_data;
                10: residue[15:0] <= cfg_data;
                11: residue[31:16] <= cfg_data;
                default: ;
            endcase
        end
    end

    // ARM initializes the monitor. Keep the result stable after DONE until
    // the next arm or a CRC START from the selected engine.
    always @(posedge clk or negedge rst_n) begin
        if (!rst_n) begin
            crc <= 0; history <= 0; count <= 0; fill <= 0;
            synced <= 0; done <= 0; wrong <= 0;
            sync_event <= 0; done_event <= 0; error_event <= 0;
        end else begin
            sync_event <= 0; done_event <= 0; error_event <= 0;
            if (clear || abort || zero || !ctrl[0] || (armed && restart && !pause)) begin
                crc <= seed; history <= 0; count <= 0; fill <= 0;
                synced <= ctrl[0] && !ctrl[1] && !clear && !abort;
                done <= 0; wrong <= 0;
            end else if (armed && !pause && !done && sample) begin
                if (!synced) begin
                    history <= shifted[14:0];
                    if (fill != 15) fill <= fill + 1'b1;
                    else if (((shifted ^ pattern) & mask) == 0) begin
                        synced <= 1; sync_event <= 1;
                    end
                end else begin
                    crc <= updated;
                    count <= count + 1'b1;
                    if (count == length - 1'b1) begin
                        done <= 1; done_event <= 1;
                        wrong <= !serial_tx && updated != residue;
                        error_event <= !serial_tx && updated != residue;
                    end
                end
            end
        end
    end
endmodule
