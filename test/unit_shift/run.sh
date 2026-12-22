#!/bin/bash
# Unit tests of flex_shifter, compare, gp_counters. Old versions come from git into a temporary directory.
set -e
R=$(cd "$(dirname "$0")/../.." && pwd); T=$(mktemp -d); trap 'rm -rf "$T"' EXIT
git -C "$R" show 94c7ff5:src/flex_shifter.v | sed 's/^module flex_shifter/module old_shifter/' > "$T/old_shifter.v"
git -C "$R" show 94c7ff5:src/flex_timer.v   | sed 's/^module flex_timer/module old_timer/'     > "$T/old_timer.v"
git -C "$R" show 94c7ff5:src/match.v > "$T/match.v"
cd "$R/test/unit_shift"
iverilog -g2005 -o "$T/a" tb_equiv.v "$R/src/flex_shifter.v" "$T/old_shifter.v" "$T/old_timer.v" && vvp -n "$T/a"
iverilog -g2005 -o "$T/b" tb_shift.v "$R/src/flex_shifter.v" && vvp -n "$T/b"
iverilog -g2005 -o "$T/c" tb_compare.v "$R/src/compare.v" "$T/match.v" && vvp -n "$T/c"
iverilog -g2005 -o "$T/d" tb_counters.v "$R/src/gp_counters.v" && vvp -n "$T/d"
iverilog -g2005 -o "$T/e" tb_timer.v "$R/src/flex_shifter.v" "$T/old_timer.v" && vvp -n "$T/e"
