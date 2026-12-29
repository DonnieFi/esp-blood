#!/bin/sh
# From the repository root. No download, port open, reset or flash operation.
set -eu
ulimit -c 0
export LC_ALL=C PYTHONDONTWRITEBYTECODE=1
: "${XEMU:?Set XEMU to the pinned host emulator source directory}"
out=${1:?Pass a new output directory}
mkdir -p "$(dirname "$out")"
mkdir "$out"
(
    cd "$XEMU/src"
    sha256sum -c - <<'SHA'
251cdf3ab203297b9f42d266d747def6b263ad8479df9adeaff5bc0d6ac47838  cpu.c
c827a3cc546dc47d7db6dc11abec894d8f390cdead962b440963210103eb7056  emu.h
0a35c472b521327cc56395f31f264b1b9bf4a2b1dd3eccb299fb7a1a458050ab  chip_profile.h
SHA
)
for run in a b; do
    python3 tooling/build_lx106.py "$out/$run"
    cmp "$out/$run/ledger.json" docs/esp8266/payload.json
    cmp "$out/$run/pulse.map" docs/esp8266/pulse.map
    cmp "$out/$run/symbols.txt" docs/esp8266/symbols.txt
done
for f in target.ll small.ll raw.mir selected.mir pulse.o pulse.elf pulse.raw.map pulse.map \
         symbols.txt disassembly.txt pulse.ram.bin ledger.json; do
    cmp "$out/a/$f" "$out/b/$f"
done
esptool --chip esp8266 image-info "$out/a/pulse.ram.bin"
cc -O2 -ffunction-sections -Wl,--gc-sections -I"$XEMU/src" tests/lx106/replay.c -o "$out/replay"
"$out/replay" "$out/a/pulse.ram.bin"

# Mutate in memory only. Require explicit rejection, not arbitrary process failure.
PYTHONPATH="tooling${PYTHONPATH:+:$PYTHONPATH}" python3 - "$out/a" <<'PY'
import re
import subprocess
import sys
from pathlib import Path

from build_lx106 import IMAGE, check_image, require

base = Path(sys.argv[1])
shard, = (p for p in (base / "ir").iterdir() if re.fullmatch(r"\d+-shard_\d+\.ll", p.name))
for stage, source, marker in (
    ("front", shard, "load i32, ptr %clp_2"),
    ("front", shard, "store i32 %r_3, ptr %csp_2"),
    ("machine", base / "raw.mir", "__lx106_ccount"),
    ("machine", base / "raw.mir", "__lx106_rsil15"),
):
    original = source.read_text()
    require(marker in original, "Absent mutation target")
    r = subprocess.run([base / "lxtarget", stage], input=original.replace(marker, "bad"),
                       text=True, capture_output=True, check=False)
    require(r.returncode == 101 and "assertion_failed" in r.stderr, "Selector accepted drift")

image = (base / IMAGE).read_bytes()
for i in (0, 4, 8, 12, 16, 80, 354, 356, 367):
    damaged = bytearray(image)
    damaged[i] ^= 1
    try:
        check_image(damaged, 0x40100040, image[16:356])
    except SystemExit as exc:
        require("Wrong E9" in str(exc), "Unexpected error")
    else:
        raise SystemExit(f"Accepted mutation at {i}")
print("PASS: two clean builds, four selector and nine image rejections")
PY
