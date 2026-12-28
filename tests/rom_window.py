"""Read-only partition and synthetic First Light image window after SDK initialization."""
from hashlib import sha256
from struct import pack

from firstlight_rv32 import check
from loader_reference import pinned
from rom_board import MAPPED
from rom_flash import ACCESS, CONFIG, FREEZE, HASH, INDEX, ITEM, PAGE, SYNC, Digest
from rom_main import FIFO, PC, USB
from sdk_handoff import TABLE_HASH
from sdk_load import PAGE as SIZE
from supervised_clock import CTRL

TRACE = "1253f66aeb8dc2bc76ce72f6b6e2e06930e5ad5b1d57b3c0364a6045bf755760"
BOTH = {
    CONFIG, 0x6000E000, 0x6000E004, 0x6000E018, 0x6000E01C, FIFO, 0x60096084,
    0x600960CC, 0x600960E0, 0x600960E4, 0x600AF804, CTRL, ACCESS, FREEZE, SYNC, 0x600C80A4,
}
READ = BOTH | {
    0x600AF018, 0x600AF820, 0x600B0410, 0x600B0830, 0x600B0834, 0x600B083C,
    0x600B0850, CTRL+4, CTRL+8, 0x600B2808, 0x600C2074, 0x600C80D8, 0x600C8134,
}
WRITE = BOTH | {ITEM, INDEX, USB, 0x600AF81C, 0x600C80A0}


class Window:
    def __init__(self, root, app, words, pages):
        self.table = pinned(root / "partition_table/partition-table.bin", TABLE_HASH)
        self.app, self.words, self.pages = app, words, pages
        self.serial = bytearray()
        self.cover = bytearray(len(app))
        self.trace = sha256()
        self.registers = self.fetches = self.events = self.ticks = 0
        self.pending = None
        self.active = False

    def start(self, m, deny):
        # Switch MMIO observers, not memory contents. Keep the full page
        # table, flash header and actual CPU state produced by initialization.
        check(self.pages == {255: 0}, "expected inherited MMU mapping")
        for a, n in ((HASH, 4096), (PAGE, SIZE), (MAPPED, SIZE)):
            m.mem_unmap(a, n)
        self.active = True
        self.digest = Digest(m, self.app, self.record)
        for base in (PAGE, PAGE+SIZE, MAPPED):
            m.mmio_map(base, SIZE, self.fetch, base, deny, None)

    def record(self, op, addr, size, word, pc):
        check(self.active, "factory event outside loader")
        self.events += 1
        self.trace.update(pack("<cIBII", op, addr, size, word, pc))

    def fetch(self, m, offset, size, base):
        check(self.active and self.words[ACCESS] == 0 and self.words[CONFIG] == 4
              and self.pending is None and 0 <= offset < offset+size <= SIZE, "page not ready")
        page = self.pages[(base-PAGE) // SIZE]
        if page == 0:
            pos = offset - 0x8000
            source = self.table
        else:
            pos = (page-1) * SIZE + offset
            source = self.app
        check(0 <= pos < pos+size <= len(source), "outside approved flash inputs")
        if page:
            self.cover[pos:pos+size] = b"\x01" * size
        word = int.from_bytes(source[pos:pos+size], "little")
        self.fetches += 1
        self.record(b"r", base+offset, size, word, m.reg_read(PC))
        return word

    def read(self, m, addr, size):
        check(size == 4 and addr in READ, f"factory read {addr:#x}")
        value = self.words.get(addr, 0)
        if addr == CTRL+4:
            value = self.ticks
        elif addr == 0x600B2808:
            value = 0x91234567 ^ self.ticks  # deterministic sample, never entropy
        self.registers += 1
        self.record(b"r", addr, size, value, m.reg_read(PC))
        return value

    def write(self, m, addr, size, value):
        check(size == 4 and addr in WRITE, f"factory write {addr:#x}")
        self.registers += 1
        self.record(b"w", addr, size, value, m.reg_read(PC))
        if addr == USB:
            self.serial.append(value)
        if addr == FIFO:
            return
        if addr == INDEX:
            check(self.pending is None and value < 256, "MMU sequence")
            self.pending = value
        elif addr == ITEM:
            check(self.pending is not None and value in (0, 512, 513, 514), "mapping")
            if value:
                self.pages[self.pending] = value & 511
            else:
                self.pages.pop(self.pending, None)
            self.pending = None
        elif addr == CTRL:
            check(value == 1 << 28, "LP snapshot")
            self.ticks += 1
            return
        elif addr == FREEZE:
            value = (value & ~(1 << 18)) | ((value & (1 << 16)) << 2)
        elif addr == SYNC:
            check(value & ~16 == 1, "expected invalidate")
            value = 16
        self.words[addr] = value

    def seal(self):
        check(self.active and self.pending is None and self.pages == {0: 1, 255: 1, 1: 2}
              and not self.words[ACCESS] and self.words[CONFIG] == 4, "final mappings")
        check(self.fetches == 32901 and all(self.cover) and not self.digest.events
              and self.digest.result == self.app[-32:], "partial image")
        check(len(self.serial) == 715 and b"Loaded app from partition at offset 0x10000" in self.serial,
              "load record")
        check(self.ticks == 8 and self.registers == 6715 and self.events == 175787
              and self.trace.hexdigest() == TRACE, "factory trace mismatch")
        self.active = False
