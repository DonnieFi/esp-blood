"""Responsive RMT fixture: derive completion from decoded writes, not the poll count."""
import argparse
from dataclasses import dataclass
from pathlib import Path

from supervised_tx import (ACK, DARK, LIT, R, RAW, SNAP, STATE, VALID, Image, Wire, boot,
                           check, down, early, prepared, sample, wired)
from tx_strict import cadences


@dataclass(frozen=True)
class Timing:
    period: int = 128          # Fast ticks between clock snapshots
    phase: int = 64            # Raw/status observation after the last snapshot
    width: int = 40            # Time from snapshot before START to snapshot after
    launch: int = 20           # Physical start relative to first snapshot
    offset: int = 0           # Move the 52-bit epoch, including through wrap
    fault: str = ""
    target: int = 0


class Peripheral:
    """Answer only accesses initiated by the compiled wait loop.

    The independent decoder gives us a duration at a crystal rate of 40 MHz.
    END latches at that duration, including through periods without polling.
    Raw and FSM here are co-sampled; real hardware need not be cycle coherent.
    """
    def __init__(self, params, index, start, frame):
        self.p = params
        self.fault = params.fault if params.target == index else ""
        self.at = None
        self.start = start
        self.physical = self.start + params.launch
        divisor = {"slow": 5, "fast": 3}.get(self.fault, 4)
        # One SYSTIMER tick is 62.5 ns. Scale only the peripheral time in
        # the two wrong-divider controls, not the instruction stream.
        self.finished = self.physical + (frame[1] * divisor + 249) // 250
        self.polls = []
        self.samples = 0

    def respond(self, kind, addr, data):
        if (kind, addr, data) == ("w", SNAP, VALID):
            if self.at is None:
                self.at = self.start + self.p.width
            else:
                self.at += self.p.period
            self.samples += 1
            check(self.samples <= 514, "unbounded clock polling")
            return sample(self.at)
        check((kind, addr) == ("r", RAW) and self.at is not None, "unexpected wait access")
        t = self.at + self.p.phase
        active = self.physical <= t < self.finished
        end = t >= self.finished
        if self.fault == "idle":
            active = False
        elif self.fault == "vanished" and t >= self.physical + 4096:
            active = False
        elif self.fault == "no-end":
            end = False
        elif self.fault == "stuck":
            active = True
        elif self.fault == "stale":
            end = True
        raw = int(end)
        if self.fault == "error" and end or self.fault == "late-latch" and t >= self.physical + 5100:
            raw |= 16
        pos = min(48, max(0, (t - self.physical) // 20))
        state = (512 | pos) if active else 49
        self.polls.append((self.at, t, raw, state))
        return [("r", RAW, raw), ("r", STATE, state)]

    def confirmed(self):
        # Observe, do not generate, the firmware's decision.
        check(self.polls and self.polls[-1][2:] == (1, 49), "ACK without clean idle END")
        check(self.polls[-1][0] >= self.finished, "ACK began before modeled completion")
        check(any(t >= self.physical + 4096 and status & 0xE00 and not raw
                  for _, t, raw, status in self.polls[:-1]), "no late activity")
        check(self.polls[-1][1] < self.finished + 1500, "excessively late observation")


class Responsive(Wire):
    def __init__(self, image, timing):
        self.params = timing
        self.index_frame = 0
        self.frames = [(timing.offset + 33000, DARK), (timing.offset + 53000, LIT),
                       (timing.offset + 73000, DARK)]
        self.device = None
        self.terminal = False
        super().__init__(image, boot(timing.offset) + prepared(*self.frames[0]))

    def access(self, kind, addr, size, data=None):
        if self.index == len(self.expected):
            check(not self.terminal, "extra frame or unexpected retry")
            i = self.index_frame
            if self.device is None:
                check(len(self.rec.frames) == i + 1, "start missing")
                t, expected = self.frames[i]
                check(self.rec.frames[i][0] == expected, "wrong colour")
                self.device = Peripheral(self.params, i, t + 4510, self.rec.frames[i])
            if (kind, addr, data) == ("w", R + 0x44, 1):
                self.device.confirmed()
                self.expected.extend(ACK + wired())
                self.index_frame += 1
                if self.index_frame < len(self.frames):
                    self.expected.extend(prepared(*self.frames[self.index_frame]))
                else:
                    self.terminal = True
                    self.expected.extend(down())
                self.device = None
            elif (kind, addr) == ("r", 0x600B019C):
                self.terminal = True
                self.expected.extend(down(True))
            else:
                self.expected.extend(self.device.respond(kind, addr, data))
        return super().access(kind, addr, size, data)

    def expect(self, result):
        self.run(result)
        expected = self.params.target if result else 3
        check(self.terminal and not self.rec.enabled and self.index_frame == expected
              and len(self.rec.frames) == expected + int(bool(result)), f"unexpected outcome {self.params}")


def verify(elf):
    image = Image(elf)
    early(image)
    count = 0
    for period, phase in cadences():
        Responsive(image, Timing(period, phase)).expect(0)
        count += 1
    print("Matched control schedules:", count, "x 3 decoded frames")
    for period in (16, 512):
        for phase in (0, period - 1):
            for width, launch in ((0, 0), (128, 0), (128, 128)):
                Responsive(image, Timing(period, phase, width, launch, -42345)).expect(0)
    bad = 0
    for target in range(3):
        for name in ("fast", "slow", "idle", "stuck", "vanished", "no-end", "error",
                     "late-latch", "stale"):
            Responsive(image, Timing(fault=name, target=target)).expect(24)
            bad += 1
    for timing, code in ((Timing(width=129), 24), (Timing(513, 0), 24),
                         (Timing(0, 0), 26), (Timing(9, 0), 24)):
        Responsive(image, timing).expect(code)
        bad += 1
    print(f"12 additional wrap and bracket cases; {bad} refusals. Synthetic timing only.")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("elf", type=Path)
    verify(parser.parse_args().elf)
