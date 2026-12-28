#!/usr/bin/env bash
# No USB device, network, board or flash image. A local ESP32-C6 ROM ELF is required.
set -euo pipefail
umask 077
if [[ $# != 3 || ! "$1" =~ ^[a-z0-9]+$ || ! -d "$2" || ! -f "$3" ]]; then
  echo 'Usage: bash tooling/check-beacon.sh TAG BLOOD_ESP ROM_ELF' >&2
  exit 2
fi
tag=$1
be=$(realpath -e -- "$2")
rom=$(realpath -e -- "$3")
cd "$(dirname "$0")/.."
stage=".local/beacon-relay-$tag"
app=".local/supervised-beacon-$tag"
for out in "${stage}a" "${stage}b" "${app}a" "${app}b"; do
  if [[ -e "$out" || -L "$out" ]]; then
    echo 'Choose a fresh output tag.' >&2
    exit 2
  fi
done
py() { python3 -B "$@"; }
for suffix in a b; do
  py tooling/build_beacon.py "$tag$suffix" --build "$be" --check
  py tooling/build_beacon_relay.py "$tag$suffix" --build "$be" --check
  py tests/beacon_evidence.py "$tag$suffix"
done
for f in _start.ll esp_app_main.ll trap.ll linked.bc machine.ll machine.o disassembly.txt; do
  cmp "${stage}a/loader/$f" "${stage}b/loader/$f"
  cmp "${app}a/$f" "${app}b/$f"
done
for f in relay.map relay.elf symbols.txt; do
  cmp "${stage}a/loader/$f" "${stage}b/loader/$f"
done
for f in supervised.map supervised.elf provenance.json; do
  cmp "${app}a/$f" "${app}b/$f"
done
export FIRSTLIGHT_BEACON_ELF="${app}a/supervised.elf"
images=("${stage}a/loader/relay.elf" "$FIRSTLIGHT_BEACON_ELF")
py tests/beacon_rv32.py "$FIRSTLIGHT_BEACON_ELF"
py tests/beacon_capsule.py "${images[@]}"
py tests/beacon_stage.py "${images[@]}"
py tests/rom_beacon.py "$rom" "${images[@]}"
py tests/beacon_cuts.py "$rom" "${images[@]}"
node --test tests/beacon.tear.test.mjs
echo 'Two fixed builds and one-core ROM reports verified offline. No hardware clearance.'
