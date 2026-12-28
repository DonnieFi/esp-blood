"""External RTC countdown scenarios around the real SDK-entry simulation.

The countdown and expiry event are synthetic. The event stops observation;
no reset is executed, and a strobe is not proof of a physical reload.
"""
import argparse
from hashlib import sha256
from pathlib import Path

from firstlight_rv32 import Rejected, check, uc
from sdk_entry import Entry
from sdk_handoff import VERIFIED
from sdk_init import PLL, SPI
from sdk_load import PC
from sdk_session import APP, DARK, DIRTY, HISTORY, LIT, PROBE, built, qualification
from sdk_watchdog import ENABLE, RTC, STAGE
from startup import verify as startup
from supervised_clock import CTRL
from supervised_session import RAW, STEPS, Session, down
from supervised_watch import FEED, KEY, LOCK


class Deadline:
    """Integer slow-clock time. Expiry wins over reload on the same tick."""
    def __init__(self, inherited=None):
        self.now = 0
        self.expires = inherited
        self.period = None
        self.open = self.expired = False
        self.writes, self.reloads = [], []

    def arm(self, request):
        stage, unit, number, ticks, action = request
        check((stage, unit, number, action) == (STAGE, RTC, 0, 4) and ticks > 0
              and not self.expired and self.period is None, "unexpected RTC enable")
        self.period = ticks
        self.expires = self.now + ticks

    def advance(self, dt):
        check(dt >= 0 and not self.expired, "nonmonotonic or expired timer")
        self.now += dt
        if self.expires is not None and self.now >= self.expires:
            self.expired = True
        return self.expired

    def write(self, addr, value, accepts):
        check(not self.expired and self.period is not None, "unarmed or expired service")
        if addr == LOCK:
            check(value in (0, KEY) and not (self.open and value == KEY), "key sequence")
            self.open = value == KEY
        else:
            check(addr == FEED and self.open and value == 1 << 31, "invalid strobe")
            self.writes.append(self.now)
            if accepts:
                self.reloads.append(self.now)
                self.expires = self.now + self.period


class Timed(Entry):
    def __init__(self, *args, inherited=None, drop=(), stall=None, age=0, **kwargs):
        self.timer = Deadline(inherited)
        self.drop, self.stall = drop, stall
        self.stopped_at = None
        self.age = age
        self.instructions = 0
        super().__init__(*args, **kwargs)
        if self.io.stuck:
            self.m.hook_add(uc.UC_HOOK_CODE, self.count)

    def count(self, *args):
        self.instructions += 1

    def rom(self, m, pc, size, arg):
        super().rom(m, pc, size, arg)
        if pc == 0x40000000 + ENABLE:
            check(self.calls.watch[-1] == (ENABLE, RTC), "wrong instance")
            self.timer.arm(self.calls.watch[-2])

    def record(self, m, pc, size, arg):
        super().record(m, pc, size, arg)
        if pc == VERIFIED and self.timer.advance(self.age):
            self.stopped_at = pc
            m.emu_stop()

    def block(self, m, pc, size, arg):
        super().block(m, pc, size, arg)
        # Only for the explicit stuck-device tests: spend one hypothetical
        # slow tick per poll block. Not a clock rate or instruction timing.
        if (self.io.stuck, pc) in ((PLL, 0x408715F2), (SPI, 0x4086E80A)):
            if self.timer.advance(1):
                self.stopped_at = pc
                m.emu_stop()

    def read(self, m, offset, size, base):
        value = super().read(m, offset, size, base)
        if self.started and base + offset == CTRL + 4:
            # Normal fixtures use a zero origin and no rollover. Use only
            # LP reads made by the app, not its internal grant or deadlines.
            if self.timer.advance(self.age + value - self.timer.now):
                self.stopped_at = m.reg_read(PC)
                m.emu_stop()
        return value

    def write(self, m, offset, size, value, base):
        super().write(m, offset, size, value, base)
        if self.started and base + offset in (FEED, LOCK):
            self.timer.write(base + offset, value, len(self.timer.writes) not in self.drop)

    def boundary(self, m, pc, size, name):
        super().boundary(m, pc, size, name)
        # Inject the scheduling gap before the scalar write can execute.
        if self.trial.primitive == ("esp_mmio_write32", FEED) and len(self.timer.writes) == self.stall:
            check(self.timer.open and self.timer.expires > self.timer.now, "stall location")
            expire(self.timer)
            self.stopped_at = pc
            m.emu_stop()


def expire(timer):
    check(not timer.advance(timer.expires - timer.now - 1), "premature timeout")
    check(timer.advance(1), "missed expiry")
    try:
        timer.write(FEED, 1 << 31, True)
    except Rejected as exc:
        check(str(exc) == "unarmed or expired service", "wrong late-service error")
    else:
        raise Rejected("late reload accepted")


