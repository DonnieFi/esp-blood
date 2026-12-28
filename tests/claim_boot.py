"""First Light GPIO9 handoff: observe the real RV32 code at its MMIO boundary."""
import argparse
from pathlib import Path

from firstlight_rv32 import BUTTON, DISABLE, LED, PAD9, Image, check
from guard_boot import ENABLE_STATE, ROUTE9, Inherited
from standalone import Park, account, early
from timed_rv32 import OK, PRESS, RELEASE, TIMEOUT

HOLD, ISOLATE = 0x600B102C, 0x600B0114
MODES = (0x600B0010, 0x600B0044, 0x600B0078)
PASS = (HOLD, ISOLATE, *MODES, PAD9, ENABLE_STATE, ROUTE9)
# Unrelated hold, PMU, enable and drive-strength bits must not veto takeover.
RESET = {HOLD: 1, ISOLATE: 0, **dict.fromkeys(MODES, 0x20), PAD9: 0x1CE0,
         ENABLE_STATE: 0x21, ROUTE9: 0x80}


class Claim(Park):
    def __init__(self, image, state, transfers=(), steps=(), *, change=None, lost=False, valid_after=64):
        super().__init__(image, transfers, steps, valid_after=valid_after)
        self.state = state.copy()
        self.regs[PAD9] = self.state[PAD9]
        self.change, self.lost = change, lost
        self.reads = []
        self.claims = 0
        self.launched = False

    def boundary(self, m, pc, size, name):
        super().boundary(m, pc, size, name)
        if name == "esp_app_main":
            for addr in (0x600B0000, 0x600B1000):
                m.mmio_map(addr, 4096, self.read, addr, self.write, addr)

    def read(self, m, offset, size, base):
        if self.launched:
            return super().read(m, offset, size, base)
        addr = base + offset
        self.access(addr, size, "esp_mmio_read32")
        check(addr in self.state, "unrelated read before qualification")
        if self.change and addr == HOLD and self.reads:
            self.state.update(self.change)  # race after the first pass
        self.reads.append(addr)
        return self.state[addr]

    def write(self, m, offset, size, value, base):
        addr = base + offset
        if addr == ROUTE9:
            self.access(addr, size, "esp_mmio_write32")
            check(not self.launched and not self.claims and tuple(self.reads) == PASS,
                  "unexpected or premature route write")
            check(self.state[ROUTE9] == 0x80 and value == 0x280, "not an OE-only change")
            self.claims += 1
            if not self.lost:
                self.state[ROUTE9] = value
            return
        if not self.launched:
            expected = PASS + (ROUTE9,) * self.claims + PASS
            check(tuple(self.reads) == expected and self.state[ROUTE9] == 0x280,
                  "application write without two observations and verified route")
            check(addr == DISABLE and value == BUTTON | LED, "wrong first init write")
            self.launched = True
        super().write(m, offset, size, value, base)
        check(not self.enabled & BUTTON, "BOOT became an output")
        check((self.regs[PAD9] ^ self.state[PAD9]) & ~0x7380 == 0, "pad fields changed")


def verify(elf, strict):
    image = Image(elf)
    size, padding = account(elf)
    early(image)
    # The strict control cannot take ownership even under the model assumptions.
    Inherited(Image(strict), RESET).run(3)
    for route in (0x80, 0x280):
        state = {**RESET, ROUTE9: route}
        good = Claim(image, state, (OK, OK, OK), PRESS + RELEASE)
        good.run()
        check(good.claims == int(route == 0x80) and len(good.frames) == 3, "takeover failed")
        Claim(image, state, (TIMEOUT, OK)).run(1)

        Claim(image, state, valid_after=65).run(2)

    lost = Claim(image, RESET, lost=True)
    lost.run(4)
    check(lost.claims == 1 and not lost.launched and tuple(lost.reads) == PASS + (ROUTE9,),
          "lost route write retried or ignored")
    hazards = [(HOLD, BUTTON), (HOLD, LED), (ISOLATE, 2), (ENABLE_STATE, BUTTON)]
    hazards += [(reg, bit) for reg in MODES for bit in (1 << 26, 1 << 27)]
    hazards += [(PAD9, bit) for bit in (1, 2, 1 << 12, 1 << 13, 1 << 14)]
    hazards += [(ROUTE9, 1 << n) for n in range(32) if n != 9]
    for reg, bit in hazards:
        first = Claim(image, {**RESET, reg: RESET[reg] ^ bit})
        first.run(3)
        check(not first.claims and not first.launched, "write under unsafe inheritance")
        changed = {reg: (0x280 if reg == ROUTE9 else RESET[reg]) ^ bit}
        for route in (0x80, 0x280):
            second = Claim(image, {**RESET, ROUTE9: route}, change=changed)
            second.run(4)
            check(second.claims == int(route == 0x80) and not second.launched,
                  "state change ignored")
    revert = Claim(image, RESET, change={ROUTE9: 0x80})
    revert.run(4)
    check(revert.claims == 1 and not revert.launched, "reverted route accepted")
    print(f"{image.sha}: {size} RX ({padding} alignment), two positive routes, two TX recoveries, two clock faults, "
          f"{len(hazards)} refused, {2 * len(hazards) + 2} revalidation faults; simulation only")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("elf", type=Path)
    parser.add_argument("strict", type=Path)
    args = parser.parse_args()
    verify(args.elf, args.strict)
