#!/usr/bin/env python3
"""Check the First Light SRAM contract, not bootloader compatibility."""
import argparse
from pathlib import Path

from elftools.elf.constants import SH_FLAGS
from elftools.elf.elffile import ELFFile

from firstlight_rv32 import ELFError, Image, Rejected, check, uc
from timed_rv32 import OK, PRESS, TIMEOUT, Timed


def verify(path):
    image = Image(path)  # Receiver checks virtual loads, permissions and symbols.
    start, end = image.code[0]
    check(start == image.entry == 0x40800000 and end <= 0x4080C000, "code outside first 48 KiB")
    check(image.stack_top == 0x40810000, "stack outside final 16 KiB")

    with path.open("rb") as f:
        elf = ELFFile(f)
        for seg in elf.iter_segments(type="PT_LOAD"):
            check(seg["p_paddr"] == seg["p_vaddr"], "physical/virtual load mismatch")
        alloc = sorted((s.name, s["sh_type"], s["sh_addr"], s["sh_size"])
                       for s in elf.iter_sections() if s["sh_flags"] & SH_FLAGS.SHF_ALLOC)
        check(alloc == [(".stack", "SHT_NOBITS", 0x4080C000, 0x4000),
                        (".text", "SHT_PROGBITS", start, end - start)],
              "allocated sections disagree with SRAM loads")

    # A bootloader need not zero NOLOAD memory. Exercise entry, TX failure,
    # one recovery clear, return to park and restored SP with a dirty stack.
    image.loads = [(addr, size, prot, data or b"\xa5" * size)
                   for addr, size, prot, data in image.loads]
    Timed(image, (OK, TIMEOUT, OK), PRESS).run(1)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("elf", type=Path)
    args = parser.parse_args()
    try:
        verify(args.elf)
    except (Rejected, OSError, ELFError, uc.UcError) as exc:
        parser.exit(1, f"SRAM layout verification failed: {exc}\n")
    print("SRAM layout and simulated dirty-stack recovery passed; boot not tested")
