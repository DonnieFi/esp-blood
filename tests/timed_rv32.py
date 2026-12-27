#!/usr/bin/env python3
"""Offline timed first-light oracle. Run: python3 tests/timed_rv32.py path/to/firstlight.elf

Assume a running 16 MHz SYSTIMER and 80 MHz RMT source. Advance simulated
time at snapshots, not by instruction count. No board or physical TX model.
"""
import argparse
import json
import struct
from pathlib import Path

from firstlight_rv32 import (CONF, ENABLE, GPIO, INPUT, MUX, OFF, ON, PCR, RAW,
                            RMT, STOP, ELFError, Image, Rejected, Trial,
                            check, elftools, rv, uc)

TIMER = 0x6000A000
SNAP, LOW = TIMER + 4, TIMER + 0x44
UPDATE, VALID = 1 << 30, 1 << 29
GUARD, LIMIT, STABLE = 280 * 16, 1000 * 16, 20000 * 16

# Each TX script supplies (elapsed ticks at the next snapshot, RAW flags).
OK = ((1600, 0), (6400, 1))
TIMEOUT = ((LIMIT - 1, 0), (LIMIT, 0))
# GPIO9: (pressed, ticks since last snapshot, required frame after sample).
PRESS = (
    (True, 1, None), (True, STABLE, None),                 # held at boot
    (False, 1, None), (False, STABLE - 1, None),
    (True, 1, None), (True, STABLE, None),                 # not yet armed
    (False, 1, None), (False, STABLE, None),
    (True, 1, None), (True, STABLE - 1, None), (False, 1, None),
    (True, 1, None), (True, STABLE - 1, None), (True, 1, ON),
)
RELEASE = (
    (True, STABLE, None), (False, 1, None), (False, STABLE - 1, None),
    (True, 1, None), (False, 1, None), (False, STABLE, OFF),
    (False, STABLE, None),
)


