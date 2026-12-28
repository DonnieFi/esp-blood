"""Whole-program First Light transcripts. Timing, inputs and watchdog grant are synthetic."""
import argparse
from pathlib import Path

from firstlight_rv32 import Image, check
from supervised_clock import MASK48, MASK52, mark, qualification, slow
from supervised_cpu import early
from supervised_pins import ENABLE, OFF, P, RESET, claim
from supervised_tx import (ACK, DARK, FAULT, LIT, RAW, Wire, down, poll, prepared, sample,
                           setup, wired)
from supervised_watch import FEED, HOLD, LOCK, REPORT, audit

BOX = 0x40810000  # synthetic, outside the first 64 KiB, no actual loader contract
STEPS = [False] * 5 + [True] * 5 + [False] * 5
STEP = 80004      # 4 intervals less a 16-tick read window = 320,000
BUTTON = P + 0x3C


def ticket(origin=0, budget=68000, flags=15):
    return [("r", BOX + 4 * i, v)
            for i, v in enumerate((flags, origin & 0xFFFFFFFF, origin >> 32, budget))]


def interval(t):
    return 17 * t // 2000  # 136 kHz versus 16 MHz


def emit(t, rgb, bracket, fault=False):
    # 400 ticks per sample, at 16 MHz. One late-busy observation at
    # 4,400 ticks, clock-only samples and finally END at 5,600 ticks.
    sent = t + 4550
    seq = prepared(t, rgb)
    bound = seq.index(sample(t + 4510)[0], len(seq) - 5 - len(sample(0)))
    check(seq[bound:-5] == sample(t + 4510), "unexpected prestart layout")
    result = seq[:bound] + bracket + seq[-5:] + sample(sent)
    for n in range(1, 13):
        result += poll(sent + 400 * n, 0, 512 + min(n * 20, 48))
    result += sample(sent + 5200) + sample(sent + 5600)
    result += poll(sent + 6000, 17 if fault else 1, 49)
    return result if fault else result + ACK + wired()


class Session:
    def __init__(self, epoch=0, lp=1024, delay=0, budget=68000, routes=(RESET, RESET)):
        self.epoch, self.lp, self.delay = epoch, lp, delay
        self.origin = (lp - 1024) & MASK48
        self.input = ticket(self.origin, budget)
        self.grant = qualification(t=epoch & MASK52, lp=lp) + self.input + audit(delay) * 2
        self.approved = self.grant + self.bracket(40032)
        self.owned = self.approved + claim(*routes)
        self.provisioned = self.owned + self.bracket(48032)
        self.connected = self.provisioned + setup()
        self.ops = self.connected + self.frame(56000, DARK)
        self.last = 32032
        self.frames = [DARK]
        self.feeds = 0
        self.progress(72000)

    def at(self, t):
        return (self.lp + interval(t)) & MASK48

    def bracket(self, t):
        lo = self.at(t)
        return audit(self.delay) + mark((self.epoch + t) & MASK52, lo, (lo + 1) & MASK48)

    def frame(self, t, rgb, fault=False):
        return emit(self.epoch + t, rgb, self.bracket(t + 4510), fault)

    def progress(self, t):
        self.ops += self.bracket(t)
        if t - self.last >= 320000:
            self.ops += audit(self.delay) + slow((self.at(t) + 2) & MASK48)
            self.ops += REPORT + audit(self.delay) + slow((self.at(t) + 3) & MASK48)
            self.last = t
            self.feeds += 1

    def read(self, t, pressed, width=16):
        return (wired() + sample(self.epoch + t) + [("r", BUTTON, 0x81 if pressed else 0x281)]
                + sample(self.epoch + t + width))

    def turn(self, t, pressed, action=None):
        self.ops += self.read(t, pressed)
        if action is not None:
            self.ops += self.bracket(t + 1024) + self.frame(t + 3000, action)
            self.frames.append(action)
            if action == DARK:
                self.ops += self.bracket(t + 16000)
            else:
                self.progress(t + 16000)
        else:
            self.progress(t + 1024)

    def play(self, levels=STEPS, actions=None, times=None):
        # Explicit expected actions; no debounce logic in the bus fixture.
        if times is None:
            times = [96000 + i * STEP for i in range(len(levels))]
        if actions is None:
            actions = {9: LIT, 14: DARK}
        for i, (when, pressed) in enumerate(zip(times, levels, strict=True)):
            self.turn(when, pressed, actions.get(i))
        return self

    def finish(self):
        return self.ops + down()


