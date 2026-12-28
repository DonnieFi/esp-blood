"""Two independent RV32 cores. The fixture forwards bytes; neither peer is scripted."""
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from pathlib import Path
from struct import pack
import sys
from threading import Barrier, BrokenBarrierError

from frame_rv32 import Image, Port, Turn, check
from network_dhcp import ACK, ALL, BCAST, DISCOVER, OFFER, REQUEST, ZERO, boot, opt, udp
from network_wire import NIC, LOCAL, OTHER, arp, ethernet, ipv4
from station_rv32 import Station, MAC, XID


class Linked:
    def read(self, m, offset, width, data):
        if offset == 8:  # the peer has finished the preceding poll
            self.barrier.wait()
            i = self.index
            frames = tuple(frame for slot, frame, ok in self.peer.attempts if slot == i-1 and ok)
            check(len(frames) <= 1 and not self.queue, "more than one frame per turn")
            self.turns[i] = replace(self.turns[i], rx=frames)
        return super().read(m, offset, width, data)


class Client(Linked, Station):
    pass


class Server(Linked, Port):
    pass


def pair(server_elf, station_elf, times, *, fill=0xa5, lose_client=(), lose_server=()):
    def turns(loss):
        return [Turn(t, accept=int(i not in loss)) for i, t in enumerate(times)]

    client = Client(station_elf, turns(lose_client))
    server = Server(server_elf, 0, turns(lose_server))
    client.peer, server.peer = server, client
    client.barrier = server.barrier = Barrier(2, timeout=3)
    def drive(peer, dirty):
        try:
            peer.run(dirty, False)
        except BaseException:
            peer.barrier.abort()
            raise

    with ThreadPoolExecutor(max_workers=2) as pool:
        runs = [pool.submit(drive, peer, dirty) for peer, dirty in ((server, fill), (client, fill ^ 255))]
    # Surface the original CPU/port failure, not its peer's aborted wait.
    failures = [r.exception() for r in runs if r.exception() is not None]
    if failures:
        raise next((e for e in failures if not isinstance(e, BrokenBarrierError)), failures[0])
    for peer in (server, client):
        check(not peer.queue and not peer.drops and not peer.turns[0].rx, "leftover input")
        delivered = [(i, f) for i, t in enumerate(peer.turns) for f in t.rx]
        emitted = [(i+1, f) for i, f, ok in peer.peer.attempts if ok]
        check(delivered == emitted and peer.reads == sum(len(f) for _, f in emitted), "delivery")
    return server, client


def frame(kind, ident):
    """Expected only. This routine is never in the delivery path."""
    options = opt(53, bytes([kind]))
    if kind in (DISCOVER, REQUEST):
        header = boot(1, xid=XID, mac=MAC)
        sender, source, port = MAC, ZERO, 68
        options += opt(61, b"\1"+MAC)
        if kind == REQUEST:
            options += opt(50, OTHER) + opt(54, LOCAL)
        options += opt(12, b"bloodcraft") + opt(55, bytes([1, 3, 6]))
    else:
        header = boot(2, xid=XID, mac=MAC, assigned=OTHER, server=LOCAL)
        sender, source, port = NIC, LOCAL, 67
        options += opt(54, LOCAL) + opt(51, pack("!I", 3600)) + opt(1, bytes.fromhex("ffffff00"))
        options += opt(3, LOCAL) + opt(6, LOCAL)
    message = (header + options + b"\xff").ljust(300, b"\0")
    datagram = udp(source, BCAST, port, 67 if port == 68 else 68, message)
    return ethernet(ALL, sender, 0x0800, ipv4(source, BCAST, 17, ident, datagram))


def exchange(server, client):
    times = (0, 10, 20, 30, 40, 1499, 1500, 1510, 1520, 1530, 1540, 1550, 1560)
    announce = arp(2, OTHER, MAC, OTHER, ALL, ALL)
    nominal = [(0, frame(DISCOVER, 2)), (1, frame(OFFER, 2)), (2, frame(REQUEST, 5)), (3, frame(ACK, 3))]
    for fill in (0x00, 0xa5):
        for loss in (None, 0, 1, 2, 3, 4):
            s, c = pair(server, client, times, fill=fill,
                        lose_client=(loss,) if loss in (0, 2, 4) else (),
                        lose_server=(loss,) if loss in (1, 3) else ())
            if loss in (None, 4):
                expected = nominal + [(4, announce)]
                bound = 4
            else:
                expected = nominal[:loss+1]
                if loss in (0, 1):
                    expected += [(6, frame(DISCOVER, 8)), (7, frame(OFFER, 2+loss))]
                expected += [(8, frame(REQUEST, 11)), (9, frame(ACK, 3+loss%2)), (10, announce)]
                bound = 10
            check(c.attempts == [(i, f, i != loss) for i, f in expected if i % 2 == 0], "client traffic")
            check(s.attempts == [(i, f, i != loss) for i, f in expected if i % 2], "server traffic")
            check([r[2] for r in c.reports] == [0]*bound + [int.from_bytes(OTHER)]*(len(times)-bound),
                  "assigned before ACK or not bound")
            check(all(r[2] == int.from_bytes(LOCAL) for r in s.reports) and c.sessions == [1]*len(times),
                  "server changed address or client restarted")
    print("PASS twelve reset-to-park pairs: five exact frames; each rejected in turn, on two fills")
    s, c = pair(server, client, times, lose_client=range(len(times)))
    check(not s.attempts and not s.reads and not c.reads and not any(r[2] for r in c.reports) and
          c.attempts == [(0, frame(DISCOVER, 2), False), (6, frame(DISCOVER, 8), False)], "no delivery")
    print("PASS no-delivery control: no replies, no lease")


if __name__ == "__main__":
    exchange(Image(Path(sys.argv[1])), Image(Path(sys.argv[2])))
