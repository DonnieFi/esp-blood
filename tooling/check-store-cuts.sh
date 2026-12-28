#!/usr/bin/env bash
# Offline only. The sole storage backend is the existing Blood RAM NOR mock.
set -euo pipefail
umask 077
if [[ $# != 2 || ! "$1" =~ ^[a-z0-9][a-z0-9_-]{0,31}$ || ! -d "$2" ]]; then
  echo 'Usage: bash tooling/check-store-cuts.sh TAG BLOOD_ESP' >&2
  exit 2
fi
tag=$1
be=$(realpath -e -- "$2")
cd "$(dirname "$0")/.."
python3 -B tests/store_ledger.py "$tag" "$be"
first=".local/store-cuts-${tag}a/store.elf"
export FIRSTLIGHT_STORE_ELF="$PWD/.local/store-cuts-${tag}b/store.elf"
export TEAR_ROOT="${TEAR_ROOT:-$(npm root -g)/@anomaly/tear}"
python3 -B tests/store_cuts.py "$first"
node --test tests/store_cuts.tear.test.mjs
python3 -B tests/store_cuts.py "$FIRSTLIGHT_STORE_ELF" --sweep
echo 'RV32 prefix recovery verified in RAM only. No physical power-loss claim.'
