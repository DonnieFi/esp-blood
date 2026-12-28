"""One guest, two peers. Only observe SRAM; expected bytes never enter the processor."""
from pathlib import Path
import sys

from duet_contract import A0, BASE, END, EVEN, LOW, ODD, PC, RO, SP, TOP, Image, check, ready, run, rv, uc
from network_dhcp import ACK, DISCOVER, OFFER, REQUEST, udp
from network_wire import ALL, LOCAL, NIC, OTHER, arp, checksum, ethernet, ipv4
from station_peers import frame
from station_rv32 import MAC

ATTEMPTS = TOP+4
SLOTS = (EVEN, ODD)


def packets():
    def datagram(dst, src, target, source, ident, sender, receiver, body):
        body = udp(source, target, sender, receiver, body)
        return ethernet(dst, src, 0x0800, ipv4(source, target, 17, ident, body))

    return (frame(DISCOVER, 2), frame(OFFER, 2), frame(REQUEST, 4), frame(ACK, 3),
            arp(2, OTHER, MAC, OTHER, ALL, ALL),
            datagram(MAC, NIC, OTHER, LOCAL, 4, 41002, 41001, b"PING"),
            datagram(NIC, MAC, LOCAL, OTHER, 8, 41001, 41002, b"PONG"))


def transcript(frames):
    """Post-run oracle. Model even/odd slot ownership independently of firmware."""
    def send(t):
        slot, packet = SLOTS[t % 2], frames[t]
        yield "r", TOP, t
        yield "r", ATTEMPTS, t
        yield "w", ATTEMPTS, t+1
        yield "r", slot, 0
        for i, value in enumerate(packet):
            yield "w", slot+12+i, value
        yield "w", slot+4, len(packet)
        yield "w", slot+8, checksum(packet)
        yield "w", slot, t+1

    for address in (TOP, ATTEMPTS, EVEN, ODD):
        yield "r", address, 0
    for t in range(8):
        slot = SLOTS[1-t%2]
        yield "w", TOP, t
        yield "r", TOP, t  # now_ms
        if t:
            packet = frames[t-1]
            yield "r", TOP, t
            yield "r", slot, t
            yield "r", slot+4, len(packet)
            for i, value in enumerate(packet):
                yield "r", slot+12+i, value
            yield "r", slot+8, checksum(packet)
            yield "w", slot, 0
        if t < 5:  # DHCP and ARP transmissions inside poll()
            yield from send(t)
        yield "r", TOP, t  # no additional RX
        if t:
            yield "r", slot, 0
        if t in (5, 6):  # application UDP after poll()
            yield from send(t)
        yield "r", ATTEMPTS, min(t+1, 7)
        yield "r", EVEN, t+1 if t % 2 == 0 else 0
        yield "r", ODD, t+1 if t % 2 and t < 7 else 0


def compare(events, expected):
    check(events == expected, "unexpected slot operation")


def verify(events):
    frames = packets()
    expected = list(transcript(frames))
    check(len(expected) == 3147 and sum(map(len, frames)) == 1502, "expected traffic")
    compare(events, expected)
    return expected


def damaged(events):
    # Flip one bit of the recorded result of each operation, not guest SRAM.
    expected = verify(events)
    bad = events.copy()
    rejected = 0
    for i, (op, a, v) in enumerate(events):
        bad[i] = op, a, v ^ 1
        try:
            compare(bad, expected)
        except AssertionError:
            rejected += 1
        bad[i] = events[i]
    check(rejected == 3147, "accepted changed observation")


