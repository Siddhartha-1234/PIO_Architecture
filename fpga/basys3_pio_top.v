// basys3_pio_top.v
// Puts the PIO engine (tt_um_SiddMadeUp_pio, unchanged) on a Digilent Basys 3.
// FPGA-only file: it never goes into the ASIC src/ folder.
//
// Connections:
//   Pmod JA    pin 1 CS_n, pin 2 SCK, pin 3 MOSI (from the ESP32), pin 4 MISO (to the ESP32)
//   Pmod JB    pins 1-4, 7-10 = protocol pins 0-7   (uio[0..7], in or out)
//   Pmod JC    pins 1-4, 7-9  = protocol pins 8-14  (uo[0..6], out)
//   Pmod JXADC pins 1-4, 7    = protocol pins 15-19 (ui[3..7], in)
//   btnC       reset (hold to reset the engine)
//   LED 0-6    protocol pins 8-14 (uo[0..6])
//   LED 7      lit while CS_n is low (the ESP32 is talking)
//   LED 8-13   uio direction of JB pins 0-5 (lit = the engine drives that pin)
//   LED 14     logic analyzer: sending the recording to the laptop
//   LED 15     logic analyzer: armed, waiting for its trigger
//   USB-UART   built-in logic analyzer (fpga_la.v) <-> tools/la_capture.py on the laptop

`default_nettype none

module basys3_pio_top #(
    parameter LA_DEPTH_LOG2 = 13           // logic analyzer: 8192 samples
) (
    input  wire        clk,          // 100 MHz board clock
    input  wire        btnC,         // reset button
    input  wire        JA_CS_N,
    input  wire        JA_SCK,
    input  wire        JA_MOSI,
    output wire        JA_MISO,
    inout  wire [7:0]  JB,           // protocol pins 0-7
    output wire [6:0]  JC,           // protocol pins 8-14
    input  wire [4:0]  JXADC,        // protocol pins 15-19
    input  wire        RsRx,         // USB-UART from the laptop
    output wire        RsTx,         // USB-UART to the laptop
    output wire [15:0] led
);

    // ------------------------------------------------------------------
    // 100 MHz -> 60 MHz with the MMCM (10BASE-T needs 6 clocks per 100 ns bit) (the ASIC design and all its
    // dividers assume a 60 MHz clock)
    //   VCO = 100 MHz x 9 = 900 MHz,  output = 900 / 15 = 60 MHz
    // ------------------------------------------------------------------
    wire clk_fb, clk_sys_raw, clk_sys, locked;

`ifdef BOARD40
    // Integer MMCM settings for the 40 MHz OpenXC7 board image.
    localparam real MULT = 10.0, DIV = 25.0;
    localparam integer UART_CLKS = 40;
`else
    localparam real MULT = 9.0, DIV = 15.0;
    localparam integer UART_CLKS = 60;
`endif
    MMCME2_BASE #(
        .CLKIN1_PERIOD    (10.0),
        .DIVCLK_DIVIDE    (1),
        .CLKFBOUT_MULT_F  (MULT),
        .CLKOUT0_DIVIDE_F (DIV)
    ) u_mmcm (
        .CLKIN1   (clk),
        .CLKFBIN  (clk_fb),
        .CLKFBOUT (clk_fb),
        .CLKOUT0  (clk_sys_raw),
        .LOCKED   (locked),
        .PWRDWN   (1'b0),
        .RST      (1'b0)
    );

    BUFG u_bufg (.I(clk_sys_raw), .O(clk_sys));

    // ------------------------------------------------------------------
    // Reset: active while btnC is held or the clock is not ready yet.
    // Goes low at once, comes back high in step with clk_sys.
    // ------------------------------------------------------------------
    wire      rst_req_n = locked & ~btnC;
    reg [1:0] rst_sync;
    always @(posedge clk_sys or negedge rst_req_n) begin
        if (!rst_req_n) rst_sync <= 2'b00;
        else            rst_sync <= {rst_sync[0], 1'b1};
    end
    wire rst_n = rst_sync[1];

    // ------------------------------------------------------------------
    // The engine, exactly as it goes on the chip
    // ------------------------------------------------------------------
    wire [7:0] ui_in = {JXADC, JA_MOSI, JA_SCK, JA_CS_N};
    wire [7:0] uo_out, uio_in, uio_out, uio_oe;

    tt_um_SiddMadeUp_pio u_pio (
        .ui_in   (ui_in),
        .uo_out  (uo_out),
        .uio_in  (uio_in),
        .uio_out (uio_out),
        .uio_oe  (uio_oe),
        .ena     (1'b1),
        .clk     (clk_sys),
        .rst_n   (rst_n)
    );

    // ------------------------------------------------------------------
    // Pins
    // ------------------------------------------------------------------
    // uio: drive the Pmod pin only when the engine says "output"
    genvar i;
    generate
        for (i = 0; i < 8; i = i + 1) begin : g_uio
            assign JB[i] = uio_oe[i] ? uio_out[i] : 1'bz;
        end
    endgenerate
    assign uio_in = JB;

    assign JC      = uo_out[6:0];
    assign JA_MISO = uo_out[7];

    // ------------------------------------------------------------------
    // Built-in logic analyzer (FPGA-only). Channel numbers:
    //   0 CS_n   1 SCK   2 MOSI   3 MISO           (SPI from/to the ESP32)
    //   4-7  JC pins 1-4  = protocol pins 8-11      (pin 8 = UART TX)
    //   8-9  JXADC pins 1-2 = protocol pins 15-16   (pin 15 = UART RX)
    //   10-15 JB pins 1-4, 7-8 = protocol pins 0-5
    // ------------------------------------------------------------------
    wire la_armed, la_sending;

    fpga_la #(.DEPTH_LOG2(LA_DEPTH_LOG2), .CLKS_PER_BIT(UART_CLKS)) u_la (
        .clk         (clk_sys),
        .rst_n       (rst_n),
        .probes      ({uio_in[5:0], JXADC[1:0], uo_out[3:0],
                       uo_out[7], JA_MOSI, JA_SCK, JA_CS_N}),
        .uart_rx_pin (RsRx),
        .uart_tx_pin (RsTx),
        .armed       (la_armed),
        .sending     (la_sending)
    );

    assign led = {la_armed, la_sending, uio_oe[5:0], ~JA_CS_N, uo_out[6:0]};

endmodule
