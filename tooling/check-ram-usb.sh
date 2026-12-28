#!/usr/bin/env bash
# Original C6 ROM and beacon, memory-only peer. No serial port or image file.
set -euo pipefail
umask 077
if [[ $# != 3 || ! "$1" =~ ^[a-z0-9]+$ || ! -d "$2" || ! -f "$3" ]]; then
  echo 'Usage: bash tooling/check-ram-usb.sh TAG BLOOD_ESP ROM_ELF' >&2
  exit 2
fi
tag=$1
be=$(realpath -e -- "$2")
rom=$(realpath -e -- "$3")
cd "$(dirname "$0")/.."
app=".local/supervised-beacon-$tag"
for out in "${app}a" "${app}b"; do
  if [[ -e "$out" || -L "$out" ]]; then
    echo 'Choose a fresh output tag.' >&2
    exit 2
  fi
done
py() { python3 -B "$@"; }
for suffix in a b; do
  py tooling/build_beacon.py "$tag$suffix" --build "$be" --check
done
for f in _start.ll esp_app_main.ll trap.ll linked.bc machine.ll machine.o disassembly.txt \
    supervised.map supervised.elf symbols.txt provenance.json; do
  cmp "${app}a/$f" "${app}b/$f"
done
export FIRSTLIGHT_BEACON_ELF="${app}a/supervised.elf"
py tests/beacon_rv32.py "$FIRSTLIGHT_BEACON_ELF"
py tests/ram_peer.py "$FIRSTLIGHT_BEACON_ELF"
for source in ram_select ram_copy ram_beacon ram_witness; do
  py "tests/$source.py" "$rom" "${app}b/supervised.elf"
done
export TEAR_ROOT="${TEAR_ROOT:-$(npm root -g)/@anomaly/tear}"
node --test tests/beacon.tear.test.mjs
echo 'Original RAM handoff observed. Default SLC path refuses output. Physical NO-GO.'
