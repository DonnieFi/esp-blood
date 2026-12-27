#!/usr/bin/env bash
set -euo pipefail
umask 077
cd "$(dirname "$0")/.."
be="${1:?path to nskier/blood-esp}"
test "$(git -C "$be" rev-parse HEAD)" = 39098ca5f6d9c5b92ae1b49b77b263cda110ee06
test -z "$(git -C "$be" status --porcelain --untracked-files=no)"
out="$PWD/.local/preflight"
mkdir -p "$out/upstream"
"$be/tools/blood-esp" doctor
"$be/tools/blood-esp" build "$PWD/firmware/preflight" bluecheck.main -o "$out/upstream" --name bluecheck --keep-ir --json
cd "$out"
# The upstream packer specifies 16 MB. Never write its .bin to Blue Eyes.
esptool --chip esp32c6 elf2image --flash-mode dio --flash-freq 80m --flash-size 4MB -o bluecheck-4m.bin upstream/bluecheck.elf
esptool --chip esp32c6 image-info bluecheck-4m.bin
llvm-size -A upstream/bluecheck.elf
# A freshly generated manifest checks storage, not equivalence to the bench run.
sha256sum -c ../../firmware/preflight/SHA256SUMS
sha256sum upstream/bluecheck.elf bluecheck-4m.bin > SHA256SUMS
sha256sum -c SHA256SUMS