def verify(elf):
    image = Image(elf)
    early(image)
    counts = {}

    def expect(ops, code, frames=None):
        trial = Wire(image, ops)
        trial.run(code)
        counts[code] = counts.get(code, 0) + 1
        if frames is not None:
            check([rgb for rgb, _ in trial.rec.frames] == frames, "frame history")
        return trial

    def complete(session):
        trial = expect(session.finish(), 0, [DARK, LIT, DARK])
        check(not trial.rec.enabled and session.feeds > 0 and session.feeds ==
              sum(op == "w" and addr == FEED for op, addr, _ in session.ops), "service count")

    for delay in range(4):
        complete(Session(delay=delay, routes=(OFF if delay & 1 else RESET,
                                             OFF if delay & 2 else RESET)).play())
    complete(Session(epoch=-89000, lp=MASK48 - 2200).play())
    complete(Session(epoch=(1 << 32) - 56000).play())
    # Held BOOT cannot arm a press. Bounces restart each window separately.
    complete(Session().play([True] * 3 + STEPS, {12: LIT, 17: DARK}))
    chatter = []
    for level in (False, True, False):
        chatter += [level] * 4 + [not level] + [level] * 5
    complete(Session().play(chatter, {19: LIT, 29: DARK}))
    exact = [96000 + i * STEP for i in range(16)]
    exact[4] -= 1
    complete(Session().play([False] + STEPS, {10: LIT, 15: DARK}, exact))
    for extra in (0, 1):
        # A gap of exactly 128,000 (including both read windows) is allowed.
        held = [False] * 5 + [True] * (5 + 4 * extra) + [False] * 5
        times = [96000 + STEP * i + (127984 + extra - STEP if i >= 9 else 0)
                 for i in range(len(held))]
        complete(Session().play(held, {9 + 4 * extra: LIT, 14 + 4 * extra: DARK}, times))

    s = Session()
    for flags in (0, 7, 14, 16, 0xA5A5A5A5):
        expect(qualification(lp=1024) + ticket(flags=flags), 15, [])
    expect(Session(budget=58640).grant, 15, [])
    expect(Session(budget=58709 - 1).approved, 15, [])
    expect(Session(budget=58776).provisioned, 18, [])
    complete(Session(budget=58777).play())
    complete(Session(lp=MASK48 - 370, budget=58777).play())
    wait = Session(budget=58777)
    expect(wait.grant + wait.bracket(100000), 15, [])
    expect(s.approved + [("r", 0x20001000, 1)], 3, [])
    expect(s.owned + s.bracket(1312032), 18, [])
    expect(s.owned + audit() + mark(1200032, 12267, 12268), 18, [])
    expect(s.connected + s.frame(56000, DARK, fault=True) + down(True), 24, [DARK])

    expect(s.ops + wired()[:-1] + [("r", ENABLE, 0)] + down(), 27, [DARK])
    expect(s.ops + wired() + FAULT + down(), 28, [DARK])
    expect(s.ops + s.read(96000, False, 513) + down(), 28, [DARK])
    expect(s.ops + wired() + sample(72000) * 256 + down(), 28, [DARK])
    # The CPU's independent iteration bound still holds while ticks creep forward.
    expect(s.ops + wired() + [op for i in range(1, 2049) for op in sample(72000 + i)]
           + down(), 28, [DARK])
    # The first lit transfer needs fresh input, watchdog and time clearance.
    candidate = Session().play(STEPS[:9], {})
    t = 96000 + 9 * STEP
    head = candidate.ops + candidate.read(t, True)
    profile = audit()
    i = next(i for i, (_, addr, _) in enumerate(profile) if addr == HOLD)
    broken = profile[:i] + [("r", HOLD, 0)]
    expect(head + broken + down(), 16, [DARK])
    reserved = head + candidate.bracket(t + 1024)
    sent = candidate.frame(t + 3000, LIT)
    tx = len(prepared(0, LIT)) - 5 - len(sample(0))
    expect(reserved + sent[:tx] + broken + down(), 16, [DARK])
    expect(reserved + candidate.frame(t + 3000, LIT, True) + down(True), 24, [DARK, LIT])
    # Preserve the exact setup, then move BOTH clocks during the RAM fill.
    for age in (160000, 700000):
        begin = t + 1024 + age - 4510
        delayed = candidate.frame(begin, LIT)
        stop = tx + len(candidate.bracket(begin + 4510))
        expect(reserved + delayed[:stop] + down(), 23, [DARK])

    # A service refusal must not turn into a new sample or a second unlock.
    normal = Session().play()
    at = normal.ops.index(("w", LOCK, REPORT[0][2]))
    expect(normal.ops[:at + 1] + [("r", LOCK, 0), ("w", LOCK, 0), ("r", LOCK, 0)]
           + down(), 19, [DARK])
    deadline = 72000 + 2560000
    for level in (False, True):
        idle = Session().play([level] * 32, {})
        expect(idle.ops + idle.read(deadline, level) + down(), 29, [DARK])
    held = Session().play(STEPS[:10] + [True] * 22, {9: LIT})
    timeout = held.ops + held.read(deadline, True) + held.bracket(deadline + 1024)
    expect(timeout + held.frame(deadline + 3000, DARK) + down(), 29, [DARK, LIT, DARK])
    expect(timeout + held.frame(deadline + 3000, DARK, True) + down(True), 24, [DARK, LIT, DARK])
    expect(held.ops + held.read(deadline, True) + broken + down(), 16, [DARK, LIT])
    # An ON cannot use the cleanup reserve, even with a valid button edge.
    late = Session().play([False] * 20 + [True] * 4, {})
    press = 96000 + STEP * 24
    expect(late.ops + late.read(press, True) + late.bracket(press + 1024) + down(), 29, [DARK])
    # At the fastest scripted cadence, 21 further readings must still
    # fit after the lit frame. Ignore the first while BOOT remains held.
    fast = [88000 + i * 17024 for i in range(127)]
    for i in (106, 121):
        past = Session().play([False] * (i - 19) + [True] * 19, {}, fast[:i])
        expect(past.ops + past.read(fast[i], True) + past.bracket(fast[i] + 1024)
               + down(), 29, [DARK])
    after = [v + (14976 if i > 105 else 0) for i, v in enumerate(fast)]
    complete(Session().play([False] * 86 + [True] * 21 + [False] * 20,
                            {105: LIT, 126: DARK}, after))
    # The last turn would be eligible for a feed. It may only clean up.
    tail = Session().play([False] * 86 + [True] * 40, {105: LIT}, after[:126])
    stop = max(after[-1], tail.last + 320000)
    check(stop < deadline, "wrong timeout under test")
    last = tail.ops + tail.read(stop, True) + tail.bracket(stop + 1024)
    expect(last + tail.frame(stop + 3000, DARK) + down(), 29, [DARK, LIT, DARK])
    expect(last + tail.frame(stop + 3000, DARK, True) + down(True), 24, [DARK, LIT, DARK])
    # A button read can precede the cutoff while the progress bracket
    # follows it. No feed or further button read in the latter case.
    for epoch in (0, -2600000):
        before = Session(epoch=epoch).play([False] * 31, {}, [107000 + 81500 * i for i in range(31)])
        check(2632524 - before.last >= 320000, "late control not service-eligible")
        expect(before.ops + before.read(2631500, False) + before.bracket(2632524)
               + down(), 29, [DARK])
        for left in (16000, 16001):
            edge = Session(epoch=epoch).play([False] * 31, {}, [112000 + STEP * i for i in range(31)])
            now = deadline - left
            check(now - edge.last >= 320000, "window edge not service-eligible")
            edge.ops += edge.read(now - 1024, False)
            if left == 16001:
                edge.progress(now)
            else:
                edge.ops += edge.bracket(now)
            expect(edge.ops + edge.read(deadline, False) + down(), 29, [DARK])
    print("Finite session by park code:", counts, "simulated time and GPIO only")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("elf", type=Path)
    verify(parser.parse_args().elf)
