"""Execute the linked probe, not a host implementation of NetStack. No sockets."""
from collections import deque
from dataclasses import dataclass
from hashlib import sha256
from io import BytesIO
import json
from pathlib import Path
import sys

from elftools.elf.elffile import ELFFile
import unicorn as uc
from unicorn import riscv_const as rv

BASE, RO, STACK, TOP, PORT = 0x40800000, 0x4080C000, 0x40810000, 0x40830000, 0x10000000
MAX, IP = 1536, 0xC000020A


def check(ok, reason):
    if not ok:
        raise AssertionError(reason)


class Image:
    def __init__(self, path):
        raw = path.read_bytes()
        proof = json.loads(path.with_name("provenance.json").read_text())
        check(sha256(raw).hexdigest() == proof["sha256"]["net.elf"], "wrong ELF")
        elf = ELFFile(BytesIO(raw))
        check(elf["e_entry"] == BASE and elf.elfclass == 32 and elf.little_endian and
              elf["e_machine"] == "EM_RISCV", "target")
        segments = list(elf.iter_segments(type="PT_LOAD"))
        ledger = proof["ledger"]
        check([(s["p_vaddr"], s["p_paddr"], s["p_flags"], s["p_memsz"]) for s in segments] ==
              [(BASE, BASE, 5, ledger["rx"]), (RO, RO, 4, ledger["rodata"]), (STACK, STACK, 6, TOP-STACK)],
              "load permissions or addresses")
        self.text, self.ro, stack = [s.data() for s in segments]
        check(len(self.text) == proof["ledger"]["rx"] and len(self.ro) == proof["ledger"]["rodata"]
              and not stack, "load spans")
        self.sym = {s.name: s["st_value"] for s in elf.get_section_by_name(".symtab").iter_symbols()}
        self.poll, = [v for k, v in self.sym.items() if ".NetStack.poll_" in k]

    def cpu(self, dirty):
        m = uc.Uc(uc.UC_ARCH_RISCV, uc.UC_MODE_RISCV32)
        for addr, data, flags in [(BASE, self.text, uc.UC_PROT_READ | uc.UC_PROT_EXEC),
                                  (RO, self.ro, uc.UC_PROT_READ),
                                  (STACK+4096, bytes([dirty]) * (TOP-STACK-4096), uc.UC_PROT_READ | uc.UC_PROT_WRITE)]:
            m.mem_map(addr, (len(data)+4095) & ~4095, flags)
            m.mem_write(addr, data)
        return m


@dataclass(frozen=True)
class Turn:
    ms: int
    # Bytes are supplied in FIFO order. An integer models an over-limit length only.
    rx: tuple = ()
    link: int = 1
    accept: int = 1


