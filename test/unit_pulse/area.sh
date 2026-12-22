#!/bin/bash
# area of the two blocks alone
source ~/ttsetup/env.sh; cd "$(dirname "$0")/../.."
L=$(ls $PDK_ROOT/$PDK/libs.ref/sg13cmos5l_stdcell/lib/*typ_1p20V_25C.lib)
for t in pulse_rx pulse_tx; do
  yosys -p "read_verilog src/$t.v; synth -flatten -top $t; dfflibmap -liberty $L; abc -liberty $L -D 20000; stat -liberty $L" | grep -iE "chip area|latch|sequential|warning|ABC: .*delay"
done
