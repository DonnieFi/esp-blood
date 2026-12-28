"""Lease-scoped application data over the station's synthetic Ethernet port."""
from pathlib import Path
import sys

from frame_rv32 import Image, Turn, check, TOP
from network_dhcp import ACK, OFFER, HOST, LEASE, PEER, udp
from network_wire import OTHER, changed, checksum, ethernet, ipv4
from station_rv32 import MAC, acquire, discover, response, station

SERVER, CLIENT = 41002, 41001


def request(body=b"PING", *, source=PEER, target=LEASE, sport=SERVER, dport=CLIENT):
    packet = ipv4(source, target, 17, 43, udp(source, target, sport, dport, body))
    return ethernet(MAC, HOST, 0x800, packet)


def answer(ident):
    packet = ipv4(LEASE, PEER, 17, ident, udp(LEASE, PEER, CLIENT, SERVER, b"PONG"))
    return ethernet(HOST, MAC, 0x800, packet)


def test(image):
    ask = request()
    check(len(ask) == 46 and checksum(ask[14:34]) == 0 and
          checksum(ask[26:34] + bytes.fromhex("0011000c") + ask[34:]) == 0, "fixture")
    for dirty in (0x33, 0xcc):
        p = station(image, *acquire(), Turn(21, (ask,)), Turn(22), Turn(23, (ask,)), audit=True, dirty=dirty)
        check(p.attempts[3:] == [(3, answer(8), True), (5, answer(11), True)], "response bytes")
        check(len(p.sent[-1]) == 46 and p.reports[-1][:2] == (4, 5), "application totals")
    print("PASS 46-byte UDP replies; deepest observed data access:", TOP-p.low)
    negatives = [request(b""), request(b"PIN"), request(b"PONG"), request(b"PING\0"), request(b"PING"*128),
                 request(b"PING"*128 + b"!"), request(sport=SERVER-1), request(dport=CLIENT+1),
                 request(source=OTHER), request(target=OTHER), changed(ask, 40), ask[:-1]]
    p = station(image, *acquire(), *(Turn(40+i, (frame,)) for i, frame in enumerate(negatives)),
                Turn(60, (ask,)))
    check(p.attempts[3:] == [(15, answer(20), True)] and p.reads >= sum(map(len, negatives)), "negative UDP")
    print("PASS", len(negatives), "silent controls followed by a valid transaction")

    p = station(image, *acquire(), Turn(21, (ask,), accept=0), Turn(22), Turn(23, (ask,)))
    check(p.attempts[3:] == [(3, answer(8), False), (5, answer(11), True)] and
          [r[1] for r in p.reports[-3:]] == [3, 3, 4], "replayed rejected reply")
    p = station(image, Turn(0, (ask,)), *acquire()[1:], Turn(21), Turn(120020, (ask,)),
                Turn(120021, (response(OFFER, 2),)), Turn(120022, (response(ACK, 2),)),
                Turn(120023), Turn(120024, (ask,)))
    discover(p, 4, 2)
    check([(i, f) for i, f, ok in p.attempts if len(f) == 46] == [(8, answer(9))],
          "UDP response outside lease or deferred request")
    p = station(image, *acquire(), Turn(21, (ask,), accept=0), Turn(22, link=0), Turn(23, (ask,)),
                Turn(24, (response(OFFER, 3),)), Turn(25, (response(ACK, 3),)), Turn(26))
    check(p.attempts[3] == (3, answer(8), False) and not any(len(f) == 46 for f in p.sent),
          "old response escaped after reconnect")
    zero = ask[:40] + bytes(2) + ask[42:]
    p = station(image, *acquire(), Turn(22, (zero[:38] + b"\0\7" + zero[40:],)),
                Turn(23, (zero[:38] + b"\0\r" + zero[40:],)), Turn(24, (zero,)))
    check(p.attempts[3:] == [(5, answer(10), True)], "UDP length / optional IPv4 checksum")
    p = station(image, *acquire(), Turn(30, link=0), Turn(31), Turn(32, (response(OFFER, 3),)),
                Turn(33, (response(ACK, 3),)), Turn(34, (ask,)))
    check([(i, f) for i, f, ok in p.attempts if len(f) == 46] == [(7, answer(8))], "post-link UDP")
    print("PASS no deferred traffic, UDP length, optional checksum and fresh post-link reply")


if __name__ == "__main__":
    test(Image(Path(sys.argv[1])))
