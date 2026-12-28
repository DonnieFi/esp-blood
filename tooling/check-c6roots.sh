#!/usr/bin/env bash
# Blood sources -> C6 target -> LLVM / RV32 -> storage, ROM, packet and LED tests. No device.
set -euo pipefail
umask 077
if [[ $# != 3 || ! "$1" =~ ^[a-z0-9]+$ || ! -d "$2" || ! -f "$3" ]]; then
  echo 'Usage: bash tooling/check-c6roots.sh TAG BLOOD_ESP ROM_ELF' >&2
  exit 2
fi
tag=$1
be=$(realpath -e -- "$2")
rom=$(realpath -e -- "$3")
cd "$(dirname "$0")/.."
for suffix in a b; do
  out=".local/roots-$tag$suffix"
  if [[ -e "$out" || -L "$out" ]]; then
    echo 'Choose a fresh output tag.' >&2
    exit 2
  fi
done
python3 -B - "$rom" <<'PY'
from pathlib import Path
import sys
sys.path.insert(0, "tests")
from c6_rom import SHA, pinned
pinned(Path(sys.argv[1]), SHA)
PY
for suffix in a b; do
  name="$tag$suffix"
  python3 -B tooling/build_c6roots.py "$be" "$name"
  python3 -B tooling/c6roots_ledger.py ".local/roots-$name" --check
done
python3 -B - "$tag" <<'PY'
import json
from pathlib import Path
import sys

a, b = (Path(".local", "roots-"+sys.argv[1]+s) for s in "ab")
report = json.loads(Path("docs/firstlight/c6-roots.json").read_bytes())
files = [Path(k, f) for k, v in report["profiles"].items() for f in v["sha256"]]
files.extend(map(Path, ("source.ll", "sram.ll", "link-inputs.json")))
for f in files:
    if (a/f).read_bytes() != (b/f).read_bytes():
        raise RuntimeError("build mismatch: "+str(f))
print("Identical build artifacts:", len(files))
PY
python3 -B tests/c6_operand.py "$be" ".local/roots-${tag}a"
python3 -B tests/c6roots.py "$rom" ".local/roots-${tag}a"
