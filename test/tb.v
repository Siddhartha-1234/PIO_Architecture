`default_nettype none
`timescale 1ns / 1ps

/* This testbench just instantiates the module and makes some convenient wires
   that can be driven / tested by the cocotb test.py.
*/
module tb ();

  // Dump the signals to a FST file. You can view it with gtkwave or surfer.
  initial begin
    $dumpfile("tb.fst");
    $dumpvars(0, tb);
    #1;
  end

  // Wire up the inputs and outputs:
  reg clk;
  reg rst_n;
  reg ena;
  reg [7:0] ui_in;
  reg [7:0] uio_in;
  wire [7:0] uo_out;
  wire [7:0] uio_out;
  wire [7:0] uio_oe;

  tt_um_SiddMadeUp_pio user_project (
      .ui_in  (ui_in),    // Dedicated inputs
      .uo_out (uo_out),   // Dedicated outputs
      .uio_in (uio_in),   // IOs: Input path
      .uio_out(uio_out),  // IOs: Output path
      .uio_oe (uio_oe),   // IOs: Enable path (active high: 0=input, 1=output)
      .ena    (ena),      // enable - goes high when design is selected
      .clk    (clk),      // clock
      .rst_n  (rst_n)     // not reset
  );

`ifndef GL_TEST
  // For test_random.py: the registers of each state machine in one word, so Python reads them at once.
  // The fields are listed in test_random.py, highest bits first.
  wire [3:0] txq_level0 = user_project.g_sm[0].u_txq.wp - user_project.g_sm[0].u_txq.rp;
  wire [3:0] rxq_level0 = user_project.g_sm[0].u_rxq.wp - user_project.g_sm[0].u_rxq.rp;
  wire [194:0] probe_sm0 = {
      user_project.g_sm[0].u_sm.pc,
      user_project.g_sm[0].u_sm.x,
      user_project.g_sm[0].u_sm.y,
      user_project.g_sm[0].u_sm.osr,
      user_project.g_sm[0].u_sm.isr,
      user_project.g_sm[0].u_sm.osr_cnt,
      user_project.g_sm[0].u_sm.isr_cnt,
      user_project.g_sm[0].u_sm.delay_cnt,
      user_project.g_sm[0].u_sm.div_cnt,
      user_project.g_sm[0].u_sm.irq_waiting,
      user_project.g_sm[0].u_sm.to_cnt,
      user_project.g_sm[0].u_sm.pend,
      user_project.g_sm[0].u_sm.ln_cnt,
      user_project.g_sm[0].u_sm.ln_loaded,
      user_project.g_sm[0].u_sm.imm,
      user_project.g_sm[0].u_sm.halted,
      user_project.g_sm[0].u_sm.err_code,
      txq_level0,
      rxq_level0,
      user_project.g_sm[0].u_sm.u_line.cnt,
      user_project.g_sm[0].u_sm.u_line.tx_mode,
      user_project.g_sm[0].u_sm.u_line.last,
      user_project.g_sm[0].u_sm.u_line.run,
      user_project.g_sm[0].u_sm.u_line.full,
      user_project.g_sm[0].u_sm.u_line.ev,
      user_project.g_sm[0].u_sm.u_line.rx_bit,
      user_project.g_sm[0].u_sm.u_line.line_end,
      user_project.g_sm[0].u_sm.u_line.stuff_err,
      user_project.g_sm[0].u_sm.u_line.lost_err,
      user_project.g_sm[0].u_sm.u_line.crc};
  wire [3:0] txq_level1 = user_project.g_sm[1].u_txq.wp - user_project.g_sm[1].u_txq.rp;
  wire [3:0] rxq_level1 = user_project.g_sm[1].u_rxq.wp - user_project.g_sm[1].u_rxq.rp;
  wire [194:0] probe_sm1 = {
      user_project.g_sm[1].u_sm.pc,
      user_project.g_sm[1].u_sm.x,
      user_project.g_sm[1].u_sm.y,
      user_project.g_sm[1].u_sm.osr,
      user_project.g_sm[1].u_sm.isr,
      user_project.g_sm[1].u_sm.osr_cnt,
      user_project.g_sm[1].u_sm.isr_cnt,
      user_project.g_sm[1].u_sm.delay_cnt,
      user_project.g_sm[1].u_sm.div_cnt,
      user_project.g_sm[1].u_sm.irq_waiting,
      user_project.g_sm[1].u_sm.to_cnt,
      user_project.g_sm[1].u_sm.pend,
      user_project.g_sm[1].u_sm.ln_cnt,
      user_project.g_sm[1].u_sm.ln_loaded,
      user_project.g_sm[1].u_sm.imm,
      user_project.g_sm[1].u_sm.halted,
      user_project.g_sm[1].u_sm.err_code,
      txq_level1,
      rxq_level1,
      user_project.g_sm[1].u_sm.u_line.cnt,
      user_project.g_sm[1].u_sm.u_line.tx_mode,
      user_project.g_sm[1].u_sm.u_line.last,
      user_project.g_sm[1].u_sm.u_line.run,
      user_project.g_sm[1].u_sm.u_line.full,
      user_project.g_sm[1].u_sm.u_line.ev,
      user_project.g_sm[1].u_sm.u_line.rx_bit,
      user_project.g_sm[1].u_sm.u_line.line_end,
      user_project.g_sm[1].u_sm.u_line.stuff_err,
      user_project.g_sm[1].u_sm.u_line.lost_err,
      user_project.g_sm[1].u_sm.u_line.crc};
  wire [31:0] probe_rx    = user_project.rxq_dout;
  wire [1:0]  probe_flags = user_project.irq_flags;
`endif

endmodule
