#!/usr/bin/env bash
# Original ROM and SDK, two fresh Blood builds, no flash image output.
set -euo pipefail
umask 077
if [[ $# != 4 || ! "$1" =~ ^[a-z0-9]+$ || ! -d "$2" || ! -f "$3" || ! -d "$4" ]]; then
  echo 'Usage: bash tooling/check-witness.sh TAG BLOOD_ESP ROM_ELF IDF_BUILD' >&2
  exit 2
fi
tag=$1
be=$(realpath -e -- "$2")
rom=$(realpath -e -- "$3")
sdk=$(realpath -e -- "$4")
cd "$(dirname "$0")/.."
out=supervised-witness-$tag
control=supervised-session-witness-$tag
for name in "$control" "${out}a" "${out}b"; do
  if [[ -e .local/$name || -L .local/$name ]]; then
    echo 'Choose a fresh output tag.' >&2
    exit 2
  fi
done
py() { python3 -B "$@"; }
py - "$rom" "$sdk" <<'PY'
import sys
from pathlib import Path
sys.path.insert(0, "tests")
from c6_rom import SHA, pinned
from sdk_handoff import TABLE_HASH
from sdk_load import SDK_BIN, SDK_ELF

sdk = Path(sys.argv[2])
pinned(Path(sys.argv[1]), SHA)
pinned(sdk / "bootloader/bootloader.elf", SDK_ELF)
pinned(sdk / "bootloader/bootloader.bin", SDK_BIN)
pinned(sdk / "partition_table/partition-table.bin", TABLE_HASH)
PY
for suffix in a b; do
  py tooling/build_witness.py "$tag$suffix" --build "$be" --check
done
for file in provenance.json machine.o machine.ll supervised.map supervised.elf; do
  cmp ".local/${out}a/$file" ".local/${out}b/$file"
done
elf=".local/${out}a/supervised.elf"
py tests/rtc_witness.py "$elf"
FIRSTLIGHT_WITNESS_ELF="$elf" PBT_SEED="${PBT_SEED:-1166656}" \
  node --test --test-concurrency=1 tests/rtc_witness.tear.test.mjs
py tooling/build-supervised.py "$be" --probe session --name "$control"
py tests/rom_factory.py "$rom" "$sdk" ".local/$control/supervised.elf"
py tests/rom_witness.py "$rom" "$sdk" "$elf"
echo 'Offline RTC witness reproduced. Neither ELF authorizes hardware use.'
