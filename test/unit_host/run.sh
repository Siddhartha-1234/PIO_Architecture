#!/bin/bash
# Unit test of spi_host and prog_mem against the V3 versions. usage: run.sh [SEED] [N random old commands] [test name filter]
set -e
command -v cocotb-config >/dev/null || { echo "cocotb-config not found: load the tool environment first"; exit 1; }  # without it vvp runs for ever
here=$(cd "$(dirname "$0")" && pwd); root=$(cd "$here/../.." && pwd)
w=$(mktemp -d); trap 'rm -rf "$w"' EXIT
for m in spi_host prog_mem; do git -C "$root" show 94c7ff5:src/$m.v | sed "s/^module $m /module ${m}_old /" > "$w/${m}_old.v"; done
# the old module gets the new ports, unused, so that the bench can treat both alike
sed -i '0,/^    input  wire                 clk,/s//    output wire [1:0] rxq_hold, input wire [2:0] quad_in, output wire [2:0] quad_out, output wire quad_oe, output wire quad_on, input wire quad_free,\n&/' "$w/spi_host_old.v"
git -C "$root" show 94c7ff5:src/fifo.v > "$w/fifo.v"
cp "$here/test_host.py" "$here/tb_host.v" "$w"; cd "$w"
iverilog -g2012 -o sim.vvp -s tb_host tb_host.v "$root/src/spi_host.v" "$root/src/prog_mem.v" spi_host_old.v prog_mem_old.v fifo.v
export SEED=${1:-1} N=${2:-1500} COCOTB_TEST_FILTER=${3:-.} TOPLEVEL=tb_host MODULE=test_host COCOTB_TOPLEVEL=tb_host COCOTB_TEST_MODULES=test_host TOPLEVEL_LANG=verilog
export LIBPYTHON_LOC=$(cocotb-config --libpython)
export PYGPI_PYTHON_BIN=$(which python3) PYTHONPATH="$w"
vvp -M "$(cocotb-config --lib-dir)" -m "$(cocotb-config --lib-name vpi icarus)" sim.vvp
grep -q "<failure" results.xml && exit 1 || exit 0
