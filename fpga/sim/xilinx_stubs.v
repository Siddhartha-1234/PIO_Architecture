// Simulation-only stand-ins for the Xilinx clock primitives (Icarus has no Xilinx library).
// MMCME2_BASE: here it makes the output clock from the parameters (100 MHz x 9 / 18.75 = 48 MHz).
`timescale 1ns / 1ps

module MMCME2_BASE #(
    parameter real    CLKIN1_PERIOD    = 10.0,
    parameter integer DIVCLK_DIVIDE    = 1,
    parameter real    CLKFBOUT_MULT_F  = 10.0,
    parameter real    CLKOUT0_DIVIDE_F = 20.0
) (
    input  wire CLKIN1,
    input  wire CLKFBIN,
    output wire CLKFBOUT,
    output reg  CLKOUT0,
    output reg  LOCKED,
    input  wire PWRDWN,
    input  wire RST
);
    integer n = 0;
    initial begin CLKOUT0 = 1'b0; LOCKED = 1'b0; end
    always @(posedge CLKIN1) begin
        n = n + 1;
        if (n == 40) LOCKED <= 1'b1;
    end
    always #(CLKIN1_PERIOD * CLKOUT0_DIVIDE_F / CLKFBOUT_MULT_F / 2.0) CLKOUT0 = ~CLKOUT0;
    assign CLKFBOUT = CLKIN1;
endmodule

module BUFG (input wire I, output wire O);
    assign O = I;
endmodule
