#!/usr/bin/env bash
# Replay the direct LED refusals. All reset and SRAM inputs are synthetic.
set -euo pipefail
umask 077
if [[ $# != 3 || ! "$1" =~ ^[a-z0-9]+$ || ! -d "$2" || ! -f "$3" ]]; then
  echo 'Usage: bash tooling/check-expiry.sh TAG BLOOD_ESP ROM_ELF' >&2
  exit 2
fi
tag=$1
be=$(realpath -e -- "$2")
rom=$(realpath -e -- "$3")
cd "$(dirname "$0")/.."
app=".local/supervised-owned-$tag"
for out in "${app}a" "${app}b"; do
  if [[ -e "$out" || -L "$out" ]]; then
    echo 'Choose a fresh output tag.' >&2
    exit 2
  fi
done
py() { python3 -B "$@"; }
for suffix in a b; do
  py tooling/direct.py owned "$tag$suffix" --build "$be" --check
done
for f in _start.ll esp_app_main.ll trap.ll linked.bc machine.ll machine.o disassembly.txt \
    supervised.map supervised.elf provenance.json; do
  cmp "${app}a/$f" "${app}b/$f"
done
export FIRSTLIGHT_OWNED_ELF="${app}a/supervised.elf"
py tests/direct_owned.py "$FIRSTLIGHT_OWNED_ELF"
py tests/direct_counter.py "$FIRSTLIGHT_OWNED_ELF"
for test in rom_causes rom_expiry rom_retry rom_latched; do
  py "tests/$test.py" "$rom" "$FIRSTLIGHT_OWNED_ELF"
done
node --test tests/expiry.tear.test.mjs
echo 'Replayed simulated resets and retained-state controls. No physical clearance.'
