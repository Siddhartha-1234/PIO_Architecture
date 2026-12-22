#!/bin/bash
# unit tests of seq.v and manch.v (Icarus, self-checking)
cd "$(dirname "$0")"; D=$(mktemp -d); trap 'rm -rf $D' EXIT; r=0
for m in seq manch; do
    iverilog -g2005-sv -Wall -Wno-timescale -o $D/$m tb_$m.v ../../src/$m.v 2>&1 | grep -v "tb_" ; vvp -n $D/$m | tee $D/log | head -${LINES_MAX:-25}
    grep -q "FAILED" $D/log && r=1; grep -q " 0 errors" $D/log || r=1
done
exit $r
