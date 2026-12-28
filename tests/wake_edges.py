"""Fresh synchronous turns must preserve renewal and retirement semantics."""
from pathlib import Path
import sys

from airnet_rv32 import ACK, ANSWER, ASK, BOUND, OFFER, Run, Slot, answer, check, lease, request, response
from lease_cases import ack, address, request_ids
from lease_contract import LeaseImage
from station_rv32 import ANNOUNCE, XID, discover
from wake_rv32 import Synchronous, WakeImage


def verify(base, image):
    def replay(turns):
        live = Synchronous(image, turns).run(audit=True).complete()
        old = Run(base, turns).run(audit=True)
        check(live.staged == old.staged and live.attempts == old.attempts and live.reports == old.reports
              and live.sessions == old.sessions and live.receipts == old.receipts
              and live.releases == old.releases and live.ingress == old.ingress, "reference mismatch")
        return live

    xid = XID+256
    p = replay([*lease(), Slot(60019), Slot(60020), Slot(65019), Slot(65020)])
    check(request_ids(p) == [(1, XID, True), (4, xid, True), (6, xid, True)]
          and [p.turns[i].ms for i, _ in p.staged if i >= 3] == [60020, 65020],
          "renewal and retry boundary")

    for seconds in (0, 120):
        p = replay([*lease(), Slot(60020), Slot(61000, ack(xid, seconds)),
                    Slot(61001, ack(xid, seconds)), Slot(120020, ASK), Slot(181000, ASK)])
        if seconds:
            check(address(p) == [0, 0]+[BOUND]*5+[0] and (6, ANSWER) in p.staged
                  and [i for i, f in p.staged if f == ANNOUNCE] == [2, 4]
                  and p.reads[-1] == 0 and p.sessions == [1]*7+[2], "duplicate renewal extended lease")
            discover(p, 7, 2)
        else:
            check(address(p) == [0, 0]+[BOUND]*4+[0, 0] and (6, ANSWER) not in p.staged
                  and p.reads[6] == 0 and p.sessions[6] == 2, "invalid renewal retained address")
            discover(p, 6, 2)

    p = replay([*lease(), Slot(21, request(), flap=1), Slot(22, response(OFFER, 2), 2),
                Slot(23, response(ACK, 2), 2), Slot(24, request(), 2)])
    check(p.sessions == [1]*3+[2]*4 and p.reads[3] == 0 and p.releases[3] == 4
          and p.attempts[-1] == (6, answer(8), True), "re-entry consumed old data")

    p = replay([Slot(0, accept=2), Slot(10, flap=1, complete=5), Slot(1510, complete=1),
                Slot(1520, response(OFFER, 2), 2), Slot(1530, response(ACK, 2), 2)])
    check(p.retained == [1, 1, 0, 0, 0] and p.receipts == [0, 2, 1, 0, 0]
          and p.reports[-1][2] == BOUND, "late completion")
    print("PASS five reference pairs: exact retry, ACK, duplicate, expiry, flap and delayed completion")


if __name__ == "__main__":
    verify(LeaseImage(Path(sys.argv[1])), WakeImage(Path(sys.argv[2])))
