"""State, transaction and timing controls for the integrated, offline-only image."""
from pathlib import Path
import sys

from airnet_rv32 import (ACK, ANSWER, ASK, BOUND, MAX, OFFER, Run, Slot, StackImage, U,
                         answer, check, lease, request, response)
from frame_rv32 import Image, Turn
from station_rv32 import ANNOUNCE, NAK, ZERO, discover, station


def compare(image, baseline):
    cases = [
        [*lease(), Slot(21, request()), Slot(22, ASK), Slot(23, request(b"PING!")), Slot(24, request())],
        [*lease(), Slot(21, request(), accept=0), Slot(22), Slot(23, request())],
        [*lease(), Slot(60019), Slot(60020, ASK), Slot(65019), Slot(65020, request())],
        [*lease(), Slot(60020), Slot(61000, response(ACK)), Slot(120020, ASK),
         Slot(181000, ASK, tag=2)],
        [*lease(1), Slot(1019, ASK), Slot(1020, ASK, tag=2), Slot(1021, request(), tag=2)],
        [*lease(), Slot(21, link=0), Slot(22), Slot(23, response(OFFER, 3), tag=3),
         Slot(24, response(ACK, 3), tag=3), Slot(25, ASK, tag=3)],
        [Slot(0), Slot(10, response(OFFER)), Slot(11, response(NAK, address=ZERO)),
         Slot(12, response(ACK), tag=2), Slot(13, ASK, tag=2)],
        [Slot(0, accept=0), Slot(1499), Slot(1500), Slot(1510, response(OFFER)),
         Slot(1520, response(ACK)), Slot(1530, request())],
        [Slot(10*i, bytes([i])*(i+1)) for i in range(16)],
        [*lease(U), Slot(U, ASK)],
    ]
    count = 0
    for case in cases:
        old = station(baseline, *(Turn(t.ms, (t.packet,) if t.packet else (), t.link, t.accept) for t in case))
        current = Run(image, case).run()
        check(current.attempts == old.attempts and current.reports == old.reports and
              current.sessions == old.sessions and sum(current.reads) == old.reads,
              "drift from the separately linked station")
        count += len(current.reports)
    print("PASS", len(cases), "baseline comparisons,", count, "turns including two sends in one poll")


def retire(image):
    # A full down/up transition may occur between two polls. A frame tagged
    # with the former generation must not reach the new stack.
    trial = [*lease(), Slot(21, request(), flap=1), Slot(22, response(OFFER, 2), 2),
             Slot(23, response(ACK, 2), 2), Slot(24, request(), 2)]
    p = Run(image, trial).run()
    discover(p, 3, 2)
    check(p.sessions == [1]*3+[2]*4 and p.reads[3] == 0 and p.releases[3] == 4
          and [r[2] for r in p.reports[3:]] == [0, 0, BOUND, BOUND]
          and p.attempts[-1] == (6, answer(8), True), "flap or stale request")
    p = Run(image, [*lease(), Slot(21, request(), link=0), Slot(22, response(ACK)),
                    Slot(23, response(OFFER, 3), 3), Slot(24, response(ACK, 3), 3),
                    Slot(25, request(), 3)]).run()
    discover(p, 4, 3)
    check(p.sessions == [1]*3+[2]+[3]*4 and p.reads[3:5] == [0, 0] and p.releases[3:5] == [4, 5] and
          p.reports[-1][2] == BOUND, "down and delayed ACK")
    p = Run(image, [Slot(0), Slot(10, response(OFFER)), Slot(11, response(NAK, address=ZERO)),
                    Slot(12, response(ACK)), Slot(13, request())]).run()
    discover(p, 3, 2)
    check(p.reads[-2:] == [0, 0] and not any(r[2] for r in p.reports), "old ACK after NAK")
    for start in (U-15, U+23, (1 << 63) + 431):
        p = Run(image, [*lease(1, start), Slot(start+1019, ASK), Slot(start+1020, ASK),
                        Slot(start+1021, ASK, 2)]).run()
        discover(p, 4, 2)
        check(p.attempts[3] == (3, ANSWER, True) and p.reads[-2:] == [0, len(ASK)]
              and [r[2] for r in p.reports[-3:]] == [BOUND, 0, 0], "64-bit expiry")
    print("PASS carrier flap, down/up, old-generation NAK follow-up and 64-bit deadlines")


