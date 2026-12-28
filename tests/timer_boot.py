"""Require the actual RV32 timer prelude before First Light pin takeover."""
import argparse
from collections import deque
from pathlib import Path

from claim_boot import HOLD, RESET, ROUTE9, Claim
from firstlight_rv32 import BUTTON, PCR, Image, check
from standalone import account, early
from timed_rv32 import (
    GUARD,
    LOW,
    OK,
    PRESS,
    RELEASE,
    SNAP,
    TIMEOUT,
    TIMER,
    UPDATE,
    VALID,
)

APB, FUNC, XTAL = 0x600B019C, 0x600B0198, 0x600B1010
HIGH = TIMER + 0x40
# (address, healthy inherited word, single-bit hazards)
PROFILE = (
    (APB, 0xFFFFFFFF, (15, 16, 26)), (FUNC, 0xFFFFFFFF, (18, 21, 28)),
    (PCR + 0x54, 1, (0, 1)), (PCR + 0x58, 1 << 22, (20, 22)),
    (0x600B0404, 0x400, (10,)), (XTAL, 0x00280028, range(32)),
    (TIMER, 0xC6000000, (1, 22, 23, 24, 27, 28, 29, 30, 31)),
    (TIMER + 0x64, 0, range(3)), (TIMER + 0x68, 0, range(3)),
)
# First Light's receiver starts the low guard just below a low-word rollover.
END = (1 << 32) - GUARD - 1 - 16000
NORMAL = (END - 48, END - 16, END)


def sequence(samples=NORMAL, polls=(1, 2, 64), xtal=0x00280028):
    """Expected bus transcript, not a timing model. Label offsets for fault injection."""
    ops, label = [], {}
    for i in range(4):
        label[i, "gates"] = len(ops)
        ops.extend(("r", addr, xtal if addr == XTAL else value) for addr, value, _ in PROFILE)
        ops.append(("w", SNAP, VALID))
        label[i, "cleared"] = len(ops)
        ops.append(("r", SNAP, 0))
        if i == 3:
            break
        ops.append(("w", SNAP, UPDATE))
        label[i, "wait"] = len(ops)
        ops.extend([("r", SNAP, 0)] * (polls[i] - 1))
        ops.append(("r", SNAP, VALID))
        low, high = samples[i] & 0xFFFFFFFF, samples[i] >> 32
        ops.extend((("r", LOW, low), ("r", HIGH, high)))
        label[i, "repeat"] = len(ops)
        ops.extend((("r", LOW, low), ("r", HIGH, high), ("r", SNAP, VALID)))
    return ops, label


class Clocked(Claim):
    """A strict prefix. Only after it completes can the original receiver run."""
    def __init__(self, image, trace, *args, **opts):
        super().__init__(image, *args, **opts)
        self.prefix = deque(trace)

    def read(self, m, offset, size, base):
        if not self.prefix:
            return super().read(m, offset, size, base)
        addr = base + offset
        self.access(addr, size, "esp_mmio_read32")
        kind, expected, value = self.prefix.popleft()
        check(kind == "r" and addr == expected, f"wrong startup read at {addr:#x}")
        return value

    def write(self, m, offset, size, value, base):
        if not self.prefix:
            return super().write(m, offset, size, value, base)
        addr = base + offset
        self.access(addr, size, "esp_mmio_write32")
        check(self.prefix.popleft() == ("w", addr, value) and addr == SNAP,
              "unexpected startup write")

    def run(self, result=None):
        observed = super().run(result)
        check(not self.prefix, "startup trace incomplete")
        return observed


def refuse(image, trace, status):
    trial = Clocked(image, trace, RESET)
    trial.run(status)
    check(not trial.reads and not trial.launched and not trial.claims, "timer failure reached GPIO")


def verify(elf):
    image = Image(elf)
    total, padding = account(elf)
    early(image)
    trace, label = sequence()
    # Reuse the unchanged receiver for GPIO, guard time and all frame checks.
    for route in (0x80, 0x280):
        state = {**RESET, ROUTE9: route}
        good = Clocked(image, trace, state, (OK, OK, OK), PRESS + RELEASE)
        good.run()
        check(good.claims == int(route == 0x80) and len(good.frames) == 3, "missed frames")
        Clocked(image, trace, state, (TIMEOUT, OK)).run(1)
        Clocked(image, trace, state, valid_after=65).run(2)
    Clocked(image, trace, {**RESET, HOLD: BUTTON}).run(3)
    Clocked(image, trace, RESET, lost=True).run(4)

    gates = 0
    for i in range(4):
        for j, (addr, value, bits) in enumerate(PROFILE):
            for bit in bits:
                at = label[i, "gates"] + j
                refuse(image, trace[:at] + [("r", addr, value ^ (1 << bit))], 5)
                gates += 1
        # Identical but wrong halves must fail as well as a torn record.
        at = label[i, "gates"] + next(k for k, row in enumerate(PROFILE) if row[0] == XTAL)
        refuse(image, trace[:at] + [("r", XTAL, 0x00180018)], 5)
        gates += 1
        at = label[i, "cleared"]
        refuse(image, trace[:at] + [("r", SNAP, VALID)], 6)
    for i in range(3):
        at = label[i, "wait"]
        refuse(image, trace[:at] + [("r", SNAP, 0)] * 64, 6)
        at = label[i, "repeat"]
        refuse(image, trace[:at-1] + [("r", HIGH, 1 << 20)], 6)
        refuse(image, trace[:at] + [("r", LOW, trace[at][2] ^ 1)], 6)
        refuse(image, trace[:at+1] + [("r", HIGH, trace[at+1][2] ^ 1)], 6)
        refuse(image, trace[:at+2] + [("r", SNAP, 0)], 6)

    # Verify both adjacent intervals independently, not just the first.
    for samples in ((0, 1, 16001), (0xFFFFFFFF, 1 << 32, (1 << 32) + 1),
                    ((1 << 52) - 2, (1 << 52) - 1, 0)):
        valid, _ = sequence(samples, (64, 64, 64), 0x00290029)
        Clocked(image, valid, RESET, (OK,)).run()
    bad = (0, -1, 16001, 1 << 31, (1 << 32) + 1, (2 << 32) + 23, -(1 << 32) + 5)
    for i in (1, 2):
        for delta in bad:
            times = [1 << 34, (1 << 34) + 1, (1 << 34) + 2]
            times[i] = times[i-1] + delta
            stream, pos = sequence(times)
            refuse(image, stream[:pos[i+1, "gates"]], 7)
    print(f"RV32: {total} RX bytes ({padding} padding), two routes, "
          f"{gates} gate faults, 19 capture faults, {len(bad)*2} invalid intervals; simulation only")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("elf", type=Path)
    verify(parser.parse_args().elf)
