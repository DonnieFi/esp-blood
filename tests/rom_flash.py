"""Narrow C6 ROM peripheral model. Only reads from an approved in-memory image."""
from collections import deque
from hashlib import sha256
from struct import iter_unpack, pack, unpack_from

from firstlight_rv32 import check
from rom_main import FIFO, PC, UART, USB

PAGE, HASH = 0x42000000, 0x60089000
INDEX, ITEM, CONFIG = 0x60002380, 0x6000237C, 0x60002384
ACCESS, FREEZE, SYNC = 0x600C8004, 0x600C802C, 0x600C8098
CMD, STATUS, DATA = 0x60003000, 0x6000302C, 0x60003058
WAKE, WRDI, RDID, RDSR = 1 << 20, 1 << 29, 1 << 28, 1 << 27
BOTH = {
    0x60002008, 0x60002018, 0x6000201C, 0x60002020, 0x6000202C, 0x6000203C,
    CMD, 0x60003008, 0x6000300C, 0x60003018, STATUS, DATA, 0x600030A4, FIFO,
    0x600960CC, 0x600960E0, 0x600960E4, 0x60096104, ACCESS, FREEZE, SYNC, 0x600C80A4,
}
READ = BOTH | {
    0x6000001C, CONFIG, 0x600B0830, 0x600B0834, 0x600B0838, 0x600B083C,
    0x600C80D8, 0x600C8134,
}
WRITE = BOTH | {UART, 0x60002014, INDEX, ITEM, 0x60003014, USB, 0x600C80A0}


class Digest:
    """Only the whole approved image; compare all submitted words before answering."""
    def __init__(self, m, raw, record):
        self.record = record
        m.mmio_map(HASH, 4096, self.read, None, self.write, None)
        self.limit = len(raw) - 32
        self.message = bytearray()
        self.events = deque()
        self.result = b""
        tail = b"\x80" + bytes((-self.limit - 9) % 64) + pack(">Q", self.limit * 8)
        padded = raw[:self.limit] + tail
        for pos in range(0, len(padded), 64):
            self.events.append(("w", 0, 2))
            for i, (word,) in enumerate(iter_unpack("<I", padded[pos:pos+64])):
                self.events.append(("w", 128 + 4*i, word))
            self.events.extend([("r", 24, 0), ("w", 20 if pos else 16, 1)])
        self.events.append(("r", 24, 0))
        self.events.extend(("r", offset, None) for offset in range(64, 96, 4))
        self.total = len(padded)

    def read(self, m, offset, size, arg):
        check(size == 4 and self.events, "unexpected accelerator read")
        kind, addr, value = self.events.popleft()
        check((kind, addr) == ("r", offset), "accelerator read order")
        if value is None:
            if offset == 64:
                check(len(self.message) == self.total, "incomplete accelerator input")
                self.result = sha256(self.message[:self.limit]).digest()
            value = unpack_from("<I", self.result, offset - 64)[0]
        self.record(b"r", HASH + offset, size, value, m.reg_read(PC))
        return value

    def write(self, m, offset, size, value, arg):
        check(size == 4 and self.events and self.events.popleft() == ("w", offset, value),
              "unrecognized accelerator input")
        self.record(b"w", HASH + offset, size, value, m.reg_read(PC))
        if offset >= 128:
            self.message.extend(pack("<I", value))


class Flash:
    def __init__(self, m, raw, words, stuck):
        check(0 < len(raw) <= 65536, "outside first page")
        self.raw, self.words, self.stuck = raw, words, stuck
        self.bus, self.reads = [], []
        self.commands = deque([WAKE, WRDI, RDID, RDSR, RDSR])
        clear = [(i, 0) for i in range(256)]
        self.maps = deque(clear + [(0, 512)] + clear)
        self.live = self.indexed = False
        for addr in READ:
            words.setdefault(addr, 0)
        words.update({CONFIG: 4, 0x600C80D8: 2, 0x600C8134: 2})
        self.active = False
        self.trace, self.count = sha256(), 0
        self.digest = Digest(m, raw, self.record)
        m.mmio_map(PAGE, 65536, self.fetch, None, self.deny, None)

    def record(self, op, addr, size, word, pc):
        check(self.active, "event outside loader")
        self.trace.update(pack("<cIBII", op, addr, size, word, pc))
        self.count += 1

    @staticmethod
    def deny(*args):
        check(False, "flash writes unsupported")

    def fetch(self, m, offset, size, arg):
        check(self.live and not self.words[ACCESS] & 2 and self.words[CONFIG] == 4,
              "flash read outside active mapping")
        check(size in (1, 4) and 0 <= offset < offset + size <= len(self.raw), "out of image")
        self.reads.append((offset, size, m.reg_read(PC)))
        value = int.from_bytes(self.raw[offset:offset+size], "little")
        self.record(b"r", PAGE + offset, size, value, m.reg_read(PC))
        return value

    def read(self, m, addr, size):
        check(size == 4 and addr in READ, f"unsupported loader read {addr:#x}")
        value = self.words[addr]
        self.record(b"r", addr, size, value, m.reg_read(PC))
        self.bus.append((b"r", addr, value, m.reg_read(PC)))
        return value

    def write(self, m, addr, size, value):
        check(size == 4 and addr in WRITE, f"unsupported loader write {addr:#x}")
        self.record(b"w", addr, size, value, m.reg_read(PC))
        self.bus.append((b"w", addr, value, m.reg_read(PC)))
        if addr == FIFO:
            return  # console remains ready
        if addr == INDEX:
            check(not self.indexed and self.maps and value == self.maps[0][0], "MMU index")
            self.indexed = True
        elif addr == ITEM:
            check(self.indexed and self.maps.popleft() == (self.words[INDEX], value), "MMU item")
            self.indexed = False
            if self.words[INDEX] == 0:
                self.live = value == 512
        elif addr == CMD:
            check(self.commands and self.commands.popleft() == value, "unsupported flash command")
            if self.stuck != value:
                if value == RDID:
                    self.words[DATA] = 0x1640EF
                elif value == RDSR:
                    self.words[STATUS] = 0
                value = 0
        elif addr == FREEZE:
            # DONE reflects EN, not a write to the read-only status bit.
            value &= ~(1 << 18)
            if self.stuck != FREEZE:
                value |= (value & (1 << 16)) << 2
        elif addr == SYNC:
            check(value & ~16 == 1, "only invalidate")
            value = 1 if self.stuck == SYNC else 16
        self.words[addr] = value

    def complete(self):
        check(not (self.commands or self.maps or self.live or self.indexed), "flash still active")
        check(not self.digest.events and self.digest.result == self.raw[-32:], "digest not consumed")
        self.active = False
        return sha256(b"".join(pack("<cIII", *event) for event in self.bus)).hexdigest()
