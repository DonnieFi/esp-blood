#!/usr/bin/env python3
"""Exercise GPIO9 timing gaps on the simulated first-light ELF, not hardware."""
import argparse
from pathlib import Path

from firstlight_rv32 import OFF, ON, Image
from timed_rv32 import OK, STABLE, Timed


def verify(path):
    image = Image(path)
    # A single release, however late after the initial clear, cannot arm.
    press = ((True, 1, None), (True, STABLE, None))
    Timed(image, (OK,), ((False, STABLE, None),) + press).run()

    # Two releases more than one debounce window apart cannot arm either.
    Timed(image, (OK,), ((False, 1, None), (False, STABLE + 1, None)) + press).run()

    Timed(image, (OK, OK, OK), (
        (False, 1, None), (False, STABLE, None),  # arm across low-word wrap
        (True, 1, None), (True, 0x7fffffff, None),  # large but unambiguous jump
        (True, STABLE - 1, None), (True, 1, ON),
        # No release credit for time in TX or before the first new sample.
        (False, STABLE, None), (False, STABLE - 1, None), (False, 1, OFF),
    )).run()

    # The clock's fail-closed limits also apply while sampling GPIO.
    stalled = ((False, 0, None),)
    Timed(image, (OK,), stalled * 255 + ((False, 1, None),)).run()
    Timed(image, (OK,), stalled * 256).run(2)
    Timed(image, (OK,), ((False, 0x80000000, None),)).run(2)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("elf", type=Path)
    verify(parser.parse_args().elf)
    print("Simulated GPIO9 debounce and clock boundaries passed; hardware not tested")
