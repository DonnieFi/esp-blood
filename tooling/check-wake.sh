#!/usr/bin/env bash
# Four independent builds, no device, sockets or output ESP image.
set -euo pipefail
umask 077
if [[ $# != 3 || ! "$1" =~ ^[a-z0-9]+$ || ! -d "$2" || ! -f "$3" ]]; then
  echo 'Usage: bash tooling/check-wake.sh TAG BLOOD_ESP ROM_ELF' >&2
  exit 2
fi
tag=$1
be=$(realpath -e -- "$2")
rom=$(realpath -e -- "$3")
cd "$(dirname "$0")/.."
for out in .local/{lease,wake}-"$tag"{a,b}; do
  if [[ -e "$out" || -L "$out" ]]; then
    echo 'Choose a fresh output tag.' >&2
    exit 2
  fi
done
command -v patch >/dev/null
py() { python3 -B "$@"; }
for variant in lease wake; do
  for suffix in a b; do
    py "tooling/build_$variant.py" "$be" "$tag$suffix"
  done
  base=".local/$variant-$tag"
  for f in provenance.json _start.ll ether.ll trap.ll moves.ll globals.ll target.ll air.ll \
      ram.ld linked.bc machine.ll machine.o symbols.txt air.map disassembly.txt air.elf \
      part-{0,1,2,3}.ll ws/ether/main.blood; do
    cmp "${base}a/$f" "${base}b/$f"
  done
  cmp "docs/firstlight/$variant.json" "${base}a/provenance.json"
done
before=".local/lease-${tag}a"
after=".local/wake-${tag}a"
py tests/wake_capsule.py "$before"
py tests/rom_wake.py "$rom" "$before"
py tests/wake_contract.py "$before" "$after"
py tests/wake_reset.py "$rom" "$before" "$after"
py tests/wake_edges.py "$before" "$after"
py tests/wake_peers.py "$rom" "$before" "$after"
export TEAR_ROOT="${TEAR_ROOT:-$(npm root -g)/@anomaly/tear}"
export FIRSTLIGHT_WAKE_DIR=".local/wake-${tag}b"
node --test tests/wake.tear.test.mjs
echo 'Retained-page and publication controls passed. No board or radio clearance.'
