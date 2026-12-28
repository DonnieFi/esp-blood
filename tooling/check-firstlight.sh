#!/usr/bin/env bash
# Offline evidence only. Success here is not approval to program a board.
set -euo pipefail
umask 077
usage() {
  echo 'Usage: bash tooling/check-firstlight.sh TAG BLOOD_ESP (--app-only | --sdk IDF_BUILD)' >&2
  exit 2
}
[[ $# == 3 || $# == 4 ]] || usage
[[ "$1" =~ ^[a-z0-9]+$ ]] || usage
tag=$1
be=$(realpath -e -- "$2")
case $3 in
  --app-only) [[ $# == 3 ]] || usage; sdk="" ;;
  --sdk) [[ $# == 4 ]] || usage; sdk=$(realpath -e -- "$4")
         for asset in bootloader/bootloader.{bin,elf,map} bootloader/config/sdkconfig.h \
                      partition_table/partition-table.bin; do
           test -f "$sdk/$asset" || { echo "Missing SDK $asset" >&2; exit 2; }
         done ;;
  *) usage ;;
esac
cd "$(dirname "$0")/.."
unset PBT_REPLAY PBT_PROFILE
export PYTHONDONTWRITEBYTECODE=1
export TEAR_ROOT="${TEAR_ROOT:-$(npm root -g)/@anomaly/tear}"
node -e 'if (Number(process.versions.node.split(".")[0]) < 24 ||
  require(process.env.TEAR_ROOT + "/package.json").version !== "0.4.0") process.exit(1)'
py() { python3 -B "$@"; }
py tooling/elf_ledger.py "$tag" --build "$be" --check
py tests/elf_ledger_check.py "$tag"
first=".local/firstlight-$tag-firstlight/firstlight.elf"
standalone() { echo ".local/standalone-$tag-$1/standalone.elf"; }
supervised() { echo ".local/supervised-$tag-$1/supervised.elf"; }
py tests/layout.py "$first"
py tests/standalone.py "$(standalone reference)" "$first"
py tests/guard_boot.py "$(standalone guard)" "$(standalone reference)"
py tests/claim_boot.py "$(standalone claim)" "$(standalone guard)"
timer=$(standalone timer)
py tests/timer_boot.py "$timer"
py tests/app_frame.py "$timer"
for probe in cpu clock watch pins tx pace session; do
  py "tests/supervised_$probe.py" "$(supervised "$probe")"
done

if [[ -n "$sdk" ]]; then
  py tooling/baseline_ledger.py --sdk "$sdk" --check
  py tests/sdk_watchdog.py "$sdk"
  for check in load handoff; do
    py "tests/sdk_$check.py" "$sdk" "$timer"
  done
  for check in session regions entry deadline; do
    py "tests/sdk_$check.py" "$sdk" "$(supervised session)"
  done
  echo 'SDK replay complete (synthetic ROM and peripherals).'
else
  echo 'APP ONLY: no SDK or ROM handoff evidence requested.'
fi

FIRSTLIGHT_ELF=$(standalone guard)
FIRSTLIGHT_TIMER_ELF=$timer
FIRSTLIGHT_CLOCK_ELF=$(supervised clock)
FIRSTLIGHT_PACE_ELF=$(supervised pace)
export FIRSTLIGHT_ELF FIRSTLIGHT_TIMER_ELF FIRSTLIGHT_CLOCK_ELF FIRSTLIGHT_PACE_ELF
tap=".local/supervised-$tag-session/properties.tap"
node --test --test-reporter=tap tests/{guard,heartbeat,timer,dual_clock,pace}.tear.test.mjs | tee "$tap"
for expected in 'tests 5' 'pass 5' 'fail 0' 'skipped 0' 'cancelled 0'; do
  grep -Fxq "# $expected" "$tap" || { echo "Expected: $expected" >&2; exit 1; }
done
echo 'Offline verification passed. Physical gate: NO-GO. Never install a test-mailbox build.'
