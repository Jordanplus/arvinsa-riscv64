#!/bin/bash
# In the VM: runs the lines "NAME TOP PERIOD UTIL params..." of FILE, N at a time.   Usage: queue.sh FILE N
cd "$(dirname "$0")"
one() { read -r n t p u r <<< "$1"; echo "$(date +%T) start $n $p"; x=$(bash run.sh "$n" "$t" "$p" "$u" "$r" 2>&1); echo "$(date +%T) end $n $p: $x"; }
export -f one
xargs -a "$1" -d '\n' -P "$2" -I{} bash -c 'one "$1"' _ {}
