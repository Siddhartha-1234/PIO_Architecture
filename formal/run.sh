#!/bin/bash
# Formal checks of the small V3 blocks. Prints one line per proof. "prove" = for any length, "bmc" = the first N clocks.
[ ! -f ~/ttsetup/env.sh ] || source ~/ttsetup/env.sh      # our own tool paths. Needs sby, yosys and bitwuzla
H=$(cd "$(dirname "$0")" && pwd); S=$H/../src; T=$(mktemp -d); trap 'rm -rf $T' EXIT
one() { # name mode depth engine files.   name_free = the same harness with FREE defined
  d=$T/$1_$2; mkdir -p $d; n=${1%_free}; D=; [ $n = $1 ] || D=-DFREE; m=$2; k=$3; e=$4; shift 4; fl=""; for f in "$@"; do cp $S/$f $d/; fl="$fl read_verilog -formal $f;"; done; cp $H/$n.sv $d/
  printf "[options]\nmode $m\ndepth $k\n[engines]\n$e\n[script]\n%s read_verilog -formal $D -sv $n.sv; prep -top ${n}_f\n[files]\n%s\n$n.sv\n" "$fl" "$(printf '%s\n' "$@")" | sed 's/; */\n/g' > $d/x.sby
  (cd $d; timeout ${LIMIT:-280} sby -f x.sby > log 2>&1; echo "$n $D $m $k: $(grep -oE 'DONE \([A-Z]+' log | tail -1) $(grep -E 'Assert failed|ERROR' log | head -2 | cut -c1-160)"); }
export -f one
one events prove 3 "smtbmc bitwuzla" event_bank.v pin_owner.v &
one timer bmc 40 "smtbmc bitwuzla" flex_timer.v &
one timer_free bmc ${FREE_DEPTH:-14} "smtbmc bitwuzla" flex_timer.v &
one timer cover 40 "smtbmc bitwuzla" flex_timer.v &
one route bmc 20 "smtbmc bitwuzla" fifo_route.v fifo.v &
one route cover 24 "smtbmc bitwuzla" fifo_route.v fifo.v &
wait
