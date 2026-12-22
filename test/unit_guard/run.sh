#!/bin/bash
# Unit tests of guard_unit, the guarded pio_sm and pio_line. Usage: test/unit_guard/run.sh [seeds] [clocks per seed]
# The version 3 state machine for the comparison comes from git and lives only in a temporary directory.
set -e
cd "$(dirname "$0")/../.."
T=$(mktemp -d)          # left in place; the system clears it
git show 94c7ff5:src/pio_sm.v   | sed 's/\bpio_sm\b/pio_sm_v3/; s/\bpio_line u_line\b/pio_line_v3 u_line/; s/^module pio_line\b/module pio_line_v3/' > "$T/pio_sm_v3.v"
git show 94c7ff5:src/pio_line.v | sed 's/^module pio_line\b/module pio_line_v3/' > "$T/pio_line_v3.v"
sed -i 's/^module pio_sm\b/module pio_sm_v3/' "$T/pio_sm_v3.v"
R="src/pio_sm.v src/pio_line.v src/guard_unit.v"
iverilog -g2005 -Wall -Wno-timescale -o "$T/d" test/unit_guard/tb_guard.v $R
vvp -n "$T/d" | tee "$T/d.log"
grep -q "ALL PASS" "$T/d.log"
iverilog -g2005 -o "$T/e" test/unit_guard/tb_equiv.v $R "$T/pio_sm_v3.v" "$T/pio_line_v3.v"
for s in $(seq 1 "${1:-8}"); do vvp -n "$T/e" +seed=$s +clocks=${2:-200000} | tee "$T/e.log"; grep -q "^EQUAL" "$T/e.log"; done
