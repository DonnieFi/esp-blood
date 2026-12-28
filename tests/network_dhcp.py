"""A deterministic DHCP peer confined to test bytes; no sockets or interfaces."""
from pathlib import Path
from struct import pack
import sys

from frame_rv32 import Image, Turn, check, probe
from network_wire import ALL, NIC, HOST, PEER, FOREIGN, arp, checksum, ethernet, ipv4

ZERO, BCAST, LEASE = bytes(4), bytes([255])*4, bytes([192, 0, 2, 60])
BOUND = int.from_bytes(LEASE, "big")
XID, COOKIE = 0xb100dc45, bytes.fromhex("63825363")
DISCOVER, OFFER, REQUEST, ACK, NAK = 1, 2, 3, 5, 6


def udp(source, target, sport, dport, payload):
    n = len(payload)+8
    pseudo = pack("!4s4sBBH", source, target, 0, 17, n)
    segment = pack("!HHHH", sport, dport, n, 0) + payload
    word = checksum(pseudo + segment) or 65535
    return segment[:6] + pack("!H", word) + payload


def boot(op, *, xid=XID, mac=NIC, assigned=ZERO, server=ZERO, cookie=COOKIE):
    return pack("!BBBBIHH4s4s4s4s16s64s128s4s",
                op, 1, 6, 0, xid, 0, 0x8000, ZERO, assigned, server, ZERO, mac, b"", b"", cookie)


def opt(key, value):
    return bytes([key, len(value)]) + value


def peer(kind, *, lease=120, assigned=LEASE, **kwargs):
    options = (opt(53, bytes([kind])) + opt(54, PEER) + opt(1, bytes.fromhex("ffffff00")) +
               opt(3, PEER) + opt(51, pack("!I", lease)) + b"\xff")
    return (boot(2, assigned=assigned, server=PEER, **kwargs) + options).ljust(300, b"\0")


def reply(payload):
    ip = ipv4(PEER, BCAST, 17, 123, udp(PEER, BCAST, 67, 68, payload))
    return ethernet(ALL, HOST, 0x0800, ip)


def client(kind, ident):
    # The pinned client's exact wire format, not a general DHCP specification.
    options = opt(53, bytes([kind])) + opt(61, b"\x01" + NIC)
    if kind == REQUEST:
        options += opt(50, LEASE) + opt(54, PEER)
    options += opt(12, b"bloodcraft") + opt(55, bytes([1, 3, 6])) + b"\xff"
    request = (boot(1) + options).ljust(300, b"\0")
    return ethernet(ALL, NIC, 0x0800, ipv4(ZERO, BCAST, 17, ident, udp(ZERO, BCAST, 68, 67, request)))


OFFERED = reply(peer(OFFER))
CONFIRM = reply(peer(ACK))
DENY = reply(peer(NAK, assigned=ZERO))
ANNOUNCE = arp(2, LEASE, NIC, LEASE, ALL, ALL)
ASK = arp(1, PEER, HOST, LEASE, bytes(6), ALL)
ANSWER = arp(2, LEASE, NIC, PEER, HOST, HOST)


def lifecycle(image):
    # Times are absolute. The first ACK at t=20 starts a 120 s lease.
    turns = (Turn(0, (ASK,)), Turn(10, (OFFERED,)), Turn(20, (CONFIRM,)), Turn(21, (ASK,)),
             Turn(60019), Turn(60020), Turn(65019), Turn(65020), Turn(65030, (CONFIRM,)),
             Turn(120020), Turn(125030), Turn(125031, (DENY, ASK)), Turn(125031))
    expected = [(0, client(DISCOVER, 2)), (1, client(REQUEST, 4)), (2, ANNOUNCE), (3, ANSWER),
                (5, client(REQUEST, 9)), (7, client(REQUEST, 11)), (8, ANNOUNCE),
                (10, client(REQUEST, 15)), (12, client(DISCOVER, 18))]
    for fill in (0x17, 0xec):
        p = probe(image, *turns, mode=1, dirty=fill, audit=True)
        check(p.attempts == [(i, frame, True) for i, frame in expected], "DHCP wire sequence")
        check([r[2] for r in p.reports] == [0, 0] + [BOUND]*9 + [0, 0], "address lifecycle")
        check(p.reports[-1] == (7, 9, 0, 0) and not p.queue, "renew/NAK reports")
        for frame in p.sent:
            if frame[12:14] == b"\x08\x00":
                check(len(frame) == 342 and not checksum(frame[14:34]) and
                      not checksum(frame[26:34] + bytes([0, 17]) + frame[38:40] + frame[34:]),
                      "DHCP envelope checksum")
    print("PASS full DHCP bytes, bind, ARP, renewal, retry, re-ACK, NAK and next-poll restart")


def retries(image):
    for link, accept in [(1, 0), (0, 1)]:
        p = probe(image, Turn(0, link=link, accept=accept), Turn(1499), Turn(1500),
                  Turn(1501, (OFFERED,), accept=0), Turn(3000), Turn(3001), Turn(3002, (CONFIRM,), accept=2),
                  Turn(3003, (ASK,)), mode=1)
        retry = [(2, client(DISCOVER, 4), True), (3, client(REQUEST, 6), False),
                 (5, client(REQUEST, 8), True), (6, ANNOUNCE, False), (7, ANSWER, True)]
        dropped = [(0, client(DISCOVER, 2), False)] if link else []
        check(p.attempts == dropped + retry and p.reports[-2:] == [(2, 2, BOUND, 1), (3, 3, BOUND, 1)],
              "carrier, accepted vs rejected, or lease binding")
    print("PASS carrier and ACK failures, DISCOVER/REQUEST 1499 vs 1500 ms, binding despite lost announcement")


def unrelated(image):
    body = peer(OFFER)
    others = (peer(OFFER, xid=XID+1), peer(OFFER, mac=FOREIGN), peer(OFFER, cookie=ZERO),
              peer(OFFER, assigned=ZERO), body[:239], body[:241], body[:242])
    invalid = tuple(map(reply, others))
    p = probe(image, Turn(0), Turn(1, invalid), Turn(2, (OFFERED,)), mode=1)
    check(p.sent == [client(DISCOVER, 2), client(REQUEST, 5+len(others))] and
          p.reports[1] == (len(others), 1, 0, len(others)) and not p.queue, "ignored server replies")
    print("PASS", len(others), "unrelated/incomplete replies before a valid offer")


def unanswered(image):
    """Observed pinned behavior only. Keeping a stale address is not acceptable station policy."""
    for seconds in (60, 120, 121):
        deadline = 20 + seconds*1000
        p = probe(image, Turn(0), Turn(10, (OFFERED,)), Turn(20, (reply(peer(ACK, lease=seconds)),)),
                  Turn(20 + seconds//2*1000), Turn(deadline-1), Turn(deadline, (ASK,)), mode=1)
        check(p.reports[2][2] == BOUND and p.reports[-2][2] == BOUND and not p.queue, "baseline setup")
        print(seconds, "s, address present at expiry:", p.reports[-1][2] == BOUND,
              "answered ARP:", (5, ANSWER, True) in p.attempts)


if __name__ == "__main__":
    image = Image(Path(sys.argv[1]))
    lifecycle(image)
    retries(image)
    unrelated(image)
    unanswered(image)
