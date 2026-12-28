"""One generated FIFO transaction against a reference deque and the pinned ELF."""
from collections import deque
import json
from pathlib import Path
import sys

from air_queue import (AirImage, Caller, DST, MAX, SLOTS, SRC, U, check, payload, state)


def exercise(image, seed, offset, n, cap):
    c = Caller(image, dirty=(seed & 255) or 0xa5)
    check(c("lab_begin", seed & 1) == 1, "begin")
    expected = deque()
    ticket = accepted = dropped = removed = 0

    def compare():
        check(state(c) == (accepted, dropped, 0, removed % SLOTS, len(expected), ticket, 0), "state")

    def submit(length):
        nonlocal ticket, accepted, dropped
        ticket += 1
        packet = payload(seed + ticket, length)
        c.m.mem_write(SRC, packet + b"!")
        rc = 0
        if 1 <= length <= MAX:
            if len(expected) == SLOTS:
                dropped += 1
                rc = 0x101
            else:
                expected.append(packet)
                accepted += 1
        check(c("lab_ingress", SRC, length, ticket) == rc, "submission")
        c.m.mem_write(SRC, bytes([0x5a])*(length+1))
        check(c("lab_ingress", SRC, length, ticket) == 0x102, "replay")
        compare()

    def poll(capacity):
        nonlocal removed
        guard = bytes([0xd6])*(MAX+2)
        c.m.mem_write(DST-1, guard)
        packet = b""
        if capacity and expected:
            packet = expected.popleft()[:capacity]
            removed += 1
        check(c("wifi_rt_poll_rx", DST, capacity) == len(packet) and
              c.m.mem_read(DST-1, MAX+2) == guard[:1]+packet+guard[1+len(packet):], "FIFO bytes or canary")
        compare()

    for i in range(offset):
        submit(1 + ((seed >> (i % 8)) & 63))
    for _ in range(offset):
        poll(U)
    submit(n)
    for i in range(SLOTS-1):
        submit(1 + ((seed >> i) & 63))
    submit(n)
    poll(cap)
    submit(14)
    for i in range(SLOTS+1):
        poll(U if i % 2 else 1+((seed >> i) & 31))
    check(not expected, "incomplete drain")


if __name__ == "__main__":
    image = AirImage(Path(sys.argv[1]))
    if sys.argv[2:] == ["--stream"]:
        # Reuse only the verified image. Each trial gets a new CPU, RAM and reference deque.
        for line in sys.stdin:
            args = json.loads(line)
            try:
                exercise(image, *args)
            except Exception as exc:
                print(json.dumps([args, repr(exc)]), flush=True)
            else:
                print(json.dumps([args, None]), flush=True)
    else:
        exercise(image, *map(int, sys.argv[2:]))
