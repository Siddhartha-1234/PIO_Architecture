`timescale 1ns/1ps
module board_tb;
    reg clk=0,btnC=1,cs=1,sck=0,mosi=0,rx=1;
    always #5 clk=~clk;
    wire miso,tx;
    tri0 [7:0] jb;
    wire [6:0] jc;
    wire [15:0] led;
    basys3_pio_top b(clk,btnC,cs,sck,mosi,miso,jb,jc,5'd0,rx,tx,led);
    wire sys = b.clk_sys;
endmodule
