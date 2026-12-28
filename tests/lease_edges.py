"""Independent server-selection, held submission and expiry-edge fixtures."""
from pathlib import Path
import sys

from airnet_rv32 import Run, Slot, check, lease
from lease_cases import ack, address, request_ids
from lease_contract import LeaseImage
from network_dhcp import ACK, BCAST, BOUND, HOST, LEASE, NAK, OFFER, PEER, ZERO, boot, opt, udp
from network_wire import ALL, ethernet, ipv4
from station_rv32 import ANNOUNCE, ANSWER, ASK, MAC, XID, discover

SECOND = bytes([192, 0, 2, 2])


def packet(kind, xid, *, sender=PEER, ident=PEER, addr=LEASE, port=67, lifetime=120):
    options = opt(53, bytes([kind]))
    if ident is not None:
        options += opt(54, ident)
    if lifetime is not None:
        options += opt(51, lifetime.to_bytes(4, "big"))
    body = boot(2, assigned=addr, server=sender, mac=MAC, xid=xid) + options + b"\xff"
    segment = udp(sender, BCAST, port, 68, body.ljust(300, b"\0"))
    return ethernet(ALL, HOST, 0x800, ipv4(sender, BCAST, 17, 43, segment))


def servers(image):
    for renewal in (False, True):
        first = [*lease(), Slot(60020)] if renewal else lease()[:2]
        target = XID+256 if renewal else XID
        alternative = {"sender": SECOND, "ident": SECOND}
        other = [packet(OFFER, target, **alternative), packet(ACK, target, **alternative),
                 packet(NAK, target, addr=ZERO, lifetime=None, **alternative),
                 packet(ACK, target, sender=SECOND), packet(ACK, target, ident=SECOND),
                 packet(ACK, target, port=68), packet(ACK, target, ident=None),
                 packet(ACK, target, addr=SECOND), packet(NAK, target, addr=LEASE, lifetime=None)]
        p = Run(image, [*first, *(Slot(60021+i, data) for i, data in enumerate(other)),
                        Slot(60040, packet(ACK, target)), Slot(60041, ASK)]).run()
        check(all(p.sessions[i] == 1 and p.reports[i][3] == 1 and
                  p.reports[i][2] == (BOUND if renewal else 0) for i in range(len(first), len(first)+len(other))),
              "unselected reply bound, retired or bypassed a poll")
        check([i for i, f in p.staged if f == ANNOUNCE] == ([2] if renewal else [])+[len(first)+len(other)]
              and p.staged[-1][1] == ANSWER, "announcement changed or valid reply ignored")
        p = Run(image, [*first, Slot(60021, packet(NAK, target, addr=ZERO, lifetime=None)), Slot(60022)]).run()
        check(address(p)[-2:] == [0, 0] and p.sessions[-2:] == [1, 2], "matching denial without duration")
        discover(p, len(first)+1, 2)

    for addr, server in ((bytes([224, 0, 0, 5]), PEER), (LEASE, bytes([224, 1, 2, 3])), (ZERO, PEER)):
        p = Run(image, [Slot(0), Slot(1, packet(OFFER, XID, addr=addr, sender=server, ident=server)),
                        Slot(2, packet(OFFER, XID)), Slot(3, packet(ACK, XID))]).run()
        check(request_ids(p) == [(2, XID, True)] and address(p) == [0, 0, 0, BOUND], "unusable offer")
    print("PASS different server, source, port, address, missing options, selected NAK and invalid offers")


def held(image):
    p = Run(image, [Slot(0), Slot(1, packet(OFFER, XID), accept=2), Slot(2, packet(ACK, XID)),
                    Slot(3, ASK, complete=1), Slot(4, ASK, complete=2)]).run()
    check(address(p) == [0, 0, BOUND, BOUND, BOUND] and p.retained == [0, 2, 2, 2, 0] and
          p.receipts == [0, 0, 0, 2, 1] and p.attempts[2:] == [(2, ANNOUNCE, False),
          (3, ANSWER, False), (4, ANSWER, True)], "held request is accepted, busy slot is not")
    check(p.reports[-1][:2] == (4, 3), "staging count")
    print("PASS held REQUEST authorizes binding, but busy responses never count as staged")


def deadlines(image):
    for seconds in (119, 120, 121):
        half = 20 + seconds//2*1000
        p = Run(image, [*lease(seconds), Slot(half-1, ack(XID)), Slot(half, ack(XID+256)),
                        Slot(half+1, ack(XID+256))]).run()
        expected = [(1, XID, True)] + ([(4, XID+256, True)] if seconds >= 120 else [])
        check(request_ids(p) == expected and [i for i, f in p.staged if f == ANNOUNCE] ==
              ([2, 5] if seconds >= 120 else [2]), "renewal threshold, rounding or unsolicited extension")

    for delta in (-1, 0, 1):
        p = Run(image, [*lease(), Slot(60020), Slot(120020+delta, ack(XID+256)), Slot(120022, ASK)]).run()
        if delta < 0:
            check(address(p)[-2:] == [BOUND, BOUND] and p.staged[-1] == (5, ANSWER)
                  and p.reads[-2:] == [342, 42], "valid last-millisecond reply")
        else:
            check(address(p)[-2:] == [0, 0] and p.reads[-2:] == [0, 0] and
                  p.releases[-2:] == [5, 6], "expired generation reached stack")
            discover(p, 4, 2)
    print("PASS 119/120/121 second thresholds and delayed renewal at deadline minus/at/plus 1 ms")


if __name__ == "__main__":
    candidate = LeaseImage(Path(sys.argv[1]))
    servers(candidate)
    held(candidate)
    deadlines(candidate)
