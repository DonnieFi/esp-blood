"""Independent state and byte oracles for the cooperative RV32 frame port."""
from collections import deque
from pathlib import Path
import sys

import unicorn as uc

from air_rv32 import (AirImage, Caller, AP_COUNT, COUNT, DROPS, END, HEAD, LENGTH, MAC,
                      MAX, PC, PENDING, RECEIVED, RELEASED, RX, SENT, TOP, TX, TX_ERROR,
                      TX_LEN, USABLE, check, word)

U = 0xffffffff
PAGE = END + 4096
SRC, DST = END + 17, END + 2049
SLOTS = 12


def poke(c, address, value):
    c.m.mem_write(address, value.to_bytes(4, "little"))


def payload(seed, n):
    return bytes((i*37 + seed*71 + (i >> 8)) & 255 for i in range(n))


def event(c, code):
    c("wifi_rt_on_event", code, 0xffffffff, U)  # deliberately unreadable payload


class Trace:
    """Ignore call stack housekeeping. Compare each byte and metadata publication in order."""
    def __init__(self, c):
        self.events = []
        self.c = c
        self.hook = c.m.hook_add(uc.UC_HOOK_MEM_READ | uc.UC_HOOK_MEM_WRITE, self.access)

    def access(self, m, access, addr, size, value, _):
        pc = m.reg_read(PC)
        write = access == uc.UC_MEM_WRITE
        if size == 1 and pc == self.c.image.sym["rv_write8" if write else "rv_read8"]:
            self.events.append((addr, value if write else None))
        elif TOP <= addr < PAGE:
            check(size == 4 and TOP <= addr < LENGTH + 4*SLOTS and not addr % 4
                  and pc == self.c.image.sym["esp_mmio_write32" if write else "esp_mmio_read32"], "non-ABI access")
            if write:
                self.events.append((addr, value & U))

    def expect(self, publications=(), src=0, dest=0, data=b""):
        expected = []
        for i, value in enumerate(data):
            expected.extend(((src+i, None), (dest+i, value)))
        expected.extend(publications)
        check(self.events == expected, "incorrect access, copy extent, ordering, or release")
        self.events.clear()

    def close(self):
        check(not self.events, "unverified trace")
        self.c.m.hook_del(self.hook)


def state(c):
    return (c("wifi_rt_rx_count"), c("wifi_rt_rx_drops"), c("wifi_rt_tx_count"),
            word(c.m, HEAD), word(c.m, COUNT), word(c.m, RELEASED), word(c.m, PENDING))


def cold(image):
    c = Caller(image)
    event(c, 4)
    check(c("lab_ingress", SRC, 10, 1) == 0x102 and c("lab_complete", 0) == 0 and
          c("lab_tick", 1, 0) == 0 and c("wifi_rt_poll_rx", DST, 9) == 0 and
          c("wifi_rt_send_tx", SRC, 14) == 0 and c("lab_begin", U) == 0, "uninitialized")
    c("wifi_rt_get_mac", SRC)
    check(not any(c.m.mem_read(TOP, END-TOP)) and c.m.mem_read(SRC, 6) == bytes([0xa5])*6,
          "side effect before init")
    check(c("lab_begin", 0) == 1 and c("lab_begin", 1) == 0, "cold epoch")
    for code, status in [(4, 0), (12, 1), (15, 1), (14, 257), (14, 513), (5, 513),
                         (15, 257), (13, 0), (14, 256), (12, 257)]:
        event(c, code)
        check(c("wifi_rt_status") == status, "AP state")
    for count in range(2, 258):
        event(c, 14)
        check(c("wifi_rt_status") == 1 | ((count & 255) << 8) and word(c.m, AP_COUNT) == count, "AP mask")
    event(c, 13)
    check(word(c.m, AP_COUNT) == c("wifi_rt_status") == 0, "AP stopped")
    event(c, 12)
    check(c("wifi_rt_send_tx", SRC, 14) == 1 and c("lab_complete", 1) == 1, "AP with zero clients")
    previous = 0
    for t in (0, U-1, U, U-1, U+1, 7, (1 << 63) + 111, (1 << 64)-1, (1 << 64)-1, 0):
        check(c("lab_tick", t & U, t >> 32) == int(t >= previous), "clock admission")
        previous = max(previous, t)
        check(c("wifi_rt_now_ms") == previous, "ILP32 return pair")

    c = Caller(image)
    check(c("lab_begin", 1) == 1, "station")
    for code, status in [(2, 2), (12, 2), (4, 259), (13, 259), (14, 259), (U, 259),
                         (5, 2), (4, 259), (3, 2), (2, 2)]:
        event(c, code)
        check(c("wifi_rt_status") == status, "STA state")


