"""Shift timing and wrap location. Change only the modeled peripheral divider."""
from dataclasses import replace
from pathlib import Path
import sys

from supervised_pace import Image, Responsive, Timing


def pair(elf, seed):
    image = Image(elf)
    period = 16 + seed % 497
    width = (seed >> 12) % 129
    phase = (seed >> 4) % period
    launch = (seed >> 18) % (width + 1)
    offset = -33000 - (seed % 50000)
    nominal = Timing(period, phase, width, launch, offset, target=seed % 3)
    Responsive(image, nominal).expect(0)
    wrong = replace(nominal, fault="fast" if seed & 1 else "slow")
    Responsive(image, wrong).expect(24)


if __name__ == "__main__":
    pair(Path(sys.argv[1]), int(sys.argv[2]))
