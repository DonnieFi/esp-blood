"""Constrained hardware responses after the C6 ROM calls the saved SDK."""
from collections import deque

from firstlight_rv32 import check
from rom_flash import CONFIG, DATA, FREEZE, INDEX, ITEM, RDSR, STATUS
from rom_flash import SYNC as INVALIDATE
from rom_main import FIFO, PC, RTC, TG0, USB
from rom_watch import FEED, HOLD, KEY, LOCK, TKEY
from sdk_init import CLEAR, PLL, READS, SERIAL, SLOW, SPI, SWD, SWD_LOCK, WRITES

MASK = 1 << 18
EXTRA = {
    0x6000302C, TG0, FIFO, 0x60090064, 0x60090068, 0x6009006C, 0x60090074,
    0x60090078, 0x6009007C, 0x60096104, RTC, FEED, FREEZE, INVALIDATE, 0x600C80A4,
}
READ = READS | EXTRA | {
    0x6000001C, 0x60000070, 0x600B0410, 0x600B0830, 0x600B083C, 0x600C80D8,
}
WRITE = WRITES | EXTRA | {0x60002014, 0x60003014, TKEY, USB, 0x6009116C, HOLD, LOCK, 0x600C80A0}
MAPPED = 0x42FF0000
STOPS = {PLL: (8, 0x408715F2), SPI: (MASK, 0x4086E80A)}


class Devices:
    """No register reset on entry. Preserve all preceding ROM writes."""
    def __init__(self, owner, stuck):
        self.owner, self.stuck = owner, stuck
        self.bus, self.header = [], []
        self.polls = self.serial = 0
        self.suspended = False
        self.words = owner.words
        for addr, value in ((0x600AF018, 4), (SLOW, 4), (TKEY, KEY)):
            self.words.setdefault(addr, value)
        for addr in READ:
            self.words.setdefault(addr, 0)
        self.commands = deque([RDSR, RDSR, MASK, MASK, MASK, RDSR, RDSR, MASK, MASK, MASK])
        clear = [(i, 0) for i in range(256)]
        self.mmu = deque(clear + clear + [(255, 512)])
        self.pages, self.pending = {}, None

    def fetch(self, m, offset, size, arg):
        check(self.owner.in_init and self.pages == {255: 0} and not self.words[0x600C8004] & 2
              and not self.words[CONFIG] & 24, "invalid header mapping")
        check(offset == 4 * len(self.header) < 24 and size == 4, "bootloader header extent")
        self.header.append(offset)
        return int.from_bytes(self.owner.raw[offset:offset+4], "little")

    def read(self, m, addr, size):
        check(size == 4 and addr in READ, f"unsupported initialization read {addr:#x}")
        value = self.words[addr]
        if addr == PLL and value & 8 and self.stuck != PLL:
            value |= 1 << 24
        pc = m.reg_read(PC)
        self.bus.append(("r", addr, value, pc))
        self.owner.record(b"r", addr, size, value, pc)
        if addr == self.stuck and (value, pc) == STOPS[addr]:
            self.polls += 1
            if self.polls == 1024:
                self.suspended = True
                m.emu_stop()
        return value

    def command(self, value):
        check(self.commands and self.commands.popleft() == value, "unexpected SPI operation")
        if value == RDSR:
            self.words[STATUS] = 0
            return 0
        op, address, bits, result = SERIAL[self.serial]
        frame = tuple(self.words[SPI + x] for x in (4, 8, 0x18, 0x1C, 0x20, 0x24, 0x28))
        mode = 0xF00000C0 if address else 0x900000C0 if bits else 0x800000C0
        dummy = 0x5C000007 if address else 0xFC000000
        check(frame == (address, 1 << 21, mode, dummy, 0x70000000 | op, 0, max(0, bits - 1)),
              "SPI fields")
        if self.stuck == SPI:
            return value
        self.words[DATA] = result
        self.serial += 1
        return 0

    def write(self, m, addr, size, value):
        check(size == 4 and addr in WRITE, f"unsupported initialization write {addr:#x}")
        pc = m.reg_read(PC)
        self.bus.append(("w", addr, value, pc))
        self.owner.record(b"w", addr, size, value, pc)
        if addr == INDEX:
            check(self.pending is None and self.mmu and self.mmu[0][0] == value, "SDK MMU index")
            self.pending = value
        elif addr == ITEM:
            check(self.mmu and self.mmu.popleft() == (self.pending, value), "SDK MMU item")
            if value:
                self.pages[self.pending] = value & 511
            else:
                self.pages.pop(self.pending, None)
            self.pending = None
        elif addr == CLEAR:
            check(value == 1 << 16, "unexpected GPIO clear")
            return
        elif addr in (FIFO, RTC+0x30):
            return  # completion and interrupt clear triggers
        elif addr == SPI:
            value = self.command(value)
        elif addr in (RTC, HOLD, FEED, TG0, SWD):
            key = {TG0: TKEY, SWD: SWD_LOCK}.get(addr, LOCK)
            check(self.words[key] == KEY, "protected write without key")
            if addr == FEED:
                check(value == 1 << 31, "unexpected RTC feed")
                return
            if addr == TG0:
                value &= ~(1 << 22)  # update strobe
        elif addr == FREEZE:
            value = (value & ~(1 << 18)) | ((value & (1 << 16)) << 2)
        elif addr == INVALIDATE:
            check(value & ~16 == 1, "expected invalidate")
            value = 16
        self.words[addr] = value

    def complete(self):
        check(not self.mmu and self.pending is None and self.pages == {255: 0}
              and self.header == list(range(0, 24, 4)), "incomplete header path")
        check(not self.commands and self.serial == len(SERIAL), "incomplete SPI commands")
        for op, targets in (("r", READ), ("w", WRITE)):
            check({a for k, a, _, _ in self.bus if k == op} == targets, "initialization footprint")
        usb = bytes(v for k, a, v, _ in self.bus if a == USB and k == "w")
        check(len(usb) == 257 and b"ESP-IDF v5.5.7" in usb and b"4MB" in usb, "console")
