#!/usr/bin/env bash
# A fresh passive diagnostic and two independent observation runs. No device.
set -euo pipefail
umask 077
if [[ $# != 3 || ! "$1" =~ ^[a-z0-9]+$ || ! -d "$2" || ! -f "$3" ]]; then
  echo 'Usage: bash tooling/check-inherited.sh TAG BLOOD_ESP ROM_ELF' >&2
  exit 2
fi
tag=$1
be=$(realpath -e -- "$2")
rom=$(realpath -e -- "$3")
cd "$(dirname "$0")/.."
dir=".local/supervised-inherited-$tag"
for suffix in a b; do
  if [[ -e "$dir$suffix" || -L "$dir$suffix" ]]; then
    echo 'Choose a fresh output tag.' >&2
    exit 2
  fi
done
py() { python3 -B "$@"; }
for suffix in a b; do
  py tooling/direct.py inherited "$tag$suffix" --build "$be" --check
done
elf="${dir}a/supervised.elf"
cmp "$elf" "${dir}b/supervised.elf"
py tests/direct_inherited.py "$elf"
py tests/rom_inherited.py "$rom" "$elf"
py tests/inherited_faults.py "$rom" "$elf"
FIRSTLIGHT_INHERITED_ELF="$elf" node --test tests/inherited.tear.test.mjs
echo 'Passive C6 diagnostic reproduced. No physical trial or time assurance.'
