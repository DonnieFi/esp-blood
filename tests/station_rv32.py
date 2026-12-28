"""Real RV32 station on a latched one-frame-per-turn device, offline only."""
from pathlib import Path
import sys

from unicorn import riscv_const as rv

from frame_rv32 import Image, Port, Turn, check, TOP
from network_dhcp import ACK, ALL, BOUND, HOST, LEASE, NAK, OFFER, PEER, ZERO, arp, peer, reply

MAC = bytes([2, 0, 0, 0, 0, 11])
XID = 0xb100dc44
ASK = arp(1, PEER, HOST, LEASE, bytes(6), ALL)
ANSWER = arp(2, LEASE, MAC, PEER, HOST, HOST)
ANNOUNCE = arp(2, LEASE, MAC, LEASE, ALL, ALL)


def response(kind, epoch=1, seconds=120, address=LEASE):
    return reply(peer(kind, lease=seconds, assigned=address, xid=XID+epoch-1, mac=MAC))


class Station(Port):
    """A latch, not a clock oracle: reading policy inputs cannot consume a turn."""
    def __init__(self, image, turns):
        super().__init__(image, 1, turns)
        self.sessions, self.samples = [], []
        check(all(len(t.rx) <= 1 and (not t.rx or t.link == 1) for t in turns), "single input latch")

    def read(self, m, off, width, unused):
        if off in (48, 52):
            check(width == 4 and self.turn is None and not self.config and self.index < len(self.turns)
                  and m.reg_read(rv.UC_RISCV_REG_PC) == self.image.sym["esp_mmio_read32"], "sample order")
            self.samples.append((self.index, off))
            t = self.turns[self.index]
            return t.ms if off == 48 else t.link
        if off == 8:
            check(self.samples[-2:] == [(self.index, 48), (self.index, 52)] and not self.queue, "turn latch")
        return super().read(m, off, width, unused)

    def write(self, m, off, width, value, unused):
        if off == 56:
            check(width == 4 and self.turn is not None and not self.parts and self.index == len(self.sessions)
                  and m.reg_read(rv.UC_RISCV_REG_PC) == self.image.sym["esp_mmio_write32"], "epoch report")
            self.sessions.append(value)
        else:
            super().write(m, off, width, value, unused)


def station(image, *turns, audit=False, dirty=0xa5):
    p = Station(image, turns).run(dirty, audit)
    check(not p.queue and not p.drops and len(p.sessions) == len(p.reports), "incomplete station turn")
    check(len(p.samples) <= 4*len(turns), "repeated session without progress")
    return p


def acquire(seconds=120):
    return [Turn(0), Turn(10, (response(OFFER),)), Turn(20, (response(ACK, seconds=seconds),))]


def discover(p, index, epoch):
    frames = [frame for turn, frame, accepted in p.attempts if turn == index and accepted]
    check(len(frames) == 1 and len(frames[0]) == 342 and frames[0][282:285] == bytes([53, 1, 1])
          and frames[0][6:12] == MAC and int.from_bytes(frames[0][46:50], "big") == XID+epoch-1,
          f"missing fresh DHCP discover on turn {index}")


def expiry(image):
    for seconds in (1, 60, 119, 120, 121, 3600):
        deadline = 20 + seconds*1000
        p = station(image, *acquire(seconds), Turn(deadline-1, (ASK,)), Turn(deadline, (ASK,)),
                    Turn(deadline+1, (ASK,)), Turn(deadline+2, (response(OFFER, 2),)),
                    Turn(deadline+3, (response(ACK, 2),)), Turn(deadline+4, (ASK,)), audit=seconds == 120)
        check(p.sessions == [1]*4 + [2]*5 and [r[2] for r in p.reports] ==
              [0, 0, BOUND, BOUND, 0, 0, 0, BOUND, BOUND], "lease clock or reacquisition")
        check([i for i, packet, ok in p.attempts if ok and packet == ANSWER] == [3, 8], "stale ARP")
        check((2, ANNOUNCE, True) in p.attempts and (7, ANNOUNCE, True) in p.attempts, "announcement")
        discover(p, 4, 2)
        if seconds == 120:
            print("Audited reacquisition, deepest data access after clear:", TOP-p.low)
    print("PASS six leases, last live millisecond / exact expiry / next turn / reacquisition")


