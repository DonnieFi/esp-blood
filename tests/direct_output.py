"""Ensure a late change during setup cannot enable either output under the fixture."""
import argparse
from pathlib import Path

from direct_owned import ACTIVE, CFG, ELF, Exercise, LOCK, Wire, check, load
from direct_refusals import flipped
from supervised_clock import TIMER
from supervised_pins import A, B, ENABLE, P
from supervised_tx import LED
from supervised_watch import audit


def verify(elf):
    image, _, _ = load(elf, ELF)
    s = Exercise()
    checks = 0

    def reject(ops, code):
        nonlocal checks
        check(not any(op == "w" and a == P + 0x24 for op, a, _ in ops), "unexpected OE request")
        trial = Wire(image, ops)
        trial.run(code)
        check(not trial.rec.enabled and not trial.rec.frames, "energized before approval")
        checks += 1

    # SYSTIMER has lost its enable bit after qualification. No unlock.
    reject(flipped(s.before, len(s.before)-1, 1 << 31), 35)

    # A long setup, even when the fast and LP clocks agree.
    prefix = Exercise.transcript(s.configured)
    reject(prefix + Exercise.transcript(s.bracket(48032 + 160000)), 38)
    # One tick inside the limit is still subject to every final guard.
    near = prefix + Exercise.transcript(s.bracket(48032 + 159999))
    reject(near + flipped(s.last_check, len(s.last_check)-1, 1), 39)

    # Drift after a successful setup. Check that the full post-setup audit
    # stops before the dedicated last checks on a newly open write gate.
    a = Exercise.transcript(audit())
    reject(prefix + flipped(a, a.index(("r", LOCK, 0)), 1), 16)

    just_before = prefix + Exercise.transcript(s.bracket(52032))
    suffix = s.last_check
    for n in range(4):
        for bit in (30, 31):
            reject(just_before + flipped(suffix, n, 1 << bit) + suffix[n+1:4], 39)
    for address, masks in ((A, (1,)), (B, (1,)), (ENABLE, (256, 512)),
                           (TIMER, (1 << 31,)), (CFG, (1 << 9, 1 << 12, 1 << 31)), (LOCK, (1,))):
        i, = [j for j, (_, addr, _) in enumerate(suffix) if addr == address]
        reject_ops = [flipped(suffix, i, mask) for mask in masks]
        for ops in reject_ops:
            reject(just_before + ops, 39)
    check(suffix[-2:] == [("r", CFG, ACTIVE), ("r", LOCK, 0)], "not adjacent to enable")
    ok = s.ops.index(("w", P + 0x24, LED))
    check(s.ops[:ok] == s.configured + s.bracket(52032) + suffix, "OE sequence changed")
    print(checks, "post-qualification or setup faults stopped without GPIO output enable.")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("elf", type=Path)
    verify(parser.parse_args().elf)
