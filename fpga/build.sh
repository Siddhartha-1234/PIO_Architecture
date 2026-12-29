#!/bin/bash
set -euo pipefail
cd "$(dirname "$0")"
root="${OPENXC7_ROOT:-$HOME/.local/opt/openxc7-20261218}"
export PATH="$root/bin:$root/oss-cad-suite/bin:$PATH"
part=xc7a35tcpg236-1
db="$root/share/nextpnr/external/prjxray-db/artix7"
src=.
mkdir -p out
mhz=${BOARD_MHZ:-40}
case "$mhz" in
    40) defs="-DBOARD40" ;;
    60) defs="" ;;
    *) echo "BOARD_MHZ must be 40 or 60"; exit 2 ;;
esac
p="out/shared${mhz}"
cp "$src/basys3_pio.xdc" "$p.xdc"
yosys -DFPGA_GUARD_RAM $defs -ql "$p.synth.log" -p "synth_xilinx -flatten -abc9 -arch xc7 -top basys3_pio_top; write_json $p.json" ../src/*.v "$src"/{fpga_la,basys3_pio_top}.v
nextpnr-xilinx --device "$part" --freq "$mhz" --placer heap --placer-heap-timingweight 40 --router router2 --seed "${SEED:-1}" --json "$p.json" -o xdc="$p.xdc" -o fasm="$p.raw.fasm" --report "$p.report.json" > "$p.route.log" 2>&1 || { tail -20 "$p.route.log"; exit 1; }

# Apply package pin PULLUP/PULLDOWN attributes missing from OpenXC7 FASM
python3 - "$db/$part/package_pins.csv" "$p.raw.fasm" "$p.xdc" "$p.fasm" <<'PY'
import csv, re, sys
from pathlib import Path
pins = {x['pin']: x for x in csv.DictReader(open(sys.argv[1]))}
s = Path(sys.argv[2]).read_text()
pulls = re.findall(r'PACKAGE_PIN\s+(\w+)\s+IOSTANDARD LVCMOS33 (PULLUP|PULLDOWN) true', Path(sys.argv[3]).read_text())
for pin, kind in pulls:
    p = pins[pin]
    y = int(p['site'].split('Y')[-1]) % 2
    key = f"{p['tile']}.IOB_Y{y}.PULLTYPE."
    assert s.count(key + 'NONE') == 1, key
    s = s.replace(key + 'NONE', key + kind)
Path(sys.argv[4]).write_text(s)
PY

fasm2frames --part "$part" --db-root "$db" "$p.fasm" > "$p.frames"
xc7frames2bit --part_file "$db/$part/part.yaml" --part_name "$part" --frm_file "$p.frames" --output_file "$p.tmp.bit"
test -s "$p.tmp.bit"
mv "$p.tmp.bit" "$p.bit"
sha256sum "$p.bit" | tee "$p.sha256"
grep -E 'Max frequency|errors|warnings' "$p.route.log" | tail -n 10
