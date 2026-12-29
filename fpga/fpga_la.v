// fpga_la.v: a small logic analyzer inside the FPGA (FPGA-only, free replacement for Vivado's ILA).
//
// It records 16 signals into block RAM and sends the recording to the laptop over the
// Basys 3's built-in USB-UART (1,000,000 baud). tools/la_capture.py turns it into a .vcd file.
//
// Laptop -> FPGA, 3 bytes:   A5, cfg, div
//   cfg[3:0] = trigger channel (0-15)
//   cfg[4]   = 1: trigger on a rising edge, 0: on a falling edge
//   cfg[5]   = 1: start recording at once (no trigger)
//   div      = take one sample every (div + 1) clocks of 48 MHz
// FPGA -> laptop, after the recording:
//   55 AA, DEPTH_LOG2, then DEPTH samples of 2 bytes (low byte first)
//   The trigger is at sample DEPTH/8: the first 1/8 of the recording is from before it.

`default_nettype none

module fpga_la #(
    parameter DEPTH_LOG2   = 13,     // 8192 samples
    parameter CLKS_PER_BIT = 48      // 48 MHz / 1,000,000 baud
) (
    input  wire        clk,
    input  wire        rst_n,
    input  wire [15:0] probes,       // raw pins (synchronised here)
    input  wire        uart_rx_pin,  // from the laptop
    output wire        uart_tx_pin,  // to the laptop
    output wire        armed,        // waiting for the trigger
    output wire        sending       // sending the recording
);

    localparam DEPTH = 1 << DEPTH_LOG2;
    localparam PRE   = DEPTH / 8;
    localparam AW    = DEPTH_LOG2;
    localparam [DEPTH_LOG2-1:0] PRE_A = PRE;   // PRE as an address-width value

    // ------------------------------------------------------------------
    // Synchronise the probes (they come from pins, not from this clock)
    // ------------------------------------------------------------------
    reg [15:0] p1, p2;
    always @(posedge clk or negedge rst_n) begin
        if (!rst_n) begin p1 <= 16'd0; p2 <= 16'd0; end
        else        begin p1 <= probes; p2 <= p1; end
    end

    // ------------------------------------------------------------------
    // UART receive (8N1, sample in the middle of each bit)
    // ------------------------------------------------------------------
    reg [1:0] rx_s;
    reg [7:0] rx_clk, rx_shift, rx_data;
    reg [3:0] rx_bit;
    reg       rx_busy, rx_valid;
    wire      rx = rx_s[1];

    always @(posedge clk or negedge rst_n) begin
        if (!rst_n) begin
            rx_s <= 2'b11; rx_clk <= 8'd0; rx_shift <= 8'd0; rx_data <= 8'd0;
            rx_bit <= 4'd0; rx_busy <= 1'b0; rx_valid <= 1'b0;
        end else begin
            rx_s     <= {rx_s[0], uart_rx_pin};
            rx_valid <= 1'b0;
            if (!rx_busy) begin
                if (!rx) begin                       // start bit begins
                    rx_busy <= 1'b1;
                    rx_clk  <= CLKS_PER_BIT / 2;
                    rx_bit  <= 4'd0;
                end
            end else if (rx_clk != 8'd0) begin
                rx_clk <= rx_clk - 8'd1;
            end else begin
                rx_clk <= CLKS_PER_BIT - 1;
                if (rx_bit == 4'd0) begin             // middle of the start bit
                    if (rx) rx_busy <= 1'b0;          // it was a glitch
                    else    rx_bit  <= 4'd1;
                end else if (rx_bit <= 4'd8) begin    // data bits, LSB first
                    rx_shift <= {rx, rx_shift[7:1]};
                    rx_bit   <= rx_bit + 4'd1;
                end else begin                        // stop bit
                    rx_busy <= 1'b0;
                    if (rx) begin rx_valid <= 1'b1; rx_data <= rx_shift; end
                end
            end
        end
    end

    // ------------------------------------------------------------------
    // UART transmit (8N1)
    // ------------------------------------------------------------------
    reg        tx_go;
    reg  [7:0] tx_byte;
    reg  [9:0] tx_shift;
    reg  [3:0] tx_left;
    reg  [7:0] tx_clk;
    wire       tx_busy = (tx_left != 4'd0);

    always @(posedge clk or negedge rst_n) begin
        if (!rst_n) begin
            tx_shift <= 10'h3FF; tx_left <= 4'd0; tx_clk <= 8'd0;
        end else if (!tx_busy) begin
            if (tx_go) begin
                tx_shift <= {1'b1, tx_byte, 1'b0};   // stop, data, start
                tx_left  <= 4'd10;
                tx_clk   <= CLKS_PER_BIT - 1;
            end
        end else if (tx_clk != 8'd0) begin
            tx_clk <= tx_clk - 8'd1;
        end else begin
            tx_shift <= {1'b1, tx_shift[9:1]};
            tx_left  <= tx_left - 4'd1;
            tx_clk   <= CLKS_PER_BIT - 1;
        end
    end

    assign uart_tx_pin = tx_busy ? tx_shift[0] : 1'b1;

    // ------------------------------------------------------------------
    // Sample memory (block RAM: no reset, registered read)
    // ------------------------------------------------------------------
    reg  [15:0]   mem [0:DEPTH-1];
    reg  [15:0]   rdata;
    reg  [AW-1:0] waddr, raddr;
    wire          do_write;

    always @(posedge clk) begin
        if (do_write) mem[waddr] <= p2;
        rdata <= mem[raddr];
    end

    // ------------------------------------------------------------------
    // Control
    // ------------------------------------------------------------------
    localparam S_IDLE = 3'd0, S_CFG = 3'd1, S_DIV = 3'd2, S_ARM = 3'd3,
               S_POST = 3'd4, S_DUMP = 3'd5;

    reg [2:0]  state;
    reg [7:0]  cfg, div, div_cnt;
    reg [AW:0] filled;          // samples written before the trigger (stops at PRE)
    reg [AW:0] count;           // samples left to write after the trigger / to send
    reg        prev, have_prev;
    reg [2:0]  phase;           // step inside S_DUMP

    wire       sample  = (div_cnt == div);
    wire       ch_now  = p2[cfg[3:0]];
    wire       trig    = cfg[5] ? 1'b1
                       : (have_prev && (cfg[4] ? (ch_now && !prev) : (!ch_now && prev)));

    assign armed   = (state == S_ARM);
    assign sending = (state == S_DUMP);

    // A sample is written at waddr in the same clock it is taken
    assign do_write = sample && ((state == S_ARM) || (state == S_POST && count != 0));

    always @(posedge clk or negedge rst_n) begin
        if (!rst_n) begin
            state <= S_IDLE; cfg <= 8'd0; div <= 8'd0; div_cnt <= 8'd0;
            filled <= 0; count <= 0; prev <= 1'b0; have_prev <= 1'b0;
            phase <= 3'd0; waddr <= 0; raddr <= 0;
            tx_go <= 1'b0; tx_byte <= 8'd0;
        end else begin
            tx_go <= 1'b0;

            if (state == S_ARM || state == S_POST)
                div_cnt <= sample ? 8'd0 : div_cnt + 8'd1;

            case (state)
                S_IDLE: if (rx_valid && rx_data == 8'hA5) state <= S_CFG;
                S_CFG:  if (rx_valid) begin cfg <= rx_data; state <= S_DIV; end
                S_DIV:  if (rx_valid) begin
                            div       <= rx_data;
                            div_cnt   <= 8'd0;
                            waddr     <= 0;
                            filled    <= 0;
                            have_prev <= 1'b0;
                            state     <= S_ARM;
                        end

                // Record in a ring until the trigger, with at least PRE samples before it
                // A new command replaces this one. Without that, a trigger that never comes blocks the analyzer
                S_ARM: if (rx_valid && rx_data == 8'hA5) state <= S_CFG;
                else if (sample) begin
                    waddr     <= waddr + 1'b1;
                    prev      <= ch_now;
                    have_prev <= 1'b1;
                    if (filled >= PRE && trig) begin
                        raddr <= waddr - PRE_A;              // the recording starts PRE samples back
                        count <= DEPTH - PRE - 1;          // samples still to take after the trigger
                        state <= S_POST;
                    end else if (filled < PRE) begin
                        filled <= filled + 1'b1;
                    end
                end

                // Fill the rest of the memory after the trigger
                S_POST: if (sample) begin
                    if (count == 0) begin
                        state <= S_DUMP;
                        phase <= 3'd0;
                        count <= DEPTH;
                    end else begin
                        waddr <= waddr + 1'b1;
                        count <= count - 1'b1;
                    end
                end

                S_DUMP: if (!tx_busy && !tx_go) begin
                    case (phase)
                        3'd0: begin tx_byte <= 8'h55; tx_go <= 1'b1; phase <= 3'd1; end
                        3'd1: begin tx_byte <= 8'hAA; tx_go <= 1'b1; phase <= 3'd2; end
                        3'd2: begin tx_byte <= DEPTH_LOG2; tx_go <= 1'b1; phase <= 3'd3; end
                        3'd3: phase <= 3'd4;                        // memory read takes a clock
                        3'd4: begin tx_byte <= rdata[7:0];  tx_go <= 1'b1; phase <= 3'd5; end
                        3'd5: begin
                            tx_byte <= rdata[15:8];
                            tx_go   <= 1'b1;
                            raddr   <= raddr + 1'b1;
                            count   <= count - 1'b1;
                            phase   <= (count == 1) ? 3'd6 : 3'd3;
                        end
                        default: state <= S_IDLE;
                    endcase
                end

                default: state <= S_IDLE;
            endcase
        end
    end

endmodule
