"""Synthetic LED state across two independent CPU starts. No pad or power model."""
from pathlib import Path
import sys

from direct_counter import Exercise, FRAMES, KEY, LOCK, Observe, load
from firstlight_rv32 import END, SRAM, Rejected, check, rv
from rom_causes import Attempt, ELF, RA, RTC
from rom_reset import PC, SP
from rom_retry import carried, ram
from supervised_pins import A, B, ENABLE, M8, M9, P, R, SOURCE, TX
from supervised_tx import DARK, LED, LIT

HOLD0 = 0x600b102c
# Each tuple is a sequence of GPIO positions, not a number of clock ticks.
CLEAR = {ENABLE: (28, 26), HOLD0: (16, 17, 29, 25, 30, 28, 26, 24)}
PC_PAIRS = {ENABLE: (0x40027f7a, 0x40027f88), HOLD0: (0x40028072, 0x40028080)}
SENSITIVE = {M8, M9, A, B, P+4, P+8, P+12, ENABLE+4, ENABLE+8, SOURCE-4, SOURCE,
             RTC, RTC+4, RTC+20, LOCK}
SYSTEM = 16


def prior(image, name):
    settings = {"clear": {"remaining": 500, "accepted": 0},
                "colour": {"remaining": 7000, "accepted": 0},
                "service": {"stall": 2}, "complete": {}}
    run = Observe(image, Exercise().play().finish(), **settings[name])
    if name == "complete":
        run.finish(0, FRAMES)
    elif name == "service":
        run.interrupted("service", FRAMES[:2], True, KEY)
    else:
        run.interrupted("lp", FRAMES[:1 if name == "clear" else 2], True, 0)
    check(run.stack.top-run.stack.low == 424, "unexpected first stack")
    return run


def retain(run, fill):
    # Only the earlier image's two mapped ranges have an observed value.
    old = bytearray([fill]) * (END-SRAM)
    for addr, size, _, _ in run.image.loads:
        old[addr-SRAM:addr-SRAM+size] = run.m.mem_read(addr, size)
    return bytes(old)


