"""Check a specific saved IDF build, never a flash dump or connected device."""
import argparse
from hashlib import sha256
from pathlib import Path
from struct import unpack_from

from firstlight_rv32 import Image, Rejected, check


def pinned(path, expected):
    check(path.is_file(), f"expected build file: {path.name}")
    data = path.read_bytes()
    check(sha256(data).hexdigest() == expected, f"different reference: {path.name}")
    return data


def verify(root, elf):
    loader = root / "bootloader"
    image = pinned(loader / "bootloader.bin",
                   "6720af6312e64cbccd35fbfff3c37ee774d3d3bc358dfc9be467e3cef95fdbd0")
    table = pinned(root / "partition_table/partition-table.bin",
                   "5295e8c42d6fb5f95e4e8a185932c6191d27cfc5078322475347e40e71af815a")
    config = (loader / "config/sdkconfig.h").read_text().splitlines()
    for item in ("IDF_TARGET_ESP32C6 1", "BOOTLOADER_WDT_ENABLE 1", "BOOTLOADER_WDT_TIME_MS 9000",
                 "ESPTOOLPY_FLASHSIZE_4MB 1", "ESPTOOLPY_FLASHMODE_DIO 1", "ESPTOOLPY_FLASHFREQ_80M 1"):
        check("#define CONFIG_" + item in config, f"config mismatch: {item}")

    # Fixed pins above; not a general ESP parser, signature or boot verifier.
    check(image[:4] == bytes.fromhex("e9030220") and image[12:14] == b"\x0d\x00", "C6 header")
    check(sha256(image[:-32]).digest() == image[-32:], "appended digest mismatch")
    check(len(image) <= 0x8000, "loader reaches partition table")
    entry, = unpack_from("<I", image, 4)
    cursor = 24
    spans = []
    for _ in range(image[1]):
        start, length = unpack_from("<II", image, cursor)
        spans.append((start, start + length))
        cursor += 8 + length
    check(any(lo <= entry < hi for lo, hi in spans), "entry outside segments")
    check(cursor < len(image) - 32, "truncated loader")
    partitions = []
    for offset in range(0, len(table), 32):
        magic, kind, sub, base, size = unpack_from("<HBBII", table, offset)
        if magic != 0x50AA:
            break
        if kind == 0:
            partitions.append((sub, base, size))
    check(partitions == [(0, 0x10000, 1536000)], "unexpected factory slot")
    app = Image(elf)
    for address, size, _, _ in app.loads:
        check(0x40800000 <= address < address + size <= 0x40810000, "outside experiment window")
        check(all(address + size <= lo or address >= hi for lo, hi in spans), "RAM overlap")
    print(f"saved loader entry {entry:#x}; factory [0x10000, 0x187000); RTC WDT setting 9000 ms")
    for lo, hi in sorted(spans):
        print(f"loader RAM [{lo:#x}, {hi:#x})")
    print("No overlap with SRAM test loads. Live handoff unknown. NO-GO.")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("idf_build", type=Path)
    parser.add_argument("timed_elf", type=Path)
    args = parser.parse_args()
    try:
        verify(args.idf_build, args.timed_elf)
    except (OSError, Rejected) as exc:
        parser.exit(1, f"reference check failed: {exc}\n")