class Observer:
    def __init__(self, image):
        self.image = image
        self.cursor = LOW
        self.live = False
        self.low = TOP
        self.readback = None
        self.events, self.polls, self.objects = [], [], []
        self.constructor, = (v for k, v in image.sym.items() if ".NetStack.new$" in k)
        self.addresses = {(True, 4): image.sym["esp_mmio_write32"], (False, 4): image.sym["esp_mmio_read32"],
                          (True, 1): image.sym["rv_write8"], (False, 1): image.sym["rv_read8"]}

    def attach(self, m):
        for addr, callback in ((self.image.sym["esp_app_main"], self.entry), (self.image.poll, self.poll),
                               (self.constructor, self.construct),
                               (self.addresses[False, 4]+2, self.result), (self.addresses[False, 1]+4, self.result)):
            m.hook_add(uc.UC_HOOK_CODE, callback, None, addr, addr)

    def entry(self, m, pc, n, _):
        ready(m, self.image)
        check(not self.live and self.cursor == END and not any(m.mem_read(LOW, END-LOW)),
              "stack or link was not initialized")
        self.live = True

    def construct(self, m, pc, n, _):
        # Verified ILP32 sret extent and alignment of each instance in machine.ll.
        base = m.reg_read(A0)
        check(self.live and LOW <= m.reg_read(SP) <= base and base+48416 <= TOP
              and base % 8 == 0 and not self.polls, "bad NetStack constructor")
        self.objects.append(base)

    def poll(self, m, pc, n, _):
        addr = m.reg_read(A0)
        check(self.live and LOW <= m.reg_read(SP) <= addr < TOP and m.reg_read(SP) % 16 == 0,
              "stack outside reservation")
        self.polls.append(addr)

    def result(self, m, pc, n, _):
        # The same byte-load primitive serves Blood's stack-only memcpy.
        if self.readback is not None:
            check((pc, m.reg_read(A0)) == self.readback, "load did not return observed bytes")
            self.readback = None

    def memory(self, m, kind, addr, size, value, arg):
        write = kind == uc.UC_MEM_WRITE
        if not self.live:
            check(addr == self.cursor < END and write and size == 4 and value == 0
                  and m.reg_read(PC) == BASE+46, "early access or incomplete scrub")
            self.cursor += 4
        elif LOW <= addr < addr+size <= TOP:
            self.low = min(self.low, addr)
        elif RO <= addr < addr+size <= RO+len(self.image.ro):
            check(not write, "write to constants")
        else:
            self.wire(m, write, addr, size, value)

    def wire(self, m, write, addr, size, value):
        check(self.readback is None and TOP <= addr < addr+size <= END, "not private SRAM")
        word = addr in (TOP, ATTEMPTS) or any(addr in (s, s+4, s+8) for s in SLOTS)
        check((word and size == 4) or (size == 1 and any(s+12 <= addr < s+12+1536 for s in SLOTS)),
              "invalid slot field")
        pc = m.reg_read(PC)
        check(pc == self.addresses[write, size] and m.reg_read(A0) == addr, "unexpected accessor")
        if write:
            check(value == m.reg_read(rv.UC_RISCV_REG_A1) % (1 << (8*size)), "store argument")
        else:
            value = int.from_bytes(m.mem_read(addr, size), "little")
            self.readback = pc+(2 if word else 4), value
        self.events.append(("w" if write else "r", addr, value))

    def finish(self):
        check(self.live and self.readback is None and len(self.objects) == 2
              and abs(self.objects[0]-self.objects[1]) >= 48416
              and self.polls == self.objects[::-1]*4, "overlapping objects, poll order or load")
        verify(self.events)
        return TOP-self.low


def exercise(image):
    for fill in (0xa5, 0x5a):
        m = image.cpu(fill)
        observer = Observer(image)
        observer.attach(m)
        m.hook_add(uc.UC_HOOK_MEM_READ | uc.UC_HOOK_MEM_WRITE, observer.memory)
        run(image, m)
        depth = observer.finish()
        damaged(observer.events)
        print("fill", fill, "stack operand span", depth, "poll targets", list(map(hex, observer.polls[:2])),
              "wire operations and host changes rejected", len(observer.events),
              "seven frames, 1502 bytes written then read")


if __name__ == "__main__":
    exercise(Image(Path(sys.argv[1])))
