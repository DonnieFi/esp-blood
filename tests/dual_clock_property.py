"""Two real RV32 trials straddle one extreme of the LP bracket interval."""
import sys
from pathlib import Path

from supervised_clock import MASK48, MASK52, WARM, Image, Trace, fast, mark, regs, setup


def pair(elf, seed):
    image = Image(elf)
    high = bool(seed & 1)
    a, b = (seed >> 1) % 9, (seed >> 5) % 9
    shortest = 400 + ((seed >> 9) % 591)
    elapsed = 160 * shortest if high else 88 * (shortest + a + b)
    start, slow = MASK52 - (seed % 32000), MASK48 - (seed % 400)
    before = (slow + a + shortest) & MASK48
    prefix = (setup() + mark(start, slow, (slow + a) & MASK48)
              + fast((start + 32000) & MASK52))

    def last(delta):
        return mark((start + delta) & MASK52, before, (before + b) & MASK48)

    Trace(image, prefix + last(elapsed) + regs(WARM)).run(0)
    Trace(image, prefix + last(elapsed + (1 if high else -1))).run(13)


if __name__ == "__main__":
    pair(Path(sys.argv[1]), int(sys.argv[2]))
