#!/usr/bin/env bash
# One emulated core, two Blood stacks. No hardware or network interface.
set -euo pipefail
umask 077
if [[ $# != 3 || ! "$1" =~ ^[a-z0-9]+$ || ! -d "$2" || ! -f "$3" ]]; then
  echo 'Usage: bash tooling/check-duet.sh TAG BLOOD_ESP ROM_ELF' >&2
  exit 2
fi
tag=$1
be=$(realpath -e -- "$2")
rom=$(realpath -e -- "$3")
cd "$(dirname "$0")/.."
py() { python3 -B "$@"; }
profiles=(duet duet-sized duet-confirmed)
for profile in "${profiles[@]}"; do
  for suffix in a b; do
    out=".local/$profile-$tag$suffix"
    if [[ -e "$out" || -L "$out" ]]; then
      echo 'Choose a fresh output tag.' >&2
      exit 2
    fi
  done
done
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
    if pin != (a/"provenance.json").read_bytes() or pin != (b/"provenance.json").read_bytes():
        raise RuntimeError("unrecognized build: " + profile)
    proof = json.loads(pin)
    for name, digest in proof["sha256"].items():
        data = (a/name).read_bytes()
        if data != (b/name).read_bytes() or sha256(data).hexdigest() != digest:
            raise RuntimeError("different " + name)
    print(profile, "matching artifacts", len(proof["sha256"]), "and manifest")
PY
old=".local/duet-${tag}a"
sized=".local/duet-sized-${tag}a"
final=".local/duet-confirmed-${tag}a"
py tests/duet_contract.py "$old"
py tests/duet_wire.py "$old"
py tests/duet_sized.py "$old" "$sized"
py tests/duet_confirmed.py "$sized" "$final"
py tests/duet_sender.py "$final"
py tests/duet_faults.py "$final"
py tests/duet_faults.py "$final" --sweep
py tests/duet_capsule.py "$final"
export FIRSTLIGHT_DUET_DIR="$PWD/.local/duet-confirmed-${tag}b"
py tests/rom_duet.py "$rom" "$FIRSTLIGHT_DUET_DIR"
export TEAR_ROOT="${TEAR_ROOT:-$(npm root -g)/@anomaly/tear}"
node --test tests/duet.tear.test.mjs
echo 'Duet verified offline: no physical boot, socket, radio or hardware clearance.'
