#!/usr/bin/env bash
# C6 ROM reference + two clean builds of each Blood stage. No hardware.
set -euo pipefail
umask 077
if [[ $# != 3 || ! "$1" =~ ^[a-z0-9]+$ || ! -d "$2" || ! -f "$3" ]]; then
  echo 'Usage: bash tooling/check-relay.sh TAG BLOOD_ESP ROM_ELF' >&2
  exit 2
fi
tag=$1
be=$(realpath -e -- "$2")
rom=$(realpath -e -- "$3")
cd "$(dirname "$0")/.."
stage=".local/relay-$tag"
app=".local/supervised-inherited-r$tag"
for out in "${stage}a" "${stage}b" "${app}a" "${app}b"; do
  if [[ -e "$out" || -L "$out" ]]; then
    echo 'Choose a fresh output tag.' >&2
    exit 2
  fi
done
py() { python3 -B "$@"; }
for suffix in a b; do
  py tooling/build_relay.py "$be" "$tag$suffix"
  py tooling/relay_ledger.py "$stage$suffix" --check
  py tooling/direct.py inherited "r$tag$suffix" --build "$be" --check
done
for dir in "$stage" "$app"; do
  for f in _start.ll esp_app_main.ll trap.ll machine.ll machine.o provenance.json; do
    cmp "${dir}a/$f" "${dir}b/$f"
  done
done
export FIRSTLIGHT_RELAY_ELF="${stage}a/relay.elf"
export FIRSTLIGHT_INHERITED_ELF="${app}a/supervised.elf"
cmp "$FIRSTLIGHT_RELAY_ELF" "${stage}b/relay.elf"
cmp "$FIRSTLIGHT_INHERITED_ELF" "${app}b/supervised.elf"
images=("$FIRSTLIGHT_RELAY_ELF" "$FIRSTLIGHT_INHERITED_ELF")
py tests/relay_contract.py "${stage}a"
py tests/direct_inherited.py "$FIRSTLIGHT_INHERITED_ELF"
py tests/relay_capsule.py "${images[@]}"
py tests/relay_rv32.py "${images[@]}"
py tests/rom_relay.py "$rom" "${images[@]}"
py tests/rom_blank.py "$rom"
node --test tests/{inherited,relay}.tear.test.mjs
echo 'ROM to Blood relay to Blood app verified offline. Hardware remains NO-GO.'
