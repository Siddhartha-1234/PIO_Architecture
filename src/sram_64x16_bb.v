// Black box of IHP RM_IHPSG13_1P_64x16_c2 (64 x 16 single-port SRAM), for synthesis and lint only. The layout views are in
// macro/ (src/config.json, MACROS). Simulations use prog_mem.v without USE_MACRO (same behaviour) or the PDK model.
/* verilator lint_off UNUSEDSIGNAL */
/* verilator lint_off UNDRIVEN */
/* verilator lint_off DECLFILENAME */
(* blackbox *)
module RM_IHPSG13_1P_64x16_c2 (
    input         A_CLK,
    input         A_MEN,
    input         A_WEN,
    input         A_REN,
    input  [ 5:0] A_ADDR,
    input  [15:0] A_DIN,
    input         A_DLY,
    output [15:0] A_DOUT
);
endmodule
/* verilator lint_on DECLFILENAME */
/* verilator lint_on UNDRIVEN */
/* verilator lint_on UNUSEDSIGNAL */
