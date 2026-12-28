"""Independent byte vectors for the memory-only Ethernet port. No network I/O."""
from ipaddress import IPv4Address
from pathlib import Path
from struct import iter_unpack, pack
import sys

from frame_rv32 import Image, IP, Turn, check, probe

LOCAL, PEER, OTHER = (IPv4Address(f"192.0.2.{n}").packed for n in (10, 1, 2))
NIC, HOST, FOREIGN = (bytes([2, 0, 0, 0, 0, n]) for n in (10, 1, 2))
ALL = bytes([255])*6


def checksum(data):
    """One's complement of network-order words, pad only the sum."""
    total = sum(n for (n,) in iter_unpack("!H", data + bytes(len(data) % 2)))
    while total > 65535:
        total = (total >> 16) + (total & 65535)
    return 65535 - total


def ethernet(target, sender, kind, body):
    return pack("!6s6sH", target, sender, kind) + body


def arp(op, source, sender, target, recipient, dst):
    fields = pack("!HHBBH6s4s6s4s", 1, 0x0800, 6, 4, op, sender, source, recipient, target)
    return ethernet(dst, sender, 0x0806, fields)


def ipv4(source, target, proto, ident, body, flags=0x4000, options=b""):
    check(not len(options) % 4 and len(options) <= 40, "IP option width")
    head = pack("!BBHHHBBH4s4s", 0x45+len(options)//4, 0, 20+len(options)+len(body), ident, flags,
                64, proto, 0, source, target) + options
    return head[:10] + pack("!H", checksum(head)) + head[12:] + body


def echo(data, kind=8, code=0):
    body = pack("!BBHHH", kind, code, 0, 0x6c01, 0x8001) + data
    return body[:2] + pack("!H", checksum(body)) + body[4:]


def ping(data, dst=LOCAL, *, flags=0x4000, options=b"", code=0, kind=8):
    ip = ipv4(PEER, dst, 1, 0x1234, echo(data, kind, code), flags, options)
    return ethernet(NIC, HOST, 0x0800, ip)


def pong(data, ident):
    return ethernet(HOST, NIC, 0x0800, ipv4(LOCAL, PEER, 1, ident, echo(data, 0)))


def changed(frame, offset):
    return frame[:offset] + bytes([frame[offset] ^ 1]) + frame[offset+1:]


def silent(image, frames):
    """Drain all frames. Do not count silence caused by an unconsumed queue."""
    counts = [min(len(frames)-i, 32) for i in range(0, len(frames), 32)]
    turns = [Turn(101, tuple(frames))] + [Turn(101+i) for i in range(1, len(counts))]
    p = probe(image, *turns)
    check(not p.attempts and not p.queue and not p.drops and p.reads == sum(map(len, frames)),
          "unexpected TX or unconsumed bytes")
    check(p.reports == [(min(i*32, len(frames)), 0, IP, n) for i, n in enumerate(counts, 1)], "silent counts")


def run(image):
    check(checksum(bytes.fromhex("0001f203f4f5f6f7")) == 0x220d, "RFC 1071")
    check(checksum(bytes.fromhex("450000730000400040110000c0a80001c0a800c7")) == 0xb861, "IPv4 vector")
    ask = arp(1, PEER, HOST, LOCAL, bytes(6), ALL)
    answer = arp(2, LOCAL, NIC, PEER, HOST, HOST)
    check(len(answer) == 42 and answer == bytes.fromhex(
        "020000000001 02000000000a 0806 0001 0800 06 04 0002 "
        "02000000000a c000020a 020000000001 c0000201"), "ARP vector")
    data = [b"", b"\xff", b"Light", b"\x00\x80"*32, bytes(range(256))*5 + bytes(range(192))]
    requests = [ping(d) for d in data]
    requests[2] = ping(data[2], options=b"\x01\x01\x00\x00") + b"trailing"
    replies = [pong(d, i) for i, d in enumerate(data, 2)]
    for fill in (0x00, 0xdf):
        p = probe(image, Turn(41, (ask, *requests)), dirty=fill, audit=True)
        check(p.sent == [answer, *replies] and not p.queue and p.reports == [(6, 6, IP, 6)], "ARP/ICMP bytes")
        for frame in p.sent[1:]:
            check(checksum(frame[14:34]) == checksum(frame[34:]) == 0, "reply checksums")
    check(len(p.sent[-1]) == 1514, "full Ethernet reply without FCS")

    p = probe(image, Turn(0, (ask, ask), accept=2), Turn(1, (ask,)))
    check(p.attempts == [(0, answer, False)]*2 + [(1, answer, True)] and
          p.reports == [(2, 0, IP, 2), (3, 1, IP, 1)], "rejected TX changed RX")
    p = probe(image, Turn(0, (1537, ask)), Turn(1, link=0), Turn(2))
    check(p.drops == [(0, 1537)] and p.attempts == [(2, answer, True)] and p.reads == len(ask),
          "blocked turn lost or duplicated a valid frame")

    short = ping(b"odd")
    trunc = [s[:n] for s in (ask, short) for n in range(1, len(s))]
    for valid, reply in [(ask, answer), (short, pong(b"odd", 2))]:
        p = probe(image, Turn(7, (valid, valid[:-1], valid[:13])))
        check(p.sent == [reply] and p.reports == [(3, 1, IP, 3)], "stale bytes past new length")
    # Independently valid header checksum, but an impossible IPv4 length or IHL.
    def wrong_header(ihl, total):
        raw = bytearray(short)
        raw[14] = 0x40 | ihl
        raw[16:18] = pack("!H", total)
        raw[24:26] = bytes(2)
        raw[24:26] = pack("!H", checksum(raw[14:34]))
        check(checksum(raw[14:34]) == 0, "bad negative fixture")
        return bytes(raw)

    bad = [
        wrong_header(4, 31), wrong_header(5, 19), wrong_header(5, 32),
        FOREIGN + ask[6:], changed(ask, 12), changed(ask, 15), changed(ask, 17),
        changed(ask, 18), changed(ask, 19), changed(ask, 21), changed(ask, 39),
        arp(1, PEER, bytes(6), LOCAL, bytes(6), ALL), arp(1, PEER, ALL, LOCAL, bytes(6), ALL),
        arp(2, PEER, HOST, LOCAL, NIC, NIC), FOREIGN + short[6:], ping(b"x", OTHER),
        changed(short, 14), changed(short, 24), changed(short, 36), changed(short, len(short)-1),
        ping(b"odd", code=1), ping(b"odd", kind=0), ping(b"odd", flags=0x2000),
        ping(b"odd", flags=1), ping(bytes(1473)),
    ]
    silent(image, trunc + bad)
    print("PASS exact ARP, 5 echoes including options/padding/MTU, rejected TX, drop and link recovery;")
    print(len(trunc), "nonempty strict prefixes and", len(bad), "negative controls consumed without TX")


if __name__ == "__main__":
    run(Image(Path(sys.argv[1])))
