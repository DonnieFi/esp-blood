"""Normal exchange, delayed inputs, selection and retry oracles on two distinct RV32 ELFs."""
from dataclasses import replace
from pathlib import Path
import sys

from airnet_rv32 import ACK, ANSWER, ASK, BOUND, OFFER, Run, Slot, StackImage, check, lease, response
from lease_contract import LeaseImage
from network_dhcp import LEASE, NAK, PEER, REQUEST, ZERO, boot, opt, peer, reply
from station_rv32 import ANNOUNCE, MAC, XID, discover


def ack(xid, seconds=120):
    return reply(peer(ACK, lease=seconds, xid=xid, mac=MAC))


def nak(xid):
    return reply(peer(NAK, xid=xid, mac=MAC, assigned=ZERO))


def address(p):
    return [r[2] for r in p.reports]


def request_ids(p):
    return [(i, int.from_bytes(f[46:50], "big"), ok) for i, f, ok in p.attempts
            if len(f) == 342 and f[282:285] == bytes([53, 1, REQUEST])]


def changes(control, candidate):
    base = lease()
    other = bytes([192, 0, 2, 44])
    cases = [
        (lease(0), 0),
        ([*lease(1), Slot(1000, ack(XID, 1)), Slot(1020, ASK)], BOUND),
        ([base[0], replace(base[1], accept=0), base[2]], BOUND),
        ([replace(base[0], accept=0), *base[1:]], BOUND),
        ([base[0], base[2]], 0),
        ([*base[:2], Slot(20, response(ACK, address=other))], int.from_bytes(other, "big")),
        ([replace(base[1], ms=0), base[2]], BOUND),
        ([*base, Slot(100, nak(XID)), Slot(120, ASK)], 0),
    ]
    for index, (turns, prior) in enumerate(cases):
        old, new = (Run(image, turns).run() for image in (control, candidate))
        check(address(old)[-1] == prior and address(new)[-1] == (BOUND if index == 7 else 0),
              "unexpected final binding")
        delivered = [(i, t.packet) for i, t in enumerate(turns) if t.packet]
        check(old.releases == new.releases == [i+1 if t.packet else 0 for i, t in enumerate(turns)],
              "release trace")
        if index in (1, 7):
            # Exactly one CPU retains the lease. The final generation-one
            # ARP must be released unread on the side that started over.
            kept, retired = (old, new) if index == 1 else (new, old)
            check(kept.sessions == [1]*5 and retired.sessions == [1]*4+[2] and
                  kept.ingress == delivered and retired.ingress == delivered[:-1] and
                  kept.reads[-1] == len(ASK) and retired.reads[-1] == 0, "last ARP session")
            check(kept.ingress[:-1] == retired.ingress, "different DHCP stimulus")
        else:
            check(old.ingress == new.ingress == delivered, "different stimulus")
        if index in (0, 4):
            check(old.staged[-1][1] == ANNOUNCE and not any(len(f) == 42 for _, f, _ in new.attempts),
                  "zero or unoffered lease announced")
        elif index == 1:
            check(old.attempts[-1] == (4, ANSWER, True) and (3, ANNOUNCE) in old.staged and
                  len(new.staged) == 4 and new.staged[2] == (2, ANNOUNCE), "duplicate changed lifetime")
            discover(new, 4, 2)
        elif index == 7:
            check(old.sessions[-1] == 2 and new.sessions[-1] == 1 and new.staged[-1] == (4, ANSWER),
                  "unsolicited denial")
        else:
            check(not any(len(f) == 42 for _, f, _ in new.attempts) and not any(address(new)),
                  "invalid binding or premature announcement")
    print("PASS 8 reference vs candidate observations; identical DHCP input, exact epoch-dependent ARP")


def acquisition(image):
    start, offer, confirm = lease()
    # Early replies cannot react to this very poll's submission; equal
    # millisecond timestamps on two distinct polls, however, are legal.
    p = Run(image, [replace(offer, ms=0), replace(offer, ms=0), replace(confirm, ms=0)]).run()
    check(address(p) == [0, 0, BOUND] and request_ids(p) == [(1, XID, True)], "poll vs time ordering")
    p = Run(image, [replace(start, accept=0), offer, Slot(1500, response(OFFER)),
                    Slot(1501, response(OFFER)), Slot(1502, ack(XID))]).run()
    check(address(p) == [0]*4+[BOUND] and request_ids(p) == [(3, XID, True)], "rejected discovery")
    p = Run(image, [start, replace(offer, accept=0), confirm, Slot(1509), Slot(1510, ack(XID)),
                    Slot(1511, ack(XID))]).run()
    check(address(p) == [0]*5+[BOUND] and request_ids(p) == [(1, XID, False), (4, XID, True)],
          "rejected request, first accepted retry")
    p = Run(image, [start, offer, Slot(1510, ack(XID), accept=0), Slot(1511, ASK)]).run()
    check(address(p) == [0, 0, BOUND, BOUND] and request_ids(p) == [(1, XID, True), (2, XID, False)]
          and p.attempts[-1] == (3, ANSWER, True), "earlier acceptance lost on failed retry")
    # Held acceptance counts as a submission; a busy slot does not.
    p = Run(image, [replace(start, accept=2), offer, replace(confirm, complete=1),
                    Slot(1510), Slot(1511, ack(XID))]).run()
    check(request_ids(p) == [(1, XID, False), (3, XID, True)] and address(p) == [0]*4+[BOUND],
          "busy slot permitted a reply")
    p = Run(image, [start, offer, Slot(20, nak(XID)), Slot(21)]).run()
    check(not any(address(p)) and p.sessions == [1]*3 + [2], "request NAK")
    discover(p, 3, 2)
    print("PASS accepted, busy and rejected acquisition, retry carryover, same-ms polls, matching denial")


