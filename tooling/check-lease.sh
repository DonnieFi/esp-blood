#!/usr/bin/env bash
# Keep the original observations reproducible alongside the separate fix.
set -euo pipefail
umask 077
if [[ $# != 2 || ! "$1" =~ ^[a-z0-9]+$ || ! -d "$2" ]]; then
  echo 'Usage: bash tooling/check-lease.sh TAG BLOOD_ESP' >&2
  exit 2
fi
tag=$1
upstream=$(realpath -e -- "$2")
cd "$(dirname "$0")/.."
first=".local/lease-${tag}a"
second=".local/lease-${tag}b"
for name in "$first" "$second"; do
  if [[ -e "$name" || -L "$name" ]]; then
    echo 'Choose a fresh output tag.' >&2
    exit 2
  fi
done
command -v patch >/dev/null
py() { python3 -B "$@"; }
bash tooling/check-air.sh "$tag" "$upstream"
control=".local/airnet-${tag}a"
py tooling/build_lease.py "$upstream" "${tag}a"
py tooling/build_lease.py "$upstream" "${tag}b"
for file in provenance.json linked.bc machine.ll machine.o air.map air.elf disassembly.txt symbols.txt; do
  cmp "$first/$file" "$second/$file"
done
py tests/lease_contract.py "$control" "$first"
py tests/lease_cases.py "$control" "$second"
py tests/lease_peers.py "$second" ".local/network-air-$tag/net.elf" ".local/station-air-$tag/net.elf"
export TEAR_ROOT="${TEAR_ROOT:-$(npm root -g)/@anomaly/tear}"
export FIRSTLIGHT_LEASE_DIR="$first"
node --test tests/lease.tear.test.mjs
echo 'Original controls and transaction-bound lease checks complete. No device, socket or radio.'
