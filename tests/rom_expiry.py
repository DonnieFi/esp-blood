"""Synthetic instruction cutoffs. No time, reset or clock is inferred."""
from hashlib import sha256
from pathlib import Path
import sys

from firstlight_rv32 import END, SRAM, Rejected, check, rv, uc
from rom_causes import Attempt, CALL, PROFILE, ROUTES
from rom_reset import CAUSE, PC

PARK = ROUTES[1][1]
BOUNDARIES = {
    32542: 0x40024a16,  # ROM UART poll
    34144: 0x400242e2,  # flash wake poll
    55026: 0x4001b0ba,  # read first payload word
    55030: 0x4001b0c2,  # first store
    86039: 0x4001b0c2,  # last store
    121395: CALL,
    121396: SRAM,
    121438: SRAM+0x2c,  # first app read
    121644: SRAM+0x2c,  # first app RTC CONFIG0 read
    121666: SRAM+0xd0,  # return
    PARK: SRAM+0x28,
}
LIMITS = sorted({n+d for n in BOUNDARIES for d in (-1, 0, 1)})
CUTS = set(LIMITS)


def snapshot(attempt):
    """Completed CPU-visible state, not observer callbacks armed before a load."""
    m, flash = attempt.m, attempt.flash
    registers = tuple(m.reg_read(rv.UC_RISCV_REG_X0+i) for i in range(32))
    csrs = tuple(m.reg_read(r) for r in (rv.UC_RISCV_REG_MSTATUS, rv.UC_RISCV_REG_MIE,
                                         rv.UC_RISCV_REG_MTVEC))
    return (m.reg_read(PC), registers, csrs, sha256(m.mem_read(SRAM, END-SRAM)).digest(),
            tuple(attempt.io), attempt.count, tuple(attempt.custom), tuple(attempt.bus),
            tuple(attempt.delays), attempt.words.copy(), flash.count, flash.trace.digest(),
            attempt.loaded, attempt.reread, attempt.app.index)


class Reference(Attempt):
    def __init__(self, rom, app, fill):
        self.points = {}
        super().__init__(rom, app, fill)
        self.complete()
        self.points[PARK] = snapshot(self)
        check(set(self.points) == set(LIMITS) - {PARK+1}, "missing reference state")
        for n, pc in BOUNDARIES.items():
            check(self.points[n][0] == pc, "unexpected observation site")

    def record(self, m, pc, size, arg):
        n = len(self.pcs)
        if n in CUTS:
            check(n not in self.points, "duplicate reference")
            self.points[n] = snapshot(self)
        super().record(m, pc, size, arg)

def partial(rom, app, fill, ref, allowance):
    check(allowance in CUTS, "unreviewed cutoff")
    boot = Attempt(rom, app, fill)
    boot.run(allowance)
    n = min(allowance, PARK)
    check(boot.pcs == ref.pcs[:n] and snapshot(boot) == ref.points[n],
          f"different prefix at {allowance}")
    check(all(boot.words[a] == v for a, v in PROFILE.items()), "watchdog changed")
    if allowance == PARK+1:
        boot.verify()
    else:
        check(boot.app.result is None, "unexpected park observation")
    return boot


def sampled_cause(actual, expected):
    # Check only the observed destination, not the scripted input dictionary.
    check(actual == expected, "wrong sampled cause")


def same_route(rom, app, fill):
    values = []
    at = 122926
    for cause in (9, 41):
        before, after = (Attempt(rom, app, fill, cause) for _ in range(2))
        before.run(at)
        after.run(at+1)
        check(before.pcs == after.pcs[:-1] and len(before.pcs) == at and
              before.app.index == 19 and after.app.index == 20 and
              before.m.reg_read(PC) == after.pcs[-1] == SRAM+44 and
              after.m.reg_read(PC) == SRAM+46 and
              before.m.reg_read(rv.UC_RISCV_REG_A0) == CAUSE and
              before.m.mem_read(SRAM+44, 2) == b"\x08\x41", "wrong cause load")
        if values:
            check(after.pcs == clear, "flag changed PC prefix")
        else:
            clear = after.pcs
        value = after.m.reg_read(rv.UC_RISCV_REG_A0)
        sampled_cause(value, cause)
        values.append(value)
    check(values[0] ^ values[1] == 32, "missing flag difference")
    for actual, wrong in zip(values, (41, 9), strict=True):
        try:
            sampled_cause(actual, wrong)
        except Rejected as exc:
            check(str(exc) == "wrong sampled cause", "wrong negative control")
        else:
            raise AssertionError("swapped flag accepted")


def verify(rom, app):
    check(len(BOUNDARIES) == 11 and len(CUTS) == 29, "cut inventory")
    for fill in (0xa5, 0x5a):
        ref = Reference(rom, app, fill)
        # An external observer can supply no cutoff, or a budget larger
        # than the trace. Neither is a firmware-readable deadline.
        no_cut = Attempt(rom, app, fill)
        no_cut.m.emu_start(ref.pcs[0], 0, timeout=6_000_000)
        check(not no_cut.m.query(uc.UC_QUERY_TIMEOUT), "host timeout")
        no_cut.verify()
        check(no_cut.pcs == ref.pcs and snapshot(no_cut) == ref.points[PARK],
              "different unbounded observation")
        sites = {}
        for n in LIMITS:
            boot = partial(rom, app, fill, ref, n)
            sites[n] = (boot.loaded, boot.reread, boot.app.index, boot.app.result)
        for n, values in {
            55030: (0, 0, 0, None), 55031: (4, 0, 0, None),
            86039: (11276, 0, 0, None), 86040: (11280, 0, 0, None),
            121395: (11280, 11280, 0, None), 121396: (11280, 11280, 0, None),
            121644: (11280, 11280, 23, None), 121645: (11280, 11280, 24, None),
            PARK: (11280, 11280, 24, None), PARK+1: (11280, 11280, 24, 34),
        }.items():
            check(sites[n] == values, f"incorrect cutoff effects {n}: {sites[n]}")
        same_route(rom, app, fill)
        print(f"fill {fill:#x}: {len(sites)} exact prefixes, 11 neighborhoods, "
              "two no-cut controls, four cause cuts, no app MMIO writes")


if __name__ == "__main__":
    verify(*map(Path, sys.argv[1:]))
