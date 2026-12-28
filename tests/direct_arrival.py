"""Observe the compiled read-only probe. Success never means authorization."""
import argparse
from pathlib import Path

from firstlight_rv32 import Image, SRAM, check, uc
from supervised_clock import PROFILE, TIMER, WARM
from supervised_cpu import QUIET, Trace, early
from supervised_watch import audit, profile

SHA = "d53b3d90f12f9e37ba7dd09723b0c3f43464872f5dadc55d34e7506952be44a8"
CLEAR = [("r", a, 0) for a in (0x600B0C28, 0x600B0C30, 0x600B0C38, 0x600B0C40)]
MATCH = 33  # Report-only park. No authorization.


class Stack:
    """Allow only initialized stack as data in the entire simulated SRAM window."""
    def __init__(self, cpu, top):
        self.top, self.low, self.written = top, top, set()
        cpu.hook_add(uc.UC_HOOK_MEM_READ | uc.UC_HOOK_MEM_WRITE, self.access,
                     None, SRAM, SRAM + 0x7FFFF)

    def access(self, cpu, kind, addr, size, value, arg):
        check(self.top - 16384 <= addr < addr + size <= self.top, "non-stack data")
        self.low = min(self.low, addr)
        span = range(addr, addr + size)
        if kind == uc.UC_MEM_WRITE:
            self.written.update(span)
        else:
            check(self.written.issuperset(span), "uninitialized stack read")


def hazards():
    masks = [0xFFFFFFFF] * len(QUIET)
    masks += [sum(1 << i for i in bits) for _, _, bits in PROFILE] + [0xFFFFFFFF]
    # Divisor changes can be valid. Test those separately with matched holds.
    masks += [mask if addr != 0x600B0834 else 0 for addr, _, mask in profile(0)]
    return masks + [3 << 30] * len(CLEAR)


def verify(elf):
    image = Image(elf)
    check(image.sha == SHA and image.stack_top == SRAM + 0x10000, "unexpected probe")
    early(image)
    results = {}

    def expect(ops, code):
        check(all(op == "r" for op, _, _ in ops), "write in read-only transcript")
        trace = Trace(image, ops)
        stack = Stack(trace.m, image.stack_top)
        trace.run(code)
        check(not trace.m.query(uc.UC_QUERY_TIMEOUT), "emulator timed out")
        results[code] = results.get(code, 0) + 1
        return stack.top - stack.low

    deepest = 0
    for i in range(4):
        for j in range(4):
            same = i == j
            ops = audit(i) + CLEAR + audit(j) + (CLEAR if same else [])
            deepest = max(deepest, expect(ops, MATCH if same else 31))

    sweep = audit() + CLEAR
    check(("r", TIMER, WARM) in sweep, "missing active SYSTIMER")
    for before, first, last in (([], 16, 30), (sweep, 31, 32)):
        for n, ((_, addr, word), mask) in enumerate(zip(sweep, hazards(), strict=True)):
            refusal = first if n < len(audit()) else last
            for bit in range(32):
                if mask & (1 << bit):
                    expect(before + sweep[:n] + [("r", addr, word ^ (1 << bit))], refusal)

    # Every other reset cause, including the hardware reset flag, must stop.
    n = sweep.index(("r", 0x600B0410, 1))
    for cause in range(64):
        if cause != 1:
            expect(sweep[:n] + [("r", 0x600B0410, cause)], 16)

    # A changed divisor cannot use the old hold even during the first sweep.
    n = sweep.index(("r", 0x600B0834, 0))
    end = sweep.index(("r", 0x600B1C04, 612000)) + 1
    for selector in (1, 2, 3):
        expect(sweep[:n] + [("r", 0x600B0834, selector << 16)] + sweep[n+1:end], 16)

    check(results[MATCH] == 4 and set(results) == {16, 30, 31, 32, MATCH}, "coverage")
    print(f"{len(sweep)*2} reads per match, {deepest} stack bytes observed in selector grid;"
          f" park counts {results}. No grant, no peripheral writes.")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("elf", type=Path)
    verify(parser.parse_args().elf)
