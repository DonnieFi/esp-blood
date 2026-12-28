"""Two peer CPUs, no scripted replies. Verify all renewal attempts independently."""
from pathlib import Path
from struct import unpack
import sys

from airnet_peers import exchange, pair
from frame_rv32 import Image, check
from lease_contract import LeaseImage
from network_dhcp import ACK, DISCOVER, OFFER, REQUEST, udp
from network_wire import ALL, OTHER, arp
from station_peers import frame
from station_rv32 import MAC, XID


def expected(kind, ident, transaction):
    # The pinned peer uses the same selecting-style wire layout on renewal.
    # Construct the expected UDP datagram; never supply it to either peer.
    template = frame(kind, ident)
    sport, dport = unpack("!HH", template[34:38])
    body = template[42:46] + (XID+transaction*256).to_bytes(4, "big") + template[50:]
    return template[:34] + udp(template[26:30], template[30:34], sport, dport, body)


def renew(image):
    first = (0, 10, 20, 30, 40, 50, 1800039, 1800040, 1800050, 1800060, 1800070)
    retry = first + (1805039, 1805040, 1805050, 1805060, 1805070)
    twice = first + (3600040, 3600060, 3600070, 3600080, 3600090)
    arp_frame = arp(2, OTHER, MAC, OTHER, ALL, ALL)
    initial = [(0, frame(DISCOVER, 2)), (1, frame(OFFER, 2)), (2, frame(REQUEST, 5)),
               (3, frame(ACK, 3)), (4, arp_frame)]
    runs = delivered = count = 0
    for fill in (0x00, 0xa5):
        for loss in (None, 7, 8, "twice"):
            times = twice if loss == "twice" else retry
            server, client = pair(image, times, fill, (7,) if loss == 7 else (), (8,) if loss == 8 else ())
            wire = initial + [(7, expected(REQUEST, 11, 1))]
            if loss != 7:
                wire.append((8, expected(ACK, 4, 1)))
            if loss in (7, 8):
                wire.extend([(12, expected(REQUEST, 16, 1)), (13, expected(ACK, 4 if loss == 7 else 5, 1)),
                             (14, arp_frame)])
            else:
                wire.append((9, arp_frame))
            if loss == "twice":
                wire.extend([(12, expected(REQUEST, 17, 2)), (13, expected(ACK, 5, 2)), (14, arp_frame)])
            check(sorted(server.attempts + client.attempts) ==
                  [(i, payload, i != loss) for i, payload in wire], "unexpected renewal bytes or time")
            check([r[2] for r in client.reports] == [0]*4 + [int.from_bytes(OTHER)]*(len(times)-4),
                  "binding gap or missed renewal")
            runs += 1
            for end in (server, client):
                count += len(end.ingress)
                delivered += sum(end.reads)
    print("PASS", runs, "two-CPU renewal trials,", count, "delivered frames,", delivered,
          "bytes: nominal, each local refusal, second transaction and old-deadline crossing")


if __name__ == "__main__":
    candidate = LeaseImage(Path(sys.argv[1]))
    exchange(candidate, Image(Path(sys.argv[2])), Image(Path(sys.argv[3])))
    renew(candidate)
