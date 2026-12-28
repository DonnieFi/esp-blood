"""One generated lease history on a new RV32 CPU with an absolute-time oracle."""
import json
from pathlib import Path
import sys

from airnet_rv32 import ANSWER, ASK, BOUND, Run, Slot, U, check, lease
from lease_cases import ack, address, request_ids
from lease_contract import LeaseImage
from station_rv32 import ANNOUNCE, XID, discover


def exercise(image, seconds, origin, mode, delta):
    check(1 <= seconds <= U and 0 <= origin <= 3 and 0 <= mode <= 3 and -1 <= delta <= 1, "case bounds")
    start = (0, U-15, U+37, (1 << 63)+109)[origin]
    bound = start+20
    half = bound+(seconds//2)*1000
    expiry = bound+seconds*1000
    can_request = seconds >= 120 and mode != 0
    # 0 unsolicited, 1 stale ID, 2 correct, 3 rejected transmission.
    submission = half if can_request else bound+1
    token = XID+256 if mode >= 2 else XID
    p = Run(image, [*lease(seconds, start), Slot(submission, accept=int(mode != 3)),
                    Slot(submission+1, ack(token, seconds)), Slot(expiry+delta, ASK)]).run()
    renewed = can_request and mode == 2
    live = renewed or delta < 0
    check([i for i, f in p.staged if f == ANNOUNCE] == ([2, 4] if renewed else [2]), "unearned renewal")
    check([row for row in request_ids(p) if row[0] < 5] ==
          [(1, XID, True)] + ([(3, XID+256, mode != 3)] if can_request else []), "request eligibility")
    check(address(p) == [0, 0, BOUND, BOUND, BOUND, BOUND if live else 0] and
          p.sessions == [1]*5+[1 if live else 2], "binding at original deadline")
    check(p.releases[-1] == 6 and p.reads[-1] == (len(ASK) if live else 0) and
          ((5, ANSWER, True) in p.attempts) == live, "old-frame ownership or answer")
    if not live:
        discover(p, 5, 2)


if __name__ == "__main__":
    image = LeaseImage(Path(sys.argv[1]))
    if sys.argv[2:] == ["--stream"]:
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
