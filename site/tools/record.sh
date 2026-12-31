#!/bin/bash
# bash record.sh RUN_FOLDER NAME...      in WSL. RUN_FOLDER is a finished layout (runs/wokwi). Writes ../data/NAME.js
source ~/ttsetup/env.sh; export PYTHONDONTWRITEBYTECODE=1
HERE=$(cd "$(dirname "$0")" && pwd); REPO=$HERE/../..; RUN=$1; shift
W=${WORK:-$(mktemp -d)}; mkdir -p "$W"
one() {
  for kind in gl rtl; do
  ( D=$W/$1_$kind; rm -rf "$D"; mkdir -p "$D"; cd "$REPO" && cp -r src macro test tools runtime targets spec examples info.yaml "$D/"; cd "$D/test" || exit 1
    cp "$HERE/record.py" .; rm -rf sim_build
    if [ $kind = gl ]; then cp "$RUN"/final/nl/*.nl.v gate_level_netlist.v; G=yes; L=1; else G=no; L=0; fi
    sed -i "s/^  reg ena;/  reg ena;\n  reg rec;\n  initial begin \$dumpfile(\"rec.vcd\"); wait (rec === 1'b1); \$dumpvars($L, tb.clk, tb.rec, tb.ui_in, tb.uio_in, tb.uo_out, tb.uio_out, tb.uio_oe, tb.user_project); wait (rec === 1'b0); \$dumpoff; end/; s/\$dumpvars(0, tb);//; s/\$dumpfile(\"tb.fst\");//" tb.v
    S=$SECONDS; RECORD=$1 FST=-vcd make -B GATES=$G COCOTB_TEST_MODULES=record > log 2>&1; python -m cocotb_tools.check_results results.xml > /dev/null 2>&1 || { echo "$1 $kind FAILED, see $D/test/log"; exit 1; }
    echo "$1 $kind ok $((SECONDS-S))s $(stat -c %s rec.vcd)" ) &
  done; wait
}
for n in "$@"; do one "$n" & done; wait
