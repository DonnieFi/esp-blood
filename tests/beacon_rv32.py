"""Smallest positive case and exact failure prefixes for the compiled USB report."""
from collections import Counter
from pathlib import Path
import sys

from direct_arrival import Stack
from firstlight_rv32 import Image, SRAM, check, rv, uc
from supervised_cpu import PC, QUIET, Trace, early

SHA = "d001a7a9ffc12127e7c88aa9dac24a97cc57d08121f9573a2927505bee1a4211"
CAUSE, GATE = 0x600B0410, 0x6009608C
TX = 0x6000F000
CONF, RAW, ENA, STATE = (TX + n for n in (4, 8, 16, 44))
PACKETS = (b"FL1:0\n", b"FL1:1\n")
LIMIT = 768


def line(cause=1, *, rx=False):
    """Expected lab transcript. Never a hardware grant or evidence of ownership."""
    check(cause & 31 == 1, "not a report")
    prefix = QUIET + [("r", CAUSE, cause)]
    for i, octet in enumerate(PACKETS[(cause >> 5) & 1] + b"\0"):
        prefix += [("r", GATE, 1), ("r", ENA, 0)]
        if i == 0:
            prefix.append(("r", RAW, 8))
        prefix += [("r", STATE, 1 + 4*i), ("r", CONF, 6 if rx else 2)]
        prefix.append(("w", TX, octet) if octet else ("w", CONF, 1))
    return prefix


def cases():
    for cause in range(64):
        if cause not in (1, 33):
            yield QUIET + [("r", CAUSE, cause)], 71
    for i, (_, addr, _) in enumerate(QUIET):
        for bit in range(32):
            yield QUIET[:i] + [("r", addr, 1 << bit)], 70

    for flag in range(2):
        cause = 1 + 32*flag
        base = line(cause)
        yield base, 74 + flag
        yield line(cause | 0xffffffc0, rx=True), 74 + flag
        # No ignored bits except outside each stated mask. Include a latched
        # EMPTY with a nonempty FIFO, reserved high bits and RX without room.
        widths = {GATE: 2, ENA: 32, STATE: 16}
        prefix = 0
        for i, (op, addr, value) in enumerate(base):
            if op == "w":
                prefix += 1
                continue
            if addr in widths:
                faults = [value ^ (1 << bit) for bit in range(widths[addr])]
            elif addr == RAW:
                faults = [0, 4]
            elif addr == CONF:
                faults = [0, 4]
            else:
                continue
            if addr == STATE:
                # Adjacent cursor positions can differ by several bits.
                faults += [value + 4]
                if prefix:
                    faults += [value - 4]
            for fault in sorted(set(faults)):
                yield base[:i] + [("r", addr, fault)], 72 if not prefix else 73
        check(prefix == 7, "missing packet writes")


def verify(elf):
    image = Image(elf)
    check(image.sha == SHA and image.stack_top == SRAM + 0x10000, "wrong beacon")
    early(image)
    results = Counter()
    longest = deepest = 0

    def expect(ops, code, csr=None):
        nonlocal longest, deepest
        trace = Trace(image, ops)
        m = trace.m
        stack = Stack(m, image.stack_top)
        if csr:
            def change(m, *_):
                reg, value = csr
                m.reg_write(reg, value)
                check(m.reg_read(reg) == value, "CSR injection failed")

            pc = image.sym["esp_app_main"]
            m.hook_add(uc.UC_HOOK_CODE, change, None, pc, pc)

        count = 0

        def step(*_):
            nonlocal count
            count += 1

        m.hook_add(uc.UC_HOOK_CODE, step)
        m.emu_start(image.entry, 0, count=LIMIT, timeout=2_000_000)
        check(not m.query(uc.UC_QUERY_TIMEOUT) and m.reg_read(PC) == image.sym["park"]
              and trace.entered and trace.primitive is None and count < LIMIT, "did not park")
        check(trace.result == code and trace.index == len(ops),
              f"park {trace.result} after {trace.index} expected {code} after {len(ops)}")
        check(stack.written, "no stack use")
        results[code] += 1
        longest = max(count, longest)
        deepest = max(deepest, stack.top-stack.low)

    for reg, value in ((rv.UC_RISCV_REG_MSTATUS, 8), (rv.UC_RISCV_REG_MIE, 0x888),
                       (rv.UC_RISCV_REG_MTVEC, 0x1801), (rv.UC_RISCV_REG_MIP, 2)):
        expect([], 70, (reg, value))
    for ops, code in cases():
        expect(ops, code)
    check(set(results) == set(range(70, 76)), "missing beacon outcome")
    print("beacon:", sum(results.values()), "RV32 runs", sorted(results.items()),
          "max observed", longest, "instruction hooks;", deepest, "stack bytes")


if __name__ == "__main__":
    verify(Path(sys.argv[1]))
