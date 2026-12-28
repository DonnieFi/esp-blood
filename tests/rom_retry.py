"""Re-enter the original ROM with prior SRAM and a scripted system WDT reason."""
from pathlib import Path
import sys

from firstlight_rv32 import END, SRAM, check
from rom_causes import Attempt, ROUTES
from rom_expiry import PARK, Reference, partial
from rom_reset import PC

# Cold prefixes: allowance -> (bytes loaded, bytes reread, application reads)
STARTS = {
    32542: (0, 0, 0), 34144: (0, 0, 0), 55030: (0, 0, 0), 55031: (4, 0, 0),
    86039: (11276, 0, 0), 86040: (11280, 0, 0), 121395: (11280, 11280, 0),
    121396: (11280, 11280, 0), 121644: (11280, 11280, 23),
    121645: (11280, 11280, 24), PARK: (11280, 11280, 24),
}
SYSTEM = 0x10


def ram(boot):
    return bytes(boot.m.mem_read(SRAM, END-SRAM))


def carried(boot, old):
    """Require the entire new image, and unchanged inactive lower-SRAM ranges."""
    data = ram(boot)
    check(len(old) == len(data) == 524288 and data[:11280] == boot.data, "incomplete reload")
    low, top = boot.stack.low-SRAM, boot.stack.top-SRAM
    check(top == 65536 and top-low == 104 and data[11280:low] == old[11280:low]
          and data[top:0x7c610] == old[top:0x7c610], "out-of-window SRAM change")


def next_cpu(rom, app, fill, old, ref):
    # A separate CPU. Before its first instruction, even the old ROM workspace
    # is copied. Registers and peripherals are fresh fixture values, not inferred.
    boot = Attempt(rom, app, fill ^ 255, SYSTEM, old)
    check(ram(boot) == old and not boot.pcs, "retention not applied before reset")
    boot.complete()
    carried(boot, old)
    check(boot.pcs == ref.pcs and boot.bus == ref.bus and boot.flash.bus == ref.flash.bus
          and boot.flash.trace.digest() == ref.flash.trace.digest()
          and boot.app.index == 20, "different second attempt")
    return boot


def verify(rom, app):
    check(len(STARTS) == 11, "restart inventory")
    for fill in (0xa5, 0x5a):
        ref = Reference(rom, app, fill)
        system = Attempt(rom, app, fill ^ 255, SYSTEM).complete()
        check(ram(system)[0x20000] == (fill ^ 255), "missing fresh-fill contrast")
        for n, expected in STARTS.items():
            first = partial(rom, app, fill, ref, n)
            check((first.loaded, first.reread, first.app.index) == expected, "wrong cut effects")
            old = ram(first)
            size = first.loaded
            check(old[:size] == first.data[:size] and
                  old[size:11280] == bytes([fill])*(11280-size), "incorrect partial image")
            retry = next_cpu(rom, app, fill, old, system)
            check(ram(retry)[0x20000] == fill, "independent fill mistaken for retention")

        # Challenge a completed but stale copy in SRAM. The simulated flash
        # source is unchanged. The real ROM must overwrite all three changes.
        altered = bytearray(ram(ref))
        for i in (0, 5640, 11279):
            altered[i] ^= 1
        repaired = next_cpu(rom, app, fill, bytes(altered), system)
        check(ram(repaired)[:11280] != altered[:11280], "stale input was not exercised")

        # Three consecutive observation cuts with a new vector supplied each
        # time. Same SRAM chain, not spontaneous expiry or autonomous recovery.
        old = ram(repaired)
        budget = ROUTES[SYSTEM][1]-1
        for _ in range(3):
            again = Attempt(rom, app, fill ^ 255, SYSTEM, old)
            check(ram(again) == old, "lost preceding SRAM")
            again.run(budget)
            check(again.pcs == system.pcs[:budget] and again.m.reg_read(PC) == SRAM+0xd0
                  and again.app.index == 20 and again.app.result is None, "wrong repeated cut")
            carried(again, old)
            old = ram(again)
        final = next_cpu(rom, app, fill, old, system)
        check(final.app.result == 34, "no refusal after repeated cuts")
        print(f"fill {fill:#x}: {len(STARTS)} paired cold/restart runs, stale copy reloaded, "
              "three more cuts then refusal 34. Not a hardware reset.")


if __name__ == "__main__":
    verify(*map(Path, sys.argv[1:]))