def predict(reference, start):
    """Predict only the selected register values; all addresses, order and PCs stay fixed."""
    updates = dict(start)
    reads = dict.fromkeys(CLEAR, 0)
    events = []
    for op, addr, value, pc in reference:
        if addr in CLEAR:
            n = reads[addr]
            check(value == 0 and n < 2*len(CLEAR[addr]) and op == (b"w" if n%2 else b"r")
                  and pc == PC_PAIRS[addr][n%2], "changed reference RMW")
            if op == b"w":
                updates[addr] &= ~(1 << CLEAR[addr][n//2])
            value = updates[addr]
            reads[addr] += 1
        events.append((op, addr, value, pc))
    check(reads == {ENABLE: 4, HOLD0: 16}, "incomplete RMW")
    return events, updates


class Pins(Attempt):
    """Compare against a fully checked same-cause ROM run, not a patched hash."""
    def __init__(self, rom, app, fill, cause, old=None, *, control=None, enable=0, hold=0):
        super().__init__(rom, app, fill, cause, old)
        self.reset_bus = self.io.copy()
        self.control = control
        self.initial = {ENABLE: enable, HOLD0: hold}
        check(all(self.words[a] == 0 for a in CLEAR), "unexpected initial values")
        self.words.update(self.initial)

    def selected(self):
        regs = (PC, SP, RA, rv.UC_RISCV_REG_MSTATUS, rv.UC_RISCV_REG_MIE, rv.UC_RISCV_REG_MTVEC)
        self.selection = (tuple(self.m.reg_read(r) for r in regs), self.before_main,
                          self.before_loader, self.written.copy(), self.words.copy())
        ref = self.control
        if ref is None:
            check(not any(self.initial.values()), "control must use reset fixture")
            return super().selected()
        check(ref.cause == self.cause and ref.app.result == 34 and ref.control is None,
              "unverified control")
        events, updates = predict(ref.bus, self.initial)
        check(self.selection[:-1] == ref.selection[:-1] and self.delays == []
              and self.words == {**ref.selection[-1], **updates} and self.bus == events,
              "unexpected alternate ROM state")
        self.before_loader = False
        self.flash.active = True


def quiet(actions):
    for _, addr, _ in actions:
        check(addr not in SENSITIVE and not R <= addr < R+4096, "pin, RMT or RTC access")


def after(boot, old):
    """Conditional hold-last-frame observer. Never infer a pixel from a PC or GPIO bit."""
    ref = boot.control
    check(boot.flash.bus == ref.flash.bus and boot.pcs == ref.pcs, "different boot route")
    check(not any(a in CLEAR for _, a, _, _ in boot.flash.bus), "late pin control")
    check(not any(a in CLEAR for _, a, _ in boot.reset_bus + boot.app.expected),
          "unaccounted pin control")
    # All modeled actions, including ROM, not just the app's no-write guard.
    quiet(boot.reset_bus + [(k, a, v) for k, a, v, _ in boot.bus + boot.flash.bus]
          + boot.app.expected)
    for addr, value in boot.initial.items():
        check((boot.words[addr] ^ value) & 0x300 == 0, "GPIO8/9 mask changed")
    carried(boot, old)
    return boot


def verify(rom, app):
    image, _, _ = load(app, ELF)
    for fill in (0xa5, 0x5a):
        controls = {c: Pins(rom, app, fill, c).complete() for c in (9, 13, SYSTEM, 41, 45, 48)}
        seen = []
        reset_to_zero = 0
        for name in ("clear", "colour", "service", "complete"):
            run = prior(image, name)
            old = retain(run, fill)
            # The last *decoded* frame is external state in this model.
            last, _ = run.rec.frames[-1]
            check(last == (LIT if name in ("service", "colour") else DARK), "wrong prior colour")
            for cause, control in controls.items():
                retry = Pins(rom, app, fill ^ 255, cause, old, control=control,
                             enable=LED if run.rec.enabled else 0)
                check(retry.initial == {ENABLE: 0 if name == "complete" else 0x100, HOLD0: 0}
                      and all(retry.words[a] == v for a, v in retry.initial.items()), "wrong pin seed")
                check(ram(retry) == old and retry.words[LOCK] == 0 and retry.words[RTC] == 0x13214,
                      "wrong SRAM or fresh RTC fixture")
                after(retry.complete(), old)
                lo, hi = run.stack.low, retry.stack.low
                check(hi-lo == 320 and len(run.stack.written.intersection(range(lo, hi))) > 0 and
                      retry.m.mem_read(lo, hi-lo) == run.m.mem_read(lo, hi-lo), "old stack")
                seen.append(last)
                if name in ("service", "colour"):
                    # Same preceding commands and SRAM, but a reset GPIO bank.
                    fresh = Pins(rom, app, fill ^ 255, cause, old, control=control)
                    check(fresh.initial == {ENABLE: 0, HOLD0: 0}
                          and fresh.words[ENABLE] == fresh.words[HOLD0] == fresh.words[LOCK] == 0
                          and ram(fresh) == old, "wrong reset-to-zero input")
                    after(fresh.complete(), old)
                    check(fresh.words[ENABLE] == 0 and retry.words[ENABLE] == 0x100 and
                          fresh.pcs == retry.pcs and fresh.app.index == retry.app.index == 20,
                          "GPIO alternatives were not distinguishable")
                    reset_to_zero += 1
        check(seen == [DARK]*6 + [LIT]*12 + [DARK]*6 and reset_to_zero == 12, "retention coverage")
        # Independent input controls, not claims about what the previous app left.
        for mask in (0x300, 0xffffffff):
            old = bytes([fill])*(END-SRAM)
            trial = Pins(rom, app, fill, SYSTEM, old, control=controls[SYSTEM], enable=mask, hold=mask)
            check(trial.initial == {ENABLE: mask, HOLD0: mask}, "missing mask control")
            after(trial.complete(), old)
        print(f"{fill:#x}: six cold controls, 24 SRAM restarts, 12 after a LIT command; "
              "12 zero-enable alternatives; two mask profiles. No new RMT command.")

    for addr in (TX, M8, M9, A, B, ENABLE+4, ENABLE+8, LOCK):
        try:
            quiet([("w", addr, 0)])
        except Rejected as exc:
            check(str(exc) == "pin, RMT or RTC access", "wrong negative control")
        else:
            raise AssertionError("observer missed a synthetic write")


if __name__ == "__main__":
    verify(*map(Path, sys.argv[1:]))
