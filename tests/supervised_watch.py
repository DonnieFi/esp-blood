"""Observe all accesses of the Blood RTC watchdog probe; synthetic MMIO only."""
import argparse
from pathlib import Path

from supervised_clock import APB, FUNC, MASK48, WARM, Image, Trace, early, mark, qualification, regs, slow
from supervised_cpu import QUIET

FIXTURE = 0x4080B000
KEY, HOLD, LOCK, FEED = 0x50D83AA1, 0x600B1C04, 0x600B1C18, 0x600B1C14
REPORT = [("w", LOCK, KEY), ("r", LOCK, KEY), ("w", FEED, 1 << 31),
          ("w", LOCK, 0), ("r", LOCK, 0)]
ENTRY = qualification()
STEPS = ((1, 1, 1, 1), (2, 1, 1, 1), (3, 2, 2, 1))
TIMES = ((192032, 1632, 1633), (352032, 2992, 2993), (672032, 5712, 5713))


def profile(delay):
    # address, modeled word, single-bit hazards
    fields = [
        (0x600B0404, 0x7FF, 0x4C5), (0x600B040C, 0, 0x70000000),
        (0x600B0410, 1, 63), (0x600B0980, 0, 3 << 16), (0x600B0834, delay << 16, 3 << 16),
        (LOCK, 0, 0xFFFFFFFF), (0x600B1C00, 0xC0012214, 0xFFF81100),
        (HOLD, 1224000 // (2 << delay), 0xFFFFFFFF),
        (0x600B1C1C, 1 << 18, 0x40040001), (0x600B1C20, 0, 0xFFFFFFFF),
        (0x600B1C24, 0, 3 << 30),
        (0x600B1C2C, 0, 3 << 30), (APB, 0xFFFFFFFF, 0x1800), (FUNC, 0xFFFFFFFF, 0x6000),
    ]
    for pcr, base in ((0x6009603C, 0x60008000), (0x60096048, 0x60009000)):
        fields.extend([(pcr, 1, 3), (pcr + 8, 1 << 22, 7 << 20),
                       (base + 0xFC, 0xA0000000, 0xA0000000),
                       (base + 0x48, 0, 0x80004000), (base + 0x70, 0, 2), (base + 0x74, 0, 2)])
    return fields


def audit(delay=0):
    return QUIET + regs(WARM) + [("r", a, value) for a, value, _ in profile(delay)]


def words(offset, values):
    return [("r", FIXTURE + offset + i * 4, n) for i, n in enumerate(values)]


def grant(flags=15, origin=0, budget=68000):
    return words(0, (flags, origin & 0xFFFFFFFF, origin >> 32, budget))


def step(index, values=None):
    return words(16 * (index + 1), STEPS[index] if values is None else values)


def serviced(after, delay=0):
    return REPORT + audit(delay) + slow(after)


def cycle(index, delay=0, time=None, values=None):
    fast, lo, hi = TIMES[index] if time is None else time
    output = step(index, values) + audit(delay) + mark(fast, lo, hi)
    if index:
        output += audit(delay) + slow(hi + 2) + serviced(hi + 3, delay)
    return output


def verify(elf):
    image = Image(elf)
    early(image)
    counts = {}

    def expect(ops, code):
        Trace(image, ops).run(code)
        counts[code] = counts.get(code, 0) + 1

    for delay in range(4):
        expect(ENTRY + grant() + audit(delay) * 2 + cycle(0, delay) + cycle(1, delay)
               + cycle(2, delay), 0)
    for flags in (0, 1, 7, 11, 13, 14, 31, 0xFFFFFFFF):
        expect(ENTRY + grant(flags=flags), 15)
    for origin, budget in ((0, 0), (0, 32767), (0, 1224001), (274, 68000),
                           (1 << 48, 68000), (1 << 52, 68000), ((273 - 16384) & MASK48, 32768)):
        expect(ENTRY + grant(origin=origin, budget=budget), 15)

    prefix = ENTRY + grant()
    armed = prefix + audit() * 2
    ready = armed + cycle(0)
    final_check = ready + step(1) + audit() + mark(*TIMES[1])
    for stage in (prefix, prefix + audit(), final_check, final_check + audit() + slow(2995) + REPORT):
        for i, (addr, val, mask) in enumerate(profile(0)):
            for bit in range(32):
                if mask & (1 << bit):
                    # A different valid selector alone is detected when HOLD is checked.
                    end = i if addr != 0x600B0834 else i + 3
                    trace = audit()[:len(QUIET) + len(regs(WARM)) + end + 1]
                    trace[len(QUIET) + len(regs(WARM)) + i] = ("r", addr, val ^ (1 << bit))
                    expect(stage + trace, 16)
    expect(prefix + audit() + audit(1), 16)
    expect(armed + step(0) + audit(2), 16)
    expect(final_check + audit(3), 16)

    for change in ((0, 1, 1, 1), (2, 1, 1, 1), (1, 0, 0, 1), (1, 2, 2, 1),
                   (1, 1, 0, 1), (1, 1, 2, 1), (1, 1, 1, 0), (1, 1, 1, 2)):
        expect(armed + step(0, change), 17)
    expect(ready + step(1, STEPS[0]), 17)
    expect(ready + cycle(1, values=(2, 2, 2, 1)) + step(2, (3, 1, 1, 1)), 17)
    for time in ((32032, 1632, 1633), (192032, 273, 274), (1632032, 13872, 13873),
                 (1532032, 20272, 20273), (1532032, 15271, 15272)):
        expect(armed + step(0) + audit() + mark(*time), 18)
    edge = armed + step(0) + audit() + mark(1532032, 15270, 15271) + audit()
    expect(edge + slow(15272), 18)
    expect(edge + slow(15271) + serviced(15272), 18)
    expect(edge + slow(15271) + serviced(15271) + step(1, STEPS[0]), 17)
    expect(final_check + audit() + slow(2993 + 33), 18)
    expect(final_check + audit() + slow(2992), 18)
    # An accepted final LP read must constrain the next bracket, even across wrap.
    for offset in (0, -3000):
        origin = offset & MASK48
        head = qualification(lp=origin) + grant(origin=origin) + audit() * 2
        for i, (fast, lo, hi) in enumerate(TIMES[:2]):
            head += step(i) + audit() + mark(fast, (lo + offset) & MASK48, (hi + offset) & MASK48)
        # A failed LP read (the sentinel aliases zero under the 48-bit mask).
        expect(head + audit() + [("r", 0x600B0C10, 1 << 28)], 18)
        post = head + audit() + slow((2995 + offset) & MASK48) + REPORT
        expect(post + audit() + [("r", 0x600B0C10, 1 << 28)], 18)
        expect(post + audit() + slow((2994 + offset) & MASK48), 18)
        expect(post + audit() + slow((3028 + offset) & MASK48), 18)
        expect(post + audit(1), 16)
        head += audit() + slow((3025 + offset) & MASK48) + serviced((3025 + offset) & MASK48)
        head += step(2) + audit()
        back = (2995 + offset) & MASK48
        expect(head + mark(352312, back, back), 18)
        equal = (3025 + offset) & MASK48
        expect(head + mark(355232, equal, equal), 0)
        expect(head + mark(672032, (5712 + offset) & MASK48, (5713 + offset) & MASK48)
               + audit() + slow((5715 + offset) & MASK48) + serviced((5716 + offset) & MASK48), 0)
    # A feed never renews the original independent time budget.
    for limit, tail in ((5713, []), (5715, audit() + slow(5715)),
                        (5716, audit() + slow(5715) + serviced(5716)),
                        (5717, audit() + slow(5715) + serviced(5716))):
        short = ENTRY + grant(origin=(limit - 16384) & MASK48, budget=32768) + audit() * 2
        check = short + cycle(0) + cycle(1) + step(2) + audit() + mark(*TIMES[2])
        expect(check + tail, 0 if limit == 5717 else 18)
    for age, late in ((16384 - 2993, False), (16384 - 2995, True)):
        short = ENTRY + grant(origin=(-age) & MASK48, budget=32768) + audit() * 2
        check = short + cycle(0) + step(1) + audit() + mark(*TIMES[1])
        expect(check + (audit() + slow(2995) if late else []), 18)
    intent = final_check + audit() + slow(2995)
    expect(intent + [("w", LOCK, KEY), ("r", LOCK, 0), ("w", LOCK, 0), ("r", LOCK, 0)], 19)
    expect(intent + REPORT[:-1] + [("r", LOCK, KEY), ("w", LOCK, 0)], 19)
    expect(intent + [("w", LOCK, KEY), ("r", LOCK, 0), ("w", LOCK, 0),
                     ("r", LOCK, KEY), ("w", LOCK, 0)], 19)
    print("RTC service transcript by park code:", counts,
          "synthetic grant and MMIO; no physical watchdog")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("elf", type=Path)
    verify(parser.parse_args().elf)