class Timed(Trial):
    def __init__(self, image, transfers, steps=(), *, valid_after=64):
        super().__init__(image, [pressed for pressed, _, _ in steps])
        self.transfers, self.steps = transfers, steps
        self.now = -GUARD - 1 - LIMIT  # first deadline rolls the low word to zero
        self.guard = self.elapsed = self.valid_polls = None
        self.valid_after = valid_after
        self.snapshots = self.stops = 0
        self.guards, self.observations = [], []
        self.sampled = self.stamped = self.need_stop = False

    def start(self):
        check(self.stamped, "missing timestamp immediately before TX_START")
        check(len(self.frames) < len(self.transfers), "extra TX_START")
        if self.guard is not None:
            delay = self.now - self.guard
            check(delay >= GUARD, f"low guard only {delay} ticks")
            self.guards.append(delay)
            self.guard = None
        self.transfer = self.transfers[len(self.frames)]
        super().start()  # includes register checks and independent pulse/GRB decode
        self.started = self.now

    def snapshot(self):
        if self.active:
            check(self.elapsed is not None, "time sampled before RAW flags")
            self.now = self.started + self.elapsed
            if self.polls[-1] == len(self.transfer):
                self.observations.append(dict(start_low=self.started & 0xFFFFFFFF,
                                              elapsed_ticks=self.elapsed, raw=self.raw))
                self.need_stop = self.raw != 1 or self.elapsed > LIMIT
                self.active = self.need_stop
            self.elapsed = None
        elif self.sampled:
            _, delta, self.expected = self.steps[self.index - 1]
            self.now += delta
            self.sampled = False
        elif self.ram:
            check(len(self.ram) == 50, "timestamp before frame ready")
            self.now += 1  # distinct start reading before the scripted TX clock
            self.stamped = True
        else:
            check(self.guard is not None, "timestamp before GPIO sample")
            self.now += next(self.guard_ticks, 1)
        return self.now & 0xFFFFFFFF

    def read(self, m, offset, size, base):
        addr = base + offset
        if addr != CONF:  # allow the command's read-modify-write
            self.stamped = False
        if base == TIMER:
            self.access(addr, size, "esp_mmio_read32")
            check(self.valid_polls is not None, "timer read without snapshot command")
            if addr == SNAP:
                self.valid_polls += 1
                check(self.valid_polls <= 64, "exceeded 64 VALID polls")
                return VALID if self.valid_polls >= self.valid_after else UPDATE
            check(addr == LOW and self.valid_polls >= self.valid_after, "invalid timer read")
            self.valid_polls = None
            self.valid_after = 2
            return self.snapshot()
        check(self.valid_polls is None, "interrupted snapshot")
        if addr == RAW:
            self.access(addr, size, "esp_mmio_read32")
            check(self.active and not self.need_stop and self.elapsed is None,
                  "unexpected RAW poll or missing timestamp")
            self.elapsed, self.raw = self.transfer[self.polls[-1]]
            self.polls[-1] += 1
            return self.raw
        if addr == INPUT:
            check(not self.sampled and not self.stops, "missing sample time or resumed after fault")
            value = super().read(m, offset, size, base)
            # Trial checks the pins and supplies noisy input bits. Only the
            # timed script, not every physical edge, can authorize a frame.
            self.expected = None
            self.sampled = not self.stop
            return value
        return super().read(m, offset, size, base)

    def write(self, m, offset, size, value, base):
        addr = base + offset
        check(self.valid_polls is None, "write during snapshot")
        if base == TIMER:
            self.access(addr, size, "esp_mmio_write32")
            check(addr == SNAP and value == UPDATE, "invalid snapshot command")
            self.valid_polls = 0
            self.snapshots += 1
            return
        if addr == CONF and value & STOP:
            # STOP may also be asserted on the configuration update of one abort.
            check(self.need_stop or (self.stops and self.guard is not None), "unexpected TX_STOP")
            if self.need_stop:
                self.active = self.need_stop = False
                self.stops += 1
                self.expected = OFF
        if addr == ENABLE or (addr == CONF and value & STOP):
            self.guard = self.now
            self.guard_ticks = iter((0, GUARD - 1))
        super().write(m, offset, size, value, base)
        self.stamped = False

    def run(self, result=None):
        # Same RX/RW loads and real function-entry hooks as Trial, plus SYSTIMER.
        m = uc.Uc(uc.UC_ARCH_RISCV, uc.UC_MODE_RISCV32)
        for addr, size, prot, data in self.image.loads:
            m.mem_map(addr, (size + 4095) & ~4095, prot)
            if data:
                m.mem_write(addr, data)
        for base in (RMT, GPIO, MUX, PCR, TIMER):
            m.mmio_map(base, 4096, self.read, base, self.write, base)
        for name in ("esp_app_main", "park", "esp_mmio_read32", "esp_mmio_write32"):
            pc = self.image.sym[name]
            m.hook_add(uc.UC_HOOK_CODE, self.boundary, name, begin=pc, end=pc)
        m.emu_start(self.image.entry, 0, timeout=2_000_000, count=1_000_000)
        check(self.stop == ("next sample" if result is None else "park"),
              f"unexpected exit: {self.stop}")
        if result is not None:
            a0 = m.reg_read(rv.UC_RISCV_REG_A0)
            check(a0 == result, f"expected park {result}, got {a0}")
        check(not self.active and self.polls == [len(t) for t in self.transfers], "incomplete TX/STOP")
        check(self.index == len(self.steps) and not self.sampled, "incomplete GPIO script")
        check(self.valid_polls == (64 if self.valid_after > 64 else None), "wrong VALID polling")
        return dict(samples=self.index, snapshots=self.snapshots, guard_ticks=self.guards,
                    starts=[[i, f"{l:06x}", f"{r:06x}"] for i, l, r in self.frames],
                    polls=self.polls, observations=self.observations,
                    aborts=self.stops, stop=self.stop, result=self.result)


def verify(path):
    image = Image(path)
    cases = {}
    for label, transfers, steps, result in (
        ("held_bounce_press_release", (OK, OK, OK), PRESS + RELEASE, None),
        ("done_before", (((LIMIT - 1, 1),),), (), None),
        ("done_at_wrap", (((LIMIT - 1, 0), (LIMIT, 1)),), (), None),
        ("late_done", (((LIMIT + 1, 1),), OK), (), 1),
        ("timeout_at", (TIMEOUT, OK), (), 1),
        ("press_error_and_done", (OK, ((6400, 0x11),), OK), PRESS, 1),
        ("retry_failure", (OK, TIMEOUT, ((6400, 0x10),)), PRESS, 2),
        ("counter_stuck", (((0, 0),) * 256,), (), 2),  # 256 unchanged polls from TX start
        ("never_valid", (), (), 2),
    ):
        try:
            trial = Timed(image, transfers, steps, valid_after=65 if label == "never_valid" else 64)
            cases[label] = trial.run(result)
        except (Rejected, uc.UcError) as exc:
            raise Rejected(f"{label}: {exc}") from exc
    return dict(offline_simulation=True, elf_sha256=image.sha, unicorn=uc.__version__,
                pyelftools=elftools.__version__, assumed_timer_hz=16_000_000, cases=cases,
                summary=dict(passed=len(cases), guard_us=280, deadline_us=1000, debounce_ms=20))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("elf", type=Path)
    args = parser.parse_args()
    try:
        print(json.dumps(verify(args.elf), indent=2))
    except (Rejected, OSError, ELFError, struct.error) as exc:
        parser.exit(1, f"timed RV32 verification failed: {exc}\n")


if __name__ == "__main__":
    main()
