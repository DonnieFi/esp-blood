"""Bus-level checks of the compiled, non-actuating SDK handoff diagnostic."""
import argparse
import json
import sys
from pathlib import Path

from firstlight_rv32 import Image, Rejected, check
from rom_main import RTC
from rom_watch import DELAY, HOLD, LOCK, SLOW
from supervised_clock import COLD, CTRL, PROFILE, TIMER
from supervised_cpu import QUIET, Trace, early

SHA = "116a58a674c73809ca7cc6ce839d7eec9e55f417ee6bd50ac1e6987e6ddcfb12"
PERIOD, REQUIRED = 9 * 136000, 57344
LIMIT = PERIOD - REQUIRED
FULL, IRQ = 0xFFFFFFFF, 3 << 30
UPDATE = ("w", CTRL, 1 << 28)
NOMINAL = (7, 8, 1024, 1025)


def fields(delay):
    # Address, modeled value, individual fault bits, first-pass refusal.
    rows = [(a, v, FULL, 80) for _, a, v in QUIET]
    rows += [(a, 0 if a == SLOW else w, sum(1 << i for i in bits), 81)
             for a, w, bits in PROFILE]
    rows += [
        (TIMER, COLD, FULL, 81),
        (0x600B0404, 0x7FF, 0x4C5, 82), (0x600B040C, 0, 7 << 28, 82),
        (0x600B0410, 1, 63, 82), (0x600B0980, 0, 3 << 16, 82),
        (DELAY, delay << 16, 3 << 16, 83),
        (LOCK, 0, FULL, 83), (RTC, 0xC007EA00, FULL, 83),
        (HOLD, PERIOD // (2 << delay), FULL, 83),
        (RTC + 28, 0x12C40000, FULL, 83), (RTC + 32, 0, FULL, 83),
    ]
    rows.extend((a, 0, IRQ, 84) for a in
                (RTC + 36, RTC + 44, 0x600B0C28, 0x600B0C30, 0x600B0C38, 0x600B0C40))
    return rows


def profile(delay):
    return [("r", a, v) for a, v, _, _ in fields(delay)]


def pair(old, new):
    halves = [(CTRL + 12, old & FULL), (CTRL + 16, old >> 32),
              (CTRL + 4, new & FULL), (CTRL + 8, new >> 32)]
    return [("r", a, w) for a, w in [(CTRL, 0), *halves, *halves, (CTRL, 0)]]


def path(delay=0, ticks=NOMINAL):
    p = profile(delay)
    return (p + pair(*ticks[:2]) + [UPDATE] + pair(*ticks[1:3]) + p
            + [UPDATE] + pair(*ticks[2:]) + p)


def pinned(elf):
    image = Image(elf)
    check(image.sha == SHA, "unreviewed RTC age probe")
    return image


def run(image, ops, result):
    Trace(image, ops).run(result)


def change(image, ops, index, bit, stop, code):
    kind, addr, word = ops[index]
    check(kind == "r" and index < stop <= len(ops), "invalid injection")
    edited = ops[:stop]
    edited[index] = (kind, addr, word ^ (1 << bit))
    run(image, edited, code)


def faults(image):
    ops = path()
    n = len(fields(0))
    # All three profile inspections, including the last check after UPDATE.
    profiles = pairs = 0
    for start in (0, n + 21, 2*n + 32):
        for offset, (addr, _, mask, code) in enumerate(fields(0)):
            i = start + offset
            # A changed divisor is detectable only at the stage-0 hold read.
            stop = i + (4 if addr == DELAY else 1)
            for bit in range(32):
                if mask & (1 << bit):
                    change(image, ops, i, bit, stop, 87 if start else code)
                    profiles += 1
    for idx, start in enumerate((n, n + 11, 2*n + 22)):
        old, new = NOMINAL[idx:idx+2]
        for offset in range(10):
            for bit in range(28 if offset in (0, 9) else 0, 32):
                stop = offset + 1
                if offset == 1:
                    wrong = old ^ (1 << bit)
                    stop = 3 if idx or not wrong else (5 if wrong >= new else 6)
                elif offset == 3:
                    stop = 5 if (new ^ (1 << bit)) <= old else 8
                change(image, ops, start + offset, bit, start + stop, 85)
                pairs += 1
    return profiles, pairs


def boundary(image, delay, gap, step):
    # Independently compute the stage-0 period in source ticks, not registers.
    check(0 <= delay <= 3 and 1 <= gap <= 524288 and 1 <= step <= 524288, "bad trial")
    hold = PERIOD // (2 << delay)
    end = (hold << (delay + 1)) - REQUIRED
    before = end - step
    ticks = (before - gap - 1, before - gap, before, end)
    check(0 < ticks[0] < ticks[1] < before < end, "bad test interval")
    p = profile(delay)
    run(image, path(delay, ticks), 96 + delay)
    # Hold the first three samples fixed. Only the last tick crosses the limit.
    run(image, path(delay, (*ticks[:3], end + 1))[:-len(p)], 86)
    # A coherent but stale pair after the strobe must fail too.
    run(image, path(delay, ticks)[:-len(p)-10] + pair(ticks[1], before)[:3], 85)


def stream(elf):
    image = pinned(elf)
    for line in sys.stdin:
        args = json.loads(line)
        check(len(args) == 3 and all(type(x) is int for x in args), "expected three integers")
        try:
            boundary(image, *args)
        except Rejected as exc:
            print(json.dumps([args, str(exc)]), flush=True)
        else:
            print(json.dumps([args, None]), flush=True)


def verify(elf):
    image = pinned(elf)
    early(image)
    for delay in range(4):
        p = profile(delay)
        run(image, path(delay), 96 + delay)
        boundary(image, delay, 1, 1)
        boundary(image, delay, 65536, 1024)
        first = p + pair(7, 8) + [UPDATE]
        second = first + pair(8, 1024) + p + [UPDATE]
        for ops in (p + pair(0, 8)[:3], p + pair(8, 8)[:5],
                    p + pair(9, 8)[:5], first + pair(8, 8)[:5],
                    second + pair(1024, 1)[:5], second + pair(1024, 1 << 32)[:5]):
            run(image, ops, 85)
        run(image, p + pair(7, LIMIT-1), 86)
        run(image, first + pair(8, LIMIT), 86)
        for other in range(4):
            if other != delay:
                run(image, first + pair(8, 1024) + profile(other), 87)
                run(image, second + pair(1024, 1025) + profile(other), 87)
    profiles, pairs = faults(image)
    check((profiles, pairs) == (1332, 792), "missing bit controls")
    print(f"All four delay selectors; {profiles} profile and {pairs} snapshot bit faults refused.")
    print(f"Conditional RTC age through {LIMIT} inclusive at capture; no watchdog or GPIO writes.")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("elf", type=Path)
    parser.add_argument("--stream", action="store_true")
    args = parser.parse_args()
    if args.stream:
        stream(args.elf)
    else:
        verify(args.elf)
