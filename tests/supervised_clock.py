"""Independent bus transcript for a two-clock C6 qualification probe."""
import argparse
from pathlib import Path

from firstlight_rv32 import Image
from supervised_cpu import QUIET, Trace, early
from timer_boot import APB, FUNC, HIGH, LOW, PCR, SNAP, TIMER, UPDATE, VALID, XTAL

CTRL = 0x600B0C10
COLD, WARM = 0x46000000, 0xC6000000
MASK52, MASK48 = (1 << 52) - 1, (1 << 48) - 1
PRE = QUIET * 2
# (register, healthy value, bits which must individually veto a handoff)
PROFILE = [
    (APB, 0xFFFFFFFF, (15, 16, 26)), (FUNC, 0xFFFFFFFF, (18, 21, 28)),
    (PCR + 0x54, 1, (0, 1)), (PCR + 0x58, 1 << 22, (20, 22)),
    (0x600B0404, 0x7FF, (0, 2, 7, 10)), (0x600B040C, 0, (29, 30)),
    (0x600B0400, 4, (0, 1)), (XTAL, 0x00280028, range(32)),
    (TIMER + 0x64, 0, range(3)), (TIMER + 0x68, 0, range(3)), (CTRL, 0, (28, 29, 30, 31)),
    (SNAP, 0, (29, 30)),
]
GATES = [("r", a, v) for a, v, _ in PROFILE]


def regs(conf):
    return GATES + [("r", TIMER, conf)]


def setup(profile=COLD):
    return PRE + regs(profile) * 2 + ([("w", TIMER, WARM)] if profile == COLD else []) + regs(WARM)


def slow(t):
    halves = [("r", CTRL + 4, t & 0xFFFFFFFF), ("r", CTRL + 8, t >> 32)]
    return [("r", CTRL, 0), ("w", CTRL, 1 << 28)] + halves * 2 + [("r", CTRL, 0)]


def fast(t, polls=1):
    halves = [("r", LOW, t & 0xFFFFFFFF), ("r", HIGH, t >> 32)]
    return ([("w", SNAP, VALID), ("r", SNAP, 0), ("w", SNAP, UPDATE)]
            + [("r", SNAP, UPDATE)] * (polls - 1) + [("r", SNAP, VALID)]
            + halves * 2 + [("r", SNAP, VALID), ("w", SNAP, VALID), ("r", SNAP, 0)])


def mark(t, lo, hi, polls=1):
    return slow(lo) + fast(t, polls) + slow(hi)


def qualification(profile=COLD, t=0, lp=0):
    return (setup(profile) + mark(t, lp, (lp + 1) & MASK48, 64)
            + fast((t + 32000) & MASK52) + mark((t + 32032) & MASK52, (lp + 272) & MASK48,
                                              (lp + 273) & MASK48, 2) + regs(WARM))


def verify(elf):
    image = Image(elf)
    early(image)
    counts = {}

    def expect(ops, result):
        Trace(image, ops).run(result)
        counts[result] = counts.get(result, 0) + 1

    for i in range(len(PRE)):
        expect(PRE[:i] + [("r", PRE[i][1], 1)], 8 + i // len(QUIET))
    for mode in (WARM, COLD):
        for t, lp in ((0, 0), ((1 << 32) - 180, (1 << 32) - 130), (MASK52, MASK48)):
            expect(qualification(mode, t, lp), 0)
    # Defaults, revalidation before the only write, readback and final gates.
    for prefix, result in ((PRE, 10), (PRE + regs(COLD), 10),
                           (setup()[:-len(regs(WARM))], 10),
                           (qualification()[:-len(regs(WARM))], 14)):
        for i, (addr, val, bits) in enumerate(PROFILE):
            for bit in bits:
                expect(prefix + GATES[:i] + [("r", addr, val ^ (1 << bit))], result)
        expect(prefix + GATES[:7] + [("r", XTAL, 0x00180018)], result)
    for bit in range(31):
        expect(PRE + GATES + [("r", TIMER, COLD ^ (1 << bit))], 10)
    expect(PRE + regs(COLD) + regs(WARM), 10)
    expect(setup()[:-1] + [("r", TIMER, COLD)], 10)
    expect(qualification()[:-1] + [("r", TIMER, COLD)], 14)

    base = setup()
    # Each failing transcript ends at the offending read. Subsequent writes fail.
    for i, value in ((0, 1 << 31), (3, 65536), (4, 1), (5, 1), (6, 1 << 30)):
        expect(base + slow(0)[:i] + [("r", slow(0)[i][1], value)], 11)
    for i, value in ((1, VALID), (3, 0xFFFFFFFF), (5, 1 << 20),
                     (6, 1), (7, 1), (8, 0), (10, VALID)):
        expect(base + slow(0) + fast(0)[:i] + [("r", fast(0)[i][1], value)], 11)
    expect(base + slow(0) + fast(0)[:3] + [("r", SNAP, 0)] * 64, 11)
    expect(base + mark(0, 0, 9), 11)
    expect(base + mark(0, 0, MASK48), 11)

    baseline = base + mark(0, 0, 0)
    expect(baseline + fast(0) * 256, 12)
    expect(baseline + fast(MASK52), 12)
    expect(baseline + fast((1 << 32) + 1), 12)
    expect(baseline + [op for i in range(1, 2049) for op in fast(i)], 12)
    for final, lo, hi in ((32000, 0, 0), (32000, 400, 400), (32000, 199, 199),
                          (32000, 200, 209), (32000, 1 << 32, 1 << 32),
                          (160001, 1400, 1401), (32000, 1, 0), (32000, 200, 400)):
        expect(baseline + fast(32000) + mark(final, lo, hi), 13)
    hidden = (1 << 32) + 250
    for lo, hi in ((hidden, hidden), (363, 364), (199, 200)):
        expect(baseline + fast(32000) + mark(32000, lo, hi), 13)
    expect(base + mark(0, 0, 8) + fast(32000) + mark(32000, 1, 9), 13)
    # Test both inclusive ratio bounds and their nearest excluded values.
    for ticks, cycles in ((200, 32000), (400, 35200), (1000, 160000)):
        expect(baseline + fast(32000) + mark(cycles, ticks, ticks) + regs(WARM), 0)
    for ticks, cycles in ((200, 32001), (400, 35199)):
        expect(baseline + fast(32000) + mark(cycles, ticks, ticks), 13)
    print("SYSTIMER / LP counter probe, results by park code:", counts, "RV32 only")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("elf", type=Path)
    verify(parser.parse_args().elf)
