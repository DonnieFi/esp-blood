#!/bin/sh
# Two complete Blood builds plus ESP8266 v1 flash packaging. No serial I/O.
set -eu
export LC_ALL=C PYTHONDONTWRITEBYTECODE=1
out=${1:?Pass a new output directory}
sh tests/lx106/offline.sh "$out"
for run in a b; do
    python3 tooling/pack_lx106.py "$out/$run"
    cmp "$out/$run/flash/flash.json" docs/esp8266/flash.json
done
image="$out/a/flash/pulse.flash.bin"
cmp "$image" "$out/b/flash/pulse.flash.bin"
esptool --chip esp8266 image-info "$image"
"$out/replay" "$image"
PYTHONPATH="tooling${PYTHONPATH:+:$PYTHONPATH}" python3 - "$out/a" <<'PY'
import sys
from pathlib import Path
from pack_lx106 import FLASH, validate

base = Path(sys.argv[1])
image = (base / "flash" / FLASH).read_bytes()
ram = (base / "pulse.ram.bin").read_bytes()
raw = ram[16:356]
validate(image, ram, raw)


def reject(candidate):
    try:
        validate(candidate, ram, raw)
    except SystemExit as exc:
        if str(exc) != "Wrong flash image":
            raise
    else:
        raise SystemExit("Invalid flash candidate accepted")


for i in range(8 * len(image)):
    candidate = bytearray(image)
    candidate[i // 8] ^= 1 << (i % 8)
    reject(candidate)
reject(ram)
reject(image[:-1])
reject(image + b"\xff")
# The XOR still balances if two segment bits in different bytes are flipped.
candidate = bytearray(image)
candidate[16] ^= 1
candidate[17] ^= 1
reject(candidate)
print("PASS: rejected 2944 bit flips, RAM header, truncation, extra byte and balanced XOR")
PY
