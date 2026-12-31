#!/bin/bash
# Run env-check and neg-env on a lima VM (lima-x86: the one of experiments/timing-area) or on a fresh Colab VM, with a copy of the files below.
# Usage: env/remote.sh lima|lima-x86|colab      Results: flow/status/<platform>/
# The remote side never sees the repo. For Colab this uploads the files to a VM of the logged-in Google account.
set -euo pipefail
cd "$(dirname "$0")/.."
FILES="Makefile toolchain.md env/versions.mk env/check_env.py env/neg_env.py flow/status.py"
P=${1:-}
OUT=flow/status/$P
JOB="export STATUS_DIR=$OUT PYTHONDONTWRITEBYTECODE=1; make env-check; a=\$?; make neg-env; b=\$?; [ \$a = 0 ] && [ \$b = 0 ]"
pack() { COPYFILE_DISABLE=1 tar --no-xattrs -czf - $FILES; }

case $P in
  lima|lima-x86)
    VM=arvinsa-riscv64; [ "$P" = lima ] || VM=arvinsa-trial-b
    pack | limactl shell --workdir / $VM bash -c 'rm -rf ~/env-check && mkdir ~/env-check && tar xzf - -C ~/env-check'
    rc=0
    limactl shell --workdir / $VM bash -c "cd ~/env-check; $JOB" < /dev/null || rc=$?
    rm -rf "${OUT:?}"
    limactl shell --workdir / $VM bash -c "cd ~/env-check && tar czf - $OUT" < /dev/null | tar xzf - "$OUT"
    ;;
  colab)
    # The files travel inside the script, the results come back as the last line of its output.
    D=$(mktemp -d)
    trap '/bin/rm -rf "${D:?}"' EXIT
    { echo "T, J, O = '$(pack | base64 | tr -d '\n')', '$(echo "$JOB" | base64 | tr -d '\n')', '$OUT'"
      cat <<'PY'
import base64, os, subprocess, sys
os.makedirs("/content/env-check"); os.chdir("/content/env-check")
subprocess.run(["tar", "xzf", "-"], input=base64.b64decode(T), check=True)
r = subprocess.run(["bash", "-c", base64.b64decode(J).decode()], stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
print(r.stdout)
print("RESULT", r.returncode, base64.b64encode(subprocess.run(["tar", "czf", "-", O], stdout=subprocess.PIPE).stdout).decode())
PY
    } > "$D/job.py"
    # colab run releases the VM also when the script fails
    "${COLAB:-colab}" --auth=adc run -s arvinsa-env-check --timeout 600 "$D/job.py" < /dev/null > "$D/out"
    grep -v '^RESULT ' "$D/out"
    read -r _ rc data < <(grep '^RESULT ' "$D/out") || { echo "FAIL: no result from Colab"; exit 1; }
    rm -rf "${OUT:?}"
    echo "$data" | base64 -d | tar xzf - "$OUT"
    ;;
  *) sed -n '2,5p' "$0"; exit 1 ;;
esac
exit $rc
