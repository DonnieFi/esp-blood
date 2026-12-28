"""Tear pair: same low words, different high-word progress."""
import sys
from pathlib import Path

from timer_boot import OK, RESET, Clocked, Image, refuse, sequence

MASK = (1 << 52) - 1


def pair(elf, high, low, first, second, index, wraps):
    image = Image(elf)
    start = high << 32 | low
    times = [start, (start + first) & MASK, (start + first + second) & MASK]
    trace, _ = sequence(times)
    Clocked(image, trace, RESET, (OK,)).run()
    times[index] = (times[index] + (wraps << 32)) & MASK
    bad, positions = sequence(times)
    refuse(image, bad[:positions[index+1, "gates"]], 7)


if __name__ == "__main__":
    pair(Path(sys.argv[1]), *map(int, sys.argv[2:]))
