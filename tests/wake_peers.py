"""Two emulated ROM resets and two Blood endpoints. No input packet generator."""
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
import sys
from threading import Barrier, BrokenBarrierError

from airnet_peers import Endpoint, pair
from airnet_rv32 import Slot, check
from lease_contract import LeaseImage
from lease_peers import expected
from network_dhcp import ACK, DISCOVER, OFFER, REQUEST
from network_wire import ALL, OTHER, arp
from rom_wake import Cold
from station_peers import frame
from station_rv32 import MAC
from wake_reset import WAKE
from wake_rv32 import Synchronous, WakeImage


class Peer(Synchronous, Endpoint):
    """Input comes solely from Endpoint's previous-turn peer queue."""


def exchange(rom, image, times, fill, lose_client, lose_server):
    def peer(mode, loss):
        return Peer(image, [Slot(t, accept=int(i not in loss)) for i, t in enumerate(times)], mode)

    server, client = peer(0, lose_server), peer(1, lose_client)
    server.peer, client.peer = client, server
    server.barrier = client.barrier = Barrier(2, timeout=8)

    def drive(end, dirty):
        try:
            Cold(rom, end, WAKE, dirty).observe().complete()
        except BaseException:
            end.barrier.abort()
            raise

    with ThreadPoolExecutor(max_workers=2) as pool:
        jobs = [pool.submit(drive, end, ram) for end, ram in ((server, fill), (client, fill ^ 255))]
    failures = [job.exception() for job in jobs if job.exception() is not None]
    if failures:
        raise next((e for e in failures if not isinstance(e, BrokenBarrierError)), failures[0])
    for end in (server, client):
        check(end.ingress == [(i+1, packet) for i, packet in end.peer.staged], "wire bytes or order")
        check(not any(end.retained) and not end.down_attempts and end.sessions == [1]*len(times),
              "unexpected ownership, carrier or restart")
    return server, client


ANNOUNCE = arp(2, OTHER, MAC, OTHER, ALL, ALL)
INITIAL = [(0, frame(DISCOVER, 2)), (1, frame(OFFER, 2)), (2, frame(REQUEST, 5)),
           (3, frame(ACK, 3)), (4, ANNOUNCE)]


def trials():
    # Expected bytes are built separately and never supplied to the receivers.
    boot = (0, 10, 20, 30, 40, 1499, 1500, 1510, 1520, 1530, 1540, 1550, 1560)
    for loss in (None, 0, 1, 2, 3, 4, "all"):
        if loss == "all":
            yield boot, range(len(boot)), (), [(0, frame(DISCOVER, 2)), (6, frame(DISCOVER, 8))], len(boot)
            continue
        wire = INITIAL.copy()
        if loss in (0, 1, 2, 3):
            wire = wire[:loss+1]
            if loss < 2:
                wire += [(6, frame(DISCOVER, 8)), (7, frame(OFFER, 2+loss))]
            wire += [(8, frame(REQUEST, 11)), (9, frame(ACK, 3+loss%2)), (10, ANNOUNCE)]
        yield (boot, (loss,) if loss in (0, 2, 4) else (), (loss,) if loss in (1, 3) else (),
               wire, 4 if loss in (None, 4) else 10)

    first = (0, 10, 20, 30, 40, 50, 1800039, 1800040, 1800050, 1800060, 1800070)
    for loss in (None, 7, 8, "twice"):
        times = first + ((3600040, 3600060, 3600070, 3600080, 3600090) if loss == "twice"
                         else (1805039, 1805040, 1805050, 1805060, 1805070))
        wire = INITIAL + [(7, expected(REQUEST, 11, 1))]
        if loss != 7:
            wire.append((8, expected(ACK, 4, 1)))
        if loss in (7, 8):
            wire += [(12, expected(REQUEST, 16, 1)), (13, expected(ACK, 4 if loss == 7 else 5, 1)),
                     (14, ANNOUNCE)]
        else:
            wire.append((9, ANNOUNCE))
        if loss == "twice":
            wire += [(12, expected(REQUEST, 17, 2)), (13, expected(ACK, 5, 2)), (14, ANNOUNCE)]
        yield times, (7,) if loss == 7 else (), (8,) if loss == 8 else (), wire, 4


def verify(rom, base, image):
    runs = frames = size = turns = 0
    for fill in (0, 0xa5):
        for times, closs, sloss, wire, bound in trials():
            before = pair(base, times, fill, closs, sloss)
            server, client = exchange(rom, image, times, fill, closs, sloss)
            check(sorted(server.attempts+client.attempts) ==
                  [(i, data, i not in closs and i not in sloss) for i, data in wire],
                  "packet or outcome does not match expected trace")
            check([r[2] for r in client.reports] == [0]*bound+[int.from_bytes(OTHER)]*(len(times)-bound),
                  "binding lifetime")
            for new, old in zip((server, client), before):
                for name in ("attempts", "staged", "reports", "receipts", "calls", "releases", "sessions",
                             "retained", "ingress", "reads", "clocks", "polls"):
                    check(getattr(new, name) == getattr(old, name), "reference difference: " + name)
                frames += len(new.ingress)
                size += sum(new.reads)
                turns += len(new.opens)
            runs += 1
        print(f"fill {fill:#x}: five initial refusals, no delivery, two renewal losses and repeat", flush=True)
    check((runs, frames, size, turns) == (22, 134, 37428, 620), "incomplete coverage")
    print(runs, "pairs from ROM,", frames, "delivered frames,", size, "bytes,", turns, "OPENs")


if __name__ == "__main__":
    verify(Path(sys.argv[1]), LeaseImage(Path(sys.argv[2])), WakeImage(Path(sys.argv[3])))
