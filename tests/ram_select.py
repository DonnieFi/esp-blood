"""Observe the original C6 ROM's download selection. No connected hardware."""
from hashlib import sha256
from pathlib import Path
from struct import pack
import sys

from c6_rom import BASE, symbol
from firstlight_rv32 import check, rv, uc
from ram_peer import BANNER, REPLIES, Peer, Plan
from rom_flash import READ as STOCK_READS
from rom_main import EMPTY, FIFO, FLASH, PAGES, READ, RTC, TG0, TG1, UART, USB, Main
from rom_reset import CAUSE, MAIN, MATRIX, PC, PLIC, STRAP, Reset

DATE, LINK, ROUTE = 0x600171F8, 0x60017044, 0x60010100
DESCRIPTOR = 0x4087F458
BUFFER = 0x40876D08
# Additional initial samples. UART idle, HINF/SLC/HOST fields from the C6
# v5.4.2 register headers, the same synthetic pin and stock read profile.
INITIAL = {
    UART+0x18: 8, UART+0x70: 0, UART+0x84: 0,
    0x60016000: 0x926666, 0x60016004: 0x232011, 0x60016040: 0x927777,
    0x60017000: 0xff3cff00, 0x60017070: 0x300078, 0x60017084: 0xa7720,
    0x60017120: 0x3ff, DATE: 554182400, 0x60018078: 0xc0, 0x6001810C: 0x3c044,
    **{a: 0x1800 | ((i % 2) << 8) for i, a in enumerate(MATRIX)},
    0x600B0838: 0,
}
INPUTS = INITIAL.keys() | {LINK, USB, FIFO}
WRITES = {
    PLIC+20, UART+0x18, ROUTE, 0x60016000, 0x60016004, 0x60016040,
    0x60017000, 0x6001700C, 0x60017010, LINK, 0x60017070, 0x60017084,
    0x600170FC, 0x60017100, 0x60017120, 0x60018078, 0x600180D4, 0x600180DC,
    0x600180EC, 0x6001810C, *MATRIX, 0x6009800C,
}
RX, POP, ROOM, BYTE, SEND = 0x400228DC, 0x400228E2, 0x40022884, 0x400228B2, 0x400228C2


def digest(bus):
    return sha256(b"".join(pack("<cIII", *op) for op in bus)).hexdigest()


class Port:
    """An idealized single writer with a separately scheduled host read."""
    def __init__(self, peer):
        self.peer = peer
        self.fifo, self.pending = bytearray(), None
        self.ready = self.available = False
        self.submitted = []

    def read(self, addr, pc):
        if addr == USB:
            check(pc == POP and self.available, "USB read without positive status")
            self.available = False
            return self.peer.octet()
        check(pc in (RX, ROOM) and self.pending is None, "unexpected room poll")
        if pc == ROOM:
            check(not self.ready, "duplicate room sample")
            self.ready = True
        self.available = self.peer.available()
        return 2 | (4 if self.available else 0)

    def put(self, value):
        check(0 <= value < 256 and self.pending is None and len(self.fifo) < 64, "USB byte extent")
        self.fifo.append(value)

    def submit(self):
        check(self.pending is None and self.fifo, "missing or repeated submission")
        self.pending = bytes(self.fifo)
        self.submitted.append(self.pending)
        self.fifo.clear()

    def take(self, *, app=False):
        check(self.pending is not None and not self.fifo, "no packet to consume")
        if app:
            self.peer.receipt(self.pending)
        else:
            self.peer.receive(self.pending)
        self.pending = None

    def write(self, addr, value, pc):
        if addr == USB:
            check(pc == BYTE and self.ready, "ROM write without room")
            self.ready = False
            self.put(value)
        else:
            check(pc == SEND and not self.ready and value == 1, "ROM flush")
            self.submit()
            # Explicit model assumption: each ROM packet drains here.
            self.take()


