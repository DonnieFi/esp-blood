"""Synthetic SRAM mailbox for the compiled frame-adapter and NetStack image."""
from collections import Counter
from dataclasses import dataclass
from pathlib import Path
from struct import pack
from subprocess import check_output
import sys

import unicorn as uc

from air_rv32 import (AirImage, ARGS, BASE, COUNT, END, MAX, PC, PENDING, RELEASED, RO,
                      SENT, SP, TOP, TX, TX_ERROR, TX_LEN, USABLE, check, ready, word)
from station_rv32 import ACK, ANSWER, ASK, BOUND, OFFER, response
from station_udp import answer, request

U = 0xffffffff


class StackImage(AirImage):
    def __init__(self, out):
        super().__init__(out, "airnet")
        parts = sorted(p.name for p in out.glob("part-*.ll"))
        check(parts == [f"part-{i}.ll" for i in range(4)], "unexpected shard set")
        check(check_output(["llvm-link", *parts, "-S", "-o", "-"], cwd=out) == (out / "ether.ll").read_bytes(),
              "stack shard replay")
        self.poll, = [v for k, v in self.sym.items() if ".NetStack.poll_" in k]


@dataclass(frozen=True)
class Slot:
    ms: int
    packet: bytes | int = b""  # an integer represents an excessive length, no backing bytes
    tag: int = 1
    link: int = 1
    flap: int = 0
    accept: int = 1  # 0 local failure, 1 immediate completion, 2 retained
    complete: int = 0
    ticket: int | None = None