def transitions(image):
    p = station(image, *acquire(), Turn(30, link=0), Turn(31, (ASK,)), Turn(32, (response(ACK),)),
                Turn(33, (response(OFFER, 3),)), Turn(34, (response(ACK, 3),)), Turn(35, (ASK,)))
    check(p.sessions == [1, 1, 1, 2, 3, 3, 3, 3, 3] and [r[2] for r in p.reports[3:]] == [0]*4 + [BOUND]*2,
          "carrier reset or delayed ACK")
    discover(p, 4, 3)
    check([i for i, frame, ok in p.attempts if i >= 3] == [4, 6, 7, 8] and p.sent[-1] == ANSWER,
          "link loss and rebind")
    p = station(image, *acquire(), Turn(60020), Turn(61000, (response(ACK),)),
                Turn(120020, (ASK,)), Turn(181000, (ASK,)))
    check(p.sessions == [1]*6+[2] and (5, ANSWER, True) in p.attempts, "renewal must move deadline")
    discover(p, 6, 2)
    p = station(image, *acquire(), Turn(60020), Turn(120020, (ASK,)))
    check(p.reports[-1][2] == 0 and p.sent[-1] != ANSWER, "renewal attempt is not an ACK")
    discover(p, 4, 2)
    for response_bytes in (response(NAK, address=ZERO), response(ACK, address=bytes([192, 0, 2, 44]))):
        p = station(image, *acquire(), Turn(30, (response_bytes,)), Turn(31, (ASK,)))
        check([r[2] for r in p.reports[-2:]] == [0, 0] and ANSWER not in p.sent, "address changed")
        discover(p, 4, 2)
    p = station(image, *acquire(0), Turn(21, (ASK,)))
    check(not any(report[2] for report in p.reports) and ANSWER not in p.sent, "zero lifetime retained")
    discover(p, 3, 2)
    print("Zero lifetime: address not retained; upstream already sent announcement:", ANNOUNCE in p.sent)
    for count in (0, 16, 17):
        p = station(image, *[Turn(i, link=0) for i in range(count)])
        check(not p.attempts and len(p.sessions) == (count if count == 16 else 0), "offline progress")
    # Full u32 seconds must not turn into an early u32 millisecond deadline.
    p = station(image, *acquire(0xffffffff), Turn(0xffffffff, (ASK,)))
    check(p.sent[-1] == ANSWER and p.sessions == [1]*4, "wide lease arithmetic")
    print("PASS carrier, delayed ACK, NAK, address changes, renewal, timing bounds and 16 offline turns")


def request_edges(image):
    p = station(image, Turn(0), Turn(10, (response(OFFER),)), Turn(15, (response(NAK, address=ZERO),)),
                Turn(16, (response(ACK),)), Turn(17, (ASK,)), Turn(18, (response(OFFER, 2),)),
                Turn(19, (response(ACK, 2),)), Turn(20, (ASK,)))
    check(p.sessions == [1]*3 + [2]*5 and [r[2] for r in p.reports] == [0]*6+[BOUND]*2,
          "delayed ACK after pre-bind NAK")
    discover(p, 3, 2)
    check([i for i, frame, ok in p.attempts if frame == ANSWER] == [7], "stale ARP after pre-bind NAK")
    p = station(image, Turn(0), Turn(1, (response(ACK),)), Turn(2, (ASK,)))
    check(not any(report[2] for report in p.reports) and ANSWER not in p.sent, "unoffered lease retained")
    discover(p, 2, 2)
    p = station(image, *acquire(), Turn(60019), Turn(60020), Turn(65019), Turn(65020))
    check([i for i, frame, ok in p.attempts if i >= 3] == [4, 6] and
          all(ok and frame[282:285] == bytes([53, 1, 3]) for i, frame, ok in p.attempts if i >= 3),
          "missing or mistimed renewals")
    print("PASS NAK before binding, no unoffered retention, actual renewal/5 s retry edges")


if __name__ == "__main__":
    im = Image(Path(sys.argv[1]))
    expiry(im)
    transitions(im)
    request_edges(im)
