"""Tear driver: independent one-millisecond deadline oracle on compiled RV32."""
from pathlib import Path
import sys

from frame_rv32 import Image, Turn, check
from station_rv32 import ACK, ANSWER, ASK, BOUND, OFFER, discover, response, station


def exercise(image, seconds, start, delta):
    deadline = start + 1000*seconds
    check(1 <= seconds <= 4294000 and 2 <= start <= 65535 and -2 <= delta <= 2, "generator range")
    p = station(image, Turn(start-2), Turn(start-1, (response(OFFER),)),
                Turn(start, (response(ACK, seconds=seconds),)), Turn(deadline+delta, (ASK,)))
    alive = delta < 0
    check(p.reports[2][2] == BOUND and p.reports[-1][2] == (BOUND if alive else 0), "deadline address")
    check((p.sessions[-1] == 1) == alive and ((3, ANSWER, True) in p.attempts) == alive, "deadline ARP")
    if not alive:
        discover(p, 3, 2)


if __name__ == "__main__":
    exercise(Image(Path(sys.argv[1])), *(int(s) for s in sys.argv[2:]))
