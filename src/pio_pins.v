// SPDX-FileCopyrightText: © 2026 Siddhartha
// SPDX-License-Identifier: Apache-2.0
//
// pio_pins: maps the 20 protocol pins to the Tiny Tapeout pins.
//
//   pin  0..7   = uio[0..7]   in or out (direction set by the program)
//   pin  8..14  = uo[0..6]    output only
//   pin 15..19  = ui[3..7]    input only
//
// ui[0..2] and uo[7] belong to the SPI host interface, not to this unit.
//
// It holds one output-value register and one direction register for all pins.
// Every state machine can write any pin. If two write the same pin in the
// same cycle, the higher-numbered state machine wins.
//
// Inputs from outside the chip pass through a 2-flop synchroniser.

`default_nettype none

module pio_pins #(
    parameter NUM_SM = 2
) (
    input  wire                 clk,
    input  wire                 rst_n,
    input  wire                 clr,       // 1 = all outputs low, all pins 0-7 released

    // Write requests from the state machines (32 virtual pins each)
    input  wire [NUM_SM*32-1:0] pin_mask,
    input  wire [NUM_SM*32-1:0] pin_val,
    input  wire [NUM_SM*32-1:0] dir_mask,
    input  wire [NUM_SM*32-1:0] dir_val,

    // Pin values for the state machines to read
    output wire [31:0]          pins_in,
    output wire [12:0]          pins_chg,  // inputs that changed in this cycle: [7:0] pins 0-7, [12:8] pins 15-19

    // Tiny Tapeout pins
    input  wire [4:0]           ui_hi,     // ui[7:3]
    input  wire [7:0]           uio_in,
    output wire [6:0]           uo_pins,   // uo[6:0]
    output wire [7:0]           uio_out,
    output wire [7:0]           uio_oe
);

    reg [19:0] pin_out;     // the value each pin drives
    reg [19:0] pin_dir;     // 1 = drive (only used for pins 0..7)

    // Merge the write requests. Later (higher) state machines override earlier ones.
    reg [31:0] nx_out, nx_dir;
    integer    s;
    always @(*) begin
        nx_out = {12'd0, pin_out};
        nx_dir = {12'd0, pin_dir};
        for (s = 0; s < NUM_SM; s = s + 1) begin
            nx_out = (nx_out & ~pin_mask[s*32 +: 32]) | (pin_val[s*32 +: 32] & pin_mask[s*32 +: 32]);
            nx_dir = (nx_dir & ~dir_mask[s*32 +: 32]) | (dir_val[s*32 +: 32] & dir_mask[s*32 +: 32]);
        end
    end

    // Input synchroniser: uio[7:0] and ui[7:3]
    reg [12:0] sync1, sync2, sync3;

    always @(posedge clk or negedge rst_n) begin
        if (!rst_n) begin
            pin_out <= 20'd0;
            pin_dir <= 20'd0;
            sync1   <= 13'd0;
            sync2   <= 13'd0;
            sync3   <= 13'd0;
        end else begin
            pin_out <= clr ? 20'd0 : nx_out[19:0];
            pin_dir <= clr ? 20'd0 : nx_dir[19:0];
            sync1   <= {ui_hi, uio_in};
            sync2   <= sync1;
            sync3   <= sync2;
        end
    end

    // What the state machines read:
    //   0..7 = uio pads, 8..14 = our own uo outputs, 15..19 = ui[3..7], 20..31 = 0
    assign pins_in = {12'd0, sync2[12:8], pin_out[14:8], sync2[7:0]};

    assign pins_chg = sync2 ^ sync3;

    assign uo_pins = pin_out[14:8];
    assign uio_out = pin_out[7:0];
    assign uio_oe  = pin_dir[7:0];

endmodule