class Port:
    def __init__(self, image, mode, turns):
        self.image, self.mode, self.turns = image, mode, turns
        times = [turn.ms for turn in turns]
        check(times == sorted(times) and all(0 <= t <= 0xffffffff for t in times), "fixture clock")
        self.config, self.parts = deque([0, 4]), []
        self.queue, self.pending, self.out = deque(), None, bytearray()
        self.reports, self.attempts, self.drops = [], [], []
        self.to_send = self.index = self.received = self.consumed = self.reads = self.queries = 0
        self.turn = None

    @property
    def sent(self):
        return [packet for _, packet, ok in self.attempts if ok]

    def read(self, m, offset, width, _):
        check(width == 4 and m.reg_read(rv.UC_RISCV_REG_PC) == self.image.sym["esp_mmio_read32"],
              "unexpected read boundary")
        if self.config:
            check(offset == self.config.popleft(), "configuration order")
            return self.mode if not offset else len(self.turns)
        if offset == 8:
            check(self.turn is None and self.index < len(self.turns), "poll clock")
            self.turn = self.turns[self.index]
            self.queue.extend(self.turn.rx)
            return self.turn.ms
        check(self.turn is not None and not self.parts, "read outside poll")
        if offset == 12:
            self.queries += 1
            return self.turn.link
        check(self.turn.link == 1, "frame access without link")
        if offset == 16:
            check(self.pending is None and not self.to_send, "nested RX")
            if not self.queue:
                return 0
            self.pending = self.queue.popleft()
            if isinstance(self.pending, int):
                check(MAX < self.pending <= 0xffffffff, "invalid synthetic length")
                return self.pending
            check(type(self.pending) is bytes and 0 < len(self.pending) <= MAX, "invalid input")
            return len(self.pending)
        if offset == 20:
            check(type(self.pending) is bytes, "unexpected RX byte")
            value = self.pending[self.index_in_frame]
            self.reads += 1
            self.index_in_frame += 1
            if self.index_in_frame == len(self.pending):
                self.index_in_frame = 0
                self.received += 1
                self.consumed += 1
                self.pending = None
            return value
        check(offset == 24 and self.to_send and len(self.out) == self.to_send, "incomplete TX")
        self.attempts.append((self.index, bytes(self.out), self.turn.accept == 1))
        self.out.clear()
        self.to_send = 0
        return self.turn.accept

    def write(self, m, offset, width, value, _):
        check(width == 4 and m.reg_read(rv.UC_RISCV_REG_PC) == self.image.sym["esp_mmio_write32"]
              and self.turn is not None, "unexpected write boundary")
        if offset == 44:
            check(self.pending == value and value > MAX and not self.parts, "invalid drop")
            self.drops.append((self.index, value))
            self.pending = None
        elif offset in (16, 20):
            check(self.turn.link == 1 and self.pending is None and not self.parts, "invalid TX")
            if offset == 16:
                check(not self.to_send and 0 < value <= MAX, "bad TX length")
                self.to_send = value
            else:
                check(len(self.out) < self.to_send and value < 256, "extra TX byte")
                self.out.append(value)
        else:
            check(self.pending is None and not self.to_send and offset == 28 + 4*len(self.parts),
                  "report order or incomplete frame")
            self.parts.append(value)
            if offset == 40:
                check(self.parts[0] == self.received and self.parts[3] == self.consumed <= 32, "RX accounting")
                check(self.parts[1] == len(self.sent), "TX accounting")
                self.reports.append(tuple(self.parts))
                self.parts.clear()
                self.turn = None
                self.index += 1
                self.consumed = 0

    def run(self, dirty, audit):
        m = self.image.cpu(dirty)
        self.index_in_frame = self.calls = 0
        self.low = TOP
        m.reg_write(rv.UC_RISCV_REG_SP, 0xffff0000)
        m.reg_write(rv.UC_RISCV_REG_MSTATUS, 8)
        m.reg_write(rv.UC_RISCV_REG_MIE, 0x888)
        m.reg_write(rv.UC_RISCV_REG_MTVEC, 0x1001)
        m.mmio_map(PORT, 4096, self.read, None, self.write, None)

        def polled(m, pc, size, data):
            check(self.turn is None and self.calls == self.index and not m.reg_read(rv.UC_RISCV_REG_SP) % 16,
                  "poll ABI")
            self.calls += 1

        m.hook_add(uc.UC_HOOK_CODE, polled, begin=self.image.poll, end=self.image.poll)
        if audit:
            written = bytearray(TOP - STACK)
            cursor = STACK + 4096

            def memory(m, access, address, size, value, data):
                nonlocal cursor
                if cursor < TOP:
                    check(address == cursor and size == 4 and access == uc.UC_MEM_WRITE and value == 0
                          and m.reg_read(rv.UC_RISCV_REG_PC) == BASE + 46, "stack initialization")
                    cursor += size
                elif STACK <= address < TOP:
                    self.low = min(self.low, address)
                if PORT <= address < PORT+4096:
                    return  # MMIO callbacks enforce the actual register interface.
                if RO <= address and address+size <= RO+len(self.image.ro):
                    check(access == uc.UC_MEM_READ, "read-only constants")
                    return
                check(STACK+4096 <= address and address+size <= TOP, "out-of-region data access")
                off = address-STACK
                if access == uc.UC_MEM_WRITE:
                    written[off:off+size] = b"\1"*size
                else:
                    check(all(written[off:off+size]), f"uninitialized stack read {address:#x}")

            m.hook_add(uc.UC_HOOK_MEM_READ | uc.UC_HOOK_MEM_WRITE, memory)
        m.emu_start(BASE, self.image.sym["park"], timeout=8_000_000, count=20_000_000)
        if audit:
            check(cursor == TOP, "incomplete initialization")
        valid = self.mode in (0, 1) and 1 <= len(self.turns) <= 16
        check(m.reg_read(rv.UC_RISCV_REG_PC) == self.image.sym["park"] and
              m.reg_read(rv.UC_RISCV_REG_A0) == int(not valid) and m.reg_read(rv.UC_RISCV_REG_SP) == TOP,
              "did not return cleanly")
        check(not m.reg_read(rv.UC_RISCV_REG_MSTATUS) & 8 and not m.reg_read(rv.UC_RISCV_REG_MIE)
              and m.reg_read(rv.UC_RISCV_REG_MTVEC) == self.image.sym["trap"], "startup state")
        check(not self.config and self.turn is None and self.calls == self.index == (len(self.turns) if valid else 0),
              "poll/return mismatch")
        check(not any(a < STACK+4096 and b >= STACK for a, b, flags in m.mem_regions()), "mapped guard")
        return self


