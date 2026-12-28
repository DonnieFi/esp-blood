#!/usr/bin/env bash
# Separate reproducible builds for the raw frame device and the station.
set -euo pipefail
umask 077
if [[ $# != 2 || ! "$1" =~ ^[a-z0-9]+$ || ! -d "$2" ]]; then
  echo 'Usage: bash tooling/check-network.sh TAG BLOOD_ESP' >&2
  exit 2
fi
tag=$1
upstream=$(realpath -e -- "$2")
cd "$(dirname "$0")/.."
net=".local/network-$tag"
sta=".local/station-$tag"
for name in "$net" "$net-repeat" "$sta" "$sta-repeat"; do
  if [[ -e "$name" || -L "$name" ]]; then
    echo 'Choose a fresh output tag.' >&2
    exit 2
  fi
done
py() { python3 -B "$@"; }
for suffix in "" "-repeat"; do
  py tooling/build-network.py "$upstream" --name "network-$tag$suffix"
  py tooling/build-network.py "$upstream" --name "station-$tag$suffix" --station
done
for name in "$net" "$sta"; do
  cmp "$name/net.elf" "$name-repeat/net.elf"
  cmp "$name/provenance.json" "$name-repeat/provenance.json"
done
for test in network_contract frame_rv32 network_wire network_dhcp; do
  py "tests/$test.py" "$net/net.elf"
done
py tests/station_contract.py "$net" "$sta"
py tests/station_rv32.py "$sta/net.elf"
py tests/station_udp.py "$sta/net.elf"
py tests/station_peers.py "$net/net.elf" "$sta/net.elf"
export TEAR_ROOT="${TEAR_ROOT:-$(npm root -g)/@anomaly/tear}"
export FIRSTLIGHT_NETWORK_ELF="$net/net.elf" FIRSTLIGHT_STATION_ELF="$sta/net.elf"
node --test tests/network.tear.test.mjs tests/station.tear.test.mjs
echo 'Offline memory-only network suite complete. No radio or hardware test.'
