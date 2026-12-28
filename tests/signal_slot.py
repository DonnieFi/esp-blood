"""Check one reversible Signal app window, using only pinned build products."""
import argparse
from hashlib import sha256
from pathlib import Path

from app_frame import SLOT, built
from firstlight_rv32 import check
from sdk_handoff import TABLE_HASH
from sdk_load import SDK_BIN, SDK_ELF
from sdk_seam import OK, verdict
from sector_seam import (
    BLOCK,
    FRAME_BYTES,
    NATIVE_BYTES,
    NATIVE_SHA,
    SIZE,
    SPAN,
    STOP,
    build_file,
    checked_retry,
)
from signal_rv32 import FRAME, SHA


def compare(sdk, elf, native):
    app = build_file(native, NATIVE_BYTES, NATIVE_SHA)
    loader = build_file(sdk / "bootloader/bootloader.bin", 22064, SDK_BIN)
    table = build_file(sdk / "partition_table/partition-table.bin", 3072, TABLE_HASH)
    build_file(sdk / "bootloader/bootloader.elf", 562692, SDK_ELF)
    build_file(elf, 9520, SHA)
    _, raw, text = built(elf, SHA)
    check(len(raw) == FRAME_BYTES and sha256(raw).hexdigest() == FRAME, "wrong Signal input")
    check(SLOT == 0x10000 and STOP == 0x21000 and SPAN == 17 * BLOCK, "unreviewed window")
    tail = app[len(raw):SPAN]
    check(len(tail) == 3984 and all(b != 255 for b in tail), "unreviewed trailing bytes")
    # No backup input. Model all other bytes with deterministic nonblank canaries.
    media = bytearray(bytes(range(256)) * (SIZE // 256))
    media[:len(loader)] = loader
    media[0x8000:0x8000+len(table)] = table
    media[SLOT:SLOT+len(app)] = app
    baseline = bytes(media)
    window = raw + tail
    check(len(window) == SPAN, "wrong trial size")
    media[SLOT:STOP] = window
    trial = bytes(media)
    check(trial[:SLOT] == baseline[:SLOT] and trial[SLOT+len(raw):] == baseline[SLOT+len(raw):],
          "changed neighboring bytes")
    verdict(sdk, trial, text, OK)
    restored = checked_retry(baseline, trial)
    check(restored == baseline, "rollback mismatch")
    verdict(sdk, restored, None, OK)
    print("Trial window:", sha256(window).hexdigest())
    print("Original window:", sha256(app[:SPAN]).hexdigest())
    print("SDK verified both app frames; exact synthetic rollback. No device or image output.")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("sdk", "elf", "native"):
        parser.add_argument(name, type=Path)
    args = parser.parse_args()
    compare(args.sdk, args.elf, args.native)
