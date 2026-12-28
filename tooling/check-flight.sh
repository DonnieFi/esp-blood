#!/usr/bin/env bash
# In-memory ROM, fixed SRAM relay and Duet. No device, radio or image output.
set -euo pipefail
umask 077
if [[ $# != 3 || ! "$1" =~ ^[a-z0-9]+$ || ! -d "$2" || ! -f "$3" ]]; then
  echo 'Usage: bash tooling/check-flight.sh TAG BLOOD_ESP ROM_ELF' >&2
  exit 2
fi
tag=$1
be=$(realpath -e -- "$2")
rom=$(realpath -e -- "$3")
cd "$(dirname "$0")/.."
py() { python3 -B "$@"; }
profiles=(duet duet-sized duet-confirmed flight)
for profile in "${profiles[@]}"; do
  for suffix in a b; do
    out=".local/$profile-$tag$suffix"
    if [[ -e "$out" || -L "$out" ]]; then
      echo 'Choose a fresh output tag.' >&2
      exit 2
    fi
  done
done
py - "$rom" <<'PY'
from pathlib import Path
import sys
sys.path.insert(0, "tests")
from c6_rom import SHA, pinned
pinned(Path(sys.argv[1]), SHA)
PY
for suffix in a b; do
  for profile in "${profiles[@]}"; do
    py "tooling/build_${profile//-/_}.py" "$be" "$tag$suffix"
  done
done
py - "$tag" "${profiles[@]}" <<'PY'
from hashlib import sha256
import json
from pathlib import Path
import sys

tag = sys.argv[1]
for profile in sys.argv[2:]:
    pin = Path("docs/firstlight", profile + ".json").read_bytes()
    a, b = (Path(".local", profile+"-"+tag+s) for s in "ab")
    name = "flight.json" if profile == "flight" else "provenance.json"
    first = (a/name).read_bytes()
    if first != (b/name).read_bytes():
        raise RuntimeError("different manifests: " + profile)
    if profile == "flight":
        # Compare both complete reports below: the raw builder does not emit
        # the independently reconstructed ledger or LLVM bitcode digest.
        detail = json.loads(pin)
        linked = (a/"linked.bc").read_bytes()
        if linked != (b/"linked.bc").read_bytes() or sha256(linked).hexdigest() != detail["linked_bc"]:
            raise RuntimeError("different Flight bitcode")
        manifest = {k: v for k, v in detail.items() if k not in ("ledger", "linked_bc")}
        if json.loads(first) != manifest:
            raise RuntimeError("unrecognized Flight manifest")
    elif first != pin:
        raise RuntimeError("unrecognized build: " + profile)
    hashes = json.loads(pin)["sha256"]
    for name, digest in hashes.items():
        data = (a/name).read_bytes()
        if data != (b/name).read_bytes() or sha256(data).hexdigest() != digest:
            raise RuntimeError("different " + name)
    print(profile, "matching artifacts", len(hashes), "and manifest")
PY
pair=(".local/flight-${tag}a" ".local/duet-confirmed-${tag}a")
for suffix in a b; do
  py tooling/flight_ledger.py ".local/flight-$tag$suffix" --check
done
py tests/flight_contract.py "${pair[@]}"
py tests/flight_rv32.py "${pair[@]}"
py tests/flight_header.py "${pair[@]}"
export FIRSTLIGHT_FLIGHT_DIR="$PWD/.local/flight-${tag}b"
export FIRSTLIGHT_DUET_DIR="$PWD/.local/duet-confirmed-${tag}b"
export TEAR_ROOT="${TEAR_ROOT:-$(npm root -g)/@anomaly/tear}"
node --test --test-concurrency=1 tests/flight.tear.test.mjs tests/duet.tear.test.mjs
py tests/flight_capsule.py "$FIRSTLIGHT_FLIGHT_DIR" "$FIRSTLIGHT_DUET_DIR"
py tests/rom_flight.py "$rom" "$FIRSTLIGHT_FLIGHT_DIR" "$FIRSTLIGHT_DUET_DIR"
py tests/flight_path.py "$rom" "$FIRSTLIGHT_FLIGHT_DIR" "$FIRSTLIGHT_DUET_DIR"
echo 'Flight verified offline only. No board, network interface or hardware clearance.'
