"""One Tear-generated pair, executed by the existing RV32 receiver."""
import sys
from pathlib import Path

from firstlight_rv32 import BUTTON, PAD9, Image, check
from guard_boot import ENABLE_STATE, ROUTE9, Inherited
from timed_rv32 import OK, PRESS, RELEASE

# One independent change to enable, OE source/inversion, sleep or GPIO mux.
FLIPS = (
    (ENABLE_STATE, BUTTON), (ROUTE9, 1 << 9), (ROUTE9, 1 << 10),
    (PAD9, 1), (PAD9, 2), (PAD9, 1 << 12), (PAD9, 1 << 13), (PAD9, 1 << 14),
)


def verify(elf, enable, route, pad, bit):
    image = Image(elf)
    state = {ENABLE_STATE: enable & ~BUTTON, ROUTE9: route | (1 << 9),
             PAD9: (pad & ~3) | (1 << 12)}
    good = Inherited(image, state, (OK, OK, OK), PRESS + RELEASE)
    good.run()
    check(len(good.frames) == 3, "lost button sequence")

    addr, mask = FLIPS[bit]
    bad = Inherited(image, {**state, addr: state[addr] ^ mask})
    bad.run(3)
    check(not bad.writes, "peripheral write after unsafe handoff")


if __name__ == "__main__":
    verify(Path(sys.argv[1]), *map(int, sys.argv[2:]))
