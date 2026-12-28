"""C6 pin ownership: drive the compiled code with exact, sparse bus transcripts."""
import argparse
from pathlib import Path

from firstlight_rv32 import Image, check
from supervised_cpu import QUIET, Trace, early

P, R = 0x60091000, 0x60006000
A, B, ENABLE = P + 0x574, P + 0x578, P + 0x20
M8, M9 = 0x60090024, 0x60090028
SOURCE, SYS, TX = 0x60096030, R + 0x68, R + 0x10
RESET, OFF = 128, 640
SYS_RESET, PCR_RESET, TX_RESET = 0x05000010, 0x501000, 0x710200


def fields(enable=0, m8=0x1800, m9=0x1B00):
    # Register, fixture value, individually significant bit positions.
    return [(0x600B019C, 0xFFFFFFFF, [15, 26]), (0x600B0198, 0xFFFFFFFF, [21, 28]),
            (0x600960E8, 1, [0, 1]), (0x600960EC, 7 << 20, [20, 21, 22]),
            (P + 0x62C, 1, [0]), (0x600B102C, 0, [8, 9]), (0x600B0114, 0, [1]),
            *((a, 0, [26, 27]) for a in (0x600B0010, 0x600B0044, 0x600B0078)),
            (M8, m8, [0, 1, 7, 8, 12, 13, 14, 15]), (M9, m9, [0, 1, 7, 12, 13, 14, 15]),
            *((a, 0, [*range(5), *range(7, 18)]) for a in (P + 0x94, P + 0x98)),
            (P + 0x44, 0, [8, 9]), (P + 4, 0, [8]), (ENABLE, enable, [8, 9])]


def controller(source=PCR_RESET, memory=SYS_RESET, tx=TX_RESET):
    return [
        (SOURCE - 4, 1, [0, 1]), (SOURCE, source, range(23)),
        (SYS, memory, [*range(27), 31]), (R + 0x6C, 0, range(3)),
        (R + 0x40, 0, range(14)), (R + 0x38, 0, range(14)),
        (TX, tx, [*range(3, 19), 20, 21, 22]), (TX + 4, TX_RESET, [*range(3, 19), 20, 21, 22]),
        *((R + off + delta, value, bits) for off in (24, 32) for delta, value, bits in
          [(0, 0x30FFFF02, [*range(26), 28, 29]), (4, 0x1E8, [0, *range(3, 14)])]),
        *((R + off, 0, [9, 10, 11, 21, 22, 23]) for off in (40, 44)),
        *((R + off, 0, range(22, 28)) for off in (48, 52)),
        *((R + off, 128, [*range(20), 21]) for off in (88, 92)),
        *((R + off, 128, range(9)) for off in (96, 100)),
    ]


# v5.5.7 gpio_reg.h names 94 inputs. A read of any reserved hole is a failure.
INPUTS = [i for i in range(125) if i not in
          {1, 2, 3, 4, 5, 18, *range(20, 28), *range(36, 40), 43, 44, 74, 75, 76,
           78, 79, 80, 83, 84, 85, 86, 96}]
OUTPUTS = [i for i in range(31) if i not in (8, 9)]
OUT = [("r", P + 0x554 + 4 * i, RESET) for i in OUTPUTS]
IN = [("r", P + 0x154 + 4 * i, 0x3C) for i in INPUTS]
SCAN = OUT + IN


def reads(profile):
    return [("r", addr, value) for addr, value, _ in profile]


def routes(a=OFF, b=OFF):
    return [("r", A, a), ("r", B, b)]


def disconnect(addr, old):
    seq = [("r", ENABLE, 0), ("r", addr, old)]
    if old == RESET:
        seq.extend([("w", addr, OFF), ("r", addr, OFF)])
    return seq


def snapshot(pads=None, rmt=None, aliases=SCAN):
    return (QUIET + reads(fields() if pads is None else pads)
            + reads(controller() if rmt is None else rmt) + aliases)


def claim(a=RESET, b=RESET, state=None):
    good = snapshot() if state is None else state
    return ((good + routes(a, b)) * 2 + disconnect(A, a) + disconnect(B, b)
            + good + routes())


