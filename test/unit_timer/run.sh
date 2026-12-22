#!/bin/bash
# Unit tests of v3_config, flex_timer, deadline, trigger_mux, pin_owner.
# The V3 blocks (commit 94c7ff5) run next to the new ones: with nothing new configured both must do the same.
set -e
here=$(cd "$(dirname "$0")" && pwd); root=$here/../..
t=$(mktemp -d); trap 'rm -rf $t' EXIT
for m in v3_config flex_timer deadline trigger_mux pin_owner; do
    git -C $root show 94c7ff5:src/$m.v | sed "s/^module $m\b/module ${m}_v3/" > $t/$m.v
done
for tb in ${*:-tb_timer tb_config}; do
    iverilog -g2005 -Wall -Wno-timescale -s $tb -o $t/$tb $here/$tb.v $t/*.v \
        $root/src/{v3_config,flex_timer,deadline,trigger_mux,pin_owner}.v 2> $t/log || { cat $t/log; exit 1; }
    vvp -n $t/$tb | tee $t/out
    grep -q "^PASS" $t/out || exit 1
done
