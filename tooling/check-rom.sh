#!/usr/bin/env bash
# Operates on pinned local reference files and already-built, tagged ELFs only.
set -euo pipefail
umask 077
usage() {
  echo 'Usage: bash tooling/check-rom.sh TAG ROM_ELF IDF_BUILD' >&2
  exit 2
}
[[ $# == 3 && "$1" =~ ^[a-z0-9]+$ ]] || usage
tag=$1
[[ -f "$2" && -d "$3" ]] || usage
rom=$(realpath -e -- "$2")
sdk=$(realpath -e -- "$3")
cd "$(dirname "$0")/.."
arrival=".local/supervised-arrival-$tag/supervised.elf"
owned=".local/supervised-owned-$tag/supervised.elf"
session=".local/supervised-$tag-session/supervised.elf"
for file in "$arrival" "$owned" "$session" "$sdk"/bootloader/bootloader.{bin,elf,map} \
            "$sdk/bootloader/config/sdkconfig.h" "$sdk/partition_table/partition-table.bin"; do
  [[ -f "$file" ]] || { echo 'Missing tagged build or reference file; see docs/firstlight/rom.md.' >&2; exit 2; }
done
export PYTHONDONTWRITEBYTECODE=1
py() { python3 -B "$@"; }
py tests/rom_reset.py "$rom"
py tests/loader_reference.py "$sdk" "$session"
py tooling/baseline_ledger.py --sdk "$sdk" --check
py tooling/elf_ledger.py "$tag" --check
for probe in arrival owned; do
  py tooling/direct.py "$probe" "$tag" --check
done
py tests/rom_main.py "$rom"
py tests/rom_watch.py "$sdk" "$rom" "$arrival" "$owned"
py tests/rom_load.py "$rom" "$arrival" "$owned"
py tests/rom_sdk.py "$rom" "$sdk"
py tests/rom_init.py "$rom" "$sdk"
py tests/rom_factory.py "$rom" "$sdk" "$session"
echo 'C6 ROM evidence reproduced offline. No grant, no physical boot. Hardware NO-GO.'