def verify(elf):
    image = Image(elf)
    early(image)
    check(len(INPUTS) == 94 and len(OUTPUTS) == 29, "invalid register coverage")
    counts = {}

    def expect(ops, status):
        Trace(image, ops).run(status)
        counts[status] = counts.get(status, 0) + 1

    for a in (RESET, OFF):
        for b in (RESET, OFF):
            expect(claim(a, b), 0)
    # Unrelated GPIO and bypassed inputs are not aliases. Strobe readbacks
    # must never create a command or initiate a reset.
    extra = {P + 4: 1 << 9, ENABLE: 1 << 17, TX: 0x1800007,
             TX + 4: 0x1800007, R + 0x58: 1 << 20, R + 0x5C: 1 << 20,
             R + 0x1C: 0xC006, R + 0x24: 0xC006}
    benign = [(op, addr, value | extra.get(addr, 0)) for op, addr, value in
              snapshot(fields(m8=0x1200, m9=0x1000), aliases=OUT + [("r", a, 0x49) for _, a, _ in IN])]
    expect(claim(OFF, OFF, benign), 0)

    checked = snapshot()
    for i, (_, addr, _) in enumerate(QUIET):
        expect(QUIET[:i] + [("r", addr, 1)], 3)
    for i, (addr, value, bits) in enumerate(fields() + controller(), len(QUIET)):
        for bit in bits:
            expect(checked[:i] + [("r", addr, value ^ (1 << bit))], 3)
    for i, (_, addr, _) in enumerate(OUT):
        for alias in (71, 72 | 0x700):
            expect(checked[:-len(SCAN)] + OUT[:i] + [("r", addr, alias)], 3)
    for i, (_, addr, _) in enumerate(IN):
        for alias in (0x88, 0x89 | 64):
            expect(checked[:-len(IN)] + IN[:i] + [("r", addr, alias)], 3)

    for slot in (71, 72):
        index = INPUTS.index(slot)
        for source in (0x80, 0xC5, 0x91, 0xBC, 0xFF):
            expect(checked[:-len(IN)] + IN[:index] + [("r", IN[index][1], source)], 3)
    unrelated = OUT + [("r", IN[0][1], 0x91)] + IN[1:]
    expect(claim(state=snapshot(aliases=unrelated)), 0)

    for i, (op, addr, valid) in enumerate(routes(RESET, RESET)):
        for bit in range(32):
            if bit != 9:
                expect(checked + routes(RESET, RESET)[:i] + [(op, addr, valid ^ (1 << bit))], 3)
        for bad in (0, 71, 72, 0x247, 0x680):
            expect(checked + routes(RESET, RESET)[:i] + [(op, addr, bad)], 3)

    for old in (RESET, OFF):
        first = checked + routes(old, old)
        changes = disconnect(A, old) + disconnect(B, old)
        for prefix in (first, first * 2 + changes):
            for i, (addr, value, bits) in enumerate(fields() + controller(), len(QUIET)):
                expect(prefix + checked[:i] + [("r", addr, value ^ (1 << bits[0]))], 4)
            expect(prefix + checked[:-1] + [("r", IN[-1][1], 0xC8)], 4)
            for j in (0, len(OUT) - 1):
                expect(prefix + checked[:-len(SCAN)] + OUT[:j] + [("r", OUT[j][1], 0x347)], 4)
        for i, (_, addr, _) in enumerate(routes()):
            expect(first + first[:len(checked) + i] + [("r", addr, old ^ 512)], 4)
            before = first * 2 + (disconnect(A, old) if i else [])
            for bit in (8, 9):
                expect(before + [("r", ENABLE, 1 << bit)], 4)
            expect(before + [("r", ENABLE, 0), ("r", addr, old ^ 512)], 4)
            if old == RESET:
                expect(before + disconnect(addr, old)[:-1] + [("r", addr, RESET)], 4)
            expect(first * 2 + changes + checked + routes()[:i] + [("r", addr, RESET)], 4)
    print("Ownership by park code:", counts, "94 input selectors; 31 outputs; synthetic bus only")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("elf", type=Path)
    verify(parser.parse_args().elf)