def boundaries(image):
    for mode in (0, 1):
        c = Caller(image, caller_bytes=4096)
        check(c("lab_begin", mode) == 1, "begin")
        event(c, 4 if mode else 12)
        t = Trace(c)
        mac = bytes([2, 0, 0, 0, 0, 10+mode])
        for addr in (USABLE, TOP-6, END, PAGE-6, SRC):
            c("wifi_rt_get_mac", addr)
            t.expect((), MAC, addr, mac)
            check(c.m.mem_read(addr, 6) == mac, "MAC")
        for bad in (0, USABLE-1, TOP-5, TOP, END-1, PAGE-5, U):
            c("wifi_rt_get_mac", bad)
            t.expect()
        t.close()

    released = sent = received = 0
    for addr in (USABLE, TOP-MAX, END, PAGE-MAX):
        data = payload(sent, MAX)
        c.m.mem_write(addr, data)
        released += 1
        received += 1
        check(c("lab_ingress", addr, MAX, released) == 0, "valid source boundary")
        for bad in (0, USABLE-1, TOP-MAX+1, TOP, END-1, PAGE-MAX+1, PAGE, U):
            released += 1
            t = Trace(c)
            check(c("lab_ingress", bad, MAX, released) == 0 and c("wifi_rt_poll_rx", bad, MAX) == 0 and
                  c("wifi_rt_send_tx", bad, MAX) == 0, "cross-window access")
            t.expect([(RELEASED, released)])
            t.close()
        check(c("wifi_rt_poll_rx", addr, 0) == 0 and word(c.m, COUNT) == 1, "zero capacity")
        c.m.mem_write(addr, bytes([0x71])*MAX)
        check(c("wifi_rt_poll_rx", addr, U) == MAX and c.m.mem_read(addr, MAX) == data, "actual extent")
        sent += 1
        check(c("wifi_rt_send_tx", addr, MAX) == 1 and c("lab_complete", sent) == 1, "valid TX boundary")
    for n in (0, 1, 13, 14, 1535, 1536, 1537, U):
        data = payload(n, min(n, MAX))
        released += 1
        c.m.mem_write(SRC-1, b"!" + data + b"?")
        check(c("lab_ingress", SRC, n, released) == 0, "length admission")
        if 0 < n <= MAX:
            received += 1
            c.m.mem_write(DST-1, b"!" + bytes(n) + b"?")
            check(c("wifi_rt_poll_rx", DST, n) == n and c.m.mem_read(DST-1, n+2) == b"!"+data+b"?",
                  "length or guard")
        else:
            check(c("wifi_rt_poll_rx", DST, MAX) == 0, "bad length enqueued")
        accepted = 14 <= n <= MAX
        check(c("wifi_rt_send_tx", SRC, n) == int(accepted), "TX length")
        if accepted:
            sent += 1
            check(c.m.mem_read(TX, n) == data and c("lab_complete", sent) == 1, "TX payload")
        check(c.m.mem_read(SRC-1, len(data)+2) == b"!"+data+b"?", "caller overwritten")
        check(state(c) == (received, 0, sent, received % SLOTS, 0, released, 0), "length accounting")


def ring(image):
    # Store while down as the raw reference callback does. This is *not* a session fence.
    c = Caller(image)
    check(c("lab_begin", 1) == 1, "station")
    t = Trace(c)
    q = deque()
    inserted = dropped = released = consumed = 0

    def put(ticket, n):
        nonlocal inserted, dropped, released
        expected, rc = [], 0
        src = dest = 0
        data = b""
        if ticket and ticket <= released:
            rc = 0x102
        else:
            if 0 < n <= MAX:
                if len(q) == SLOTS:
                    rc = 0x101
                    dropped += 1
                    expected.append((DROPS, dropped))
                else:
                    slot = inserted % SLOTS
                    src, dest = SRC, RX+slot*MAX
                    data = payload(inserted, n)
                    c.m.mem_write(src, data)
                    inserted += 1
                    q.append(data)
                    expected += [(LENGTH+4*slot, n), (COUNT, len(q)), (RECEIVED, inserted)]
            if ticket:
                released = ticket
                expected.append((RELEASED, ticket))
        check(c("lab_ingress", SRC, n, ticket) == rc, "ingress result")
        t.expect(expected, src, dest, data)
        c.m.mem_write(SRC, bytes(MAX))
        check(state(c) == (inserted, dropped, 0, consumed % SLOTS, len(q), released, 0), "ring state")

    def take(cap):
        nonlocal consumed
        guard = bytes([0xd3])*(MAX+2)
        c.m.mem_write(DST-1, guard)
        n = c("wifi_rt_poll_rx", DST, cap)
        if not q or not cap:
            check(n == 0, "empty or zero cap")
            t.expect()
            return
        slot = consumed % SLOTS
        expected = q.popleft()[:cap]
        consumed += 1
        check(n == len(expected) and c.m.mem_read(DST-1, MAX+2) == guard[:1]+expected+guard[1+n:],
              "order, truncated tail, or canary")
        t.expect([(HEAD, consumed % SLOTS), (COUNT, len(q))], RX+slot*MAX, DST, expected)

    for ticket in range(1, 13):
        put(ticket, 32+ticket)
    put(13, MAX)
    put(14, 0)
    put(15, MAX+1)
    put(15, 32)
    put(1, 32)
    take(0)
    take(7)
    put(16, MAX)
    for _ in range(12):
        take(MAX)
    take(1)
    check(state(c) == (13, 1, 0, 1, 0, 16, 0), "first wrap")
    for _ in range(3):
        for i in range(12):
            put(0, 40+i)
        for i in range(12):
            take(1 if i % 2 else MAX)
    put(U, 1)
    put(U, 1)
    put(17, 1)
    take(MAX)
    take(MAX)
    t.close()
    check(state(c) == (50, 1, 0, 2, 0, U, 0), "final ring state")