class Run:
    def __init__(self, image, turns, mode=1):
        self.image, self.turns, self.mode = image, turns, mode
        self.reports, self.sessions, self.attempts, self.staged = [], [], [], []
        self.parts, self.retained, self.reads, self.releases = [], [], [], []
        self.calls, self.clocks = Counter(), []
        self.ingress, self.receipts = [], []
        self.down_attempts = 0
        self.polls, self.index = 0, -1
        self.low, self.cursor = TOP, USABLE

    def input(self, index):
        return self.turns[index]

    def opened(self, m, value):
        self.index += 1
        check(self.index < len(self.turns) and value == self.index+1 and not self.parts
              and len(self.reports) == self.index and word(m, COUNT) == 0, "latch ownership")
        slot = self.current = self.input(self.index)
        size = slot.packet if isinstance(slot.packet, int) else len(slot.packet)
        check(0 <= slot.ms < 1 << 64 and (MAX < size <= U if isinstance(slot.packet, int)
              else isinstance(slot.packet, bytes) and size <= MAX), "input fixture")
        ticket = slot.ticket if slot.ticket is not None else (value if size else 0)
        # Synthetic port fault input, just as in air_queue. Only this one
        # dedicated control word is supplied outside the mailbox after reset.
        m.mem_write(TX_ERROR, pack("<I", int(slot.accept == 0)))
        m.mem_write(END+12, pack("<9I", slot.ms & U, slot.ms >> 32, slot.link, slot.flap,
                                slot.accept, slot.complete, slot.tag, size, ticket))
        if isinstance(slot.packet, bytes):
            m.mem_write(END+256, slot.packet.ljust(MAX, b"\xed"))
        self.reads.append(0)
        self.clocks.append(0)

    def mailbox(self, m, access, addr, size, value, _):
        off, pc = addr-END, m.reg_read(PC)
        if access == uc.UC_MEM_READ:
            if off >= 256:
                check(size == 1 and pc == self.image.sym["rv_read8"] and
                      isinstance(self.current.packet, bytes) and off == 256+self.reads[-1]
                      and self.reads[-1] < len(self.current.packet), "input extent or order")
                self.reads[-1] += 1
            else:
                check(size == 4 and pc == self.image.sym["esp_mmio_read32"] and
                      off in (0, 4, 12, 16, 20, 24, 28, 32, 36, 40, 44, 52, 56, 60), "unowned read")
            return
        check(size == 4 and pc == self.image.sym["esp_mmio_write32"], "non-word output")
        if off == 8:
            self.opened(m, value)
        elif off == 48:
            # Do not synthesize success from a request: observe the published bytes.
            n = word(m, TX_LEN)
            check(14 <= n <= MAX and value == word(m, PENDING) == word(m, SENT) == len(self.staged)+1
                  and self.current.link == 1 and self.current.accept in (1, 2), "publication")
            packet = bytes(m.mem_read(TX, n))
            check(self.attempts[-1] == (self.index, packet, False), "submitted/staged mismatch")
            self.attempts[-1] = self.index, packet, True
            self.staged.append((self.index, packet))
        elif off == 84:
            check(len(self.receipts) == self.index, "duplicate receipt")
            last = self.retained[-1] if self.retained else 0
            done = self.current.complete
            check(value == (0 if done == 0 else (1 if done == last else 2)), "wrong completion receipt")
            self.receipts.append(value)
        elif off in (52, 56, 60):
            check(self.index >= 0 and not self.parts, "working state outside turn")
        else:
            check(off == 64+4*len(self.parts), "report order")
            self.parts.append(value)
            if off == 80:
                generation, rx, tx, address, processed = self.parts
                check(self.clocks[-1] == 1 and self.polls == self.index+1 and
                      word(m, COUNT) == 0 and tx == len(self.staged) and
                      processed in (0, 1) and rx == (self.reports[-1][0] if self.reports else 0)+processed,
                      "clock, poll, queue or accounting")
                self.reports.append((rx, tx, address, processed))
                self.sessions.append(generation)
                self.releases.append(word(m, RELEASED))
                held, n = word(m, PENDING), word(m, TX_LEN)
                if held:
                    check(held == len(self.staged) and n == len(self.staged[-1][1])
                          and m.mem_read(TX, n) == self.staged[-1][1], "pending copy changed")
                else:
                    check(n == 0, "length without ownership")
                self.retained.append(held)
                self.parts.clear()

    def entry(self, m, pc, width, name):
        sp = m.reg_read(SP)
        check(USABLE <= sp <= TOP and not sp % 16, "call stack")
        self.calls[name] += 1
        if name == "poll":
            check(self.index == self.polls and not self.parts, "duplicate stack poll")
            self.polls += 1
        elif name == "wifi_rt_now_ms":
            self.clocks[-1] += 1
        elif name in ("lab_ingress", "wifi_rt_get_mac", "wifi_rt_poll_rx", "wifi_rt_send_tx"):
            ptr, n = [m.reg_read(reg) for reg in ARGS[:2]]
            if name == "wifi_rt_get_mac":
                n = 6
            check(n <= MAX and sp <= ptr <= TOP-n, "caller extent")
            if name == "lab_ingress":
                check(self.reads[-1] == n and (not n or m.mem_read(ptr, n) == self.current.packet), "ingress bytes")
                if n:
                    self.ingress.append((self.index, bytes(m.mem_read(ptr, n))))
            if name == "wifi_rt_send_tx":
                if self.current.link:
                    self.attempts.append((self.index, bytes(m.mem_read(ptr, n)), False))
                else:
                    self.down_attempts += 1

    def memory(self, m, access, addr, size, value, _):
        if self.cursor < END:
            check((addr, size, access, value, m.reg_read(PC)) == (self.cursor, 4, uc.UC_MEM_WRITE, 0, BASE+46),
                  "startup initialization")
            self.cursor += 4
        elif RO <= addr and addr+size <= RO+len(self.image.ro):
            check(access == uc.UC_MEM_READ, "constant write")
        elif USABLE <= addr and addr+size <= TOP:
            self.low = min(self.low, addr)
        elif TOP <= addr and addr+size <= END:
            op = ("read" if access == uc.UC_MEM_READ else "write") + str(size*8)
            check(size in (1, 4) and addr % size == 0 and
                  m.reg_read(PC) == self.image.sym[("rv_" if size == 1 else "esp_mmio_") + op], "port access")
        else:
            check(END <= addr and addr+size <= END+4096, "unexpected data region")

    def run(self, dirty=0xa5, audit=False, expect=0):
        m = self.image.cpu(dirty)
        m.mem_map(END, 4096, uc.UC_PROT_READ | uc.UC_PROT_WRITE)
        m.mem_write(END, pack("<II", self.mode, len(self.turns)) + bytes([dirty])*(4096-8))
        mem = uc.UC_HOOK_MEM_READ | uc.UC_HOOK_MEM_WRITE
        m.hook_add(mem, self.mailbox, begin=END, end=END+4095)
        if audit:
            m.hook_add(mem, self.memory)
        for pc, name in {**self.image.ports, self.image.poll: "poll"}.items():
            m.hook_add(uc.UC_HOOK_CODE, self.entry, name, pc, pc)
        m.emu_start(BASE, self.image.sym["park"], timeout=15_000_000, count=35_000_000)
        ready(m, self.image)
        check(m.reg_read(PC) == self.image.sym["park"] and m.reg_read(ARGS[0]) == expect, "return code or PC")
        check(not self.parts and (not audit or self.cursor == END), "partial startup or report")
        check(not any(lo < USABLE and hi >= USABLE-4096 for lo, hi, _ in m.mem_regions()), "stack guard")
        self.last_release = word(m, RELEASED)
        if expect == 0:
            check(len(self.receipts) == len(self.reports) == self.polls == len(self.turns) == len(self.clocks), "missing turn")
        return self


def lease(seconds=120, start=0):
    return [Slot(start), Slot(start+10, response(OFFER)), Slot(start+20, response(ACK, seconds=seconds))]


def smoke(image):
    for fill in (0xa5, 0x5a):
        run = Run(image, [*lease(), Slot(21, request()), Slot(22, ASK)]).run(fill, True)
        check(run.attempts[3:] == [(3, answer(8), True), (4, ANSWER, True)] and
              run.reports[-1] == (4, 5, BOUND, 1) and run.sessions == [1]*5, "lease, UDP and ARP")
        check(set(run.calls) == set(image.ports.values()) | {"poll"} and run.retained == [0]*5, "ABI coverage")
        print("PASS station: DHCP, UDP and ARP through 13 ABI entries. Observed stack depth:", TOP-run.low)


if __name__ == "__main__":
    smoke(StackImage(Path(sys.argv[1])))
