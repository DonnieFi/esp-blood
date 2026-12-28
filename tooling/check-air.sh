#!/usr/bin/env bash
# Same upstream data, two independent variants, no board, sockets or radio.
set -euo pipefail
umask 077
if [[ $# != 2 || ! "$1" =~ ^[a-z0-9]+$ || ! -d "$2" ]]; then
  echo 'Usage: bash tooling/check-air.sh TAG BLOOD_ESP' >&2
  exit 2
fi
tag=$1
upstream=$(realpath -e -- "$2")
cd "$(dirname "$0")/.."
net=".local/network-air-$tag"
sta=".local/station-air-$tag"
left=".local/air-$tag"
right=".local/airnet-$tag"
for name in "$net" "$sta" "$left"a "$left"b "$right"a "$right"b; do
  if [[ -e "$name" || -L "$name" ]]; then
    echo 'Choose a fresh output tag.' >&2
    exit 2
  fi
done
py() { python3 -B "$@"; }

# Bind the control group to its original manifests before a comparison.
py tooling/build-network.py "$upstream" --name "network-air-$tag"
py tooling/build-network.py "$upstream" --name "station-air-$tag" --station
py tests/station_contract.py "$net" "$sta"
py tests/station_peers.py "$net/net.elf" "$sta/net.elf"

for suffix in a b; do
  py tooling/build_air.py "$upstream" "$tag$suffix"
  py tooling/build_airnet.py "$upstream" "$tag$suffix"
done
for stem in "$left" "$right"; do
  for file in provenance.json linked.bc machine.ll machine.o air.map air.elf disassembly.txt symbols.txt; do
    cmp "$stem"a/"$file" "$stem"b/"$file"
  done
done
py tests/air_rv32.py "$left"a
py tests/air_evidence.py "$left"b
py tests/airnet_contract.py "$right"a
py tests/airnet_rv32.py "$right"b
py tests/airnet_cases.py "$right"a "$sta/net.elf"
py tests/airnet_peers.py "$right"b "$net/net.elf" "$sta/net.elf"
export TEAR_ROOT="${TEAR_ROOT:-$(npm root -g)/@anomaly/tear}"
export FIRSTLIGHT_AIR_DIR="$left"a
node --test tests/air.tear.test.mjs
echo 'Offline frame and NetStack checks complete. No hardware or RF test.'
