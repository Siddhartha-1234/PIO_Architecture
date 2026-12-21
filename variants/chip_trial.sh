#!/bin/bash
# chip_trial.sh FOLDER GENERATOR TESTMODULE    a trial that changes the whole chip: writes a changed copy of src/, runs its tests
# and then all V2.1 and V3 tests on the copy ("legacy equivalence"). KEEP=folder keeps the changed sources.
source ~/ttsetup/env.sh; H=$(cd "$(dirname "$0")" && pwd); T=${KEEP:-$(mktemp -d)}; mkdir -p $T
cp -r $H/../test $H/../info.yaml $H/../tools $H/../runtime $H/../spec $H/../targets $H/../examples $T/; rm -rf $T/test/sim_build
python $H/$1/$2 $H/../src $T/src || exit 1; cp $H/$1/test*.py $T/test/
[ -f $T/src/extra_sources ] && while read f; do sed -i "s/^    - \"fifo.v\"/&\n    - \"$f\"/" $T/info.yaml; done < $T/src/extra_sources
R=$T ERR=5 JOBS=${JOBS:-8} MODS="$3 $4" bash ~/asic/V3_work/regress.sh 2>&1 | grep -v "^make"
[ -n "$KEEP" ] || rm -rf $T
