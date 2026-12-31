#!/bin/bash
# Directed tests of guard_unit, the guarded pio_sm and pio_line. Random programs run against a model on the whole chip: test_random.py, test_random_v3.py
set -e
cd "$(dirname "$0")/../.."
T=$(mktemp -d); trap 'rm -rf "$T"' EXIT
iverilog -g2005 -Wno-timescale -o "$T/d" test/unit_guard/tb_guard.v src/pio_sm.v src/pio_line.v src/guard_unit.v
vvp -n "$T/d" | tee "$T/d.log"
grep -q "ALL PASS" "$T/d.log"
