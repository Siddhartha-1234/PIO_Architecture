#!/bin/bash
# run_trial.sh FOLDER TOP TESTMODULE "sources"    one trial with Icarus and cocotb, in a temporary folder
source ~/ttsetup/env.sh; H=$(cd "$(dirname "$0")" && pwd); T=$(mktemp -d); trap 'rm -rf $T' EXIT
cp $H/$1/*.py $T/; cp $H/../test/*.py $T/ 2>/dev/null; cp -f $H/$1/*.py $T/; cd $T; S=""; for f in $4; do S="$S $H/$1/$f"; done
printf 'SIM=icarus\nTOPLEVEL_LANG=verilog\nVERILOG_SOURCES=%s\nTOPLEVEL=%s\nCOCOTB_TEST_MODULES=%s\nCOMPILE_ARGS=%s\ninclude $(shell cocotb-config --makefiles)/Makefile.sim\n' "$S" $2 $3 "$5" > Makefile
make > log 2>&1; grep -E "Error:|assert " log | head -5; grep -oE "TESTS=.*SKIP=[0-9]+" log || tail -5 log