def pending(image):
    p = Run(image, [Slot(0, accept=2), Slot(10, flap=1, complete=5), Slot(1510, complete=1),
                    Slot(1520, response(OFFER, 2), 2), Slot(1530, response(ACK, 2), 2)]).run()
    check(p.retained == [1, 1, 0, 0, 0] and [ok for _, _, ok in p.attempts] == [True, False, True, True, True]
          and p.reports[-1][2] == BOUND, "unexpected retirement or stale TX")
    check(p.receipts == [0, 2, 1, 0, 0], "completion outcomes")
    discover(p, 2, 2)
    p = Run(image, [*lease(), Slot(60020, ASK, accept=2), Slot(60021, ASK, complete=3),
                    Slot(60022, ASK, complete=4)]).run()
    check(p.retained == [0]*3+[4, 4, 0] and
          p.attempts[4:] == [(3, ANSWER, False), (4, ANSWER, False), (5, ANSWER, True)],
          "held renew, stale completion, or resubmission")
    check(len(p.staged) == 5 and p.staged[-1] == (5, ANSWER), "no phantom delivery")
    print("PASS pending TX across flap, busy in same poll, exact completion and retry")


def boundaries(image):
    for mode, n in ((2, 1), (U, 1), (1, 0), (0, 17)):
        p = Run(image, [Slot(i) for i in range(n)], mode).run(expect=1)
        check(not p.clocks and not p.attempts, "invalid input opened a turn")
    p = Run(image, [Slot(3, MAX+1), Slot(4, U), Slot(5, bytes(MAX)), Slot(6, b"X")]).run()
    check(p.reads == [0, 0, MAX, 1] and p.releases == [1, 2, 3, 4]
          and [r[3] for r in p.reports] == [0, 0, 1, 1], "oversize release or stale read")
    for slot in (Slot(0), Slot(2, link=2), Slot(2, accept=3), Slot(2, flap=1, link=0),
                 Slot(2, flap=2), Slot(2, ticket=1), Slot(2, b"X", ticket=0),
                 Slot(2, b"X", ticket=1), Slot(0xfffff001 << 32)):
        p = Run(image, [Slot(1, b"X"), slot]).run(expect=2)
        check(len(p.reports) == p.polls == 1 and len(p.attempts) == 1, "invalid second descriptor reached stack")
    p = Run(image, [Slot(0, ticket=91)]).run(expect=2)
    check(p.last_release == 91 and not p.polls and not any(p.reads), "zero-length ownership leak")
    p = Run(image, [Slot(0, request(), flap=1)]).run(expect=2)
    check(not p.polls and not any(p.reads), "unsupported initial flap")
    p = Run(image, [Slot(i, request(), link=0) for i in range(16)]).run()
    check(p.reports == [(0, 0, 0, 0)]*16 and not any(p.reads) and not p.staged, "offline progress")
    check(p.down_attempts == 16, "expected link-gated attempts")
    print("PASS invalid configuration, descending clock, invalid or repeated tickets, oversized and offline input")


def reference_limits(image):
    # Negative observations, not desired behavior. Neither is fixed by a frame driver.
    zero = Run(image, [*lease(0), Slot(21, ASK)]).run()
    check(not any(r[2] for r in zero.reports) and (2, ANNOUNCE, True) in zero.attempts, "reference zero lifetime")
    repeat = Run(image, [*lease(1), Slot(1000, response(ACK, seconds=1)), Slot(1020, ASK)]).run()
    check(repeat.attempts[-1] == (4, ANSWER, True), "reference ACK extension")
    print("REFERENCE LIMITS: zero-lease announcement and duplicate-ACK extension observed")


if __name__ == "__main__":
    image = StackImage(Path(sys.argv[1]))
    compare(image, Image(Path(sys.argv[2])))
    retire(image)
    pending(image)
    boundaries(image)
    reference_limits(image)