class Download(Main):
    def __init__(self, rom, peer, fill, *, slc=True, stalled=False):
        # Use the existing reset checker, not Main's flash-specific constructor.
        cause = 1 | (peer.flag << 5)
        Reset.__init__(self, rom, cause=cause, strap=4, poison=fill)
        check(0x600B0838 in STOCK_READS and symbol(self.elf, "_slc_init_cmd_desc_space") == DESCRIPTOR
              and symbol(self.elf, "ets_uart_download") == 0x40018862, "ROM reference")
        self.peer, self.port, self.fill = peer, Port(peer), fill
        self.slc, self.stalled, self.stuck = slc, stalled, None
        self.bus, self.delays, self.written = [], [], set()
        self.before_loader = True
        self.shared, self.retained = set(), []
        self.words = {a: 0 for a in READ}
        self.words.update(INITIAL)
        self.words.update({STRAP: 4, CAUSE: cause, EMPTY: 1 << 31, FIFO: 2,
                           DATE: INITIAL[DATE] if slc else 0,
                           0x600B1010: 0x00280028, 0x600B1C1C: 300 << 20,
                           RTC: 0x13214, RTC+4: 200000, TG0: 0x4c000, TG1: 0x4c000})
        self.words.update({a: value for kind, a, value in self.io if kind == "w"})
        mapped = {PLIC, CAUSE & ~4095, STRAP & ~4095, MATRIX[0] & ~4095}
        pages = PAGES | {a & ~4095 for a in (*INITIAL, *WRITES)}
        m = self.m
        for page in sorted(pages - mapped):
            m.mmio_map(page, 4096, self.read, page, self.write, page)
        m.hook_add(uc.UC_HOOK_CODE, lambda *_: self.at_main(), None, MAIN, MAIN)
        m.hook_add(uc.UC_HOOK_BLOCK, self.rom_block, None, BASE, 0x4004ffff)
        m.hook_add(uc.UC_HOOK_MEM_READ, self.rom_read, None, BASE, 0x4004ffff)
        m.hook_add(uc.UC_HOOK_CODE, lambda *_: check(False, "unexpected flash path"), None, FLASH, FLASH)

    def read(self, m, offset, size, page):
        addr, pc = page+offset, m.reg_read(PC)
        if self.before_main or addr not in INPUTS:
            return super().read(m, offset, size, page)
        check(size == 4, "download register width")
        value = self.port.read(addr, pc) if addr in (USB, FIFO) else self.words[addr]
        self.bus.append((b"r", addr, value, pc))
        return value

    def write(self, m, offset, size, value, page):
        addr, pc = page+offset, m.reg_read(PC)
        if self.before_main or (addr not in WRITES and addr not in (USB, FIFO)):
            return super().write(m, offset, size, value, page)
        check(size == 4, "download write width")
        self.bus.append((b"w", addr, value, pc))
        if addr in (USB, FIFO):
            self.port.write(addr, value, pc)
        elif addr == LINK:
            # STOP self-clears. PARK is read-only and modeled separately.
            check(value in (0x10000000, DESCRIPTOR & 0xfffff), "SLC link request")
            self.words[LINK] = 0 if self.stalled else 0x80000000
        elif addr == 0x6009800C:
            # Record the ROM's own request only. No permission effect modeled.
            check((value, pc) == (0, 0x4002100C), "unexpected mode request")
        else:
            self.words[addr] = value

    def memory(self, m, kind, addr, size, value, arg):
        if not self.before_main:
            if ((0x4086AD20 <= addr < addr+size <= 0x4086AD24)
                    or (BUFFER <= addr < addr+size <= BUFFER+808)):
                span = range(addr, addr+size)
                if kind == uc.UC_MEM_WRITE:
                    self.shared.update(span)
                else:
                    check(self.shared.issuperset(span), "uninitialized command buffer")
                return
            if (addr == DESCRIPTOR and kind == uc.UC_MEM_READ and addr not in self.written):
                check(self.slc and not self.retained and size == 4 and m.reg_read(PC) == 0x40001892
                      and m.mem_read(addr, 4) == bytes([self.fill])*4, "unexpected retained load")
                self.retained.append(addr)
                return
        super().memory(m, kind, addr, size, value, arg)

    def routing(self):
        check(self.retained == ([DESCRIPTOR] if self.slc else []), "descriptor read count")
        if self.slc:
            first = 0x8043010c | ((self.fill & 16) << 24)
            check(self.m.mem_read(DESCRIPTOR, 12) == pack("<III", first, 0x4087F34C, 0)
                  and self.words[ROUTE] == self.words[PLIC+20] == 1, "SLC descriptor or route")
        else:
            check(self.m.mem_read(DESCRIPTOR, 12) == bytes([self.fill])*12
                  and ROUTE not in self.words, "unexpected SLC setup")


