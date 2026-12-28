"""Independent read-only transcript for the cold inherited-state diagnostic."""
from pathlib import Path
import sys

from elftools.elf.elffile import ELFFile

from direct_arrival import Stack
from firstlight_rv32 import Image, check
from supervised_clock import PROFILE, TIMER, COLD
from supervised_cpu import QUIET, Trace, early

SHA = "02d6ddddb734047ea28a3cb5d980fc3fa454be67b3432e89a9dfc65163d1be1c"
ALL = 0xffffffff
SELECT, RTC = 0x600b0834, 0x600b1c00
TG = (0x60008000, 0x60009000)
CLOSED, READABLE = 0x70000000, 0xf0000000


def fields(selector=0):
    """Address, fixture value, mask for a one-bit refusal, first-pass stop code."""
    items = [(a, v, ALL, 40) for _, a, v in QUIET]
    items += [(a, v, sum(1 << bit for bit in bits), 41) for a, v, bits in PROFILE]
    items += [(TIMER, COLD, ALL, 42),
              (0x600b0404, 0x7ff, 0x4c5, 43), (0x600b040c, 0, 7 << 28, 43),
              (0x600b0410, 1, 63, 43), (0x600b0980, 0, 3 << 16, 43),
              (SELECT, selector << 16, 0, 0),  # four possible reports, not a deadline
              (RTC+24, 0, ALL, 44), (RTC, 0x13214, ALL, 44), (RTC+4, 200000, ALL, 44),
              (RTC+28, 300 << 20, 0x7ff40001, 45), (RTC+32, 0, ALL, 45)]
    items += [(a, 0, 3 << 30, 46) for a in
              (RTC+36, RTC+44, 0x600b0c28, 0x600b0c30, 0x600b0c38, 0x600b0c40)]
    items += [(0x600b019c, ALL, 0x1800, 47), (0x600b0198, ALL, 0x6000, 47)]
    for code, pcr, group in ((48, 0x6009603c, TG[0]), (50, 0x60096048, TG[1])):
        items += [(pcr, 1, 3, code), (pcr+8, 1 << 22, 7 << 20, code),
                  (group+252, READABLE, 0xa0000000, code),
                  (group+72, 0x4c000, ALL, code+1),
                  (group+112, 0, 2, code+1), (group+116, 0, 2, code+1)]
    return items


def reads(selector=0):
    return [("r", addr, word) for addr, word, _, _ in fields(selector)]


def changed(index, value, pass_two=False):
    sweep = reads()
    addr, _, _, code = fields()[index]
    return ((sweep if pass_two else []) + sweep[:index] + [("r", addr, value)], 52 if pass_two else code)


def primitives(directory):
    """Check relocations as well as the final disassembly. An export is not a call."""
    ops = ("esp_mmio_read32", "esp_mmio_write32")
    with (directory / "machine.o").open("rb") as src:
        obj = ELFFile(src)
        refs = []
        for section in obj.iter_sections():
            if section["sh_type"] not in ("SHT_REL", "SHT_RELA"):
                continue
            sym = obj.get_section(section["sh_link"])
            refs.extend(sym.get_symbol(r["r_info_sym"]).name for r in section.iter_relocations())
    check([refs.count(op) for op in ops] == [42, 0], "primitive relocation drift")
    text = (directory / "disassembly.txt").read_text()
    for op, n in zip(ops, (42, 0), strict=True):
        check(text.count(f"<{op}>:") == 1 and text.count(f"<{op}>") == n+1,
              "primitive references changed")


def verify(elf):
    primitives(elf.parent)
    image = Image(elf)
    check(image.sha == SHA, "unreviewed passive ELF")
    early(image)
    count = deepest = 0
    seen = set()

    def expect(ops, code):
        nonlocal count, deepest
        trace = Trace(image, ops)
        stack = Stack(trace.m, image.stack_top)
        trace.run(code)
        check(trace.entered and stack.written and trace.primitive is None and code >= 40, "not a report")
        seen.add(code)
        count += 1
        deepest = max(deepest, stack.top-stack.low)

    for a in range(4):
        for b in range(4):
            expect(reads(a)+reads(b), 60+a if a == b else 52)
    for i, (addr, value, mask, code) in enumerate(fields()):
        for bit in range(32):
            if mask & (1 << bit):
                for later in (False, True):
                    expect(*changed(i, value ^ (1 << bit), later))
        if addr == 0x600b0410:
            for reason in set(range(64)) - {1}:
                expect(*changed(i, reason))
        if addr in (g+252 for g in TG):
            expect(*changed(i, CLOSED))
    check(seen == set(range(40, 53)) | set(range(60, 64)), "report coverage")
    print(count, "read-only RV32 reports;", len(reads()), "reads per complete sweep;",
          deepest, "bytes deepest observed application stack; no peripheral writes")


if __name__ == "__main__":
    verify(Path(sys.argv[1]))
