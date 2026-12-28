"""Direct CPU entry and corruption controls for the read-only C6 SRAM capsule."""
import argparse
from collections import Counter
from functools import reduce
from hashlib import sha256
from operator import xor
from pathlib import Path
from struct import pack_into

from direct_arrival import CLEAR, MATCH, SHA, Stack
from direct_capsule import load
from firstlight_rv32 import Rejected, check, rv, uc
from ram_format import inspect
from supervised_clock import COLD, regs
from supervised_cpu import QUIET, Trace, early
from supervised_watch import audit

FRAME = "d598a7b9ebb8ac63f5c2e44ca148035c5a8bb63893d28020962c29a456c374b3"


def refused(raw, text):
    try:
        inspect(raw, text)
    except ValueError as error:
        return str(error)
    raise AssertionError("accepted modified capsule")


def damage(raw, text):
    counts = Counter()
    for n in range(len(raw) * 8):
        broken = bytearray(raw)
        broken[n // 8] ^= 1 << (n % 8)
        counts[refused(broken, text)] += 1
    check(sum(counts.values()) == 11008 and len(counts) == 7, "missing frame control")
    for end in range(len(raw)):
        refused(raw[:end], text)
    for suffix in (b"\0", bytes(16), raw):
        refused(raw + suffix, text)
    # Deliberately repair both public check fields on mismatched instructions
    # or word padding. Only binding to a separately pinned input catches these.
    for index in (0, len(text) - 1, len(text), len(text) + 1):
        other = bytearray(raw)
        other[32 + index] ^= 1
        other[-33] = reduce(xor, other[32:32+1296], 0xEF)
        other[-32:] = sha256(other[:-32]).digest()
        check(refused(other, text) == "unreviewed data", "payload binding")
    for offset, value in ((4, 0x40800002), (24, 0x4080C000), (28, 0xFFFFFFFF)):
        altered = bytearray(raw)
        pack_into("<I", altered, offset, value)
        altered[-32:] = sha256(altered[:-32]).digest()
        check(refused(altered, text) == ("RX extent" if offset == 28 else "load or entry"),
              "frame boundary")
    return counts


def observe(resident, ops, result):
    trace = Trace(resident, ops)
    stack = Stack(trace.m, resident.stack_top)
    first = []

    def entered(cpu, pc, size, arg):
        check(cpu.reg_read(rv.UC_RISCV_REG_SP) != resident.stack_top, "inherited app stack")
        first.append(pc)

    trace.m.hook_add(uc.UC_HOOK_CODE, entered, None, resident.entry, resident.entry)
    trace.run(result)
    check(first == [0x40800000] and not trace.m.query(uc.UC_QUERY_TIMEOUT), "not one direct entry")
    check(stack.low < stack.top, "missing stack observation")


def verify(elf):
    resident, raw, text = load(elf, SHA)
    check(sha256(raw).hexdigest() == FRAME and len(text) == 1294, "wrong capsule")
    try:
        load(elf, "0" * 64)
    except Rejected as error:
        check(str(error) == "unreviewed ELF", "wrong rejection")
    else:
        raise AssertionError("ignored independent ELF pin")
    counts = damage(raw, text)
    early(resident)
    for selector in range(4):
        observe(resident, (audit(selector) + CLEAR) * 2, MATCH)
    observe(resident, QUIET + regs(COLD), 16)
    observe(resident, [("r", QUIET[0][1], 1)], 16)
    observe(resident, audit() + CLEAR + audit() + CLEAR[:3] + [("r", CLEAR[3][1], 1 << 31)], 32)
    print(f"{len(raw)} bytes; {sum(counts.values())} bit changes, {len(raw)} truncations,"
          " 3 extensions and 7 repaired frames rejected. Four matches, three refusal paths."
          " Modeled ROM boundary; not a board boot.")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("elf", type=Path)
    verify(parser.parse_args().elf)
