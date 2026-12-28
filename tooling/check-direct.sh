#!/usr/bin/env bash
# Rebuild the two conditional SRAM fixtures. Never produces a device image.
set -euo pipefail
umask 077
if [[ $# != 2 || ! "$1" =~ ^[a-z0-9]+$ ]]; then
  echo 'Usage: bash tooling/check-direct.sh TAG BLOOD_ESP' >&2
  exit 2
fi
tag=$1
be=$(realpath -e -- "$2")
cd "$(dirname "$0")/.."
export PYTHONDONTWRITEBYTECODE=1
export TEAR_ROOT="${TEAR_ROOT:-$(npm root -g)/@anomaly/tear}"
unset PBT_REPLAY PBT_PROFILE
node -e 'if (Number(process.versions.node.split(".")[0]) < 24 ||
  require(process.env.TEAR_ROOT + "/package.json").version !== "0.4.0") process.exit(1)'
for probe in arrival owned; do
  if [[ -e .local/supervised-$probe-$tag || -L .local/supervised-$probe-$tag ]]; then
    echo 'Choose a fresh tag for both builds.' >&2
    exit 2
  fi
done
for probe in arrival owned; do
  python3 -B tooling/direct.py "$probe" "$tag" --build "$be" --check
done
for test in arrival entry; do
  python3 -B "tests/direct_$test.py" ".local/supervised-arrival-$tag/supervised.elf"
done
out=".local/supervised-owned-$tag"
for test in owned refusals output counter; do
  python3 -B "tests/direct_$test.py" "$out/supervised.elf"
done
node --test --test-reporter=tap tests/ram.tear.test.mjs | tee "$out/ram.tap"
for expected in 'tests 1' 'pass 1' 'fail 0' 'skipped 0' 'cancelled 0'; do
  grep -Fxq "# $expected" "$out/ram.tap" || { echo "Expected: $expected" >&2; exit 1; }
done
echo 'SRAM simulation reproduced. Hardware NO-GO: modeled ROM and conditional watchdog state.'
