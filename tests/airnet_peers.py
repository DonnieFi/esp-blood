"""Two reset-to-park CPUs. Only published SRAM copies reach the other peer."""
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from pathlib import Path
import sys
from threading import Barrier, BrokenBarrierError

from airnet_rv32 import Run, Slot, StackImage, check
from frame_rv32 import Image
from network_dhcp import ACK, ALL, DISCOVER, OFFER, REQUEST
from network_wire import OTHER, arp
from station_peers import MAC, frame, pair as reference


class Endpoint(Run):
    def input(self, index):
        self.barrier.wait()
        available = [packet for previous, packet in self.peer.staged if previous == index-1]
        check(len(available) <= 1, "the fixture needs an explicit burst queue")
        slot = super().input(index)
        check(not slot.packet, "injected traffic")
        return replace(slot, packet=available[0]) if available else slot


def pair(image, times, fill, lose_client, lose_server):
    def endpoint(mode, loss):
        return Endpoint(image, [Slot(t, accept=int(i not in loss)) for i, t in enumerate(times)], mode)

    server, client = endpoint(0, lose_server), endpoint(1, lose_client)
    server.peer, client.peer = client, server
    server.barrier = client.barrier = Barrier(2, timeout=4)

    def drive(peer, dirty):
        try:
            peer.run(dirty)
        except BaseException:
            peer.barrier.abort()
            raise

    with ThreadPoolExecutor(max_workers=2) as pool:
        jobs = [pool.submit(drive, end, ram) for end, ram in ((server, fill), (client, fill ^ 255))]
    failures = [job.exception() for job in jobs if job.exception() is not None]
    if failures:
        raise next((e for e in failures if not isinstance(e, BrokenBarrierError)), failures[0])
    for end in (server, client):
        sizes = [0]*len(times)
        for i, packet in end.peer.staged:
            check(i+1 < len(times) and sizes[i+1] == 0, "undelivered output")
            sizes[i+1] = len(packet)
        check(end.ingress == [(i+1, packet) for i, packet in end.peer.staged], "ingress content or order")
        check(end.reads == sizes and not any(end.retained) and end.sessions == [1]*len(times),
              "missing delivery, late completion or session reset")
    return server, client


def exchange(image, server, client):
    times = (0, 10, 20, 30, 40, 1499, 1500, 1510, 1520, 1530, 1540, 1550, 1560)
    expected = [(0, frame(DISCOVER, 2)), (1, frame(OFFER, 2)), (2, frame(REQUEST, 5)),
                (3, frame(ACK, 3)), (4, arp(2, OTHER, MAC, OTHER, ALL, ALL))]
    trials = frames = transmitted = 0
    for loss in (None, 0, 1, 2, 3, 4, "all"):
        closs = range(len(times)) if loss == "all" else ((loss,) if loss in (0, 2, 4) else ())
        sloss = (loss,) if loss in (1, 3) else ()
        before = reference(server, client, times, lose_client=closs, lose_server=sloss)
        for fill in (0, 0xa5):
            s, c = pair(image, times, fill, closs, sloss)
            for new, old in zip((s, c), before):
                check(new.attempts == old.attempts and new.reports == old.reports
                      and new.staged == [(i, f) for i, f, ok in old.attempts if ok],
                      "new port and independent reference disagree")
                frames += len(new.staged)
                transmitted += sum(new.reads)
            if loss is None:
                check(sorted(c.staged+s.staged) == expected, "nominal wire bytes")
            if loss == "all":
                check(not s.staged and not c.staged and not any(r[2] for r in c.reports), "phantom delivery")
            else:
                bound = 4 if loss in (None, 4) else 10
                check([r[2] for r in c.reports] == [0]*bound+[int.from_bytes(OTHER)]*(len(times)-bound),
                      "lease changed without a matching exchange")
            trials += 1
    print("PASS", trials, "dual-RV32 pairs,", frames, "staged frames,", transmitted,
          "delivered bytes including retries; two fills, five single rejections and no-delivery")


if __name__ == "__main__":
    exchange(StackImage(Path(sys.argv[1])), Image(Path(sys.argv[2])), Image(Path(sys.argv[3])))
