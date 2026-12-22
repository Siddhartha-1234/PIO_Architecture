#!/bin/bash
# Unit tests of fifo, fifo_route and line_stream. Needs iverilog and git (V3 copies come from commit 94c7ff5).
cd "$(dirname "$0")/../.." || exit 1
T=$(mktemp -d); trap 'rm -rf "$T"' EXIT
git show 94c7ff5:src/fifo.v       | sed 's/module fifo /module fifo_v3 /'             > "$T/a.v"
git show 94c7ff5:src/fifo_route.v | sed 's/module fifo_route /module fifo_route_v3 /' > "$T/b.v"
U=test/unit_route
# the state machine side of the line unit stands still
for p in $(sed -n '/^module pio_line/,/^);/p' src/pio_line.v | sed 's,//.*,,' | grep -oE '\b(clr|clr_i|rst_cfg|en|en_i|(ev_take|ev_forget|go_rx|go_tx|tx_load|tx_bit|crc_start|crc_feed|crc_bit)(_i)?) *,' | tr -d ' ,' | sort -u); do D="$D.$p(1'b0),"; done
iverilog -g2005 -o "$T/e" $U/tb_equiv.v src/fifo.v src/fifo_route.v "$T/a.v" "$T/b.v" && vvp "$T/e" | grep -v finish
iverilog -g2005 -o "$T/r" $U/tb_route.v src/fifo.v src/fifo_route.v && timeout 100 vvp "$T/r" | grep -v finish
iverilog -g2005 -o "$T/n" $U/tb_route_rand.v src/fifo.v src/fifo_route.v && timeout 100 vvp "$T/n" | grep -v finish
iverilog -g2005 -DLEGACY="$D" -o "$T/l" $U/tb_line.v src/fifo.v src/line_stream.v src/pio_line.v && timeout 100 vvp "$T/l" | grep -v finish
