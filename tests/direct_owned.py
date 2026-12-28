"""One RV32 run from the packed entry through Blood-owned RTC activation and LED teardown."""
import argparse
from hashlib import sha256
from pathlib import Path

from direct_arrival import Stack
from direct_capsule import load
from firstlight_rv32 import check, uc
from supervised_clock import COLD, GATES, MASK48, MASK52, TIMER, WARM, qualification
from supervised_cpu import QUIET, early
from supervised_pins import A, B, ENABLE, OFF, P, RESET, claim
from supervised_session import DARK, LIT, Session
from supervised_tx import LED, ROUTED, Wire, setup
from supervised_watch import FEED, HOLD, KEY, LOCK, audit, profile

ELF = "00a57c28dfe02875d793899eb53670d55f32a0c673d3f17453c99e93c9b25af4"
CFG = HOLD - 4
IDLE = (1 << 16) | (1 << 13) | (1 << 9) | 20
RESET_RTC = (4 << 28) | (IDLE & ~(1 << 9))
ACTIVE = RESET_RTC | (1 << 31)
LP_CLEAR = [("r", 0x600B0C00 + n, 0) for n in (0x28, 0x38, 0x30, 0x40)]
TICKS = 9 * 136000


def prior(selector):
    replace = {CFG: IDLE, HOLD: 200000}
    return QUIET + GATES + [("r", a, replace.get(a, v)) for a, v, _ in profile(selector)] + LP_CLEAR


def enable(selector):
    n = TICKS // (2 << selector)
    return [
        ("r", LOCK, 0), ("r", CFG, IDLE), ("w", LOCK, KEY),
        ("r", LOCK, KEY), ("r", CFG, IDLE), ("r", HOLD, 200000),
        ("w", HOLD, n), ("r", HOLD, n), ("r", CFG, IDLE),
        ("w", CFG, RESET_RTC), ("r", CFG, RESET_RTC), ("r", HOLD, n),
        ("r", LOCK, KEY), ("r", CFG, RESET_RTC), ("w", FEED, 1 << 31),
        ("r", CFG, RESET_RTC), ("w", CFG, ACTIVE), ("r", CFG, ACTIVE),
        ("w", LOCK, 0), ("r", LOCK, 0), ("r", CFG, ACTIVE), ("r", HOLD, n),
    ]


class Exercise(Session):
    """Reuse the button fixture, not the synthetic grant or its memory mapping."""
    def __init__(self, selector=0, state=COLD, epoch=0, lp=1024, routes=(RESET, RESET)):
        self.delay, self.epoch, self.lp = selector, epoch, lp
        self.first = prior(selector) + qualification(state, epoch & MASK52, lp)
        self.before = self.first + prior(selector) + [("r", TIMER, WARM)]
        self.armed = self.before + enable(selector)
        self.checked = self.armed + audit(selector) + LP_CLEAR
        self.ops = self.checked + self.bracket(40032) + claim(*routes)
        config = setup()
        split = config.index(("w", P + 0x24, LED))
        self.configured = self.ops + self.bracket(48032) + config[:split]
        self.last_check = LP_CLEAR + [("r", A, ROUTED), ("r", B, OFF), ("r", ENABLE, 0),
                                      ("r", TIMER, WARM), ("r", CFG, ACTIVE), ("r", LOCK, 0)]
        self.ops = self.configured + self.bracket(52032) + self.last_check
        self.ops += config[split:] + self.frame(56000, DARK)
        self.last, self.frames, self.feeds = 32032, [DARK], 0
        self.progress(72000)

    @staticmethod
    def transcript(ops):
        # This stage cleared pause-in-sleep when it selected RESET_RTC.
        return [(op, a, ACTIVE if op == "r" and a == CFG and v == 0xC0012214 else v)
                for op, a, v in ops]


class RTC:
    """Separate write-lock and readback model. Strobes are not stored data."""
    def __init__(self, selector):
        self.selector = selector
        self.words = {LOCK: 0, HOLD: 200000, CFG: IDLE}
        self.starts = self.initial = self.services = 0

    def put(self, address, value):
        if address == LOCK:
            check(value in (KEY, 0), "invalid write gate")
        else:
            check(self.words[LOCK] == KEY, "protected write")
            if address == FEED:
                check(value == 1 << 31, "strobe value")
                if self.starts:
                    self.services += 1
                else:
                    check(self.words[CFG] == RESET_RTC, "unexpected inactive feed")
                    self.initial += 1
                return
            check(not self.starts and not self.words[CFG] & 0x80001000, "changed active watchdog")
            if address == CFG and value & (1 << 31):
                check(value == ACTIVE and self.words[CFG] == RESET_RTC and self.initial == 1,
                      "unprepared activation")
                check(self.words[HOLD] * (2 << self.selector) == TICKS, "wrong hold scale")
                self.starts += 1
        self.words[address] = value


class Run(Wire):
    def __init__(self, image, ops, selector, lost=()):
        super().__init__(image, Exercise.transcript(ops))
        self.stack = Stack(self.m, image.stack_top)
        self.rtc = RTC(selector)
        self.lost = set(lost)
        self.writes = []

    def access(self, kind, addr, size, data=None):
        value = super().access(kind, addr, size, data)
        if kind == "w":
            self.writes.append((addr, data))
        if addr in self.rtc.words or addr == FEED:
            if kind == "w":
                if self.index - 1 not in self.lost:
                    self.rtc.put(addr, data)
                else:
                    self.lost.remove(self.index - 1)
            else:
                check(value == self.rtc.words[addr], f"RTC model mismatch at {self.index}")
        return value

    def finish(self, result, colors=()):
        self.run(result)
        check(not self.m.query(uc.UC_QUERY_TIMEOUT) and not self.lost, "incomplete observation")
        check([rgb for rgb, _ in self.rec.frames] == list(colors), "wrong LED sequence")
        check(not self.rec.enabled, "still driving GPIO")
        return self


def verify(elf):
    image, raw, _ = load(elf, ELF)
    early(image)
    check(sha256(raw).hexdigest() == "dc8c8c77728c83d72166410b77795c434917be888e9ef2ffa5ea9aded2857372",
          "unexpected owned capsule")
    deepest = 0
    for selector in range(4):
        for state in (COLD, WARM):
            s = Exercise(selector, state, routes=(OFF if selector & 1 else RESET,
                                                OFF if selector & 2 else RESET)).play()
            r = Run(image, s.finish(), selector).finish(0, (DARK, LIT, DARK))
            w = r.rtc
            check((w.starts, w.initial, w.services) == (1, 1, 3), "watchdog history")
            check(w.words[LOCK] == 0 and w.words[CFG] == ACTIVE, "unprotected exit")
            deepest = max(deepest, r.stack.top - r.stack.low)
    print("8 full paths,", deepest, "stack bytes observed; no SDK or mailbox. Synthetic model only.")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("elf", type=Path)
    verify(parser.parse_args().elf)
