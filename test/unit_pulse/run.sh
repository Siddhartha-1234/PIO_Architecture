#!/bin/bash
# lint and both clock rates; ends with an error if a check fails
[ ! -f ~/ttsetup/env.sh ] || source ~/ttsetup/env.sh      # our own tool paths
cd "$(dirname "$0")/../.."
T=$(mktemp -d); trap 'rm -rf $T' EXIT; rc=0
for t in pulse_rx pulse_tx; do verilator --lint-only -Wall -Wno-SYMRSVDWORD src/$t.v || rc=1; done
for m in 48 60; do
  iverilog -g2005-sv -Wall -Wno-timescale -DMHZ=$m -o $T/t$m test/unit_pulse/tb_pulse.v src/pulse_rx.v src/pulse_tx.v || rc=1
  vvp $T/t$m > $T/o$m 2>&1 &
done
wait; cat $T/o48 $T/o60
[ "$(grep -c '^PASS all' $T/o48 $T/o60 | grep -c ':1$')" = 2 ] || rc=1
exit $rc
