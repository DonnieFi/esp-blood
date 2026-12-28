"""Observe an unseen counter alongside the packed Blood-owned entry. Offline only."""
import argparse
from pathlib import Path

from direct_owned import ACTIVE, CFG, DARK, ELF, Exercise, FEED, HOLD, IDLE, KEY, LIT, LOCK, Run, TICKS, Wire, load
from firstlight_rv32 import Rejected, check, rv, uc
from supervised_clock import CTRL
from supervised_pins import TX

PC = rv.UC_RISCV_REG_PC
STROBES = (4570, 7290, 10011)
FRAMES = (DARK, LIT, DARK)


class Counter:
    """Independent observer, not readable by the simulated program."""
    def __init__(self, remaining, accepted, running):
        self.remaining, self.accepted, self.running = remaining, accepted, running
        self.now = self.period = 0
        self.deadline = None
        self.expired = False
        self.initial, self.services, self.effective = [], [], []

    def until(self, tick):
        check(tick >= self.now and not self.expired, "late or decreasing time")
        if self.running and self.deadline is not None and tick >= self.deadline:
            self.expired = True
            self.now = self.deadline
        else:
            self.now = tick
        return self.expired

    def activate(self, period):
        check(not self.period and len(self.initial) == 1, "activation history")
        self.period = period
        # None means the inactive strobe took effect. A number represents
        # the hidden time left if that strobe did nothing.
        left = period if self.remaining is None else self.remaining
        check(0 < left <= period, "initial count")
        self.deadline = self.now + left

    def strobe(self):
        check(not self.expired, "reload after expiry")
        if not self.period:
            self.initial.append(self.now)
        else:
            i = len(self.services)
            self.services.append(self.now)
            if self.accepted & (1 << i):
                self.effective.append(self.now)
                self.deadline = self.now + self.period

    def cross(self):
        check(self.running and not self.until(self.deadline - 1), "early expiry")
        check(self.until(self.now + 1), "expiry not observed")
        try:
            self.strobe()
        except Rejected as exc:
            check(str(exc) == "reload after expiry", "wrong rejection")
            return
        raise AssertionError("late reload")


class Observe(Run):
    def __init__(self, image, ops, *, remaining=None, accepted=7, running=True, stall=None):
        self.clock = Counter(remaining, accepted, running)
        self.stall = stall
        self.cut = None
        super().__init__(image, ops, 0)

    def access(self, kind, addr, size, data=None):
        value = super().access(kind, addr, size, data)
        if kind == "w":
            if addr == FEED:
                self.clock.strobe()
            if addr == CFG and data == ACTIVE:
                self.clock.activate(self.rtc.words[HOLD] * (2 << self.rtc.selector))
        return value

    def boundary(self, m, pc, size, key):
        super().boundary(m, pc, size, key)
        timer = self.clock
        if self.primitive == ("esp_mmio_read32", CTRL + 4):
            # Non-wrapping fixture. Stop before delivery of a sample at or
            # beyond expiry. The clock never injects a new peripheral value.
            op, addr, tick = self.expected[self.index]
            check((op, addr) == ("r", CTRL + 4), "sample mismatch")
            if timer.until(tick):
                self.cut = "lp"
        if (self.primitive == ("esp_mmio_write32", FEED) and timer.period
                and len(timer.services) == self.stall):
            check(self.rtc.words[LOCK] == KEY, "stall outside unlock")
            timer.cross()
            self.cut = "service"
        if self.cut:
            m.emu_stop()

    def interrupted(self, reason, frames, enabled, lock):
        self.m.emu_start(self.image.entry, 0, count=1000000, timeout=2000000)
        check(not self.m.query(uc.UC_QUERY_TIMEOUT) and self.clock.expired
              and self.cut == reason and self.result is None, "not an observed cutoff")
        check(self.rtc.words[LOCK] == lock and self.rec.enabled == enabled
              and [c for c, _ in self.rec.frames] == list(frames), "cutoff effects")


def verify(elf):
    image, _, _ = load(elf, ELF)
    ops = Exercise().play().finish()
    reference = None
    complete = 0
    for remaining in (None, 20000):
        for mask in range(8):
            run = Observe(image, ops, remaining=remaining, accepted=mask)
            run.finish(0, FRAMES)
            if reference is None:
                reference = run.writes
            c = run.clock
            times = [t for i, t in enumerate(STROBES) if mask & (1 << i)]
            final = TICKS + times[-1] if times else 1297 + (remaining or TICKS)
            check(run.writes == reference and c.period == TICKS and c.initial == [1297]
                  and c.now == 11497 and tuple(c.services) == STROBES and c.effective == times
                  and c.deadline == final, "different observed result or counter")
            park = run.m.reg_read(PC)
            check(park == image.sym["park"] and run.m.mem_read(park, 2) == b"\x01\xa0",
                  "missing terminal loop")
            c.cross()
            complete += 1

    stalled = Observe(image, ops, running=False, accepted=0)
    stalled.finish(0, FRAMES)
    check(stalled.writes == reference and not stalled.clock.until(3 * TICKS), "stalled observer")
    for n in range(3):
        run = Observe(image, ops, stall=n)
        run.interrupted("service", FRAMES[:1 if n < 2 else 2], True, KEY)
        check(tuple(run.clock.services) == STROBES[:n], "late service committed")

    # Same visible programming, but a stale hidden count and no effective
    # reloads. These are sampled points, not timing predictions for hardware.
    for left, frames, enabled in ((1, (), False), (200, (), True), (500, FRAMES[:1], True),
                                  (7000, FRAMES[:2], True)):
        run = Observe(image, ops, remaining=left, accepted=0)
        run.interrupted("lp", frames, enabled, 0)
        check(run.clock.now == 1297 + left and run.writes == reference[:len(run.writes)],
              "not an identical write prefix")
        check(sum(addr == TX and word & 1 for addr, word in run.writes) == len(frames),
              "unexpected late start")
    # These are distinct CPU instances, not an implementation of reset.
    # A new apparent power-on has no history. A retained RTC reset cause
    # and a reset-like FLASHBOOT bit both stop before any peripheral write.
    for _ in range(2):
        repeated = Observe(image, ops)
        repeated.finish(0, FRAMES)
        check(repeated.writes == reference, "identical-entry replay")
    for addr, old, value in ((0x600B0410, 1, 0x10), (CFG, IDLE, IDLE | (1 << 12)),
                             (CFG, IDLE, ACTIVE)):
        i = ops.index(("r", addr, old))
        retry = Wire(image, ops[:i] + [("r", addr, value)])
        retry.run(34)
        check(not retry.rec.enabled and not retry.rec.frames
              and all(op == "r" for op, _, _ in retry.expected), "write on restart")

    print(complete, "same-result histories, 1 noncounting clock, 3 open-lock stalls,"
          " 4 stale-counter expiries. Two identical entries, three restart refusals; no actual reset.")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("elf", type=Path)
    verify(parser.parse_args().elf)
