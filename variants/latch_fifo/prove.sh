#!/bin/bash
# Is the latch queue the same as src/fifo.v, for any sequence of any length? DEPTH_LOG2 = $1 (default 2), one data bit (the data path is the same for
# every bit). BUG=1 plants an error first: then the proof must fail.
source ~/ttsetup/env.sh; H=$(cd "$(dirname "$0")" && pwd); T=$(mktemp -d); trap 'rm -rf $T' EXIT; cd $T; L=${1:-2}
sed 's/module fifo/module ref_fifo/' $H/../../src/fifo.v > ref_fifo.v; cp $H/fifo.v .
sed "s/DEPTH_LOG2(3)/DEPTH_LOG2($L)/g; s/\.W(2)/.W(1)/g; s/\[1:0\] din/din/g; s/wire \[1:0\] a, b/wire a, b/; s/wire \[3:0\] al, bl/wire [$L:0] al, bl/; s/reg \[1:0\] din_q/reg din_q/" $H/equiv.sv > equiv.sv
[ -n "$BUG" ] && sed -i 's/~(clk | w_shut\[g\])/~(clk | w_shut[g] | (g == 1))/' fifo.v
printf "[options]\nmode prove\nmulticlock on\n[engines]\nabc pdr\n[script]\nread_verilog -formal ref_fifo.v\nread_verilog -formal fifo.v\nread_verilog -formal -sv equiv.sv\nprep -top equiv\n[files]\nref_fifo.v\nfifo.v\nequiv.sv\n" > x.sby
timeout ${LIMIT:-280} sby -f x.sby > log 2>&1; echo "latch queue, $((1 << L)) words${BUG:+, planted bug}: $(grep -oE 'DONE \([A-Z]+' log | tail -1) $(grep ERROR log | head -2)"