def renewal(image):
    renew = XID+256
    p = Run(image, [*lease(), Slot(60019), Slot(60020, ack(renew)), Slot(60021, ack(XID)),
                    Slot(65019), Slot(65020, accept=0), Slot(65021, ack(renew, 240)),
                    Slot(65022, ack(renew, 240)), Slot(120020, ASK),
                    Slot(185020), Slot(185021), Slot(185022, nak(renew+256)), Slot(185023)]).run()
    check(request_ids(p) == [(1, XID, True), (4, renew, True), (7, renew, False), (12, renew+256, True)],
          "renewal at half-life, stable retries, new ID after ACK")
    check([i for i, f in p.staged if f == ANNOUNCE] == [2, 8] and p.staged[-3] == (10, ANSWER)
          and address(p) == [0]*2+[BOUND]*11+[0, 0], "premature, stale or duplicate ACK")
    discover(p, 14, 2)
    p = Run(image, [*lease(), Slot(60020, accept=0), Slot(60021, ack(renew)), Slot(65019),
                    Slot(65020, ack(renew)), Slot(65021, ack(renew)), Slot(120020, ASK)]).run()
    check(request_ids(p) == [(1, XID, True), (3, renew, False), (6, renew, True)]
          and [i for i, f in p.staged if f == ANNOUNCE] == [2, 7]
          and p.staged[-1] == (8, ANSWER), "renewal without an earlier submission")
    p = Run(image, [*lease(), Slot(60020), Slot(60021, ack(renew, 0)), Slot(120019, ASK),
                    Slot(120020, ack(renew), 2)]).run()
    check(address(p)[-3:] == [BOUND, BOUND, 0] and [i for i, f in p.staged if f == ANNOUNCE] == [2],
          "invalid renewal extended a lease")
    discover(p, 6, 2)
    print("PASS consecutive renewal IDs, original/retry outcomes, exact deadlines and renewal denial")


def selection(image):
    different = bytes([192, 0, 2, 2])
    # Retain the pending transaction after ignoring a different server
    # identifier, missing duration, duplicates, or another offered address.
    # Construct only the four options this fixture needs, with an END marker.
    data = (boot(2, assigned=LEASE, server=PEER, mac=MAC, xid=XID)
            + opt(53, bytes([ACK])) + opt(54, PEER) + opt(3, PEER)
            + opt(51, (120).to_bytes(4, "big")) + b"\xff")
    check(data[243:249] == bytes([54, 4])+PEER and data[255:257] == bytes([51, 4]), "fixture")
    valid = data[:261]
    extras = (data[240:243], data[243:249], data[255:261])
    ignored = [reply(data[:245]+different+data[249:]), reply(data[:255]+b"\xff"),
               response(ACK, address=different), response(ACK, address=ZERO), ack(XID, 0),
               ack(XID+1), reply(valid), reply(valid+b"\x33\x04\x00"),
               *(reply(valid+x+b"\xff") for x in extras)]
    turns = [*lease()[:2], *(Slot(20+i, packet) for i, packet in enumerate(ignored)),
             Slot(40, ack(XID)), Slot(41, ASK)]
    p = Run(image, turns).run()
    check(len(p.ingress) == len(turns)-1 and not any(address(p)[:-2])
          and address(p)[-2:] == [BOUND, BOUND] and p.staged[2:] == [(len(turns)-2, ANNOUNCE),
          (len(turns)-1, ANSWER)], "selection or option controls")
    print("PASS", len(ignored), "ignored replies followed by a valid ACK and exact ARP reply")


if __name__ == "__main__":
    control, candidate = StackImage(Path(sys.argv[1])), LeaseImage(Path(sys.argv[2]))
    changes(control, candidate)
    acquisition(candidate)
    renewal(candidate)
    selection(candidate)