# Through the eighth consumed SYNC response, inclusive. No post-SYNC wait time.
SYNC_TRACES = {
    (True, 0): (1689, "52c984f37d90530716c012aef2a1bd431481ac1fa786e2548651e0cda1de2068"),
    (True, 1): (1689, "0e2194525277970e0896142d0ccad8c2a91d8ccdc6a6311d05a629b5dbe2333e"),
    (False, 0): (1574, "5cced7df3826dbad9ce9534a8478e39d4947a5906630546f2b16cbb9e545e32b"),
    (False, 1): (1574, "d9c2df0201c2c46f498a80c5f92fb9ce8c03b8b21335eff8673d144ba317662d"),
}


def synchronized(boot):
    n, target = SYNC_TRACES[boot.slc, boot.peer.flag]
    boot.routing()
    check(len(boot.bus) >= n and digest(boot.bus[:n]) == target
          and boot.bus[n-1] == (b"w", FIFO, 1, SEND), "unexpected SYNC profile")
    check(tuple(boot.peer.consumed[:12]) == REPLIES[:12] and boot.peer.chunks[0] == 46,
          "banner or SYNC responses")


def window(boot):
    boot.m.emu_start(BASE, 0, count=115000, timeout=12_000_000)
    check(not boot.m.query(uc.UC_QUERY_TIMEOUT) and not boot.before_main
          and boot.peer.marker is None and boot.port.submitted == boot.peer.consumed,
          "timeout or unconsumed packet")
    return boot


def sync_only(boot):
    synchronized(boot)
    check(boot.shared == set(range(0x4086AD20, 0x4086AD24)) | set(range(BUFFER, BUFFER+44))
          and boot.m.mem_read(BUFFER, 44) == boot.peer.plan.requests[0][1:-1], "SYNC workspace")


def exercise(rom, plan):
    for slc in (True, False):
        for fill in (0xa5, 0x5a):
            for flag in (0, 1):
                boot = window(Download(rom, Peer(plan, 46, flag=flag), fill, slc=slc))
                sync_only(boot)
                check(boot.peer.used == 46 and len(boot.port.submitted) == 12
                      and boot.words[PLIC] == boot.m.reg_read(rv.UC_RISCV_REG_MIE) == (0x22 if slc else 0x20)
                      and boot.bus[-256:] == [(b"r", FIFO, 2, RX)]*256, "waiting for command")
    for fill in (0, 255, 0x10, 0xef):
        sync_only(window(Download(rom, Peer(plan, 46), fill)))
    for fill in (0xa5, 0x5a):
        idle = window(Download(rom, Peer(plan, 0), fill))
        check(tuple(idle.peer.consumed) == BANNER and not idle.shared
              and idle.bus.count((b"r", FIFO, 2, RX)) >= 64 and not idle.peer.used, "no host")
        stall = window(Download(rom, Peer(plan, 0), fill, stalled=True))
        check(stall.bus[-512:] == [(b"r", LINK, 0, 0x40002B38)]*512 and not stall.shared
              and not stall.peer.used and tuple(stall.peer.consumed) == BANNER[:3], "missing PARK")
    print("12 SYNC traces, two silent hosts and two SLC PARK stalls. No application loaded.")


if __name__ == "__main__":
    exercise(Path(sys.argv[1]), Plan(Path(sys.argv[2])))