def parked(run, name="park"):
    pc = run.m.reg_read(PC)
    check(pc == run.trial.image.sym[name] and run.m.mem_read(pc, 2) == b"\x01\xa0", "not a self-loop")
    check(not run.timer.open and run.timer.period == 1224000, "unprotected timer")
    expire(run.timer)


def verify(sdk, elf):
    image, raw, _ = built(elf, PROBE)
    check(sha256(raw).hexdigest() == APP, "changed application")
    args = sdk, raw, image
    session = Session().play()
    ops = session.finish()
    nominal = [4570, 7290, 10011]
    # All reload acceptance subsets see exactly the same app transcript.
    for mask in range(8):
        missing = {i for i in range(3) if mask & (1 << i)}
        run = Timed(*args, ops, session.input, drop=missing)
        run.expect(0, [DARK, LIT, DARK], 3)
        accepted = [t for i, t in enumerate(nominal) if i not in missing]
        check(run.timer.writes == nominal and run.timer.reloads == accepted, "strobe accounting")
        deadline = 1224000 + (accepted[-1] if accepted else 0)
        check(run.timer.expires == deadline and run.timer.now == 11497, "wrong deadline")
        parked(run)
    print("8 reload subsets: identical app result, last reload determines modeled expiry")

    for i in range(3):
        run = Timed(*args, ops, session.input, stall=i)
        run.start()
        check(run.history == HISTORY and run.stopped_at == image.sym["esp_mmio_write32"]
              and run.timer.expired and run.timer.writes == nominal[:i] and run.timer.open
              and run.trial.result is None and run.app_writes[-1] == (LOCK, KEY)
              and sum(a == FEED for a, _ in run.app_writes) == i, "expired before feed")
    print("3 independently expired unlock-to-strobe gaps; no subsequent CPU write")

    # The grant origin is not the loader's arm time. Debit an independent
    # synthetic verification delay before letting the application proceed.
    late = Timed(*args, ops, session.input, age=1224000)
    late.start()
    check(late.stopped_at == VERIFIED and late.history == HISTORY[:4] and not late.started
          and late.timer.expired and not late.app_writes, "expired before transfer")
    short = Timed(*args, ops, session.input, age=1224000 - 2300)
    short.start()
    check(short.history == HISTORY and short.timer.expired and short.stopped_at is not None
          and short.trial.result is None and not short.timer.writes and len(short.mail) == 4
          and [rgb for rgb, _ in short.trial.rec.frames] == [DARK], "unearned time claim")
    print("Injected loader age: expired before jump or during a falsely credited app session")

    absent = Timed(*args, qualification(lp=1024) + DIRTY)
    absent.expect(15, [], 0)
    check(not absent.timer.writes, "service without grant")
    parked(absent)

    cutoff = 72000 + 2560000
    held = Session().play(STEPS[:10] + [True] * 22, {9: LIT})
    timeout = (held.ops + held.read(cutoff, True) + held.bracket(cutoff + 1024)
               + held.frame(cutoff + 3000, DARK) + down())
    timed = Timed(*args, timeout, held.input)
    timed.expect(29, [DARK, LIT, DARK], held.feeds)
    check(timed.timer.reloads and timed.timer.reloads[-1] < timed.timer.now, "terminal feed")
    parked(timed)

    trap = Timed(*args, ops, session.input)
    trap.interrupt = True
    trap.start()
    check(trap.cut and trap.timer.reloads == nominal[:2] and trap.trial.rec.enabled
          and [rgb for rgb, _ in trap.trial.rec.frames] == [DARK, LIT], "trap placement")
    n = len(trap.app_writes)
    startup.fault(trap.m, image, 5, RAW)
    check(len(trap.app_writes) == n and trap.timer.reloads == nominal[:2], "trap continued service")
    parked(trap, "fault_park")
    print("Absent grant, held timeout and injected trap: terminal loops reach modeled expiry")

    for device, pc in ((PLL, 0x408715F2), (SPI, 0x4086E80A)):
        for inherited in (None, 32):
            waiting = Timed(*args, [], inherited=inherited, stuck=device)
            waiting.start()
            t = waiting.timer
            check(not waiting.initialized and not waiting.calls.watch and t.period is None,
                  "SDK armed before startup wait")
            if inherited is None:
                check(waiting.instructions == 50000 and not waiting.m.query(uc.UC_QUERY_TIMEOUT),
                      "host timeout or unaccounted stop")
                check(t.now > 1000 and not t.expired and waiting.stopped_at is None,
                      "assumed an inherited timeout")
            else:
                check(t.now == inherited and t.expired and waiting.stopped_at == pc,
                      "wrong early timeout")
    print("PLL and SPI: only an assumed prior timer ends either wait. No physical reset tested.")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("sdk", type=Path)
    parser.add_argument("elf", type=Path)
    options = parser.parse_args()
    verify(options.sdk, options.elf)
