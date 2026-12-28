"""Faults before, during and immediately after one-shot RTC activation."""
import argparse
from collections import Counter
from pathlib import Path

from direct_owned import (ACTIVE, CFG, LP_CLEAR, DARK, ELF, Exercise, FEED, HOLD, IDLE, KEY, LOCK,
                          RESET_RTC, Run, Wire, audit, check, enable, load, prior)
from supervised_clock import MASK48, MASK52, mark
from supervised_tx import LIT


def flipped(seq, n, mask):
    op, addr, value = seq[n]
    check(op == "r", "expected read")
    return seq[:n] + [(op, addr, value ^ mask)]


def verify(elf):
    image, _, _ = load(elf, ELF)
    counts = Counter()
    base = Exercise()

    def stop(ops, result):
        # These faults deliberately alter observed reads rather than actual
        # peripheral state. Run the exact prefix, including any required relock.
        for action, reg, _ in ops:
            if action == "w":
                check(reg in (0x6000A000, 0x6000A004, 0x600B0C10, CFG, HOLD, FEED, LOCK),
                      "pin or extraneous write in refusal trace")
        trial = Wire(image, Exercise.transcript(ops))
        trial.run(result)
        check(not trial.rec.frames and not trial.rec.enabled, "output after refusal")
        counts[result] += 1

    # Exact CONFIG0 and HOLD, independent TG flashboot, cause, SWD,
    # selector continuity and LP interrupt inputs in both sweeps.
    p = prior(0)
    for prefix, status in (([], 34), (base.first, 35)):
        for addr, initial, bits in ((CFG, IDLE, range(32)), (HOLD, 200000, range(32)),
                                   (LOCK, 0, range(32)), (0x600B0410, 1, range(6)),
                                   (0x600B1C1C, 1 << 18, (0, 18, 30)),
                                   (0x60008048, 0, (14, 31)), (0x60009048, 0, (14, 31))):
            i = p.index(("r", addr, initial))
            for bit in bits:
                stop(prefix + flipped(p, i, 1 << bit), status)
        for n in range(4):
            for bit in (30, 31):
                prefix_lp = flipped(p, len(p) - 4 + n, 1 << bit)
                stop(prefix + prefix_lp + p[len(prefix_lp):], status)
    for selector in (1, 2, 3):
        stop(base.first + prior(selector), 35)

    close = [("w", LOCK, 0), ("r", LOCK, 0)]
    for selector in range(4):
        b, seq = Exercise(selector).before, enable(selector)
        for n, (op, addr, _) in enumerate(seq):
            if op != "r":
                continue
            tail = close if 3 <= n <= 17 else close[:1] if n == 19 else []
            # Include a mid-configuration transition to an armed watchdog.
            mask = 1 << 31 if addr == CFG else 1
            stop(b + flipped(seq, n, mask) + tail, 36)

        # Actually lose writes in the register model, rather than just
        # substituting bad readbacks in an otherwise healthy transcript.
        for i, addr, prior_value in ((2, LOCK, 0), (6, HOLD, 200000), (9, CFG, IDLE),
                                     (16, CFG, RESET_RTC), (18, LOCK, KEY)):
            suffix = close if i != 18 else close[:1]
            ops = b + seq[:i + 1] + [("r", addr, prior_value)] + suffix
            lost = {len(b) + i}
            r = Run(image, ops, selector, lost).finish(36)
            check(r.rtc.words[LOCK] == 0 and r.rtc.starts == int(i == 18), "state after loss")
            counts[36] += 1
            if i == 18:
                lost.add(len(ops) - 1)
                r = Run(image, ops, selector, lost).finish(36)
                check(r.rtc.words[LOCK] == KEY, "model repaired double miss")
                counts[36] += 1

    # A watchdog mismatch, late timer interrupt or stale clock must not
    # reach GPIO after activation, even with a valid enabled readback.
    ready = audit()
    stop(base.armed + flipped(ready, ready.index(("r", HOLD, 612000)), 1), 37)
    for n in range(4):
        stop(base.armed + ready + flipped(LP_CLEAR, n, 1 << 31) + LP_CLEAR[n + 1:], 37)
    stop(base.checked + audit() + mark(40032, 1295, 1296), 18)
    stop(base.checked + audit() + mark(1440032, 13264, 13265), 18)
    stop(base.checked + audit() + mark(40032, 1363, 1372), 18)

    # Normal counter wrap: the initial LP origin and the fast deadline are modular.
    for kw in ({"epoch": MASK52 - 20000}, {"lp": MASK48 - 1300}):
        s = Exercise(**kw).play()
        Run(image, s.finish(), 0).finish(0, (DARK, LIT, DARK))
    print("Pre-GPIO refusals by park:", dict(counts), "total", sum(counts.values()),
          "and two full counter-wrap runs.")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("elf", type=Path)
    verify(parser.parse_args().elf)
