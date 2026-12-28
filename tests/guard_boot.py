"""Exercise inherited C6 BOOT routing in simulation, including refused handoffs."""
import argparse
from itertools import product
from pathlib import Path

from firstlight_rv32 import BUTTON, GPIO, PAD9, Image, Rejected, check
from standalone import Park, account, early
from timed_rv32 import OK, PRESS, RELEASE, TIMEOUT

ENABLE_STATE, ROUTE9 = GPIO + 0x20, GPIO + 0x578
ORDER = (ENABLE_STATE, ROUTE9, PAD9)


class Inherited(Park):
    def __init__(self, image, state, transfers=(), steps=(), *, valid_after=64):
        super().__init__(image, transfers, steps, valid_after=valid_after)
        self.state = state
        self.regs[PAD9] = state[PAD9]
        self.reads = self.writes = 0

    def read(self, m, offset, size, base):
        if self.writes:
            return super().read(m, offset, size, base)
        self.access(base + offset, size, "esp_mmio_read32")
        check(self.reads < len(ORDER) and ORDER[self.reads] == base + offset,
              "unexpected preflight read")
        self.reads += 1
        return self.state[base + offset]

    def write(self, m, offset, size, value, base):
        check(self.reads == len(ORDER), "write before BOOT qualification")
        self.writes += 1
        super().write(m, offset, size, value, base)
        check(not self.enabled & BUTTON, "BOOT software enable changed")
        check(self.regs[PAD9] & 0x7003 == 0x1000, "BOOT mux or sleep override changed")
        check((self.regs[PAD9] ^ self.state[PAD9]) & ~0x7380 == 0, "unrelated pad fields changed")


def verify(guarded, control):
    image = Image(guarded)
    size, padding = account(guarded)
    early(image)
    rejected = accepted = 0
    # Nonzero unrelated bits, input initially disabled with pull-down, high drive.
    for enabled, software, inverted, mux, sleep in product(
            range(2), range(2), range(2), range(8), range(4)):
        state = {
            ENABLE_STATE: 0x8021 | (enabled << 9),
            ROUTE9: 0x147 | (software << 9) | (inverted << 10),
            PAD9: 0xCE0 | (mux << 12) | sleep,
        }
        if not enabled and software and not inverted and mux == 1 and sleep == 0:
            trial = Inherited(image, state, (OK, OK, OK), PRESS + RELEASE)
            trial.run()
            check(trial.reads == 3 and trial.writes and len(trial.frames) == 3,
                  "qualified handoff did not complete the button sequence")
            accepted += 1
        else:
            trial = Inherited(image, state)
            trial.run(3)
            expected = 1 if enabled else 2 if not software or inverted else 3
            check(trial.reads == expected and not trial.writes, "unsafe handoff touched peripherals")
            rejected += 1

    # GPIO data source itself is immaterial when software OE is deasserted.
    safe = {ENABLE_STATE: 0, ROUTE9: 0x280, PAD9: 0x1000}
    Inherited(image, safe, (TIMEOUT, OK)).run(1)
    Inherited(image, safe, (), valid_after=65).run(2)
    # The pre-guard application writes W1TC even if output enable is inverted.
    try:
        Inherited(Image(control), {**safe, ROUTE9: 0x680}).run(3)
    except Rejected as exc:
        check(str(exc) == "write before BOOT qualification", f"unexpected rejection: {exc}")
    else:
        raise RuntimeError("unguarded control escaped")
    print(f"{image.sha}: {size} RX bytes ({padding} alignment), {accepted} accepted, "
          f"{rejected} refused before writes, recovery and clock faults, unguarded control caught; "
          "simulation only")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("guarded", type=Path)
    parser.add_argument("control", type=Path)
    args = parser.parse_args()
    verify(args.guarded, args.control)