def tx(image):
    c = Caller(image)
    check(c("lab_begin", 1) == 1, "station")
    frame = payload(21, MAX)
    c.m.mem_write(SRC, frame)
    check(c("wifi_rt_send_tx", SRC, MAX) == 0, "link down")
    event(c, 4)
    poke(c, TX_ERROR, 1)
    t = Trace(c)
    check(c("wifi_rt_send_tx", SRC, MAX) == 0, "local reject")
    t.expect()
    poke(c, TX_ERROR, 0)
    check(c("wifi_rt_send_tx", SRC, MAX) == 1, "first TX")
    t.expect([(TX_LEN, MAX), (SENT, 1), (PENDING, 1)], SRC, TX, frame)
    c.m.mem_write(SRC, bytes(MAX))
    t.close()
    event(c, 5)
    event(c, 4)
    t = Trace(c)
    check(c("wifi_rt_send_tx", SRC, 14) == 0 and c("lab_begin", 0) == 0, "busy must survive link flap")
    for wrong in (0, 2, U):
        check(c("lab_complete", wrong) == 0, "wrong completion")
    check(c.m.mem_read(TX, MAX) == frame and word(c.m, TX_LEN) == MAX and c("wifi_rt_tx_count") == 1,
          "pending copy")
    t.expect()
    check(c("lab_complete", 1) == 1 and c("lab_complete", 1) == 0, "release exactly once")
    t.expect([(TX_LEN, 0), (PENDING, 0)])
    poke(c, SENT, U-1)
    check(c("wifi_rt_send_tx", SRC, 14) == 1 and c("lab_complete", 1) == 0, "last TX")
    t.expect([(TX_LEN, 14), (SENT, U), (PENDING, U)], SRC, TX, bytes(14))
    check(c("lab_complete", U) == 1 and c("wifi_rt_send_tx", SRC, 14) == 0, "no ticket wrap")
    t.expect([(TX_LEN, 0), (PENDING, 0)])
    t.close()
    check(state(c) == (0, 0, U, 0, 0, 0, 0), "TX exhaustion")


def counters(image):
    # Telemetry counters wrap, unlike positive ownership tickets.
    c = Caller(image)
    check(c("lab_begin", 1) == 1, "station")
    poke(c, RECEIVED, U-1)
    for i in range(SLOTS):
        check(c("lab_ingress", SRC, 17, i+1) == 0, "counter fixture")
    poke(c, DROPS, U)
    check(c("lab_ingress", SRC, 17, 13) == 0x101 and state(c) == (10, 0, 0, 0, SLOTS, 13, 0),
          "telemetry rollover")


def damaged(image):
    for address, value in [(HEAD, SLOTS), (HEAD, U), (COUNT, SLOTS+1), (COUNT, U),
                           (LENGTH, 0), (LENGTH, MAX+1), (LENGTH, U)]:
        c = Caller(image)
        check(c("lab_begin", 0) == 1 and c("lab_ingress", SRC, 42, 1) == 0, "fixture")
        poke(c, address, value)
        before = c.m.mem_read(TOP, PAGE-TOP)
        t = Trace(c)
        check(c("wifi_rt_poll_rx", DST, MAX) == 0 and c.m.mem_read(TOP, PAGE-TOP) == before, "bad metadata")
        t.expect()
        t.close()


if __name__ == "__main__":
    image = AirImage(Path(sys.argv[1]))
    for test in (cold, boundaries, ring, tx, counters, damaged):
        test(image)
    print("air: AP/STA/time, caller bounds, 50-frame ring, ordered RX release/TX retirement, 7 metadata refusals")
