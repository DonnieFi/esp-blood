"""Check both baseline ledgers using raw ELF records and instruction boundaries."""
import argparse
from collections import Counter
from io import BytesIO
import json
from pathlib import Path

from elftools.elf.elffile import ELFFile
from elf_ledger_check import demand, rx
import baseline_ledger as baseline


def check(raw, row):
    segments = sorted(rx(raw), key=lambda part: part[1])
    ranges = iter(row["ranges"])
    counts = Counter()
    slots = set()
    for pos, start, size in segments:
        end = pos + size
        addr = start
        while pos < end:
            address, n, kind = next(ranges)
            demand(int(address, 16) == addr and 0 < n <= end - pos, "out-of-sequence range")
            if kind == "elf_only":
                demand(pos == 0 and n == 2320 and raw[:4] == b"\x7fELF", "wrong ELF header")
            elif kind == "alignment":
                demand(raw[pos:pos+n] == bytes(n), "padding")
            else:
                i = pos
                while i < pos + n:
                    if raw[i:i+2] == bytes(2):
                        demand(kind == "assembly", "unexpected zero word")
                        slots.add(addr + i - pos)
                    i += 4 if raw[i] & 3 == 3 else 2
                demand(i == pos + n, "instruction cut")
            counts[kind] += n
            pos += n
            addr += n
    demand(next(ranges, None) is None and sum(counts.values()) == row["rx"]
           and counts == Counter(row["bytes"]), "incomplete baseline coverage")
    if counts["elf_only"]:
        demand(slots == {a+i for a in (0x4086C1FA, 0x4086C216, 0x4086C232) for i in range(0, 10, 2)},
               "SDK assertion words not preserved")
    else:
        demand(not slots, "unexpected USB zero words")


def verify(sdk):
    rows = json.loads(baseline.REPORT.read_text())
    usb = rows["preflight"]
    check(baseline.pinned(baseline.USB / "bluecheck.elf"), usb)
    demand(usb["bytes"]["unknown"] == 8 and usb["rx"] == 1504, "USB boundary")
    if sdk:
        start = sdk / "bootloader"
        raw = baseline.pinned(start / "bootloader.elf")
        check(raw, rows["second_stage"])
        mapping = baseline.pinned(start / "bootloader.map").decode()
        elf = ELFFile(BytesIO(raw))
        code = set(range(0x4086B910, 0x4086C5A8)) | set(range(0x4086E610, 0x40871866))
        baseline.sdk_owners(elf, mapping, code)
        for new in ("untraced.c.obj", "missing.o"):
            try:
                baseline.sdk_owners(elf, mapping.replace("bootloader_start.c.obj", new), code)
            except ValueError as exc:
                demand(str(exc) == "C99 and archive ranges disagree", "unrelated failure")
            else:
                raise RuntimeError("wrong SDK owner accepted")
        print("Full SDK ELF intervals, assertion words and two mismatched-map controls passed.")
    print("USB executable intervals, two mixed-origin address loads and fill checked.")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--sdk", type=Path)
    verify(parser.parse_args().sdk)