def probe(image, *turns, mode=0, dirty=0xa5, audit=False):
    return Port(image, mode, turns).run(dirty, audit)


def smoke(image):
    for fill in (0, 0xa5):
        p = probe(image, Turn(1), dirty=fill, audit=True)
        check(p.reports == [(0, 0, IP, 0)] and not p.attempts and p.queries == 1, "empty")
    print("Empty poll on two RAM fills, deepest observed data access:", TOP-p.low)
    for mode, turns in [(2, 1), (0xffffffff, 1), (0, 0), (0, 17), (1, 0), (1, 17)]:
        p = probe(image, *[Turn(i) for i in range(turns)], mode=mode)
        check(not p.reports and not p.queries and not p.attempts, "invalid configuration")
    p = probe(image, *[Turn(i) for i in range(16)])
    check(p.reports == [(0, 0, IP, 0)] * 16, "last legal poll")
    p = probe(image, Turn(0, (b"x",), 0), Turn(1, link=2), Turn(2))
    check(p.reports == [(0, 0, IP, 0)]*2 + [(1, 0, IP, 1)] and p.reads == 1, "link gating")
    p = probe(image, Turn(0, (1537, 0xffffffff, bytes(MAX))), Turn(1), Turn(2))
    check(p.drops == [(0, 1537), (1, 0xffffffff)] and p.reads == MAX and not p.queue
          and p.reports == [(0, 0, IP, 0)]*2 + [(1, 0, IP, 1)] and not p.attempts, "FIFO bounds")
    p = probe(image, Turn(10, (bytes(13),)*33), Turn(11))
    check(p.reports == [(32, 0, IP, 32), (33, 0, IP, 1)] and not p.attempts and not p.queue
          and p.reads == 33*13, "poll budget")
    p = probe(image, Turn(0, (bytes(MAX),)*32), audit=True)
    check(p.reads == 32*MAX and p.reports == [(32, 0, IP, 32)] and not p.attempts, "full turn")
    print("Full turn after clear, deepest observed data access:", TOP-p.low)
    for link, ack in [(0, 1), (2, 1), (1, 0), (1, 2), (1, 1)]:
        committed = int(link == ack == 1)
        p = probe(image, Turn(0xffffffff, link=link, accept=ack), mode=1, audit=bool(committed))
        check(len(p.attempts) == int(link == 1) and p.reports == [(0, committed, 0, 0)], "carrier/ACK")
    print("PASS configuration, carrier, ACK, oversized drops, full-size burst and 32+1 drain")


if __name__ == "__main__":
    smoke(Image(Path(sys.argv[1])))
