#!/bin/bash
# One block of trial B through synthesis and OpenROAD, in the VM of vm.sh.
# Usage: run.sh NAME TOP PERIOD_PS UTIL_PERCENT "Param value Param value ..."     results are in out/NAME_PERIOD_UTIL/
# function.v there is the routed netlist without cells of the library, for check.py netlist.
set -euo pipefail
cd "$(dirname "$0")"
. /content/tools/env.sh
NAME=$1; FLAT=; [[ $NAME != *_flat_* ]] || FLAT=" -flatten"; export TOP=$2 PERIOD=$3 UTIL=$4
export DENSITY=$(python3 -c "print(min($UTIL/100+.1,.9))") OUT=out/${NAME}_$3_$4
rm -rf "$OUT"; mkdir -p "$OUT"
L=$ASAP7/lib/NLDM/asap7sc7p5t_
LIBS=$(printf ' -liberty %s' "$L"{AO,INVBUF,OA,SEQ,SIMPLE}_RVT_TT_nldm_2[12]*)   # one line: Yosys ends a command at a newline
printf 'set_driving_cell BUFx2_ASAP7_75t_R\nset_load 3.898 [all_outputs]\n' > "$OUT/abc.constr"
# The script for speed of OpenROAD-flow-scripts: the default one of Yosys leaves a search through the entries as a chain of gates
{ cat "$ASAP7/../../scripts/abc_speed.script"; echo "stime -p"; } > "$OUT/abc.script"
cat > "$OUT/synth.ys" <<Y
# sha256 $(cat rtl/$TOP.sv flow.tcl "$OUT/abc.script" | sha256sum | cut -d' ' -f1)
$(printf 'read_liberty -lib -ignore_miss_func %s\n' ${LIBS//-liberty/})
read_verilog -sv rtl/$TOP.sv
hierarchy -check -top $TOP $(set -- $5; while [ $# -gt 0 ]; do printf -- '-chparam %s %s ' "$1" "$2"; shift 2; done)
synth$FLAT -top $TOP -run begin:fine   # module by module, unless _flat_: as one piece, the register file gets four times the wires
check -assert
synth$FLAT -top $TOP -run fine:check -noabc
dfflibmap -liberty $(ls "$L"SEQ_RVT_TT_nldm_2[12]*)
opt
abc$LIBS -script $OUT/abc.script -constr $OUT/abc.constr -D $PERIOD -dont_use *x1p*_ASAP7* -dont_use *xp*_ASAP7* -dont_use SDF* -dont_use ICG*
flatten
rename -top $TOP
opt
setundef -zero
splitnets
opt_clean -purge
hilomap -singleton -hicell TIEHIx1_ASAP7_75t_R H -locell TIELOx1_ASAP7_75t_R L
stat$LIBS
check -mapped -assert
write_verilog -noattr -noexpr -nohex -nodec $OUT/netlist.v
Y
T='/usr/bin/time -f "TIME %e s, %M KB"'
eval "$T" yosys -q -d -t -l "$OUT/synth.log" "$OUT/synth.ys" > "$OUT/synth.out" 2>&1 || { echo "FAIL synthesis"; tail -5 "$OUT/synth.out"; exit 1; }
eval "$T" openroad -exit -no_splash -threads "$(nproc)" flow.tcl > "$OUT/flow.log" 2>&1 || { echo "FAIL OpenROAD"; tail -5 "$OUT/flow.log"; exit 1; }
yosys -q -p "$(printf 'read_liberty -ignore_miss_func %s ; ' ${LIBS//-liberty/}) read_verilog $OUT/routed.v; delete t:TAPCELL*; hierarchy -check -top $TOP; flatten
  opt_clean -purge; check -assert; write_verilog -noattr $OUT/function.v" > "$OUT/function.log" 2>&1 || { echo "FAIL function.v"; tail -5 "$OUT/function.log"; exit 1; }
grep -q '^DONE' "$OUT/flow.log" || { echo "FAIL no end"; exit 1; }
echo PASS
